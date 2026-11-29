from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from project_preview.filesystem import ProjectFiles
from project_preview.index import ProjectIndex
from project_preview.page_contract import read_guidance
from project_preview.store import IndexStore


class QueryContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.roots = {name: self.base / name for name in ("alpha", "beta")}
        self.projects = {}
        for project_id, root in self.roots.items():
            root.mkdir()
            (root / "src").mkdir()
            (root / "src" / "auth.py").write_text("def login(): return True\n", encoding="utf-8")
            self.projects[project_id] = ProjectFiles(root)
        self.store = IndexStore(self.base / "service-data")
        for project_id, project in self.projects.items():
            self.store.register_project(project_id, project.root)
        self.index = ProjectIndex(self.projects, self.store)
        for project_id in self.projects:
            self.assertTrue(self.index.refresh(project_id)["ok"])

        self.node_ids = [f"concept:page-{number}" for number in range(7)]
        nodes = [self.node(node_id, f"Page {number}") for number, node_id in enumerate(self.node_ids)]
        edges = [
            {
                "source_id": self.node_ids[number],
                "relation": "contains",
                "target_id": self.node_ids[number + 1],
            }
            for number in range(6)
        ]
        edges.extend([
            {"source_id": self.node_ids[0], "relation": "depends_on", "target_id": self.node_ids[2]},
            {"source_id": self.node_ids[1], "relation": "depends_on", "target_id": self.node_ids[3]},
            {"source_id": self.node_ids[2], "relation": "depends_on", "target_id": self.node_ids[4]},
            {"source_id": self.node_ids[3], "relation": "depends_on", "target_id": self.node_ids[5]},
            {"source_id": self.node_ids[0], "relation": "related_to", "target_id": self.node_ids[5]},
        ])
        saved = self.index.update_map("alpha", upsert_nodes=nodes, upsert_edges=edges)
        self.assertTrue(saved["ok"], saved)

    def tearDown(self) -> None:
        self.temp.cleanup()

    @staticmethod
    def node(node_id: str, name: str) -> dict[str, object]:
        return {
            "id": node_id,
            "type": "Concept",
            "name": name,
            "summary": "",
            "aliases": [],
            "state": "tentative",
            "lifecycle": "implemented",
            "evidence": [],
        }

    def _read_all_cursor_pages(self, start_node_id: str, **query: object) -> tuple[list[dict], list[dict], dict]:
        first_arguments = {"node_limit": 1, "edge_limit": 1, **query}
        first = self.index.traverse(
            "alpha", start_node_id, **first_arguments,
        )
        self.assertTrue(first["ok"], first)
        self.assertTrue(first["next_cursor"], first)
        pages = [first]
        while pages[-1]["next_cursor"]:
            # Only identity and continuation token are required. The signed token restores
            # every omitted filter and page size from the original query.
            page = self.index.traverse(
                "alpha", start_node_id, cursor=pages[-1]["next_cursor"],
            )
            self.assertTrue(page["ok"], page)
            pages.append(page)
        nodes = [node for page in pages for node in page["nodes"]]
        edges = [edge for page in pages for edge in page["edges"]]
        self.assertTrue(pages[-1]["complete"], pages[-1])
        self.assertFalse(pages[-1]["truncated"], pages[-1])
        self.assertEqual(len({node["node_id"] for node in nodes}), pages[0]["total_nodes"])
        self.assertEqual(len({edge["edge_id"] for edge in edges}), pages[0]["total_edges"])
        return nodes, edges, first

    def test_traverse_signed_cursor_restores_each_nondefault_query_condition(self) -> None:
        cases = [
            ("relation", self.node_ids[0], {"relations": ["depends_on"], "max_depth": 5}),
            ("direction", self.node_ids[6], {"direction": "incoming", "max_depth": 5}),
            ("depth", self.node_ids[0], {"max_depth": 4}),
            ("types", self.node_ids[0], {"node_types": ["Concept"], "max_depth": 5}),
            ("lifecycles", self.node_ids[0], {"lifecycles": ["implemented"], "max_depth": 5}),
            ("target", self.node_ids[0], {"target_node_id": self.node_ids[6], "max_depth": 5}),
            ("page_size", self.node_ids[0], {"node_limit": 2, "edge_limit": 3, "max_depth": 5}),
        ]
        for name, start, query in cases:
            with self.subTest(condition=name):
                nodes, edges, first = self._read_all_cursor_pages(start, **query)
                self.assertGreaterEqual(len(nodes), 2)
                self.assertGreaterEqual(len(edges), 1)
                for key, value in query.items():
                    expected = sorted(set(value)) if key in {"relations", "node_types"} else value
                    self.assertEqual(first[key], expected)
                self.assertEqual(first["node_limit"], query.get("node_limit", 1))
                self.assertEqual(first["edge_limit"], query.get("edge_limit", 1))

    def test_traverse_cursor_rejects_explicit_query_conflicts_and_bad_identity(self) -> None:
        first = self.index.traverse(
            "alpha", self.node_ids[0], relations=["depends_on"], direction="both",
            max_depth=5, node_limit=1, edge_limit=1, node_types=["Concept"],
            target_node_id=self.node_ids[6],
        )
        self.assertTrue(first["next_cursor"], first)
        cursor = first["next_cursor"]
        conflicts = [
            {"relations": ["contains"]},
            {"direction": "incoming"},
            {"max_depth": 4},
            {"node_limit": 2},
            {"edge_limit": 2},
            {"node_types": ["File"]},
            {"lifecycles": ["proposed"]},
            {"target_node_id": self.node_ids[5]},
        ]
        for explicit in conflicts:
            with self.subTest(conflict=explicit):
                rejected = self.index.traverse(
                    "alpha", self.node_ids[0], cursor=cursor, **explicit,
                )
                self.assertEqual(rejected["error"], "invalid_cursor", rejected)
                self.assertIn("conflicting_parameters", rejected)

        wrong_project = self.index.traverse("beta", self.node_ids[0], cursor=cursor)
        self.assertEqual(wrong_project["error"], "invalid_cursor")
        wrong_start = self.index.traverse("alpha", self.node_ids[1], cursor=cursor)
        self.assertEqual(wrong_start["error"], "invalid_cursor")
        damaged_cursor = cursor[:-1] + ("A" if cursor[-1] != "A" else "B")
        damaged = self.index.traverse("alpha", self.node_ids[0], cursor=damaged_cursor)
        self.assertEqual(damaged["error"], "invalid_cursor")

        saved = self.index.update_map(
            "alpha", upsert_nodes=[self.node("concept:revision-change", "Revision change")],
        )
        self.assertTrue(saved["ok"], saved)
        stale = self.index.traverse("alpha", self.node_ids[0], cursor=cursor)
        self.assertEqual(stale["error"], "stale_cursor")
        self.assertTrue(stale["restart_required"])

    def test_review_changes_clamp_feedback_and_signed_cursor_provenance(self) -> None:
        file_id = next(
            item["node_id"] for item in self.index.list_files("alpha")["entries"]
            if item["path"] == "src/auth.py"
        )
        token = self.index.preview("alpha", "src/auth.py")["version_token"]
        nodes = [self.node(f"concept:owner-{number}", f"Owner {number}") for number in range(7)]
        edges = [
            {
                "source_id": node["id"], "relation": "maps_to", "target_id": file_id,
                "roles": ["implementation"],
                "evidence": [{"path": "src/auth.py", "version_token": token}],
            }
            for node in nodes
        ]
        saved = self.index.update_map("alpha", upsert_nodes=nodes, upsert_edges=edges)
        self.assertTrue(saved["ok"], saved)

        first = self.index.review_changes(
            "alpha", path="src/auth.py", limit=30, owner_limit=20, include_unchanged=True,
        )
        self.assertTrue(first["ok"], first)
        feedback = first["parameter_feedback"]
        self.assertEqual(feedback["requested"], {"limit": 30, "owner_limit": 20})
        self.assertEqual(feedback["effective"], {"limit": 20, "owner_limit": 5})
        self.assertEqual(
            {item["parameter"]: item["reason"] for item in feedback["adjustments"]},
            {"limit": "clamped_to_service_maximum", "owner_limit": "clamped_to_service_maximum"},
        )
        self.assertTrue(first["next_cursor"], first)

        resumed = self.index.review_changes("alpha", cursor=first["next_cursor"])
        self.assertTrue(resumed["ok"], resumed)
        resumed_feedback = resumed["parameter_feedback"]
        self.assertEqual(resumed_feedback["requested"], {"limit": None, "owner_limit": None})
        self.assertEqual(resumed_feedback["effective"], {"limit": 20, "owner_limit": 5})
        self.assertEqual(
            resumed_feedback["request_sources"],
            {"limit": "signed_cursor", "owner_limit": "signed_cursor"},
        )

    def test_context_and_traverse_clamp_feedback_report_requested_and_effective_values(self) -> None:
        center = "concept:high-degree"
        peers = [self.node(f"concept:peer-{number:02d}", f"Peer {number:02d}") for number in range(23)]
        saved = self.index.update_map(
            "alpha",
            upsert_nodes=[self.node(center, "High degree"), *peers],
            upsert_edges=[
                {"source_id": center, "relation": "related_to", "target_id": peer["id"]}
                for peer in peers
            ],
        )
        self.assertTrue(saved["ok"], saved)

        context = self.index.context("alpha", center, neighbor_limit=100, evidence_limit=100)
        self.assertTrue(context["ok"], context)
        feedback = context["parameter_feedback"]
        self.assertEqual(feedback["requested"], {"neighbor_limit": 100, "evidence_limit": 100})
        self.assertEqual(feedback["effective"], {"neighbor_limit": 20, "evidence_limit": 20})
        self.assertEqual(len(feedback["adjustments"]), 2)
        self.assertFalse(context["completeness"]["neighbors"]["complete"])

        direct = self.index.traverse(
            "alpha", center, relations=["related_to"], node_limit=100, edge_limit=150,
        )
        self.assertTrue(direct["ok"], direct)
        traverse_feedback = direct["parameter_feedback"]
        self.assertEqual(traverse_feedback["requested"], {"node_limit": 100, "edge_limit": 150})
        self.assertEqual(traverse_feedback["effective"], {"node_limit": 50, "edge_limit": 100})
        self.assertEqual(len(traverse_feedback["adjustments"]), 2)

    def test_query_parameter_defaults_and_invalid_boundaries(self) -> None:
        default_traverse = self.index.traverse("alpha", self.node_ids[0])
        self.assertTrue(default_traverse["ok"], default_traverse)
        self.assertEqual(default_traverse["relations"], ["contains"])
        self.assertEqual(default_traverse["direction"], "outgoing")
        self.assertEqual(default_traverse["max_depth"], 2)
        self.assertEqual((default_traverse["node_limit"], default_traverse["edge_limit"]), (50, 100))
        self.assertEqual(self.index.traverse("alpha", self.node_ids[0], node_limit=0)["error"], "invalid_input")
        self.assertEqual(self.index.traverse("alpha", self.node_ids[0], max_depth=9)["error"], "invalid_input")
        self.assertEqual(self.index.context("alpha", self.node_ids[0], neighbor_limit=-1)["error"], "invalid_input")
        self.assertEqual(self.index.context("alpha", self.node_ids[0], evidence_limit=0)["error"], "invalid_input")
        self.assertEqual(self.index.review_changes("alpha", limit=0)["error"], "invalid_input")
        self.assertEqual(self.index.review_changes("alpha", owner_limit=0)["error"], "invalid_input")

    def test_read_guidance_names_required_identity_and_cursor_recovery_contract(self) -> None:
        guidance = read_guidance(
            {"complete": False, "truncated": False, "next_cursor": "signed"},
            continuation_arguments={
                "project_id": "alpha", "start_node_id": "concept:page-0",
            },
            continuation_note="；省略条件由游标恢复，显式条件必须匹配。",
        )
        self.assertEqual(guidance["continuation_arguments"], {
            "project_id": "alpha", "start_node_id": "concept:page-0",
        })
        self.assertIn("cursor", guidance["next_action"])
        self.assertIn("project_id='alpha'", guidance["next_action"])
        self.assertIn("start_node_id='concept:page-0'", guidance["next_action"])
        self.assertIn("省略条件由游标恢复", guidance["next_action"])


if __name__ == "__main__":
    unittest.main()
