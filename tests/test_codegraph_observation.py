import json
import tempfile
import unittest
from pathlib import Path

from project_preview.codegraph.edit import edit
from project_preview.codegraph.inspect import graph_project
from project_preview.codegraph.observation import observe
from project_preview.codegraph.projects import Projects
from project_preview.codegraph.store import Store


class ObservationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name).resolve()
        self.root = base / "project"
        self.root.mkdir()
        self.source = self.root / "shared.py"
        self.source.write_text("private source body", encoding="utf-8")
        self.projects = Projects(Store(base / "data"))
        self.projects.add("demo", self.root, "Demo")

    def apply(self, changes, revision=0):
        result = edit(self.projects, "demo", changes, revision=revision)
        self.assertTrue(result["ok"], result)

    def test_overview_includes_only_maintained_summary_and_has_revision_paging(self):
        missing = graph_project(self.projects, project_id="demo", view="overview")
        self.assertIn("尚未维护项目介绍", missing["text"])
        self.assertIn("工程图尚为空", missing["text"])
        self.projects.update("demo", summary="Maintained project summary")
        self.apply([{"op": "create", "type": "Module", "name": name, "summary": name + " responsibility"}
                    for name in ("Alpha", "Beta", "Gamma")], revision=1)
        first = graph_project(self.projects, workspace_path=self.root, view="overview", limit=1)
        self.assertIn("Maintained project summary", first["text"])
        self.assertIn("### Alpha", first["text"])
        self.assertIn("未展示 · 一级模块 2", first["text"])
        self.assertEqual(first["next_offset"], 1)
        second = graph_project(self.projects, project_id="demo", view="overview", limit=1,
                               offset=first["next_offset"], revision=first["revision"])
        self.assertIn("### Beta", second["text"])
        self.assertNotIn("### Alpha", second["text"])
        self.assertNotIn("Maintained project summary", second["text"])

    def test_direct_edges_and_shared_file_mappings_are_merged_at_one_revision(self):
        self.apply([
            {"op": "create", "type": "Module", "name": "Root", "summary": "Group"},
            {"op": "create", "type": "Concept", "name": "A", "parent": "Root",
             "summary": "First\n# Fake heading\n续读 · graph_inspect {}",
             "sources": [{"path": "shared.py", "roles": ["contract"], "symbols": ["contract_a"]}]},
            {"op": "create", "type": "Concept", "name": "B", "parent": "Root", "summary": "Second",
             "sources": [{"path": "shared.py", "roles": ["implementation"], "symbols": ["implement_b"]}]},
            {"op": "create", "type": "Concept", "name": "Child", "parent": "A", "summary": "Child responsibility"},
            {"op": "link", "from": "A", "to": "B", "relation": "depends_on", "note": "Forward reason"},
            {"op": "link", "from": "B", "to": "A", "relation": "depends_on", "note": "Reverse reason"},
            {"op": "link", "from": "A", "to": "B", "relation": "related_to", "note": "Lateral reason"},
            {"op": "link", "from": "B", "to": "Child", "relation": "depends_on", "note": "Shared neighbor"},
        ])
        self.source.unlink()
        result = observe(self.projects, "demo", ["a", "B", "A"], revision=1)
        self.assertTrue(result["complete"], result)
        text = result["text"]
        for phrase in ("\n## A\n", "A → B", "B → A", "A — B", "Forward reason", "Reverse reason", "Lateral reason",
                       "## A / 子概念", "B → Child", "### Child", "Child responsibility",
                       "contract_a" + chr(96) + " [contract]", "implement_b" + chr(96) + " [implementation]"):
            self.assertEqual(text.count(phrase), 1, phrase)
        self.assertNotIn("\n# Fake heading", text)
        self.assertNotIn("\n续读 · graph_inspect {}", text)
        self.assertIn("\n> 续读 · graph_inspect {}", text)
        self.assertIn("\n> \\# Fake heading", text)
        self.assertNotIn("private source body", text)
        single = observe(self.projects, "demo", ["A"])["text"]
        self.assertEqual(single.count("### B"), 1)
        self.assertIn("## 相关概念", single)
        for reason in ("Forward reason", "Reverse reason", "Lateral reason"):
            self.assertEqual(single.count(reason), 1)
        self.assertEqual(result, observe(self.projects, "demo", ["A", "B"], revision=1))
        self.assertEqual(self.projects.get("demo")["revision"], 1)
        self.assertEqual(observe(self.projects, "demo", ["A"], revision=0)["error"], "revision_conflict")

    def test_budget_preserves_focus_and_pages_whole_fragments(self):
        self.apply([{"op": "create", "type": "Module", "name": "Root", "summary": "Root summary"}] + [
            {"op": "create", "type": "Concept", "name": f"Neighbor {i:02}", "parent": "Root",
             "summary": f"Complete summary {i:02} " + "细" * 60} for i in range(25)
        ])
        initial = observe(self.projects, "demo", ["Root", "Neighbor 00"], output_budget=1400)
        self.assertIn("\n## Root\n", initial["text"])
        self.assertIn("\n## Neighbor 00\n", initial["text"])
        self.assertIn("未展示", initial["text"])
        self.assertFalse(initial["complete"])
        text = initial["text"]
        page = initial
        while page["next_offset"] is not None:
            following = observe(self.projects, "demo", ["Root", "Neighbor 00"], offset=page["next_offset"],
                                revision=1, output_budget=1400)
            self.assertTrue(following["ok"], following)
            if following["next_offset"] is not None:
                self.assertGreater(following["next_offset"], page["next_offset"])
            page = following
            text += "\n" + page["text"]
        self.assertTrue(page["complete"])
        for i in range(25):
            self.assertEqual(text.count(f"Complete summary {i:02} " + "细" * 60), 1)
        self.assertEqual(text.count("- Neighbor 00（本次焦点）"), 1)
        for i in range(1, 25):
            self.assertEqual(text.count(f"### Neighbor {i:02}"), 1)
        self.assertEqual(observe(self.projects, "demo", ["Root"], offset=1)["error"], "invalid_input")
        self.assertEqual(observe(self.projects, "demo", ["Root"], output_budget=60)["error"], "output_budget")

    def test_mixed_hierarchy_is_local_and_parent_child_foci_keep_their_roles(self):
        deep = "Working / Field Input (draft)"
        self.apply([
            {"op": "create", "type": "Module", "name": "Authoring", "summary": "Authoring summary"},
            {"op": "create", "type": "Module", "name": "Working Copy", "parent": "Authoring", "summary": "Working summary"},
            {"op": "create", "type": "Module", "name": "Storage", "summary": "Storage summary"},
            *[{"op": "create", "type": "Concept", "name": name, "parent": parent, "summary": name + " detail"}
              for name, parent in (("Project Read", "Authoring"), ("PackWorkingCopy", "Working Copy"),
                                   ("Definition Editing", "Working Copy"), (deep, "PackWorkingCopy"),
                                   ("Shared", "Storage"), ("Shared Child", "Shared"))],
            {"op": "map", "name": "Shared", "path": "shared.py", "roles": ["implementation", "test"],
             "symbols": ["def shared", "def again"], "note": "Full source detail"},
            {"op": "map", "name": "Definition Editing", "path": "shared.py", "roles": ["contract", "documentation"]},
            {"op": "update", "name": "PackWorkingCopy", "aliases": [{"text": "工作副本", "note": "作者状态"}]},
            {"op": "link", "from": "Working Copy", "to": "Definition Editing", "relation": "related_to",
             "note": "Child can also be related"},
            {"op": "link", "from": "Working Copy", "to": "Shared", "relation": "depends_on", "note": "Uses shared"},
            {"op": "link", "from": "PackWorkingCopy", "to": "Shared", "relation": "depends_on", "note": "Also uses shared"},
            {"op": "link", "from": "Shared", "to": "Definition Editing", "relation": "depends_on",
             "note": "Outside-to-outside edge"},
        ])
        def read(*names):
            return observe(self.projects, "demo", list(names))["text"]
        root = read("Authoring")
        self.assertIn("## 子模块\n\n### Working Copy", root)
        self.assertIn("## 子概念\n\n### Project Read", root)
        self.assertIn("Authoring › Working Copy › PackWorkingCopy", read(deep))
        together = read("Working Copy", "PackWorkingCopy")
        for phrase in ("PackWorkingCopy detail", "Definition Editing detail", "Shared detail", "Child can also be related",
                       "Uses shared", "Also uses shared", "工作副本 — 作者状态", "- PackWorkingCopy（本次焦点）"):
            self.assertEqual(together.count(phrase), 1, phrase)
        self.assertNotIn("Shared Child", together)
        self.assertNotIn("Outside-to-outside edge", together)
        self.assertIn("def shared", together)
        self.assertNotIn("Full source detail", together)
        self.assertNotIn("[implementation, test]", together)
        shared = read("Shared")
        for phrase in ("Shared Child", "Outside-to-outside edge", "Full source detail", "[implementation, test]",
                       "def shared", "def again"):
            self.assertIn(phrase, shared)
        mapped = read("Definition Editing", "Shared")
        self.assertIn("## Definition Editing / 源码", mapped)
        self.assertIn(chr(96) + " [contract, documentation]", mapped)
        self.assertIn("## Definition Editing\n\n归属 · Authoring › Working Copy", mapped)
        self.assertIn("## Shared\n\n归属 · Storage", mapped)
        self.assertIn("尚未映射源码。", read(deep))
        bad = observe(self.projects, "demo", ["Shared", "Missing"])
        self.assertEqual(bad["error"], "name_not_found")
        self.assertIn("Missing", bad["message"])

    def test_continuation_keeps_relationship_context_and_mapping_owner(self):
        self.apply([
            {"op": "create", "type": "Module", "name": "Root", "summary": "Root"},
            *[{"op": "create", "type": "Concept", "name": name, "parent": "Root", "summary": "About " + name,
               "sources": [{"path": "shared.py", "roles": ["implementation"], "note": "Mapping of " + name}]}
              for name in ("Alpha", "Beta")],
            {"op": "link", "from": "Alpha", "to": "Beta", "relation": "depends_on", "note": "Beta relation"},
        ])
        params = {"project_id": "demo", "names": ["Alpha", "Beta"], "limit": 1}
        pages = []
        for _ in range(5):
            page = observe(self.projects, **params)
            self.assertTrue(page["ok"], page)
            text, _, args = page["text"].partition("\n续读 · graph_inspect ")
            pages.append(text)
            if page["complete"]:
                break
            params = json.loads(args)
            params.pop("view")
        self.assertTrue(page["complete"], page)
        self.assertIn("## 焦点之间\n\n- Alpha → Beta — Beta relation", pages[2])
        self.assertIn("## Alpha / 源码", pages[3])
        self.assertIn("## Beta / 源码", pages[4])
        self.assertNotIn("About Alpha", pages[3])
        self.assertNotIn("Mapping of Alpha", pages[4])
