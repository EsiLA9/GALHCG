from __future__ import annotations

import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from project_preview.cli import _parser, create_runtime
from project_preview.index import ProjectIndex
from project_preview.registration import canonical_workspace_root, project_id_for_root
from project_preview.store import IndexStore


class DefaultDataDirTests(unittest.TestCase):
    def test_home_default_is_environment_stable_and_env_override_wins(self) -> None:
        # The default must not depend on LOCALAPPDATA, which Windows app sandboxes
        # redirect to per-package paths; otherwise entry points split into separate DBs.
        with patch.dict(os.environ, {"GALHCG_DATA_DIR": ""}):
            self.assertEqual(IndexStore.default_data_dir(), Path.home() / ".project-preview-mcp")
        with patch.dict(os.environ, {"GALHCG_DATA_DIR": r"D:\custom\galhcg-data"}):
            self.assertEqual(IndexStore.default_data_dir(), Path(r"D:\custom\galhcg-data"))
        with patch.dict(os.environ, {"LOCALAPPDATA": r"C:\redirected\local"}):
            with patch.dict(os.environ, {"GALHCG_DATA_DIR": ""}):
                self.assertEqual(IndexStore.default_data_dir(), Path.home() / ".project-preview-mcp")


class ProjectRegistrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.base = Path(self.temporary.name)
        self.root = self.base / "Workspace"
        self.root.mkdir()
        self.data_dir = self.base / "service-data"
        self.store = IndexStore(self.data_dir)
        self.index = ProjectIndex({}, self.store, allowed_roots=[self.base])

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_dry_run_is_read_only_and_formal_creation_is_empty_and_persistent(self) -> None:
        with self.store._connection() as connection:
            before = list(connection.iterdump())

        planned = self.index.initialize_project(str(self.root), "Workspace Display")
        self.assertTrue(planned["ok"], planned)
        self.assertTrue(planned["dry_run"])
        self.assertTrue(planned["would_create"])
        self.assertEqual(planned["project_id"], project_id_for_root(self.root.resolve()))
        self.assertEqual(self.index.project_ids(), [])
        with self.store._connection() as connection:
            self.assertEqual(list(connection.iterdump()), before)

        created = self.index.initialize_project(str(self.root), "Workspace Display", dry_run=False)
        self.assertTrue(created["ok"], created)
        self.assertTrue(created["created"])
        project_id = created["project_id"]
        self.assertEqual(self.index.list_files(project_id)["entries"], [])
        with self.store._connection() as connection:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM map_nodes WHERE project_id = ?", (project_id,)).fetchone()[0],
                1,
            )
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM files WHERE project_id = ?", (project_id,)).fetchone()[0], 0)

        reopened = ProjectIndex({}, IndexStore(self.data_dir), allowed_roots=[self.base])
        self.assertEqual(reopened.project_ids(), [project_id])
        status = reopened.status(project_id)
        self.assertTrue(status["ok"], status)
        self.assertEqual(status["projects"][0]["display_name"], "Workspace Display")

    def test_existing_default_root_is_reused_without_touching_its_graph(self) -> None:
        self.store.register_project("default", self.root)
        with self.store._connection() as connection:
            before = {
                table: connection.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()
                for table in ("map_nodes", "map_edges", "node_evidence", "edge_evidence", "node_freshness", "edge_freshness")
            }
            revision = connection.execute(
                "SELECT map_revision FROM projects WHERE project_id='default'"
            ).fetchone()[0]

        result = self.index.initialize_project(str(self.root), "A different requested name", dry_run=False)
        self.assertTrue(result["ok"], result)
        self.assertFalse(result["created"])
        self.assertEqual(result["project_id"], "default")
        self.assertEqual(result["display_name"], "Workspace")
        with self.store._connection() as connection:
            for table, rows in before.items():
                self.assertEqual(connection.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall(), rows)
            self.assertEqual(
                connection.execute("SELECT map_revision FROM projects WHERE project_id='default'").fetchone()[0],
                revision,
            )

    def test_name_nested_and_service_data_directory_conflicts_are_explicit(self) -> None:
        first = self.index.initialize_project(str(self.root), "Shared Name", dry_run=False)
        self.assertTrue(first["ok"], first)

        other = self.base / "other"
        other.mkdir()
        collision = self.index.initialize_project(str(other), "shared name")
        self.assertEqual(collision["error"], "name_conflict")

        nested = self.root / "nested"
        nested.mkdir()
        nested_result = self.index.initialize_project(str(nested), "Nested Root")
        self.assertEqual(nested_result["error"], "nested_project")

        data_child = self.data_dir / "project"
        data_child.mkdir(parents=True)
        data_overlap = self.index.initialize_project(str(data_child), "Data Directory")
        self.assertEqual(data_overlap["error"], "data_directory_conflict")

        with self.store._connection() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM projects").fetchone()[0], 1)

    def test_parallel_initialization_is_idempotent(self) -> None:
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(
                pool.map(
                    lambda _: self.index.initialize_project(str(self.root), "Concurrent", dry_run=False),
                    range(6),
                )
            )
        self.assertTrue(all(result["ok"] for result in results), results)
        self.assertEqual({result["project_id"] for result in results}, {project_id_for_root(self.root.resolve())})
        self.assertEqual(sum(bool(result["created"]) for result in results), 1)
        self.assertEqual(self.store.configured_project_ids(), [project_id_for_root(self.root.resolve())])

    def test_registry_excludes_survive_restart_and_other_process_updates(self) -> None:
        private = self.root / "private"
        private.mkdir()
        (private / "secret.txt").write_text("private", encoding="utf-8")
        (self.root / "public.txt").write_text("public", encoding="utf-8")
        created = self.index.initialize_project(
            str(self.root), "Excludes", dry_run=False, excludes=["private/"]
        )
        self.assertTrue(created["ok"], created)
        project_id = created["project_id"]
        other = ProjectIndex({}, IndexStore(self.data_dir), allowed_roots=[self.base])
        project_object = other.projects[project_id]
        self.assertTrue(other.refresh(project_id)["ok"])
        self.assertEqual(
            [item["path"] for item in other.list_files(project_id)["entries"]],
            ["public.txt"],
        )

        with self.store._connection() as connection:
            connection.execute(
                "UPDATE projects SET excludes_json=? WHERE project_id=?",
                (json.dumps(["public.txt"], separators=(",", ":")), project_id),
            )
        diagnostics = other.sync_projects()
        self.assertEqual(diagnostics["added_project_count"], 0)
        self.assertIs(other.projects[project_id], project_object)
        self.assertTrue(other.refresh(project_id)["ok"])
        self.assertEqual(
            [item["path"] for item in other.list_files(project_id)["entries"]],
            ["private/secret.txt"],
        )

    def test_root_requires_explicit_absolute_path_and_rejects_links(self) -> None:
        with self.assertRaises(ValueError):
            canonical_workspace_root("relative-root")
        link = self.base / "workspace-link"
        try:
            link.symlink_to(self.root, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("directory symlinks are unavailable in this environment")
        with self.assertRaises(ValueError):
            canonical_workspace_root(link)

    def test_legacy_duplicate_root_ids_are_all_rejected_during_sync(self) -> None:
        with self.store._connection() as connection:
            for project_id in ("legacy-a", "legacy-b"):
                connection.execute(
                    "INSERT INTO projects(project_id, root, root_key, created_at, display_name, excludes_json) "
                    "VALUES (?, ?, ?, 'legacy', ?, '[]')",
                    (project_id, str(self.root), self.store._root_key(self.root), project_id),
                )
        index = ProjectIndex({}, self.store, allowed_roots=[self.base])
        self.assertEqual(index.project_ids(), [])
        diagnostics = index.sync_projects()
        self.assertEqual(diagnostics["conflict_count"], 2)
        self.assertEqual(
            {item["error"] for item in diagnostics["conflicts"]},
            {"ambiguous_root"},
        )

    def test_registry_only_runtime_loads_only_projects_under_explicit_allow_root(self) -> None:
        target = self.base / "External Workspace"
        outside = self.base / "Unapproved Workspace"
        target.mkdir()
        outside.mkdir()
        self.store.register_project("target-project", target)
        self.store.register_project("outside-project", outside)

        parser = _parser(prog="test-ui", description="test")
        args = parser.parse_args([
            "--registry-only",
            "--allow-root", str(target),
            "--data-dir", str(self.data_dir),
        ])
        _projects, _store, runtime_index = create_runtime(args, parser)

        self.assertEqual(runtime_index.project_ids(), ["target-project"])
        diagnostics = runtime_index.sync_projects()
        self.assertEqual(diagnostics["unavailable_count"], 1)
        self.assertEqual(diagnostics["unavailable"][0]["project_id"], "outside-project")


if __name__ == "__main__":
    unittest.main()
