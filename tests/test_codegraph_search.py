import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from project_preview.codegraph.edit import edit
from project_preview.codegraph.projects import Projects
from project_preview.codegraph.query import json_size
from project_preview.codegraph.search import search_graph
from project_preview.codegraph.store import Store


FIXTURE = Path(__file__).resolve().parents[1] / "GALHCG-Unified-CodeGraph-Tasks" / "fixture"


class CodeGraphSearchTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name).resolve()
        self.projects = Projects(Store(base / "data"))
        self.projects.add("demo", (FIXTURE / "DemoGame").resolve(), "DemoGame")
        other = base / "other"
        other.mkdir()
        self.projects.add("other", other, "Other")
        fixture = json.loads((FIXTURE / "graph-create.json").read_text(encoding="utf-8"))
        result = edit(self.projects, "demo", fixture["changes"], revision=0)
        self.assertTrue(result["ok"], result)

    def search(self, query, **options):
        return search_graph(self.projects, "demo", query, **options)

    def test_ambiguity_search_scope_and_rank(self):
        saved = self.search("保存", match="names")
        self.assertEqual(saved["ambiguous_terms"], [{"query": "保存", "count": 2}])
        hits = saved["results"]
        self.assertEqual([item["name"] for item in hits], ["Definition Editing", "Game Save"])
        self.assertNotEqual(hits[0]["matched"][0]["alias_note"], hits[1]["matched"][0]["alias_note"])
        limited = self.search("保存", under="Authoring")
        self.assertEqual([item["name"] for item in limited["results"]], ["Definition Editing"])
        self.assertEqual(limited["ambiguous_terms"], [])
        payments = [self.search("支付", match="names", limit=1, offset=i)["results"][0]["name"] for i in range(3)]
        self.assertEqual(payments, ["Payment Editor", "PaymentOptionDef", "Spot Purchase"])
        self.assertEqual(self.search("支付", limit=1)["ambiguous_terms"], [{"query": "支付", "count": 3}])
        combined = self.search([" 保存 ", "支付", "保存"], match="names")
        self.assertEqual([row["count"] for row in combined["ambiguous_terms"]], [2, 3])
        self.assertEqual(len(combined["results"]), 5)

        result = edit(self.projects, "demo", [{"op": "rename", "name": "Content", "new_name": "支付"}], revision=1)
        self.assertTrue(result["ok"], result)
        conflict = self.search("支付", match="names")
        self.assertEqual(conflict["results"][0]["matched"][0]["field"], "name")
        self.assertEqual(conflict["ambiguous_terms"], [{"query": "支付", "count": 4}])

    def test_names_skips_symbols_disk_and_glossary(self):
        before = self.projects.store.path.read_bytes()
        with patch("project_preview.codegraph.search._symbols", side_effect=AssertionError("queried sources")):
            self.assertEqual(self.search("commitCopy", match="names")["results"], [])
        all_fields = self.search("commitCopy")
        self.assertEqual(all_fields["results"][0]["matched"][0]["field"], "symbol")
        self.assertEqual(all_fields["ambiguous_terms"], [])
        other = Path(self.projects.get("other")["root"])
        (other / ".galhcg").mkdir()
        (other / ".galhcg/glossary.toml").write_text("keyword = '保存'", encoding="utf-8")
        self.assertEqual(search_graph(self.projects, "other", "保存")["results"], [])
        self.assertEqual(self.projects.store.path.read_bytes(), before)
        result = edit(self.projects, "demo", [
            {"op": "update", "name": "Game Save", "aliases": [{"text": "存档", "note": "语境专用词"}]},
        ], revision=1)
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.search("语境专用词", match="names")["results"], [])
        self.assertEqual(self.search("存档", match="names")["results"][0]["name"], "Game Save")

    def test_page_budget_scope_and_revision(self):
        complete = self.search("支付", match="names")
        first = self.search("支付", match="names", limit=1)
        budget = json_size({**first, "reason": "output_budget"})
        cut = self.search("支付", match="names", output_budget=budget)
        self.assertEqual(cut["reason"], "output_budget")
        self.assertEqual(cut["next_offset"], 1)
        rest = self.search("支付", match="names", offset=cut["next_offset"], revision=cut["revision"])
        self.assertEqual(cut["results"] + rest["results"], complete["results"])
        self.assertEqual(self.search("支付", output_budget=30)["error"], "output_budget")
        self.assertEqual(self.search("支付", under="内容")["error"], "name_not_found")
        self.assertEqual(self.search("支付", target="terms")["error"], "invalid_input")
        self.assertEqual(self.search("支付", revision=0)["error"], "revision_conflict")
        with patch("project_preview.codegraph.search.MAX_NODES", 1):
            self.assertEqual(self.search("支付")["error"], "scope_too_large")
        with patch("project_preview.codegraph.search.MAX_MAPPINGS", 0):
            self.assertEqual(self.search("支付")["error"], "scope_too_large")
            self.assertTrue(self.search("支付", match="names")["ok"])
