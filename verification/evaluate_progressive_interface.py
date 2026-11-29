from __future__ import annotations

import argparse
import asyncio
import json
import tempfile
from pathlib import Path
from typing import Any

from mcp import Client

from verification.progressive_fixture import PROJECT_ID, ProgressiveFixture, create_progressive_fixture


def _json_bytes(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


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
    raise RuntimeError("MCP tool returned no structured or JSON-text object")


def _surface_metrics(tools: list[Any]) -> dict[str, Any]:
    tool_records = [
        {
            "name": tool.name,
            "description": tool.description or "",
            "input_schema": tool.input_schema,
        }
        for tool in tools
    ]
    return {
        "tool_count": len(tools),
        "names": [tool.name for tool in tools],
        "tool_name_utf8_bytes": sum(len(tool.name.encode("utf-8")) for tool in tools),
        "description_utf8_bytes": sum(
            len((tool.description or "").encode("utf-8")) for tool in tools
        ),
        "input_schema_compact_json_utf8_bytes": sum(
            _json_bytes(tool.input_schema) for tool in tools
        ),
        "combined_name_description_schema_compact_json_utf8_bytes": _json_bytes(tool_records),
        "measurement": (
            "UTF-8 byte counts of name/description and compact JSON of SDK-decoded input_schema; "
            "not MCP JSON-RPC envelope bytes or model token counts"
        ),
    }


def _sample(data: dict[str, Any]) -> dict[str, Any]:
    useful = (
        "ok", "project_id", "identity", "target", "query", "mode", "outcome", "total",
        "node_id", "view", "node", "modules", "matches", "results", "key_neighbors",
        "selection", "effective_scope", "source", "nodes", "edges", "mapped_files",
        "lines", "version_token_status", "version_token", "next", "next_cursor",
        "complete", "truncated", "stop_reason", "error", "message",
    )
    candidate: dict[str, Any] = {}
    array_limits = {
        "modules": 3,
        "matches": 3,
        "results": 3,
        "key_neighbors": 3,
        "nodes": 3,
        "edges": 3,
        "mapped_files": 3,
        "lines": 4,
        "next": 3,
    }
    sample_counts: dict[str, int] = {}
    for key in useful:
        if key not in data:
            continue
        value = data[key]
        if isinstance(value, list) and key in array_limits:
            sample_counts[key] = len(value)
            candidate[key] = value[:array_limits[key]]
        else:
            candidate[key] = value
    if sample_counts:
        candidate["sampled_array_counts"] = sample_counts
    encoded = json.dumps(candidate, ensure_ascii=False, separators=(",", ":"))
    if len(encoded) <= 5_000:
        return candidate
    return {"sample_truncated": True, "sample_json_prefix": encoded[:4_900]}


class Recorder:
    def __init__(self, client: Client, tool_map: dict[str, Any]) -> None:
        self.client = client
        self.tool_map = tool_map
        self.calls: list[dict[str, Any]] = []

    async def call(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        recommended: bool = False,
    ) -> dict[str, Any]:
        result = await self.client.call_tool(name, arguments)
        if getattr(result, "is_error", False):
            data = _tool_data(result)
            raise RuntimeError(f"MCP call {name} failed: {data}")
        data = _tool_data(result)
        content_text_bytes = sum(
            len(str(item.text).encode("utf-8"))
            for item in getattr(result, "content", [])
            if getattr(item, "type", None) == "text"
        )
        record = {
            "tool": name,
            "arguments": arguments,
            "recommended_next_invocation": recommended,
            "registered_schema_present": name in self.tool_map,
            "call_succeeded_through_real_stdio_sdk": True,
            "structured_json_utf8_bytes": _json_bytes(data),
            "content_text_utf8_bytes": content_text_bytes,
            "sample": _sample(data),
        }
        self.calls.append(record)
        return data

    def next_action(self, data: dict[str, Any], *, tool: str, predicate=None) -> dict[str, Any]:
        raw = data.get("next", [])
        if isinstance(raw, dict):
            raw = [raw]
        if not isinstance(raw, list):
            raw = []
        for action in raw:
            if not isinstance(action, dict) or action.get("tool") != tool:
                continue
            if predicate is None or predicate(action):
                arguments = action.get("arguments")
                if not isinstance(arguments, dict):
                    raise RuntimeError(f"next action for {tool} has no arguments object: {action}")
                if tool not in self.tool_map:
                    raise RuntimeError(f"next points to an unregistered tool: {tool}")
                return action
        raise RuntimeError(f"No executable next action for {tool} in response: {_sample(data)}")

    async def follow_next(self, data: dict[str, Any], *, tool: str, predicate=None) -> dict[str, Any]:
        action = self.next_action(data, tool=tool, predicate=predicate)
        return await self.call(tool, action["arguments"], recommended=True)


async def _legacy_run(fixture: ProgressiveFixture) -> dict[str, Any]:
    async with Client(
        fixture.stdio_params(profile=None), mode="legacy", raise_exceptions=True
    ) as client:
        tool_list = await client.list_tools()
        tools = {tool.name: tool for tool in tool_list.tools}
        recorder = Recorder(client, tools)
        resolved = await recorder.call(
            "resolve_project",
            {"workspace_path": str(fixture.root.resolve())},
        )
        legacy_project_id = resolved.get("project_id")
        if resolved.get("ok") is not True or legacy_project_id != PROJECT_ID:
            raise RuntimeError(f"legacy workspace identity did not resolve: {resolved}")
        await recorder.call("overview", {"project_id": legacy_project_id})
        search = await recorder.call(
            "search",
            {
                "project_id": legacy_project_id,
                "mode": "map",
                "query": "CipherEngine",
                "node_types": ["Concept"],
            },
        )
        traversal = await recorder.call(
            "traverse",
            {
                "project_id": legacy_project_id,
                "start_node_id": "concept:cipher-engine",
                "relations": ["depends_on"],
                "direction": "outgoing",
                "max_depth": 1,
            },
        )
        key_node = next(
            (
                node
                for node in traversal.get("nodes", [])
                if node.get("node_id", node.get("id")) == "concept:key-schedule"
            ),
            None,
        )
        if key_node is None:
            raise RuntimeError("legacy dependency traversal did not find KeySchedule")
        await recorder.call(
            "map_view",
            {"project_id": legacy_project_id, "node_id": "concept:key-schedule", "view": "files"},
        )
        await recorder.call(
            "preview",
            {"project_id": legacy_project_id, "path": "src/key_schedule.py", "line_count": 3},
        )
        return {
            "tool_surface": _surface_metrics(tool_list.tools),
            "workflow_call_count": len(recorder.calls),
            "recommended_next_invocations": sum(
                1 for call in recorder.calls if call["recommended_next_invocation"]
            ),
            "calls": recorder.calls,
            "fixed_script_notice": "This is a scripted SDK workflow, not a measurement of an independent Agent.",
        }


async def _simple_run(fixture: ProgressiveFixture) -> dict[str, Any]:
    async with Client(
        fixture.stdio_params(profile="simple"), mode="legacy", raise_exceptions=True
    ) as client:
        tool_list = await client.list_tools()
        tools = {tool.name: tool for tool in tool_list.tools}
        recorder = Recorder(client, tools)

        await recorder.call(
            "graph_project",
            {"workspace_path": str(fixture.root.resolve()), "expand": False},
        )
        search = await recorder.call(
            "graph_search",
            {"project_id": PROJECT_ID, "query": "CipherEngine", "target": "graph"},
        )
        card = await recorder.follow_next(search, tool="graph_inspect")
        relations = await recorder.follow_next(
            card,
            tool="graph_inspect",
            predicate=lambda action: action.get("arguments", {}).get("view") == "relations",
        )
        dependency_edge = next(
            (
                edge
                for edge in relations.get("edges", [])
                if edge.get("relation") == "depends_on"
                and edge.get("source_id") == "concept:cipher-engine"
                and edge.get("target_id") == "concept:key-schedule"
            ),
            None,
        )
        if dependency_edge is None:
            raise RuntimeError("simple relation expansion did not find the KeySchedule dependency")
        files = await recorder.call(
            "graph_inspect",
            {"project_id": PROJECT_ID, "node_id": "concept:key-schedule", "view": "files"},
        )
        await recorder.follow_next(files, tool="graph_read")
        return {
            "tool_surface": _surface_metrics(tool_list.tools),
            "workflow_call_count": len(recorder.calls),
            "recommended_next_invocations": sum(
                1 for call in recorder.calls if call["recommended_next_invocation"]
            ),
            "calls": recorder.calls,
            "fixed_script_notice": "This is a scripted SDK workflow, not a measurement of an independent Agent.",
        }


async def evaluate(profiles: list[str]) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="galhcg-progressive-eval-") as temporary:
        fixture = create_progressive_fixture(Path(temporary))
        before = fixture.state_snapshot()
        results: dict[str, Any] = {}
        if "legacy" in profiles:
            results["legacy"] = await _legacy_run(fixture)
        if "simple" in profiles:
            results["simple"] = await _simple_run(fixture)
        after = fixture.state_snapshot()
        for profile in results.values():
            calls = profile["calls"]
            profile["workflow_structured_json_utf8_bytes_total"] = sum(
                call["structured_json_utf8_bytes"] for call in calls
            )
            profile["workflow_content_text_utf8_bytes_total"] = sum(
                call["content_text_utf8_bytes"] for call in calls
            )
        return {
            "evaluation": "isolated_stdio_workflow_comparison",
            "fixture_project_id": PROJECT_ID,
            "scenario": "identify CipherEngine, inspect its dependency, locate KeySchedule source, read the file",
            "profiles": results,
            "isolated_project_snapshot_before_reads": before,
            "isolated_project_snapshot_after_reads": after,
            "reads_preserved_fixture_snapshot": before == after,
            "measurement_limits": [
                "Token counts and host-side prompt/context overhead are unknown.",
                "Structured response bytes are compact UTF-8 JSON of SDK-decoded tool data, not the JSON-RPC envelope.",
                "Tool surface byte counts use the SDK-decoded names, descriptions, and input_schema.",
                "The workflow and selected next actions are scripted; they do not establish independent Agent behavior.",
            ],
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--profiles",
        nargs="+",
        choices=("legacy", "simple"),
        default=["legacy", "simple"],
        help="Profiles to measure; legacy-only can collect a baseline before the simple profile is ready.",
    )
    args = parser.parse_args()
    result = asyncio.run(evaluate(args.profiles))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
