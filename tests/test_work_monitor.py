import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from stat import S_IFLNK
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from project_preview.codegraph.projects import Projects
from project_preview.codegraph.protocol import invoke
from project_preview.codegraph.store import Store


class WorkMonitorTests(unittest.TestCase):
    def setUp(self):
        base = tempfile.TemporaryDirectory()
        self.addCleanup(base.cleanup)
        self.root = Path(base.name, "work").resolve()
        self.root.mkdir()
        self.projects = Projects(Store(Path(base.name, "data")))
        self.projects.add("demo", self.root, "Demo")

    def write(self, path, text):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode("utf-8"))
        return target

    def manifest(self, id, tasks, state="active"):
        self.write(f"ai/initiatives/{id}/initiative.json", json.dumps({"title": id, "state": state, "tasks": tasks}))
        return self.write(f"ai/initiatives/{id}/README.md", "# 概览\n\n正文\n")

    def task(self, id, state="待处理", subdir="", suffix="build"):
        return self.write(f"ai/plan/{subdir}{id}-{suffix}.md", f"# 施工\r\n状态：{state}\r\n\r\n## 正文\r\n状态：正文引用\r\n")

    def focus(self, initiative=None, task=None):
        self.write("ai/initiatives/focus.json", json.dumps({"initiative": initiative, "task": task}))

    def read(self, **args):
        return invoke(self.projects, "work_monitor", {"project_id": "demo", **args})


    def pack(self, entries, filename="history.zip"):
        path = self.root / "ai/archive" / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        with ZipFile(path, "w", ZIP_DEFLATED) as archive:
            for name, body in entries:
                archive.writestr(name, body)
        return path

    def test_archive_is_opt_in_and_reads_only_task_entries(self):
        self.manifest("alpha", [])
        self.manifest("beta", [])
        self.focus()
        self.write(".gitignore", "/ai/archive/**\n")
        active = self.read()
        first_body = "# Archive task\n状态：已完成\n" + "长" * 7000
        items = [
            ("ai/plan/task-0100-old.md", first_body),
            ("ai/plan/group/task-0120-subdir.md", "# Another\n状态：已取消\n"),
            ("ai/notes/task-0900-not-work.md", "not a task"),
            ("ai/notes/guide.md", "general archive"),
            ("task-membership.json", json.dumps({"task-0100": ["alpha", "beta"]})),
        ]
        self.pack(items)
        self.assertEqual(self.read()["snapshot"], active["snapshot"])
        listing = self.read(view="archive", limit=1)
        self.assertTrue(listing["ok"], listing)
        self.assertEqual(listing["archive_path"], "ai/archive/history.zip")
        self.assertEqual(listing["tasks"][0]["initiatives"], ["alpha", "beta"])
        later = self.read(view="archive", snapshot=listing["snapshot"], offset=listing["next_offset"])
        self.assertEqual([task["id"] for task in later["tasks"]], ["task-0120"])
        detail = self.read(view="archive_task", id="task-0100")
        self.assertEqual(detail["item"]["title"], "Archive task")
        self.assertEqual(detail["item"]["state"], "已完成")
        tail = self.read(view="archive_task", id="task-0100", snapshot=detail["snapshot"], offset=detail["next_offset"])
        self.assertEqual(detail["body"] + tail["body"], first_body)
        self.pack([("ai/archive/2026/task-0220-dedicated.md", "# Dedicated\n状态：已取消\n")], "tasks.zip")
        self.assertEqual(self.read(view="archive", snapshot=listing["snapshot"])["error"], "snapshot_changed")
        dedicated = self.read(view="archive")
        self.assertEqual(dedicated["archive_path"], "ai/archive/tasks.zip")
        self.assertEqual([item["id"] for item in dedicated["tasks"]], ["task-0220"])
        self.assertEqual(self.read()["snapshot"], active["snapshot"])

    def test_archive_diagnostics_and_project_excludes(self):
        self.manifest("alpha", [])
        link = ZipInfo("ai/plan/task-0102-link.md")
        link.create_system = 3
        link.external_attr = (S_IFLNK | 0o777) << 16
        pack = self.pack([
            ("ai/plan/task-0100-real.md", "# One"),
            ("ai/plan/group/task-0100-other.md", "# Duplicate"),
            ("../../task-0101-escape.md", "out"),
            (link, "outside"),
            ("ai/plan/task-0103-overlarge.md", "a" * (8 * 1024 * 1024 + 1)),
            ("task-membership.json", "{wrong}"),
        ], "tasks.zip")
        listing = self.read(view="archive")
        self.assertEqual({issue["code"] for issue in listing["diagnostics"]}, {
            "archive_entry_path", "archive_entry_type", "archive_membership_invalid",
            "archive_task_duplicate", "archive_entry_large",
        })
        self.assertEqual(self.read(view="archive_task", id="task-0100")["error"], "ambiguous_task")
        self.assertEqual(self.read(view="archive_task", id="task-0103")["error"], "archive_entry_large")
        self.projects.update("demo", excludes=["ai/archive/tasks.zip"])
        self.assertEqual(self.read(view="archive")["error"], "path_excluded")
        self.projects.update("demo", excludes=[])
        pack.write_bytes(b"not a zip")
        self.assertEqual(self.read(view="archive")["error"], "archive_invalid")
        self.assertTrue(self.read()["ok"])

    def test_live_move_order_ended_focus_and_paged_body_without_graph_write(self):
        self.manifest("empty", [])
        self.manifest("group", ["task-0484", "task-0500"], "completed")
        task = self.task("task-0484", "已完成", "other-work/")
        orphan = self.task("task-0482", "暂缓")
        self.task("task-0500")
        self.focus("group", "task-0484")
        self.write("ai/initiatives/temp/skip/initiative.json", "broken")
        self.write("ai/archive/task-0484-old.md", "broken")
        old = self.read()
        self.assertEqual(old["root"], str(self.root))
        self.assertEqual(old["task_count"], 3)
        self.assertEqual(old["task_states"]["已完成"], 1)
        self.assertEqual(old["ungrouped"][0]["path"], orphan.relative_to(self.root).as_posix())
        self.assertEqual(old["focus"]["state"], "selected")
        self.assertEqual(old["diagnostics"]["count"], 0)
        group = self.read(view="initiative", id="group")
        self.assertEqual(group["item"]["state"], "completed")
        self.assertEqual([item["id"] for item in group["members"]], ["task-0484", "task-0500"])
        self.assertEqual(group["body"], "# 概览\n\n正文\n")
        read = self.read(view="task", id="task-0484")
        self.assertEqual(read["body"], task.read_bytes().decode("utf-8"))
        moved = orphan.with_name("task-0484-new-location.md")
        task.replace(moved)
        self.assertEqual(self.read(view="task", id="task-0484", snapshot=old["snapshot"])["error"], "snapshot_changed")
        self.assertEqual(self.read(view="task", id="task-0484")["item"]["path"], moved.relative_to(self.root).as_posix())
        long_body = "# 施工\n状态：已完成\n## 正文\n" + "段" * 7000
        moved.write_bytes(long_body.encode("utf-8"))
        first = self.read(view="task", id="task-0484")
        second = self.read(view="task", id="task-0484", offset=first["next_offset"], snapshot=first["snapshot"])
        self.assertEqual(first["body"] + second["body"], long_body)
        self.assertIsNone(second["next_offset"])
        self.assertEqual(invoke(self.projects, "graph_project", {"project_id": "demo"})["revision"], 0)

    def test_diagnostics_and_focus_states(self):
        self.assertFalse(self.read()["configured"])
        invalid_body = self.manifest("first", ["task-0001", "task-0002", "task-0002", "task-0099", 32])
        self.manifest("second", ["task-0002"])
        self.manifest("bad-state", [], "done")
        self.write("ai/initiatives/malformed/initiative.json", "{")
        invalid_body.unlink()
        self.task("task-0001")
        self.task("task-0001", subdir="nested/")
        self.task("task-0002")
        self.task("task-0003", "已完成 ")
        self.write("ai/plan/task-0004-double-state.md", "状态：已完成\n状态：进行中\n")
        self.write("ai/plan/task-0005-late-state.md", "# Task\n##\tDetails\n状态：进行中\n")
        self.assertEqual(self.read()["focus"]["state"], "missing")
        self.write("ai/initiatives/focus.json", "broken")
        self.assertEqual(self.read()["focus"]["state"], "invalid")
        self.focus()
        self.assertEqual(self.read()["focus"]["state"], "empty")
        self.focus("first", "task-0001")
        overview = self.read()
        self.assertEqual(overview["focus"]["state"], "unresolved")
        self.assertEqual(overview["invalid_task_count"], 3)
        self.assertNotIn("task-0002", [item["id"] for item in overview["ungrouped"]])
        self.assertEqual(self.read(view="task", id="task-0001")["error"], "ambiguous_task")
        diagnostics = self.read(view="diagnostics")
        self.assertEqual({item["code"] for item in diagnostics["diagnostics"]}, {
            "duplicate_task", "invalid_task_state", "missing_body", "ambiguous_member", "missing_member",
            "invalid_member", "duplicate_membership", "invalid_initiative_state", "invalid_manifest", "focus_task",
        })
        first = self.read(view="diagnostics", limit=1)
        second = self.read(view="diagnostics", offset=first["next_offset"], limit=1, snapshot=first["snapshot"])
        self.assertEqual(first["diagnostics"] + second["diagnostics"], diagnostics["diagnostics"][:2])

        self.task("task-0006")
        self.focus("second", "task-0006")
        self.assertIn("focus_membership", self.read()["diagnostics"]["by_code"])
        self.focus(task="task-0006")
        self.assertEqual(self.read()["focus"]["state"], "selected")
        self.focus("absent", None)
        self.assertIn("focus_initiative", self.read()["diagnostics"]["by_code"])

    def test_cross_group_membership_and_focus(self):
        self.task("task-0010", "已完成")
        self.task("task-0002")
        self.task("task-0100")
        self.manifest("a", ["task-0010", "task-0002"], "completed")
        self.manifest("b", ["task-0010", "task-0010"])
        self.focus("a", "task-0010")
        first = self.read()
        self.assertEqual(first["focus"]["state"], "selected")
        self.assertEqual([(item["id"], item["anchor_task"]) for item in first["initiatives"]],
                         [("a", "task-0002"), ("b", "task-0010")])
        self.assertEqual([item["id"] for item in first["ungrouped"]], ["task-0100"])
        detail = self.read(view="task", id="task-0010")
        self.assertEqual(detail["item"]["initiatives"], ["a", "b"])
        self.assertIsNone(detail["item"]["initiative"])
        self.assertEqual(detail["item"]["membership"], "grouped")
        self.assertEqual([item["id"] for item in detail["owners"]], ["a", "b"])
        self.assertEqual(self.read()["diagnostics"]["by_code"], {"duplicate_membership": 1})
        self.focus("b", "task-0010")
        self.assertEqual(self.read()["focus"]["state"], "selected")
        self.focus(task="task-0010")
        self.assertEqual(self.read()["focus"]["state"], "unresolved")
        self.manifest("a", [])
        self.assertEqual(self.read(view="task", id="task-0010")["item"]["initiative"], "b")

    def test_links_skip_files_and_directories_and_reject_linked_body(self):
        body = self.manifest("real", [])
        self.task("task-0001")
        self.focus()
        external = self.root.parent / "external"
        external.mkdir()
        outside = external / "task-0002-outside.md"
        outside.write_text("状态：已完成", encoding="utf-8")
        try:
            (self.root / "ai/plan/linked").symlink_to(external, target_is_directory=True)
            (self.root / "ai/plan/task-0003-link.md").symlink_to(outside)
            (self.root / "ai/initiatives/linked").symlink_to(external, target_is_directory=True)
            body.unlink()
            body.symlink_to(outside)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"链接不可用：{exc}")
        overview = self.read()
        self.assertEqual(overview["task_count"], 1)
        self.assertEqual([item["id"] for item in overview["initiatives"]], ["real"])
        self.assertIsNone(self.read(view="initiative", id="real")["body"])
        self.assertEqual(self.read(view="task", id="task-0002")["error"], "work_not_found")
        self.assertEqual(self.read(view="task", id="task-0003")["error"], "work_not_found")
        self.assertEqual(overview["diagnostics"]["by_code"], {"path_outside": 1})
        focus = self.root / "ai/initiatives/focus.json"
        focus.unlink()
        focus.symlink_to(outside)
        self.assertEqual(self.read()["focus"]["state"], "unreadable")

    @unittest.skipUnless(os.name == "nt", "目录联接只适用于 Windows")
    def test_windows_junction_is_not_scanned(self):
        self.manifest("real", [])
        self.task("task-0001")
        self.focus()
        external = self.root.parent / "external"
        external.mkdir()
        (external / "task-0002-outside.md").write_text("状态：已完成", encoding="utf-8")
        junction = self.root / "ai/plan/linked"
        subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(junction), str(external)],
                       check=True, capture_output=True)
        self.assertTrue(junction.is_dir())
        self.assertEqual(self.read()["task_count"], 1)
        self.assertEqual(self.read(view="task", id="task-0002")["error"], "work_not_found")
