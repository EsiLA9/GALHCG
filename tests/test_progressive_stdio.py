from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from mcp import Client

from verification.progressive_fixture import PROJECT_ID, create_progressive_fixture


LEGACY_TOOLS = {
    "resolve_project", "initialize_project", "browse", "preview", "preview_many", "search",
    "project_info", "lookup", "grep", "refresh", "refresh_history", "status", "overview",
    "map_view", "map_inventory", "audit_manifest_disk", "review_changes", "verify_freshness",
    "list_freshness_owners", "list_files", "plan_map_updates", "plan_path_migration",
    "audit_map_quality", "update_map", "context", "traverse", "resolve_paths",
}
SIMPLE_TOOLS = {
    "graph_project", "graph_search", "graph_inspect", "graph_read", "graph_help",
    "graph_edit", "graph_health",
}
ADMIN_TOOLS = {"initialize_project", "refresh", "verify_freshness"}


def _tool_data(result: object) -> dict[str, Any]:
    structured = getattr(result, "structured_content", None)
    if isinstance(structured, dict):
        return structured
    for item in getattr(result, "content", []):
        if getattr(item, "type", None) == "text":
            try:
                value = json.loads(item.text)
            except (TypeError, ValueError):
                return {"raw_text": str(item.text)}
            if isinstance(value, dict):
                return value
    raise AssertionError("MCP 工具没有返回可解析的数据。")


async def _call(client: Client, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    result = await client.call_tool(name, arguments)
    if getattr(result, "is_error", False):
        raise AssertionError(f"{name} returned an MCP error: {_tool_data(result)}")
    return _tool_data(result)


def _next_actions(response: dict[str, Any]) -> list[dict[str, Any]]:
    raw = response.get("next")
    if raw is None:
        raw = response.get("next_actions")
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    return [entry for entry in raw if isinstance(entry, dict)]


def _node_id(node: dict[str, Any]) -> str | None:
    value = node.get("node_id", node.get("id"))
    return value if isinstance(value, str) else None


class ProgressiveStdioAcceptanceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.fixture = create_progressive_fixture(Path(self.temporary.name))

    def tearDown(self) -> None:
        self.temporary.cleanup()

    async def test_legacy_registration_and_stdio_workflow_remain_available(self) -> None:
        async with Client(
            self.fixture.stdio_params(profile=None), mode="legacy", raise_exceptions=True
        ) as client:
            listed = await client.list_tools()
            self.assertEqual({tool.name for tool in listed.tools}, LEGACY_TOOLS)
            self.assertFalse({tool.name for tool in listed.tools} & SIMPLE_TOOLS)
            self.assertIn('resolve_project', client.instructions or '')
            self.assertNotIn('graph_project', client.instructions or '')

            resolved = await _call(
                client,
                "resolve_project",
                {"workspace_path": str(self.fixture.root.resolve())},
            )
            self.assertTrue(resolved.get("ok"), resolved)
            self.assertEqual(Path(resolved["root_path"]).resolve(), self.fixture.root.resolve())
            legacy_project_id = resolved["project_id"]
            overview = await _call(client, "overview", {"project_id": legacy_project_id})
            self.assertTrue(overview.get("ok"), overview)
            search = await _call(
                client,
                "search",
                {
                    "project_id": legacy_project_id,
                    "mode": "map",
                    "query": "CipherEngine",
                    "node_types": ["Concept"],
                },
            )
            self.assertTrue(search.get("ok"), search)
            self.assertEqual(search["results"][0]["id"], "concept:cipher-engine")
            traversal = await _call(
                client,
                "traverse",
                {
                    "project_id": legacy_project_id,
                    "start_node_id": "concept:cipher-engine",
                    "relations": ["depends_on"],
                    "direction": "outgoing",
                    "max_depth": 1,
                },
            )
            self.assertTrue(traversal.get("ok"), traversal)
            self.assertIn(
                "concept:key-schedule",
                {node.get("node_id", node.get("id")) for node in traversal.get("nodes", [])},
            )
            files = await _call(
                client,
                "map_view",
                {
                    "project_id": legacy_project_id,
                    "node_id": "concept:key-schedule",
                    "view": "files",
                },
            )
            self.assertTrue(files.get("ok"), files)
            preview = await _call(
                client,
                "preview",
                {"project_id": legacy_project_id, "path": "src/key_schedule.py", "line_count": 3},
            )
            self.assertTrue(preview.get("ok"), preview)
            self.assertIn("KeySchedule", "\n".join(row["content"] for row in preview["lines"]))

        async with Client(
            self.fixture.stdio_params(profile="legacy"), mode="legacy", raise_exceptions=True
        ) as explicitly_legacy:
            listed = await explicitly_legacy.list_tools()
            self.assertEqual({tool.name for tool in listed.tools}, LEGACY_TOOLS)

    async def test_simple_registration_identity_next_and_explicit_source_recovery(self) -> None:
        before = self.fixture.state_snapshot()
        async with Client(
            self.fixture.stdio_params(profile="simple"), mode="legacy", raise_exceptions=True
        ) as client:
            listed = await client.list_tools()
            tools = {tool.name: tool for tool in listed.tools}
            self.assertEqual(set(tools), SIMPLE_TOOLS)
            instructions = client.instructions or ''
            for name in ('graph_project', 'graph_search', 'graph_inspect', 'graph_read'):
                self.assertIn(name, instructions)
            for name in ('resolve_project', 'initialize_project', 'overview'):
                self.assertNotIn(name, instructions)
            self.assertTrue(all(tool.input_schema.get("type") == "object" for tool in tools.values()))

            help_schema = await _call(
                client, "graph_help", {"topic": "start", "detail": "schema"}
            )
            self.assertEqual(set(help_schema.get("registered", [])), SIMPLE_TOOLS)
            schemas_from_help = {
                item["name"]: item["input_schema"] for item in help_schema.get("tools", [])
            }
            for name in {"graph_project", "graph_search", "graph_inspect", "graph_read"}:
                self.assertEqual(schemas_from_help[name], tools[name].input_schema)
            examples = await _call(
                client, "graph_help", {"topic": "start", "detail": "examples"}
            )
            self.assertEqual(set(examples.get("registered", [])), SIMPLE_TOOLS)
            for example in examples.get("examples", []):
                schema = tools[example["tool"]].input_schema
                required = set(schema.get("required", []))
                self.assertTrue(set(example.get("required_fields", [])) <= required)
            admin_help = await _call(
                client, "graph_help", {"topic": "admin", "detail": "schema"}
            )
            self.assertEqual(set(admin_help.get("registered", [])), SIMPLE_TOOLS)
            self.assertFalse(set(item["name"] for item in admin_help.get("tools", [])) & ADMIN_TOOLS)

            project = await _call(
                client,
                "graph_project",
                {"workspace_path": str(self.fixture.root.resolve()), "expand": False},
            )
            self.assertTrue(project.get("ok"), project)
            identity = project.get("identity", {})
            self.assertEqual(identity.get("project_id"), PROJECT_ID)
            self.assertEqual(Path(identity["root_path"]).resolve(), self.fixture.root.resolve())
            self.assertEqual(len(project.get("modules", [])), 8)
            module_page = project.get("module_page", {})
            self.assertEqual(module_page.get("total"), 9)
            self.assertEqual(module_page.get("next_offset"), 8)
            module_continuation = module_page.get("continuation")
            self.assertIsInstance(module_continuation, dict, project)
            self.assertEqual(module_continuation.get("tool"), "graph_project")
            self.assertEqual(
                module_continuation.get("arguments", {}).get("module_offset"),
                module_page["next_offset"],
            )
            self.assertFalse(project.get("source", {}).get("freshness_checked_this_call"))

            module_page_2 = await _call(
                client,
                module_continuation["tool"],
                module_continuation["arguments"],
            )
            self.assertTrue(module_page_2.get("ok"), module_page_2)
            self.assertEqual(
                [item.get("id") for item in module_page_2.get("modules", [])],
                ["module:runtime"],
            )

            exact = await _call(
                client,
                "graph_search",
                {"project_id": PROJECT_ID, "query": "CipherEngine", "target": "graph"},
            )
            self.assertTrue(exact.get("ok"), exact)
            matches = exact.get("results", [])
            self.assertTrue(matches, exact)
            self.assertEqual(matches[0].get("id"), "concept:cipher-engine")
            self.assertEqual(matches[0].get("match_mode"), "exact_term")
            self.assertIn("name", matches[0].get("matched_fields", []))

            inspect_action = next(
                (
                    action
                    for action in _next_actions(exact)
                    if action.get("tool") == "graph_inspect"
                ),
                None,
            )
            self.assertIsNotNone(inspect_action, exact)
            self.assertIn(inspect_action["tool"], tools)
            self.assertIsInstance(inspect_action.get("arguments"), dict)
            self.assertEqual(inspect_action["arguments"].get("project_id"), PROJECT_ID)
            self.assertEqual(inspect_action["arguments"].get("node_id"), "concept:cipher-engine")
            inspected = await _call(client, inspect_action["tool"], inspect_action["arguments"])
            self.assertTrue(inspected.get("ok"), inspected)
            self.assertEqual(inspected.get("node", {}).get("id"), "concept:cipher-engine")

            miss = await _call(
                client,
                "graph_search",
                {
                    "project_id": PROJECT_ID,
                    "query": "UnmappedFallbackMarker",
                    "target": "graph",
                },
            )
            self.assertTrue(miss.get("ok"), miss)
            self.assertFalse(miss.get("results"), miss)
            self.assertEqual(miss.get("target"), "graph")
            self.assertEqual(miss.get("total"), 0)
            self.assertTrue(miss.get("complete"), miss)
            self.assertTrue(
                {action.get("arguments", {}).get("target") for action in _next_actions(miss)}
                >= {"path", "source"},
                miss,
            )
            recovery = next(
                (
                    action
                    for action in _next_actions(miss)
                    if action.get("tool") == "graph_search"
                    and action.get("arguments", {}).get("target") == "source"
                ),
                None,
            )
            self.assertIsNotNone(recovery, miss)
            self.assertEqual(recovery["arguments"].get("project_id"), PROJECT_ID)
            # Union contract: suggestions echo the normalized term list.
            self.assertEqual(recovery["arguments"].get("query"), ["UnmappedFallbackMarker"])
            source_result = await _call(client, recovery["tool"], recovery["arguments"])
            self.assertTrue(source_result.get("ok"), source_result)
            self.assertTrue(source_result.get("results"), source_result)
            self.assertEqual(source_result["results"][0].get("path"), "src/unmapped.py")

        self.assertEqual(self.fixture.state_snapshot(), before)

    async def test_simple_high_degree_pages_and_read_are_non_mutating(self) -> None:
        before = self.fixture.state_snapshot()
        async with Client(
            self.fixture.stdio_params(profile="simple"), mode="legacy", raise_exceptions=True
        ) as client:
            listed = {tool.name for tool in (await client.list_tools()).tools}
            self.assertEqual(listed, SIMPLE_TOOLS)
            card = await _call(
                client,
                "graph_inspect",
                {"project_id": PROJECT_ID, "node_id": "concept:cipher-engine", "view": "card"},
            )
            self.assertTrue(card.get("ok"), card)
            self.assertEqual(card.get("node", {}).get("id"), "concept:cipher-engine")
            selected = card.get("key_neighbors", [])
            self.assertLessEqual(len(selected), 8)
            selection = card.get("selection")
            self.assertIsInstance(selection, dict, card)
            self.assertGreater(selection.get("unselected_count", 0), 0)

            page = await _call(
                client,
                "graph_inspect",
                {
                    "project_id": PROJECT_ID,
                    "node_id": "concept:cipher-engine",
                    "view": "traverse",
                    "relations": ["depends_on"],
                    "direction": "outgoing",
                    "max_depth": 1,
                    "node_limit": 5,
                    "edge_limit": 5,
                },
            )
            self.assertFalse(page.get("complete"), page)
            self.assertFalse(page.get("truncated"), page)
            self.assertEqual(page.get("stop_reason"), "page_limit")
            self.assertTrue(page.get("next_cursor"), page)
            nodes = {
                node_id for node in page.get("nodes", [])
                if (node_id := _node_id(node)) is not None
            }
            edge_keys = {
                (edge["source_id"], edge["relation"], edge["target_id"])
                for edge in page.get("edges", [])
            }
            self.assertEqual({edge[1] for edge in edge_keys}, {"depends_on"})
            self.assertEqual({edge[0] for edge in edge_keys}, {"concept:cipher-engine"})
            cursor = page["next_cursor"]
            last_page = page
            pages_read = 1
            while cursor:
                continued = await _call(
                    client,
                    "graph_inspect",
                    {
                        "project_id": PROJECT_ID,
                        "node_id": "concept:cipher-engine",
                        "view": "traverse",
                        "relations": ["depends_on"],
                        "direction": "outgoing",
                        "max_depth": 1,
                        "cursor": cursor,
                    },
                )
                self.assertTrue(continued.get("ok"), continued)
                next_edges = {
                    (edge["source_id"], edge["relation"], edge["target_id"])
                    for edge in continued.get("edges", [])
                }
                self.assertFalse(edge_keys & next_edges, continued)
                edge_keys |= next_edges
                nodes.update(
                    node_id for node in continued.get("nodes", [])
                    if (node_id := _node_id(node)) is not None
                )
                cursor = continued.get("next_cursor")
                last_page = continued
                pages_read += 1
                self.assertLessEqual(pages_read, 10, "high-degree traversal did not terminate")
            self.assertTrue(last_page.get("complete"), last_page)
            self.assertFalse(last_page.get("truncated"), last_page)
            self.assertEqual(len(edge_keys), 11)
            self.assertEqual(len(nodes), 12)
            self.assertIn("concept:key-schedule", nodes)

            node_evidence = await _call(
                client,
                "graph_inspect",
                {
                    "project_id": PROJECT_ID,
                    "node_id": "concept:cipher-engine",
                    "view": "evidence",
                    "evidence_owner": "node",
                    "evidence_limit": 1,
                },
            )
            self.assertTrue(node_evidence.get("node_evidence_page", {}).get("complete"), node_evidence)
            edge_evidence = await _call(
                client,
                "graph_inspect",
                {
                    "project_id": PROJECT_ID,
                    "node_id": "concept:cipher-engine",
                    "view": "evidence",
                    "evidence_owner": "edge",
                    "edge_id": self.fixture.evidence_edge_id,
                    "evidence_limit": 1,
                },
            )
            edge_page = edge_evidence.get("edge_evidence_page", {})
            self.assertFalse(edge_page.get("complete"), edge_evidence)
            self.assertEqual(edge_page.get("total"), 2)
            self.assertNotIn("evidence_page", edge_evidence)
            self.assertNotIn("edge_evidence", edge_evidence.get("completeness", {}))
            continuation = edge_evidence.get("continuation")
            self.assertIsInstance(continuation, dict, edge_evidence)
            self.assertEqual(continuation.get("tool"), "graph_inspect")
            continuation_args = continuation.get("arguments", {})
            self.assertIn(continuation["tool"], listed)
            self.assertEqual(continuation_args.get("evidence_owner"), "edge")
            self.assertEqual(continuation_args.get("edge_id"), self.fixture.evidence_edge_id)
            edge_evidence_page_2 = await _call(
                client, continuation["tool"], continuation_args
            )
            self.assertTrue(edge_evidence_page_2.get("edge_evidence_page", {}).get("complete"))
            self.assertEqual(len(edge_evidence_page_2.get("edge_evidence", [])), 1)

            read = await _call(
                client,
                "graph_read",
                {
                    "project_id": PROJECT_ID,
                    "path": "src/core.py",
                    "start_line": 1,
                    "line_count": 3,
                },
            )
            self.assertTrue(read.get("ok"), read)
            self.assertIn("CipherEngine", json.dumps(read, ensure_ascii=False))
            self.assertTrue(read.get("version_token"), read)
            self.assertFalse(read.get("source", {}).get("manifest_refreshed"))
            self.assertEqual(
                [line["line_number"] for line in read.get("lines", [])], [1, 2, 3]
            )
            indexed_status = read.get("index_status") or read.get("source", {}).get("index_status") or read.get("effective_scope", {}).get("index_status")
            self.assertIsInstance(indexed_status, dict, read)
            self.assertTrue(indexed_status.get("indexed"), indexed_status)
            file_continuation = read.get("continuation")
            self.assertIsInstance(file_continuation, dict, read)
            self.assertEqual(file_continuation.get("tool"), "graph_read")
            self.assertIn(file_continuation["tool"], listed)
            continued_read = await _call(
                client,
                file_continuation["tool"],
                file_continuation.get("arguments", {}),
            )
            self.assertEqual(
                [line["line_number"] for line in continued_read.get("lines", [])], [4]
            )
            self.assertEqual(continued_read.get("path"), "src/core.py")
            unindexed = await _call(
                client,
                "graph_read",
                {
                    "project_id": PROJECT_ID,
                    "path": self.fixture.unindexed_path,
                    "line_count": 2,
                },
            )
            self.assertTrue(unindexed.get("ok"), unindexed)
            self.assertIn("unindexed_but_readable", json.dumps(unindexed, ensure_ascii=False))
            unindexed_status = unindexed.get("index_status") or unindexed.get("source", {}).get("index_status") or unindexed.get("effective_scope", {}).get("index_status")
            self.assertIsInstance(unindexed_status, dict, unindexed)
            self.assertFalse(unindexed_status.get("indexed"), unindexed_status)
            self.assertTrue(unindexed_status.get("refresh_required"), unindexed_status)

        after = self.fixture.state_snapshot()
        self.assertEqual(after, before, "read-only progressive calls changed the isolated project snapshot")

    async def test_simple_admin_tools_are_opt_in_and_callable(self) -> None:
        async with Client(
            self.fixture.stdio_params(profile="simple"), mode="legacy", raise_exceptions=True
        ) as ordinary:
            ordinary_names = {tool.name for tool in (await ordinary.list_tools()).tools}
            self.assertEqual(ordinary_names, SIMPLE_TOOLS)

        async with Client(
            self.fixture.stdio_params(profile="simple", enable_admin=True),
            mode="legacy",
            raise_exceptions=True,
        ) as admin:
            admin_tools = (await admin.list_tools()).tools
            admin_by_name = {tool.name: tool for tool in admin_tools}
            admin_names = set(admin_by_name)
            self.assertEqual(admin_names, SIMPLE_TOOLS | ADMIN_TOOLS)
            admin_help = await _call(
                admin, "graph_help", {"topic": "admin", "detail": "schema"}
            )
            self.assertEqual(set(admin_help.get("registered", [])), admin_names)
            admin_help_schemas = {
                item["name"]: item["input_schema"] for item in admin_help.get("tools", [])
            }
            for name in ADMIN_TOOLS:
                self.assertEqual(admin_help_schemas[name], admin_by_name[name].input_schema)
            dry_run = await _call(
                admin,
                "initialize_project",
                {
                    "workspace_path": str(self.fixture.root.resolve()),
                    "name": "Progressive Fixture",
                    "dry_run": True,
                },
            )
            self.assertTrue(dry_run.get("ok"), dry_run)
            self.assertTrue(dry_run.get("dry_run"), dry_run)
            refreshed = await _call(admin, "refresh", {"project_id": PROJECT_ID})
            self.assertTrue(refreshed.get("ok"), refreshed)
            verified = await _call(
                admin,
                "verify_freshness",
                {"project_id": PROJECT_ID, "owner_type": "node", "owner_id": "concept:cipher-engine"},
            )
            self.assertTrue(verified.get("ok"), verified)


if __name__ == "__main__":
    unittest.main()
