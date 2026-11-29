from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from project_preview.filesystem import ProjectFiles
from project_preview.index import ProjectIndex
from project_preview.map_ids import project_node_id
from project_preview.progressive_read import ProgressiveRead
from project_preview.store import IndexStore


READ_TOOLS = {
    "graph_project",
    "graph_search",
    "graph_inspect",
    "graph_read",
    "graph_help",
    "graph_edit",
    "graph_health",
}


class ProgressiveReadTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.root = self.base / "project"
        self.root.mkdir()
        (self.root / "src").mkdir()
        (self.root / "docs").mkdir()
        self.source = self.root / "src" / "auth.py"
        self.source.write_text(
            "def authenticate(user):\n    return user is not None\n\n# end\n",
            encoding="utf-8",
        )
        (self.root / "docs" / "guide.md").write_text("guide line 1\nguide line 2\n", encoding="utf-8")
        self.store = IndexStore(self.base / "service-data")
        self.project = ProjectFiles(self.root)
        self.store.register_project("alpha", self.root, name="Alpha Project")
        self.index = ProjectIndex({"alpha": self.project}, self.store)
        refreshed = self.index.refresh("alpha")
        self.assertTrue(refreshed["ok"], refreshed)
        self.service = ProgressiveRead(self.index, registered_tools=READ_TOOLS)
        self._install_graph()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _install_graph(self) -> None:
        preview = self.index.preview("alpha", "src/auth.py")
        self.assertTrue(preview["ok"], preview)
        self.assertEqual(preview["version_token_status"], "available", preview)
        token = preview["version_token"]
        manifest = self.index.list_files("alpha")["entries"]
        auth_file_id = next(item["node_id"] for item in manifest if item["path"] == "src/auth.py")

        nodes = [
            self._node("module:core", "Module", "Core"),
            self._node("concept:auth", "Concept", "Authentication", summary="Validates credentials and creates a session.", state="confirmed", evidence=[{"path": "src/auth.py", "version_token": token}, {"path": "docs/guide.md", "version_token": self.index.preview("alpha", "docs/guide.md")["version_token"]}]),
            self._node("concept:cache", "Concept", "Session cache"),
            self._node("concept:database", "Concept", "Credential database"),
            self._node("concept:historic", "Concept", "Old login flow", lifecycle="historical"),
            self._node("concept:implementation", "Concept", "Current login", lifecycle="implemented"),
            self._node("concept:related", "Concept", "Related identity model"),
        ]
        nodes.extend(
            self._node(f"concept:parent-{number:02d}", "Concept", f"Parent {number:02d}")
            for number in range(8)
        )
        edges = [
            {"source_id": project_node_id("alpha"), "relation": "contains", "target_id": "module:core"},
            {"source_id": "module:core", "relation": "contains", "target_id": "concept:auth"},
            {"source_id": "concept:auth", "relation": "maps_to", "target_id": auth_file_id, "roles": ["implementation"], "evidence": [{"path": "src/auth.py", "version_token": token}]},
            {"source_id": "concept:auth", "relation": "depends_on", "target_id": "concept:cache"},
            {"source_id": "concept:database", "relation": "depends_on", "target_id": "concept:auth"},
            {"source_id": "concept:auth", "relation": "related_to", "target_id": "concept:related"},
            {"source_id": "concept:historic", "relation": "proposes_for", "target_id": "concept:implementation"},
            {"source_id": "concept:implementation", "relation": "related_to", "target_id": "concept:auth"},
        ]
        edges.extend(
            {"source_id": f"concept:parent-{number:02d}", "relation": "contains", "target_id": "concept:auth"}
            for number in range(8)
        )
        saved = self.index.update_map("alpha", upsert_nodes=nodes, upsert_edges=edges)
        self.assertTrue(saved["ok"], saved)
        self.auth_file_id = auth_file_id

    @staticmethod
    def _node(node_id: str, node_type: str, name: str, *, state: str = "tentative", evidence=None, **extra):
        return {
            "id": node_id,
            "type": node_type,
            "name": name,
            "summary": extra.get("summary", ""),
            "aliases": [],
            "state": state,
            "lifecycle": extra.get("lifecycle", "unspecified"),
            "evidence": evidence or [],
        }

    def _revision_snapshot(self) -> tuple[int, dict[str, int]]:
        with self.store._connection() as connection:
            revision = connection.execute("SELECT map_revision FROM projects WHERE project_id='alpha'").fetchone()[0]
            counts = {
                table: connection.execute(f"SELECT COUNT(*) FROM {table} WHERE project_id='alpha'").fetchone()[0]
                for table in ("map_nodes", "map_edges", "node_evidence", "edge_evidence", "files")
            }
        return revision, counts

    def test_project_overview_and_workspace_resolution_are_read_only(self) -> None:
        before = self._revision_snapshot()
        result = self.service.project(workspace_path=str(self.root))
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["project_id"], "alpha")
        self.assertEqual(result["identity"]["root_path"], str(self.root.resolve()))
        self.assertEqual(result["identity"]["display_name"], "Alpha Project")
        self.assertEqual([item["id"] for item in result["modules"]], ["module:core"])
        self.assertEqual(result["source"]["modules"], "saved_graph")
        self.assertTrue(any(item["tool"] == "graph_inspect" for item in result.get("next", [])))
        self.assertEqual(self._revision_snapshot(), before)

    def test_graph_search_is_candidate_only_and_does_not_scan_source(self) -> None:
        before = self._revision_snapshot()
        with patch.object(self.project, "search", side_effect=AssertionError("graph search must not scan disk")):
            result = self.service.search("alpha", "Authentication")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["target"], "graph")
        self.assertEqual(result["results"][0]["id"], "concept:auth")
        self.assertEqual(result["results"][0]["match_mode"], "exact_term")
        self.assertEqual(result["selection"]["kind"], "candidates_only")
        self.assertEqual(result["next"][0]["arguments"], {
            "project_id": "alpha", "node_id": "concept:auth", "view": "card",
        })

        miss = self.service.search("alpha", "authenticate")
        self.assertTrue(miss["ok"], miss)
        self.assertEqual(miss["total"], 0)
        self.assertEqual(miss["scope_result"]["status"], "scoped_miss")
        self.assertEqual(miss["unqueried_domains"], ["path", "source"])
        self.assertTrue(any(item["arguments"].get("target") == "source" for item in miss.get("next", [])))
        self.assertEqual(self._revision_snapshot(), before)

    def test_graph_search_accepts_union_term_lists(self) -> None:
        before = self._revision_snapshot()
        result = self.service.search("alpha", ["Authentication", "Session cache"])
        self.assertTrue(result["ok"], result)
        self.assertEqual([hit["id"] for hit in result["results"]][:2], ["concept:auth", "concept:cache"])
        self.assertEqual(result["results"][0]["matched_queries"], ["Authentication"])
        self.assertEqual(result["results"][0]["match_mode"], "exact_term")
        self.assertEqual(result["results"], self.service.search("alpha", ["Session cache", "Authentication"])["results"])

        source = self.service.search("alpha", ["def", "authenticate"], target="source", directory="src")
        self.assertTrue(source["ok"], source)
        first = source["results"][0]
        self.assertEqual((first["path"], first["line_number"]), ("src/auth.py", 1))
        self.assertEqual(first["matched_queries"], ["authenticate", "def"])
        self.assertEqual(
            source["results"],
            self.service.search("alpha", ["authenticate", "def"], target="source", directory="src")["results"],
        )
        self.assertEqual(self._revision_snapshot(), before)

    def test_source_search_keeps_explicit_scope_and_reports_live_disk_source(self) -> None:
        result = self.service.search(
            "alpha", "authenticate", target="source", directory="src", include=["src/**/*.py"],
            exclude=["src/generated/**"],
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["target"], "source")
        self.assertEqual(result["source"]["domain"], "current_disk")
        self.assertEqual(result["effective_scope"]["directory"], "src")
        self.assertEqual(result["effective_scope"]["include"], ["src/**/*.py"])
        self.assertEqual(result["effective_scope"]["exclude"], ["src/generated/**"])
        self.assertTrue(result["complete"])
        self.assertTrue(any(item["tool"] == "graph_read" and item["arguments"]["path"] == "src/auth.py" and item["arguments"]["start_line"] == 1 for item in result.get("next", [])))

        path_hit = self.service.search("alpha", "auth.py", target="path")
        self.assertTrue(path_hit["ok"], path_hit)
        self.assertEqual(path_hit["scope_result"]["status"], "matches")
        self.assertIn("graph", path_hit["unqueried_domains"])
        self.assertTrue(any(item["tool"] == "graph_read" and item["arguments"]["path"] == "src/auth.py" for item in path_hit.get("next", [])))

        invalid_path_context = self.service.search(
            "alpha", "auth.py", target="path", context_lines=1
        )
        self.assertEqual(invalid_path_context["error"], "invalid_input")

    def test_card_selects_relation_groups_without_contains_monopolizing_candidates(self) -> None:
        result = self.service.inspect("alpha", "concept:auth")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["view"], "card")
        relations = {item["relation"] for item in result["key_neighbors"]}
        self.assertIn("maps_to", relations)
        self.assertIn("depends_on", relations)
        self.assertIn("contains", relations)
        self.assertIn("related_to", relations)
        self.assertTrue(any(item["relation"] == "maps_to" and item["peer"]["path"] == "src/auth.py" for item in result["key_neighbors"]))
        contains_group = next(item for item in result["relation_groups"] if item["relation"] == "contains" and item["direction"] == "incoming")
        self.assertEqual(contains_group["candidate_count"], 2)
        self.assertGreater(contains_group["unseen_count"], 0)
        self.assertFalse(result["selection"]["complete"])
        self.assertNotIn("evidence", result)
        self.assertNotIn("version_token", result)
        self.assertTrue(any(item["tool"] == "graph_inspect" and item["arguments"].get("view") == "relations" for item in result.get("next", [])))
        wide = self.service.inspect("alpha", "concept:auth", limit=20)
        self.assertTrue(wide["ok"], wide)
        self.assertEqual(wide["selection"]["limit"], 20)

    def test_dependencies_are_directional_and_relations_cursor_resumes(self) -> None:
        incoming = self.service.inspect(
            "alpha", "concept:auth", view="dependencies", direction="incoming"
        )
        self.assertTrue(incoming["ok"], incoming)
        self.assertEqual({item["source_id"] for item in incoming["edges"]}, {"concept:database"})
        self.assertEqual(incoming["edges"][0]["traversal_direction"], "incoming")

        first = self.service.inspect(
            "alpha", "concept:auth", view="relations", node_limit=1, edge_limit=2
        )
        self.assertTrue(first["ok"], first)
        self.assertFalse(first["complete"])
        self.assertFalse(first["truncated"])
        self.assertIsInstance(first["next_cursor"], str)
        self.assertEqual(first["continuation"]["arguments"], {
            "project_id": "alpha", "node_id": "concept:auth", "view": "relations", "cursor": first["next_cursor"],
        })
        second = self.service.inspect("alpha", "concept:auth", view="relations", cursor=first["next_cursor"])
        self.assertTrue(second["ok"], second)
        self.assertNotEqual(first["edge_offset"], second["edge_offset"])

    def test_files_evidence_and_bounded_file_batch_and_directory_reads(self) -> None:
        before = self._revision_snapshot()
        files = self.service.inspect("alpha", "concept:auth", view="files")
        self.assertTrue(files["ok"], files)
        self.assertEqual([item["path"] for item in files["mapped_files"]], ["src/auth.py"])
        self.assertTrue(any(item["tool"] == "graph_read" for item in files.get("next", [])))

        evidence = self.service.inspect(
            "alpha", "concept:auth", view="evidence", evidence_limit=1
        )
        self.assertTrue(evidence["ok"], evidence)
        self.assertEqual(evidence["node_evidence_page"]["total"], 2)
        self.assertEqual(len(evidence["node_evidence"]), 1)
        self.assertFalse(evidence["node_evidence_page"]["complete"])
        self.assertEqual(evidence["continuation"]["arguments"]["evidence_offset"], 1)

        card = self.service.inspect("alpha", "concept:auth")
        map_edge = next(item for item in card["key_neighbors"] if item["relation"] == "maps_to")
        edge_evidence = self.service.inspect(
            "alpha", "concept:auth", view="evidence", evidence_owner="edge", edge_id=map_edge["edge_id"], evidence_limit=1,
        )
        self.assertTrue(edge_evidence["ok"], edge_evidence)
        self.assertEqual(edge_evidence["edge_evidence"][0]["path"], "src/auth.py")
        self.assertEqual(edge_evidence["edge_evidence_page"]["total"], 1)

        preview = self.service.read("alpha", path="src/auth.py", line_count=1)
        self.assertTrue(preview["ok"], preview)
        self.assertEqual(preview["lines"][0]["line_number"], 1)
        self.assertEqual(preview["source"]["domain"], "current_disk_snapshot")
        self.assertEqual(preview["index_status"]["indexed"], True)
        self.assertEqual(preview["continuation"]["arguments"]["start_line"], 2)

        unindexed = self.root / "src" / "unindexed.py"
        unindexed.write_text("print('not refreshed')\n", encoding="utf-8")
        unindexed_read = self.service.read("alpha", path="src/unindexed.py")
        self.assertTrue(unindexed_read["ok"], unindexed_read)
        self.assertFalse(unindexed_read["index_status"]["indexed"])
        self.assertFalse(unindexed_read["index_status"]["manifest_refreshed"])

        batch = self.service.read(
            "alpha", kind="batch", requests=[
                {"path": "src/auth.py", "start_line": 1, "line_count": 1},
                {"path": "docs/guide.md", "start_line": 1, "line_count": 1},
            ],
        )
        self.assertTrue(batch["ok"], batch)
        self.assertEqual([item["request_index"] for item in batch["results"]], [0, 1])
        self.assertTrue(any(item["arguments"].get("path") == "src/auth.py" for item in batch.get("item_continuations", [])))

        directory = self.service.read("alpha", kind="directory", limit=1)
        self.assertTrue(directory["ok"], directory)
        self.assertEqual(directory["effective_scope"]["depth"], "direct_children_only")
        self.assertIsNotNone(directory["pagination"]["next_offset"])
        self.assertEqual(directory["continuation"]["arguments"]["offset"], 1)
        self.assertEqual(self._revision_snapshot(), before)

    def test_next_is_suppressed_for_unregistered_tools_and_errors_are_not_recast(self) -> None:
        minimal = ProgressiveRead(self.index, registered_tools={"graph_search"})
        graph = minimal.search("alpha", "Authentication")
        self.assertTrue(graph["ok"], graph)
        self.assertNotIn("next", graph)

        with patch.object(self.index, "lookup", return_value={"ok": False, "error": "metadata_ignored", "request_executed": False}):
            failure = self.service.search("alpha", "Authentication")
        self.assertEqual(failure["error"], "metadata_ignored")
        self.assertFalse(failure["request_executed"])

    def test_graph_reads_do_not_write_saved_graph_or_manifest(self) -> None:
        before = self._revision_snapshot()
        operations = [
            self.service.project(project_id="alpha", expand=True),
            self.service.search("alpha", "Authentication"),
            self.service.inspect("alpha", "concept:auth"),
            self.service.inspect("alpha", "concept:auth", view="structure"),
            self.service.inspect("alpha", "concept:auth", view="dependencies"),
            self.service.inspect("alpha", "concept:auth", view="files"),
            self.service.inspect("alpha", "concept:auth", view="evidence"),
            self.service.read("alpha", path="src/auth.py"),
            self.service.read("alpha", kind="manifest", limit=1),
        ]
        self.assertTrue(all(item.get("ok") for item in operations), operations)
        self.assertEqual(self._revision_snapshot(), before)
        with self.store._connection() as connection:
            refresh_count = connection.execute("SELECT COUNT(*) FROM refresh_runs WHERE project_id='alpha'").fetchone()[0]
        self.assertEqual(refresh_count, 1)


if __name__ == "__main__":
    unittest.main()
