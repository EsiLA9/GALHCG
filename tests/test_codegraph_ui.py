import json
import os
import shutil
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from unittest.mock import patch

from project_preview.codegraph.projects import Projects
from project_preview.codegraph.protocol import invoke
from project_preview.codegraph.store import Store
from project_preview.codegraph.ui import make_handler


class CodeGraphUiTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        base = Path(directory.name).resolve()
        root = base / "project"
        root.mkdir()
        self.root = root
        self.projects = Projects(Store(base / "data"))
        self.projects.add("demo", root, "Demo")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.projects, "token"))
        worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, path, value=None, origin=None, token="token"):
        connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        try:
            headers = {"Content-Type": "application/json", "X-Local-UI-Token": token}
            if origin:
                headers["Origin"] = origin
            connection.request("GET" if value is None else "POST", path,
                               body=None if value is None else json.dumps(value), headers=headers)
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def test_local_security_and_shared_query_contract(self):
        status, page = self.request("/")
        self.assertEqual(status, 200)
        self.assertIn(b'content="token"', page)
        for asset in ("codegraph-workspace.js", "source-view.js", "graph-view.js", "work-monitor.js",
                      "work-markdown.js", "markdown-it.min.js"):
            self.assertEqual(self.request("/assets/" + asset)[0], 200)
        self.assertEqual(self.request("/api/projects", {}, origin="https://example.invalid")[0], 403)
        self.assertEqual(self.request("/api/projects", {}, token="incorrect")[0], 403)
        arguments = {"project_id": "demo"}
        self.assertEqual(json.loads(self.request("/api/project", arguments)[1]),
                         invoke(self.projects, "graph_project", arguments))
        self.assertEqual(json.loads(self.request("/api/terms", arguments)[1])["error"], "invalid_input")
        self.assertEqual(self.request("/api/work-monitor", arguments, token="incorrect")[0], 403)
        work = json.loads(self.request("/api/work-monitor", arguments)[1])
        self.assertTrue(work["ok"])
        self.assertFalse(work["configured"])
        self.assertEqual(json.loads(self.request("/api/work-monitor", {**arguments, "revision": 0})[1])["error"],
                         "invalid_input")

    def test_concept_directory_can_distinguish_mapped_and_empty_leaves(self):
        (self.root / "mapped.py").write_text("pass\n", encoding="utf-8")
        result = invoke(self.projects, "graph_edit", {"project_id": "demo", "revision": 0, "changes": [
            {"op": "create", "type": "Module", "name": "Module", "summary": "Directory fixture."},
            {"op": "create", "type": "Concept", "name": "Empty", "summary": "Unmapped leaf.", "parent": "Module"},
            {"op": "create", "type": "Concept", "name": "Mapped", "summary": "Mapped leaf.", "parent": "Module",
             "sources": [{"path": "mapped.py", "roles": ["implementation"]}]},
        ]})
        self.assertTrue(result["committed"], result)
        args = {"project_id": "demo", "name": "Module", "view": "children", "revision": result["revision"]}
        children = json.loads(self.request("/api/inspect", args)[1])["children"]
        self.assertEqual([(row["name"], row["has_children"], row["has_files"]) for row in children],
                         [("Empty", False, False), ("Mapped", False, True)])
        self.assertTrue(all("has_files" not in row for row in invoke(self.projects, "graph_inspect", args)["children"]))

    def test_dev_preview_tracks_styles_and_page_separately(self):
        self.assertEqual(self.request("/__dev/version")[0], 404)
        package = self.root.parent / "package"
        static = package / "static"
        shutil.copytree(files("project_preview").joinpath("static"), static)

        def start_dev():
            with patch("project_preview.ui_server.files", return_value=package):
                self.server.RequestHandlerClass = make_handler(self.projects, "token", dev=True)

        def version():
            status, body = self.request("/__dev/version")
            self.assertEqual(status, 200)
            return json.loads(body)

        def touch_asset(name):
            asset = static / name
            stamp = asset.stat().st_mtime_ns + 2_000_000_000
            os.utime(asset, ns=(stamp, stamp))

        start_dev()
        self.assertIn(b'data-dev-page=', self.request("/")[1])
        initial = version()
        touch_asset("codegraph.css")
        css = version()
        self.assertEqual(css["page"], initial["page"])
        self.assertNotEqual(css["style"], initial["style"])
        touch_asset("graph-view.js")
        script = version()
        self.assertNotEqual(script["page"], css["page"])
        self.assertEqual(script["style"], css["style"])
        start_dev()
        self.assertNotEqual(version()["page"], script["page"])

    def test_work_links_recognize_existing_project_files_only(self):
        for path in ("ai/plan/task-0001-work.md", "ai/initiatives/group/README.md", "ai/guide/笔记.md"):
            file = self.root / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("", encoding="utf-8")
        (self.root.parent / "outside.md").write_text("", encoding="utf-8")
        body = {
            "project_id": "demo", "path": "ai/plan/task-0001-work.md",
            "references": [{"target": target, "wiki": wiki} for target, wiki in [
                ("ai/guide/笔记", True), ("../initiatives/group/README.md", False),
                ("task-0001-work", True), ("../../../outside.md", False),
                ("https://example.invalid/elsewhere.md", False), ("missing.md", True), ("task-0001", True),
            ]],
        }
        self.assertEqual(self.request("/api/work-links", body, token="incorrect")[0], 403)
        self.assertEqual(json.loads(self.request("/api/work-links", body)[1]), {
            "ok": True,
            "references": [
                {"path": "ai/guide/笔记.md"},
                {"path": "ai/initiatives/group/README.md", "view": "initiative", "id": "group"},
                {"path": "ai/plan/task-0001-work.md", "view": "task", "id": "task-0001"},
                None, None, None, {"path": "ai/plan/task-0001-work.md", "view": "task", "id": "task-0001"},
            ],
        })

    def test_browser_reading_snapshots_are_conditional_and_project_scoped(self):
        root = "ai/initiatives/group"
        path = root + "/nested/note.md"
        note = self.root / path
        note.parent.mkdir(parents=True)
        original = "# Markdown\n" + "正文\n" * 240
        note.write_bytes(original.encode("utf-8"))
        elsewhere = self.root.parent / "other"
        elsewhere.mkdir()
        self.projects.add("other", elsewhere, "Other")

        def read(route, *, project="demo", **args):
            return json.loads(self.request("/api/" + route, {"project_id": project, **args})[1])

        tree = read("initiative-tree", path=root)
        self.assertTrue(tree["complete"])
        self.assertEqual(tree["directories"][root + "/nested"], [{"path": path, "type": "file"}])
        self.assertTrue(read("initiative-tree", path=root, version=tree["version"])["unchanged"])
        self.assertFalse(read("initiative-tree", path=root, project="other")["ok"])
        self.assertFalse(read("initiative-tree", path="ai/initiatives/temp")["ok"])
        self.assertFalse(read("initiative-tree", path="ai/initiatives/../group")["ok"])
        with patch("project_preview.codegraph.ui_reading.MAX_TREE_DIRECTORIES", 1):
            partial = read("initiative-tree", path=root)
        self.assertFalse(partial["complete"])
        self.assertNotIn(root + "/nested", partial["directories"])
        (note.parent / "new.txt").touch()
        self.assertNotEqual(read("initiative-tree", path=root)["version"], tree["version"])

        doc = read("markdown", path=path)
        self.assertEqual(doc["body"], original)
        self.assertTrue(read("markdown", path=path, version=doc["version"])["unchanged"])
        different = elsewhere / path
        different.parent.mkdir(parents=True)
        different.write_text("other", encoding="utf-8")
        self.assertEqual(read("markdown", path=path, project="other", version=doc["version"])["body"], "other")
        self.assertFalse(read("markdown", path="../out.md")["ok"])
        note.write_bytes(b"\x00")
        self.assertEqual(read("markdown", path=path, version=doc["version"])["error"], "binary_file")
        note.write_bytes(b"a" * (512 * 1024 + 1))
        self.assertTrue(read("markdown", path=path)["paged"])
        note.unlink()
        self.assertEqual(read("markdown", path=path)["error"], "path_missing")

    def test_hierarchy_paths_keep_full_chain_and_page_at_one_revision(self):
        names = ["Top"] + [f"Level {index:02d}" for index in range(20)]
        changes = [
            {"op": "create", "name": name, "type": "Module" if index == 0 else "Concept",
             "parent": names[index - 1] if index else None, "summary": name}
            for index, name in enumerate(names)
        ]
        changes.append({"op": "create", "name": "Other target" * 8, "type": "Concept",
                        "parent": names[-2], "summary": "Sibling"})
        self.assertTrue(invoke(self.projects, "graph_edit", {
            "project_id": "demo", "revision": 0, "changes": changes,
        })["committed"])
        arguments = {"project_id": "demo", "revision": 1, "names": [names[-1], changes[-1]["name"]]}

        def read(**override):
            return json.loads(self.request("/api/hierarchy-paths", {**arguments, **override})[1])

        result = read()
        self.assertEqual(result["targets"], arguments["names"])
        self.assertEqual([node["name"] for node in result["nodes"]], names + arguments["names"][1:])
        self.assertEqual(result["nodes"][-1]["parent"], names[-2])
        first_only = read(names=arguments["names"][:1])
        budget = len(json.dumps(first_only, ensure_ascii=False).encode("utf-8")) + 30
        with patch("project_preview.codegraph.ui.MAX_OUTPUT_BYTES", budget):
            first = read()
        self.assertEqual(first["next_offset"], 1)
        self.assertEqual(first["targets"], arguments["names"][:1])
        self.assertEqual(read(offset=1)["targets"], arguments["names"][1:])
        self.assertEqual(read(revision=0)["error"], "revision_conflict")
        self.assertEqual(read(names=["Missing"])["error"], "name_not_found")
        self.assertEqual(self.request("/api/hierarchy-paths", arguments, token="incorrect")[0], 403)

    def test_card_alias_labels_are_only_added_to_browser_lists(self):
        self.assertTrue(invoke(self.projects, "graph_edit", {
            "project_id": "demo", "revision": 0, "changes": [
                {"op": "create", "type": "Module", "name": "Top", "summary": "Module",
                 "aliases": [{"text": "Root alias", "note": "Module context"}]},
                {"op": "create", "type": "Concept", "name": "Leaf", "summary": "Concept", "parent": "Top",
                 "aliases": [{"text": "Child alias", "note": "Concept context"}]},
            ],
        })["committed"])
        project = {"project_id": "demo", "revision": 1}
        children = {**project, "name": "Top", "view": "children"}
        modules = json.loads(self.request("/api/project", project)[1])["modules"]
        rows = json.loads(self.request("/api/inspect", children)[1])["children"]
        self.assertEqual(modules[0]["alias_labels"], ["Root alias"])
        self.assertEqual(rows[0]["alias_labels"], ["Child alias"])
        self.assertNotIn("alias_labels", invoke(self.projects, "graph_project", project)["modules"][0])
        self.assertNotIn("alias_labels", invoke(self.projects, "graph_inspect", children)["children"][0])

    def test_file_reverse_roles_ancestry_coverage_and_continuation(self):
        source = self.root / "pkg_%"
        source.mkdir()
        for name in ("used.py", "orphan.py", "gone.py"):
            (source / name).write_text("", encoding="utf-8")
        sibling = self.root / "pkg_%2"
        sibling.mkdir()
        (sibling / "neighbor.py").write_text("", encoding="utf-8")
        self.assertTrue(invoke(self.projects, "graph_edit", {
            "project_id": "demo", "revision": 0, "changes": [
                {"op": "create", "name": "Top", "type": "Module", "summary": "Top module"},
                {"op": "create", "name": "Nested", "type": "Module", "parent": "Top", "summary": "Submodule"},
                {"op": "create", "name": "Owner", "type": "Concept", "parent": "Nested", "summary": "Owner"},
                {"op": "create", "name": "Detail", "type": "Concept", "parent": "Owner", "summary": "Detail"},
                {"op": "map", "name": "Owner", "path": "pkg_%/used.py", "roles": ["consumer"]},
                {"op": "map", "name": "Detail", "path": "pkg_%/used.py",
                 "roles": ["implementation", "consumer"], "symbols": ["f"], "note": "Implements f"},
                {"op": "map", "name": "Owner", "path": "pkg_%/gone.py", "roles": ["documentation"]},
                {"op": "map", "name": "Owner", "path": "pkg_%2/neighbor.py", "roles": ["implementation"]},
            ],
        })["committed"])
        (source / "gone.py").unlink()

        def reverse(**override):
            body = {"project_id": "demo", "kind": "directory", "path": "pkg_%", **override}
            return json.loads(self.request("/api/file-reverse", body)[1])

        key = reverse(roles=["contract", "implementation"])
        self.assertEqual((key["matched"], key["total"]), (1, 3))
        self.assertEqual(key["inventory"], {"files": 2, "mapped": 1, "complete": True,
                                            "unreadable_directories": 0, "outside_inventory": 1})
        row = key["mappings"][0]
        self.assertEqual([node["name"] for node in row["nodes"]], ["Top", "Nested", "Owner", "Detail"])
        self.assertEqual(row["roles"], ["implementation", "consumer"])
        self.assertEqual((row["symbols"], row["note"]), (["f"], "Implements f"))
        first = reverse(limit=1)
        self.assertEqual(first["mappings"][0]["file"]["status"], "path_missing")
        second = reverse(limit=1, offset=first["next_offset"], revision=first["revision"])
        self.assertEqual(second["mappings"][0]["path"], "pkg_%/used.py")
        self.assertEqual(reverse(offset=1, revision=0)["error"], "revision_conflict")
        self.assertEqual(reverse(offset=1)["error"], "invalid_input")
        self.assertEqual(reverse(kind="file", path="pkg_%/orphan.py")["total"], 0)
        self.assertEqual(reverse(path="../")["error"], "path_outside")
        self.assertEqual(self.request("/api/file-reverse", {}, token="incorrect")[0], 403)
        self.assertFalse(invoke(self.projects, "file_reverse", {})["ok"])
