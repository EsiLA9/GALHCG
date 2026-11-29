from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from project_preview.export_map_markdown import read_graph_snapshot, render_graph_markdown


class LifecycleExportTests(unittest.TestCase):
    def test_old_snapshot_without_lifecycle_still_renders(self) -> None:
        snapshot = {
            "project": {"project_id": "app"},
            "nodes": [{
                "node_id": "concept:legacy",
                "type": "Concept",
                "name": "Legacy concept",
                "path": None,
                "summary": "Kept from an older snapshot.",
                "aliases": [],
                "state": "confirmed",
                "created_at": None,
                "updated_at": None,
                "evidence": [],
            }],
            "edges": [],
            "files": [],
            "latest_refresh": None,
            "schema_version": 7,
            "node_evidence_count": 0,
            "edge_evidence_count": 0,
        }

        markdown = render_graph_markdown(snapshot)

        self.assertIn("| 依据状态 | 生命周期 |", markdown)
        self.assertIn("未标注", markdown)
        self.assertIn("Legacy concept", markdown)

    def test_legacy_database_without_lifecycle_column_reads_as_unspecified(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            database = Path(temp_dir) / "legacy.sqlite3"
            connection = sqlite3.connect(database)
            try:
                connection.executescript(
                    """
                    CREATE TABLE projects (
                        project_id TEXT PRIMARY KEY, root TEXT, created_at TEXT
                    );
                    CREATE TABLE map_nodes (
                        project_id TEXT, node_id TEXT, type TEXT, path TEXT, name TEXT,
                        summary TEXT, aliases_json TEXT, state TEXT, managed INTEGER,
                        created_at TEXT, updated_at TEXT, PRIMARY KEY (project_id, node_id)
                    );
                    CREATE TABLE map_edges (
                        project_id TEXT, edge_id TEXT, source_id TEXT, relation TEXT,
                        target_id TEXT, managed INTEGER, created_at TEXT, updated_at TEXT,
                        PRIMARY KEY (project_id, edge_id)
                    );
                    CREATE TABLE node_evidence (
                        project_id TEXT, node_id TEXT, file_path TEXT, created_at TEXT
                    );
                    CREATE TABLE edge_evidence (
                        project_id TEXT, edge_id TEXT, file_path TEXT, created_at TEXT
                    );
                    CREATE TABLE files (
                        project_id TEXT, path TEXT, type TEXT, size INTEGER,
                        mtime_ns INTEGER, indexed_at TEXT
                    );
                    CREATE TABLE refresh_runs (
                        project_id TEXT, refresh_id TEXT, scope TEXT, status TEXT,
                        started_at TEXT, finished_at TEXT, file_count INTEGER,
                        directory_count INTEGER, error_code TEXT
                    );
                    CREATE TABLE schema_meta (singleton INTEGER PRIMARY KEY, schema_version INTEGER);
                    INSERT INTO projects VALUES ('app', '/work/app', '2026-01-01T00:00:00Z');
                    INSERT INTO map_nodes VALUES (
                        'app', 'concept:legacy', 'Concept', NULL, 'Legacy concept',
                        'Older stored node.', '[]', 'confirmed', 0,
                        '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'
                    );
                    INSERT INTO schema_meta VALUES (1, 7);
                    """
                )
                connection.commit()
            finally:
                connection.close()

            snapshot = read_graph_snapshot(database, "app")
            markdown = render_graph_markdown(snapshot)

        self.assertEqual(snapshot["nodes"][0]["lifecycle"], "unspecified")
        self.assertIn("Legacy concept", markdown)
        self.assertIn("未标注", markdown)

    def test_export_shows_lifecycle_and_directed_proposal_relation(self) -> None:
        snapshot = {
            "project": {"project_id": "app"},
            "nodes": [
                {
                    "node_id": "concept:proposal", "type": "Concept", "path": None,
                    "name": "Proposal", "summary": "A proposed mechanism.",
                    "aliases": [], "state": "confirmed", "lifecycle": "proposed",
                    "created_at": None, "updated_at": None, "evidence": [],
                },
                {
                    "node_id": "concept:implementation", "type": "Concept", "path": None,
                    "name": "System", "summary": "Current implementation.",
                    "aliases": [], "state": "confirmed", "lifecycle": "implemented",
                    "created_at": None, "updated_at": None, "evidence": [],
                },
            ],
            "edges": [{
                "edge_id": "edge:proposal-system", "source_id": "concept:proposal",
                "relation": "proposes_for", "target_id": "concept:implementation",
                "source_name": "Proposal", "target_name": "System", "roles": [],
                "managed": 0, "created_at": None, "updated_at": None, "evidence": [],
            }],
            "files": [],
            "latest_refresh": None,
            "schema_version": 8,
            "node_evidence_count": 0,
            "edge_evidence_count": 0,
        }

        markdown = render_graph_markdown(snapshot)

        self.assertIn("提案（未实施）", markdown)
        self.assertIn("已实施", markdown)
        self.assertIn("confirmed", markdown)
        self.assertIn("n001 -->|提案/历史关联到现行实现| n002", markdown)
        self.assertIn("`proposes_for`", markdown)


if __name__ == "__main__":
    unittest.main()
