from __future__ import annotations

import tempfile
from pathlib import Path
import json
import unittest
import unittest

from project_preview.filesystem import ProjectFiles
from project_preview.index import ProjectIndex
from project_preview.store import IndexStore


class MaintenanceToolsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.base = Path(self.temporary.name)
        self.root = self.base / "项目"
        self.root.mkdir()
        self.data = self.base / "service-data"
        self.store = IndexStore(self.data)
        self.store.register_project("alpha", self.root, name="Maintenance fixture")
        self.project = ProjectFiles(self.root)
        self.index = ProjectIndex({"alpha": self.project}, self.store)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _write(self, relative: str, value: str = "source\n") -> None:
        path = self.root.joinpath(*relative.split("/"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value, encoding="utf-8")

    def _file_id(self, path: str) -> str:
        result = self.index.resolve_paths("alpha", [path])
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["results"][0]["ok"], result)
        return result["results"][0]["node_id"]

    def _token(self, path: str) -> str:
        result = self.index.preview("alpha", path)
        self.assertTrue(result["ok"], result)
        return result["version_token"]

    def _evidence(self, *paths: str) -> list[dict[str, str]]:
        return [{"path": path, "version_token": self._token(path)} for path in paths]

    def test_quality_audit_reports_saved_facts_and_independent_evidence_pages(self) -> None:
        self._write("docs/旧/说明.md")
        self._write("evidence/one.md")
        self._write("evidence/two.md")
        self._write("evidence/current.md")
        self.assertTrue(self.index.refresh("alpha")["ok"])
        target_id = self._file_id("docs/旧/说明.md")
        evidence = self._evidence("evidence/one.md", "evidence/two.md")
        current_evidence = self._evidence("evidence/current.md")
        result = self.index.update_map(
            "alpha",
            upsert_nodes=[
                {"id": "concept:history", "type": "Concept", "name": "History", "summary": "Historical source.",
                 "state": "confirmed", "lifecycle": "historical", "evidence": evidence},
                {"id": "concept:multi-role", "type": "Concept", "name": "Multi-role", "summary": "Current source.",
                 "state": "confirmed", "lifecycle": "implemented", "evidence": current_evidence},
                {"id": "concept:empty", "type": "Concept", "name": "No evidence", "summary": "Needs manual reading.",
                 "state": "tentative", "lifecycle": "implemented", "evidence": []},
            ],
            upsert_edges=[
                {"source_id": "concept:history", "relation": "maps_to", "target_id": target_id,
                 "roles": ["documentation"], "evidence": evidence},
                {"source_id": "concept:multi-role", "relation": "maps_to", "target_id": target_id,
                 "roles": ["implementation", "documentation"], "evidence": current_evidence},
                {"source_id": "concept:empty", "relation": "maps_to", "target_id": target_id},
            ],
        )
        self.assertTrue(result["ok"], result)

        # A stale saved observation is intentionally seeded in this temporary project.
        (self.root / "evidence" / "one.md").unlink()
        self.assertTrue(self.index.verify_freshness("alpha", "node", "concept:history")["ok"])
        with self.store._connection() as connection:
            freshness_before = connection.execute(
                "SELECT COUNT(*) FROM node_freshness WHERE project_id='alpha'"
            ).fetchone()[0]

        first = self.index.audit_map_quality(
            "alpha", directory="docs/旧", target_path="docs/旧/说明.md", limit=1,
        )
        self.assertTrue(first["ok"], first)
        self.assertFalse(first["freshness_checked_this_call"])
        self.assertEqual(first["total_candidates"], 3)
        self.assertFalse(first["complete"])
        all_entries = list(first["entries"])
        cursor = first["next_cursor"]
        while cursor:
            page = self.index.audit_map_quality("alpha", limit=1, cursor=cursor)
            self.assertTrue(page["ok"], page)
            all_entries.extend(page["entries"])
            cursor = page["next_cursor"]

        by_concept = {item["concept"]["node_id"]: item for item in all_entries}
        history = by_concept["concept:history"]
        history_codes = {item["code"] for item in history["reasons"]}
        self.assertIn("historical_owner_review", history_codes)
        self.assertIn("saved_freshness_stale", history_codes)
        self.assertEqual(history["concept"]["lifecycle"], "historical")
        self.assertEqual(history["mapping"]["target_path"], "docs/旧/说明.md")
        self.assertFalse(history["concept"]["evidence"]["complete"])
        self.assertIsNotNone(history["concept"]["evidence"]["next_cursor"])
        multi = by_concept["concept:multi-role"]
        self.assertEqual(multi["mapping"]["roles"], ["documentation", "implementation"])
        self.assertNotIn("role_unspecified", {item["code"] for item in multi["reasons"]})
        bare_codes = {item["code"] for item in by_concept["concept:empty"]["reasons"]}
        self.assertTrue({"role_unspecified", "mapping_evidence_missing", "concept_evidence_missing"} <= bare_codes)

        evidence_cursor = history["concept"]["evidence"]["next_cursor"]
        observed_paths = set(history["concept"]["evidence"]["paths"][0]["path"] for _ in (0,))
        while evidence_cursor:
            page = self.index.audit_map_quality("alpha", evidence_cursor=evidence_cursor)
            self.assertTrue(page["ok"], page)
            observed_paths.update(item["path"] for item in page["evidence"])
            evidence_cursor = page["evidence_page"]["next_cursor"]
        self.assertEqual(observed_paths, {"evidence/one.md", "evidence/two.md"})
        with self.store._connection() as connection:
            freshness_after = connection.execute(
                "SELECT COUNT(*) FROM node_freshness WHERE project_id='alpha'"
            ).fetchone()[0]
        self.assertEqual(freshness_after, freshness_before)

        wide_profile = {
            "wide": {
                "directory": "docs/旧",
                "include": ["**", *(["x" * 256] * 31)],
                "exclude": [],
                "description": "large rule profile",
            }
        }
        configured = self.index.initialize_project(
            str(self.root), "Maintenance fixture", dry_run=False, scope_presets=wide_profile,
        )
        self.assertTrue(configured["ok"], configured)
        wide = self.index.audit_map_quality("alpha", scope_name="wide", limit=1)
        self.assertTrue(wide["ok"], wide)
        self.assertTrue(wide["effective_query"]["scope_profile_summary"]["details_omitted_for_output_budget"])
        self.assertLessEqual(len(wide["next_cursor"]), 8_192)
        continued = self.index.audit_map_quality("alpha", cursor=wide["next_cursor"], limit=1)
        self.assertTrue(continued["ok"], continued)
        self.assertEqual(continued["effective_query"]["scope_name"], "wide")

    def test_migration_plan_keeps_missing_old_evidence_and_pages_directory_impacts(self) -> None:
        self._write("旧/说明.md")
        self._write("旧/依据一.md")
        self._write("旧/依据二.md")
        self._write("新/说明.md")
        self.assertTrue(self.index.refresh("alpha")["ok"])
        target_id = self._file_id("旧/说明.md")
        evidence = self._evidence("旧/依据一.md", "旧/依据二.md")
        result = self.index.update_map(
            "alpha",
            upsert_nodes=[
                {"id": "module:owner", "type": "Module", "name": "Owner", "summary": "Group.",
                 "state": "tentative", "lifecycle": "implemented", "evidence": []},
                {"id": "concept:owner", "type": "Concept", "name": "Owner concept", "summary": "Maps the document.",
                 "state": "confirmed", "lifecycle": "historical", "evidence": evidence},
            ],
            upsert_edges=[
                {"source_id": "concept:owner", "relation": "maps_to", "target_id": target_id,
                 "roles": ["documentation"], "evidence": evidence},
                {"source_id": "module:owner", "relation": "contains", "target_id": target_id},
            ],
        )
        self.assertTrue(result["ok"], result)
        (self.root / "旧" / "依据一.md").unlink()
        (self.root / "旧" / "依据二.md").unlink()
        self.assertTrue(self.index.refresh("alpha", "旧")["ok"])

        moves = [{"old_path": "旧", "new_path": "新", "kind": "directory"}]
        first = self.index.plan_path_migration("alpha", moves=moves, limit=1)
        self.assertTrue(first["ok"], first)
        self.assertTrue(first["plan_only"])
        self.assertFalse(first["execution_performed"])
        self.assertFalse(first["review_complete"])
        self.assertTrue(first["directory_expansion_complete"])
        summary = first["moves"][0]
        self.assertEqual(summary["potential_file_cascade"]["maps_to_edges"], 1)
        self.assertEqual(summary["potential_file_cascade"]["contains_edges"], 2)
        self.assertEqual(summary["potential_file_cascade"]["other_direct_edges"], 0)
        self.assertEqual(summary["proposed_descendant_disk_observation"]["missing_file_count"], 2)

        impacts = list(first["impacts"])
        cursor = first["next_cursor"]
        while cursor:
            page = self.index.plan_path_migration("alpha", moves=moves, cursor=cursor, limit=1)
            self.assertTrue(page["ok"], page)
            impacts.extend(page["impacts"])
            cursor = page["next_cursor"]
        relation_impacts = [item for item in impacts if item["kind"] == "direct_relation"]
        self.assertEqual({item["relation"] for item in relation_impacts}, {"maps_to", "contains"})
        evidence_owners = [item for item in impacts if item["kind"] == "evidence_owner"]
        self.assertEqual(len(evidence_owners), 2)
        incomplete = [item for item in evidence_owners if not item["evidence_complete"]]
        self.assertEqual(len(incomplete), 2)
        self.assertTrue(all(item["evidence_next_cursor"] for item in incomplete))

        owner_paths = set()
        for owner in incomplete:
            owner_paths.update(item["path"] for item in owner["evidence_paths"])
            cursor = owner["evidence_next_cursor"]
            while cursor:
                page = self.index.plan_path_migration("alpha", moves=moves, evidence_cursor=cursor)
                self.assertTrue(page["ok"], page)
                owner_paths.update(item["path"] for item in page["evidence_paths"])
                self.assertTrue(page["evidence_page"]["complete"])
                cursor = page["evidence_page"]["next_cursor"]
        self.assertEqual(owner_paths, {"旧/依据一.md", "旧/依据二.md"})

        missing_old = self.index.plan_path_migration(
            "alpha", moves=[{"old_path": "旧/依据一.md", "new_path": "新/缺失.md", "kind": "file"}],
        )
        self.assertTrue(missing_old["ok"], missing_old)
        self.assertEqual(missing_old["moves"][0]["old_disk_state"]["state"], "missing")
        self.assertTrue(missing_old["moves"][0]["potential_file_cascade"]["relationship_history_may_already_be_cascaded"])
        self.assertTrue(any(item["kind"] == "evidence_owner" for item in missing_old["impacts"]))

    def test_migration_long_paths_resume_with_hash_bound_query(self) -> None:
        long_old = "long/" + "/".join(["segment0123456789"] * 45) + "/old.md"
        long_new = "long-new/" + "/".join(["segment0123456789"] * 45) + "/new.md"
        self.assertLess(len(long_old), 4_096)
        for node_id, name in (("concept:long-a", "Long A"), ("concept:long-b", "Long B")):
            created = self.index.update_map(
                "alpha", upsert_nodes=[{"id": node_id, "type": "Concept", "name": name,
                    "summary": "Historical path evidence.", "state": "tentative", "lifecycle": "historical", "evidence": []}],
            )
            self.assertTrue(created["ok"], created)
        with self.store._connection() as connection:
            for node_id in ("concept:long-a", "concept:long-b"):
                connection.execute(
                    "INSERT INTO node_evidence(node_id,project_id,file_path,version_token,created_at) VALUES(?,?,?,?,?)",
                    (node_id, "alpha", long_old, "historical-token", "2026-10-01T00:00:00Z"),
                )

        moves = [{"old_path": long_old, "new_path": long_new, "kind": "file"}]
        first = self.index.plan_path_migration("alpha", moves=moves, limit=1)
        self.assertTrue(first["ok"], first)
        self.assertLessEqual(len(first["next_cursor"]), 8_192)
        self.assertFalse(first["complete"])
        second = self.index.plan_path_migration("alpha", moves=moves, cursor=first["next_cursor"], limit=1)
        self.assertTrue(second["ok"], second)
        self.assertEqual(len(first["impacts"]), 1)
        self.assertEqual(len(second["impacts"]), 1)


if __name__ == "__main__":
    import unittest
    unittest.main()
