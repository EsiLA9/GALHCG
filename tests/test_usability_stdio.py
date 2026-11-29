from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from mcp import Client, StdioServerParameters


def data(result):
    if result.structured_content is not None:
        return result.structured_content
    return json.loads(next(item.text for item in result.content if item.type == "text"))


class UsabilityStdioTests(unittest.IsolatedAsyncioTestCase):
    async def test_new_tools_schema_calls_and_two_project_isolation(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            roots = {}
            for name in ("alpha", "beta"):
                root = base / name
                root.mkdir()
                (root / "same.txt").write_text(name + " needle\nsecond\n", encoding="utf-8")
                (root / "other.txt").write_text("needle\n", encoding="utf-8")
                roots[name] = root
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "project_preview", "--project", f"alpha={roots['alpha']}",
                      "--project", f"beta={roots['beta']}", "--data-dir", str(base / "db")],
                cwd=temporary,
                env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")},
            )
            async with Client(params, mode="legacy", raise_exceptions=True) as client:
                listed = await client.list_tools()
                schemas = {tool.name: tool.input_schema for tool in listed.tools}
                self.assertTrue({"map_inventory", "preview_many", "plan_map_updates"}.issubset(schemas))
                self.assertIn("include", schemas["search"]["properties"])
                self.assertIn("exclude", schemas["search"]["properties"])
                self.assertIn("lifecycles", schemas["search"]["properties"])
                self.assertIn("lifecycles", schemas["overview"]["properties"])
                self.assertIn("lifecycles", schemas["traverse"]["properties"])
                self.assertIn("scope_name", schemas["map_inventory"]["properties"])
                self.assertIn("scope_presets", schemas["initialize_project"]["properties"])
                self.assertIn("include", schemas["refresh"]["properties"])
                self.assertIn("exclude", schemas["refresh"]["properties"])
                for project_id in roots:
                    self.assertTrue(data(await client.call_tool("refresh", {"project_id": project_id}))["ok"])
                    resolved = data(await client.call_tool("resolve_paths", {"project_id": project_id, "paths": ["same.txt"]}))
                    file_id = resolved["results"][0]["node_id"]
                    patch = {"project_id": project_id,
                             "upsert_nodes": [{"id": "concept:same", "type": "Concept", "name": project_id,
                                               "state": "tentative", "lifecycle": "implemented"}],
                             "upsert_edges": [{"source_id": "concept:same", "relation": "maps_to", "target_id": file_id, "roles": ["test"]}]}
                    self.assertTrue(data(await client.call_tool("update_map", {**patch, "dry_run": True}))["valid"])
                    self.assertTrue(data(await client.call_tool("update_map", patch))["ok"])
                filtered_refresh = data(await client.call_tool("refresh", {
                    "project_id": "alpha", "include": ["same.txt"], "exclude": ["other.txt"]
                }))
                self.assertTrue(filtered_refresh["ok"], filtered_refresh)
                self.assertEqual(filtered_refresh["filters"], {
                    "include": ["same.txt"], "exclude": ["other.txt"]
                })
                self.assertEqual(
                    {item["path"] for item in data(await client.call_tool(
                        "list_files", {"project_id": "alpha"}
                    ))["entries"]},
                    {"same.txt", "other.txt"},
                )
                lifecycle_result = data(await client.call_tool("search", {"include_metadata": ['query'], 
                    "project_id": "alpha", "mode": "map", "query": "alpha",
                    "node_types": ["Concept"], "lifecycles": ["implemented"],
                }))
                self.assertEqual(lifecycle_result["total"], 1, lifecycle_result)
                self.assertEqual(lifecycle_result["results"][0]["lifecycle"], "implemented")
                hidden_start = data(await client.call_tool("traverse", {
                    "project_id": "alpha", "start_node_id": "concept:same",
                    "relations": ["maps_to"], "lifecycles": ["historical"],
                }))
                self.assertEqual(hidden_start["filter_reason"], "start_node_excluded")
                self.assertTrue(hidden_start["complete"])
                overview_filtered = data(await client.call_tool("overview", {"include_metadata": ['stats'], 
                    "project_id": "alpha", "lifecycles": ["historical"],
                }))
                self.assertTrue(overview_filtered["ok"], overview_filtered)
                self.assertFalse(overview_filtered["project"]["semantic_map_scope"]["lifecycle_filter_applied"])

                presets = {
                    "text-files": {"include": ["*.txt"], "exclude": ["other.txt"], "description": "one text file"},
                    "all-text": {"include": ["*.txt"]},
                }
                config_preview = data(await client.call_tool("initialize_project", {
                    "workspace_path": str(roots["alpha"]), "name": "alpha", "dry_run": True,
                    "scope_presets": presets,
                }))
                self.assertTrue(config_preview["ok"], config_preview)
                self.assertEqual(config_preview["scope_presets_update"]["preset_count"], 2)
                committed_config = data(await client.call_tool("initialize_project", {
                    "workspace_path": str(roots["alpha"]), "name": "alpha", "dry_run": False,
                    "scope_presets": presets,
                }))
                self.assertTrue(committed_config["ok"], committed_config)
                self.assertTrue(committed_config["scope_presets_updated"])
                scoped = data(await client.call_tool("map_inventory", {
                    "project_id": "alpha", "scope_name": "text-files",
                }))
                self.assertTrue(scoped["ok"], scoped)
                self.assertEqual(scoped["totals"]["manifest_file_count"], 1)
                self.assertEqual([item["path"] for item in scoped["entries"]], ["same.txt"])
                self.assertEqual(scoped["scope"]["exclude"], ["other.txt"])
                conflict = data(await client.call_tool("map_inventory", {
                    "project_id": "alpha", "scope_name": "text-files", "directory": "",
                }))
                self.assertEqual(conflict["error"], "invalid_input")
                paged_scope = data(await client.call_tool("map_inventory", {
                    "project_id": "alpha", "scope_name": "all-text", "limit": 1,
                }))
                self.assertIsNotNone(paged_scope["next_cursor"])
                revised = {**presets, "all-text": {"include": ["*.txt"], "description": "revised"}}
                preview_update = data(await client.call_tool("initialize_project", {
                    "workspace_path": str(roots["alpha"]), "name": "alpha", "dry_run": True,
                    "scope_presets": revised,
                }))
                self.assertTrue(preview_update["ok"], preview_update)
                stale_preview = data(await client.call_tool("map_inventory", {
                    "project_id": "alpha", "scope_name": "all-text", "limit": 1,
                }))
                self.assertEqual(stale_preview["scope"]["description"], "")
                self.assertTrue(data(await client.call_tool("initialize_project", {
                    "workspace_path": str(roots["alpha"]), "name": "alpha", "dry_run": False,
                    "scope_presets": revised,
                })) ["ok"])
                stale_cursor = data(await client.call_tool("map_inventory", {
                    "project_id": "alpha", "cursor": paged_scope["next_cursor"],
                }))
                self.assertEqual(stale_cursor["error"], "stale_cursor")
                self.assertTrue(stale_cursor["restart_required"])
                missing = data(await client.call_tool("map_inventory", {}))
                self.assertEqual(missing["error"], "project_id_required")
                plan = data(await client.call_tool("plan_map_updates", {"project_id": "alpha",
                    "upsert_nodes": [{"id": "concept:planned", "type": "Concept", "name": "Planned", "state": "tentative"}]}))
                self.assertTrue(plan["structure_complete"], plan)
                self.assertFalse(plan["evidence_verified"])
                self.assertNotIn("valid", plan)
                self.assertEqual(plan["batches"][0]["node_indices"], [0])
                absent = data(await client.call_tool("search", {"include_metadata": ['query'], "project_id": "alpha", "mode": "map",
                    "query": "Planned", "node_types": ["Concept"]}))
                self.assertEqual(absent["total"], 0)
                deletion = data(await client.call_tool("plan_map_updates", {"project_id": "alpha", "delete_node_ids": ["concept:same"]}))
                self.assertEqual(deletion["error"], "planner_delete_unsupported")
                inventory = data(await client.call_tool("map_inventory", {"project_id": "alpha", "limit": 1}))
                self.assertTrue(inventory["ok"], inventory)
                self.assertIsNotNone(inventory["next_cursor"])
                wrong = data(await client.call_tool("map_inventory", {"project_id": "beta", "cursor": inventory["next_cursor"]}))
                self.assertEqual(wrong["error"], "invalid_cursor")
                next_page = data(await client.call_tool("map_inventory", {"project_id": "alpha", "cursor": inventory["next_cursor"]}))
                self.assertTrue(next_page["complete"], next_page)
                self.assertEqual(next_page["entries"][0]["owners"][0]["concept_name"], "alpha")
                for project_id in roots:
                    batch = data(await client.call_tool("preview_many", {"project_id": project_id,
                        "requests": [{"path": "same.txt", "line_count": 1}, {"path": "missing.txt"}]}))
                    self.assertTrue(batch["ok"], batch)
                    self.assertEqual(batch["processed"], 2)
                    items = batch.get("items", batch.get("results"))
                    self.assertEqual(items[0]["lines"][0]["content"], project_id + " needle")
                    self.assertFalse(items[1]["ok"])
                    self.assertEqual(items[0]["request_index"], 0)
                filtered = data(await client.call_tool("search", {"include_metadata": ['query'], "project_id": "alpha", "mode": "source",
                    "query": "needle", "include": ["*.txt"], "exclude": ["other.txt"]}))
                self.assertEqual([hit["path"] for hit in filtered["results"]], ["same.txt"])
                self.assertEqual(filtered["effective_query"]["exclude"], ["other.txt"])
                illegal = data(await client.call_tool("search", {"include_metadata": ['query'], "project_id": "alpha", "mode": "map", "query": "same", "include": []}))
                self.assertEqual(illegal["error"], "invalid_input")


if __name__ == "__main__":
    unittest.main()
