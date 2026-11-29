from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from project_preview.launcher import LauncherSelectionError, select_frontend_project
from project_preview.registration import root_key


class FrontendLauncherTests(unittest.TestCase):
    def _database(self, data_dir: Path, rows: list[tuple[str, Path, str]]) -> Path:
        data_dir.mkdir(parents=True, exist_ok=True)
        database = data_dir / "project-preview.sqlite3"
        connection = sqlite3.connect(database)
        try:
            connection.execute(
                "CREATE TABLE projects ("
                "project_id TEXT PRIMARY KEY, root TEXT, root_key TEXT, display_name TEXT)"
            )
            connection.executemany(
                "INSERT INTO projects(project_id, root, root_key, display_name) VALUES (?, ?, ?, ?)",
                [(project_id, str(root), root_key(root), name) for project_id, root, name in rows],
            )
            connection.commit()
        finally:
            connection.close()
        return database

    def test_empty_or_missing_registry_uses_explicit_galhcg_identity_without_writing(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(temp_dir)
            root = base / "GALHCG"
            root.mkdir()
            data_dir = base / "empty-registry"

            selection = select_frontend_project(root, data_dir)

            self.assertEqual(selection.project_id, "galhcg")
            self.assertFalse(selection.reused_existing)
            self.assertFalse(data_dir.exists())

    def test_new_project_id_can_be_selected_for_a_second_explicit_root(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(temp_dir)
            root = base / "ExampleProgram"
            root.mkdir()
            data_dir = base / "empty-registry"

            selection = select_frontend_project(root, data_dir, new_project_id="exampleprogram")

            self.assertEqual(selection.project_id, "exampleprogram")
            self.assertFalse(selection.reused_existing)
            self.assertFalse(data_dir.exists())

    def test_exact_legacy_default_root_is_reused_read_only(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(temp_dir)
            root = base / "GALHCG"
            root.mkdir()
            data_dir = base / "data"
            database = self._database(data_dir, [("default", root, "Old GALHCG")])
            before = database.read_bytes()

            selection = select_frontend_project(root, data_dir)

            self.assertEqual(selection.project_id, "default")
            self.assertEqual(selection.display_name, "Old GALHCG")
            self.assertTrue(selection.reused_existing)
            self.assertEqual(database.read_bytes(), before)

    def test_exact_nondefault_identity_is_reused(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(temp_dir)
            root = base / "GALHCG"
            root.mkdir()
            data_dir = base / "data"
            self._database(data_dir, [("path-a123", root, "Named workspace")])

            selection = select_frontend_project(root, data_dir)

            self.assertEqual(selection.project_id, "path-a123")
            self.assertEqual(selection.display_name, "Named workspace")
            self.assertTrue(selection.reused_existing)

    def test_multiple_exact_ids_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(temp_dir)
            root = base / "GALHCG"
            root.mkdir()
            data_dir = base / "data"
            self._database(
                data_dir,
                [("default", root, "Legacy"), ("galhcg", root, "GALHCG")],
            )

            with self.assertRaisesRegex(LauncherSelectionError, "多个项目 ID"):
                select_frontend_project(root, data_dir)

    def test_invalid_persisted_id_cannot_become_a_command_argument(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(temp_dir)
            root = base / "GALHCG"
            root.mkdir()
            other = base / "Other"
            other.mkdir()
            data_dir = base / "data"
            self._database(data_dir, [("bad&command", other, "Invalid")])

            with self.assertRaisesRegex(LauncherSelectionError, "项目 ID 无效"):
                select_frontend_project(root, data_dir)

    def test_id_collision_and_nested_root_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(temp_dir)
            root = base / "GALHCG"
            other = base / "Other"
            root.mkdir()
            other.mkdir()
            data_dir = base / "data"
            self._database(data_dir, [("galhcg", other, "Other")])
            with self.assertRaisesRegex(LauncherSelectionError, "已绑定到其他根目录"):
                select_frontend_project(root, data_dir)

        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(temp_dir)
            parent = base / "workspace"
            root = parent / "GALHCG"
            root.mkdir(parents=True)
            data_dir = base / "data"
            self._database(data_dir, [("app", parent, "Workspace")])
            with self.assertRaisesRegex(LauncherSelectionError, "嵌套关系"):
                select_frontend_project(root, data_dir)


if __name__ == "__main__":
    unittest.main()
