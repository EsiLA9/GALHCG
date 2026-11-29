from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from project_preview.filesystem import ProjectFiles
from project_preview.index import ProjectIndex
from project_preview.readonly_maintenance import ReadBudgetExceeded, open_read_snapshot
from project_preview.store import IndexStore


class MaintenanceAuditMigrationContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.base = Path(self.temporary.name)
        self.root = self.base / "项目"
        self.root.mkdir()
        self.store = IndexStore(self.base / "service-data")
        self.store.register_project("alpha", self.root, name="Audit and migration fixture")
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

    def _evidence(self, *paths: str) -> list[dict[str, str]]:
        return [{"path": path, "version_token": self._token(path)} for path in paths]

    def _counts(self) -> dict[str, int | str]:
        with self.store._connection() as connection:
            result: dict[str, int | str] = {
                "map_revision": connection.execute(
                    "SELECT map_revision FROM projects WHERE project_id='alpha'"
                ).fetchone()[0]
            }
            for table in (
                "map_nodes", "map_edges", "files", "refresh_runs",
                "node_evidence", "edge_evidence", "node_freshness", "edge_freshness",
            ):
                result[table] = connection.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE project_id='alpha'"
                ).fetchone()[0]
        return result

    def test_audit_roles_lifecycles_and_evidence_have_independent_cursors(self) -> None:
        self._write("文档/目标.md")
        self._write("依据/历史一.md")
        self._write("依据/历史二.md")
        self._write("依据/现行.md")
        self.assertTrue(self.index.refresh("alpha")["ok"])
        target = self.index.resolve_paths("alpha", ["文档/目标.md"])["results"][0]["node_id"]
        result = self.index.update_map(
            "alpha",
            upsert_nodes=[
                {"id": "concept:historical", "type": "Concept", "name": "历史", "summary": "",
                 "state": "tentative", "lifecycle": "historical",
                 "evidence": self._evidence("依据/历史一.md", "依据/历史二.md")},
                {"id": "concept:proposed", "type": "Concept", "name": "提案", "summary": "",
                 "state": "tentative", "lifecycle": "proposed", "evidence": []},
                {"id": "concept:unspecified-role", "type": "Concept", "name": "未标角色", "summary": "",
                 "state": "tentative", "lifecycle": "implemented", "evidence": []},
            ],
            upsert_edges=[
                {"source_id": "concept:historical", "relation": "maps_to", "target_id": target,
                 "roles": ["documentation"], "evidence": self._evidence("依据/历史一.md", "依据/历史二.md")},
                {"source_id": "concept:proposed", "relation": "maps_to", "target_id": target,
                 "roles": ["implementation"]},
                {"source_id": "concept:unspecified-role", "relation": "maps_to", "target_id": target},
            ],
        )
        self.assertTrue(result["ok"], result)

        first = self.index.audit_map_quality("alpha", target_path="文档/目标.md", limit=3)
        self.assertTrue(first["ok"], first)
        by_id = {item["concept"]["node_id"]: item for item in first["entries"]}
        self.assertEqual(set(by_id), {"concept:historical", "concept:proposed", "concept:unspecified-role"})
        self.assertIn("historical_owner_review", {reason["code"] for reason in by_id["concept:historical"]["reasons"]})
        self.assertIn("proposed_owner_review", {reason["code"] for reason in by_id["concept:proposed"]["reasons"]})
        self.assertIn("role_unspecified", {reason["code"] for reason in by_id["concept:unspecified-role"]["reasons"]})
        historical = by_id["concept:historical"]
        self.assertTrue(historical["concept"]["evidence"]["next_cursor"])
        self.assertTrue(historical["mapping"]["evidence"]["next_cursor"])

        # Candidate-page and owner-Evidence cursors are separate contracts. Evidence
        # continuation restores its owner and scope from the signed cursor alone.
        for evidence_preview in (historical["concept"]["evidence"], historical["mapping"]["evidence"]):
            cursor = evidence_preview["next_cursor"]
            paths = {entry["path"] for entry in evidence_preview["paths"]}
            while cursor:
                page = self.index.audit_map_quality("alpha", evidence_cursor=cursor)
                self.assertTrue(page["ok"], page)
                paths.update(entry["path"] for entry in page["evidence"])
                cursor = page["evidence_page"]["next_cursor"]
            self.assertEqual(paths, {"依据/历史一.md", "依据/历史二.md"})

    def test_scope_configuration_change_invalidates_audit_cursor(self) -> None:
        self._write("docs/一.md")
        self._write("docs/二.md")
        self.assertTrue(self.index.refresh("alpha")["ok"])
        nodes = [
            {"id": f"concept:scope-{number}", "type": "Concept", "name": f"范围 {number}", "summary": "",
             "state": "tentative", "lifecycle": "implemented", "evidence": []}
            for number in (1, 2)
        ]
        file_ids = [self.index.resolve_paths("alpha", [path])["results"][0]["node_id"] for path in ("docs/一.md", "docs/二.md")]
        edges = [
            {"source_id": node["id"], "relation": "maps_to", "target_id": file_id}
            for node, file_id in zip(nodes, file_ids, strict=True)
        ]
        self.assertTrue(self.index.update_map("alpha", upsert_nodes=nodes, upsert_edges=edges)["ok"])
        profile = {"team": {"directory": "docs", "include": ["**"], "exclude": [], "description": "first"}}
        self.assertTrue(self.index.initialize_project(str(self.root), "Audit and migration fixture", dry_run=False, scope_presets=profile)["ok"])
        first = self.index.audit_map_quality("alpha", scope_name="team", limit=1)
        self.assertTrue(first["ok"], first)
        self.assertTrue(first["next_cursor"])

        changed = {"team": {"directory": "docs", "include": ["一.md"], "exclude": [], "description": "changed"}}
        self.assertTrue(self.index.initialize_project(str(self.root), "Audit and migration fixture", dry_run=False, scope_presets=changed)["ok"])
        continuation = self.index.audit_map_quality("alpha", cursor=first["next_cursor"])
        self.assertFalse(continuation["ok"])
        self.assertEqual(continuation["error"], "stale_cursor")

    def test_current_no_evidence_does_not_hide_cached_fresh_observation(self) -> None:
        self._write("docs/target.md")
        self._write("evidence/proof.md")
        self.assertTrue(self.index.refresh("alpha")["ok"])
        target = self.index.resolve_paths("alpha", ["docs/target.md"])["results"][0]["node_id"]
        result = self.index.update_map(
            "alpha",
            upsert_nodes=[{
                "id": "concept:cached-fresh", "type": "Concept", "name": "Cached fresh", "summary": "",
                "state": "confirmed", "lifecycle": "implemented", "evidence": self._evidence("evidence/proof.md"),
            }],
            upsert_edges=[{
                "source_id": "concept:cached-fresh", "relation": "maps_to", "target_id": target,
                "roles": ["documentation"],
            }],
        )
        self.assertTrue(result["ok"], result)
        checked = self.index.verify_freshness("alpha", "node", "concept:cached-fresh")
        self.assertTrue(checked["ok"], checked)
        self.assertEqual(checked["freshness"]["status"], "fresh")
        saved_observed_at = checked["freshness"]["observed_at"]

        # Preserve a historical observation while modeling a legacy/current-saved
        # Evidence removal, so a read-only query can prove those facts separately.
        with self.store._connection() as connection:
            connection.execute(
                "DELETE FROM node_evidence WHERE project_id='alpha' AND node_id='concept:cached-fresh'"
            )

        audited = self.index.audit_map_quality("alpha", target_path="docs/target.md")
        self.assertTrue(audited["ok"], audited)
        entry = next(item for item in audited["entries"] if item["concept"]["node_id"] == "concept:cached-fresh")
        freshness = entry["concept"]["freshness"]
        self.assertEqual(freshness["status"], "no_evidence")
        self.assertEqual(freshness["source"], "current_saved_evidence_state")
        self.assertEqual(freshness["current_evidence_state"], "no_evidence")
        self.assertEqual(freshness["evidence_count"], 0)
        self.assertEqual(freshness["cached_observation"]["status"], "fresh")
        self.assertEqual(freshness["cached_observation"]["observed_at"], saved_observed_at)
        self.assertIsNone(freshness["observed_at"])
        self.assertIn("concept_evidence_missing", {reason["code"] for reason in entry["reasons"]})

    def test_directory_migration_covers_direct_relations_old_evidence_and_disk_states_read_only(self) -> None:
        self._write(".gitignore", "新/evidence-ignored.md\n")
        self._write("旧/说明.md")
        self._write("旧/evidence-missing.md")
        self._write("旧/evidence-ignored.md")
        self._write("新/说明.md")
        self._write("新/evidence-ignored.md")
        self.assertTrue(self.index.refresh("alpha")["ok"])
        file_id = self.index.resolve_paths("alpha", ["旧/说明.md"])["results"][0]["node_id"]
        evidence = self._evidence("旧/evidence-missing.md", "旧/evidence-ignored.md")
        updated = self.index.update_map(
            "alpha",
            upsert_nodes=[
                {"id": "module:direct-owner", "type": "Module", "name": "直接所有者", "summary": "",
                 "state": "tentative", "lifecycle": "implemented", "evidence": []},
                {"id": "concept:direct-map", "type": "Concept", "name": "直接映射", "summary": "",
                 "state": "tentative", "lifecycle": "historical", "evidence": evidence},
            ],
            upsert_edges=[
                {"source_id": "module:direct-owner", "relation": "contains", "target_id": file_id},
                {"source_id": "concept:direct-map", "relation": "maps_to", "target_id": file_id,
                 "roles": ["documentation"]},
            ],
        )
        self.assertTrue(updated["ok"], updated)
        (self.root / "旧" / "evidence-missing.md").unlink()
        (self.root / "旧" / "evidence-ignored.md").unlink()
        self.assertTrue(self.index.refresh("alpha", "旧")["ok"])

        moves = [{"old_path": "旧", "new_path": "新", "kind": "directory"}]
        before = self._counts()
        with open_read_snapshot(self.index.semantic_map, "alpha") as snapshot:
            self.assertIsNotNone(snapshot)
            self.assertEqual(snapshot.connection.execute("PRAGMA query_only").fetchone()[0], 1)
            with self.assertRaises(sqlite3.OperationalError):
                snapshot.connection.execute("UPDATE projects SET map_revision=map_revision+1 WHERE project_id='alpha'")

        first = self.index.plan_path_migration("alpha", moves=moves, limit=1)
        self.assertTrue(first["ok"], first)
        self.assertTrue(first["plan_only"])
        self.assertFalse(first["execution_performed"])
        summary = first["moves"][0]
        self.assertEqual(summary["potential_file_cascade"]["maps_to_edges"], 1)
        self.assertEqual(summary["manifest_expansion"]["evidence_reference_outside_manifest_count"], 2)
        observation = summary["proposed_descendant_disk_observation"]
        self.assertEqual(observation["missing_file_count"], 1)
        self.assertEqual(observation["ignored_file_count"], 1)

        impacts = list(first["impacts"])
        cursor = first["next_cursor"]
        while cursor:
            page = self.index.plan_path_migration("alpha", moves=moves, cursor=cursor, limit=1)
            self.assertTrue(page["ok"], page)
            impacts.extend(page["impacts"])
            cursor = page["next_cursor"]
        relation_impacts = [item for item in impacts if item["kind"] == "direct_relation"]
        with self.store._connection() as connection:
            expected_rows = connection.execute(
                    "SELECT edge_id,relation FROM map_edges WHERE project_id='alpha' AND (source_id=? OR target_id=?)",
                    (file_id, file_id),
                ).fetchall()
            expected_edges = {row["edge_id"] for row in expected_rows}
            expected_relations: dict[str, int] = {}
            for row in expected_rows:
                expected_relations[row["relation"]] = expected_relations.get(row["relation"], 0) + 1
        self.assertEqual({item["edge_id"] for item in relation_impacts}, expected_edges)
        self.assertIn("contains", {item["relation"] for item in relation_impacts})
        self.assertEqual(summary["potential_file_cascade"]["contains_edges"], expected_relations.get("contains", 0))
        self.assertEqual(summary["potential_file_cascade"]["maps_to_edges"], expected_relations.get("maps_to", 0))
        self.assertEqual(summary["potential_file_cascade"]["other_direct_edges"], sum(
            count for relation, count in expected_relations.items() if relation not in {"contains", "maps_to"}
        ))
        evidence_owner = next(item for item in impacts if item["kind"] == "evidence_owner")
        self.assertFalse(evidence_owner["evidence_complete"])
        self.assertTrue(evidence_owner["evidence_next_cursor"])
        paths = {entry["path"] for entry in evidence_owner["evidence_paths"]}
        evidence_cursor = evidence_owner["evidence_next_cursor"]
        while evidence_cursor:
            page = self.index.plan_path_migration("alpha", moves=moves, evidence_cursor=evidence_cursor)
            self.assertTrue(page["ok"], page)
            paths.update(entry["path"] for entry in page["evidence_paths"])
            evidence_cursor = page["evidence_page"]["next_cursor"]
        self.assertEqual(paths, {"旧/evidence-missing.md", "旧/evidence-ignored.md"})
        self.assertEqual(self._counts(), before)

    def test_unsafe_move_paths_are_rejected_and_read_budgets_interrupt_python_work(self) -> None:
        self._write("old.md")
        self.assertTrue(self.index.refresh("alpha")["ok"])
        for unsafe in ("../outside.md", "/absolute/path", "C:\\outside.md", "folder/../../escape", "bad\x00path"):
            result = self.index.plan_path_migration(
                "alpha", moves=[{"old_path": unsafe, "new_path": "safe/new.md", "kind": "file"}],
            )
            self.assertFalse(result["ok"], (unsafe, result))
            self.assertEqual(result["error"], "invalid_input")
        oversized_moves = [
            {"old_path": f"old-{number}-" + "a" * 3_000,
             "new_path": f"new-{number}-" + "b" * 3_000, "kind": "file"}
            for number in range(3)
        ]
        oversized = self.index.plan_path_migration("alpha", moves=oversized_moves)
        self.assertFalse(oversized["ok"])
        self.assertEqual(oversized["error"], "invalid_input")
        self.assertIn("字节", oversized["message"])

        import project_preview.maintenance_audit as audit_module
        import project_preview.migration_plan as migration_module

        self._write("docs/target.md")
        self.assertTrue(self.index.refresh("alpha")["ok"])
        target = self.index.resolve_paths("alpha", ["docs/target.md"])["results"][0]["node_id"]
        self.assertTrue(self.index.update_map(
            "alpha",
            upsert_nodes=[{"id": "concept:budget", "type": "Concept", "name": "Budget", "summary": "",
                           "state": "tentative", "lifecycle": "historical", "evidence": []}],
            upsert_edges=[{"source_id": "concept:budget", "relation": "maps_to", "target_id": target}],
        )["ok"])

        def force_budget_after_result_rows(module: object, marker: str, invoke: object) -> dict[str, object]:
            original_open = module.open_read_snapshot

            @contextmanager
            def interrupted_snapshot(semantic: object, project_id: str):
                with original_open(semantic, project_id) as snapshot:
                    if snapshot is None:
                        yield None
                        return
                    original_read_rows = snapshot.read_rows
                    armed = False

                    def read_rows(sql: str, params: tuple[object, ...] = ()):
                        nonlocal armed
                        rows = original_read_rows(sql, params)
                        if marker in sql:
                            armed = True
                        return rows

                    original_check = snapshot.check

                    def check() -> None:
                        if armed:
                            raise ReadBudgetExceeded("time_budget")
                        original_check()

                    snapshot.read_rows = read_rows
                    snapshot.check = check
                    yield snapshot

            with patch.object(module, "open_read_snapshot", interrupted_snapshot):
                return invoke()

        audit = force_budget_after_result_rows(
            audit_module, "FROM map_edges e JOIN",
            lambda: self.index.audit_map_quality("alpha", target_path="docs/target.md"),
        )
        self.assertEqual(audit["error"], "maintenance_query_budget_exceeded", audit)
        migration = force_budget_after_result_rows(
            migration_module, "FROM map_edges WHERE project_id=?",
            lambda: self.index.plan_path_migration(
                "alpha", moves=[{"old_path": "docs", "new_path": "new-docs", "kind": "directory"}],
            ),
        )
        self.assertEqual(migration["error"], "maintenance_query_budget_exceeded", migration)

    def test_duplicate_old_and_new_paths_are_reported_as_stop_points(self) -> None:
        duplicate_cases = (
            (
                [
                    {"old_path": "旧/甲.md", "new_path": "新/甲.md", "kind": "file"},
                    {"old_path": "旧/甲.md", "new_path": "新/乙.md", "kind": "file"},
                ],
                "duplicate_old_path",
            ),
            (
                [
                    {"old_path": "旧/甲.md", "new_path": "新/同名.md", "kind": "file"},
                    {"old_path": "旧/乙.md", "new_path": "新/同名.md", "kind": "file"},
                ],
                "duplicate_new_path",
            ),
        )
        for moves, expected_blocker in duplicate_cases:
            with self.subTest(blocker=expected_blocker):
                result = self.index.plan_path_migration("alpha", moves=moves)
                self.assertTrue(result["ok"], result)
                self.assertTrue(all(
                    expected_blocker in summary["blockers_or_stop_points"]
                    for summary in result["moves"]
                ), result["moves"])


if __name__ == "__main__":
    unittest.main()
