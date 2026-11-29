"""Per-call MCP presentation; internal APIs and resources retain their full contract.

Only declared top-level fields and declared nested paths are optional. Business
records, evidence, errors and independent continuation domains are never sliced.
The context is also consulted by output budget measurement before page trimming.
"""
from __future__ import annotations

import inspect
import json
from contextvars import ContextVar
from functools import wraps
from typing import Annotated, Any, Literal

from pydantic import Field

MetadataInput = Annotated[
    list[Literal["query", "identity", "stats", "guidance", "provenance", "all"]] | None,
    Field(description="默认精简施工结果。显式选择 query/identity/stats/guidance/provenance；all 独占返回完整详情。省略/null/[] 均精简，每次调用独立选择。", max_length=6),
]

# No presentation context means a direct API/resource call: preserve full data.
_profile: ContextVar[tuple[str, frozenset[str]] | None] = ContextVar("mcp_response_profile", default=None)

COMMON = {
    "query": frozenset({"effective_query", "parameter_feedback", "parameter_sources", "preset", "named_scope"}),
    "identity": frozenset({"project_selection", "selection_reason", "selection_is_persistent", "root_fingerprint", "match_type"}),
    "stats": frozenset({"work", "budget", "elapsed_ms"}),
    "guidance": frozenset({"read_guidance", "freshness_guidance", "migration_guidance", "batch_guidance", "scope_note", "identity_resolution", "next_action"}),
    "provenance": frozenset({"revision", "metadata_hash", "map_revision", "change_review_revision"}),
}

# Explicit tool matrix: adding a new tool requires selecting its optional fields.
QUERY_PAGE = {"query": {"query", "mode", "directory", "limit", "offset", "case_sensitive", "node_types", "lifecycles", "context_lines", "read_only", "selection"}}
GRAPH = {
    "query": {"relations", "direction", "max_depth", "node_limit", "edge_limit", "node_types", "lifecycles", "lifecycle_filter", "path_selection", "node_offset", "edge_offset"},
    "stats": {"total_nodes", "total_edges", "visited_nodes", "visited_edges"},
}
TOOL_FIELDS: dict[str, dict[str, set[str]]] = {
    "resolve_project": {}, "initialize_project": {"guidance": {"next_steps"}},
    "browse": {"query": {"directory"}}, "preview": {"guidance": {"continuation"}},
    "preview_many": {"query": {"offset"}}, "search": QUERY_PAGE,
    "project_info": {"query": {"default_sources", "source_scope_origins", "scope_offset", "scope_limit"}, "guidance": {"scope_contract"}},
    "lookup": QUERY_PAGE, "grep": QUERY_PAGE,
    "refresh": {}, "refresh_history": {"query": {"limit", "offset"}},
    "status": {"query": {"limit", "offset"}},
    "overview": GRAPH, "map_view": GRAPH, "traverse": GRAPH,
    "map_inventory": {"query": {"limit", "owner_limit", "selection", "concept_id", "roles"}, "provenance": {"manifest_baseline"}},
    "audit_map_quality": {"guidance": {"note"}},
    "plan_path_migration": {"guidance": {"ordered_steps", "note"}},
    "audit_manifest_disk": {"guidance": {"note", "owner_scope"}},
    "review_changes": {"query": {"limit", "owner_limit", "offset", "owner_offset", "include_unchanged"}, "provenance": {"checked_at"}},
    "verify_freshness": {}, "list_freshness_owners": {},
    "list_files": {"query": {"directory", "limit", "offset", "include_directories"}},
    "plan_map_updates": {"stats": {"validation_work", "input_bytes", "limits"}, "guidance": {"next_step"}},
    "update_map": {"stats": {"validation_work"}},
    "context": {"guidance": {"freshness_check"}}, "resolve_paths": {},
}

# Specific nested paths only; no recursive deletion by field name.
NESTED: dict[str, dict[str, set[tuple[str, ...]]]] = {
    "overview": {
        "stats": {("project", "discovered_file_count"), ("project", "discovered_directory_count"), ("project", "semantic_map"), ("project", "semantic_map_scope")},
        "identity": {("project", "root"), ("project", "root_truncated"), ("project", "root_fingerprint"), ("project", "project_id")},
    },
    "preview_many": {"guidance": {("results", "*", "continuation")}},
    "status": {"identity": {("projects", "*", "root_fingerprint")}, "guidance": {("projects", "*", "semantic_map", "freshness", "note")}},
    "map_inventory": {"guidance": {("totals_scope", key) for key in ("maps_to_counts", "association_counts", "historical_paths", "manifest_scope", "zero_result_semantics")}},
    "audit_map_quality": {"guidance": {("entries", "*", "next_action")}},
    "plan_path_migration": {"guidance": {("disk_observation", "note"), ("impacts", "*", "evidence_scope")}},
    "audit_manifest_disk": {
        "guidance": {("manifest_scope", "note"), ("manifest_scope", "basis"), ("disk_observation", "fingerprint_basis"), ("disk_observation", "ignore_rules"), ("disk_observation", "metadata_changed_interpretation")},
        "stats": {("disk_observation", "elapsed_ms"), ("disk_observation", "enumerated_entries"), ("disk_observation", "path_bytes")},
    },
    "context": {"guidance": {("neighbors", "*", "relation_semantics")}},
    "verify_freshness": {"stats": {("freshness_check", key) for key in ("files_checked", "file_limit", "bytes_hashed", "byte_limit", "elapsed_ms", "time_limit_ms")}},
}
for _tool in ("overview", "map_view", "traverse"):
    NESTED.setdefault(_tool, {}).setdefault("guidance", set()).update({
        (field, "*", "relation_semantics") for field in ("edges", "shortest_path")
    })


def _without_path(value: Any, path: tuple[str, ...]) -> Any:
    if not path:
        return value
    head, *tail = path
    if head == "*" and isinstance(value, list):
        return [_without_path(item, tuple(tail)) for item in value]
    if isinstance(value, dict) and head in value:
        copy = dict(value)
        if tail:
            copy[head] = _without_path(copy[head], tuple(tail))
        else:
            copy.pop(head)
        return copy
    return value


def _clean_nulls(value: Any) -> Any:
    if isinstance(value, list):
        return [_clean_nulls(item) for item in value]
    if isinstance(value, dict):
        # Null continuations and stop reasons are part of the page contract.
        return {k: _clean_nulls(v) for k, v in value.items()
                if v is not None or "next_" in k or k == "stop_reason"}
    return value


def project_response(result: Any, tool: str, groups: frozenset[str]) -> Any:
    if not isinstance(result, dict) or "all" in groups:
        return result
    response = dict(result)
    feedback = result.get("parameter_feedback")
    if isinstance(feedback, dict) and feedback.get("adjustments") and "query" not in groups:
        response["parameter_adjustments"] = feedback["adjustments"]
    for group in COMMON:
        if group not in groups:
            for key in COMMON[group] | TOOL_FIELDS[tool].get(group, set()):
                if key in {"revision", "map_revision"} and tool in {"update_map", "plan_map_updates"}:
                    continue  # Write/plan baselines remain actionable in default mode.
                response.pop(key, None)
            for path in NESTED.get(tool, {}).get(group, set()):
                response = _without_path(response, path)
    if tool == "overview" and not response.get("project"):
        response.pop("project", None)
    if tool in {"lookup", "grep"}:
        if not response.get("limit_adjustment"):
            response.pop("limit_adjustment", None)
    # Stable context status remains; the long explanation is optional.
    if tool == "context" and "guidance" not in groups and "node_freshness" in response:
        response["freshness_checked_this_call"] = False
    before_clean = response
    response = _clean_nulls(response)
    # Requested diagnostic groups retain their original values, including null
    # inputs which distinguish inherited defaults from explicitly supplied ones.
    for group in groups:
        for key in COMMON[group] | TOOL_FIELDS[tool].get(group, set()):
            if key in before_clean:
                response[key] = before_clean[key]
    # Search and graph records belong to the selected project; avoid repeating it.
    for field in ("results", "nodes"):
        if isinstance(response.get(field), list):
            response[field] = [
                {k: v for k, v in item.items() if not (k == "project_id" and v == response.get("project_id"))}
                if isinstance(item, dict) else item for item in response[field]
            ]
    return response


def response_for_budget(value: Any) -> Any:
    """Project only response envelopes; request/row/hash measurement stays raw."""
    profile = _profile.get()
    if profile is not None and isinstance(value, dict) and "ok" in value:
        return project_response(value, *profile)
    return value


def output_json_size(value: Any) -> int:
    """Measure the selected response before output trimming, never input hashes."""
    value = response_for_budget(value)
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def metadata_response(fn):
    """Publish a typed extra argument and scope presentation to this tool call."""
    if fn.__name__ not in TOOL_FIELDS:
        raise ValueError(f"Missing response contract: {fn.__name__}")
    signature = inspect.signature(fn, eval_str=True)

    @wraps(fn)
    def wrapped(*args, include_metadata=None, **kwargs):
        if (not isinstance(include_metadata, (list, type(None)))
                or any(not isinstance(item, str) for item in include_metadata or [])):
            return {"ok": False, "error": "invalid_metadata", "message": "include_metadata 必须是已知组名列表。", "request_executed": False}
        groups = frozenset(include_metadata or [])
        if not groups <= {*COMMON, "all"} or ("all" in groups and len(groups) != 1):
            return {"ok": False, "error": "invalid_metadata", "message": "include_metadata 选择已知组；all 必须独占。", "request_executed": False}
        token = _profile.set((fn.__name__, groups))
        try:
            return project_response(fn(*args, **kwargs), fn.__name__, groups)
        finally:
            _profile.reset(token)

    wrapped.__signature__ = signature.replace(parameters=[*signature.parameters.values(),
        inspect.Parameter("include_metadata", inspect.Parameter.KEYWORD_ONLY, default=None, annotation=MetadataInput)])
    wrapped.__annotations__ = {key: p.annotation for key, p in wrapped.__signature__.parameters.items()}
    wrapped.__annotations__["return"] = signature.return_annotation
    return wrapped
