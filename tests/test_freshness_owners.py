from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from project_preview.filesystem import ProjectFiles
from project_preview.index import ProjectIndex
from project_preview.readonly_maintenance import MAX_OUTPUT_BYTES
from project_preview.store import IndexStore


class FreshnessOwnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.root = self.base / "alpha"
        (self.root / "src").mkdir(parents=True)
        (self.root / "src" / "proof.py").write_text("value = 1\n", encoding="utf-8")
        self.project = ProjectFiles(self.root)
        self.store = IndexStore(self.base / "service-data")
        self.store.register_project("alpha", self.root)
        self.index = ProjectIndex({"alpha": self.project}, self.store)
        self.assertTrue(self.index.refresh("alpha")["ok"])

    def tearDown(self) -> None:
        self.temp.cleanup()

    @staticmethod
    def node(node_id: str, name: str, *, evidence=None) -> dict[str, object]:
        return {
            "id": node_id,
            "type": "Concept",
            "name": name,
            "summary": "",
            "aliases": [],
            "state": "confirmed" if evidence else "tentative",
            "lifecycle": "implemented",
            "evidence": evidence or [],
        }

    def _coverage_index(self, project_id: str) -> ProjectIndex:
        root = self.base / project_id
        root.mkdir()
        project = ProjectFiles(root)
        store = IndexStore(self.base / f"service-{project_id}")
        store.register_project(project_id, root)
        index = ProjectIndex({project_id: project}, store)
        self.assertTrue(index.refresh(project_id)["ok"])
        saved = index.update_map(
            project_id,
            upsert_nodes=[
                self.node(f"concept:{project_id}-left", "Left"),
                self.node(f"concept:{project_id}-right", "Right"),
            ],
            upsert_edges=[{
                "source_id": f"concept:{project_id}-left",
                "relation": "related_to",
                "target_id": f"concept:{project_id}-right",
            }],
        )
        self.assertTrue(saved["ok"], saved)
        return index

    def test_latest_observation_at_handles_node_only_edge_only_both_and_neither(self) -> None:
        for mode in ("neither", "node", "edge", "both"):
            with self.subTest(observations=mode):
                index = self._coverage_index(f"freshness-{mode}")
                project_id = f"freshness-{mode}"
                node_id = f"concept:{project_id}-left"
                with index.store._connection() as connection:
                    edge_id = connection.execute(
                        "SELECT edge_id FROM map_edges WHERE project_id=? AND managed=0",
                        (project_id,),
                    ).fetchone()[0]
                observed = []
                if mode in {"node", "both"}:
                    observed.append(index.verify_freshness(project_id, "node", node_id)["freshness"]["observed_at"])
                if mode in {"edge", "both"}:
                    observed.append(index.verify_freshness(project_id, "edge", edge_id)["freshness"]["observed_at"])
                summary = index.status(project_id)["projects"][0]["semantic_map"]["freshness"]
                self.assertEqual(summary["latest_observation_at"], max(observed) if observed else None)

    def test_owner_pages_classify_saved_states_and_detect_observation_changes(self) -> None:
        preview = self.index.preview("alpha", "src/proof.py")
        self.assertTrue(preview["ok"], preview)
        saved = self.index.update_map(
            "alpha",
            upsert_nodes=[
                self.node("concept:with-evidence", "With evidence", evidence=[{
                    "path": "src/proof.py", "version_token": preview["version_token"],
                }]),
                self.node("concept:no-evidence", "No evidence"),
            ],
            upsert_edges=[{
                "source_id": "concept:with-evidence",
                "relation": "related_to",
                "target_id": "concept:no-evidence",
            }],
        )
        self.assertTrue(saved["ok"], saved)
        with self.store._connection() as connection:
            edge_id = connection.execute(
                "SELECT edge_id FROM map_edges WHERE project_id='alpha' AND managed=0"
            ).fetchone()[0]
            revision_before = connection.execute(
                "SELECT map_revision FROM projects WHERE project_id='alpha'"
            ).fetchone()[0]
        rows_before = self.index.status("alpha")["projects"][0]["semantic_map"]["freshness"]
        self.assertEqual(rows_before["unchecked_owner_count"], 3)
        coverage = self.index.status("alpha")["projects"][0]["semantic_map"]
        self.assertEqual(
            coverage["semantic_node_count"] + coverage["semantic_edge_count"],
            rows_before["unchecked_owner_count"],
        )

        first = self.index.list_freshness_owners("alpha", observation_status="unchecked", limit=1)
        self.assertTrue(first["ok"], first)
        self.assertEqual(first["total_owners"], 3)
        self.assertTrue(first["next_cursor"], first)
        pages = [first]
        while pages[-1]["next_cursor"]:
            page = self.index.list_freshness_owners("alpha", cursor=pages[-1]["next_cursor"])
            self.assertTrue(page["ok"], page)
            pages.append(page)
        all_unchecked = [entry for page in pages for entry in page["entries"]]
        self.assertTrue(pages[-1]["complete"], pages[-1])
        self.assertEqual(len({entry["owner_id"] for entry in all_unchecked}), 3)
        by_id = {entry["owner_id"]: entry for entry in all_unchecked}
        self.assertEqual(by_id["concept:with-evidence"]["observation_state"], "never_checked")
        self.assertEqual(by_id["concept:with-evidence"]["evidence_count"], 1)
        self.assertEqual(by_id["concept:no-evidence"]["observation_state"], "no_evidence")
        self.assertEqual(by_id[edge_id]["observation_state"], "no_evidence")
        rows_after = self.index.status("alpha")["projects"][0]["semantic_map"]["freshness"]
        self.assertEqual(rows_after["unchecked_owner_count"], rows_before["unchecked_owner_count"])

        fresh = self.index.verify_freshness("alpha", "node", "concept:with-evidence")
        unknown = self.index.verify_freshness("alpha", "node", "concept:no-evidence")
        self.assertEqual(fresh["freshness"]["status"], "fresh")
        self.assertEqual(unknown["freshness"]["status"], "unknown")
        self.assertEqual(unknown["freshness"]["reason"], "no_evidence")
        all_list = self.index.list_freshness_owners("alpha")
        summary = self.index.status("alpha")["projects"][0]["semantic_map"]["freshness"]
        status_counts = {
            status: sum(entry["observation_status"] == status for entry in all_list["entries"])
            for status in ("fresh", "stale", "unknown", "unchecked")
        }
        self.assertEqual(status_counts["fresh"], summary["last_observed_fresh_owner_count"])
        self.assertEqual(status_counts["stale"], summary["known_stale_owner_count"])
        self.assertEqual(status_counts["unknown"], summary["last_observed_unknown_owner_count"])
        self.assertEqual(status_counts["unchecked"], summary["unchecked_owner_count"])
        fresh_list = self.index.list_freshness_owners("alpha", observation_status="fresh")
        self.assertEqual([entry["owner_id"] for entry in fresh_list["entries"]], ["concept:with-evidence"])
        unknown_list = self.index.list_freshness_owners("alpha", observation_status="unknown")
        self.assertTrue(any(
            entry["owner_id"] == "concept:no-evidence" and entry["reason"] == "no_evidence"
            and not entry["complete"]
            for entry in unknown_list["entries"]
        ))

        with self.store._connection() as connection:
            revision_after_verify = connection.execute(
                "SELECT map_revision FROM projects WHERE project_id='alpha'"
            ).fetchone()[0]
        self.assertEqual(revision_after_verify, revision_before)
        changed = self.index.list_freshness_owners("alpha", cursor=first["next_cursor"])
        self.assertEqual(changed.get("error"), "stale_cursor", changed)
        self.assertEqual(changed["change_reason"], "freshness_observations_changed")

        stable_cursor = self.index.list_freshness_owners("alpha", observation_status="all", limit=1)
        self.assertTrue(stable_cursor["next_cursor"], stable_cursor)
        with self.store._connection() as connection:
            observed_at = connection.execute(
                "SELECT observed_at FROM node_freshness WHERE project_id='alpha' AND node_id='concept:with-evidence'"
            ).fetchone()[0]
            connection.execute(
                "UPDATE node_freshness SET reason='diagnostic_change', stale_paths_json='[\"src/proof.py\"]' "
                "WHERE project_id='alpha' AND node_id='concept:with-evidence'"
            )
            unchanged_at = connection.execute(
                "SELECT observed_at FROM node_freshness WHERE project_id='alpha' AND node_id='concept:with-evidence'"
            ).fetchone()[0]
        self.assertEqual(unchanged_at, observed_at)
        changed_fields = self.index.list_freshness_owners("alpha", cursor=stable_cursor["next_cursor"])
        self.assertEqual(changed_fields["error"], "stale_cursor")
        self.assertEqual(changed_fields["change_reason"], "freshness_observations_changed")

    def test_current_no_evidence_is_not_misreported_as_a_cached_fresh_check(self) -> None:
        preview = self.index.preview("alpha", "src/proof.py")
        saved = self.index.update_map(
            "alpha",
            upsert_nodes=[self.node("concept:cleared", "Evidence cleared", evidence=[{
                "path": "src/proof.py", "version_token": preview["version_token"],
            }])],
        )
        self.assertTrue(saved["ok"], saved)
        checked = self.index.verify_freshness("alpha", "node", "concept:cleared")
        self.assertEqual(checked["freshness"]["status"], "fresh")
        with self.store._connection() as connection:
            connection.execute(
                "DELETE FROM node_evidence WHERE project_id='alpha' AND node_id='concept:cleared'"
            )
        row = next(
            entry for entry in self.index.list_freshness_owners("alpha", observation_status="fresh")["entries"]
            if entry["owner_id"] == "concept:cleared"
        )
        self.assertEqual(row["observation_status"], "fresh")
        self.assertEqual(row["current_evidence_state"], "no_evidence")
        self.assertFalse(row["has_evidence"])
        self.assertFalse(row["evidence_count_matches_observation"])
        self.assertTrue(row["saved_observation_complete"])
        self.assertFalse(row["complete"])
        self.assertTrue(row["observation_is_cached"])

    def test_partial_unknown_evidence_coverage_is_reported_as_incomplete(self) -> None:
        paths = []
        for number in range(21):
            relative = f"src/partial-{number:02d}.txt"
            (self.root / relative).write_text(f"partial {number}\n", encoding="utf-8")
            paths.append(relative)
        self.assertTrue(self.index.refresh("alpha", "src")["ok"])
        evidence = [
            {"path": path, "version_token": self.index.preview("alpha", path)["version_token"]}
            for path in paths
        ]
        saved = self.index.update_map(
            "alpha",
            upsert_nodes=[self.node("concept:partial", "Partial evidence", evidence=evidence)],
        )
        self.assertTrue(saved["ok"], saved)
        checked = self.index.verify_freshness("alpha", "node", "concept:partial")
        self.assertEqual(checked["freshness"]["status"], "unknown")
        self.assertFalse(checked["freshness"]["complete"])
        owner = next(
            entry for entry in self.index.list_freshness_owners("alpha", observation_status="unknown")["entries"]
            if entry["owner_id"] == "concept:partial"
        )
        self.assertEqual(owner["reason"], "check_incomplete")
        self.assertEqual(owner["checked_files"], 20)
        self.assertEqual(owner["total_files"], 21)
        self.assertFalse(owner["complete"])

    def test_owner_output_budget_includes_baseline_cursor_and_page_state(self) -> None:
        saved = self.index.update_map(
            "alpha",
            upsert_nodes=[self.node(f"concept:large-{number}", f"Large {number}") for number in range(3)],
        )
        self.assertTrue(saved["ok"], saved)
        huge_stale_paths = json.dumps(
            [f"src/{number:03d}-" + "x" * 900 for number in range(24)],
        )
        with self.store._connection() as connection:
            for number in range(3):
                connection.execute(
                    "INSERT INTO node_freshness(project_id,node_id,status,observed_at,stale_paths_json,"
                    "checked_files,total_files,bytes_hashed,reason) VALUES(?,?,?,?,?,0,24,0,NULL)",
                    ("alpha", f"concept:large-{number}", "stale", "2026-10-01T00:00:00Z", huge_stale_paths),
                )
        result = self.index.list_freshness_owners("alpha", observation_status="stale", limit=3)
        self.assertTrue(result["ok"], result)
        encoded_size = len(json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        self.assertLessEqual(encoded_size, MAX_OUTPUT_BYTES)
        self.assertTrue(result["output_limited"])
        self.assertTrue(result["truncated"])
        self.assertEqual(result["stop_reason"], "output_budget")
        self.assertEqual(result["returned_owners"], len(result["entries"]))

    def test_readonly_owner_query_does_not_repair_secret_and_bounds_rows_and_lock_wait(self) -> None:
        with self.store._connection() as connection:
            secret = connection.execute(
                "SELECT version_secret FROM map_metadata WHERE singleton=1"
            ).fetchone()[0]
            connection.execute("DELETE FROM map_metadata WHERE singleton=1")
        missing_secret = self.index.list_freshness_owners("alpha")
        self.assertFalse(missing_secret["ok"])
        self.assertEqual(missing_secret["error"], "map_store_error")
        with self.store._connection() as connection:
            self.assertIsNone(connection.execute(
                "SELECT 1 FROM map_metadata WHERE singleton=1"
            ).fetchone())
            connection.execute(
                "INSERT INTO map_metadata(singleton,version_secret) VALUES(1,?)", (secret,)
            )

        with patch("project_preview.readonly_maintenance.MAX_READ_ROWS", 0):
            row_limited = self.index.list_freshness_owners("alpha")
        self.assertEqual(row_limited["error"], "maintenance_query_budget_exceeded")
        self.assertEqual(row_limited["stop_reason"], "row_budget")

        # In rollback-journal mode an exclusive writer blocks the first metadata read.
        with self.store._connection() as connection:
            connection.execute("PRAGMA journal_mode=DELETE")
        locker = self.store._connect()
        locker.execute("BEGIN EXCLUSIVE")
        try:
            with patch("project_preview.readonly_maintenance.MAX_READ_SECONDS", 0.05):
                started = time.monotonic()
                blocked = self.index.list_freshness_owners("alpha")
                elapsed = time.monotonic() - started
        finally:
            locker.rollback()
            locker.close()
        self.assertLess(elapsed, 0.5)
        self.assertEqual(blocked["error"], "maintenance_query_budget_exceeded")
        self.assertEqual(blocked["stop_reason"], "lock_wait_budget")


if __name__ == "__main__":
    unittest.main()
