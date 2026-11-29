from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from project_preview.filesystem import ProjectFiles
from project_preview.index import ProjectIndex
from project_preview.store import IndexStore


class ManifestDiskAuditTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.base = Path(self.temporary.name)
        self.root = self.base / "项目"
        self.root.mkdir()
        self.store = IndexStore(self.base / "service-data")
        self.store.register_project("alpha", self.root, name="Manifest disk audit fixture")
        self.project = ProjectFiles(self.root)
        self.index = ProjectIndex({"alpha": self.project}, self.store)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _write(self, relative: str, value: str = "source\n") -> Path:
        path = self.root.joinpath(*relative.split("/"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value, encoding="utf-8")
        return path

    def _token(self, relative: str) -> str:
        result = self.index.preview("alpha", relative)
        self.assertTrue(result["ok"], result)
        return result["version_token"]

    def _counts(self) -> tuple[tuple[str, int], ...]:
        with self.store._connection() as connection:
            return tuple(
                (table, connection.execute(f"SELECT COUNT(*) FROM {table} WHERE project_id='alpha'").fetchone()[0])
                for table in (
                    "files", "refresh_runs", "map_nodes", "map_edges", "node_evidence", "edge_evidence",
                    "node_freshness", "edge_freshness",
                )
            )

    def test_manifest_disk_differences_are_metadata_only_and_pages_are_independent(self) -> None:
        self._write("src/gone.md")
        self._write("src/rename.md")
        self._write("src/flip-file")
        self._write("src/flip-dir/child.md")
        self._write("src/metadata.md", "old\n")
        self._write("src/ignored-later.md")
        self.assertTrue(self.index.refresh("alpha")["ok"])
        target = self.index.resolve_paths("alpha", ["src/gone.md"])["results"][0]["node_id"]
        update = self.index.update_map(
            "alpha",
            upsert_nodes=[{
                "id": "concept:audit-owner", "type": "Concept", "name": "直接审计依据",
                "summary": "", "state": "confirmed",
                "evidence": [{"path": "src/gone.md", "version_token": self._token("src/gone.md")}],
            }],
            upsert_edges=[{
                "source_id": "concept:audit-owner", "relation": "maps_to", "target_id": target,
                "roles": ["implementation"],
                "evidence": [{"path": "src/gone.md", "version_token": self._token("src/gone.md")}],
            }],
        )
        self.assertTrue(update["ok"], update)

        (self.root / "src" / "gone.md").unlink()
        (self.root / "src" / "rename.md").rename(self.root / "src" / "renamed.md")
        (self.root / "src" / "flip-file").unlink()
        (self.root / "src" / "flip-file").mkdir()
        (self.root / "src" / "flip-file" / "new.md").write_text("new\n", encoding="utf-8")
        import shutil
        shutil.rmtree(self.root / "src" / "flip-dir")
        (self.root / "src" / "flip-dir").write_text("was a directory\n", encoding="utf-8")
        self._write("src/metadata.md", "longer body changed\n")
        self._write("src/new.md", "new file\n")
        (self.root / "src" / ".gitignore").write_text("ignored-later.md\n", encoding="utf-8")

        before = self._counts()
        result = self.index.audit_manifest_disk("alpha", directory="src", limit=2, owner_limit=1)
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["disk_observation"]["complete"], result)
        self.assertFalse(result["content_read_or_hashed"])
        self.assertFalse(result["refresh_performed"])
        self.assertEqual(self._counts(), before)
        all_differences = list(result["differences"])
        file_cursor = result["file_page"]["next_cursor"]
        while file_cursor:
            page = self.index.audit_manifest_disk("alpha", cursor=file_cursor)
            self.assertTrue(page["ok"], page)
            self.assertEqual(page["page_kind"], "files")
            all_differences.extend(page["differences"])
            file_cursor = page["file_page"]["next_cursor"]
        by_path = {item["path"]: item for item in all_differences}
        self.assertEqual(by_path["src/gone.md"]["kind"], "missing")
        self.assertEqual(by_path["src/rename.md"]["kind"], "missing")
        self.assertEqual(by_path["src/renamed.md"]["kind"], "new_unindexed")
        self.assertEqual(by_path["src/flip-file"]["kind"], "type_changed")
        self.assertEqual(by_path["src/flip-dir"]["kind"], "type_changed")
        self.assertEqual(by_path["src/metadata.md"]["kind"], "metadata_changed")
        self.assertEqual(by_path["src/.gitignore"]["kind"], "new_unindexed")
        self.assertNotIn("src/ignored-later.md", by_path)
        self.assertGreater(result["disk_observation"]["skipped_path_counts"]["ignored"], 0)
        self.assertEqual(by_path["src/metadata.md"]["interpretation"], "仅size/mtime元数据不同；不证明文件正文内容变化。")
        gone = by_path["src/gone.md"]
        self.assertEqual(gone["owner_total"], 2)
        self.assertEqual(gone["mapping_owner_count"], 1)
        self.assertEqual(gone["evidence_owner_count"], 2)
        self.assertEqual(gone["association_row_total"], 3)
        self.assertEqual(self._counts(), before)

    def test_scope_profile_file_and_owner_cursors_restore_scope_without_conflict(self) -> None:
        self._write("src/a.md")
        self._write("src/b.md")
        self.assertTrue(self.index.refresh("alpha")["ok"])
        configured = self.index.initialize_project(
            str(self.root), "fixture", dry_run=False,
            scope_presets={"source": {"directory": "src", "include": ["**/*.md"]}},
        )
        self.assertTrue(configured["ok"], configured)
        (self.root / "src" / "a.md").unlink()
        (self.root / "src" / "b.md").unlink()
        result = self.index.audit_manifest_disk("alpha", scope_name="source", limit=1, owner_limit=1)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["effective_query"]["scope_name"], "source")
        self.assertEqual(result["effective_query"]["directory"], "src")
        self.assertIsNotNone(result["file_page"]["next_cursor"])
        next_page = self.index.audit_manifest_disk("alpha", cursor=result["file_page"]["next_cursor"])
        self.assertTrue(next_page["ok"], next_page)
        self.assertEqual(next_page["effective_query"]["scope_name"], "source")
        self.assertEqual(next_page["effective_query"]["directory"], "src")

    def test_large_named_scope_cursor_keeps_only_profile_hash(self) -> None:
        self._write("src/a.md")
        self._write("src/b.md")
        self.assertTrue(self.index.refresh("alpha")["ok"])
        include = ["**/*.md", *(["x" * 256] * 31)]
        exclude = ["z" * 256] * 32
        configured = self.index.initialize_project(
            str(self.root), "fixture", dry_run=False,
            scope_presets={"wide": {
                "directory": "src", "include": include, "exclude": exclude,
            }},
        )
        self.assertTrue(configured["ok"], configured)
        (self.root / "src" / "a.md").unlink()
        (self.root / "src" / "b.md").unlink()
        first = self.index.audit_manifest_disk("alpha", scope_name="wide", limit=1)
        self.assertTrue(first["ok"], first)
        cursor = first["file_page"]["next_cursor"]
        self.assertTrue(cursor)
        self.assertLessEqual(len(cursor), 8_192)
        continued = self.index.audit_manifest_disk("alpha", cursor=cursor)
        self.assertTrue(continued["ok"], continued)
        self.assertEqual(continued["effective_query"]["scope_name"], "wide")
        self.assertEqual(continued["effective_query"]["directory"], "src")

    def test_oversized_direct_filter_cursor_fails_explicitly(self) -> None:
        self._write("src/a.md")
        self._write("src/b.md")
        self.assertTrue(self.index.refresh("alpha")["ok"])
        (self.root / "src" / "a.md").unlink()
        (self.root / "src" / "b.md").unlink()
        include = ["**/*.md", *(["x" * 256] * 31)]
        exclude = ["z" * 256] * 32
        result = self.index.audit_manifest_disk(
            "alpha", directory="src", include=include, exclude=exclude, limit=1,
        )
        self.assertFalse(result["ok"], result)
        self.assertEqual(result["error"], "cursor_too_large")
        self.assertTrue(result["truncated"])

    def test_missing_saved_path_newly_ignored_is_not_reported_missing(self) -> None:
        self._write("old.md")
        self.assertTrue(self.index.refresh("alpha")["ok"])
        (self.root / "old.md").unlink()
        (self.root / ".gitignore").write_text("old.md\n", encoding="utf-8")
        result = self.index.audit_manifest_disk("alpha")
        self.assertTrue(result["ok"], result)
        self.assertNotIn("old.md", {item["path"] for item in result["differences"] if item["kind"] == "missing"})
        self.assertIn({"path": "old.md", "reason": "ignored"}, result["unobserved_saved_paths"])

    def test_unreadable_directory_does_not_turn_saved_descendants_into_missing(self) -> None:
        self._write("src/private/old.md")
        self.assertTrue(self.index.refresh("alpha")["ok"])
        original_scandir = os.scandir
        blocked = self.root / "src" / "private"

        def guarded_scandir(path):
            if Path(path) == blocked:
                raise PermissionError("fixture denied")
            return original_scandir(path)

        with patch("project_preview.manifest_audit.os.scandir", side_effect=guarded_scandir):
            result = self.index.audit_manifest_disk("alpha", directory="src")
        self.assertTrue(result["ok"], result)
        self.assertFalse(result["disk_observation"]["complete"])
        self.assertFalse(result["totals_exact"])
        self.assertNotIn("src/private/old.md", {item["path"] for item in result["differences"]})
        self.assertIn("src/private/old.md", {item["path"] for item in result["unobserved_saved_paths"]})
        self.assertIn("unreadable", {item["reason"] for item in result["unobserved_saved_paths"]})

    def test_missing_scope_is_safely_distinguished_from_ignored_and_bad_input(self) -> None:
        self._write("old/saved.md")
        self.assertTrue(self.index.refresh("alpha")["ok"])
        import shutil
        shutil.rmtree(self.root / "old")
        missing = self.index.audit_manifest_disk("alpha", directory="old")
        self.assertTrue(missing["ok"], missing)
        self.assertEqual(missing["disk_observation"]["scope_state"], "missing")
        self.assertEqual(missing["totals"]["missing_file_count"], 1)
        self.assertEqual(self.index.audit_manifest_disk("alpha", directory="../outside")["error"], "invalid_input")

    def test_include_does_not_hide_file_directory_identity_or_create_false_differences(self) -> None:
        self._write("slot-dir/child.py")
        self._write("plain.txt")
        self.assertTrue(self.index.refresh("alpha")["ok"])
        import shutil
        shutil.rmtree(self.root / "slot-dir")
        (self.root / "slot-dir").write_text("now a file\n", encoding="utf-8")
        (self.root / "plain.txt").unlink()
        (self.root / "plain.txt").mkdir()
        (self.root / "plain.txt" / "excluded.txt").write_text("not selected\n", encoding="utf-8")

        result = self.index.audit_manifest_disk("alpha", include=["**/*.py"], limit=50)
        self.assertTrue(result["ok"], result)
        by_path = {item["path"]: item for item in result["differences"]}
        self.assertEqual(by_path["slot-dir"]["kind"], "type_changed")
        self.assertEqual(by_path["plain.txt"]["kind"], "type_changed")
        self.assertNotIn("slot-dir", {item["path"] for item in result["differences"] if item["kind"] == "new_unindexed"})
        self.assertNotIn("plain.txt", {item["path"] for item in result["differences"] if item["kind"] == "new_unindexed"})
        self.assertNotIn("slot-dir/child.py", {item["path"] for item in result["differences"] if item["kind"] == "missing"})
        self.assertIn(
            {"path": "slot-dir/child.py", "reason": "blocked_by_type_change"},
            result["unobserved_saved_paths"],
        )
        self.assertNotIn("plain.txt/excluded.txt", {item["path"] for item in result["differences"]})

    def test_file_cursor_stales_when_disk_path_set_changes(self) -> None:
        self._write("scope/a.md")
        self._write("scope/b.md")
        self.assertTrue(self.index.refresh("alpha")["ok"])
        (self.root / "scope" / "a.md").unlink()
        (self.root / "scope" / "b.md").unlink()
        first = self.index.audit_manifest_disk("alpha", directory="scope", limit=1)
        self.assertTrue(first["ok"], first)
        self.assertIsNotNone(first["file_page"]["next_cursor"])
        (self.root / "scope" / "b.md").write_text("newly returned\n", encoding="utf-8")
        stale = self.index.audit_manifest_disk("alpha", cursor=first["file_page"]["next_cursor"])
        self.assertFalse(stale["ok"], stale)
        self.assertEqual(stale["error"], "stale_cursor")

    def test_file_cursor_stales_when_gitignore_semantics_change_with_same_metadata(self) -> None:
        self._write("src/goneA.md")
        self._write("src/goneB.md")
        self._write("src/other.md")
        self.assertTrue(self.index.refresh("alpha")["ok"])
        ignore_file = self._write("src/.gitignore", "goneA.md\n")
        original_stat = ignore_file.stat()
        for relative in ("src/goneA.md", "src/goneB.md", "src/other.md"):
            (self.root / Path(*relative.split("/"))).unlink()

        first = self.index.audit_manifest_disk(
            "alpha", directory="src", include=["**/*.md"], limit=1,
        )
        self.assertTrue(first["ok"], first)
        cursor = first["file_page"]["next_cursor"]
        self.assertTrue(cursor)
        ignore_file.write_text("goneB.md\n", encoding="utf-8")
        os.utime(ignore_file, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
        self.assertEqual(ignore_file.stat().st_size, original_stat.st_size)
        self.assertEqual(ignore_file.stat().st_mtime_ns, original_stat.st_mtime_ns)

        stale = self.index.audit_manifest_disk("alpha", cursor=cursor)
        self.assertFalse(stale["ok"], stale)
        self.assertEqual(stale["error"], "stale_cursor")

    def test_file_cursor_stales_when_registered_extra_exclusions_change(self) -> None:
        for relative in ("a-hidden.md", "gone.md", "z.md"):
            self._write(relative)
        self.assertTrue(self.index.refresh("alpha")["ok"])
        for relative in ("a-hidden.md", "gone.md", "z.md"):
            (self.root / relative).unlink()
        first = self.index.audit_manifest_disk("alpha", limit=1)
        self.assertTrue(first["ok"], first)
        self.assertIsNotNone(first["file_page"]["next_cursor"])

        self.store.register_project("alpha", self.root, excludes=["a-hidden.md"])
        self.index.sync_projects()
        stale = self.index.audit_manifest_disk("alpha", cursor=first["file_page"]["next_cursor"])
        self.assertFalse(stale["ok"], stale)
        self.assertEqual(stale["error"], "stale_cursor")

    def test_slow_final_ignore_check_cannot_claim_complete_scan(self) -> None:
        self._write("slow.md")
        self.assertTrue(self.index.refresh("alpha")["ok"])
        original = ProjectFiles._is_ignored

        def delayed(project, relative: str, *, is_dir: bool) -> bool:
            if relative == "slow.md":
                import time
                time.sleep(0.03)
            return original(project, relative, is_dir=is_dir)

        with patch("project_preview.manifest_audit.MAX_DISK_SECONDS", 0.01), \
             patch.object(ProjectFiles, "_is_ignored", delayed):
            result = self.index.audit_manifest_disk("alpha")
        self.assertTrue(result["ok"], result)
        self.assertFalse(result["disk_observation"]["complete"])
        self.assertEqual(result["disk_observation"]["stop_reason"], "disk_time_budget")
        self.assertFalse(result["file_page"]["complete"])
        self.assertFalse(result["totals_exact"])

    def test_final_owner_phase_cannot_return_success_after_total_deadline(self) -> None:
        self._write("gone.md")
        self.assertTrue(self.index.refresh("alpha")["ok"])
        (self.root / "gone.md").unlink()
        import project_preview.manifest_audit as audit_module
        original = audit_module._owner_query

        def delayed(*args, **kwargs):
            import time
            result = original(*args, **kwargs)
            time.sleep(0.12)
            return result

        with patch("project_preview.manifest_audit.MAX_TOTAL_SECONDS", 0.1), \
             patch("project_preview.manifest_audit._owner_query", side_effect=delayed):
            result = self.index.audit_manifest_disk("alpha")
        self.assertFalse(result["ok"], result)
        self.assertEqual(result["error"], "maintenance_query_budget_exceeded")
        self.assertEqual(result["stop_reason"], "total_time_budget")


if __name__ == "__main__":
    unittest.main()
