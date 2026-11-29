from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from project_preview.filesystem import ProjectFiles
from project_preview.index import ProjectIndex
from project_preview.progressive_health import ProgressiveHealth
from project_preview.store import IndexStore


class ProgressiveHealthTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.base = Path(self.temporary.name)
        self.root = self.base / "project"
        self.root.mkdir()
        (self.root / "src").mkdir()
        (self.root / "src" / "main.py").write_text("def run():\n    return 1\n", encoding="utf-8")
        self.store = IndexStore(self.base / "service-data")
        self.store.register_project("alpha", self.root, name="Alpha")
        self.project = ProjectFiles(self.root)
        self.index = ProjectIndex({"alpha": self.project}, self.store)
        self.assertTrue(self.index.refresh("alpha")["ok"])
        self.health = ProgressiveHealth(self.index)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def revision(self) -> int:
        with self.store._connection() as connection:
            return int(connection.execute(
                "SELECT map_revision FROM projects WHERE project_id='alpha'"
            ).fetchone()[0])

    def test_default_summary_uses_saved_snapshot_without_sync_or_file_reads(self) -> None:
        revision = self.revision()
        with patch.object(self.index, "sync_projects", side_effect=AssertionError("registry sync")), \
             patch.object(self.project, "compute_version_token", side_effect=AssertionError("file hash")), \
             patch.object(self.project, "_path_for", side_effect=AssertionError("filesystem path")):
            result = self.health.health("alpha")

        self.assertTrue(result["ok"], result)
        self.assertTrue(result["read_only"])
        self.assertEqual(result["source"], "saved_database_snapshot")
        self.assertEqual(result["snapshot"]["map_revision"], revision)
        self.assertEqual(result["snapshot"]["manifest_entries"]["file"], 1)
        self.assertFalse(result["observation"]["current_disk_checked"])
        self.assertFalse(result["observation"]["freshness_checked"])
        self.assertEqual(self.revision(), revision)

    def test_density_is_a_bounded_saved_graph_summary(self) -> None:
        result = self.health.health("alpha", check="density")
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["read_only"])
        self.assertEqual(result["semantic_node_count"], 0)
        self.assertEqual(result["semantic_edge_count"], 0)
        self.assertEqual(result["highest_degree_nodes"], [])
        self.assertEqual(result["top_nodes_limit"], 10)

    def test_explicit_changed_check_is_labeled_and_does_not_write_freshness(self) -> None:
        token = self.index.preview("alpha", "src/main.py")["version_token"]
        file_id = self.index.resolve_paths("alpha", ["src/main.py"])["results"][0]["node_id"]
        seeded = self.index.update_map(
            "alpha",
            upsert_nodes=[{
                "id": "concept:health-check", "type": "Concept", "name": "Health check",
                "state": "confirmed", "evidence": [{"path": "src/main.py", "version_token": token}],
            }],
            upsert_edges=[{
                "source_id": "concept:health-check", "relation": "maps_to", "target_id": file_id,
                "evidence": [{"path": "src/main.py", "version_token": token}],
            }],
        )
        self.assertTrue(seeded["ok"], seeded)
        with self.store._connection() as connection:
            before_nodes = int(connection.execute("SELECT COUNT(*) FROM node_freshness").fetchone()[0])
            before_edges = int(connection.execute("SELECT COUNT(*) FROM edge_freshness").fetchone()[0])
        result = self.health.health("alpha", check="changed", path="src/main.py", include_unchanged=True)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["health_check"], "changed")
        self.assertEqual(result["cost_profile"], "bounded_current_content_check")
        self.assertTrue(result["read_only"])
        with self.store._connection() as connection:
            after_nodes = int(connection.execute("SELECT COUNT(*) FROM node_freshness").fetchone()[0])
            after_edges = int(connection.execute("SELECT COUNT(*) FROM edge_freshness").fetchone()[0])
        self.assertEqual((after_nodes, after_edges), (before_nodes, before_edges))

    def test_check_specific_options_are_required_and_scoped(self) -> None:
        missing_moves = self.health.health("alpha", check="migration")
        self.assertFalse(missing_moves["ok"], missing_moves)
        wrong_option = self.health.health("alpha", check="quality", moves=[])
        self.assertFalse(wrong_option["ok"], wrong_option)
        self.assertEqual(wrong_option["error"], "invalid_input")
        self.assertTrue(self.health.health(
            "alpha", check="refresh_history", limit=1, offset=0,
        )["ok"])

    def test_quality_and_inventory_delegate_to_existing_read_only_services(self) -> None:
        quality = self.health.health("alpha", check="quality", directory="src", limit=1)
        self.assertTrue(quality["ok"], quality)
        self.assertEqual(quality["health_check"], "quality")
        self.assertTrue(quality["read_only"])
        inventory = self.health.health("alpha", check="inventory", directory="src", selection="all", limit=1)
        self.assertTrue(inventory["ok"], inventory)
        self.assertEqual(inventory["health_check"], "inventory")
        self.assertEqual(inventory["source"], "saved_manifest_and_graph")


if __name__ == "__main__":
    unittest.main()
