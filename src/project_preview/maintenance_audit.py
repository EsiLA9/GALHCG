"""Deterministic, read-only candidates for reviewing Concept-to-File mappings."""
from __future__ import annotations

import json
import hashlib
import sqlite3
from typing import Any

from project_preview.filesystem import ProjectFiles, ToolFailure
from project_preview.readonly_maintenance import (
    MAX_OUTPUT_BYTES,
    CursorTooLarge,
    ReadBudgetExceeded,
    cursor_from,
    decode_cursor,
    json_size,
    open_read_snapshot,
    query_budget_error,
)

MAX_AUDIT_LIMIT = 10
MAX_EVIDENCE_PAGE = 20
EVIDENCE_PREVIEW_PATHS = 1


def _cursor_query(query: dict[str, Any]) -> dict[str, Any]:
    # The normalized profile can be 64 KiB. Cursors carry its stable name and
    # the database baseline hash, then re-resolve the profile from the snapshot.
    return {key: value for key, value in query.items() if key != "scope_profile"}


def _public_query(query: dict[str, Any]) -> dict[str, Any]:
    result = _cursor_query(query)
    profile = query.get("scope_profile")
    if profile is None:
        return result
    profile_bytes = json.dumps(profile, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(profile_bytes) <= 6_000:
        result["scope_profile"] = profile
    else:
        result["scope_profile_summary"] = {
            "details_omitted_for_output_budget": True,
            "configuration_hash": hashlib.sha256(profile_bytes).hexdigest(),
            "directory": profile.get("directory", ""),
            "description": profile.get("description", ""),
            "include_pattern_count": len(profile.get("include", [])),
            "exclude_pattern_count": len(profile.get("exclude", [])),
        }
    return result


def _failure(project_id: str, code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "project_id": project_id, "error": code, "message": message, **extra}


def _saved_freshness(
    freshness: dict[str, dict[str, Any]], owner_type: str, owner_id: str, evidence_count: int,
) -> dict[str, Any]:
    row = freshness.get(owner_id)
    cached_observation = None if row is None else {
        "status": row.get("status", "unknown"),
        "reason": row.get("reason"),
        "observed_at": row.get("observed_at"),
        "checked_files": row.get("checked_files"),
        "total_files": row.get("total_files"),
    }
    if evidence_count == 0:
        status = "no_evidence"
        reason = "no_evidence"
        observed_at = None
        source = "current_saved_evidence_state"
    elif row is None:
        status = "unknown"
        reason = "never_observed"
        observed_at = None
        source = "no_saved_observation"
    else:
        status = row.get("status", "unknown")
        reason = row.get("reason")
        observed_at = row.get("observed_at")
        source = "last_saved_observation"
    return {
        "owner_type": owner_type,
        "owner_id": owner_id,
        "status": status,
        "reason": reason,
        "observed_at": observed_at,
        "source": source,
        "checked_this_call": False,
        "evidence_count": evidence_count,
        "current_evidence_state": "no_evidence" if evidence_count == 0 else "has_evidence",
        "cached_observation": cached_observation,
    }


def _scoped_query(
    semantic: Any,
    project_id: str,
    project_row: dict[str, Any],
    *,
    directory: str | None,
    scope_name: str | None,
    concept_id: str | None,
    target_path: str | None,
    limit: int,
) -> tuple[dict[str, Any] | None, Any, str | None]:
    if directory is not None and scope_name is not None:
        return None, None, "directory 与 scope_name 不能同时指定。"
    project = semantic.projects.get(project_id)
    if project is None:
        return None, None, "项目未加载到当前服务实例。"
    try:
        normalized_directory = (
            ProjectFiles._normalise_relative(directory, allow_root=True)
            if directory is not None else None
        )
        normalized_target = (
            ProjectFiles._normalise_relative(target_path, allow_root=False)
            if target_path is not None else None
        )
        if concept_id is not None:
            semantic._node_id(concept_id, expected_type="Concept")
    except ToolFailure as exc:
        return None, None, str(exc)
    except Exception as exc:
        from project_preview.semantic_map import MapFailure
        if isinstance(exc, MapFailure):
            return None, None, str(exc)
        raise

    profile: dict[str, Any] | None = None
    matcher = None
    if scope_name is not None:
        try:
            from project_preview.scope_presets import ScopePresetError, decode_scope_presets, make_scope_matcher

            presets = decode_scope_presets(project_row.get("scope_presets_json") or "{}", project)
            profile = presets.get(scope_name)
            if profile is None:
                return None, None, f"未知 scope_name：{scope_name}。"
            matcher = make_scope_matcher(profile)
        except ScopePresetError as exc:
            return None, None, f"已保存的范围配置无效：{exc}"

    query = {
        "directory": normalized_directory,
        "scope_name": scope_name,
        "scope_profile": profile,
        "concept_id": concept_id,
        "target_path": normalized_target,
        "limit": limit,
    }

    def matches(path: str) -> bool:
        if normalized_directory is not None and normalized_directory:
            if path != normalized_directory and not path.startswith(normalized_directory + "/"):
                return False
        if matcher is not None and not matcher(path):
            return False
        if normalized_target is not None and path != normalized_target:
            return False
        return True

    return query, matches, None


def audit_map_quality(
    semantic: Any,
    project_id: str,
    *,
    directory: str | None = None,
    scope_name: str | None = None,
    concept_id: str | None = None,
    target_path: str | None = None,
    limit: int | None = None,
    cursor: str | None = None,
    evidence_cursor: str | None = None,
    evidence_limit: int | None = None,
) -> dict[str, Any]:
    """List deterministic mapping-review candidates without touching files or freshness."""
    if project_id not in semantic.projects:
        return _failure(project_id, "unknown_project", "未配置此项目。")
    if cursor is not None and evidence_cursor is not None:
        return _failure(project_id, "invalid_input", "candidate cursor 与 evidence_cursor 不能同时指定。")
    requested_limit = 5 if limit is None else limit
    if type(requested_limit) is not int or not 1 <= requested_limit <= MAX_AUDIT_LIMIT:
        return _failure(project_id, "invalid_input", f"limit 必须是 1–{MAX_AUDIT_LIMIT} 的整数。")
    requested_evidence_limit = 10 if evidence_limit is None else evidence_limit
    if type(requested_evidence_limit) is not int or not 1 <= requested_evidence_limit <= MAX_EVIDENCE_PAGE:
        return _failure(project_id, "invalid_input", f"evidence_limit 必须是 1–{MAX_EVIDENCE_PAGE} 的整数。")
    if cursor and len(cursor) > 8192 or evidence_cursor and len(evidence_cursor) > 8192:
        return _failure(project_id, "invalid_cursor", "游标长度超过上限。")

    try:
        with open_read_snapshot(semantic, project_id) as snapshot:
            if snapshot is None:
                return _failure(project_id, "map_store_error", "地图数据库缺少版本密钥或项目记录。")
            baseline, base_rows = snapshot.baseline()
            cursor_token = None
            if cursor is not None:
                cursor_token = decode_cursor(semantic, snapshot, cursor, kind="map_quality_audit")
                if cursor_token is None:
                    return _failure(project_id, "invalid_cursor", "游标与工具或项目不匹配。")
                token_query = cursor_token.get("query")
                offset = cursor_token.get("offset")
                if not isinstance(token_query, dict) or type(offset) is not int or offset < 0:
                    return _failure(project_id, "invalid_cursor", "审计游标内容无效。")
                if cursor_token.get("baseline") != baseline:
                    return _failure(project_id, "stale_cursor", "地图、清单、Evidence、观察或范围配置已变化；请重新查询。")
                if limit is not None and requested_limit != token_query.get("limit"):
                    return _failure(project_id, "invalid_cursor", "游标页大小与本次请求不匹配。")
                supplied_query, _matcher, error = _scoped_query(
                    semantic, project_id, snapshot.project,
                    directory=directory if directory is not None else token_query.get("directory"),
                    scope_name=scope_name if scope_name is not None else token_query.get("scope_name"),
                    concept_id=concept_id if concept_id is not None else token_query.get("concept_id"),
                    target_path=target_path if target_path is not None else token_query.get("target_path"),
                    limit=token_query.get("limit", requested_limit),
                )
                if error or supplied_query is None or _cursor_query(supplied_query) != token_query:
                    return _failure(project_id, "invalid_cursor", "游标筛选与本次请求不匹配。")
                query = supplied_query
            else:
                offset = 0
                if evidence_cursor is None:
                    query, _matcher, error = _scoped_query(
                        semantic, project_id, snapshot.project,
                        directory=directory, scope_name=scope_name, concept_id=concept_id,
                        target_path=target_path, limit=requested_limit,
                    )
                    if error:
                        code = "unknown_scope" if scope_name and error.startswith("未知 scope_name") else "invalid_input"
                        return _failure(project_id, code, error)
                    assert query is not None
                else:
                    query = None

            if evidence_cursor is not None:
                token = decode_cursor(semantic, snapshot, evidence_cursor, kind="map_quality_evidence")
                if token is None:
                    return _failure(project_id, "invalid_cursor", "Evidence 游标与工具或项目不匹配。")
                token_query = token.get("query")
                owner_type = token.get("owner_type")
                owner_id = token.get("owner_id")
                evidence_offset = token.get("offset")
                page_size = token.get("limit")
                if token.get("baseline") != baseline:
                    return _failure(project_id, "stale_cursor", "地图、Evidence、清单、观察或范围配置已变化；请重新读取 owner Evidence。")
                if not isinstance(token_query, dict) or owner_type not in {"node", "edge"} or not isinstance(owner_id, str):
                    return _failure(project_id, "invalid_cursor", "Evidence 游标内容无效。")
                if type(evidence_offset) is not int or evidence_offset < 0 or type(page_size) is not int:
                    return _failure(project_id, "invalid_cursor", "Evidence 游标分页位置无效。")
                if evidence_limit is not None and requested_evidence_limit != page_size:
                    return _failure(project_id, "invalid_cursor", "Evidence 游标页大小与本次请求不匹配。")
                if any(value is not None for value in (directory, scope_name, concept_id, target_path, limit)):
                    return _failure(project_id, "invalid_input", "Evidence continuation只需传 project_id 与 evidence_cursor。")
                query, _matcher, error = _scoped_query(
                    semantic, project_id, snapshot.project,
                    directory=token_query.get("directory"), scope_name=token_query.get("scope_name"),
                    concept_id=token_query.get("concept_id"), target_path=token_query.get("target_path"),
                    limit=token_query.get("limit", requested_limit),
                )
                if error or query is None or _cursor_query(query) != token_query:
                    return _failure(project_id, "stale_cursor", "审计范围配置无法按游标恢复；请重新审计。")
                domain = "node_evidence" if owner_type == "node" else "edge_evidence"
                key = "node_id" if owner_type == "node" else "edge_id"
                path_rows = [row for row in snapshot.iter_checked(base_rows[domain]) if row[key] == owner_id]
                paths = [{"path": row["file_path"], "created_at": row["created_at"]} for row in snapshot.iter_checked(path_rows)]
                page = paths[evidence_offset:evidence_offset + page_size]
                end = evidence_offset + len(page)
                next_cursor = None
                if end < len(paths):
                    next_cursor = cursor_from(semantic, snapshot, kind="map_quality_evidence", payload={
                        "query": _cursor_query(query), "baseline": baseline, "owner_type": owner_type,
                        "owner_id": owner_id, "offset": end, "limit": page_size,
                    })
                response = {
                    "ok": True,
                    "project_id": project_id,
                    "query": _public_query(query),
                    "owner": {"type": owner_type, "id": owner_id},
                    "evidence": page,
                    "evidence_page": {
                        "offset": evidence_offset, "limit": page_size, "total": len(paths),
                        "next_cursor": next_cursor, "complete": next_cursor is None,
                        "scope": "all_saved_paths_for_owner",
                    },
                    "freshness_checked_this_call": False,
                    "read_only": True,
                }
                if json_size(response) > MAX_OUTPUT_BYTES:
                    return _failure(project_id, "audit_item_too_large", "单个 owner Evidence 页超过输出预算。", complete=False, truncated=True)
                return response

            if cursor_token is not None:
                matcher = None
                profile = query.get("scope_profile")
                if profile is not None:
                    from project_preview.scope_presets import make_scope_matcher
                    matcher = make_scope_matcher(profile)
                normalized_directory = query.get("directory")
                normalized_target = query.get("target_path")
                concept_filter = query.get("concept_id")
                limit_value = query["limit"]

                def matches(path: str) -> bool:
                    if normalized_directory:
                        if path != normalized_directory and not path.startswith(normalized_directory + "/"):
                            return False
                    if matcher is not None and not matcher(path):
                        return False
                    return normalized_target is None or path == normalized_target
            else:
                query, matches, error = _scoped_query(
                    semantic, project_id, snapshot.project,
                    directory=directory, scope_name=scope_name, concept_id=concept_id,
                    target_path=target_path, limit=requested_limit,
                )
                if error:
                    code = "unknown_scope" if scope_name and error.startswith("未知 scope_name") else "invalid_input"
                    return _failure(project_id, code, error)
                assert query is not None
                concept_filter = query["concept_id"]
                limit_value = query["limit"]

            files_by_path = {row["path"]: row for row in snapshot.iter_checked(base_rows["files"]) if row["type"] == "file"}
            node_evidence: dict[str, list[dict[str, Any]]] = {}
            for row in snapshot.iter_checked(base_rows["node_evidence"]):
                node_evidence.setdefault(row["node_id"], []).append(row)
            edge_evidence: dict[str, list[dict[str, Any]]] = {}
            for row in snapshot.iter_checked(base_rows["edge_evidence"]):
                edge_evidence.setdefault(row["edge_id"], []).append(row)
            node_freshness = {row["node_id"]: row for row in snapshot.iter_checked(base_rows["node_freshness"])}
            edge_freshness = {row["edge_id"]: row for row in snapshot.iter_checked(base_rows["edge_freshness"])}
            edge_rows = snapshot.read_rows(
                "SELECT e.edge_id,e.source_id,e.target_id,e.roles_json,n.name AS concept_name,n.state,n.lifecycle,"
                "t.path AS target_path,t.name AS target_name "
                "FROM map_edges e JOIN map_nodes n ON n.project_id=e.project_id AND n.node_id=e.source_id "
                "JOIN map_nodes t ON t.project_id=e.project_id AND t.node_id=e.target_id "
                "WHERE e.project_id=? AND e.relation='maps_to' AND n.type='Concept' AND t.type='File' "
                "ORDER BY t.path,e.source_id,e.edge_id",
                (project_id,),
            )
            candidates: list[dict[str, Any]] = []
            reason_counts: dict[str, int] = {}

            for edge in edge_rows:
                snapshot.check()
                path_matches = matches(edge["target_path"])
                snapshot.check()
                if not path_matches:
                    continue
                if concept_filter is not None and edge["source_id"] != concept_filter:
                    continue
                try:
                    roles = json.loads(edge["roles_json"] or "[]")
                    if not isinstance(roles, list) or any(not isinstance(item, str) for item in roles):
                        roles = ["unspecified"]
                except (TypeError, ValueError, json.JSONDecodeError):
                    roles = ["unspecified"]
                if not roles:
                    roles = ["unspecified"]
                source_refs = node_evidence.get(edge["source_id"], [])
                edge_refs = edge_evidence.get(edge["edge_id"], [])
                node_fresh = _saved_freshness(node_freshness, "node", edge["source_id"], len(source_refs))
                map_fresh = _saved_freshness(edge_freshness, "edge", edge["edge_id"], len(edge_refs))
                reasons: list[dict[str, Any]] = []
                if "unspecified" in roles:
                    reasons.append({"code": "role_unspecified", "owner_type": "edge", "owner_id": edge["edge_id"]})
                if not edge_refs:
                    reasons.append({"code": "mapping_evidence_missing", "owner_type": "edge", "owner_id": edge["edge_id"]})
                if not source_refs:
                    reasons.append({"code": "concept_evidence_missing", "owner_type": "node", "owner_id": edge["source_id"]})
                for freshness in (node_fresh, map_fresh):
                    if freshness["status"] == "stale":
                        reasons.append({
                            "code": "saved_freshness_stale", "owner_type": freshness["owner_type"],
                            "owner_id": freshness["owner_id"], "observed_at": freshness["observed_at"],
                            "observation_reason": freshness["reason"],
                        })
                    elif freshness["status"] == "unknown":
                        reasons.append({
                            "code": "saved_freshness_unknown", "owner_type": freshness["owner_type"],
                            "owner_id": freshness["owner_id"], "observed_at": freshness["observed_at"],
                            "observation_reason": freshness["reason"],
                        })
                lifecycle = edge.get("lifecycle") or "unspecified"
                if lifecycle in {"historical", "proposed"}:
                    reasons.append({
                        "code": "historical_owner_review" if lifecycle == "historical" else "proposed_owner_review",
                        "owner_type": "node", "owner_id": edge["source_id"],
                        "instruction": "阅读依据原文核对其历史/提案用途；不据此自动删除或重绑。",
                    })
                if not reasons:
                    continue
                for item in reasons:
                    reason_counts[item["code"]] = reason_counts.get(item["code"], 0) + 1

                def evidence_preview(owner_type: str, owner_id: str, refs: list[dict[str, Any]]) -> dict[str, Any]:
                    preview = refs[:EVIDENCE_PREVIEW_PATHS]
                    next_evidence_cursor = None
                    if len(refs) > len(preview):
                        next_evidence_cursor = cursor_from(
                            semantic, snapshot, kind="map_quality_evidence",
                            payload={
                            "query": _cursor_query(query), "baseline": baseline, "owner_type": owner_type,
                                "owner_id": owner_id, "offset": len(preview),
                                "limit": requested_evidence_limit,
                            },
                        )
                    return {
                        "owner_type": owner_type, "owner_id": owner_id,
                        "paths": [{"path": item["file_path"], "created_at": item["created_at"]} for item in preview],
                        "total": len(refs), "complete": len(refs) <= len(preview),
                        "next_cursor": next_evidence_cursor,
                        "scope": "all_saved_paths_for_owner",
                    }

                candidates.append({
                    "concept": {
                        "node_id": edge["source_id"], "name": edge["concept_name"],
                        "state": edge["state"], "lifecycle": lifecycle,
                        "evidence": evidence_preview("node", edge["source_id"], source_refs),
                        "freshness": node_fresh,
                    },
                    "mapping": {
                        "edge_id": edge["edge_id"], "target_id": edge["target_id"],
                        "target_path": edge["target_path"], "target_name": edge["target_name"],
                        "target_in_manifest": edge["target_path"] in files_by_path,
                        "roles": roles,
                        "evidence": evidence_preview("edge", edge["edge_id"], edge_refs),
                        "freshness": map_fresh,
                    },
                    "reasons": reasons,
                    "manual_review_required": True,
                    "automatic_action": None,
                    "next_action": "读取 Concept 与目标文件原文，并在有明确授权时单独决定是否修改映射。",
                })

            start = offset if cursor_token is not None else 0
            page = candidates[start:start + limit_value]
            end = start + len(page)
            next_cursor = None
            if end < len(candidates):
                next_cursor = cursor_from(
                    semantic, snapshot, kind="map_quality_audit",
                    payload={"query": _cursor_query(query), "baseline": baseline, "offset": end},
                )
            response = {
                "ok": True,
                "project_id": project_id,
                "effective_query": _public_query(query),
                "total_candidates": len(candidates),
                "reason_counts": reason_counts,
                "entries": page,
                "next_cursor": next_cursor,
                "complete": next_cursor is None,
                "truncated": False,
                "stop_reason": None if next_cursor is None else "page_limit",
                "totals_exact": True,
                "baseline": baseline,
                "read_only": True,
                "freshness_checked_this_call": False,
                "note": "角色、生命周期、Evidence 路径与 freshness 均是已存数据库事实；路径未做磁盘存在性或内容核验，freshness 只是最近已保存观察。",
            }
            while json_size(response) > MAX_OUTPUT_BYTES and response["entries"]:
                if len(response["entries"]) == 1:
                    return _failure(
                        project_id, "audit_item_too_large",
                        "单条候选或有效范围说明超过输出预算；请缩小目标 File/Concept 范围。",
                        complete=False, truncated=True, continuation_unavailable=True,
                    )
                response["entries"].pop()
                end -= 1
                next_cursor = None if end >= len(candidates) else cursor_from(
                    semantic, snapshot, kind="map_quality_audit",
                    payload={"query": _cursor_query(query), "baseline": baseline, "offset": end},
                )
                response.update(
                    next_cursor=next_cursor,
                    complete=next_cursor is None,
                    truncated=True,
                    stop_reason="output_budget",
                )
            if json_size(response) > MAX_OUTPUT_BYTES:
                return _failure(project_id, "audit_item_too_large", "单条审计候选超过输出预算；请按 Concept 或目标 File 缩小范围。", complete=False, truncated=True)
            return response
    except CursorTooLarge as exc:
        return _failure(project_id, "cursor_too_large", str(exc), complete=False, truncated=True, stop_reason="cursor_budget")
    except ReadBudgetExceeded as exc:
        return query_budget_error(project_id, exc.reason)
    except sqlite3.Error as exc:
        if any(reason in str(exc).casefold() for reason in ("interrupted", "locked", "busy")):
            return query_budget_error(project_id, "sqlite_budget")
        return _failure(project_id, "map_store_error", str(exc))
