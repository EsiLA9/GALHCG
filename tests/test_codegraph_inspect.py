import json
import shutil
import tempfile
import unittest
from pathlib import Path

from project_preview.codegraph.edit import edit
from project_preview.codegraph.inspect import graph_inspect, graph_project
from project_preview.codegraph.projects import Projects
from project_preview.codegraph.protocol import invoke
from project_preview.codegraph.source_read import graph_read
from project_preview.codegraph.query import json_size
from project_preview.codegraph.store import Store


FIXTURE = Path(__file__).resolve().parents[1] / "GALHCG-Unified-CodeGraph-Tasks" / "fixture"


class CodeGraphInspectTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name).resolve()
        self.root = shutil.copytree(FIXTURE / "DemoGame", base / "game")
        self.projects = Projects(Store(base / "data"))
        self.projects.add("demo", self.root, "DemoGame")
        self.fixture = json.loads((FIXTURE / "graph-create.json").read_text(encoding="utf-8"))["changes"]

    def inspect(self, name, **options):
        return graph_inspect(self.projects, "demo", name, **options)

    def edit(self, changes, revision):
        result = edit(self.projects, "demo", changes, revision=revision)
        self.assertTrue(result["ok"], result)
        return result["revision"]

    def test_roots_card_children_and_offline_files(self):
        empty = graph_project(self.projects, workspace_path=self.root / "src")
        self.assertEqual((empty["revision"], empty["modules"]), (0, []))
        self.edit(self.fixture, 0)
        root = graph_project(self.projects, project_id="demo", limit=2)
        following = graph_project(self.projects, project_id="demo", offset=root["next_offset"], revision=1)
        self.assertEqual([row["name"] for row in root["modules"] + following["modules"]],
                         ["Authoring", "Authoring UI", "Content", "Game Runtime"])
        self.assertEqual(graph_project(self.projects, project_id="demo", revision=0)["error"], "revision_conflict")

        card = self.inspect("Ｐａｙｍｅｎｔ   editor")
        self.assertEqual([row["name"] for row in card["depends_on"]], ["Definition Editing", "PaymentOptionDef"])
        self.assertEqual(card["related_to"][0]["name"], "Spot Purchase")
        self.assertEqual(set(card["related_to"][0]), {"name", "type", "summary", "note"})
        self.assertEqual(len(card["files"]), 2)
        self.assertEqual(card["source_status"], "not_checked")
        self.assertEqual(card["ancestors"], ["Authoring UI"])
        self.assertEqual(card["more"], {})
        work = self.inspect("Working Copy", view="children")
        self.assertEqual([row["name"] for row in work["children"]], ["Definition Editing", "PackWorkingCopy"])
        authoring = self.inspect("Authoring")
        self.assertNotIn("files", authoring)
        self.assertEqual([row["name"] for row in authoring["children"]], ["Working Copy"])
        self.assertTrue(authoring["children"][0]["has_children"])
        self.assertEqual(self.inspect("文件工作区")["error"], "name_not_found")
        self.assertEqual(self.inspect("Authoring", view="tree")["error"], "invalid_input")
        self.assertEqual(self.inspect("Authoring", offset=1)["error"], "invalid_input")
        before = self.projects.store.path.read_bytes()
        self.root.rename(self.root.with_name("offline"))
        self.assertFalse(graph_project(self.projects, project_id="demo")["root_available"])
        self.assertEqual(self.inspect("Payment Editor"), card)
        self.assertEqual(self.projects.store.path.read_bytes(), before)

    def test_independent_pagination_budget_and_cycles(self):
        self.edit(self.fixture, 0)
        creates = [{"op": "create", "type": "Concept", "name": f"Part {i:02}",
                    "parent": "Payment Editor", "summary": "A" * 300} for i in range(23)]
        self.edit(creates, 1)
        links = [{"op": "link", "from": "Payment Editor", "relation": "depends_on", "to": op["name"],
                  "note": "Uses part."} for op in creates]
        links.append({"op": "link", "from": "Definition Editing", "relation": "depends_on", "to": "Payment Editor"})
        self.edit(links, 2)
        card = self.inspect("Payment Editor")
        self.assertEqual(card["more"]["children"], {"total": 23, "returned": 8})
        self.assertEqual(card["more"]["depends_on"], {"total": 25, "returned": 8})
        self.assertEqual([row["name"] for row in card["used_by"]], ["Definition Editing"])
        self.assertEqual(len(card["files"]), 2)
        for view, total in (("children", 23), ("relations", 27), ("files", 2)):
            records = []
            offset = 0
            while offset is not None:
                response = self.inspect("Payment Editor", view=view, offset=offset, limit=5, revision=3)
                self.assertTrue(response["ok"], response)
                records.extend(response[view])
                offset = response["next_offset"]
            self.assertEqual(len(records), total)
        budget = 2000
        cut = self.inspect("Payment Editor", limit=20, output_budget=budget)
        self.assertLessEqual(json_size(cut), budget)
        self.assertEqual(cut["reason"], "output_budget")
        self.assertEqual(cut["more"]["children"]["total"], 23)
        self.assertEqual(self.inspect("Payment Editor", revision=2)["revision"], 3)

    def test_deep_ancestor_path_retains_real_parent(self):
        changes = []
        for i in range(26):
            change = {"op": "create", "type": "Module", "name": f"Layer {i:02}", "summary": "Layer"}
            if i:
                change["parent"] = f"Layer {i - 1:02}"
            changes.append(change)
        self.edit(changes, 0)
        card = self.inspect("Layer 25")
        self.assertEqual(card["ancestors"][0], "Layer 00")
        self.assertEqual(card["ancestors"][-1], card["parent"])
        self.assertEqual(card["parent"], "Layer 24")
        self.assertEqual(card["ancestors_omitted"], 9)


    def test_reverse_file_mapping_preserves_independent_roles_and_never_reads_content(self):
        self.edit(self.fixture, 0)
        single = graph_inspect(self.projects, "demo", path="src/ui/payment.ts", view="files")
        self.assertEqual([row["name"] for row in single["mappings"]], ["Payment Editor"])
        self.assertIsNone(single["next_offset"])
        shared = "src/contracts/world.ts"
        args = {"project_id": "demo", "view": "files", "path": shared, "limit": 1}
        first = invoke(self.projects, "graph_inspect", args)
        second = invoke(self.projects, "graph_inspect", {**args, "offset": first["next_offset"], "revision": 1})
        self.assertEqual([row["name"] for row in first["mappings"] + second["mappings"]],
                         ["PaymentOptionDef", "Spot Purchase"])
        for result in (first, second):
            self.assertEqual(result["path"], shared)
            for row in result["mappings"]:
                card = self.inspect(row["name"], view="files")
                self.assertIn({key: value for key, value in row.items() if key != "name"}, card["files"])
            self.assertNotIn("lines", result)
        both = invoke(self.projects, "graph_inspect", {**args, "limit": 20})
        self.assertEqual(first["mappings"] + second["mappings"], both["mappings"])
        self.assertEqual(invoke(self.projects, "graph_inspect", {**args, "revision": 0})["error"],
                         "revision_conflict")
        self.assertEqual(invoke(self.projects, "graph_inspect", {**args, "offset": 1})["error"],
                         "invalid_input")
        self.assertNotIn("Spot Purchase", [r["name"] for r in self.inspect("PaymentOptionDef", view="relations")["relations"]
                                           if r["relation"] == "related_to"])

    def test_reverse_file_mapping_validates_path_and_leaves_unmapped_files_readable(self):
        self.edit(self.fixture, 0)
        path = "new.txt"
        (self.root / path).write_text("one\n  two\n\nfour\n", encoding="utf-8")
        self.assertEqual(graph_inspect(self.projects, "demo", path=path, view="files")["mappings"], [])
        reading = graph_read(self.projects, "demo", path=path, start_line=2, line_count=2)
        self.assertEqual(reading["lines"], [{"line": 2, "text": "  two"}, {"line": 3, "text": ""}])
        self.assertEqual(reading["next_start_line"], 4)
        for path, code in (("../outside.txt", "path_outside"), ("does-not-exist.txt", "path_missing"),
                           ("src", "path_type")):
            self.assertEqual(graph_inspect(self.projects, "demo", path=path, view="files")["error"], code)
        self.projects.update("demo", excludes=["new.txt"])
        self.assertEqual(graph_inspect(self.projects, "demo", path="new.txt", view="files")["error"], "path_excluded")
        self.assertEqual(graph_inspect(self.projects, "demo", path="new.txt")["error"], "invalid_input")
        self.assertEqual(graph_inspect(self.projects, "demo", "Content", path="new.txt", view="files")["error"],
                         "invalid_input")
