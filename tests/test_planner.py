from __future__ import annotations

import copy
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from project_preview.filesystem import ProjectFiles
from project_preview.index import ProjectIndex
from project_preview.map_ids import project_node_id
from project_preview.planner import plan_map_updates
from project_preview.store import IndexStore


class MapPlannerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.root = self.base / "alpha"
        self.root.mkdir()
        (self.root / "src").mkdir()
        (self.root / "src" / "auth.py").write_text("def login():\n    return 'ok'\n", encoding="utf-8")
        self.project = ProjectFiles(self.root)
        self.store = IndexStore(self.base / "service-data")
        self.store.register_project("alpha", self.root)
        self.index = ProjectIndex({"alpha": self.project}, self.store)
        self.assertTrue(self.index.refresh("alpha")["ok"])

    def tearDown(self) -> None:
        self.temp.cleanup()

    @staticmethod
    def node(node_id: str, name: str, *, state: str = "tentative", evidence=None) -> dict:
        return {
            "id": node_id, "type": "Concept", "name": name, "state": state,
            "summary": "", "aliases": [], "evidence": evidence or [],
        }

    def file_id(self) -> str:
        entries = self.index.list_files("alpha", include_directories=True)["entries"]
        return next(item["node_id"] for item in entries if item["path"] == "src/auth.py")

    def map_revision(self) -> int:
        with self.store._connection() as connection:
            return int(connection.execute(
                "SELECT map_revision FROM projects WHERE project_id = 'alpha'"
            ).fetchone()[0])

    def test_shared_dag_input_is_planned_in_stable_node_then_edge_batches(self) -> None:
        nodes = [
            self.node("concept:system", "System"),
            self.node("concept:management", "Management"),
            self.node("concept:mechanism", "Mechanism"),
            self.node("concept:shared", "Shared mechanism"),
        ]
        edges = [
            {"source_id": "concept:system", "relation": "contains", "target_id": "concept:management"},
            {"source_id": "concept:management", "relation": "contains", "target_id": "concept:mechanism"},
            {"source_id": "concept:mechanism", "relation": "contains", "target_id": "concept:shared"},
            {"source_id": "concept:management", "relation": "contains", "target_id": "concept:shared"},
            {"source_id": "concept:system", "relation": "depends_on", "target_id": "concept:management"},
            {"source_id": "concept:management", "relation": "depends_on", "target_id": "concept:system"},
        ]
        for number in range(21):
            node_id = f"concept:parent-{number:02d}"
            nodes.append(self.node(node_id, f"Parent {number:02d}"))
            edges.append({"source_id": node_id, "relation": "contains", "target_id": "concept:mechanism"})
        original_nodes = copy.deepcopy(nodes)
        original_edges = copy.deepcopy(edges)
        before = self.map_revision()

        result = plan_map_updates(
            self.index.semantic_map, "alpha", upsert_nodes=nodes, upsert_edges=edges,
        )

        self.assertTrue(result["ok"], result)
        self.assertTrue(result["structure_complete"], result)
        self.assertFalse(result["evidence_verified"], result)
        self.assertNotIn("valid", result)
        self.assertEqual(result["map_revision"], before)
        self.assertEqual(result["operation_counts"]["upsert_nodes"], 25)
        self.assertEqual(result["operation_counts"]["upsert_edges"], 27)
        self.assertEqual(result["evidence_references"], 0)
        self.assertEqual(len(result["batches"]), 2)
        self.assertEqual(result["batches"][0]["node_indices"], list(range(25)))
        self.assertEqual(result["batches"][0]["edge_indices"], [])
        self.assertEqual(result["batches"][1]["node_indices"], [])
        self.assertEqual(result["batches"][1]["edge_indices"], list(range(27)))
        self.assertEqual(result["batches"][1]["depends_on_batches"], [0])
        self.assertEqual(nodes, original_nodes)
        self.assertEqual(edges, original_edges)
        self.assertEqual(self.map_revision(), before)

    def test_33_evidence_owners_split_as_32_plus_1_without_deduplicating_path(self) -> None:
        preview = self.index.preview("alpha", "src/auth.py")
        token = preview["version_token"]
        reference = {"path": "src/auth.py", "version_token": token}
        nodes = [
            self.node(
                f"concept:evidence-{number:02d}", f"Evidence {number:02d}",
                state="confirmed", evidence=[reference],
            )
            for number in range(33)
        ]
        original = copy.deepcopy(nodes)
        before = self.map_revision()

        result = plan_map_updates(self.index.semantic_map, "alpha", upsert_nodes=nodes)

        self.assertTrue(result["ok"], result)
        self.assertEqual([batch["node_indices"] for batch in result["batches"]], [list(range(32)), [32]])
        self.assertEqual([batch["evidence_references"] for batch in result["batches"]], [32, 1])
        self.assertEqual([batch["unique_paths"] for batch in result["batches"]], [1, 1])
        self.assertEqual(result["unique_paths"], 1)
        self.assertEqual(result["validation_work"]["source_bytes_hashed"], 0)
        self.assertEqual(nodes, original)
        self.assertEqual(self.map_revision(), before)

    def test_single_owner_evidence_overflow_is_blocked_without_splitting(self) -> None:
        node = self.node(
            "concept:too-many-evidence", "Too many", state="confirmed",
            evidence=[{"path": "src/auth.py", "version_token": "unused"} for _ in range(33)],
        )

        result = plan_map_updates(self.index.semantic_map, "alpha", upsert_nodes=[node])

        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "invalid_evidence")
        self.assertEqual(result["errors"][0]["operation"], "upsert_nodes")
        self.assertEqual(result["errors"][0]["index"], 0)
        self.assertEqual(result["errors"][0]["evidence_references"], 33)
        self.assertEqual(result["batches"], [])
        self.assertNotIn("valid", result)

    def test_evidence_shape_token_and_duplicate_paths_are_checked_without_file_reads(self) -> None:
        malformed = plan_map_updates(
            self.index.semantic_map, "alpha",
            upsert_nodes=[self.node(
                "concept:malformed-evidence", "Malformed", evidence=[{}],
            )],
        )
        self.assertEqual(malformed["error"], "invalid_evidence")
        self.assertEqual(malformed["errors"][0]["evidence_index"], 0)
        self.assertFalse(malformed["structure_complete"])

        invalid_token = plan_map_updates(
            self.index.semantic_map, "alpha",
            upsert_nodes=[self.node(
                "concept:invalid-token", "Invalid token", state="confirmed",
                evidence=[{"path": "src/auth.py", "version_token": "not-a-token"}],
            )],
        )
        self.assertEqual(invalid_token["error"], "invalid_version_token")

        token = self.index.preview("alpha", "src/auth.py")["version_token"]
        duplicate_path = plan_map_updates(
            self.index.semantic_map, "alpha",
            upsert_nodes=[self.node(
                "concept:duplicate-path", "Duplicate path", state="confirmed",
                evidence=[
                    {"path": "src/auth.py", "version_token": token},
                    {"path": "src\\auth.py", "version_token": token},
                ],
            )],
        )
        self.assertEqual(duplicate_path["error"], "duplicate_evidence")
        self.assertEqual(duplicate_path["errors"][0]["evidence_index"], 1)
        self.assertFalse(duplicate_path["structure_complete"])

    def test_delete_input_is_explicitly_blocked(self) -> None:
        result = plan_map_updates(
            self.index.semantic_map, "alpha",
            upsert_nodes=[self.node("concept:kept", "Kept")],
            delete_node_ids=["concept:old"],
        )

        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "planner_delete_unsupported")
        self.assertEqual(result["errors"][0]["operation"], "delete_node_ids")
        self.assertEqual(result["errors"][0]["blocked_indices"], [0])
        self.assertEqual(result["batches"], [])

        conflict = plan_map_updates(
            self.index.semantic_map, "alpha",
            upsert_nodes=[self.node("concept:same-op", "Same operation")],
            delete_node_ids=["concept:same-op"],
        )
        self.assertEqual(conflict["error"], "conflicting_node_operations")
        self.assertEqual(conflict["errors"][0]["index"], 0)
        self.assertEqual(conflict["errors"][0]["upsert_index"], 0)

        edge_conflict = plan_map_updates(
            self.index.semantic_map, "alpha",
            upsert_nodes=[self.node("concept:edge-a", "A"), self.node("concept:edge-b", "B")],
            upsert_edges=[{
                "source_id": "concept:edge-a", "relation": "related_to", "target_id": "concept:edge-b",
            }],
            delete_edges=[{
                "source_id": "concept:edge-b", "relation": "related_to", "target_id": "concept:edge-a",
            }],
        )
        self.assertEqual(edge_conflict["error"], "conflicting_edge_operations")
        self.assertEqual(edge_conflict["errors"][0]["index"], 0)
        self.assertEqual(edge_conflict["errors"][0]["upsert_index"], 0)

    def test_duplicate_node_and_normalized_related_to_identity_are_blocked(self) -> None:
        duplicate_node = plan_map_updates(
            self.index.semantic_map, "alpha",
            upsert_nodes=[self.node("concept:same", "First"), self.node("concept:same", "Second")],
        )
        self.assertEqual(duplicate_node["error"], "duplicate_node_operation")
        self.assertEqual(duplicate_node["errors"][0]["index"], 1)
        self.assertEqual(duplicate_node["errors"][0]["duplicate_of_index"], 0)

        duplicate_edge = plan_map_updates(
            self.index.semantic_map, "alpha",
            upsert_nodes=[self.node("concept:a", "A"), self.node("concept:b", "B")],
            upsert_edges=[
                {"source_id": "concept:a", "relation": "related_to", "target_id": "concept:b"},
                {"source_id": "concept:b", "relation": "related_to", "target_id": "concept:a"},
            ],
        )
        self.assertEqual(duplicate_edge["error"], "duplicate_edge")
        self.assertEqual(duplicate_edge["errors"][0]["index"], 1)
        self.assertEqual(duplicate_edge["errors"][0]["duplicate_of_index"], 0)

    def test_missing_endpoint_contains_cycle_and_managed_edge_are_blocked(self) -> None:
        missing_endpoint = plan_map_updates(
            self.index.semantic_map, "alpha",
            upsert_nodes=[self.node("concept:entry", "Entry")],
            upsert_edges=[{
                "source_id": "concept:entry", "relation": "maps_to", "target_id": "file:not-present",
            }],
        )
        self.assertEqual(missing_endpoint["error"], "missing_endpoint")
        self.assertEqual(missing_endpoint["errors"][0]["index"], 0)

        cycle = plan_map_updates(
            self.index.semantic_map, "alpha",
            upsert_nodes=[self.node("concept:cycle-a", "A"), self.node("concept:cycle-b", "B")],
            upsert_edges=[
                {"source_id": "concept:cycle-a", "relation": "contains", "target_id": "concept:cycle-b"},
                {"source_id": "concept:cycle-b", "relation": "contains", "target_id": "concept:cycle-a"},
            ],
        )
        self.assertEqual(cycle["error"], "contains_cycle")
        self.assertEqual(cycle["errors"][0]["candidate_indices"], [0, 1])

        managed_edge = plan_map_updates(
            self.index.semantic_map, "alpha",
            upsert_edges=[{
                "source_id": project_node_id("alpha"), "relation": "contains", "target_id": self.file_id(),
            }],
        )
        self.assertEqual(managed_edge["error"], "managed_edge")
        self.assertEqual(managed_edge["errors"][0]["index"], 0)

    def test_existing_upsert_batch_limit_is_applied_without_losing_indices(self) -> None:
        nodes = [self.node(f"concept:chunk-{index:03d}", f"Chunk {index}") for index in range(51)]

        result = plan_map_updates(self.index.semantic_map, "alpha", upsert_nodes=nodes)

        self.assertTrue(result["ok"], result)
        self.assertEqual([len(batch["node_indices"]) for batch in result["batches"]], [50, 1])
        self.assertEqual(result["batches"][1]["node_indices"], [50])

    def test_input_and_snapshot_budgets_return_no_partial_plan(self) -> None:
        node = self.node("concept:budget", "Budget")
        with patch("project_preview.planner.MAX_PLAN_INPUT_BYTES", 8):
            input_limited = plan_map_updates(self.index.semantic_map, "alpha", upsert_nodes=[node])
        self.assertEqual(input_limited["error"], "plan_input_budget")
        self.assertFalse(input_limited["structure_complete"])
        self.assertEqual(input_limited["batches"], [])

        with patch("project_preview.planner.MAX_PLAN_GRAPH_ROWS", 0):
            snapshot_limited = plan_map_updates(self.index.semantic_map, "alpha", upsert_nodes=[node])
        self.assertEqual(snapshot_limited["error"], "plan_snapshot_limit")
        self.assertFalse(snapshot_limited["structure_complete"])
        self.assertEqual(snapshot_limited["batches"], [])

    def test_deeply_nested_non_json_input_returns_bounded_error(self) -> None:
        nested: list = []
        for _ in range(1_200):
            nested = [nested]
        node = self.node("concept:deep", "Deep")
        node["unexpected"] = nested

        result = plan_map_updates(self.index.semantic_map, "alpha", upsert_nodes=[node])

        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "invalid_input")
        self.assertFalse(result["structure_complete"])
        self.assertEqual(result["batches"], [])

    def test_database_lock_wait_is_bounded_by_planner_deadline(self) -> None:
        locker = sqlite3.connect(self.store.path, timeout=0.1, isolation_level=None)
        try:
            journal_mode = locker.execute("PRAGMA journal_mode=DELETE").fetchone()[0]
            self.assertEqual(str(journal_mode).casefold(), "delete")
            locker.execute("BEGIN EXCLUSIVE")
            started = time.monotonic()
            with patch("project_preview.planner.MAX_PLAN_SECONDS", 0.05):
                result = plan_map_updates(
                    self.index.semantic_map, "alpha",
                    upsert_nodes=[self.node("concept:locked", "Locked")],
                )
            elapsed = time.monotonic() - started
        finally:
            locker.rollback()
            locker.close()

        self.assertLess(elapsed, 1.0)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "plan_time_budget")
        self.assertFalse(result["structure_complete"])
        self.assertEqual(result["batches"], [])


if __name__ == "__main__":
    unittest.main()
