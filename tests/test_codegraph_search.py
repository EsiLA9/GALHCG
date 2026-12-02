import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from project_preview.codegraph.edit import edit
from project_preview.codegraph.projects import Projects
from project_preview.codegraph.protocol import invoke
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


    def test_observation_keeps_each_terms_state_and_shares_focus(self):
        result = self.search(["Payment Editor", "支付", "ment", "commitCopy", "无此项"],
                             view="observation")
        self.assertTrue(result["ok"], result)
        body = result["text"]
        self.assertNotIn("results", result)
        self.assertIn("精确歧义 3", body)
        self.assertIn("无精确命中，弱命中", body)
        self.assertIn("图内未找到", body)
        self.assertIn("Payment Editor（见上方焦点）", body)
        self.assertIn("src/authoring/working-copy.ts", body)
        self.assertIn(":: " + chr(96) + "commitCopy" + chr(96), body)
        self.assertIn('graph_search {"project_id"', body)
        self.assertGreaterEqual(body.count("Payment Editor（见上方焦点）"), 2)

        deduped = self.search(["Definition Editing", "定义修改"], view="observation")["text"]
        self.assertNotIn("Definition Editing / Definition Editing", deduped)
        self.assertIn("定义修改", deduped)
        self.assertEqual(deduped.count("精确 1"), 2)
        variants = self.search(["Payment Editor", "Ｐａｙｍｅｎｔ Editor"], view="observation")["text"]
        self.assertEqual(variants.count("→ Payment Editor"), 2)
        self.assertTrue(variants.startswith("# Payment Editor\n"))
        scoped = self.search("保存", view="observation", under="Authoring", type="Concept")["text"]
        self.assertIn("→ Definition Editing", scoped)
        self.assertNotIn("精确歧义", scoped)
        self.assertIn("PackWorkingCopy", scoped)

    def test_filter_and_observation_reject_incompatible_options(self):
        for args in ({"hits": "exact", "query": ["保存", "支付"]},
                     {"hits": "weak", "target": "source", "query": "保存"},
                     {"view": "observation", "target": "path", "query": "src"},
                     {"view": "observation", "hits": "weak", "query": "保存"},
                     {"view": "observation", "limit": 1, "query": "保存"},
                     {"view": "observation", "offset": 1, "query": "保存"},
                     {"hits": "exact", "offset": 1, "query": "保存"}):
            with self.subTest(args=args):
                self.assertEqual(invoke(self.projects, "graph_search", {"project_id": "demo", **args})["error"],
                                 "invalid_input")
        self.assertEqual(self.search("保存"), self.search("保存", view="candidates", hits="all"))
        first = self.search("保存", hits="exact", limit=1)
        second = self.search("保存", hits="exact", limit=1, offset=first["next_offset"], revision=1)
        self.assertEqual(first["total"], second["total"])
        self.assertEqual(first["total"], 2)
        self.assertNotEqual(first["results"][0]["name"], second["results"][0]["name"])
        loose = self.search("commitCopy", hits="weak")
        self.assertEqual(loose["total"], 2)
        self.assertEqual(loose["results"][0]["matched"][0]["field"], "symbol")
        self.assertNotIn("path", loose["results"][0]["matched"][0])
        self.assertEqual(self.search("commitCopy", hits="exact")["total"], 0)
        self.assertEqual(self.search("保存", view="observation", revision=0)["error"], "revision_conflict")
        self.assertEqual(self.search("保存", hits="exact", offset=1, revision=0)["error"], "revision_conflict")

    def test_candidate_budget_prioritizes_exact_and_keeps_contiguous_offsets(self):
        changes = []
        for i in range(6):
            changes.extend([
                {"op": "create", "type": "Module", "name": f"A{i}", "summary": "摘要现有选择。",
                 "aliases": [{"text": "选择"}, {"text": "线索" if i < 4 else "other"}]},
                {"op": "create", "type": "Module", "name": f"B{i}", "summary": f"用户要找具体线索 {i}。"},
                {"op": "create", "type": "Module", "name": f"C{i}", "summary": f"用户要找操作入口 {i}。"},
            ])
        written = edit(self.projects, "demo", changes, revision=1)
        self.assertTrue(written["ok"], written)
        body = self.search(["线索", "选择", "操作入口"], view="observation")["text"]
        self.assertIn("精确歧义 4，弱命中 6", body)
        self.assertIn("用户要找操作入口 0。", body)
        calls = [json.loads(line.split("graph_search ", 1)[1])
                 for line in body.splitlines() if line.startswith("补查")]
        self.assertEqual([(q["query"], q["hits"], q["offset"]) for q in calls],
                         [("线索", "exact", 2), ("线索", "weak", 0), ("选择", "exact", 2), ("操作入口", "weak", 1)])
        for q in calls:
            later = invoke(self.projects, "graph_search", q)
            first_page = self.search(q["query"], hits=q["hits"])
            self.assertEqual(later["results"], first_page["results"][q["offset"]:])
        self.assertIn("- A0 ·", body)
        self.assertNotIn("- A2 ·", body)
        self.assertEqual(body.count("摘要 "), 1)
        six_terms = self.search([f"具体线索 {i}" for i in range(6)], view="observation")["text"]
        self.assertEqual(six_terms.count("摘要 "), 6)
        self.assertNotIn("补查 ·", six_terms)

    def test_tight_budget_can_resume_original_observation_then_detect_change(self):
        query = ["Payment Editor", "支付", "不存在"]
        budget = 1100
        limited = self.search(query, view="observation", output_budget=budget)
        self.assertTrue(limited["ok"], limited)
        self.assertLessEqual(json_size(limited), budget)
        body = limited["text"]
        self.assertIn("→ Payment Editor", body)
        self.assertIn("精确歧义 3", body)
        self.assertIn("图内未找到", body)
        calls = [line for line in body.splitlines() if line.startswith("续读")]
        self.assertEqual(len(calls), 1)
        args = json.loads(calls[0].split("graph_inspect ", 1)[1])
        self.assertEqual(args["names"], ["Payment Editor"])
        self.assertEqual(args["revision"], 1)
        follow = invoke(self.projects, "graph_inspect", args)
        self.assertTrue(follow["ok"], follow)
        self.assertIn("源码", follow["text"])
        edit(self.projects, "demo", [{"op": "update", "name": "Payment Editor", "summary": "Changed"}], revision=1)
        self.assertEqual(invoke(self.projects, "graph_inspect", args)["error"], "revision_conflict")
