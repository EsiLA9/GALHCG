"""Independent integration checks for dynamic registration and the local UI."""
from __future__ import annotations

import json
import os
import subprocess
import sqlite3
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request, urlopen

from project_preview.cli import _parser, create_runtime
from project_preview.filesystem import ProjectFiles, ToolFailure
from project_preview.index import ProjectIndex
from project_preview.store import IndexStore
from project_preview.ui_server import _handler_type


class RegistrationAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.base = Path(self.temporary.name)
        self.root = self.base / "workspace"
        self.root.mkdir()
        (self.root / "proof.txt").write_text("isolated dynamic project\n", encoding="utf-8")
        self.store = IndexStore(self.base / "data")
        self.index = ProjectIndex({}, self.store)

    def tearDown(self):
        self.temporary.cleanup()

    def test_local_ui_sees_registration_from_another_runtime_before_selection(self):
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), _handler_type(self.index, "test-session", None))
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            other = ProjectIndex({}, IndexStore(self.base / "data"))
            result = other.initialize_project(str(self.root), "Isolated workspace", dry_run=False)
            self.assertTrue(result["ok"], result)
            project_id = result["project_id"]
            address = f"http://127.0.0.1:{httpd.server_port}"
            with urlopen(address + "/api/status") as response:
                status = json.load(response)
            self.assertEqual(status["projects"][0]["project_id"], project_id)
            self.assertEqual(status["projects"][0]["display_name"], "Isolated workspace")
            request = Request(address + "/api/preview", data=json.dumps({
                "project_id": project_id, "path": "proof.txt",
            }).encode(), headers={"Content-Type": "application/json", "X-Local-UI-Token": "test-session"})
            with urlopen(request) as response:
                preview = json.load(response)
            self.assertTrue(preview["ok"], preview)
            self.assertEqual(preview["lines"][0]["content"], "isolated dynamic project")
            self.assertNotIn("version_token", preview)
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=3)

    def test_registry_only_frontend_lists_only_projects_under_extra_allow_root(self):
        target = self.base / "approved-workspace"
        outside = self.base / "outside-workspace"
        target.mkdir()
        outside.mkdir()
        self.store.register_project("target-project", target)
        self.store.register_project("outside-project", outside)

        parser = _parser(prog="test-ui", description="test")
        args = parser.parse_args([
            "--registry-only", "--allow-root", str(target), "--data-dir", str(self.base / "data")
        ])
        _projects, _store, runtime_index = create_runtime(args, parser)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), _handler_type(runtime_index, "test-session", None))
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            with urlopen(f"http://127.0.0.1:{httpd.server_port}/api/status") as response:
                status = json.load(response)
            self.assertEqual([item["project_id"] for item in status["projects"]], ["target-project"])
            self.assertEqual(status["projects"][0]["root"], str(target))
            self.assertNotIn("outside-project", {item["project_id"] for item in status["projects"]})
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=3)

    def test_registration_does_not_scan_and_failed_refresh_can_retry_without_duplicate_graph(self):
        with patch.object(ProjectFiles, "scan_manifest", side_effect=ToolFailure("scan_budget", "test scan failure")):
            result = self.index.initialize_project(str(self.root), "Scan retry", dry_run=False)
            self.assertTrue(result["ok"], result)
            self.assertTrue(result["created"], result)
            project_id = result["project_id"]
            files = self.index.list_files(project_id)
            self.assertEqual(files["entries"], [])
            refresh = self.index.refresh(project_id)
            self.assertFalse(refresh["ok"], refresh)
        repeated = self.index.initialize_project(str(self.root), "Scan retry", dry_run=False)
        self.assertTrue(repeated["ok"], repeated)
        self.assertFalse(repeated["created"], repeated)
        self.assertEqual(repeated["project_id"], project_id)
        self.assertTrue(self.index.refresh(project_id)["ok"])
        self.assertEqual(len(self.index.list_files(project_id)["entries"]), 1)
        with self.store._connection() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM projects").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM map_nodes WHERE type='Project'").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM map_nodes WHERE type='Concept'").fetchone()[0], 0)

    def test_dry_run_does_not_load_new_persisted_project_into_runtime(self):
        other_root = self.base / "other"
        other_root.mkdir()
        other = ProjectIndex({}, IndexStore(self.base / "data"))
        self.assertTrue(other.initialize_project(str(other_root), "Other", dry_run=False)["ok"])
        before = dict(self.index.projects)
        with self.store._connection() as connection:
            dump_before = list(connection.iterdump())
        result = self.index.initialize_project(str(self.root), "Preview only")
        self.assertTrue(result["ok"], result)
        self.assertFalse(result["created"], result)
        self.assertEqual(self.index.projects, before)
        with self.store._connection() as connection:
            self.assertEqual(list(connection.iterdump()), dump_before)

    def test_loaded_root_becomes_unavailable_then_recovers_without_reregistering(self):
        created = self.index.initialize_project(str(self.root), "Recoverable", dry_run=False)
        self.assertTrue(created["ok"], created)
        project_id = created["project_id"]
        moved = self.base / "temporarily-moved"
        self.root.rename(moved)
        try:
            diagnostics = self.index.sync_projects()
            self.assertEqual(diagnostics["unavailable_count"], 1, diagnostics)
            self.assertNotIn(project_id, self.index.projects)
            self.assertNotIn(project_id, self.index.semantic_map.projects)
            self.assertFalse(self.index.preview(project_id, "proof.txt")["ok"])
        finally:
            moved.rename(self.root)
        self.index.sync_projects()
        self.assertTrue(self.index.preview(project_id, "proof.txt")["ok"])
        self.assertEqual(self.store.configured_project_ids(), [project_id])

    def test_legacy_duplicate_root_never_selects_the_first_registered_identity(self):
        created = self.index.initialize_project(str(self.root), "Original", dry_run=False)
        self.assertTrue(created["ok"], created)
        with self.store._connection() as connection:
            connection.execute(
                "INSERT INTO projects(project_id, root, root_key, created_at, display_name, excludes_json) "
                "SELECT 'legacy-duplicate', root, root_key, created_at, 'Legacy duplicate', excludes_json "
                "FROM projects WHERE project_id=?", (created["project_id"],),
            )
        restarted = ProjectIndex({}, self.store)
        diagnostics = restarted.sync_projects()
        self.assertEqual(restarted.projects, {}, diagnostics)
        self.assertEqual(self.index.sync_projects()["conflict_count"], 2)
        self.assertEqual(self.index.projects, {})
        preview = restarted.initialize_project(str(self.root), "Root reuse")
        self.assertFalse(preview["ok"], preview)
        self.assertEqual(preview["error"], "ambiguous_root")

    def test_registration_transaction_failure_rolls_back_and_retry_creates_one_root(self):
        with patch.object(IndexStore, "_ensure_project_node", side_effect=sqlite3.OperationalError("injected failure")):
            failed = self.index.initialize_project(str(self.root), "Atomic creation", dry_run=False)
        self.assertFalse(failed["ok"], failed)
        self.assertEqual(self.store.configured_project_ids(), [])
        self.assertEqual(self.index.projects, {})
        with self.store._connection() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM map_nodes").fetchone()[0], 0)
        retried = self.index.initialize_project(str(self.root), "Atomic creation", dry_run=False)
        self.assertTrue(retried["ok"], retried)
        self.assertTrue(retried["created"], retried)

    def test_runtime_failure_reports_persisted_creation_and_recovers_on_retry(self):
        with patch.object(self.index, "sync_projects", return_value={"ok": False, "message": "injected sync failure"}):
            failed = self.index.initialize_project(str(self.root), "Runtime retry", dry_run=False)
        self.assertFalse(failed["ok"], failed)
        self.assertTrue(failed["persistent_created"], failed)
        self.assertFalse(failed["runtime_available"], failed)
        self.assertEqual(self.index.projects, {})
        retried = self.index.initialize_project(str(self.root), "Runtime retry", dry_run=False)
        self.assertTrue(retried["ok"], retried)
        self.assertFalse(retried["created"], retried)
        self.assertTrue(self.index.preview(retried["project_id"], "proof.txt")["ok"])

    def test_invalid_explicit_root_inputs_do_not_leave_partial_registration(self):
        file_path = self.root / "proof.txt"
        paths = [str(self.base / "missing"), str(file_path), "relative", ""]
        if os.name == "nt":
            paths += [r"\\server\share\project", r"\\?\C:\project"]
        for path in paths:
            with self.subTest(path=path):
                failed = self.index.initialize_project(path, "Invalid path", dry_run=False)
                self.assertFalse(failed["ok"], failed)
        self.assertEqual(self.store.configured_project_ids(), [])
        self.assertEqual(self.index.projects, {})

    @unittest.skipUnless(os.name == "nt", "Windows directory junction integration")
    def test_root_junction_and_junction_ancestor_are_rejected_without_registration(self):
        junction = self.base / "junction"
        command = subprocess.run(["cmd.exe", "/c", "mklink", "/J", str(junction), str(self.root)],
                                 capture_output=True, text=True)
        self.assertEqual(command.returncode, 0, command.stderr)
        (self.root / "child").mkdir()
        try:
            for path in (junction, junction / "child"):
                with self.subTest(path=path):
                    result = self.index.initialize_project(str(path), "Junction", dry_run=False)
                    self.assertFalse(result["ok"], result)
            self.assertEqual(self.store.configured_project_ids(), [])
        finally:
            os.rmdir(junction)
