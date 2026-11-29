"""Independent acceptance through the real MCP transport on isolated projects."""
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


def parameters(base, roots):
    args = ["-m", "project_preview", "--data-dir", str(base / "db")]
    for project_id, root in roots.items():
        args.extend(["--project", f"{project_id}={root}"])
    return StdioServerParameters(
        command=sys.executable, args=args, cwd=str(base),
        env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")},
    )


class ProjectImprovementsStdioTests(unittest.IsolatedAsyncioTestCase):
    async def test_single_project_never_substitutes_service_root_for_client_workspace(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            root = base / "registered"
            root.mkdir()
            (root / "sample.txt").write_text("registered project\n", encoding="utf-8")
            other = base / "unregistered"
            other.mkdir()
            async with Client(parameters(base, {"default": root}), mode="legacy", raise_exceptions=True) as client:
                discovered = data(await client.call_tool("status", {}))
                self.assertEqual(discovered["projects"][0]["project_id"], "default")
                missing_inputs = {
                    "browse": {}, "preview": {"path": "sample.txt"},
                    "preview_many": {"requests": [{"path": "sample.txt"}]},
                    "search": {"mode": "path", "query": "registered"}, "refresh": {},
                    "refresh_history": {}, "overview": {}, "map_view": {"node_id": "concept:missing", "view": "structure"},
                    "map_inventory": {}, "review_changes": {},
                    "verify_freshness": {"owner_type": "node", "owner_id": "concept:missing"},
                    "list_files": {}, "plan_map_updates": {}, "update_map": {},
                    "context": {"node_id": "project:default"},
                    "traverse": {"start_node_id": "project:default"},
                    "resolve_paths": {"paths": ["sample.txt"]},
                }
                for name, arguments in missing_inputs.items():
                    with self.subTest(tool=name):
                        result = data(await client.call_tool(name, arguments))
                        self.assertFalse(result["ok"], result)
                        self.assertEqual(result["error"], "project_id_required", result)
                rejected = data(await client.call_tool("resolve_project", {"include_metadata": ['identity'], "workspace_path": str(other)}))
                self.assertEqual(rejected["error"], "workspace_not_configured")
                resolved = data(await client.call_tool("resolve_project", {"include_metadata": ['identity'], "workspace_path": str(root)}))
                self.assertEqual(Path(resolved["root_path"]), root)
                self.assertFalse(resolved["selection_is_persistent"])
                self.assertEqual(data(await client.call_tool("overview", {"include_metadata": ['identity'], }))["error"], "project_id_required")
                overview = data(await client.call_tool("overview", {"include_metadata": ['identity'], "project_id": resolved["project_id"]}))
                self.assertTrue(overview["ok"], overview)
                self.assertEqual(Path(overview["project"]["root"]), root)
                all_relations = data(await client.call_tool("traverse", {
                    "project_id": "default", "start_node_id": "project:default",
                    "relations": ["contains", "maps_to", "depends_on", "related_to", "proposes_for"],
                    "max_depth": 1,
                }))
                self.assertTrue(all_relations["ok"], all_relations)
                after = data(await client.call_tool("status", {}))
                self.assertEqual(discovered["projects"], after["projects"])

    async def test_single_named_project_also_requires_explicit_selection(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            root = base / "registered"
            root.mkdir()
            (root / "sample.txt").write_text("named project evidence\n", encoding="utf-8")
            async with Client(parameters(base, {"custom-project": root}), mode="legacy", raise_exceptions=True) as client:
                missing = data(await client.call_tool("preview", {"path": "sample.txt"}))
                self.assertEqual(missing["error"], "project_id_required")
                explicit = data(await client.call_tool("preview", {"project_id": "custom-project", "path": "sample.txt"}))
                self.assertTrue(explicit["ok"], explicit)
                self.assertEqual(explicit["lines"][0]["content"], "named project evidence")

    async def test_proposal_lifecycle_direction_and_freshness_across_sdk(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            roots = {}
            for project_id in ("default", "actual"):
                root = base / project_id
                root.mkdir()
                (root / "mechanism.txt").write_text(project_id + " implemented evidence\n", encoding="utf-8")
                roots[project_id] = root
            async with Client(parameters(base, roots), mode="legacy", raise_exceptions=True) as client:
                resolved = data(await client.call_tool("resolve_project", {"include_metadata": ['identity'], "workspace_path": str(roots["actual"])}))
                self.assertEqual(resolved["project_id"], "actual")
                self.assertTrue(data(await client.call_tool("refresh", {"project_id": "actual"}))["ok"])
                preview = data(await client.call_tool("preview", {"project_id": "actual", "path": "mechanism.txt"}))
                evidence = [{"path": "mechanism.txt", "version_token": preview["version_token"]}]
                change = {
                    "project_id": "actual",
                    "upsert_nodes": [
                        {"id": "concept:proposal", "type": "Concept", "name": "Proposed goal", "state": "confirmed", "lifecycle": "proposed", "evidence": evidence},
                        {"id": "concept:current", "type": "Concept", "name": "Implemented mechanism", "state": "confirmed", "lifecycle": "implemented", "evidence": evidence},
                    ],
                    "upsert_edges": [{"source_id": "concept:proposal", "relation": "proposes_for", "target_id": "concept:current", "evidence": evidence}],
                }
                plan = data(await client.call_tool("plan_map_updates", change))
                self.assertTrue(plan["ok"], plan)
                self.assertFalse(plan["evidence_verified"])
                dry = data(await client.call_tool("update_map", {**change, "dry_run": True}))
                self.assertTrue(dry["valid"], dry)
                self.assertEqual(data(await client.call_tool("search", {"project_id": "actual", "mode": "map", "query": "Proposed goal", "node_types": ["Concept"]}))["total"], 0)
                self.assertTrue(data(await client.call_tool("update_map", change))["ok"])
                context = data(await client.call_tool("context", {"project_id": "actual", "node_id": "concept:proposal"}))
                self.assertEqual(context["node"]["state"], "confirmed")
                self.assertEqual(context["node"]["lifecycle"], "proposed")
                self.assertEqual(context["node_freshness"]["status"], "unknown")
                reverse = data(await client.call_tool("traverse", {"project_id": "actual", "start_node_id": "concept:current", "relations": ["proposes_for"], "direction": "incoming", "max_depth": 1}))
                self.assertEqual(reverse["edges"][0]["source_id"], "concept:proposal")
                self.assertEqual(reverse["edges"][0]["target_id"], "concept:current")
                self.assertEqual(reverse["edges"][0]["traversal_direction"], "incoming")
                self.assertEqual({item["node_id"] for item in reverse["nodes"]}, {"concept:proposal", "concept:current"})
                absent = data(await client.call_tool("search", {"project_id": "default", "mode": "map", "query": "Proposed goal", "node_types": ["Concept"]}))
                self.assertEqual(absent["total"], 0)
                verified = data(await client.call_tool("verify_freshness", {"project_id": "actual", "owner_type": "node", "owner_id": "concept:proposal"}))
                self.assertTrue(verified["ok"], verified)
                self.assertEqual(verified["freshness"]["status"], "fresh")
                (roots["actual"] / "mechanism.txt").write_text("changed after verification\n", encoding="utf-8")
                cached = data(await client.call_tool("context", {"project_id": "actual", "node_id": "concept:proposal"}))
                self.assertEqual(cached["node_freshness"]["status"], "fresh")
                stale = data(await client.call_tool("verify_freshness", {"project_id": "actual", "owner_type": "node", "owner_id": "concept:proposal"}))
                self.assertEqual(stale["freshness"]["status"], "stale")


if __name__ == "__main__":
    unittest.main()
