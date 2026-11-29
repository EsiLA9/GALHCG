"""Bounded, read-only inventory of persisted manifest and semantic associations.

All counts and pages use one explicit SQLite read snapshot. No filesystem access
or freshness observation is performed, including for historical Evidence paths.
"""
from __future__ import annotations

from project_preview.response_profile import output_json_size

import hashlib
import json
import sqlite3
import time
from typing import Any

from project_preview.filesystem import DEFAULT_EXCLUDES, ToolFailure
from project_preview.scope_presets import ScopePresetError, decode_scope_presets, make_scope_matcher

MAX_FILES = 100
MAX_OWNERS = 50
MAX_OUTPUT_BYTES = 48_000
MAX_SCAN_ROWS = 100_000
MAX_SCAN_BYTES = 16 * 1024 * 1024
MAX_SQL_STEPS = 5_000_000
MAX_SECONDS = 2.0
ROLES = {"implementation", "documentation", "test", "unspecified"}


def _size(value: Any) -> int:
    return output_json_size(value)


class InventoryBudget(Exception):
    def __init__(self, reason: str):
        self.reason = reason


def map_inventory(semantic: Any, project_id: str, *, directory: str | None = None,
                  scope_name: str | None = None,
                  selection: str | None = None, concept_id: str | None = None,
                  roles: list[str] | None = None, limit: int | None = None,
                  owner_limit: int | None = None, cursor: str | None = None) -> dict[str, Any]:
    """Inventory files; an owners cursor resumes one file independently."""
    started = time.perf_counter()
    scanned = 0
    scanned_bytes = 0
    steps = 0
    base = {"project_id": project_id}

    def failure(code: str, message: str, **extra: Any) -> dict[str, Any]:
        return {"ok": False, **base, "error": code, "message": message, **extra}

    if project_id not in semantic.projects:
        return failure("unknown_project", "未配置此项目。")
    if cursor is not None and (not isinstance(cursor, str) or not cursor or len(cursor) > 8192):
        return failure("invalid_cursor", "游标必须是最多 8192 字符的非空字符串。")

    def progress() -> int:
        nonlocal steps
        steps += 1000
        return int(steps > MAX_SQL_STEPS or time.perf_counter() - started >= MAX_SECONDS)

    token = None
    try:
        # Initialization creates this secret. A read tool must never repair a
        # missing row via version_secret(), which contains an INSERT fallback.
        with semantic.store._connection() as metadata_connection:
            metadata_connection.execute("PRAGMA query_only = ON")
            metadata_connection.execute(f"PRAGMA busy_timeout = {max(0, int((MAX_SECONDS - (time.perf_counter() - started)) * 1000))}")
            metadata_connection.set_progress_handler(progress, 1000)
            metadata = metadata_connection.execute(
                "SELECT version_secret FROM map_metadata WHERE singleton=1").fetchone()
            if metadata is None:
                return failure("map_store_error", "版本密钥缺失；纯读查询不会创建密钥，请检查数据库。")
            secret = bytes(metadata["version_secret"])
        if cursor is not None:
            token = semantic._read_signed_cursor(secret, cursor)
            if not token or token.get("kind") != "map_inventory" or token.get("project_id") != project_id:
                return failure("invalid_cursor", "游标与工具或项目不匹配。")
        requested_directory = directory
        supplied = {"directory": directory, "scope_name": scope_name,
                    "selection": selection, "concept_id": concept_id,
                    "roles": roles, "limit": limit, "owner_limit": owner_limit}
        defaults = {"directory": "", "scope_name": None, "selection": "all", "concept_id": None,
                    "roles": [], "limit": 50, "owner_limit": 10}
        token_query = {**defaults, **(token.get("query", {}) if token else {})}
        query = {key: value if value is not None else
                 (token_query[key] if token else defaults[key]) for key, value in supplied.items()}
        query["directory"] = semantic.projects[project_id]._normalise_relative(query["directory"], allow_root=True)
        if query["scope_name"] is not None and (
                not isinstance(query["scope_name"], str) or not query["scope_name"]
                or len(query["scope_name"]) > 64):
            return failure("invalid_input", "scope_name 必须是 1–64 个字符的已配置范围名称。")
        if not isinstance(query["selection"], str) or query["selection"] not in {"all", "unmapped", "unassociated"}:
            return failure("invalid_input", "selection 必须为 all、unmapped 或 unassociated。")
        if query["concept_id"] is not None:
            semantic._node_id(query["concept_id"], expected_type="Concept")
        if (type(query["roles"]) is not list or len(query["roles"]) > 4
                or any(not isinstance(role, str) or role not in ROLES for role in query["roles"])):
            return failure("invalid_input", "roles 必须为最多四个 maps_to 角色。")
        query["roles"] = sorted(set(query["roles"]))
        if query["selection"] != "all" and (query["concept_id"] or query["roles"]):
            return failure("invalid_input", "未映射/未关联查询不能混用 Concept 或角色筛选。")
        for key, maximum in (("limit", MAX_FILES), ("owner_limit", MAX_OWNERS)):
            if type(query[key]) is not int or not 1 <= query[key] <= maximum:
                return failure("invalid_input", f"{key} 必须是 1–{maximum} 的整数。")
        if token and query != token_query:
            return failure("invalid_cursor", "游标筛选或页大小已改变。")
        directory = query["directory"]

        def check_budget() -> None:
            if time.perf_counter() - started >= MAX_SECONDS:
                raise InventoryBudget("time_budget")

        with semantic.store._connection() as connection:
            connection.execute("PRAGMA query_only = ON")
            connection.execute(f"PRAGMA busy_timeout = {max(0, int((MAX_SECONDS - (time.perf_counter() - started)) * 1000))}")
            connection.set_progress_handler(progress, 1000)
            connection.execute("BEGIN")
            project_columns = "root_key, map_revision"
            if query["scope_name"] is not None:
                project_columns += ", scope_presets_json, excludes_json"
            project = connection.execute(
                f"SELECT {project_columns} FROM projects WHERE project_id=?", (project_id,)
            ).fetchone()
            if project is None:
                return failure("unknown_project", "未登记此项目。")

            scope_profile = None
            scope_config_hash = None
            scope_matcher = None
            extra_excludes: list[str] = []
            if query["scope_name"] is not None:
                try:
                    presets = decode_scope_presets(
                        project["scope_presets_json"], semantic.projects[project_id]
                    )
                except ScopePresetError as exc:
                    return failure("invalid_scope_config", str(exc))
                scope_profile = presets.get(query["scope_name"])
                if scope_profile is None:
                    if token is not None:
                        return failure(
                            "stale_cursor", "游标绑定的范围预设已删除；请从起点重新查询。",
                            restart_required=True,
                        )
                    return failure(
                        "unknown_scope", "项目未配置此盘点范围。",
                        available_scope_names=sorted(presets),
                    )
                if requested_directory is not None:
                    return failure(
                        "invalid_input", "scope_name 已定义目录范围，不能同时传 directory。",
                        effective_scope_name=query["scope_name"],
                    )
                query["directory"] = scope_profile["directory"]
                directory = query["directory"]
                try:
                    scope_matcher = make_scope_matcher(scope_profile)
                    scope_payload = json.dumps(
                        scope_profile, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                    ).encode("utf-8")
                except (TypeError, ValueError, UnicodeEncodeError) as exc:
                    return failure("invalid_scope_config", f"范围预设无法标准化：{exc}")
                scope_config_hash = hashlib.sha256(scope_payload).hexdigest()
                try:
                    extra_excludes = json.loads(project["excludes_json"] or "[]")
                except (TypeError, ValueError, json.JSONDecodeError):
                    extra_excludes = []
                if not isinstance(extra_excludes, list) or any(not isinstance(item, str) for item in extra_excludes):
                    extra_excludes = []
            else:
                directory = query["directory"]
                scope_matcher = lambda path: (
                    not directory or path == directory or path.startswith(directory + "/")
                )

            def in_scope(path: str) -> bool:
                return bool(scope_matcher(path))

            def read(sql: str, scope_column: str | None = None) -> list[dict[str, Any]]:
                nonlocal scanned, scanned_bytes
                result = []
                params: list[Any] = [project_id]
                scope_clause = ""
                if directory and scope_column:
                    prefix = directory + "/"
                    scope_clause = f" AND ({scope_column}=? OR substr({scope_column},1,?)=?)"
                    params.extend((directory, len(prefix), prefix))
                sql = sql.replace("{scope}", scope_clause)
                for row in connection.execute(sql, params):
                    check_budget()
                    scanned += 1
                    item = dict(row)
                    scanned_bytes += _size(item)
                    if scanned > MAX_SCAN_ROWS:
                        raise InventoryBudget("scan_row_budget")
                    if scanned_bytes > MAX_SCAN_BYTES:
                        raise InventoryBudget("scan_byte_budget")
                    result.append(item)
                return result

            files = read("SELECT path, node_id, type, size, mtime_ns, indexed_at FROM files WHERE project_id=?{scope} ORDER BY path", "path")
            mappings = read("SELECT e.edge_id,e.source_id AS concept_id,n.name AS concept_name,t.path,e.roles_json "
                            "FROM map_edges e JOIN map_nodes n ON n.project_id=e.project_id AND n.node_id=e.source_id "
                            "JOIN map_nodes t ON t.project_id=e.project_id AND t.node_id=e.target_id "
                            "WHERE e.project_id=? AND e.relation='maps_to' AND n.type='Concept' AND t.type='File'{scope} "
                            "ORDER BY t.path,e.source_id,e.edge_id", "t.path")
            # UNION is intentionally not used: SQL VM and row budgets account for
            # duplicate references before Python forms the unique Evidence set.
            evidence = read("SELECT node_id AS owner_id,file_path,version_token FROM node_evidence WHERE project_id=?{scope} ORDER BY file_path,node_id", "file_path")
            evidence += read("SELECT edge_id AS owner_id,file_path,version_token FROM edge_evidence WHERE project_id=?{scope} ORDER BY file_path,edge_id", "file_path")
            refreshes = read("SELECT refresh_id,scope,filters_json,status,started_at,finished_at FROM refresh_runs WHERE project_id=? "
                            "ORDER BY started_at DESC,refresh_id DESC")
            for refresh in refreshes:
                try:
                    decoded_filters = json.loads(str(refresh.pop("filters_json", "{}") or "{}"))
                except (TypeError, ValueError):
                    decoded_filters = {"invalid": True}
                refresh["filters"] = decoded_filters if isinstance(decoded_filters, dict) else {"invalid": True}
            fingerprint = hashlib.sha256()
            for domain in (files, refreshes, evidence):
                for item in domain:
                    check_budget()
                    fingerprint.update(json.dumps(item, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode())
                    fingerprint.update(b"\n")
                fingerprint.update(b"\0")
            baseline = {"map_revision": project["map_revision"], "manifest_token": fingerprint.hexdigest(),
                        "root_key": project["root_key"]}
            if scope_config_hash is not None:
                baseline["scope_config_hash"] = scope_config_hash
            if token and token.get("baseline") != baseline:
                return failure("stale_cursor", "地图、清单、Evidence、刷新记录或所选范围预设已变化；请重新查询。",
                               restart_required=True)
            if query["concept_id"] and not connection.execute(
                    "SELECT 1 FROM map_nodes WHERE project_id=? AND node_id=? AND type='Concept'",
                    (project_id, query["concept_id"])).fetchone():
                return failure("unknown_node", "Concept 不属于当前项目。")

            all_files = {item["path"] for item in files if item["type"] == "file"}
            current = {path for path in all_files if in_scope(path)}
            mapped = {item["path"] for item in mappings if in_scope(item["path"])}
            evidenced = {item["file_path"] for item in evidence if in_scope(item["file_path"])}
            visible_mappings = []
            owners: dict[str, list[dict[str, Any]]] = {}
            for item in mappings:
                check_budget()
                if not in_scope(item["path"]):
                    continue
                edge_roles = json.loads(item.pop("roles_json"))
                item["roles"] = edge_roles
                if query["concept_id"] and item["concept_id"] != query["concept_id"]:
                    continue
                if query["roles"] and not set(edge_roles).intersection(query["roles"]):
                    continue
                visible_mappings.append(item)
                owners.setdefault(item["path"], []).append(item)
            filtered_paths = {item["path"] for item in visible_mappings}
            totals = {"manifest_file_count": len(current),
                      "maps_to_edge_count": len(visible_mappings),
                      "unique_mapped_target_count": len(filtered_paths),
                      "mapped_manifest_file_count": len(current & filtered_paths),
                      "mapped_outside_manifest_count": len(filtered_paths - all_files),
                      "evidence_file_count": len(evidenced),
                      "evidence_manifest_file_count": len(current & evidenced),
                      "evidence_outside_manifest_count": len(evidenced - all_files),
                      "evidence_only_manifest_file_count": len((current & evidenced) - mapped),
                      "unmapped_manifest_file_count": len(current - mapped),
                      "unassociated_manifest_file_count": len(current - (mapped | evidenced))}
            selection_set = {"all": current, "unmapped": current - mapped,
                             "unassociated": current - (mapped | evidenced)}[query["selection"]]
            if query["concept_id"] or query["roles"]:
                selection_set = selection_set & filtered_paths
            selected_files = [item for item in files if item["type"] == "file" and item["path"] in selection_set]
            totals["selected_file_count"] = len(selected_files)

            def make_cursor(kind: str, offset: int, path: str | None = None) -> str:
                value = semantic._make_signed_cursor(secret, {"kind": "map_inventory", "project_id": project_id,
                    "query": query, "baseline": baseline, "page_kind": kind, "offset": offset, "path": path})
                if len(value) > 8192:
                    raise InventoryBudget("cursor_item_too_large")
                return value

            offset = token["offset"] if token else 0
            page_kind = token["page_kind"] if token else "files"
            latest_success = next((r for r in refreshes if r["status"] == "succeeded"), None)
            full_success = next((r for r in refreshes if r["status"] == "succeeded" and not r["scope"] and not r["filters"]), None)
            latest = refreshes[0] if refreshes else None
            scope_details = None
            if scope_profile is not None:
                scope_details = {
                    "name": query["scope_name"],
                    "description": scope_profile["description"],
                    "directory": scope_profile["directory"],
                    "include": scope_profile["include"],
                    "exclude": scope_profile["exclude"],
                    "configuration_sha256": scope_config_hash,
                    "known_exclusions": {
                        "service_defaults": list(DEFAULT_EXCLUDES),
                        "registered_project_excludes_at_saved_config": extra_excludes,
                        "startup_extra_rules_not_enumerated": True,
                        "gitignore_rules": {
                            "source": "root and nested .gitignore files",
                            "enumerated": False,
                            "enforced_by_filesystem_scan": True,
                            "checked_in_this_inventory_call": False,
                        },
                    },
                    "unscanned_scope": (
                        "本结果只统计持久化清单及所选范围内已存映射/Evidence；范围外、被忽略目录中的磁盘文件数未知。旧清单条目在刷新清理前仍可能保留。"
                    ),
                }
            response = {"ok": True, **base, "effective_query": {"project_id": project_id, **query},
                "revision": baseline["map_revision"], "manifest_baseline": {
                    "token": baseline["manifest_token"], "latest_refresh": latest,
                    "latest_successful_refresh": latest_success, "latest_full_successful_refresh": full_success,
                    "running_refresh_count": sum(r["status"] == "running" for r in refreshes),
                    "failed_refresh_count": sum(r["status"] == "failed" for r in refreshes),
                    "successful_partial_refresh_count": sum(
                        r["status"] == "succeeded" and (bool(r["scope"]) or bool(r["filters"]))
                        for r in refreshes
                    ),
                    "scope_of_latest_success": latest_success["scope"] if latest_success else None,
                    "note": "局部成功只覆盖该 scope；其他目录、磁盘存在性和 freshness 未核验。"},
                "totals": totals, "totals_exact": True,
                "scope": scope_details,
                "totals_scope": {
                    "scope_name": query["scope_name"],
                    "directory": directory,
                    "path_filters": scope_details and {"include": scope_profile["include"], "exclude": scope_profile["exclude"]},
                    "mapping_filters": {"concept_id": query["concept_id"], "roles": query["roles"]},
                    "maps_to_counts": "maps_to_edge_count、unique_mapped_target_count 及 mapped_* 只计符合 Concept/role 的边",
                    "association_counts": "Evidence、evidence_only、unmapped 和 unassociated 按所选路径范围内全图集合计算，不受 Concept/role 过滤影响",
                    "historical_paths": "所选路径范围内清单外已存路径；磁盘存在性未核验",
                    "manifest_scope": "只覆盖已保存文件清单；scope_name 不扫描磁盘，也不估计清单外或忽略目录的文件数",
                    "zero_result_semantics": "manifest_file_count=0 表示所选范围在已保存清单中无文件；不表示磁盘路径不存在。",
                },
                "entries": [], "page_kind": page_kind, "next_cursor": None,
                "complete": True, "truncated": False, "output_limited": False, "stop_reason": None,
                "all_owners_complete": True,
                "freshness_verified": False,
                "budget": {"max_files": MAX_FILES, "max_owners_per_file": MAX_OWNERS, "max_output_bytes": MAX_OUTPUT_BYTES,
                    "max_scan_rows": MAX_SCAN_ROWS, "max_scan_bytes": MAX_SCAN_BYTES, "max_sql_steps": MAX_SQL_STEPS,
                    "max_seconds": MAX_SECONDS, "scanned_rows": scanned, "scanned_bytes": scanned_bytes}}

            def entry(item: dict[str, Any], owner_offset: int = 0) -> dict[str, Any]:
                path = item["path"]
                mapping_owners = owners.get(path, [])
                shown = mapping_owners[owner_offset:owner_offset + query["owner_limit"]]
                end = owner_offset + len(shown)
                return {"path": path, "file_id": item["node_id"], "indexed_at": item["indexed_at"],
                    "mapped": path in mapped, "has_evidence": path in evidenced,
                    "owners": shown, "owner_total": len(mapping_owners), "owner_offset": owner_offset,
                    "owners_complete": end == len(mapping_owners),
                    "owners_next_cursor": make_cursor("owners", end, path) if end < len(mapping_owners) else None,
                    "owners_stop_reason": "page_limit" if end < len(mapping_owners) else None}

            if page_kind == "owners":
                target = next((item for item in selected_files if item["path"] == token["path"]), None)
                if target is None:
                    return failure("invalid_cursor", "owner 游标目标不在所选清单。")
                response["entries"] = [entry(target, offset)]
                response["next_cursor"] = response["entries"][0]["owners_next_cursor"]
            else:
                for item in selected_files[offset:offset + query["limit"]]:
                    check_budget()
                    response["entries"].append(entry(item))
                end = offset + len(response["entries"])
                response["next_cursor"] = make_cursor("files", end) if end < len(selected_files) else None
            response["complete"] = response["next_cursor"] is None
            response["stop_reason"] = None if response["complete"] else "page_limit"
            response["all_owners_complete"] = all(item["owners_complete"] for item in response["entries"])
            response["elapsed_ms"] = int((time.perf_counter() - started) * 1000)
            # Budget includes cursors, stats and all response metadata. Shrink
            # owners first, keeping independent continuation; never omit one.
            while _size(response) > MAX_OUTPUT_BYTES and response["entries"]:
                check_budget()
                response.update(truncated=True, output_limited=True, stop_reason="output_budget")
                last = response["entries"][-1]
                if len(last["owners"]) > 1:
                    last["owners"].pop()
                    end = last["owner_offset"] + len(last["owners"])
                    last.update(owners_complete=False, owners_next_cursor=make_cursor("owners", end, last["path"]),
                                owners_stop_reason="output_budget")
                    if page_kind == "owners":
                        response["next_cursor"] = last["owners_next_cursor"]
                elif page_kind == "files" and len(response["entries"]) > 1:
                    response["entries"].pop()
                    response["next_cursor"] = make_cursor("files", offset + len(response["entries"]))
                else:
                    return failure("inventory_item_too_large", "单项或基线超过输出预算；已终止，请缩小筛选范围。",
                                   complete=False, truncated=True, stop_reason="item_output_budget", totals=None,
                                   totals_exact=False, next_cursor=None)
                response["complete"] = response["next_cursor"] is None
                response["all_owners_complete"] = all(item["owners_complete"] for item in response["entries"])
            if _size(response) > MAX_OUTPUT_BYTES:
                raise InventoryBudget("metadata_output_budget")
            check_budget()
            return response
    except InventoryBudget as exc:
        return failure("inventory_budget_exceeded", "纯数据库盘点达到预算；请缩小数据范围或检查预算。",
                       complete=False, truncated=True, stop_reason=exc.reason, totals=None, totals_exact=False,
                       next_cursor=None, scanned_rows=scanned, scanned_bytes=scanned_bytes)
    except ToolFailure as exc:
        return failure(exc.code, str(exc))
    except sqlite3.Error as exc:
        if any(reason in str(exc).casefold() for reason in ("interrupted", "locked", "busy")):
            return failure("inventory_budget_exceeded", "数据库查询达到耗时/指令预算。", complete=False,
                           truncated=True, stop_reason="sql_budget", totals=None, totals_exact=False, next_cursor=None)
        return failure("map_store_error", str(exc))
    except Exception as exc:
        from project_preview.semantic_map import MapFailure
        from project_preview.store import StoreError
        if isinstance(exc, MapFailure):
            return failure(exc.code, str(exc))
        if isinstance(exc, StoreError):
            return failure("map_store_error", str(exc))
        raise
