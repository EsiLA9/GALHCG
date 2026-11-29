from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mcp import Client, StdioServerParameters

from project_preview.filesystem import ProjectFiles
from project_preview.index import ProjectIndex
from project_preview.response_profile import TOOL_FIELDS, metadata_response, output_json_size, project_response
from project_preview.server import make_server
from project_preview.store import IndexStore


def data(result):
    value = result.structured_content
    text = json.loads(next(c.text for c in result.content if c.type == "text"))
    if value is not None:
        assert value == text
    return value or text


class ResponseProfileTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / "alpha"
        self.root.mkdir()
        for n in range(5):
            (self.root / f"file{n}.txt").write_text("needle\n" * 8, encoding="utf-8")
        self.store = IndexStore(self.base / "data")
        self.store.register_project("alpha", self.root)
        self.index = ProjectIndex({"alpha": ProjectFiles(self.root)}, self.store)
        self.index.refresh("alpha")
        self.nodes = [{"id": f"concept:{n}", "name": f"Needle {n}", "summary": "释义 needle", "aliases": ["N"], "type": "Concept", "state": "confirmed", "lifecycle": "implemented",
                       "evidence": [{"path": f"file{i}.txt", "version_token": self.index.preview("alpha", f"file{i}.txt")["version_token"]} for i in range(3)]} for n in range(8)]
        file_id = self.index.resolve_paths("alpha", ["file0.txt"])["results"][0]["node_id"]
        edges = [{"source_id": "concept:0", "relation": "contains", "target_id": f"concept:{n}"} for n in range(1, 8)]
        edges += [{"source_id": f"concept:{n}", "relation": "maps_to", "target_id": file_id, "roles": ["implementation"]} for n in range(8)]
        self.assertTrue(self.index.update_map("alpha", upsert_nodes=self.nodes, upsert_edges=edges)["ok"])
        self.server = make_server(self.index.projects, self.store, self.index)

    async def call(self, tool_name, **args):
        return data(await self.server.call_tool(tool_name, args))

    async def test_schema_matrix_all_tools_and_invalid_metadata_never_execute(self):
        names = {t.name for t in await self.server.list_tools()}
        self.assertEqual(names, set(TOOL_FIELDS))
        for tool in await self.server.list_tools():
            self.assertIn("include_metadata", tool.input_schema["properties"])
        before = self.store.path.read_bytes()
        invalid = await self.call("refresh", project_id="alpha", include_metadata=["all", "stats"])
        self.assertEqual(invalid["error"], "invalid_metadata")
        self.assertFalse(invalid["request_executed"])
        self.assertEqual(before, self.store.path.read_bytes())
        with self.assertRaises(Exception):
            await self.call("refresh", project_id="alpha", include_metadata=["typo"])
        self.assertEqual(before, self.store.path.read_bytes())

    async def test_every_tool_default_details_and_ungrouped_primary_data(self):
        requests = {
            "resolve_project": {"workspace_path": str(self.root)},
            "initialize_project": {"workspace_path": str(self.root), "name": "Alpha", "dry_run": True},
            "browse": {}, "preview": {"path": "file0.txt", "line_count": 2},
            "preview_many": {"requests": [{"path": f"file{i}.txt", "line_count": 2} for i in range(5)]},
            "search": {"mode": "map", "query": "Needle", "limit": 2},
            "project_info": {}, "lookup": {"query": "N", "limit": 2}, "grep": {"query": "needle", "limit": 2},
            "refresh": {}, "refresh_history": {}, "status": {}, "overview": {},
            "map_view": {"node_id": "concept:0", "view": "structure"},
            "traverse": {"start_node_id": "concept:0", "node_limit": 2},
            "map_inventory": {"owner_limit": 1}, "audit_map_quality": {},
            "plan_path_migration": {"moves": [{"old_path": "file0.txt", "new_path": "file1.txt", "kind": "file"}]},
            "audit_manifest_disk": {}, "review_changes": {"include_unchanged": True, "owner_limit": 1},
            "verify_freshness": {"owner_type": "node", "owner_id": "concept:0"},
            "list_freshness_owners": {}, "list_files": {"limit": 2},
            "plan_map_updates": {"upsert_nodes": [self.nodes[0]]},
            "update_map": {"upsert_nodes": [self.nodes[0]], "dry_run": True},
            "context": {"node_id": "concept:0", "neighbor_limit": 1, "evidence_limit": 1},
            "resolve_paths": {"paths": ["file0.txt", "missing.txt"]},
        }
        for name, args in requests.items():
            with self.subTest(tool=name):
                if name not in {"resolve_project", "initialize_project"}:
                    args = {"project_id": "alpha", **args}
                full = await self.call(name, **args, include_metadata=["all"])
                compact = await self.call(name, **args)
                self.assertTrue(compact["ok"], compact)
                for field in ("read_guidance", "project_selection", "parameter_feedback", "effective_query", "work", "budget"):
                    self.assertNotIn(field, compact)
                self.assertEqual(full["project_id"], compact["project_id"])
                self.assertLessEqual(output_json_size(compact), 48000)
                for field in ("next_cursor", "next_offset", "next_start_line", "complete", "truncated", "errors_complete", "valid", "totals", "totals_exact", "all_owners_complete"):
                    if field in full:
                        self.assertEqual(full[field], compact.get(field), field)
                if name == "verify_freshness":
                    self.assertEqual(full["freshness"]["status"], compact["freshness"]["status"])
                if name == "project_info":
                    self.assertEqual(full["defaults"]["limit"], compact["defaults"]["limit"])

    async def test_groups_null_empty_defaults_and_call_isolation(self):
        for name, args in [("lookup", {"query": "N"}), ("overview", {})]:
            args = {"project_id": "alpha", **args}
            default = await self.call(name, **args)
            self.assertEqual(default, await self.call(name, **args, include_metadata=None))
            self.assertEqual(default, await self.call(name, **args, include_metadata=[]))
            query = await self.call(name, **args, include_metadata=["query"])
            self.assertIn("effective_query", query)
            self.assertNotIn("read_guidance", query)
            combined = await self.call(name, **args, include_metadata=["identity", "guidance"])
            self.assertIn("project_selection", combined)
            self.assertIn("read_guidance", combined)
            self.assertNotIn("effective_query", combined)
        detailed, compact = await asyncio.gather(
            self.call("lookup", project_id="alpha", query="N", include_metadata=["all"]),
            self.call("lookup", project_id="alpha", query="N"))
        self.assertIn("parameter_sources", detailed)
        self.assertNotIn("parameter_sources", compact)
        self.assertIn("effective_query", self.index.lookup("alpha", "N"))

    async def test_default_pages_evidence_tokens_adjustments_errors_and_readonly(self):
        before = self.store.path.read_bytes()
        for limit in (2, 1000):
            result = await self.call("lookup", project_id="alpha", query="N", limit=limit)
            self.assertTrue(result["ambiguous"])
            if limit == 1000:
                self.assertEqual(result["limit_adjustment"], "clamped_to_service_maximum")
            ids = [r["id"] for r in result["results"]]
            while result["next_offset"] is not None:
                self.assertFalse(result["complete"])
                self.assertFalse(result["truncated"])
                result = await self.call("lookup", project_id="alpha", query="N", limit=limit, offset=result["next_offset"])
                ids += [r["id"] for r in result["results"]]
            self.assertEqual(len(set(ids)), 8)
        graph = await self.call("traverse", project_id="alpha", start_node_id="concept:0", relations=["contains"], node_limit=2, edge_limit=2)
        cursor = graph["next_cursor"]
        seen = {n["node_id"] for n in graph["nodes"]}
        while cursor:
            graph = await self.call("traverse", project_id="alpha", start_node_id="concept:0", cursor=cursor)
            seen.update(n["node_id"] for n in graph["nodes"])
            cursor = graph["next_cursor"]
        self.assertEqual(len(seen), 8)
        inv = await self.call("map_inventory", project_id="alpha", owner_limit=1)
        item = next(e for e in inv["entries"] if e["owners_next_cursor"])
        self.assertFalse(item["owners_complete"])
        next_owner = await self.call("map_inventory", project_id="alpha", cursor=item["owners_next_cursor"], include_metadata=["query"])
        self.assertTrue(next_owner["ok"])
        context = await self.call("context", project_id="alpha", node_id="concept:0", evidence_limit=1, neighbor_limit=100)
        self.assertTrue(context["parameter_adjustments"])
        self.assertIsNotNone(context["evidence_page"]["next_offset"])
        preview = await self.call("preview", project_id="alpha", path="file0.txt", line_count=2)
        self.assertTrue(preview["version_token"])
        self.assertEqual(preview["next_start_line"], 3)
        self.assertEqual(before, self.store.path.read_bytes())
        for args, expected in [({}, "project_id_required"), ({"project_id": "beta"}, "unknown_project")]:
            error = await self.call("browse", **args)
            self.assertEqual(error["error"], expected)
            self.assertFalse(error["request_executed"])
            self.assertTrue(error["candidates"])

    async def test_budget_is_projected_before_records_are_trimmed(self):
        # A huge diagnostic would discard hits if measurement preceded projection.
        with patch("project_preview.content_query.read_guidance", return_value={"note": "x" * 47000}):
            default = await self.call("lookup", project_id="alpha", query="N")
            details = await self.call("lookup", project_id="alpha", query="N", include_metadata=["all"])
        self.assertEqual(len(default["results"]), 8)
        self.assertEqual(len(details["results"]), 0)
        self.assertTrue(details["truncated"])
        self.assertFalse(details["complete"])
        self.assertEqual(details["stop_reason"], "output_budget")

    def test_nested_primary_data_is_not_removed_by_name_and_all_is_exact(self):
        original = {"ok": True, "effective_query": {"query": "word"}, "results": [{"summary": "keep", "work": {"note": "business"}, "revision": 7}], "next_offset": None, "complete": False, "truncated": True, "stop_reason": "output_budget"}
        self.assertIs(project_response(original, "lookup", frozenset({"all"})), original)
        compact = project_response(original, "lookup", frozenset())
        self.assertEqual(compact["results"], original["results"])
        self.assertEqual(compact["stop_reason"], "output_budget")
        self.assertIn("effective_query", original)


class ResponseProfileStdioTests(unittest.IsolatedAsyncioTestCase):
    async def test_default_and_selected_metadata_on_legacy_and_auto(self):
        for mode in ("legacy", "auto"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temporary:
                base = Path(temporary)
                root = base / "project"
                root.mkdir()
                (root / "main.txt").write_text("needle\n", encoding="utf-8")
                params = StdioServerParameters(command=sys.executable,
                    args=["-m", "project_preview", "--project", f"alpha={root}", "--data-dir", str(base / "data")],
                    env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}, cwd=temporary)
                async with Client(params, mode=mode, raise_exceptions=True) as client:
                    listed = await client.list_tools()
                    self.assertEqual({t.name for t in listed.tools}, set(TOOL_FIELDS))
                    for tool in listed.tools:
                        self.assertIn("include_metadata", tool.input_schema["properties"])
                    compact = data(await client.call_tool("preview", {"project_id": "alpha", "path": "main.txt"}))
                    selected = data(await client.call_tool("preview", {"project_id": "alpha", "path": "main.txt", "include_metadata": ["guidance", "identity"]}))
                    self.assertNotIn("read_guidance", compact)
                    self.assertIn("read_guidance", selected)
                    self.assertIn("project_selection", selected)
                    self.assertEqual(compact["lines"], selected["lines"])
                    invalid = data(await client.call_tool("refresh", {"project_id": "alpha", "include_metadata": ["all", "query"]}))
                    self.assertFalse(invalid["request_executed"])
