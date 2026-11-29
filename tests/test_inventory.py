from __future__ import annotations

import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from project_preview.filesystem import ProjectFiles
from project_preview.index import ProjectIndex
from project_preview.store import IndexStore, IndexedEntry


class InventoryTests(unittest.TestCase):
    def test_schema_v10_migrates_scope_presets_without_changing_projects(self):
        with self.store._connection() as connection:
            connection.execute("ALTER TABLE projects DROP COLUMN scope_presets_json")
            connection.execute("UPDATE schema_meta SET schema_version=10 WHERE singleton=1")

        migrated_store = IndexStore(self.store.path.parent)
        with migrated_store._connection() as connection:
            self.assertEqual(connection.execute("SELECT schema_version FROM schema_meta").fetchone()[0], 11)
            columns = {row["name"] for row in connection.execute("PRAGMA table_info(projects)")}
            self.assertIn("scope_presets_json", columns)
            self.assertEqual(connection.execute(
                "SELECT scope_presets_json FROM projects WHERE project_id='alpha'"
            ).fetchone()[0], "{}")
            self.assertEqual(connection.execute(
                "SELECT COUNT(*) FROM map_nodes WHERE project_id='alpha' AND type='Concept'"
            ).fetchone()[0], 2)

    def test_named_scope_counts_saved_manifest_and_invalidates_cursor_on_config_change(self):
        presets = {"source": {
            "directory": "src", "include": ["**/*.py"], "exclude": ["src/contains.py"],
            "description": "Python source",
        }}
        preview = self.index.initialize_project(
            str(self.projects["alpha"].root), "Alpha", dry_run=True, scope_presets=presets
        )
        self.assertTrue(preview["ok"], preview)
        self.assertEqual(preview["scope_presets_update"]["preset_count"], 1)
        with self.store._connection() as connection:
            self.assertEqual(connection.execute(
                "SELECT scope_presets_json FROM projects WHERE project_id='alpha'"
            ).fetchone()[0], "{}")

        saved = self.index.initialize_project(
            str(self.projects["alpha"].root), "Alpha", dry_run=False, scope_presets=presets
        )
        self.assertTrue(saved["ok"], saved)
        self.assertTrue(saved["scope_presets_updated"])
        with self.store._connection() as connection:
            project_config = connection.execute(
                "SELECT display_name, excludes_json, map_revision FROM projects WHERE project_id='alpha'"
            ).fetchone()
        self.assertEqual(project_config["display_name"], "alpha")
        self.assertEqual(project_config["excludes_json"], "[]")
        original_revision = project_config["map_revision"]
        result = self.index.map_inventory("alpha", scope_name="source", limit=1)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["effective_query"]["scope_name"], "source")
        self.assertEqual(result["scope"]["directory"], "src")
        self.assertEqual(result["scope"]["include"], ["**/*.py"])
        self.assertTrue(result["scope"]["known_exclusions"]["startup_extra_rules_not_enumerated"])
        self.assertEqual(result["totals"]["manifest_file_count"], 4)
        self.assertEqual(result["totals"]["maps_to_edge_count"], 3)
        self.assertEqual(result["totals"]["unique_mapped_target_count"], 2)
        self.assertEqual(result["totals"]["evidence_file_count"], 3)
        self.assertEqual(result["totals"]["unmapped_manifest_file_count"], 2)
        self.assertEqual(result["totals"]["unassociated_manifest_file_count"], 1)
        self.assertFalse(result["scope"]["configuration_sha256"] == "")
        self.assertEqual(self.index.map_inventory("alpha", scope_name="unknown")["error"], "unknown_scope")
        self.assertEqual(self.index.map_inventory("alpha", scope_name="source", directory="src")["error"], "invalid_input")

        cursor = result["next_cursor"]
        self.assertIsNotNone(cursor)
        updated = self.index.initialize_project(
            str(self.projects["alpha"].root), "Alpha", dry_run=False,
            scope_presets={"source": {"directory": "src2", "include": ["**/*.py"]}},
        )
        self.assertTrue(updated["ok"], updated)
        stale = self.index.map_inventory("alpha", cursor=cursor)
        self.assertEqual(stale["error"], "stale_cursor")
        self.assertTrue(stale["restart_required"])
        dry_clear = self.index.initialize_project(
            str(self.projects["alpha"].root), "Alpha", dry_run=True, scope_presets={}
        )
        self.assertTrue(dry_clear["scope_presets_update"]["clears_existing"])
        self.assertEqual(self.index.map_inventory("alpha", scope_name="source")["effective_query"]["directory"], "src2")
        clear = self.index.initialize_project(
            str(self.projects["alpha"].root), "Alpha", dry_run=False, scope_presets={}
        )
        self.assertTrue(clear["scope_presets_updated"])
        self.assertEqual(self.index.map_inventory("alpha", scope_name="source")["error"], "unknown_scope")
        self.index.initialize_project(str(self.projects["alpha"].root), "Alpha", dry_run=False)
        with self.store._connection() as connection:
            project_config = connection.execute(
                "SELECT scope_presets_json, display_name, excludes_json, map_revision FROM projects WHERE project_id='alpha'"
            ).fetchone()
        self.assertEqual(project_config["scope_presets_json"], "{}")
        self.assertEqual(project_config["display_name"], "alpha")
        self.assertEqual(project_config["excludes_json"], "[]")
        self.assertEqual(project_config["map_revision"], original_revision)

    def test_scope_preset_validation_is_bounded_and_rejects_invalid_unicode(self):
        root = self.projects["alpha"].root
        bad_values = (
            {"bad": {"directory": "../outside"}},
            {"bad": {"include": ["!src/**"]}},
            {"bad": {"description": "\ud800"}},
        )
        for value in bad_values:
            result = self.index.initialize_project(str(root), "Alpha", dry_run=True, scope_presets=value)
            self.assertFalse(result["ok"], result)
            self.assertEqual(result["error"], "invalid_scope_presets")
        result = self.index.initialize_project(
            str(root), "Alpha", dry_run=True,
            scope_presets={f"scope-{i}": {} for i in range(33)},
        )
        self.assertEqual(result["error"], "invalid_scope_presets")
        too_many_patterns = {"source": {"include": [f"pattern-{i}" for i in range(33)]}}
        result = self.index.initialize_project(
            str(root), "Alpha", dry_run=True, scope_presets=too_many_patterns
        )
        self.assertEqual(result["error"], "invalid_scope_presets")
        oversized = {
            f"scope-{i}": {"include": ["x" * 256] * 32}
            for i in range(32)
        }
        result = self.index.initialize_project(
            str(root), "Alpha", dry_run=True, scope_presets=oversized
        )
        self.assertEqual(result["error"], "invalid_scope_presets")

    def test_regular_inventory_does_not_parse_scope_configuration_or_read_files(self):
        with self.store._connection() as connection:
            connection.execute("UPDATE projects SET scope_presets_json='not-json' WHERE project_id='alpha'")
        with patch.object(ProjectFiles, "_path_for", side_effect=AssertionError("filesystem read")), \
             patch.object(ProjectFiles, "preview", side_effect=AssertionError("source read")):
            result = self.index.map_inventory("alpha")
        self.assertTrue(result["ok"], result)
        selected = self.index.map_inventory("alpha", scope_name="bad")
        self.assertEqual(selected["error"], "invalid_scope_config")

    def test_named_profiles_partition_saved_sources_and_do_not_reopen_ignored_paths(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            root = base / "scoped-project"
            for path, content in (
                ("src/app.py", "source\n"),
                ("history/old.md", "history\n"),
                ("generated/output.js", "generated\n"),
                ("docs/guide.md", "docs\n"),
                ("private/secret.txt", "gitignored\n"),
                ("build/artifact.js", "default ignored\n"),
                ("local/temp.txt", "extra ignored\n"),
            ):
                target = root / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")
            (root / ".gitignore").write_text("private/\n", encoding="utf-8")
            project = ProjectFiles(root, extra_excludes=["local/"])
            store = IndexStore(base / "db")
            store.register_project("scoped", root, excludes=["local/"])
            index = ProjectIndex({"scoped": project}, store)
            self.assertTrue(index.refresh("scoped")["ok"])
            presets = {
                "source": {"directory": "src"},
                "history": {"directory": "history"},
                "generated": {"directory": "generated"},
                "docs": {"directory": "docs"},
                "gitignored": {"directory": "private", "include": ["**"]},
                "service-default": {"directory": "build", "include": ["**"]},
                "project-extra": {"directory": "local", "include": ["**"]},
                "all-visible": {"include": ["**"]},
                "unconfigured-path": {"directory": "absent"},
            }
            configured = index.initialize_project(
                str(root), "scoped-project", dry_run=False, scope_presets=presets
            )
            self.assertTrue(configured["ok"], configured)

            for name, path in (("source", "src/app.py"), ("history", "history/old.md"),
                               ("generated", "generated/output.js"), ("docs", "docs/guide.md")):
                result = index.map_inventory("scoped", scope_name=name)
                self.assertTrue(result["ok"], result)
                self.assertEqual(result["totals"]["manifest_file_count"], 1)
                self.assertEqual([entry["path"] for entry in result["entries"]], [path])

            all_visible = index.map_inventory("scoped", scope_name="all-visible")
            self.assertTrue(all_visible["ok"], all_visible)
            visible_paths = {entry["path"] for entry in all_visible["entries"]}
            self.assertEqual(all_visible["totals"]["manifest_file_count"], 5)
            self.assertTrue({"src/app.py", "history/old.md", "generated/output.js", "docs/guide.md"}.issubset(visible_paths))
            self.assertFalse(any(path.startswith(("private/", "build/", "local/")) for path in visible_paths))
            self.assertEqual(all_visible["scope"]["known_exclusions"]["registered_project_excludes_at_saved_config"], ["local/"])
            self.assertTrue(all_visible["scope"]["known_exclusions"]["startup_extra_rules_not_enumerated"])

            for name in ("gitignored", "service-default", "project-extra", "unconfigured-path"):
                empty = index.map_inventory("scoped", scope_name=name)
                self.assertTrue(empty["ok"], empty)
                self.assertEqual(empty["totals"]["manifest_file_count"], 0)
                self.assertTrue(empty["totals_exact"])
                self.assertIn("磁盘文件数未知", empty["scope"]["unscanned_scope"])

    def test_database_lock_wait_respects_inventory_deadline(self):
        with self.store._connection() as connection:
            connection.execute("PRAGMA journal_mode=DELETE")
        locker = sqlite3.connect(self.store.path)
        try:
            locker.execute("BEGIN EXCLUSIVE")
            started = time.monotonic()
            with patch("project_preview.inventory.MAX_SECONDS", 0.05):
                result = self.index.map_inventory("alpha")
            self.assertLess(time.monotonic() - started, 1.0)
            self.assertFalse(result["ok"])
            self.assertEqual(result["error"], "inventory_budget_exceeded")
            self.assertIsNone(result["totals"])
        finally:
            locker.rollback()
            locker.close()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name)
        roots = {key: base / key for key in ("alpha", "beta")}
        for root in roots.values():
            (root / "src").mkdir(parents=True)
            (root / "src2").mkdir()
            for path in ("src/both.py", "src/mapped.py", "src/evidence.py", "src/contains.py",
                         "src/none.py", "src/history.py", "src2/other.py"):
                (root / path).write_text("fixture\n", encoding="utf-8")
        self.store = IndexStore(base / "data")
        self.projects = {key: ProjectFiles(root) for key, root in roots.items()}
        for key, project in self.projects.items():
            self.store.register_project(key, project.root)
        self.index = ProjectIndex(self.projects, self.store)
        for key in roots:
            self.assertTrue(self.index.refresh(key)["ok"])
            nodes = [{"id": "concept:first", "type": "Concept", "name": "First", "state": "tentative",
                "evidence": [{"path": path, "version_token": self.index.preview(key, path)["version_token"]}
                             for path in ("src/both.py", "src/evidence.py", "src/history.py")]},
                {"id": "concept:second", "type": "Concept", "name": "Second", "state": "tentative"},
                {"id": "module:host", "type": "Module", "name": "Host", "state": "tentative"}]
            ids = {item["path"]: item["node_id"] for item in self.index.list_files(key)["entries"]}
            edges = [{"source_id": source, "relation": "maps_to", "target_id": ids[path], "roles": roles}
                for source, path, roles in (("concept:first", "src/both.py", ["implementation", "test"]),
                                           ("concept:second", "src/both.py", ["test"]),
                                           ("concept:second", "src/mapped.py", ["documentation"]))]
            edges.append({"source_id": "module:host", "relation": "contains", "target_id": ids["src/contains.py"]})
            self.assertTrue(self.index.update_map(key, upsert_nodes=nodes, upsert_edges=edges)["ok"])
            (roots[key] / "src/history.py").unlink()
            self.assertTrue(self.index.refresh(key, "src")["ok"])

    def tearDown(self):
        self.temp.cleanup()

    def test_set_counts_selection_and_directory_boundaries(self):
        result = self.index.map_inventory("alpha", directory="src")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["totals"], {"manifest_file_count": 5, "maps_to_edge_count": 3,
            "unique_mapped_target_count": 2, "mapped_manifest_file_count": 2, "mapped_outside_manifest_count": 0,
            "evidence_file_count": 3, "evidence_manifest_file_count": 2, "evidence_outside_manifest_count": 1,
            "evidence_only_manifest_file_count": 1, "unmapped_manifest_file_count": 3,
            "unassociated_manifest_file_count": 2, "selected_file_count": 5})
        expected = {"unmapped": ["src/contains.py", "src/evidence.py", "src/none.py"],
                    "unassociated": ["src/contains.py", "src/none.py"]}
        for selection, paths in expected.items():
            page = self.index.map_inventory("alpha", directory="src", selection=selection)
            self.assertEqual([row["path"] for row in page["entries"]], paths)
        self.assertEqual(self.index.map_inventory("alpha", directory="empty")["entries"], [])

    def test_roles_match_any_return_full_roles_and_disallow_ambiguous_filters(self):
        result = self.index.map_inventory("alpha", roles=["implementation", "test"])
        self.assertEqual(result["totals"]["maps_to_edge_count"], 2)
        self.assertEqual(result["totals"]["selected_file_count"], 1)
        self.assertEqual(result["entries"][0]["owners"][0]["roles"], ["implementation", "test"])
        result = self.index.map_inventory("alpha", concept_id="concept:first")
        self.assertEqual(result["totals"]["unique_mapped_target_count"], 1)
        self.assertEqual(result["totals"]["unmapped_manifest_file_count"], 4)
        for selection in ("unmapped", "unassociated"):
            self.assertFalse(self.index.map_inventory("alpha", selection=selection, roles=["test"])["ok"])
        self.assertEqual(self.index.map_inventory("alpha", concept_id="concept:absent")["error"], "unknown_node")

    def test_file_and_owner_pages_independent_and_project_bound(self):
        page = self.index.map_inventory("alpha", directory="src", limit=1, owner_limit=1)
        paths = []
        owners = []
        owner_page = self.index.map_inventory("alpha", cursor=page["entries"][0]["owners_next_cursor"])
        self.assertTrue(owner_page["complete"])
        owners.extend(page["entries"][0]["owners"])
        owners.extend(owner_page["entries"][0]["owners"])
        self.assertEqual(len({owner["edge_id"] for owner in owners}), 2)
        self.assertFalse(page["truncated"])
        self.assertEqual(page["stop_reason"], "page_limit")
        cursor = page["next_cursor"]
        self.assertEqual(self.index.map_inventory("beta", cursor=cursor)["error"], "invalid_cursor")
        self.assertEqual(self.index.map_inventory("alpha", cursor=cursor, directory="src2")["error"], "invalid_cursor")
        while True:
            paths.extend(row["path"] for row in page["entries"])
            if not page["next_cursor"]:
                break
            page = self.index.map_inventory("alpha", cursor=page["next_cursor"])
            self.assertTrue(page["ok"], page)
        self.assertEqual(paths, ["src/both.py", "src/contains.py", "src/evidence.py", "src/mapped.py", "src/none.py"])

    def test_cursor_invalidated_by_map_manifest_and_failed_or_running_refresh(self):
        for change in ("map", "metadata", "failed", "running"):
            page = self.index.map_inventory("alpha", limit=1)
            cursor = page["next_cursor"]
            if change == "map":
                self.index.update_map("alpha", upsert_nodes=[{"id": "concept:extra", "type": "Concept", "name": "Extra", "state": "tentative"}])
            elif change == "metadata":
                with self.store._connection() as connection:
                    connection.execute("UPDATE files SET size=999 WHERE project_id='alpha' AND path='src/both.py'")
            else:
                run = self.store.start_refresh("alpha", "src")
                if change == "failed":
                    self.store.fail_refresh(run, "fixture", "failed")
            self.assertEqual(self.index.map_inventory("alpha", cursor=cursor)["error"], "stale_cursor")

    def test_baseline_partial_success_and_failure_do_not_claim_full_refresh(self):
        run = self.store.start_refresh("alpha", "src2")
        self.store.fail_refresh(run, "fixture", "failed")
        filtered = self.index.refresh("alpha", include=["src/both.py"])
        self.assertTrue(filtered["ok"], filtered)
        baseline = self.index.map_inventory("alpha")["manifest_baseline"]
        self.assertEqual(baseline["latest_refresh"]["filters"], {"include": ["src/both.py"], "exclude": []})
        self.assertEqual(baseline["latest_successful_refresh"]["filters"], filtered["filters"])
        self.assertEqual(baseline["latest_full_successful_refresh"]["scope"], "")
        self.assertEqual(baseline["latest_full_successful_refresh"]["filters"], {})
        self.assertNotEqual(
            baseline["latest_successful_refresh"]["refresh_id"],
            baseline["latest_full_successful_refresh"]["refresh_id"],
        )
        self.assertEqual(baseline["successful_partial_refresh_count"], 2)

    def test_inventory_does_not_read_source_hash_or_write_freshness(self):
        with self.store._connection() as connection:
            before = list(connection.execute("SELECT * FROM node_freshness"))
        with patch.object(ProjectFiles, "_path_for", side_effect=AssertionError("disk")), \
             patch.object(ProjectFiles, "preview", side_effect=AssertionError("preview")), \
             patch.object(self.index.semantic_map, "verify_freshness", side_effect=AssertionError("freshness")):
            self.assertTrue(self.index.map_inventory("alpha")["ok"])
        with self.store._connection() as connection:
            self.assertEqual(list(connection.execute("SELECT * FROM node_freshness")), before)

    def test_scan_time_sql_and_output_budgets_are_explicit_and_progress(self):
        for name, value, reason in (("MAX_SCAN_ROWS", 1, "scan_row_budget"),
                                   ("MAX_SCAN_BYTES", 1, "scan_byte_budget"),
                                   ("MAX_SECONDS", 0, "time_budget")):
            with patch("project_preview.inventory." + name, value):
                result = self.index.map_inventory("alpha")
            self.assertFalse(result["ok"], result)
            self.assertIsNone(result["totals"])
            self.assertFalse(result["totals_exact"])
            self.assertEqual(result["stop_reason"], reason)
        with patch("project_preview.inventory.MAX_OUTPUT_BYTES", 4500):
            result = self.index.map_inventory("alpha", owner_limit=1)
            self.assertTrue(result["ok"], result)
            self.assertLessEqual(len(json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode()), 4500)
            paths = []
            while True:
                paths.extend(row["path"] for row in result["entries"])
                if not result["next_cursor"]:
                    break
                result = self.index.map_inventory("alpha", cursor=result["next_cursor"])
                self.assertTrue(result["ok"], result)
            self.assertEqual(len(paths), 6)
            self.assertEqual(len(set(paths)), 6)
        with patch("project_preview.inventory.MAX_OUTPUT_BYTES", 500):
            result = self.index.map_inventory("alpha")
            self.assertFalse(result["ok"])
            self.assertIsNone(result["next_cursor"])

    def test_long_path_terminates_explicitly_and_large_owner_list_can_be_reconciled(self):
        with self.store._connection() as connection:
            # Synthetic metadata is legal input to the manifest store; no disk read.
            connection.execute("INSERT INTO files(project_id,path,type,indexed_at) VALUES('alpha',?,'file','fixture')", ("x" * 50000,))
        result = self.index.map_inventory("alpha")
        while result.get("ok") and result.get("next_cursor"):
            result = self.index.map_inventory("alpha", cursor=result["next_cursor"])
        self.assertFalse(result["ok"], result)
        self.assertIn(result["error"], ("inventory_item_too_large", "inventory_budget_exceeded"))

    def test_narrow_directory_reduces_scan_budget(self):
        with patch("project_preview.inventory.MAX_SCAN_ROWS", 5):
            self.assertFalse(self.index.map_inventory("alpha")["ok"])
            result = self.index.map_inventory("alpha", directory="src2")
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["totals"]["manifest_file_count"], 1)

    def test_missing_secret_is_not_repaired_and_bad_selection_is_rejected(self):
        self.assertEqual(self.index.map_inventory("alpha", selection=[])["error"], "invalid_input")
        with self.store._connection() as connection:
            connection.execute("DELETE FROM map_metadata")
        self.assertEqual(self.index.map_inventory("alpha")["error"], "map_store_error")
        with self.store._connection() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM map_metadata").fetchone()[0], 0)

    def test_large_owner_list_complete_without_duplicates(self):
        file_id = self.index.list_files("alpha")["entries"][0]["node_id"]
        for start in range(0, 123, 40):
            ids = [f"concept:many-{i:03d}" for i in range(start, min(start+40, 123))]
            self.assertTrue(self.index.update_map("alpha",
                upsert_nodes=[{"id": key, "type": "Concept", "name": key, "state": "tentative"} for key in ids],
                upsert_edges=[{"source_id": key, "relation": "maps_to", "target_id": file_id} for key in ids])["ok"])
        result = self.index.map_inventory("alpha", concept_id=None, limit=1, owner_limit=13)
        owners = []
        while True:
            row = result["entries"][0]
            owners.extend(row["owners"])
            if row["owners_next_cursor"] is None:
                break
            result = self.index.map_inventory("alpha", cursor=row["owners_next_cursor"])
            self.assertTrue(result["ok"], result)
        self.assertEqual(len(owners), 125)
        self.assertEqual(len({owner["edge_id"] for owner in owners}), 125)

    def test_sql_budget_interrupts_query_and_no_inexact_total_is_reported(self):
        with self.store._connection() as connection:
            connection.executemany("INSERT INTO files(project_id,path,type,indexed_at) VALUES('alpha',?,'file','fixture')",
                                   [(f"wide/{i:04d}.py",) for i in range(1000)])
        with patch("project_preview.inventory.MAX_SQL_STEPS", 0):
            result = self.index.map_inventory("alpha")
        self.assertEqual(result["error"], "inventory_budget_exceeded")
        self.assertEqual(result["stop_reason"], "sql_budget")
        self.assertIsNone(result["totals"])

    def test_concurrent_writer_cannot_mix_counts_and_page_snapshot(self):
        from project_preview import inventory
        original_size = inventory._size
        updated = False

        def write_during_manifest_scan(value):
            nonlocal updated
            if isinstance(value, dict) and value.get("path") == "src/both.py" and not updated:
                updated = True
                file_id = value["node_id"]
                change = self.index.update_map("alpha", upsert_nodes=[{"id": "concept:concurrent", "type": "Concept",
                    "name": "Concurrent", "state": "tentative"}], upsert_edges=[{"source_id": "concept:concurrent",
                    "relation": "maps_to", "target_id": file_id}])
                self.assertTrue(change["ok"], change)
            return original_size(value)

        with patch("project_preview.inventory._size", side_effect=write_during_manifest_scan):
            result = self.index.map_inventory("alpha", limit=1)
        self.assertTrue(result["ok"], result)
        self.assertTrue(updated)
        self.assertEqual(result["totals"]["maps_to_edge_count"], 3)
        self.assertEqual(result["entries"][0]["owner_total"], 2)
        fresh = self.index.map_inventory("alpha")
        self.assertEqual(fresh["totals"]["maps_to_edge_count"], 4)
        self.assertGreater(fresh["revision"], result["revision"])
        self.assertEqual(self.index.map_inventory("alpha", cursor=result["next_cursor"])["error"], "stale_cursor")

    def test_edge_evidence_is_deduplicated_with_node_evidence(self):
        token = self.index.preview("alpha", "src/evidence.py")["version_token"]
        self.assertTrue(self.index.update_map("alpha", upsert_edges=[{"source_id": "concept:first", "relation": "depends_on",
            "target_id": "concept:second", "evidence": [{"path": "src/evidence.py", "version_token": token}]}])["ok"])
        result = self.index.map_inventory("alpha", directory="src")
        self.assertEqual(result["totals"]["evidence_file_count"], 3)
        self.assertEqual(result["totals"]["evidence_only_manifest_file_count"], 1)

    def test_owner_output_budget_can_resume_filtered_owner_pages(self):
        file_id = self.index.list_files("alpha")["entries"][0]["node_id"]
        ids = [f"concept:budget-{i:03d}" for i in range(30)]
        self.assertTrue(self.index.update_map("alpha",
            upsert_nodes=[{"id": key, "type": "Concept", "name": key, "state": "tentative"} for key in ids],
            upsert_edges=[{"source_id": key, "relation": "maps_to", "target_id": file_id, "roles": ["test"]} for key in ids])["ok"])
        with patch("project_preview.inventory.MAX_OUTPUT_BYTES", 4500):
            result = self.index.map_inventory("alpha", roles=["test"], owner_limit=50)
            self.assertTrue(result["ok"], result)
            self.assertTrue(result["truncated"])
            owners = []
            while True:
                self.assertLessEqual(len(json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode()), 4500)
                row = result["entries"][0]
                owners.extend(row["owners"])
                if row["owners_next_cursor"] is None:
                    break
                result = self.index.map_inventory("alpha", cursor=row["owners_next_cursor"])
                self.assertTrue(result["ok"], result)
                self.assertEqual(result["effective_query"]["roles"], ["test"])
            self.assertEqual(len(owners), 32)
            self.assertEqual(len({item["edge_id"] for item in owners}), 32)


if __name__ == "__main__":
    unittest.main()
