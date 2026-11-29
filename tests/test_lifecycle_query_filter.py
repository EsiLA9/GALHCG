from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from project_preview.filesystem import ProjectFiles
from project_preview.index import ProjectIndex
from project_preview.map_ids import project_node_id
from project_preview.store import IndexStore


class LifecycleQueryFilterTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.base = Path(self.temporary.name)
        self.root = self.base / "project"
        (self.root / "src").mkdir(parents=True)
        (self.root / "src" / "proof.txt").write_text("evidence\n", encoding="utf-8")
        self.project = ProjectFiles(self.root)
        self.store = IndexStore(self.base / "data")
        self.store.register_project("alpha", self.root)
        self.index = ProjectIndex({"alpha": self.project}, self.store)
        self.assertTrue(self.index.refresh("alpha")["ok"])
        file_id = next(
            item["node_id"] for item in self.index.list_files("alpha")["entries"]
            if item["path"] == "src/proof.txt"
        )
        evidence = [{"path": "src/proof.txt", "version_token": self.index.preview("alpha", "src/proof.txt")["version_token"]}]
        nodes = [
            {"id": "module:active", "type": "Module", "name": "ActiveMarker", "state": "tentative", "lifecycle": "implemented"},
            {"id": "concept:active-child", "type": "Concept", "name": "ActiveChildMarker", "state": "tentative", "lifecycle": "implemented"},
            {"id": "module:past", "type": "Module", "name": "PastOnlyMarker", "state": "confirmed", "lifecycle": "historical", "evidence": evidence},
            {"id": "concept:behind-past", "type": "Concept", "name": "BehindPastMarker", "state": "tentative", "lifecycle": "implemented"},
            {"id": "concept:past-child", "type": "Concept", "name": "PastChildMarker", "state": "tentative", "lifecycle": "historical"},
            {"id": "module:proposal", "type": "Module", "name": "ProposalMarker", "state": "tentative", "lifecycle": "proposed"},
            {"id": "module:unknown", "type": "Module", "name": "UnknownMarker", "state": "tentative", "lifecycle": "unspecified"},
            {"id": "concept:history-variant", "type": "Concept", "name": "地区目标达成跟踪", "state": "tentative", "lifecycle": "historical"},
            {"id": "concept:current-variant", "type": "Concept", "name": "区域目标完成度", "state": "tentative", "lifecycle": "implemented"},
        ]
        edges = [
            {"source_id": project_node_id("alpha"), "relation": "contains", "target_id": item}
            for item in ("module:active", "module:past", "module:proposal", "module:unknown")
        ]
        edges.extend([
            {"source_id": "module:active", "relation": "contains", "target_id": "concept:active-child"},
            {"source_id": "module:past", "relation": "contains", "target_id": "concept:behind-past"},
            {"source_id": "module:past", "relation": "contains", "target_id": "concept:past-child"},
            {"source_id": "concept:active-child", "relation": "maps_to", "target_id": file_id},
            {"source_id": "concept:past-child", "relation": "maps_to", "target_id": file_id},
        ])
        saved = self.index.update_map("alpha", upsert_nodes=nodes, upsert_edges=edges)
        self.assertTrue(saved["ok"], saved)
        self.file_id = file_id

    def tearDown(self):
        self.temporary.cleanup()

    def test_search_filters_each_lifecycle_without_using_state_as_a_proxy(self):
        historical = self.index.search_map("alpha", "PastOnlyMarker", lifecycles=["historical"])
        self.assertEqual(historical["total"], 1)
        self.assertEqual(historical["results"][0]["lifecycle"], "historical")
        self.assertEqual(historical["results"][0]["state"], "confirmed")
        self.assertEqual(historical["effective_query"]["lifecycles"], ["historical"])

        implemented = self.index.search_map("alpha", "ActiveMarker", lifecycles=["implemented"])
        self.assertEqual(implemented["total"], 1)
        self.assertEqual(implemented["results"][0]["state"], "tentative")
        past_implemented = self.index.search_map("alpha", "PastOnlyMarker", lifecycles=["implemented"])
        self.assertEqual(past_implemented["total"], 0, past_implemented)
        self.assertEqual(self.index.search_map("alpha", "UnknownMarker", lifecycles=["unspecified"])["total"], 1)

        combined = self.index.search_map("alpha", "Marker", lifecycles=["historical", "proposed"])
        self.assertEqual({item["lifecycle"] for item in combined["results"]}, {"historical", "proposed"})
        self.assertEqual(self.index.search_map("alpha", "Marker", lifecycles=["implemented", "unspecified"])["total"], 4)
        unfiltered = self.index.search_map("alpha", "Marker")
        self.assertEqual(unfiltered["total"], 7)
        self.assertEqual({item["lifecycle"] for item in unfiltered["results"]},
                         {"unspecified", "proposed", "implemented", "historical"})
        self.assertEqual(self.index.search_map("alpha", "no-such-marker", lifecycles=["historical"])["total"], 0)

        file_search = self.index.search_map(
            "alpha", "proof.txt", node_types=["File"], lifecycles=["historical"]
        )
        self.assertEqual(file_search["total"], 1)
        self.assertEqual(file_search["results"][0]["type"], "File")

        historical_variant = self.index.search_map(
            "alpha", "区域成就目标", case_sensitive=False, node_types=["Concept"],
            lifecycles=["historical"],
        )
        self.assertEqual(historical_variant["total"], 1)
        self.assertEqual(historical_variant["results"][0]["id"], "concept:history-variant")
        self.assertEqual(historical_variant["results"][0]["match_mode"], "curated_variant")
        implemented_variant = self.index.search_map(
            "alpha", "区域成就目标", case_sensitive=False, node_types=["Concept"],
            lifecycles=["implemented"],
        )
        self.assertEqual(implemented_variant["total"], 1)
        self.assertEqual(implemented_variant["results"][0]["id"], "concept:current-variant")

    def test_traverse_prunes_hidden_nodes_and_never_returns_hidden_endpoints(self):
        result = self.index.traverse(
            "alpha", project_node_id("alpha"), relations=["contains"], max_depth=3,
            node_types=["Project", "Module", "Concept"], lifecycles=["implemented"],
        )
        self.assertTrue(result["ok"], result)
        node_ids = {node["node_id"] for node in result["nodes"]}
        self.assertIn(project_node_id("alpha"), node_ids)
        self.assertIn("module:active", node_ids)
        self.assertIn("concept:active-child", node_ids)
        self.assertNotIn("module:past", node_ids)
        self.assertNotIn("concept:behind-past", node_ids)
        self.assertTrue(all(edge["source_id"] in node_ids and edge["target_id"] in node_ids for edge in result["edges"]))

        # The historical parent is not used as a bridge to its implemented child.
        self.assertEqual(result["target_reached"], None)
        behind = self.index.traverse(
            "alpha", project_node_id("alpha"), target_node_id="concept:behind-past",
            relations=["contains"], max_depth=3, lifecycles=["implemented"],
        )
        self.assertFalse(behind["target_reached"])
        self.assertIsNone(behind["target_filter_reason"])
        self.assertNotIn("concept:behind-past", {node["node_id"] for node in behind["nodes"]})

    def test_start_and_target_lifecycle_exclusions_are_reported_not_misrepresented(self):
        hidden_start = self.index.traverse(
            "alpha", "module:past", relations=["contains"], lifecycles=["implemented"]
        )
        self.assertTrue(hidden_start["ok"], hidden_start)
        self.assertEqual(hidden_start["nodes"], [])
        self.assertEqual(hidden_start["edges"], [])
        self.assertEqual(hidden_start["filter_reason"], "start_node_excluded")
        self.assertEqual(hidden_start["total_nodes"], 0)
        self.assertTrue(hidden_start["complete"])

        hidden_target = self.index.traverse(
            "alpha", project_node_id("alpha"), target_node_id="module:past",
            relations=["contains"], max_depth=2, lifecycles=["implemented"],
        )
        self.assertTrue(hidden_target["ok"], hidden_target)
        self.assertFalse(hidden_target["target_reached"])
        self.assertEqual(hidden_target["target_filter_reason"], "target_node_excluded")
        self.assertNotIn("module:past", {node["node_id"] for node in hidden_target["nodes"]})

    def test_project_file_nodes_are_unaffected_by_lifecycle_selection(self):
        root_result = self.index.traverse(
            "alpha", project_node_id("alpha"), relations=["contains"], max_depth=1,
            node_types=["Project", "Module"], lifecycles=["historical"],
        )
        self.assertIn(project_node_id("alpha"), {node["node_id"] for node in root_result["nodes"]})

        file_result = self.index.traverse(
            "alpha", "concept:past-child", relations=["maps_to"], max_depth=1,
            node_types=["Concept", "File"], lifecycles=["historical"],
        )
        file_nodes = [node for node in file_result["nodes"] if node["type"] == "File"]
        self.assertEqual([node["node_id"] for node in file_nodes], [self.file_id])
        self.assertTrue(all(edge["source_id"] in {node["node_id"] for node in file_result["nodes"]}
                            and edge["target_id"] in {node["node_id"] for node in file_result["nodes"]}
                            for edge in file_result["edges"]))

    def test_incoming_traversal_also_stops_at_filtered_semantic_parent(self):
        result = self.index.traverse(
            "alpha", "concept:behind-past", relations=["contains"], direction="incoming",
            max_depth=2, lifecycles=["implemented"],
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual({node["node_id"] for node in result["nodes"]}, {"concept:behind-past"})
        self.assertEqual(result["edges"], [])

    def test_traverse_cursor_restores_and_binds_lifecycle_filter(self):
        first = self.index.traverse(
            "alpha", project_node_id("alpha"), relations=["contains"], max_depth=3,
            node_limit=1, lifecycles=["implemented"],
        )
        self.assertTrue(first["ok"], first)
        self.assertIsNotNone(first["next_cursor"])

        resumed = self.index.traverse(
            "alpha", project_node_id("alpha"), cursor=first["next_cursor"],
        )
        self.assertTrue(resumed["ok"], resumed)
        self.assertEqual(resumed["lifecycles"], ["implemented"])
        self.assertEqual(resumed["node_offset"], 1)

        conflict = self.index.traverse(
            "alpha", project_node_id("alpha"), cursor=first["next_cursor"],
            lifecycles=["historical"],
        )
        self.assertEqual(conflict["error"], "invalid_cursor")
        self.assertEqual(conflict["conflicting_parameters"], ["lifecycles"])


if __name__ == "__main__":
    unittest.main()
