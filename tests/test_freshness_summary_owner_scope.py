from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from project_preview.filesystem import ProjectFiles
from project_preview.index import ProjectIndex
from project_preview.store import IndexStore


class FreshnessSummaryOwnerScopeTests(unittest.TestCase):
    def test_nonsemantic_saved_observations_do_not_change_semantic_summary(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            root = base / "project"
            source = root / "src" / "main.py"
            source.parent.mkdir(parents=True)
            source.write_text("print('temporary fixture')\n", encoding="utf-8")
            store = IndexStore(base / "service-data")
            store.register_project("alpha", root, name="Freshness summary fixture")
            index = ProjectIndex({"alpha": ProjectFiles(root)}, store)
            self.assertTrue(index.refresh("alpha")["ok"])
            file_id = index.resolve_paths("alpha", ["src/main.py"])["results"][0]["node_id"]
            saved = index.update_map(
                "alpha",
                upsert_nodes=[
                    {"id": "concept:summary-left", "type": "Concept", "name": "Left", "summary": "",
                     "state": "tentative", "lifecycle": "implemented", "evidence": []},
                    {"id": "concept:summary-right", "type": "Concept", "name": "Right", "summary": "",
                     "state": "tentative", "lifecycle": "implemented", "evidence": []},
                ],
                upsert_edges=[{
                    "source_id": "concept:summary-left", "relation": "related_to",
                    "target_id": "concept:summary-right",
                }],
            )
            self.assertTrue(saved["ok"], saved)
            with store._connection() as connection:
                project_id = connection.execute(
                    "SELECT node_id FROM map_nodes WHERE project_id='alpha' AND type='Project'"
                ).fetchone()[0]
                managed_edge_id = connection.execute(
                    "SELECT edge_id FROM map_edges WHERE project_id='alpha' AND managed=1 LIMIT 1"
                ).fetchone()[0]
                semantic_edge_id = connection.execute(
                    "SELECT edge_id FROM map_edges WHERE project_id='alpha' AND managed=0 LIMIT 1"
                ).fetchone()[0]

            for owner_type, owner_id in (
                ("node", "concept:summary-left"),
                ("node", "concept:summary-right"),
                ("edge", semantic_edge_id),
            ):
                checked = index.verify_freshness("alpha", owner_type, owner_id)
                self.assertTrue(checked["ok"], checked)
                self.assertEqual(checked["freshness"]["status"], "unknown")

            # These rows model cached legacy observations attached to service-managed
            # Project/File owners. The owner list and coverage summary intentionally
            # expose semantic owners only.
            legacy_observed_at = "9999-01-01T00:00:00Z"
            with store._connection() as connection:
                for node_id in (project_id, file_id):
                    connection.execute(
                        "INSERT INTO node_freshness(project_id,node_id,status,observed_at,stale_paths_json,"
                        "checked_files,total_files,bytes_hashed,reason) VALUES(?,?,?,?,?,0,0,0,NULL)",
                        ("alpha", node_id, "stale", legacy_observed_at, "[]"),
                    )
                connection.execute(
                    "INSERT INTO edge_freshness(project_id,edge_id,status,observed_at,stale_paths_json,"
                    "checked_files,total_files,bytes_hashed,reason) VALUES(?,?,?,?,?,0,0,0,NULL)",
                    ("alpha", managed_edge_id, "stale", legacy_observed_at, "[]"),
                )

            owners = index.list_freshness_owners("alpha", observation_status="all")
            self.assertTrue(owners["ok"], owners)
            self.assertEqual(owners["total_owners"], 3)
            summary = index.status("alpha")["projects"][0]["semantic_map"]["freshness"]
            observed = [entry["observed_at"] for entry in owners["entries"] if entry["observed_at"]]
            self.assertEqual(summary["known_stale_owner_count"], 0)
            self.assertEqual(summary["last_observed_unknown_owner_count"], 3)
            self.assertEqual(summary["last_observed_fresh_owner_count"], 0)
            self.assertEqual(summary["unchecked_owner_count"], 0)
            self.assertEqual(summary["latest_observation_at"], max(observed))
            self.assertNotEqual(summary["latest_observation_at"], legacy_observed_at)


if __name__ == "__main__":
    unittest.main()
