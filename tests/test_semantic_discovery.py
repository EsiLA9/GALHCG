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
from project_preview.semantic_discovery import match_fields, regional_goal_terms
from project_preview.store import IndexStore, StoreError


class SemanticDiscoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.root = self.base / "project"
        (self.root / "src").mkdir(parents=True)
        (self.root / "src" / "proof.py").write_text("def proof():\n    return True\n", encoding="utf-8")
        self.store = IndexStore(self.base / "service-data")
        self.project = ProjectFiles(self.root)
        self.store.register_project("alpha", self.project.root)
        self.index = ProjectIndex({"alpha": self.project}, self.store)
        self.assertTrue(self.index.refresh("alpha")["ok"])

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _token(self) -> str:
        preview = self.index.preview("alpha", "src/proof.py")
        self.assertTrue(preview["ok"], preview)
        self.assertEqual(preview["version_token_status"], "available", preview)
        return preview["version_token"]

    def _file_id(self) -> str:
        return next(
            item["node_id"] for item in self.index.list_files("alpha")["entries"]
            if item["path"] == "src/proof.py"
        )

    @staticmethod
    def _node(node_id: str, name: str, **options):
        result = {
            "id": node_id,
            "type": options.get("type", "Concept"),
            "name": name,
            "summary": options.get("summary", ""),
            "aliases": options.get("aliases", []),
            "state": options.get("state", "tentative"),
            "evidence": options.get("evidence", []),
        }
        if "lifecycle" in options:
            result["lifecycle"] = options["lifecycle"]
        return result

    def test_bounded_regional_goal_variants_are_explained_and_paginated_after_direct_matches(self) -> None:
        nodes = [
            self._node("concept:exact-goal", "区域成就目标"),
            self._node("concept:direct-goal", "区域成就目标实施说明"),
            self._node("concept:attainment", "地区目标达成跟踪"),
            self._node("concept:completion", "区域目标完成度"),
            self._node("concept:alias-variant", "异地目标管理", aliases=["地区目标达成路径"]),
            self._node("concept:summary-variant", "效能观测", summary="区域目标完成记录"),
            self._node("concept:near-population", "区域人口变化指标"),
            self._node("concept:near-no-region", "目标达成评价"),
            self._node("concept:near-no-goal", "区域历史成就展览"),
            self._node("concept:far-apart", "区域一二三四五六七八九十目标成就"),
        ]
        saved = self.index.update_map("alpha", upsert_nodes=nodes)
        self.assertTrue(saved["ok"], saved)

        page_one = self.index.search_map(
            "alpha", "区域成就目标", case_sensitive=False,
            node_types=["Concept"], limit=1,
        )
        self.assertTrue(page_one["ok"], page_one)
        self.assertEqual(page_one["total"], 6)
        self.assertEqual(page_one["results"][0]["id"], "concept:exact-goal")
        self.assertEqual(page_one["results"][0]["match_mode"], "exact")
        self.assertEqual(page_one["results"][0]["matched_fields"], ["name"])
        self.assertEqual(page_one["next_offset"], 1)

        remaining = []
        offset = page_one["next_offset"]
        while offset is not None:
            page = self.index.search_map(
                "alpha", "区域成就目标", case_sensitive=False,
                node_types=["Concept"], limit=2, offset=offset,
            )
            self.assertTrue(page["ok"], page)
            remaining.extend(page["results"])
            offset = page["next_offset"]
        ids = [page_one["results"][0]["id"], *(item["id"] for item in remaining)]
        self.assertEqual(ids[:2], ["concept:exact-goal", "concept:direct-goal"])
        self.assertEqual(set(ids), {
            "concept:exact-goal", "concept:direct-goal", "concept:attainment",
            "concept:completion", "concept:alias-variant", "concept:summary-variant",
        })
        by_id = {item["id"]: item for item in [page_one["results"][0], *remaining]}
        self.assertEqual(by_id["concept:direct-goal"]["match_mode"], "direct")
        self.assertEqual(by_id["concept:attainment"]["match_mode"], "curated_variant")
        self.assertEqual(by_id["concept:attainment"]["matched_terms"], ["地区", "目标", "达成"])
        self.assertEqual(by_id["concept:alias-variant"]["matched_fields"], ["aliases"])
        self.assertEqual(by_id["concept:summary-variant"]["matched_fields"], ["summary"])
        self.assertTrue(all(item["lifecycle"] == "unspecified" for item in by_id.values()))

    def test_direct_map_search_still_obeys_case_sensitivity(self) -> None:
        saved = self.index.update_map(
            "alpha", upsert_nodes=[self._node("concept:navigation", "Navigation")],
        )
        self.assertTrue(saved["ok"], saved)
        sensitive = self.index.search_map("alpha", "nav", case_sensitive=True, node_types=["Concept"])
        insensitive = self.index.search_map("alpha", "nav", case_sensitive=False, node_types=["Concept"])
        self.assertEqual(sensitive["total"], 0)
        self.assertEqual(insensitive["results"][0]["id"], "concept:navigation")
        self.assertEqual(insensitive["results"][0]["match_mode"], "direct")

    def test_unrecognized_query_qualifiers_disable_variant_fallback_but_keep_literal_search(self) -> None:
        saved = self.index.update_map(
            "alpha",
            upsert_nodes=[
                self._node("concept:variant-only", "地区目标达成"),
                self._node("concept:permission-literal", "区域成就目标权限验证"),
                self._node("concept:x-literal", "区域成就目标X"),
            ],
        )
        self.assertTrue(saved["ok"], saved)

        permission_query = self.index.search_map(
            "alpha", "区域成就目标权限验证", case_sensitive=False, node_types=["Concept"],
        )
        self.assertEqual(permission_query["total"], 1)
        self.assertEqual(permission_query["results"][0]["id"], "concept:permission-literal")
        self.assertEqual(permission_query["results"][0]["match_mode"], "exact")

        suffixed_query = self.index.search_map(
            "alpha", "区域成就目标X", case_sensitive=False, node_types=["Concept"],
        )
        self.assertEqual(suffixed_query["total"], 1)
        self.assertEqual(suffixed_query["results"][0]["id"], "concept:x-literal")
        self.assertEqual(suffixed_query["results"][0]["match_mode"], "exact")

        self.assertIsNone(regional_goal_terms("区域成就目标权限验证", case_sensitive=False))
        self.assertIsNone(regional_goal_terms("区域成就目标X", case_sensitive=False))

    def test_repetitive_long_summary_uses_bounded_phrase_window(self) -> None:
        families = regional_goal_terms("区域成就目标", case_sensitive=False)
        self.assertIsNotNone(families)
        long_summary = ("区域目标成就" * 83) + "区域"
        self.assertEqual(len(long_summary), 500)
        result = match_fields(
            "区域成就目标", {"summary": long_summary},
            case_sensitive=False, variant_families=families,
        )
        self.assertEqual(result["match_mode"], "curated_variant")
        self.assertEqual(result["matched_fields"], ["summary"])
        self.assertEqual(result["matched_terms"], ["区域", "目标", "成就"])

    def test_traverse_output_budget_reports_truncation_and_no_progress_without_cursor(self) -> None:
        nodes = [self._node("concept:budget-center", "Budget center", summary="x" * 500)]
        nodes.extend(
            self._node(f"concept:budget-leaf-{number:02d}", f"Budget leaf {number:02d}", summary="x" * 500)
            for number in range(10)
        )
        edges = [{
            "source_id": "concept:budget-center", "relation": "contains",
            "target_id": f"concept:budget-leaf-{number:02d}",
        } for number in range(10)]
        saved = self.index.update_map("alpha", upsert_nodes=nodes, upsert_edges=edges)
        self.assertTrue(saved["ok"], saved)

        with patch("project_preview.semantic_map.MAX_MAP_OUTPUT_BYTES", 4_000):
            limited = self.index.traverse("alpha", "concept:budget-center", max_depth=1)
        self.assertTrue(limited["output_limited"])
        self.assertTrue(limited["truncated"])
        self.assertFalse(limited["complete"])
        self.assertEqual(limited["stop_reason"], "output_budget")
        self.assertIsNotNone(limited["next_cursor"])
        self.assertLessEqual(len(json.dumps(limited, ensure_ascii=False, separators=(",", ":")).encode("utf-8")), 4_000)

        huge = self._node(
            "concept:budget-oversized", "N" * 120, summary="x" * 500,
            aliases=[f"alias-{number:02d}-" + "z" * 110 for number in range(20)],
        )
        saved_huge = self.index.update_map("alpha", upsert_nodes=[huge])
        self.assertTrue(saved_huge["ok"], saved_huge)
        with patch("project_preview.semantic_map.MAX_MAP_OUTPUT_BYTES", 1_200):
            no_progress = self.index.traverse("alpha", "concept:budget-oversized", max_depth=0)
        self.assertTrue(no_progress["output_limited"])
        self.assertTrue(no_progress["truncated"])
        self.assertFalse(no_progress["complete"])
        self.assertEqual(no_progress["stop_reason"], "output_budget")
        self.assertIsNone(no_progress["next_cursor"])
        self.assertEqual(no_progress["continuation_unavailable"], "no_progress_possible")
        self.assertLessEqual(len(json.dumps(no_progress, ensure_ascii=False, separators=(",", ":")).encode("utf-8")), 1_200)

    def test_proposal_relation_is_directed_and_lifecycle_is_independent_from_state(self) -> None:
        token = self._token()
        evidence = [{"path": "src/proof.py", "version_token": token}]
        created = self.index.update_map(
            "alpha",
            upsert_nodes=[
                self._node("concept:proposal", "未实施的提案", lifecycle="proposed", state="confirmed", evidence=evidence),
                self._node("concept:current", "当前机制", lifecycle="implemented", state="confirmed", evidence=evidence),
            ],
            upsert_edges=[{
                "source_id": "concept:proposal", "relation": "proposes_for", "target_id": "concept:current",
            }],
        )
        self.assertTrue(created["ok"], created)

        plan = self.index.plan_map_updates(
            "alpha",
            upsert_nodes=[self._node("concept:next-proposal", "后续提案", lifecycle="proposed")],
            upsert_edges=[{
                "source_id": "concept:next-proposal", "relation": "proposes_for", "target_id": "concept:current",
            }],
        )
        self.assertTrue(plan["ok"], plan)
        self.assertTrue(plan["structure_complete"])

        outgoing = self.index.context("alpha", "concept:proposal")
        self.assertTrue(outgoing["ok"], outgoing)
        self.assertEqual(outgoing["node"]["state"], "confirmed")
        self.assertEqual(outgoing["node"]["lifecycle"], "proposed")
        proposal_link = next(item for item in outgoing["neighbors"] if item["relation"] == "proposes_for")
        self.assertEqual(proposal_link["direction"], "outgoing")
        self.assertEqual(proposal_link["edge_direction"], "source_to_target")
        self.assertEqual(proposal_link["relation_semantics"], "proposal_or_history_to_implementation")
        self.assertEqual(proposal_link["source_id"], "concept:proposal")
        self.assertEqual(proposal_link["target_id"], "concept:current")
        self.assertEqual(proposal_link["peer"]["lifecycle"], "implemented")

        incoming = self.index.context("alpha", "concept:current")
        self.assertTrue(incoming["ok"], incoming)
        reverse_view = next(item for item in incoming["neighbors"] if item["relation"] == "proposes_for")
        self.assertEqual(reverse_view["direction"], "incoming")
        self.assertEqual(reverse_view["source_id"], "concept:proposal")
        self.assertEqual(reverse_view["target_id"], "concept:current")
        self.assertEqual(reverse_view["edge_direction"], "source_to_target")

        traversal = self.index.traverse(
            "alpha", "concept:current", relations=["proposes_for"], direction="incoming", max_depth=1,
        )
        self.assertTrue(traversal["ok"], traversal)
        traversed_edge = next(item for item in traversal["edges"] if item["relation"] == "proposes_for")
        self.assertEqual(traversed_edge["traversal_direction"], "incoming")
        self.assertEqual(traversed_edge["edge_direction"], "source_to_target")
        self.assertEqual(traversed_edge["source_id"], "concept:proposal")
        self.assertEqual(traversed_edge["target_id"], "concept:current")
        traversed_nodes = {item["node_id"]: item for item in traversal["nodes"]}
        self.assertEqual(traversed_nodes["concept:proposal"]["lifecycle"], "proposed")
        self.assertEqual(traversed_nodes["concept:current"]["lifecycle"], "implemented")

        search = self.index.search_map("alpha", "未实施的提案", node_types=["Concept"])
        self.assertEqual(search["results"][0]["state"], "confirmed")
        self.assertEqual(search["results"][0]["lifecycle"], "proposed")

        updated = self.index.update_map(
            "alpha",
            upsert_nodes=[self._node("concept:proposal", "未实施的提案修订", state="confirmed", evidence=evidence)],
        )
        self.assertTrue(updated["ok"], updated)
        self.assertEqual(self.index.context("alpha", "concept:proposal")["node"]["lifecycle"], "proposed")

        invalid_transition = self.index.update_map(
            "alpha",
            upsert_nodes=[self._node(
                "concept:current", "当前机制", lifecycle="historical", state="confirmed", evidence=evidence,
            )],
        )
        self.assertFalse(invalid_transition["ok"], invalid_transition)
        self.assertEqual(invalid_transition["error"], "invalid_proposal_lifecycle")
        self.assertEqual(self.index.context("alpha", "concept:current")["node"]["lifecycle"], "implemented")

    def test_context_is_pure_read_and_verify_freshness_records_the_current_check(self) -> None:
        token = self._token()
        created = self.index.update_map(
            "alpha",
            upsert_nodes=[self._node(
                "concept:freshness", "Freshness observation", state="confirmed",
                evidence=[{"path": "src/proof.py", "version_token": token}],
            )],
        )
        self.assertTrue(created["ok"], created)
        with self.store._connection() as connection:
            before = connection.execute("SELECT COUNT(*) FROM node_freshness").fetchone()[0]

        context = self.index.context("alpha", "concept:freshness")
        self.assertTrue(context["ok"], context)
        self.assertEqual(context["node_freshness"]["status"], "unknown")
        self.assertEqual(context["node_freshness"]["reason"], "not_checked")
        self.assertEqual(context["node_freshness"]["observation_state"], "never_checked")
        self.assertFalse(context["freshness_check"]["performed"])
        self.assertEqual(context["freshness_check"]["verify_with"], "verify_freshness")
        with self.store._connection() as connection:
            after = connection.execute("SELECT COUNT(*) FROM node_freshness").fetchone()[0]
        self.assertEqual(before, after)

        verified = self.index.verify_freshness("alpha", "node", "concept:freshness")
        self.assertTrue(verified["ok"], verified)
        self.assertEqual(verified["freshness"]["status"], "fresh")
        self.assertEqual(verified["freshness"]["observation_state"], "current_check")
        self.assertTrue(verified["freshness"]["current_check"])
        self.assertTrue(verified["freshness_check"]["observation_saved"])
        reread = self.index.context("alpha", "concept:freshness")
        self.assertEqual(reread["node_freshness"]["observation_state"], "latest_saved_observation")
        self.assertFalse(reread["node_freshness"]["current_check"])

        rejected_check = self.index.semantic_map.context(
            "alpha", "concept:freshness", check_freshness=True,
        )
        self.assertFalse(rejected_check["ok"], rejected_check)
        self.assertEqual(rejected_check["error"], "freshness_requires_explicit_verification")

    def test_v7_migration_preserves_semantic_edges_evidence_freshness_and_managed_rows(self) -> None:
        token = self._token()
        file_id = self._file_id()
        saved = self.index.update_map(
            "alpha",
            upsert_nodes=[self._node(
                "concept:migration", "Migration keeper", aliases=["preserved alias"],
                state="confirmed", evidence=[{"path": "src/proof.py", "version_token": token}],
            )],
            upsert_edges=[{
                "source_id": "concept:migration", "relation": "maps_to", "target_id": file_id,
                "roles": ["documentation"],
                "evidence": [{"path": "src/proof.py", "version_token": token}],
            }],
        )
        self.assertTrue(saved["ok"], saved)
        node_verified = self.index.verify_freshness("alpha", "node", "concept:migration")
        edge_id = saved["upserted_edge_ids"][0]
        edge_verified = self.index.verify_freshness("alpha", "edge", edge_id)
        self.assertTrue(node_verified["ok"], node_verified)
        self.assertTrue(edge_verified["ok"], edge_verified)
        with self.store._connection() as connection:
            old_revision = connection.execute(
                "SELECT map_revision FROM projects WHERE project_id='alpha'",
            ).fetchone()[0]
            old_edge_freshness = dict(connection.execute(
                "SELECT * FROM edge_freshness WHERE edge_id=?", (edge_id,),
            ).fetchone())
            old_evidence = dict(connection.execute(
                "SELECT * FROM edge_evidence WHERE edge_id=?", (edge_id,),
            ).fetchone())

        _downgrade_to_v7(self.store.path)
        with _closed_sqlite(self.store.path) as connection:
            connection.execute("PRAGMA foreign_keys=OFF")
            connection.execute(
                "INSERT INTO edge_evidence(edge_id, project_id, file_path, version_token, created_at) "
                "VALUES ('missing-edge', 'alpha', 'src/proof.py', 'invalid-token', '2026-01-01T00:00:00+00:00')"
            )

        with self.assertRaises(StoreError):
            IndexStore(self.base / "service-data")
        with _closed_sqlite(self.store.path) as connection:
            self.assertEqual(connection.execute("SELECT schema_version FROM schema_meta").fetchone()[0], 7)
            columns = {row[1] for row in connection.execute("PRAGMA table_info(map_nodes)")}
            self.assertNotIn("lifecycle", columns)
            self.assertNotIn("proposes_for", connection.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='map_edges'",
            ).fetchone()[0])
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM edge_evidence WHERE edge_id=?", (edge_id,)).fetchone()[0], 1)

        with _closed_sqlite(self.store.path) as connection:
            connection.execute("PRAGMA foreign_keys=OFF")
            connection.execute("DELETE FROM edge_evidence WHERE edge_id='missing-edge'")
        migrated = IndexStore(self.base / "service-data")
        with migrated._connection() as connection:
            self.assertEqual(connection.execute("SELECT schema_version FROM schema_meta").fetchone()[0], 11)
            self.assertEqual(connection.execute(
                "SELECT map_revision FROM projects WHERE project_id='alpha'",
            ).fetchone()[0], old_revision)
            node = connection.execute(
                "SELECT lifecycle FROM map_nodes WHERE project_id='alpha' AND node_id='concept:migration'",
            ).fetchone()
            self.assertEqual(node["lifecycle"], "unspecified")
            edge = connection.execute("SELECT relation, managed, roles_json FROM map_edges WHERE edge_id=?", (edge_id,)).fetchone()
            self.assertEqual(edge["relation"], "maps_to")
            self.assertEqual(edge["managed"], 0)
            self.assertEqual(json.loads(edge["roles_json"]), ["documentation"])
            evidence = dict(connection.execute("SELECT * FROM edge_evidence WHERE edge_id=?", (edge_id,)).fetchone())
            freshness = dict(connection.execute("SELECT * FROM edge_freshness WHERE edge_id=?", (edge_id,)).fetchone())
            self.assertEqual(evidence, old_evidence)
            self.assertEqual(freshness, old_edge_freshness)
            self.assertEqual(connection.execute(
                "SELECT COUNT(*) FROM map_edges WHERE project_id='alpha' AND managed=1 AND relation='contains'",
            ).fetchone()[0] > 0, True)
            self.assertEqual(connection.execute(
                "SELECT alias FROM map_aliases WHERE project_id='alpha' AND node_id='concept:migration'",
            ).fetchone()[0], "preserved alias")
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
        restarted = IndexStore(self.base / "service-data")
        with restarted._connection() as connection:
            self.assertEqual(connection.execute("SELECT schema_version FROM schema_meta").fetchone()[0], 11)
            self.assertGreaterEqual(connection.execute(
                "SELECT COUNT(*) FROM map_nodes WHERE project_id='alpha' AND type='Concept'",
            ).fetchone()[0], 1)


def _downgrade_to_v7(path: Path) -> None:
    """Turn this temporary v8 fixture into a genuine v7 edge/node layout."""
    connection = sqlite3.connect(path)
    try:
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute("BEGIN IMMEDIATE")
        for index_name in (
            "map_edges_source", "map_edges_target", "edge_evidence_file_path",
            "edge_freshness_project_status",
        ):
            connection.execute(f"DROP INDEX IF EXISTS {index_name}")
        for operation in ("insert", "update", "delete"):
            connection.execute(f"DROP TRIGGER IF EXISTS map_edges_revision_{operation}")
        connection.execute("ALTER TABLE edge_evidence RENAME TO edge_evidence_v8")
        connection.execute("ALTER TABLE edge_freshness RENAME TO edge_freshness_v8")
        connection.execute("ALTER TABLE map_edges RENAME TO map_edges_v8")
        connection.execute(
            "CREATE TABLE map_edges ("
            "edge_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, source_id TEXT NOT NULL, "
            "relation TEXT NOT NULL CHECK(relation IN ('contains','maps_to','depends_on','related_to')), "
            "target_id TEXT NOT NULL, managed INTEGER NOT NULL CHECK(managed IN (0,1)), "
            "created_at TEXT NOT NULL, updated_at TEXT NOT NULL, roles_json TEXT NOT NULL DEFAULT '[\"unspecified\"]', "
            "CHECK(source_id <> target_id), FOREIGN KEY(project_id) REFERENCES projects(project_id) ON DELETE CASCADE, "
            "FOREIGN KEY(project_id,source_id) REFERENCES map_nodes(project_id,node_id) ON DELETE CASCADE, "
            "FOREIGN KEY(project_id,target_id) REFERENCES map_nodes(project_id,node_id) ON DELETE CASCADE, "
            "UNIQUE(project_id,relation,source_id,target_id), UNIQUE(edge_id,project_id))"
        )
        connection.execute(
            "INSERT INTO map_edges SELECT edge_id,project_id,source_id,relation,target_id,managed,created_at,updated_at,roles_json "
            "FROM map_edges_v8"
        )
        connection.execute(
            "CREATE TABLE edge_evidence ("
            "edge_id TEXT NOT NULL, project_id TEXT NOT NULL, file_path TEXT NOT NULL, version_token TEXT NOT NULL, "
            "created_at TEXT NOT NULL, captured_mtime_ns INTEGER, captured_size INTEGER, "
            "PRIMARY KEY(project_id,edge_id,file_path), "
            "FOREIGN KEY(edge_id,project_id) REFERENCES map_edges(edge_id,project_id) ON DELETE CASCADE)"
        )
        connection.execute(
            "INSERT INTO edge_evidence SELECT edge_id,project_id,file_path,version_token,created_at,captured_mtime_ns,captured_size "
            "FROM edge_evidence_v8"
        )
        connection.execute(
            "CREATE TABLE edge_freshness ("
            "project_id TEXT NOT NULL, edge_id TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('fresh','stale','unknown')), "
            "observed_at TEXT NOT NULL, stale_paths_json TEXT NOT NULL, checked_files INTEGER NOT NULL, "
            "total_files INTEGER NOT NULL, bytes_hashed INTEGER NOT NULL, reason TEXT, PRIMARY KEY(project_id,edge_id), "
            "FOREIGN KEY(edge_id,project_id) REFERENCES map_edges(edge_id,project_id) ON DELETE CASCADE)"
        )
        connection.execute(
            "INSERT INTO edge_freshness SELECT project_id,edge_id,status,observed_at,stale_paths_json,checked_files,total_files,bytes_hashed,reason "
            "FROM edge_freshness_v8"
        )
        connection.execute("DROP TABLE edge_evidence_v8")
        connection.execute("DROP TABLE edge_freshness_v8")
        connection.execute("DROP TABLE map_edges_v8")
        connection.execute("ALTER TABLE map_nodes DROP COLUMN lifecycle")
        connection.execute("UPDATE schema_meta SET schema_version=7 WHERE singleton=1")
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


@contextmanager
def _closed_sqlite(path: Path):
    connection = sqlite3.connect(path)
    try:
        with connection:
            yield connection
    finally:
        connection.close()


if __name__ == "__main__":
    unittest.main()
