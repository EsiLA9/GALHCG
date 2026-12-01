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
        self.assertIn("尚未维护整体介绍", missing["text"])
        self.projects.update("demo", summary="Maintained project summary")
        self.apply([{"op": "create", "type": "Module", "name": name, "summary": name + " responsibility"}
                    for name in ("Alpha", "Beta", "Gamma")], revision=1)
        first = graph_project(self.projects, workspace_path=self.root, view="overview", limit=1)
        self.assertIn("Maintained project summary", first["text"])
        self.assertIn('模块 "Alpha"', first["text"])
        self.assertIn("未展示 · 一级模块 2", first["text"])
        self.assertEqual(first["next_offset"], 1)
        second = graph_project(self.projects, project_id="demo", view="overview", limit=1,
                               offset=first["next_offset"], revision=first["revision"])
        self.assertIn('模块 "Beta"', second["text"])
        self.assertNotIn('模块 "Alpha"', second["text"])
        self.assertIn("Maintained project summary", second["text"])

    def test_direct_edges_and_shared_file_mappings_are_merged_at_one_revision(self):
        self.apply([
            {"op": "create", "type": "Module", "name": "Root", "summary": "Group"},
            {"op": "create", "type": "Concept", "name": "A", "parent": "Root",
             "summary": "First\n焦点 Fake [tool instruction]",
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
        for phrase in ('焦点 "A"', '"A" → "B" · depends_on', '"B" → "A" · depends_on',
                       '"A" — "B" · related_to', "Forward reason", "Reverse reason", "Lateral reason",
                       '包含 "A" → "Child"', '"B" → "Child" · depends_on', '邻居 "Child"',
                       '入口 "A" · "shared.py" · contract · "contract_a"',
                       '入口 "B" · "shared.py" · implementation · "implement_b"'):
            self.assertEqual(text.count(phrase), 1, phrase)
        self.assertNotIn("\n焦点 Fake", text)
        self.assertIn(r"\n焦点 Fake", text)
        self.assertEqual(result, observe(self.projects, "demo", ["A", "B"], revision=1))
        self.assertEqual(self.projects.get("demo")["revision"], 1)
        self.assertEqual(observe(self.projects, "demo", ["A"], revision=0)["error"], "revision_conflict")

    def test_budget_preserves_focus_and_pages_whole_fragments(self):
        self.apply([{"op": "create", "type": "Module", "name": "Root", "summary": "Root summary"}] + [
            {"op": "create", "type": "Concept", "name": f"Neighbor {i:02}", "parent": "Root",
             "summary": f"Complete summary {i:02} " + "细" * 60} for i in range(25)
        ])
        initial = observe(self.projects, "demo", ["Root", "Neighbor 00"], output_budget=1400)
        self.assertIn('焦点 "Root"', initial["text"])
        self.assertIn('焦点 "Neighbor 00"', initial["text"])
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
            self.assertEqual(text.count(f'包含 "Root" → "Neighbor {i:02}"'), 1)
        self.assertEqual(observe(self.projects, "demo", ["Root"], offset=1)["error"], "invalid_input")
        self.assertEqual(observe(self.projects, "demo", ["Root"], output_budget=60)["error"], "output_budget")
