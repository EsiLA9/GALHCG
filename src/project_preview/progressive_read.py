"""Thin, read-only adapters for the progressive project navigation interface.

The service deliberately delegates graph search, traversal, metadata, and file
reading to the existing index.  The only local SQL is for small, indexed
relation-group selections and the project's direct Module list; both have
explicit limits and never scan source files.
"""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from typing import Any

from project_preview.page_contract import page_status


RELATIONS = ("contains", "maps_to", "depends_on", "proposes_for", "related_to")
DEFAULT_KEY_NEIGHBOR_LIMIT = 8
MAX_KEY_NEIGHBOR_LIMIT = 20
KEY_NEIGHBOR_CANDIDATES_PER_GROUP = 2
MAX_STRUCTURE_LIMIT = 20
MAX_PROJECT_PAGE = 32
DEFAULT_BATCH_SIZE = 8

# The ordering is intentional and stable: implementation paths and direct
# ownership/dependency edges are useful navigation anchors.  Each group gets a
# bounded candidate query before the global display limit is applied.
_KEY_GROUP_ORDER = (
    ("maps_to", "outgoing"),
    ("maps_to", "incoming"),
    ("contains", "incoming"),
    ("depends_on", "outgoing"),
    ("depends_on", "incoming"),
    ("contains", "outgoing"),
    ("proposes_for", "outgoing"),
    ("proposes_for", "incoming"),
    ("related_to", "undirected"),
)
_GROUP_RANK = {value: rank for rank, value in enumerate(_KEY_GROUP_ORDER)}


class ProgressiveRead:
    """Read-only progressive facade over a configured ``ProjectIndex``."""

    def __init__(
        self,
        index: Any,
        *,
        registered_tools: Iterable[str] = (),
    ) -> None:
        self.index = index
        self.registered_tools = frozenset(
            item for item in registered_tools if isinstance(item, str)
        )

    def project(
        self,
        *,
        workspace_path: str | None = None,
        project_id: str | None = None,
        expand: bool = False,
        scope_offset: int = 0,
        scope_limit: int = 8,
        module_offset: int = 0,
        module_limit: int = 8,
        catalog_offset: int = 0,
        catalog_limit: int = 8,
    ) -> dict[str, Any]:
        """Resolve or describe one project without registering or refreshing it."""
        if workspace_path is not None and project_id is not None:
            return self._error(
                "invalid_input",
                "workspace_path 与 project_id 不能同时指定。",
                request_executed=False,
            )
        if workspace_path is None and project_id is None:
            return self._error(
                "project_id_required",
                "请提供 Agent 的绝对工作目录，或显式提供已核对的 project_id。",
                request_executed=False,
                identity_resolution={
                    "tool": "graph_project",
                    "required_input": "workspace_path 或 project_id",
                    "selection_is_persistent": False,
                },
            )
        if type(expand) is not bool:
            return self._error("invalid_input", "expand 必须是布尔值。", request_executed=False)
        if not self._valid_page(module_offset, module_limit, MAX_PROJECT_PAGE):
            return self._error(
                "invalid_input", "module_offset 必须非负，module_limit 必须为 1–32。",
                request_executed=False,
            )
        if not self._valid_page(scope_offset, scope_limit, MAX_PROJECT_PAGE):
            return self._error(
                "invalid_input", "scope_offset 必须非负，scope_limit 必须为 1–32。",
                request_executed=False,
            )
        if not self._valid_page(catalog_offset, catalog_limit, MAX_PROJECT_PAGE):
            return self._error(
                "invalid_input", "catalog_offset 必须非负，catalog_limit 必须为 1–32。",
                request_executed=False,
            )

        resolution: dict[str, Any] | None = None
        selected_id = project_id
        if workspace_path is not None:
            # Import lazily because server imports this facade during tool
            # registration.  The resolver only matches a supplied path and
            # does not persist a selected project.
            from project_preview.server import _resolve_project_by_workspace_path

            resolution = _resolve_project_by_workspace_path(self.index, workspace_path)
            if not resolution.get("ok"):
                return resolution
            selected_id = resolution.get("project_id")
        if not isinstance(selected_id, str) or not selected_id:
            return self._error("invalid_input", "project_id 无效。", request_executed=False)

        info = self.index.project_info(
            selected_id, scope_offset=scope_offset, scope_limit=scope_limit
        )
        metadata_diagnostic = None
        if not info.get("ok"):
            if info.get("error") != "metadata_ignored":
                return info
            fallback = self._registered_project_name(selected_id)
            if not fallback.get("ok"):
                return fallback
            info = {
                "ok": True,
                "project_id": selected_id,
                "root_path": str(self.index.projects[selected_id].root),
                "metadata_status": "ignored",
                "metadata_hash": None,
                "display_name": fallback["display_name"],
                "summary": "",
                "entrypoints": [],
                "glossary": None,
                "defaults": {},
                "map_scopes": {},
                "source_scopes": {},
                "source_scope_origins": {},
                "map_revision": fallback.get("map_revision"),
                "read_only": True,
                "freshness_checked_this_call": False,
            }
            metadata_diagnostic = {
                "error": "metadata_ignored",
                "message": "项目元信息文件被当前项目忽略规则排除；已使用登记名称和空简介。",
            }

        modules = self._project_modules(
            selected_id, offset=module_offset, limit=module_limit
        )
        if not modules.get("ok"):
            return modules
        catalog = None
        if expand:
            catalog = self._semantic_catalog(
                selected_id,
                offset=catalog_offset,
                limit=catalog_limit,
                scope_offset=scope_offset,
                scope_limit=scope_limit,
                module_offset=module_offset,
                module_limit=module_limit,
            )
            if not catalog.get("ok"):
                return catalog
        module_page = dict(modules["page"])
        if module_page.get("next_offset") is not None:
            module_args = {
                    "project_id": selected_id,
                    "module_offset": module_page["next_offset"],
                    "module_limit": module_page["limit"],
                    "expand": expand,
                    **({
                        "scope_offset": scope_offset,
                        "scope_limit": scope_limit,
                        "catalog_offset": catalog_offset,
                        "catalog_limit": catalog_limit,
                    } if expand else {}),
            }
            module_page.update(
                continue_with="graph_project",
                continuation_arguments=module_args,
                continuation={"tool": "graph_project", "arguments": module_args},
            )

        response: dict[str, Any] = {
            "ok": True,
            "project_id": selected_id,
            "identity": {
                "project_id": selected_id,
                "display_name": info.get("display_name"),
                "root_path": info.get("root_path"),
                "workspace_path": resolution.get("workspace_path") if resolution else None,
                "match_type": resolution.get("match_type") if resolution else None,
                "selection_is_persistent": False,
            },
            "summary": info.get("summary", ""),
            "metadata_status": info.get("metadata_status"),
            "metadata_diagnostic": metadata_diagnostic,
            "entrypoints": info.get("entrypoints", []),
            "glossary": info.get("glossary"),
            "defaults": info.get("defaults", {}),
            "modules": modules["modules"],
            "module_page": module_page,
            "effective_scope": {
                "project_id": selected_id,
                "root_path": info.get("root_path"),
                "module_relation": "Project contains direct Module nodes",
                "module_offset": module_offset,
                "module_limit": modules["page"]["limit"],
            },
            "source": {
                "project_identity": "registered_project",
                "project_description": (
                    "project_metadata" if info.get("metadata_status") == "configured"
                    else "registered_name_and_empty_summary_fallback"
                    if metadata_diagnostic else "project_metadata_or_registered_name"
                ),
                "modules": "saved_graph",
                "freshness_checked_this_call": False,
                "read_only": True,
            },
        }
        if expand:
            scope_page = {
                "offset": info.get("scope_offset", scope_offset),
                "limit": info.get("scope_limit", scope_limit),
                "total": info.get("scope_total", 0),
                "next_offset": info.get("next_scope_offset"),
                "complete": info.get("complete", True),
                "truncated": info.get("truncated", False),
                "stop_reason": info.get("stop_reason"),
            }
            if scope_page["next_offset"] is not None:
                scope_args = {
                        "project_id": selected_id,
                        "expand": True,
                        "scope_offset": scope_page["next_offset"],
                        "scope_limit": scope_page["limit"],
                        "module_offset": module_offset,
                        "module_limit": module_limit,
                        "catalog_offset": catalog_offset,
                        "catalog_limit": catalog_limit,
                }
                scope_page.update(
                    continue_with="graph_project",
                    continuation_arguments=scope_args,
                    continuation={"tool": "graph_project", "arguments": scope_args},
                )
            response["scope_definitions"] = {
                "map_scopes": info.get("map_scopes", {}),
                "source_scopes": info.get("source_scopes", {}),
                "source_scope_origins": info.get("source_scope_origins", {}),
                "page": scope_page,
            }
            response["semantic_catalog"] = catalog
        else:
            total_scopes = info.get("scope_total", 0)
            response["scope_definitions"] = {
                "expanded": False,
                "total": total_scopes,
                "complete": total_scopes == 0,
                "next_offset": 0 if total_scopes else None,
                "source": "project_metadata",
                "available_expansion": {
                    "tool": "graph_project",
                    "arguments": {"project_id": selected_id, "expand": True},
                },
            }
        if metadata_diagnostic:
            response["diagnostics"] = [metadata_diagnostic]

        suggestions: list[dict[str, Any]] = []
        from project_preview.map_ids import project_node_id

        self._append_suggestion(
            suggestions,
            "展开项目结构",
            "graph_inspect",
            {"project_id": selected_id, "node_id": project_node_id(selected_id), "view": "structure"},
        )
        for module in modules["modules"][:3]:
            self._append_suggestion(
                suggestions,
                "查看模块结构",
                "graph_inspect",
                {"project_id": selected_id, "node_id": module["id"], "view": "card"},
            )
        if suggestions:
            response["next"] = suggestions[:3]
        return response

    def search(
        self,
        project_id: str,
        query: str | list[str],
        *,
        target: str = "graph",
        limit: int | None = None,
        offset: int = 0,
        directory: str = "",
        include: list[str] | None = None,
        exclude: list[str] | None = None,
        case_sensitive: bool | None = None,
        node_types: list[str] | None = None,
        lifecycles: list[str] | None = None,
        context_lines: int = 0,
        scope_name: str | None = None,
    ) -> dict[str, Any]:
        """Search one explicitly selected domain: graph, path, source, or terms.

        ``query`` accepts one string or a union list of at most 8 literal terms;
        the union is computed by the shared retrieval implementations.
        """
        if target == "map":
            target = "graph"
        if target == "terms":
            if directory or context_lines or any(value is not None for value in
                    (include, exclude, case_sensitive, node_types, lifecycles, scope_name)):
                return self._error("invalid_input", "terms 只接受 query、limit 和 offset。", project_id=project_id, request_executed=False)
            from project_preview.terminology import search_terms

            return search_terms(self.index, project_id, query, limit=limit, offset=offset)
        if target not in {"graph", "path", "source"}:
            return self._error("invalid_input", "target 必须是 graph、path、source 或 terms。", project_id=project_id, request_executed=False)
        if project_id not in self.index.projects:
            return self._error("unknown_project", f"未配置 project_id：{project_id}", project_id=project_id, request_executed=False)
        from project_preview.content_query import normalize_query_terms

        try:
            terms = normalize_query_terms(query, max_chars=256 if target == "graph" else 512)
        except ValueError as exc:
            return self._error("invalid_input", str(exc), project_id=project_id, request_executed=False)

        if target == "graph":
            if directory or include is not None or exclude is not None or scope_name is not None or context_lines != 0:
                return self._error(
                    "invalid_input",
                    "graph 查询只接受图字段；directory/include/exclude/scope_name/context_lines 属于源码范围。",
                    project_id=project_id,
                    request_executed=False,
                )
            if offset < 0:
                return self._error("invalid_input", "offset 必须是非负整数。", project_id=project_id, request_executed=False)
            # Keep lookup semantics: exact names and aliases rank before literal
            # substring candidates.  Do not silently change to search_map if
            # metadata or lookup validation fails.
            result = self.index.lookup(
                project_id,
                terms,
                limit=limit,
                offset=offset,
                case_sensitive=case_sensitive,
                node_types=node_types,
                lifecycles=lifecycles,
            )
            if not result.get("ok"):
                return result
            response = {
                **result,
                "target": "graph",
                "effective_scope": result.get("effective_query"),
                "scope_result": self._scope_result(result, ["path", "source"]),
                "unqueried_domains": ["path", "source"],
                "source": {
                    "domain": "saved_graph",
                    "fields": ["name", "aliases", "summary"],
                    "freshness_checked_this_call": False,
                    "read_only": True,
                },
                "selection": {
                    "kind": "candidates_only",
                    "exact_term_count": result.get("exact_term_count"),
                    "ambiguous": result.get("ambiguous"),
                    "selected_node_id": None,
                    "note": "搜索返回候选；不会自动展开节点或查询源码。",
                },
            }
            if isinstance(result.get("next_offset"), int):
                effective = result.get("effective_query", {})
                continuation_args = {
                    "project_id": project_id,
                    "query": terms,
                    "target": "graph",
                    "offset": result["next_offset"],
                    "limit": effective.get("limit", result.get("limit", limit)),
                    "case_sensitive": effective.get("case_sensitive", case_sensitive),
                }
                for key in ("node_types", "lifecycles"):
                    value = effective.get(key)
                    if value is not None:
                        continuation_args[key] = value
                response["continuation"] = {"tool": "graph_search", "arguments": continuation_args}
                guidance = response.get("read_guidance")
                if isinstance(guidance, dict):
                    guidance = dict(guidance)
                    guidance["continuation_arguments"] = continuation_args
                    guidance["continuation_tool"] = "graph_search"
                    response["read_guidance"] = guidance
            suggestions: list[dict[str, Any]] = []
            for entry in result.get("results", [])[:3]:
                node_id = entry.get("id")
                if isinstance(node_id, str):
                    self._append_suggestion(
                        suggestions,
                        f"检查{entry.get('name') or '候选节点'}",
                        "graph_inspect",
                        {"project_id": project_id, "node_id": node_id, "view": "card"},
                    )
            if not result.get("results") and result.get("total") == 0 and result.get("complete") is True:
                self._append_suggestion(
                    suggestions,
                    "按路径查找可能的文件",
                    "graph_search",
                    {"project_id": project_id, "query": terms, "target": "path"},
                )
                source_args: dict[str, Any] = {
                    "project_id": project_id,
                    "query": terms,
                    "target": "source",
                }
                if directory:
                    source_args["directory"] = directory
                self._append_suggestion(
                    suggestions,
                    "在源码中查找字面文本",
                    "graph_search",
                    source_args,
                )
            for entry in result.get("results", [])[:3]:
                path = entry.get("path")
                if not isinstance(path, str):
                    continue
                line_number = entry.get("line_number")
                start_at = max(1, line_number - 10) if type(line_number) is int else 1
                self._append_suggestion(
                    suggestions,
                    f"读取 {path}",
                    "graph_read",
                    {
                        "project_id": project_id,
                        "path": path,
                        "kind": "file",
                        "start_line": start_at,
                        "line_count": 30,
                    },
                )
            if suggestions:
                response["next"] = suggestions[:3]
            return response

        if node_types is not None or lifecycles is not None:
            return self._error(
                "invalid_input", "node_types 和 lifecycles 仅适用于 graph 搜索。",
                project_id=project_id, request_executed=False,
            )
        if offset != 0:
            return self._error("invalid_input", "offset 仅适用于 graph 搜索。", project_id=project_id, request_executed=False)
        if target == "path" and (include is not None or exclude is not None or scope_name is not None):
            return self._error("invalid_input", "include/exclude/scope_name 仅适用于 source 搜索。", project_id=project_id, request_executed=False)
        if target == "path" and context_lines != 0:
            return self._error(
                "invalid_input", "context_lines 仅适用于 source 搜索。",
                project_id=project_id, request_executed=False,
            )

        effective_directory = directory
        effective_include = include
        effective_exclude = exclude
        scope_origin = None
        if scope_name is not None:
            if directory or include is not None or exclude is not None:
                return self._error(
                    "invalid_input", "scope_name 不能与 directory/include/exclude 同传。",
                    project_id=project_id, request_executed=False,
                )
            from project_preview.project_metadata import source_scope

            resolved_scope = source_scope(self.index, project_id, scope_name)
            if not resolved_scope.get("ok"):
                return resolved_scope
            profile = resolved_scope["profile"]
            effective_directory = profile["directory"]
            effective_include = profile["include"]
            effective_exclude = profile["exclude"]
            scope_origin = resolved_scope.get("origin")

        project = self.index.projects[project_id]
        result = project.search(
            mode=target,
            query=terms,
            directory=effective_directory,
            limit=20 if limit is None else limit,
            context_lines=context_lines if target == "source" else 0,
            case_sensitive=True if case_sensitive is None else case_sensitive,
            include=effective_include,
            exclude=effective_exclude,
        )
        if not result.get("ok"):
            return {**result, "project_id": project_id, "target": target}
        effective_query = result.get("effective_query")
        response = {
            **result,
            "project_id": project_id,
            "target": target,
            "scope_result": self._scope_result(
                result,
                [domain for domain in ("graph", "path", "source") if domain != target],
            ),
            "unqueried_domains": [domain for domain in ("graph", "path", "source") if domain != target],
            "effective_scope": effective_query or {
                "mode": target,
                "directory": result.get("directory", effective_directory or "."),
                "scope_name": scope_name,
                "include": effective_include,
                "exclude": effective_exclude,
            },
            "source": {
                "domain": "current_disk",
                "scope_name": scope_name,
                "scope_origin": scope_origin,
                "freshness_checked_this_call": False,
                "read_only": True,
            },
        }
        if result.get("outcome") == "no_results" and result.get("complete") is True:
            suggestions: list[dict[str, Any]] = []
            if target == "path":
                self._append_suggestion(
                    suggestions,
                    "在当前目录查源码字面文本",
                    "graph_search",
                    {
                        "project_id": project_id,
                        "query": terms,
                        "target": "source",
                        "directory": effective_directory,
                    },
                )
            else:
                self._append_suggestion(
                    suggestions,
                    "检查图中是否有对应概念",
                    "graph_search",
                    {"project_id": project_id, "query": terms, "target": "graph"},
                )
            if suggestions:
                response["next"] = suggestions[:3]
        else:
            suggestions = []
            for entry in result.get("results", [])[:3]:
                path = entry.get("path")
                if not isinstance(path, str):
                    continue
                line_number = entry.get("line_number")
                start_at = max(1, line_number - 10) if type(line_number) is int else 1
                self._append_suggestion(
                    suggestions,
                    f"读取 {path}",
                    "graph_read",
                    {
                        "project_id": project_id,
                        "path": path,
                        "kind": "file",
                        "start_line": start_at,
                        "line_count": 30,
                    },
                )
            if suggestions:
                response["next"] = suggestions[:3]
        return response

    def inspect(
        self,
        project_id: str,
        node_id: str,
        *,
        view: str = "card",
        relations: list[str] | None = None,
        direction: str | None = None,
        max_depth: int | None = None,
        node_limit: int | None = None,
        edge_limit: int | None = None,
        cursor: str | None = None,
        evidence_offset: int = 0,
        evidence_limit: int = 10,
        evidence_owner: str = "node",
        edge_id: str | None = None,
        limit: int = DEFAULT_KEY_NEIGHBOR_LIMIT,
    ) -> dict[str, Any]:
        """Inspect one stable graph node by card, direct views, or bounded traverse."""
        views = {"card", "structure", "dependencies", "files", "relations", "traverse", "evidence"}
        if view not in views:
            return self._error("invalid_view", "view 必须是 card/structure/dependencies/files/relations/traverse/evidence。", project_id=project_id, node_id=node_id, request_executed=False)
        if project_id not in self.index.projects:
            return self._error("unknown_project", f"未配置 project_id：{project_id}", project_id=project_id, node_id=node_id, request_executed=False)
        if type(limit) is not int or not 1 <= limit <= MAX_KEY_NEIGHBOR_LIMIT:
            return self._error("invalid_input", "limit 必须是 1–20 的整数。", project_id=project_id, node_id=node_id, request_executed=False)
        if view != "card" and limit != DEFAULT_KEY_NEIGHBOR_LIMIT:
            return self._error("invalid_input", "limit 只适用于 card 视图。", project_id=project_id, node_id=node_id, request_executed=False)
        if type(evidence_offset) is not int or evidence_offset < 0:
            return self._error("invalid_input", "evidence_offset 必须是非负整数。", project_id=project_id, node_id=node_id, request_executed=False)
        if type(evidence_limit) is not int or evidence_limit < 1:
            return self._error("invalid_input", "evidence_limit 必须是正整数。", project_id=project_id, node_id=node_id, request_executed=False)
        if evidence_owner not in {"node", "edge"}:
            return self._error("invalid_input", "evidence_owner 必须是 node 或 edge。", project_id=project_id, node_id=node_id, request_executed=False)
        if edge_id is not None and (not isinstance(edge_id, str) or not 1 <= len(edge_id) <= 160 or "\x00" in edge_id):
            return self._error("invalid_input", "edge_id 必须为 1–160 字符的当前项目边 ID。", project_id=project_id, node_id=node_id, request_executed=False)
        if view != "evidence" and (edge_id is not None or evidence_owner != "node"):
            return self._error("invalid_input", "edge_id/evidence_owner 仅适用于 evidence 视图。", project_id=project_id, node_id=node_id, request_executed=False)

        if view == "card":
            if cursor is not None or relations is not None or direction is not None or max_depth is not None or node_limit is not None or edge_limit is not None:
                return self._error("invalid_input", "card 不接受 traversal 参数；请选择 structure/dependencies/relations/traverse 视图。", project_id=project_id, node_id=node_id, request_executed=False)
            context = self.index.context(
                project_id,
                node_id,
                neighbor_limit=0,
                evidence_offset=0,
                evidence_limit=1,
                check_freshness=False,
            )
            if not context.get("ok"):
                return context
            try:
                selection = self._key_neighbors(project_id, node_id, limit=limit)
            except (sqlite3.Error, ValueError, TypeError) as exc:
                return self._error("map_store_error", str(exc), project_id=project_id, node_id=node_id)
            node_evidence_page = context.get("evidence_page", {})
            structure_context = context.get("structure", {})
            selected_parents = [item for item in selection["neighbors"] if item["relation"] == "contains" and item["direction"] == "incoming"]
            selected_children = [item for item in selection["neighbors"] if item["relation"] == "contains" and item["direction"] == "outgoing"]
            parent_source = context.get("completeness", {}).get("parents", {})
            child_source = context.get("completeness", {}).get("children", {})
            parent_complete = len(selected_parents) >= parent_source.get("total", 0)
            child_complete = len(selected_children) >= child_source.get("total", 0)
            ancestors = structure_context.get("ancestors", [])[:3]
            ancestor_source = context.get("completeness", {}).get("ancestors", {})
            response = {
                "ok": True,
                "project_id": project_id,
                "node_id": node_id,
                "view": "card",
                "node": context.get("node"),
                "owning_structure": {
                    "parents": selected_parents,
                    "ancestors": ancestors,
                    "completeness": {
                        "parents": {
                            "complete": parent_complete,
                            "total": parent_source.get("total", 0),
                            "returned": len(selected_parents),
                            "reason": None if parent_complete else "key_neighbor_selection",
                            "available_in": "graph_inspect view=structure or traverse",
                        },
                        "ancestors": {
                            **ancestor_source,
                            "returned": len(ancestors),
                            "complete": ancestor_source.get("complete", False) and len(ancestors) == len(structure_context.get("ancestors", [])),
                            "reason": ancestor_source.get("reason") if len(ancestors) == len(structure_context.get("ancestors", [])) else "card_display_limit",
                        },
                    },
                },
                "key_neighbors": selection["neighbors"],
                "selection": selection["selection"],
                "relation_groups": selection["groups"],
                "evidence_summary": {
                    "owner_type": "node",
                    "total": node_evidence_page.get("total", 0),
                    "returned": 0,
                    "complete": node_evidence_page.get("total", 0) == 0,
                    "next_offset": 0 if node_evidence_page.get("total", 0) else None,
                    "available_in": "graph_inspect view=evidence",
                    "freshness_source": "last_saved_observation_only",
                },
                "freshness_checked_this_call": False,
                "effective_scope": {
                    "kind": "direct_saved_graph_neighbors",
                    "candidate_limit_per_relation_direction": KEY_NEIGHBOR_CANDIDATES_PER_GROUP,
                    "display_limit": limit,
                },
                "source": {
                    "node_and_relations": "saved_graph",
                    "freshness_checked_this_call": False,
                    "read_only": True,
                },
            }
            suggestions = self._card_next(project_id, node_id, response)
            if suggestions:
                response["next"] = suggestions
            return response

        if view == "structure":
            if cursor is not None or relations is not None or direction is not None or max_depth is not None or node_limit is not None or edge_limit is not None:
                return self._error("invalid_input", "structure 不接受 traversal 参数；请选择 traverse 视图。", project_id=project_id, node_id=node_id, request_executed=False)
            context = self.index.context(
                project_id,
                node_id,
                neighbor_limit=MAX_STRUCTURE_LIMIT,
                evidence_offset=0,
                evidence_limit=1,
                check_freshness=False,
            )
            if not context.get("ok"):
                return context
            completeness = {
                key: context.get("completeness", {}).get(key, {})
                for key in ("parents", "children", "ancestors")
            }
            for section, direction_value in (("parents", "incoming"), ("children", "outgoing"), ("ancestors", "incoming")):
                state = completeness.get(section, {})
                if state.get("complete") is True:
                    continue
                state["continue_with"] = "graph_inspect"
                state["continuation_arguments"] = {
                    "project_id": project_id,
                    "node_id": node_id,
                    "view": "traverse",
                    "relations": ["contains"],
                    "direction": direction_value,
                    "max_depth": 8 if section == "ancestors" else 1,
                }
            response = {
                "ok": True,
                "project_id": project_id,
                "node_id": node_id,
                "view": "structure",
                "node": context.get("node"),
                "structure": context.get("structure", {}),
                "completeness": completeness,
                "effective_scope": {
                    "relation": "contains",
                    "direct_limit": MAX_STRUCTURE_LIMIT,
                    "ancestor_depth_limit": 8,
                    "freshness_checked_this_call": False,
                },
                "source": {"domain": "saved_graph", "read_only": True, "freshness_checked_this_call": False},
            }
            suggestions = self._structure_next(project_id, node_id, completeness)
            if suggestions:
                response["next"] = suggestions
            return response

        if view == "evidence":
            bounded_evidence_limit = min(evidence_limit, 20)
            if cursor is not None or relations is not None or direction is not None or max_depth is not None or node_limit is not None or edge_limit is not None:
                return self._error("invalid_input", "evidence 不接受 traversal 参数。", project_id=project_id, node_id=node_id, request_executed=False)
            if evidence_owner == "edge":
                if edge_id is None:
                    return self._error("invalid_input", "evidence_owner=edge 时必须提供 edge_id。", project_id=project_id, node_id=node_id, request_executed=False)
                edge_result = self._edge_evidence(
                    project_id, node_id, edge_id,
                    offset=evidence_offset, limit=bounded_evidence_limit,
                )
                if not edge_result.get("ok"):
                    return edge_result
                response = {
                    **edge_result,
                    "view": "evidence",
                    "evidence_owner": "edge",
                    "effective_scope": {
                        "edge_id": edge_id,
                        "evidence_offset": evidence_offset,
                        "evidence_limit": bounded_evidence_limit,
                    },
                    "source": {
                        "domain": "saved_graph_edge_evidence",
                        "freshness": "last_saved_observation_only",
                        "freshness_checked_this_call": False,
                        "read_only": True,
                    },
                }
                page = response.get("evidence_page", {})
                response["edge_evidence_page"] = page
                next_offset = page.get("next_offset")
                if isinstance(next_offset, int):
                    args = {
                        "project_id": project_id,
                        "node_id": node_id,
                        "view": "evidence",
                        "edge_id": edge_id,
                        "evidence_owner": "edge",
                        "evidence_offset": next_offset,
                        "evidence_limit": bounded_evidence_limit,
                    }
                    response["continuation"] = {"tool": "graph_inspect", "arguments": args}
                return response
            if edge_id is not None:
                return self._error("invalid_input", "evidence_owner=node 时不能提供 edge_id。", project_id=project_id, node_id=node_id, request_executed=False)
            context = self.index.context(
                project_id,
                node_id,
                neighbor_limit=0,
                evidence_offset=evidence_offset,
                evidence_limit=bounded_evidence_limit,
                check_freshness=False,
            )
            if not context.get("ok"):
                return context
            node_page = context.get("evidence_page", {})
            response = {
                "ok": True,
                "project_id": project_id,
                "node_id": node_id,
                "view": "evidence",
                "evidence_owner": "node",
                "node": context.get("node"),
                "node_evidence": context.get("evidence", []),
                "node_evidence_page": node_page,
                "node_freshness": context.get("node_freshness"),
                "freshness_check": context.get("freshness_check"),
                "completeness": {
                    "node_evidence": context.get("completeness", {}).get("node_evidence", {}),
                },
                "effective_scope": {
                    "evidence_offset": evidence_offset,
                    "evidence_limit": bounded_evidence_limit,
                },
                "source": {
                    "node_evidence": "saved_graph_evidence",
                    "freshness": "last_saved_observation_only",
                    "freshness_checked_this_call": False,
                    "read_only": True,
                },
            }
            next_offset = node_page.get("next_offset")
            if isinstance(next_offset, int):
                args = {
                    "project_id": project_id,
                    "node_id": node_id,
                    "view": "evidence",
                    "evidence_owner": "node",
                    "evidence_offset": next_offset,
                    "evidence_limit": bounded_evidence_limit,
                }
                response["continuation"] = {"tool": "graph_inspect", "arguments": args}
            return response

        if view == "files":
            if relations is not None and relations != ["maps_to"]:
                return self._error("invalid_input", "files 视图只接受 relations=[maps_to]。", project_id=project_id, node_id=node_id, request_executed=False)
            if max_depth is not None and max_depth != 1:
                return self._error("invalid_input", "files 视图仅支持 max_depth=1。", project_id=project_id, node_id=node_id, request_executed=False)
            response = self._traverse_view(
                project_id,
                node_id,
                view=view,
                relations_arg=relations,
                direction=direction,
                max_depth=max_depth,
                node_limit=node_limit,
                edge_limit=edge_limit,
                cursor=cursor,
                default_relations=["maps_to"],
                default_depth=1,
            )
            if not response.get("ok"):
                return response
            file_ids = {
                edge.get("target_id") if edge.get("source_id") == node_id else edge.get("source_id")
                for edge in response.get("edges", [])
                if edge.get("relation") == "maps_to"
            }
            response["view"] = "files"
            response["mapped_files"] = [
                item for item in response.get("nodes", [])
                if item.get("node_id") in file_ids and item.get("type") == "File"
            ]
            response["effective_scope"] = response.get("effective_query", {
                "start_node_id": node_id,
                "relations": ["maps_to"],
                "direction": direction or "both",
                "max_depth": 1,
            })
            response["source"] = {"domain": "saved_graph_maps_to", "read_only": True, "freshness_checked_this_call": False}
            suggestions: list[dict[str, Any]] = []
            for file_node in response["mapped_files"][:2]:
                if isinstance(file_node.get("path"), str):
                    self._append_suggestion(
                        suggestions,
                        f"读取 {file_node.get('path')}",
                        "graph_read",
                        {"project_id": project_id, "path": file_node["path"], "kind": "file"},
                    )
            continuation = self._traverse_continuation(project_id, node_id, view, response)
            if continuation:
                response["continuation"] = continuation
            if suggestions:
                response["next"] = suggestions[:3]
            return response

        if view == "dependencies":
            if relations is not None and relations != ["depends_on"]:
                return self._error("invalid_input", "dependencies 视图只接受 relations=[depends_on]。", project_id=project_id, node_id=node_id, request_executed=False)
            if max_depth is not None and max_depth != 1:
                return self._error("invalid_input", "dependencies 视图仅支持 max_depth=1。", project_id=project_id, node_id=node_id, request_executed=False)
            return self._traverse_view(
                project_id,
                node_id,
                view=view,
                relations_arg=relations,
                direction=direction,
                max_depth=max_depth,
                node_limit=node_limit,
                edge_limit=edge_limit,
                cursor=cursor,
                default_relations=["depends_on"],
                default_depth=1,
            )

        if view == "relations" and max_depth is not None and max_depth != 1:
            return self._error("invalid_input", "relations 视图仅支持 max_depth=1。", project_id=project_id, node_id=node_id, request_executed=False)
        default_relations = list(RELATIONS) if view == "relations" else None
        default_depth = 1 if view == "relations" else 2
        return self._traverse_view(
            project_id,
            node_id,
            view=view,
            relations_arg=relations,
            direction=direction,
            max_depth=max_depth,
            node_limit=node_limit,
            edge_limit=edge_limit,
            cursor=cursor,
            default_relations=default_relations,
            default_depth=default_depth,
        )

    def read(
        self,
        project_id: str,
        *,
        path: str | None = None,
        kind: str = "file",
        requests: list[dict[str, Any]] | None = None,
        offset: int = 0,
        directory: str = "",
        start_line: int = 1,
        line_count: int = 80,
        limit: int = 100,
        include_directories: bool = False,
    ) -> dict[str, Any]:
        """Read a bounded disk file, batch, live directory, or saved manifest page."""
        aliases = {"browse": "directory", "list": "manifest", "files": "manifest"}
        kind = aliases.get(kind, kind)
        if kind not in {"file", "batch", "directory", "manifest"}:
            return self._error("invalid_input", "kind 必须是 file、batch、directory 或 manifest。", project_id=project_id, request_executed=False)
        if project_id not in self.index.projects:
            return self._error("unknown_project", f"未配置 project_id：{project_id}", project_id=project_id, request_executed=False)

        if kind == "file":
            if not isinstance(path, str) or not path:
                return self._error("invalid_input", "kind=file 时必须提供 path。", project_id=project_id, request_executed=False)
            result = self.index.preview(
                project_id, path, start_line=start_line, line_count=line_count
            )
            if not result.get("ok"):
                return result
            index_status = self._file_index_status(project_id, result.get("path", path))
            response = {
                **result,
                "kind": "file",
                "effective_scope": {
                    "path": result.get("path", path),
                    "start_line": start_line,
                    "requested_line_count": line_count,
                    "returned_line_count": len(result.get("lines", [])),
                    "complete": not bool(result.get("truncated")),
                    "truncated": bool(result.get("truncated")),
                    "stop_reason": result.get("reason"),
                    "next_start_line": result.get("next_start_line"),
                    "index_status": index_status,
                },
                "index_status": index_status,
                "source": {
                    "domain": "current_disk_snapshot",
                    "version_token_status": result.get("version_token_status"),
                    "index_status": index_status,
                    "read_only": True,
                    "manifest_refreshed": False,
                    "freshness_checked_this_call": False,
                },
            }
            next_start = result.get("next_start_line")
            if isinstance(next_start, int):
                response["continuation"] = {
                    "tool": "graph_read",
                    "arguments": {
                            "project_id": project_id,
                            "path": result.get("path", path),
                            "kind": "file",
                            "start_line": next_start,
                            "line_count": line_count,
                    },
                }
            return response

        if kind == "batch":
            if requests is None:
                return self._error("invalid_input", "kind=batch 时必须提供 requests。", project_id=project_id, request_executed=False)
            result = self.index.preview_many(project_id, requests, offset=offset)
            if not result.get("ok"):
                return result
            response = {
                **result,
                "kind": "batch",
                "effective_scope": {
                    "request_count": len(requests),
                    "offset": offset,
                    "next_offset": result.get("next_offset"),
                    "complete": result.get("complete"),
                    "truncated": result.get("truncated"),
                    "stop_reason": result.get("stop_reason"),
                },
                "source": {
                    "domain": "current_disk_snapshots",
                    "read_only": True,
                    "manifest_refreshed": False,
                    "freshness_checked_this_call": False,
                },
            }
            next_offset = result.get("next_offset")
            if isinstance(next_offset, int):
                response["continuation"] = {
                    "tool": "graph_read",
                    "arguments": {"project_id": project_id, "kind": "batch", "offset": next_offset},
                    "requires_original_arguments": ["requests"],
                    "note": "续读时请重传同一原始 requests 列表。",
                }
            item_continuations: list[dict[str, Any]] = []
            for item in result.get("results", []):
                next_line = item.get("next_start_line")
                request_index = item.get("request_index")
                if not isinstance(next_line, int) or type(request_index) is not int or not 0 <= request_index < len(requests):
                    continue
                request = requests[request_index]
                if not isinstance(request, dict) or not isinstance(request.get("path"), str):
                    continue
                item_continuations.append({
                    "label": f"继续读取 {request['path']}",
                    "tool": "graph_read",
                    "arguments": {
                        "project_id": project_id,
                        "kind": "file",
                        "path": request["path"],
                        "start_line": next_line,
                        "line_count": request.get("line_count", 80),
                    },
                })
            if item_continuations:
                response["item_continuations"] = item_continuations[:8]
            indexed_paths = [item.get("path") for item in response.get("results", []) if isinstance(item.get("path"), str)]
            if indexed_paths:
                statuses = self._file_index_status_many(project_id, indexed_paths)
                for item in response.get("results", []):
                    if isinstance(item.get("path"), str):
                        item["index_status"] = statuses.get(item["path"])
            return response

        if path is not None:
            return self._error("invalid_input", "目录或清单读取使用 directory 参数，不接受 path。", project_id=project_id, request_executed=False)
        if type(offset) is not int or offset < 0:
            return self._error("invalid_input", "offset 必须是非负整数。", project_id=project_id, request_executed=False)
        if type(include_directories) is not bool:
            return self._error("invalid_input", "include_directories 必须是布尔值。", project_id=project_id, request_executed=False)

        if kind == "directory":
            project = self.index.projects[project_id]
            result = project.browse(directory=directory, limit=limit, offset=offset)
            if not result.get("ok"):
                return {**result, "project_id": project_id, "kind": "directory"}
            pagination = result.get("pagination", {})
            response = {
                **result,
                "project_id": project_id,
                "kind": "directory",
                "effective_scope": {
                    "directory": result.get("directory", directory or "."),
                    "depth": "direct_children_only",
                    "offset": pagination.get("offset", offset),
                    "limit": pagination.get("limit", limit),
                    "next_offset": pagination.get("next_offset"),
                    "enumeration_limited": pagination.get("enumeration_limited", False),
                    "output_limited": pagination.get("output_limited", False),
                    "complete": result.get("complete"),
                    "truncated": result.get("truncated"),
                    "stop_reason": result.get("stop_reason"),
                },
                "source": {"domain": "current_disk", "read_only": True, "manifest_refreshed": False},
            }
            next_offset = pagination.get("next_offset")
            suggestions: list[dict[str, Any]] = []
            if isinstance(next_offset, int):
                response["continuation"] = {
                    "tool": "graph_read",
                    "arguments": {"project_id": project_id, "kind": "directory", "directory": result.get("directory", directory), "offset": next_offset, "limit": pagination.get("limit", limit)},
                }
            for entry in result.get("entries", [])[:2]:
                if entry.get("type") == "directory":
                    self._append_suggestion(
                        suggestions,
                        f"浏览目录 {entry.get('path')}",
                        "graph_read",
                        {"project_id": project_id, "kind": "directory", "directory": entry.get("path", "")},
                    )
            if suggestions:
                response["next"] = suggestions[:3]
            return response

        result = self.index.list_files(
            project_id,
            directory,
            include_directories=include_directories,
            limit=limit,
            offset=offset,
        )
        if not result.get("ok"):
            return {**result, "kind": "manifest"}
        response = {
            **result,
            "kind": "manifest",
            "effective_scope": {
                "directory": directory or ".",
                "source": "saved_file_manifest",
                "include_directories": include_directories,
                "offset": result.get("offset", offset),
                "limit": result.get("limit", limit),
                "next_offset": result.get("next_offset"),
                "complete": result.get("complete"),
                "truncated": result.get("truncated"),
                "stop_reason": result.get("stop_reason"),
            },
            "source": {"domain": "saved_file_manifest", "current_disk_checked": False, "read_only": True},
        }
        next_offset = result.get("next_offset")
        if isinstance(next_offset, int):
            response["continuation"] = {
                "tool": "graph_read",
                "arguments": {
                        "project_id": project_id,
                        "kind": "manifest",
                        "directory": directory,
                        "include_directories": include_directories,
                        "limit": result.get("limit", limit),
                        "offset": next_offset,
                },
            }
        return response

    def _project_modules(self, project_id: str, *, offset: int, limit: int) -> dict[str, Any]:
        try:
            with self.index.store._connection() as connection:
                root = connection.execute(
                    "SELECT node_id FROM map_nodes WHERE project_id=? AND type='Project' ORDER BY node_id LIMIT 1",
                    (project_id,),
                ).fetchone()
                if root is None:
                    return {
                        "ok": True,
                        "modules": [],
                        "page": {
                            "offset": offset, "limit": limit, "total": 0, "next_offset": None,
                            "complete": True, "truncated": False, "stop_reason": None,
                            "reason": "project_node_missing",
                        },
                    }
                params = (project_id, root["node_id"])
                total = connection.execute(
                    "SELECT COUNT(*) FROM map_edges e JOIN map_nodes n "
                    "ON n.project_id=e.project_id AND n.node_id=e.target_id "
                    "WHERE e.project_id=? AND e.source_id=? AND e.relation='contains' AND n.type='Module'",
                    params,
                ).fetchone()[0]
                rows = connection.execute(
                    "SELECT n.node_id AS id,n.type,n.name,n.summary,n.state,n.lifecycle "
                    "FROM map_edges e JOIN map_nodes n "
                    "ON n.project_id=e.project_id AND n.node_id=e.target_id "
                    "WHERE e.project_id=? AND e.source_id=? AND e.relation='contains' AND n.type='Module' "
                    "ORDER BY n.name_fold,n.name,n.node_id LIMIT ? OFFSET ?",
                    (*params, limit, offset),
                ).fetchall()
            next_offset = offset + len(rows) if offset + len(rows) < total else None
            return {
                "ok": True,
                "modules": [dict(row) for row in rows],
                "page": {
                    "offset": offset,
                    "limit": limit,
                    "total": total,
                    "next_offset": next_offset,
                    **page_status(next_offset is not None),
                },
            }
        except (sqlite3.Error, AttributeError) as exc:
            return self._error("map_store_error", str(exc), project_id=project_id)

    def _semantic_catalog(
        self,
        project_id: str,
        *,
        offset: int,
        limit: int,
        scope_offset: int,
        scope_limit: int,
        module_offset: int,
        module_limit: int,
    ) -> dict[str, Any]:
        """Page saved semantic nodes, retaining every lifecycle and uncontained node."""
        try:
            with self.index.store._connection() as connection:
                total = connection.execute(
                    "SELECT COUNT(*) FROM map_nodes WHERE project_id=? AND type IN ('Module','Concept')",
                    (project_id,),
                ).fetchone()[0]
                rows = connection.execute(
                    "SELECT n.node_id AS id,n.type,n.name,n.summary,n.state,n.lifecycle,"
                    "EXISTS(SELECT 1 FROM map_edges e WHERE e.project_id=n.project_id "
                    "AND e.relation='contains' AND e.target_id=n.node_id) AS has_contains_parent "
                    "FROM map_nodes n WHERE n.project_id=? AND n.type IN ('Module','Concept') "
                    "ORDER BY CASE n.lifecycle WHEN 'implemented' THEN 0 WHEN 'unspecified' THEN 1 "
                    "WHEN 'proposed' THEN 2 WHEN 'historical' THEN 3 ELSE 4 END,"
                    "n.type,n.name_fold,n.name,n.node_id LIMIT ? OFFSET ?",
                    (project_id, limit, offset),
                ).fetchall()
            next_offset = offset + len(rows) if offset + len(rows) < total else None
            page: dict[str, Any] = {
                "offset": offset,
                "limit": limit,
                "total": total,
                "next_offset": next_offset,
                **page_status(next_offset is not None),
                "includes_all_lifecycles": True,
                "includes_uncontained_nodes": True,
                "meaning": "已保存的 Module/Concept 节点目录；不表示完整关系图或文件扫描。",
            }
            if next_offset is not None:
                args = {
                    "project_id": project_id,
                    "expand": True,
                    "catalog_offset": next_offset,
                    "catalog_limit": limit,
                    "scope_offset": scope_offset,
                    "scope_limit": scope_limit,
                    "module_offset": module_offset,
                    "module_limit": module_limit,
                }
                page.update(
                    continue_with="graph_project",
                    continuation_arguments=args,
                    continuation={"tool": "graph_project", "arguments": args},
                )
            return {"ok": True, "nodes": [dict(row) for row in rows], "page": page}
        except (sqlite3.Error, AttributeError) as exc:
            return self._error("map_store_error", str(exc), project_id=project_id)

    def _registered_project_name(self, project_id: str) -> dict[str, Any]:
        project = self.index.projects.get(project_id)
        if project is None:
            return self._error("unknown_project", f"未配置 project_id：{project_id}", project_id=project_id)
        try:
            with self.index.store._connection() as connection:
                row = connection.execute(
                    "SELECT display_name,map_revision FROM projects WHERE project_id=?",
                    (project_id,),
                ).fetchone()
            if row is None:
                return self._error("unknown_project", f"未配置 project_id：{project_id}", project_id=project_id)
            return {
                "ok": True,
                "display_name": row["display_name"] or project.root.name or project_id,
                "map_revision": row["map_revision"],
            }
        except sqlite3.Error as exc:
            return self._error("map_store_error", str(exc), project_id=project_id)

    def _file_index_status(self, project_id: str, path: str) -> dict[str, Any]:
        result = self.index.resolve_paths(project_id, [path])
        if not result.get("ok"):
            return {
                "checked": False,
                "error": result.get("error", "index_status_unavailable"),
                "current_disk_read_succeeded": True,
                "manifest_refreshed": False,
            }
        entries = result.get("results", [])
        entry = entries[0] if entries else {}
        return {
            "checked": bool(entry),
            "path": entry.get("path", path),
            "indexed": entry.get("indexed") if entry.get("ok") else None,
            "node_id": entry.get("node_id") if entry.get("ok") else None,
            "refresh_required": entry.get("refresh_required") if entry.get("ok") else None,
            "error": entry.get("error"),
            "manifest_refreshed": False,
        }

    def _file_index_status_many(self, project_id: str, paths: list[str]) -> dict[str, dict[str, Any]]:
        # preview_many handles at most eight files per call; keep this secondary
        # manifest lookup similarly bounded and avoid a second scan of source.
        unique_paths = list(dict.fromkeys(paths))[:8]
        if not unique_paths:
            return {}
        result = self.index.resolve_paths(project_id, unique_paths)
        if not result.get("ok"):
            return {
                path: {
                    "checked": False,
                    "error": result.get("error", "index_status_unavailable"),
                    "manifest_refreshed": False,
                }
                for path in unique_paths
            }
        statuses: dict[str, dict[str, Any]] = {}
        for entry in result.get("results", []):
            path = entry.get("path") or entry.get("input_path")
            if not isinstance(path, str):
                continue
            statuses[path] = {
                "checked": True,
                "path": path,
                "indexed": entry.get("indexed") if entry.get("ok") else None,
                "node_id": entry.get("node_id") if entry.get("ok") else None,
                "refresh_required": entry.get("refresh_required") if entry.get("ok") else None,
                "error": entry.get("error"),
                "manifest_refreshed": False,
            }
        return statuses

    def _key_neighbors(self, project_id: str, node_id: str, *, limit: int) -> dict[str, Any]:
        groups: dict[tuple[str, str], dict[str, Any]] = {}
        candidates: list[tuple[int, int, dict[str, Any]]] = []
        with self.index.store._connection() as connection:
            for relation, direction in _KEY_GROUP_ORDER:
                if direction == "outgoing":
                    where = "e.project_id=? AND e.relation=? AND e.source_id=?"
                    params: tuple[Any, ...] = (project_id, relation, node_id)
                    peer_expr = "e.target_id"
                elif direction == "incoming":
                    where = "e.project_id=? AND e.relation=? AND e.target_id=?"
                    params = (project_id, relation, node_id)
                    peer_expr = "e.source_id"
                else:
                    where = "e.project_id=? AND e.relation=? AND (e.source_id=? OR e.target_id=?)"
                    params = (project_id, relation, node_id, node_id)
                    peer_expr = "CASE WHEN e.source_id=? THEN e.target_id ELSE e.source_id END"
                if direction == "undirected":
                    count_params: tuple[Any, ...] = params
                    row_params: tuple[Any, ...] = (node_id, *params, KEY_NEIGHBOR_CANDIDATES_PER_GROUP)
                else:
                    count_params = params
                    row_params = (*params, KEY_NEIGHBOR_CANDIDATES_PER_GROUP)
                total = connection.execute(
                    f"SELECT COUNT(*) FROM map_edges e WHERE {where}", count_params
                ).fetchone()[0]
                order_prefix = "CASE peer.type WHEN 'Module' THEN 0 WHEN 'Concept' THEN 1 WHEN 'File' THEN 2 ELSE 3 END,"
                if relation == "maps_to":
                    order_prefix = (
                        "CASE WHEN instr(e.roles_json, '\"implementation\"') > 0 THEN 0 "
                        "WHEN instr(e.roles_json, '\"documentation\"') > 0 THEN 1 "
                        "WHEN instr(e.roles_json, '\"test\"') > 0 THEN 2 ELSE 3 END,"
                        + order_prefix
                    )
                rows = connection.execute(
                    "SELECT e.edge_id,e.source_id,e.relation,e.target_id,e.roles_json,"
                    "(SELECT COUNT(*) FROM edge_evidence ee WHERE ee.project_id=e.project_id AND ee.edge_id=e.edge_id) AS evidence_total,"
                    f"peer.node_id AS peer_id,peer.type AS peer_type,peer.name AS peer_name,"
                    f"peer.summary AS peer_summary,peer.path AS peer_path,peer.state AS peer_state,"
                    f"peer.lifecycle AS peer_lifecycle FROM map_edges e JOIN map_nodes peer "
                    f"ON peer.project_id=e.project_id AND peer.node_id={peer_expr} "
                    f"WHERE {where} ORDER BY {order_prefix} peer.name_fold,peer.name,peer.node_id,e.source_id,e.target_id LIMIT ?",
                    row_params,
                ).fetchall()
                built: list[dict[str, Any]] = []
                for candidate_rank, row in enumerate(rows):
                    try:
                        roles = json.loads(row["roles_json"])
                    except (TypeError, json.JSONDecodeError):
                        roles = ["unspecified"] if relation == "maps_to" else []
                    if not isinstance(roles, list):
                        roles = ["unspecified"] if relation == "maps_to" else []
                    neighbor = {
                        "edge_id": row["edge_id"],
                        "relation": row["relation"],
                        "direction": direction,
                        "source_id": row["source_id"],
                        "target_id": row["target_id"],
                        "roles": roles,
                        "evidence_total": row["evidence_total"],
                        "evidence_owner": "edge",
                        **self.index.semantic_map._relation_metadata(relation),
                        "peer": {
                            "id": row["peer_id"],
                            "type": row["peer_type"],
                            "name": row["peer_name"],
                            "summary": row["peer_summary"],
                            "path": row["peer_path"],
                            "state": row["peer_state"],
                            "lifecycle": row["peer_lifecycle"],
                        },
                        "selection_reason": (
                            f"代表 {relation} {direction} 关系组中的第 {candidate_rank + 1} 个稳定排序候选"
                        ),
                    }
                    built.append(neighbor)
                    candidates.append((_GROUP_RANK[(relation, direction)], candidate_rank, neighbor))
                groups[(relation, direction)] = {
                    "relation": relation,
                    "direction": direction,
                    "total": total,
                    "candidate_count": len(rows),
                    "unseen_count": max(0, total - len(rows)),
                    "selected_count": 0,
                    "unselected_count": total,
                    "complete": total == 0,
                    "selection_method": "bounded_group_query",
                }

        candidates.sort(key=lambda item: (item[0], item[1], item[2]["peer"]["name"].casefold(), item[2]["peer"]["id"]))
        selected = [item[2] for item in candidates[:limit]]
        for group in groups.values():
            selected_count = sum(
                1 for item in selected
                if item["relation"] == group["relation"] and item["direction"] == group["direction"]
            )
            group["selected_count"] = selected_count
            group["unselected_count"] = max(0, group["total"] - selected_count)
            group["complete"] = selected_count == group["total"]
        total_neighbors = sum(group["total"] for group in groups.values())
        returned = len(selected)
        return {
            "neighbors": selected,
            "groups": [groups[key] for key in _KEY_GROUP_ORDER],
            "selection": {
                "kind": "deterministic_relation_direction_sample",
                "total_direct_edges": total_neighbors,
                "candidate_count": len(candidates),
                "returned": returned,
                "unselected_count": max(0, total_neighbors - returned),
                "unseen_candidate_count": sum(group["unseen_count"] for group in groups.values()),
                "complete": returned == total_neighbors,
                "limit": limit,
                "candidate_limit_per_relation_direction": KEY_NEIGHBOR_CANDIDATES_PER_GROUP,
                "ordering": [f"{relation}:{direction}" for relation, direction in _KEY_GROUP_ORDER],
                "remaining_access": "graph_inspect view=relations or traverse",
            },
        }

    def _edge_evidence(
        self,
        project_id: str,
        node_id: str,
        edge_id: str,
        *,
        offset: int,
        limit: int,
    ) -> dict[str, Any]:
        """Read a page for one edge owner after verifying it touches the anchor node."""
        try:
            with self.index.store._connection() as connection:
                edge = connection.execute(
                    "SELECT edge_id,source_id,relation,target_id,roles_json FROM map_edges "
                    "WHERE project_id=? AND edge_id=? AND (source_id=? OR target_id=?)",
                    (project_id, edge_id, node_id, node_id),
                ).fetchone()
                if edge is None:
                    return self._error(
                        "edge_not_found", "当前项目中未找到与 node_id 相连的 edge_id。",
                        project_id=project_id, node_id=node_id, edge_id=edge_id,
                        request_executed=False,
                    )
                total = connection.execute(
                    "SELECT COUNT(*) FROM edge_evidence WHERE project_id=? AND edge_id=?",
                    (project_id, edge_id),
                ).fetchone()[0]
                rows = connection.execute(
                    "SELECT file_path AS path,version_token,created_at FROM edge_evidence "
                    "WHERE project_id=? AND edge_id=? ORDER BY file_path LIMIT ? OFFSET ?",
                    (project_id, edge_id, limit, offset),
                ).fetchall()
                source = connection.execute(
                    "SELECT node_id,type,name,summary,path,lifecycle FROM map_nodes WHERE project_id=? AND node_id=?",
                    (project_id, edge["source_id"]),
                ).fetchone()
                target = connection.execute(
                    "SELECT node_id,type,name,summary,path,lifecycle FROM map_nodes WHERE project_id=? AND node_id=?",
                    (project_id, edge["target_id"]),
                ).fetchone()
            next_offset = offset + len(rows) if offset + len(rows) < total else None
            try:
                roles = json.loads(edge["roles_json"])
            except (TypeError, json.JSONDecodeError):
                roles = ["unspecified"] if edge["relation"] == "maps_to" else []
            if not isinstance(roles, list):
                roles = ["unspecified"] if edge["relation"] == "maps_to" else []
            direction = (
                "undirected" if edge["relation"] == "related_to"
                else "outgoing" if edge["source_id"] == node_id else "incoming"
            )
            evidence_page = {
                "offset": offset,
                "limit": limit,
                "total": total,
                "next_offset": next_offset,
                **page_status(next_offset is not None),
            }
            return {
                "ok": True,
                "project_id": project_id,
                "node_id": node_id,
                "edge_id": edge_id,
                "edge": {
                    "edge_id": edge_id,
                    "source_id": edge["source_id"],
                    "relation": edge["relation"],
                    "target_id": edge["target_id"],
                    "direction_from_node": direction,
                    "roles": roles,
                    **self.index.semantic_map._relation_metadata(edge["relation"]),
                },
                "endpoints": {
                    "source": dict(source) if source else None,
                    "target": dict(target) if target else None,
                },
                "edge_evidence": [dict(row) for row in rows],
                "evidence_page": evidence_page,
                "edge_evidence_page": evidence_page,
                "completeness": {"edge_evidence": evidence_page},
            }
        except (sqlite3.Error, TypeError, ValueError) as exc:
            return self._error("map_store_error", str(exc), project_id=project_id, node_id=node_id)

    def _traverse_view(
        self,
        project_id: str,
        node_id: str,
        *,
        view: str,
        relations_arg: list[str] | None,
        direction: str | None,
        max_depth: int | None,
        node_limit: int | None,
        edge_limit: int | None,
        cursor: str | None,
        default_relations: list[str] | None,
        default_depth: int,
    ) -> dict[str, Any]:
        if cursor is None:
            effective_relations = relations_arg if relations_arg is not None else default_relations
            effective_direction = direction or "both"
            effective_depth = default_depth if max_depth is None else max_depth
            effective_nodes = 20 if node_limit is None else node_limit
            effective_edges = 20 if edge_limit is None else edge_limit
        else:
            # Signed cursors contain their effective scope.  Omitted arguments
            # let the index restore that scope; explicit conflicts are rejected
            # by the underlying traversal implementation.
            effective_relations = relations_arg
            effective_direction = direction
            effective_depth = max_depth
            effective_nodes = node_limit
            effective_edges = edge_limit
        result = self.index.traverse(
            project_id,
            node_id,
            relations=effective_relations,
            direction=effective_direction,
            max_depth=effective_depth,
            node_limit=effective_nodes,
            edge_limit=effective_edges,
            cursor=cursor,
        )
        if not result.get("ok"):
            return result
        response = {
            **result,
            "view": view,
            "node_id": node_id,
            "effective_scope": result.get("effective_query", {
                "project_id": project_id,
                "start_node_id": node_id,
                "relations": result.get("relations"),
                "direction": result.get("direction"),
                "max_depth": result.get("max_depth"),
            }),
            "source": {"domain": "saved_graph", "read_only": True, "freshness_checked_this_call": False},
        }
        continuation = self._traverse_continuation(project_id, node_id, view, response)
        if continuation:
            response["continuation"] = continuation
        suggestions: list[dict[str, Any]] = []
        if view == "dependencies":
            self._append_suggestion(
                suggestions, "展开依赖及其实现文件", "graph_inspect",
                {"project_id": project_id, "node_id": node_id, "view": "traverse",
                 "relations": ["depends_on", "maps_to"], "direction": "outgoing", "max_depth": 2},
            )
        for node in response.get("nodes", []):
            if node.get("type") == "File" and isinstance(node.get("path"), str):
                self._append_suggestion(
                    suggestions, f"读取 {node['path']}", "graph_read",
                    {"project_id": project_id, "path": node["path"], "line_count": 40},
                )
        if suggestions:
            response["next"] = suggestions[:3]
        return response

    def _traverse_continuation(
        self, project_id: str, node_id: str, view: str, result: dict[str, Any]
    ) -> dict[str, Any] | None:
        cursor = result.get("next_cursor")
        if isinstance(cursor, str) and cursor:
            return {
                "tool": "graph_inspect",
                "arguments": {"project_id": project_id, "node_id": node_id, "view": view, "cursor": cursor},
            }
        return None

    def _card_next(self, project_id: str, node_id: str, result: dict[str, Any]) -> list[dict[str, Any]]:
        suggestions: list[dict[str, Any]] = []
        selected = result.get("key_neighbors", [])
        selection = result.get("selection", {})
        if selection.get("complete") is not True:
            self._append_suggestion(
                suggestions,
                "展开全部直接关系",
                "graph_inspect",
                {"project_id": project_id, "node_id": node_id, "view": "relations", "direction": "both"},
            )
        mapped = next((item for item in selected if item.get("relation") == "maps_to" and item.get("peer", {}).get("type") == "File"), None)
        if mapped and isinstance(mapped.get("peer", {}).get("path"), str):
            self._append_suggestion(
                suggestions,
                f"读取 {mapped['peer']['path']}",
                "graph_read",
                {"project_id": project_id, "path": mapped["peer"]["path"], "kind": "file"},
            )
        edge_with_evidence = next((item for item in selected if item.get("evidence_total", 0) > 0), None)
        if edge_with_evidence:
            self._append_suggestion(
                suggestions,
                "展开该关系的依据",
                "graph_inspect",
                {
                    "project_id": project_id,
                    "node_id": node_id,
                    "view": "evidence",
                    "evidence_owner": "edge",
                    "edge_id": edge_with_evidence["edge_id"],
                    "evidence_offset": 0,
                },
            )
        evidence = result.get("evidence_summary", {})
        if evidence.get("total", 0) > 0:
            self._append_suggestion(
                suggestions,
                "展开该节点的依据",
                "graph_inspect",
                {"project_id": project_id, "node_id": node_id, "view": "evidence", "evidence_offset": 0},
            )
        node_type = (result.get("node") or {}).get("type")
        if node_type in {"Concept", "Module"}:
            self._append_suggestion(
                suggestions,
                "查看直接依赖",
                "graph_inspect",
                {"project_id": project_id, "node_id": node_id, "view": "dependencies", "direction": "both"},
            )
        return suggestions[:3]

    def _structure_next(
        self, project_id: str, node_id: str, completeness: dict[str, Any]
    ) -> list[dict[str, Any]]:
        suggestions: list[dict[str, Any]] = []
        parents = completeness.get("parents", {})
        children = completeness.get("children", {})
        ancestors = completeness.get("ancestors", {})
        if parents.get("complete") is not True:
            self._append_suggestion(suggestions, "继续读取父结构", "graph_inspect", {
                "project_id": project_id, "node_id": node_id, "view": "traverse",
                "relations": ["contains"], "direction": "incoming", "max_depth": 1,
            })
        if children.get("complete") is not True:
            self._append_suggestion(suggestions, "继续读取子结构", "graph_inspect", {
                "project_id": project_id, "node_id": node_id, "view": "traverse",
                "relations": ["contains"], "direction": "outgoing", "max_depth": 1,
            })
        if ancestors.get("complete") is not True:
            self._append_suggestion(suggestions, "继续读取祖先路径", "graph_inspect", {
                "project_id": project_id, "node_id": node_id, "view": "traverse",
                "relations": ["contains"], "direction": "incoming", "max_depth": 8,
            })
        return suggestions[:3]

    def _evidence_next(
        self,
        project_id: str,
        node_id: str,
        current_offset: int,
        evidence_limit: int,
        node_page: dict[str, Any],
        edge_owners: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        offsets: list[int] = []
        node_next = node_page.get("next_offset")
        if isinstance(node_next, int):
            offsets.append(node_next)
        offsets.extend(
            page.get("next_offset")
            for owner in edge_owners
            if isinstance((page := owner.get("evidence_page")), dict)
            and isinstance(page.get("next_offset"), int)
        )
        suggestions: list[dict[str, Any]] = []
        seen: set[int] = set()
        for next_offset in offsets:
            if next_offset in seen or next_offset <= current_offset:
                continue
            seen.add(next_offset)
            self._append_suggestion(
                suggestions,
                f"继续读取依据（offset {next_offset}）",
                "graph_inspect",
                {
                    "project_id": project_id,
                    "node_id": node_id,
                    "view": "evidence",
                    "evidence_offset": next_offset,
                    "evidence_limit": evidence_limit,
                },
            )
        return suggestions

    def _append_suggestion(
        self,
        suggestions: list[dict[str, Any]],
        label: str,
        tool: str,
        arguments: dict[str, Any],
    ) -> None:
        if tool not in self.registered_tools:
            return
        candidate = {"label": label, "tool": tool, "arguments": arguments}
        if not any(item.get("tool") == tool and item.get("arguments") == arguments for item in suggestions):
            suggestions.append(candidate)

    def _suggestions(self, raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for item in raw:
            self._append_suggestion(result, item["label"], item["tool"], item["arguments"])
        return result

    @staticmethod
    def _scope_result(result: dict[str, Any], unqueried_domains: list[str]) -> dict[str, Any]:
        """State whether this scoped search matched, missed, or remains incomplete."""
        if result.get("ok") is not True:
            status = "query_failed"
        elif result.get("truncated") is True:
            status = "budget_limited"
        elif result.get("complete") is False:
            has_more = any(result.get(key) is not None for key in ("next_offset", "next_cursor"))
            status = "more_pages" if has_more or result.get("stop_reason") == "page_limit" else "incomplete"
        elif result.get("results"):
            status = "matches"
        elif result.get("total") == 0:
            status = "scoped_miss"
        else:
            status = "empty_page"
        return {
            "status": status,
            "complete": result.get("complete"),
            "truncated": result.get("truncated"),
            "stop_reason": result.get("stop_reason"),
            "unqueried_domains": list(unqueried_domains),
        }

    @staticmethod
    def _valid_page(offset: Any, limit: Any, maximum: int) -> bool:
        return type(offset) is int and offset >= 0 and type(limit) is int and 1 <= limit <= maximum

    @staticmethod
    def _error(
        code: str,
        message: str,
        *,
        project_id: str | None = None,
        node_id: str | None = None,
        request_executed: bool | None = None,
        **details: Any,
    ) -> dict[str, Any]:
        result: dict[str, Any] = {"ok": False, "error": code, "message": message}
        if project_id is not None:
            result["project_id"] = project_id
        if node_id is not None:
            result["node_id"] = node_id
        if request_executed is not None:
            result["request_executed"] = request_executed
        result.update(details)
        return result
