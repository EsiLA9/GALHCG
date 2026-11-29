"""Read-only, bounded path-migration impact plans."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import stat
from datetime import datetime, timezone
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

MAX_MIGRATION_MOVES = 16
MAX_PLAN_PAGE = 20
MAX_EVIDENCE_PAGE = 10
EVIDENCE_PREVIEW_PATHS = 1
MAX_MOVE_INPUT_BYTES = 12 * 1024
MAX_DISK_COMPONENT_CHECKS = 1_024
MAX_DISK_PATH_OBSERVATIONS = 100


def _failure(project_id: str, code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "project_id": project_id, "error": code, "message": message, **extra}


def _normalize_moves(moves: Any) -> tuple[list[dict[str, str]] | None, str | None]:
    if type(moves) is not list or not 1 <= len(moves) <= MAX_MIGRATION_MOVES:
        return None, f"moves 必须是 1–{MAX_MIGRATION_MOVES} 项的数组。"
    normalized: list[dict[str, str]] = []
    for index, raw in enumerate(moves):
        if type(raw) is not dict or set(raw) - {"old_path", "new_path", "kind"}:
            return None, f"moves[{index}] 只能包含 old_path、new_path 和 kind。"
        kind = raw.get("kind", "file")
        if kind not in {"file", "directory"}:
            return None, f"moves[{index}].kind 必须为 file 或 directory。"
        try:
            old_path = ProjectFiles._normalise_relative(raw.get("old_path"), allow_root=False)
            new_path = ProjectFiles._normalise_relative(raw.get("new_path"), allow_root=False)
        except ToolFailure as exc:
            return None, f"moves[{index}] 路径无效：{exc.message}"
        normalized.append({"old_path": old_path, "new_path": new_path, "kind": kind})
    encoded = json.dumps(normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(encoded) > MAX_MOVE_INPUT_BYTES:
        return None, f"moves 编码超过 {MAX_MOVE_INPUT_BYTES} 字节；请拆成较小的只读计划。"
    return normalized, None


def _query_hash(moves: list[dict[str, str]]) -> str:
    encoded = json.dumps(moves, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _in_old_scope(path: str, move: dict[str, str]) -> bool:
    old_path = move["old_path"]
    if move["kind"] == "file":
        return path == old_path
    return path == old_path or path.startswith(old_path + "/")


def _rebase(path: str, move: dict[str, str]) -> str:
    old_path, new_path = move["old_path"], move["new_path"]
    if move["kind"] == "file":
        return new_path
    suffix = path[len(old_path):].lstrip("/")
    return new_path if not suffix else f"{new_path}/{suffix}"


def _disk_observation(project: ProjectFiles, path: str, expected_kind: str, snapshot: Any) -> dict[str, Any]:
    snapshot.check()
    try:
        canonical, absolute = project._path_for(path, allow_root=False)
    except ToolFailure as exc:
        snapshot.check()
        if exc.code == "not_found":
            try:
                ignored = project._is_ignored(path, is_dir=(expected_kind == "directory"))
                snapshot.check()
                if ignored:
                    return {"state": "ignored", "reason": "路径受项目或服务忽略规则排除。", "expected_kind": expected_kind}
            except (ToolFailure, OSError) as ignore_exc:
                snapshot.check()
                return {"state": "ignore_rules_unavailable", "reason": str(ignore_exc)[:300], "expected_kind": expected_kind}
            return {"state": "missing", "reason": exc.message, "expected_kind": expected_kind}
        return {"state": exc.code, "reason": exc.message, "expected_kind": expected_kind}
    snapshot.check()
    try:
        info = absolute.lstat()
    except FileNotFoundError:
        snapshot.check()
        return {"state": "missing", "reason": "路径当前不存在。", "expected_kind": expected_kind}
    except PermissionError:
        snapshot.check()
        return {"state": "unreadable", "reason": "无法检查路径元数据。", "expected_kind": expected_kind}
    except OSError as exc:
        snapshot.check()
        return {"state": "unreadable", "reason": str(exc)[:300], "expected_kind": expected_kind}
    snapshot.check()
    if project._is_reparse_or_symlink(info, absolute):
        snapshot.check()
        return {"state": "link_disallowed", "reason": "路径是链接或重解析点。", "expected_kind": expected_kind}
    snapshot.check()
    if stat.S_ISDIR(info.st_mode):
        actual_kind = "directory"
    elif stat.S_ISREG(info.st_mode):
        actual_kind = "file"
    else:
        actual_kind = "special"
    if actual_kind != expected_kind:
        return {"state": "wrong_type", "reason": f"预期 {expected_kind}，当前为 {actual_kind}。", "expected_kind": expected_kind, "actual_kind": actual_kind}
    try:
        ignored = project._is_ignored(canonical, is_dir=(actual_kind == "directory"))
        snapshot.check()
    except (ToolFailure, OSError) as exc:
        return {"state": "ignore_rules_unavailable", "reason": str(exc)[:300], "expected_kind": expected_kind, "actual_kind": actual_kind}
    if ignored:
        return {"state": "ignored", "reason": "路径受项目或服务忽略规则排除。", "expected_kind": expected_kind, "actual_kind": actual_kind}
    return {"state": f"{actual_kind}_present", "reason": None, "expected_kind": expected_kind, "actual_kind": actual_kind}


def _owner_label(owner_type: str, owner_id: str, nodes: dict[str, dict[str, Any]], edges: dict[str, dict[str, Any]]) -> dict[str, Any]:
    if owner_type == "node":
        owner = nodes.get(owner_id)
        if owner is None:
            return {"type": owner_type, "id": owner_id, "name": None, "lifecycle": None}
        return {"type": owner_type, "id": owner_id, "name": owner["name"], "node_type": owner["type"], "lifecycle": owner.get("lifecycle")}
    edge = edges.get(owner_id)
    if edge is None:
        return {"type": owner_type, "id": owner_id, "name": None, "relation": None}
    source = nodes.get(edge["source_id"], {})
    target = nodes.get(edge["target_id"], {})
    return {
        "type": owner_type, "id": owner_id,
        "name": f"{source.get('name', edge['source_id'])} → {target.get('name', edge['target_id'])}",
        "relation": edge["relation"], "source_id": edge["source_id"], "target_id": edge["target_id"],
    }


def _direct_relation(edge: dict[str, Any], nodes: dict[str, dict[str, Any]], file_node_ids: set[str], move_index: int, move: dict[str, str]) -> dict[str, Any]:
    affected = [node_id for node_id in (edge["source_id"], edge["target_id"])
                if nodes.get(node_id, {}).get("type") == "File" and node_id in file_node_ids]
    file_path = nodes.get(affected[0], {}).get("path") if affected else None
    raw_roles = edge.get("roles_json") or "[]"
    try:
        roles = json.loads(raw_roles)
    except (TypeError, ValueError, json.JSONDecodeError):
        roles = ["unspecified"]
    return {
        "kind": "direct_relation", "move_index": move_index,
        "old_path": file_path, "proposed_new_path": _rebase(file_path, move) if file_path else None,
        "edge_id": edge["edge_id"], "relation": edge["relation"],
        "source": {"id": edge["source_id"], "name": nodes.get(edge["source_id"], {}).get("name")},
        "target": {"id": edge["target_id"], "name": nodes.get(edge["target_id"], {}).get("name")},
        "maps_to_roles": roles if edge["relation"] == "maps_to" else None,
        "file_endpoints_affected": affected,
        "cascade_risk_if_file_node_removed": True,
        "disposition_required": "保留历史、移除导航或重建现行映射需由维护者逐项决定。",
    }


def _refresh_call(move: dict[str, str], old: bool) -> dict[str, Any]:
    path = move["old_path"] if old else move["new_path"]
    if move["kind"] == "directory":
        return {"directory": path, "include": None}
    parent = path.rpartition("/")[0]
    return {"directory": parent, "include": [path]}


def _summary_for_move(
    move_index: int,
    move: dict[str, str],
    all_moves: list[dict[str, str]],
    files: list[dict[str, Any]],
    selected_nodes: list[dict[str, Any]],
    selected_relations: list[dict[str, Any]],
    evidence_refs: list[tuple[str, dict[str, Any]]],
    project: ProjectFiles,
    snapshot: Any,
    manifest_paths: set[str],
    disk_observed_at: str,
    allow_disk_observation: bool,
) -> dict[str, Any]:
    snapshot.check()
    selected_files = [row for row in snapshot.iter_checked(files) if _in_old_scope(row["path"], move)]
    selected_file_paths = {row["path"] for row in snapshot.iter_checked(selected_nodes)}
    selected_refs = [
        (owner_type, row) for owner_type, row in snapshot.iter_checked(evidence_refs)
        if _in_old_scope(row["file_path"], move)
    ]
    by_relation: dict[str, int] = {}
    for edge in snapshot.iter_checked(selected_relations):
        by_relation[edge["relation"]] = by_relation.get(edge["relation"], 0) + 1
    evidence_owner_keys = {(kind, row["owner_id"]) for kind, row in snapshot.iter_checked(selected_refs)}
    evidence_paths = {row["file_path"] for _kind, row in snapshot.iter_checked(selected_refs)}
    if allow_disk_observation:
        snapshot.check()
        old_disk = _disk_observation(project, move["old_path"], move["kind"], snapshot)
        snapshot.check()
        new_disk = _disk_observation(project, move["new_path"], move["kind"], snapshot)
        snapshot.check()
    else:
        old_disk = {"state": "inspection_budget", "reason": "路径组件检查达到本次边界。", "expected_kind": move["kind"]}
        new_disk = dict(old_disk)
    old_duplicates = sum(item["old_path"] == move["old_path"] for item in snapshot.iter_checked(all_moves)) > 1
    new_duplicates = sum(item["new_path"] == move["new_path"] for item in snapshot.iter_checked(all_moves)) > 1
    blockers = []
    if old_duplicates:
        blockers.append("duplicate_old_path")
    if new_duplicates:
        blockers.append("duplicate_new_path")
    if new_disk["state"] in {"missing", "ignored", "link_disallowed", "unreadable", "wrong_type", "ignore_rules_unavailable"}:
        blockers.append(f"new_path_{new_disk['state']}")
    if old_disk["state"] == "missing":
        blockers.append("old_path_missing_on_disk_database_risks_still_listed")
    map_edges = by_relation.get("maps_to", 0)
    contains_edges = by_relation.get("contains", 0)
    other_edges = sum(value for relation, value in snapshot.iter_checked(by_relation.items()) if relation not in {"maps_to", "contains"})
    out_of_manifest_refs = sum(row["file_path"] not in manifest_paths for _kind, row in snapshot.iter_checked(selected_refs))
    file_entries = sum(row["type"] == "file" for row in snapshot.iter_checked(selected_files))
    directory_entries = sum(row["type"] == "directory" for row in snapshot.iter_checked(selected_files))
    unique_old_paths = {row["path"] for row in snapshot.iter_checked(selected_files)} | selected_file_paths | evidence_paths
    snapshot.check()
    cascaded_history_unknown = not selected_nodes and not selected_relations
    return {
        "move_index": move_index,
        "kind": move["kind"],
        "old_path": move["old_path"],
        "new_path": move["new_path"],
        "old_disk_state": old_disk,
        "new_disk_state": new_disk,
        "disk_observed_at": disk_observed_at,
        "manifest_expansion": {
            "file_entry_count": file_entries,
            "directory_entry_count": directory_entries,
            "file_node_count": len(selected_nodes),
            "relation_count": len(selected_relations),
            "evidence_reference_count": len(selected_refs),
            "evidence_owner_count": len(evidence_owner_keys),
            "unique_evidence_path_count": len(evidence_paths),
            "evidence_reference_outside_manifest_count": out_of_manifest_refs,
            "database_path_count": len(unique_old_paths),
            "expansion_complete": True,
        },
        "potential_file_cascade": {
            "file_nodes_at_risk": len(selected_nodes),
            "maps_to_edges": map_edges,
            "contains_edges": contains_edges,
            "other_direct_edges": other_edges,
            "other_direct_edge_counts_by_relation": {
                key: value for key, value in sorted(by_relation.items()) if key not in {"maps_to", "contains"}
            },
            "relationship_history_may_already_be_cascaded": cascaded_history_unknown,
            "note": (
                "当前数据库未保留该旧 File 节点或直接关系；若它们曾在刷新中级联删除，无法从当前地图恢复。"
                if cascaded_history_unknown else
                "File 节点移除可能级联删除列出的直接关系；maps_to、contains 与其他关系分开计数。"
            ),
        },
        "refresh_scopes": {"old": _refresh_call(move, True), "new": _refresh_call(move, False)},
        "blockers_or_stop_points": blockers,
        "human_disposition_required": True,
        "execution_performed": False,
    }


def plan_path_migration(
    semantic: Any,
    project_id: str,
    *,
    moves: Any,
    limit: int | None = None,
    cursor: str | None = None,
    evidence_cursor: str | None = None,
    evidence_limit: int | None = None,
) -> dict[str, Any]:
    """Inspect saved old-path risks and proposed new-path availability; never executes a migration."""
    if project_id not in semantic.projects:
        return _failure(project_id, "unknown_project", "未配置此项目。")
    normalized_moves, error = _normalize_moves(moves)
    if error:
        return _failure(project_id, "invalid_input", error)
    assert normalized_moves is not None
    move_hash = _query_hash(normalized_moves)
    effective_limit = 10 if limit is None else limit
    if type(effective_limit) is not int or not 1 <= effective_limit <= MAX_PLAN_PAGE:
        return _failure(project_id, "invalid_input", f"limit 必须是 1–{MAX_PLAN_PAGE} 的整数。")
    effective_evidence_limit = 5 if evidence_limit is None else evidence_limit
    if type(effective_evidence_limit) is not int or not 1 <= effective_evidence_limit <= MAX_EVIDENCE_PAGE:
        return _failure(project_id, "invalid_input", f"evidence_limit 必须是 1–{MAX_EVIDENCE_PAGE} 的整数。")
    if cursor is not None and evidence_cursor is not None:
        return _failure(project_id, "invalid_input", "impact cursor 与 evidence_cursor 不能同时指定。")

    project = semantic.projects[project_id]
    disk_observed_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    try:
        with open_read_snapshot(semantic, project_id) as snapshot:
            if snapshot is None:
                return _failure(project_id, "map_store_error", "地图数据库缺少版本密钥或项目记录。")
            baseline, base_rows = snapshot.baseline()
            offset = 0
            cursor_token = None
            evidence_token = None
            if cursor is not None:
                cursor_token = decode_cursor(semantic, snapshot, cursor, kind="path_migration_plan")
                if cursor_token is None:
                    return _failure(project_id, "invalid_cursor", "游标与工具或项目不匹配。")
                if cursor_token.get("move_hash") != move_hash:
                    return _failure(project_id, "invalid_cursor", "moves 与游标绑定输入不一致；续读需原样提供 moves。")
                if cursor_token.get("baseline") != baseline:
                    return _failure(project_id, "stale_cursor", "地图、清单、Evidence、观察或范围配置已变化；请重新生成计划。")
                if limit is not None and cursor_token.get("limit") != effective_limit:
                    return _failure(project_id, "invalid_cursor", "游标页大小与本次请求不一致。")
                offset = cursor_token.get("offset", -1)
                if type(offset) is not int or offset < 0:
                    return _failure(project_id, "invalid_cursor", "迁移计划游标位置无效。")
            elif evidence_cursor is not None:
                evidence_token = decode_cursor(semantic, snapshot, evidence_cursor, kind="path_migration_evidence")
                if evidence_token is None:
                    return _failure(project_id, "invalid_cursor", "Evidence 游标与工具或项目不匹配。")
                if evidence_token.get("move_hash") != move_hash:
                    return _failure(project_id, "invalid_cursor", "moves 与 Evidence 游标绑定输入不一致。")
                if evidence_token.get("baseline") != baseline:
                    return _failure(project_id, "stale_cursor", "地图、清单、Evidence 或范围配置已变化；请重新查询。")
                if evidence_limit is not None and evidence_token.get("limit") != effective_evidence_limit:
                    return _failure(project_id, "invalid_cursor", "Evidence 页大小与本次请求不一致。")

            nodes = snapshot.read_rows(
                "SELECT node_id,type,path,name,state,lifecycle FROM map_nodes WHERE project_id=? ORDER BY node_id",
                (project_id,),
            )
            node_by_id = {row["node_id"]: row for row in snapshot.iter_checked(nodes)}
            file_nodes = [row for row in snapshot.iter_checked(nodes) if row["type"] == "File"]
            relations = snapshot.read_rows(
                "SELECT edge_id,source_id,relation,target_id,roles_json FROM map_edges WHERE project_id=? ORDER BY edge_id",
                (project_id,),
            )
            edges_by_id = {row["edge_id"]: row for row in snapshot.iter_checked(relations)}
            manifest_files = base_rows["files"]
            manifest_paths = {row["path"] for row in snapshot.iter_checked(manifest_files)}
            evidence_refs: list[tuple[str, dict[str, Any]]] = []
            for row in snapshot.iter_checked(base_rows["node_evidence"]):
                evidence_refs.append(("node", {"owner_id": row["node_id"], **row}))
            for row in snapshot.iter_checked(base_rows["edge_evidence"]):
                evidence_refs.append(("edge", {"owner_id": row["edge_id"], **row}))

            file_node_ids = {row["node_id"] for row in snapshot.iter_checked(file_nodes)}
            relations_by_file_node: dict[str, dict[str, dict[str, Any]]] = {}
            for edge in snapshot.iter_checked(relations):
                for node_id in (edge["source_id"], edge["target_id"]):
                    if node_id in file_node_ids:
                        relations_by_file_node.setdefault(node_id, {})[edge["edge_id"]] = edge

            move_selections: list[tuple[list[dict[str, Any]], set[str], list[dict[str, Any]]]] = []
            for move in snapshot.iter_checked(normalized_moves):
                affected_nodes = [
                    row for row in snapshot.iter_checked(file_nodes)
                    if row.get("path") and _in_old_scope(row["path"], move)
                ]
                affected_ids = {row["node_id"] for row in snapshot.iter_checked(affected_nodes)}
                selected_by_id: dict[str, dict[str, Any]] = {}
                for file_node_id in snapshot.iter_checked(affected_ids):
                    for edge_id, edge in relations_by_file_node.get(file_node_id, {}).items():
                        snapshot.check()
                        selected_by_id[edge_id] = edge
                move_selections.append((affected_nodes, affected_ids, list(selected_by_id.values())))

            allow_disk_observation = sum(
                (item["old_path"].count("/") + item["new_path"].count("/") + 2)
                for item in normalized_moves
            ) <= MAX_DISK_COMPONENT_CHECKS
            summaries = []
            for i, move in enumerate(snapshot.iter_checked(normalized_moves)):
                snapshot.check()
                affected_nodes, _affected_ids, selected_relations = move_selections[i]
                summaries.append(_summary_for_move(
                    i, move, normalized_moves, manifest_files, affected_nodes, selected_relations,
                    evidence_refs, project, snapshot, manifest_paths, disk_observed_at,
                    allow_disk_observation=allow_disk_observation,
                ))
                snapshot.check()

            descendant_candidates: list[tuple[int, str, str]] = []
            for move_index, move in enumerate(snapshot.iter_checked(normalized_moves)):
                if move["kind"] != "directory":
                    continue
                old_paths = {
                    row["path"] for row in snapshot.iter_checked(manifest_files)
                    if row["type"] == "file" and _in_old_scope(row["path"], move)
                }
                old_paths.update(
                    row["path"] for row in snapshot.iter_checked(file_nodes)
                    if row.get("path") and _in_old_scope(row["path"], move)
                )
                old_paths.update(
                    row["file_path"] for _owner_type, row in snapshot.iter_checked(evidence_refs)
                    if _in_old_scope(row["file_path"], move)
                )
                snapshot.check()
                for old_path in snapshot.iter_checked(sorted(old_paths)):
                    descendant_candidates.append((move_index, old_path, _rebase(old_path, move)))
            disk_path_states: dict[tuple[int, str], dict[str, Any]] = {}
            root_component_checks = sum(
                len(item["old_path"].split("/")) + len(item["new_path"].split("/"))
                for item in normalized_moves
            )
            remaining_component_checks = max(0, MAX_DISK_COMPONENT_CHECKS - root_component_checks)
            for observation_index, (move_index, old_path, new_path) in enumerate(snapshot.iter_checked(descendant_candidates)):
                component_cost = len(new_path.split("/")) + 1
                if (not allow_disk_observation or observation_index >= MAX_DISK_PATH_OBSERVATIONS
                        or component_cost > remaining_component_checks):
                    state = {
                        "state": "inspection_budget", "reason": "候选新文件路径超过本次磁盘元数据观察预算。",
                        "expected_kind": "file",
                    }
                else:
                    state = _disk_observation(project, new_path, "file", snapshot)
                    remaining_component_checks -= component_cost
                disk_path_states[(move_index, old_path)] = state
            states_by_move: dict[int, list[str]] = {index: [] for index in range(len(normalized_moves))}
            for move_index, old_path, _new_path in snapshot.iter_checked(descendant_candidates):
                states_by_move[move_index].append(disk_path_states[(move_index, old_path)]["state"])
            for summary in snapshot.iter_checked(summaries):
                move_index = summary["move_index"]
                candidates = states_by_move[move_index]
                states = candidates
                missing_count = sum(state == "missing" for state in states)
                ignored_count = sum(state == "ignored" for state in states)
                wrong_type_count = sum(state == "wrong_type" for state in states)
                link_disallowed_count = sum(state == "link_disallowed" for state in states)
                unreadable_count = sum(state in {"unreadable", "ignore_rules_unavailable", "inspection_budget"} for state in states)
                unchecked_count = sum(state == "inspection_budget" for state in states)
                summary["proposed_descendant_disk_observation"] = {
                    "candidate_file_count": len(candidates),
                    "checked_file_count": len(candidates) - unchecked_count,
                    "missing_file_count": missing_count,
                    "ignored_file_count": ignored_count,
                    "wrong_type_file_count": wrong_type_count,
                    "link_disallowed_file_count": link_disallowed_count,
                    "unreadable_or_unavailable_file_count": unreadable_count,
                    "unchecked_file_count": unchecked_count,
                    "complete": unchecked_count == 0,
                    "observed_at": disk_observed_at,
                }
                summary["manifest_expansion"]["new_descendant_observations_complete"] = unchecked_count == 0
                if missing_count:
                    summary["blockers_or_stop_points"].append("new_descendant_file_missing")
                if ignored_count:
                    summary["blockers_or_stop_points"].append("new_descendant_file_ignored")
                if wrong_type_count:
                    summary["blockers_or_stop_points"].append("new_descendant_file_wrong_type")
                if link_disallowed_count:
                    summary["blockers_or_stop_points"].append("new_descendant_file_link_disallowed")
                if unreadable_count:
                    summary["blockers_or_stop_points"].append("new_descendant_file_state_unavailable")
                if unchecked_count:
                    summary["blockers_or_stop_points"].append("new_descendant_disk_observation_incomplete")

            impacts: list[dict[str, Any]] = []
            owner_groups: dict[tuple[int, str, str], list[dict[str, Any]]] = {}
            for move_index, move in enumerate(snapshot.iter_checked(normalized_moves)):
                affected_file_nodes, affected_file_ids, affected_relations = move_selections[move_index]
                node_id_by_path = {row["path"]: row["node_id"] for row in snapshot.iter_checked(affected_file_nodes)}
                for row in snapshot.iter_checked(manifest_files):
                    if _in_old_scope(row["path"], move):
                        proposed_path = _rebase(row["path"], move)
                        impacts.append({
                            "kind": "manifest_entry", "move_index": move_index,
                            "entry_type": row["type"], "old_path": row["path"],
                            "proposed_new_path": proposed_path,
                            "proposed_new_disk_state": (
                                disk_path_states.get((move_index, row["path"]))
                                if row["type"] == "file" and move["kind"] == "directory"
                                else summaries[move_index]["new_disk_state"]
                            ),
                            "file_node_id": node_id_by_path.get(row["path"]),
                        })
                for edge in snapshot.iter_checked(affected_relations):
                    affected_endpoints = [node_id for node_id in (edge["source_id"], edge["target_id"]) if node_id in affected_file_ids]
                    if affected_endpoints:
                        relation_impact = _direct_relation(edge, node_by_id, affected_file_ids, move_index, move)
                        relation_impact["proposed_new_disk_state"] = (
                            disk_path_states.get((move_index, relation_impact["old_path"]))
                            if move["kind"] == "directory" else summaries[move_index]["new_disk_state"]
                        )
                        impacts.append(relation_impact)
                for owner_type, row in snapshot.iter_checked(evidence_refs):
                    if _in_old_scope(row["file_path"], move):
                        owner_groups.setdefault((move_index, owner_type, row["owner_id"]), []).append(row)

            for (move_index, owner_type, owner_id), refs in snapshot.iter_checked(owner_groups.items()):
                move = normalized_moves[move_index]
                snapshot.check()
                refs.sort(key=lambda item: item["file_path"])
                snapshot.check()
                preview = refs[:EVIDENCE_PREVIEW_PATHS]
                next_evidence_cursor = None
                if len(refs) > len(preview):
                    next_evidence_cursor = cursor_from(
                        semantic, snapshot, kind="path_migration_evidence",
                        payload={
                            "move_hash": move_hash, "baseline": baseline,
                            "move_index": move_index, "owner_type": owner_type,
                            "owner_id": owner_id, "offset": len(preview),
                            "limit": effective_evidence_limit,
                        },
                    )
                impacts.append({
                    "kind": "evidence_owner", "move_index": move_index,
                    "old_path_scope": move["old_path"],
                    "proposed_new_path_scope": move["new_path"],
                    "owner": _owner_label(owner_type, owner_id, node_by_id, edges_by_id),
                    "evidence_paths": [{
                        "path": row["file_path"], "proposed_new_path": _rebase(row["file_path"], move),
                        "in_manifest": row["file_path"] in manifest_paths,
                        "proposed_new_disk_state": (
                            disk_path_states.get((move_index, row["file_path"]))
                            if move["kind"] == "directory" else summaries[move_index]["new_disk_state"]
                        ),
                    } for row in snapshot.iter_checked(preview)],
                    "evidence_reference_count_in_scope": len(refs),
                    "evidence_complete": len(refs) <= len(preview),
                    "evidence_next_cursor": next_evidence_cursor,
                    "evidence_scope": "all saved owner Evidence paths under old path prefix, including paths absent from the manifest",
                })

            snapshot.check()
            impacts.sort(key=lambda item: (
                item["move_index"], item.get("old_path") or item.get("old_path_scope") or "",
                {"manifest_entry": 0, "direct_relation": 1, "evidence_owner": 2}.get(item["kind"], 3),
                item.get("edge_id") or item.get("owner", {}).get("id", ""),
            ))
            snapshot.check()

            if evidence_token is not None:
                owner_type = evidence_token.get("owner_type")
                owner_id = evidence_token.get("owner_id")
                move_index = evidence_token.get("move_index")
                evidence_offset = evidence_token.get("offset")
                page_size = evidence_token.get("limit")
                if (owner_type not in {"node", "edge"} or not isinstance(owner_id, str)
                        or type(move_index) is not int or not 0 <= move_index < len(normalized_moves)
                        or type(evidence_offset) is not int or evidence_offset < 0 or type(page_size) is not int):
                    return _failure(project_id, "invalid_cursor", "Evidence 游标内容无效。")
                move = normalized_moves[move_index]
                domain = "node_evidence" if owner_type == "node" else "edge_evidence"
                key = "node_id" if owner_type == "node" else "edge_id"
                refs = [row for row in snapshot.iter_checked(base_rows[domain]) if row[key] == owner_id and _in_old_scope(row["file_path"], move)]
                refs.sort(key=lambda row: row["file_path"])
                snapshot.check()
                page = refs[evidence_offset:evidence_offset + page_size]
                end = evidence_offset + len(page)
                next_cursor = None
                if end < len(refs):
                    next_cursor = cursor_from(
                        semantic, snapshot, kind="path_migration_evidence",
                        payload={
                            "move_hash": move_hash, "baseline": baseline,
                            "move_index": move_index, "owner_type": owner_type,
                            "owner_id": owner_id, "offset": end, "limit": page_size,
                        },
                    )
                response = {
                    "ok": True, "project_id": project_id, "plan_only": True,
                    "execution_performed": False, "requires_explicit_execution": True,
                    "disk_observation": {"observed_at": disk_observed_at, "snapshot": False},
                    "owner": _owner_label(owner_type, owner_id, node_by_id, edges_by_id),
                    "move": normalized_moves[move_index],
                    "evidence_paths": [{"path": row["file_path"], "created_at": row["created_at"], "in_manifest": row["file_path"] in manifest_paths} for row in snapshot.iter_checked(page)],
                    "evidence_page": {"offset": evidence_offset, "limit": page_size, "total": len(refs), "next_cursor": next_cursor, "complete": next_cursor is None},
                    "baseline": baseline,
                    "note": "只读 owner Evidence 分页；磁盘状态是当前调用观察，未读取内容、未刷新清单或写入地图。",
                }
                return _fit_evidence_page(project_id, response, page, refs, evidence_offset, page_size, semantic, snapshot, baseline, move_hash, move_index, owner_type, owner_id)

            start = offset if cursor_token is not None else 0
            page = impacts[start:start + effective_limit]
            end = start + len(page)
            next_cursor = None
            if end < len(impacts):
                next_cursor = cursor_from(
                    semantic, snapshot, kind="path_migration_plan",
                    payload={"move_hash": move_hash, "baseline": baseline, "offset": end, "limit": effective_limit},
                )
            incomplete_owner_pages = sum(
                1 for item in snapshot.iter_checked(impacts)
                if item["kind"] == "evidence_owner" and not item["evidence_complete"]
            )
            response = {
                "ok": True, "project_id": project_id,
                "plan_only": True, "execution_performed": False, "requires_explicit_execution": True,
                "moves": summaries,
                "impacts": page,
                "impact_total": len(impacts),
                "next_cursor": next_cursor,
                "complete": next_cursor is None,
                "truncated": False,
                "stop_reason": None if next_cursor is None else "page_limit",
                "directory_expansion_complete": True,
                "disk_observations_complete": all(
                    item["proposed_descendant_disk_observation"]["complete"] for item in summaries
                ),
                "incomplete_owner_evidence_page_count": incomplete_owner_pages,
                "all_evidence_complete": incomplete_owner_pages == 0,
                "review_complete": next_cursor is None and incomplete_owner_pages == 0 and all(
                    item["proposed_descendant_disk_observation"]["complete"] for item in summaries
                ),
                "baseline": baseline,
                "disk_observation": {
                    "observed_at": disk_observed_at, "snapshot": False,
                    "candidate_file_path_count": len(descendant_candidates),
                    "file_path_observation_limit": MAX_DISK_PATH_OBSERVATIONS,
                    "component_check_limit": MAX_DISK_COMPONENT_CHECKS,
                    "descendant_observations_complete": all(
                        item["proposed_descendant_disk_observation"]["complete"] for item in summaries
                    ),
                    "note": "输入旧/新路径及展开出的候选文件仅检查元数据、类型和忽略状态；磁盘可在后续分页间变化，清单baseline不证明磁盘一致。",
                },
                "ordered_steps": [
                    {"step": 1, "action": "在任何可能删除旧 File 的刷新之前，完整读取所有 impacts 与每个 owner Evidence 页。"},
                    {"step": 2, "action": "确认旧/新路径范围、逐个新文件存在性和忽略状态；缺失、忽略或未检查项先停下处理。"},
                    {"step": 3, "action": "先落盘迁移涉及的文档与索引修改，使后续直接 owner 复核能够覆盖最终文本。"},
                    {"step": 4, "action": "仅在确需发现新增/删除文件时分别刷新旧、新目录；单文件用父目录加根相对 include。"},
                    {"step": 5, "action": "调用 resolve_paths 解析新 File ID，再用 preview 重新读取内容并取得新 version_token。"},
                    {"step": 6, "action": "人工决定历史保留、移除导航或重建现行映射；纯 upsert 复用 plan_map_updates，并逐批完整 dry-run 后单独提交。"},
                    {"step": 7, "action": "对本次直接修改的源码、测试、文档和索引路径运行 review_changes；逐项处理owner并回读预期关系。"},
                ],
                "note": "这是只读风险盘点，不执行刷新、删除或地图更新，也不是正式提交许可。complete 只表示当前 impacts 页结束；all_evidence_complete 与 review_complete 还受每个 owner 的独立 Evidence 页和磁盘路径观察边界影响。若旧 File 已被删除，数据库无法恢复已级联移除的关系；仍会列出数据库保留的历史 Evidence。",
            }
            while json_size(response) > MAX_OUTPUT_BYTES and response["impacts"]:
                if len(response["impacts"]) == 1:
                    return _failure(project_id, "migration_item_too_large", "单条迁移影响或范围摘要超过输出预算；请拆分 moves 或减小目录范围。", complete=False, truncated=True, continuation_unavailable=True)
                response["impacts"].pop()
                end -= 1
                next_cursor = None if end >= len(impacts) else cursor_from(
                    semantic, snapshot, kind="path_migration_plan",
                    payload={"move_hash": move_hash, "baseline": baseline, "offset": end, "limit": effective_limit},
                )
                response.update(next_cursor=next_cursor, complete=next_cursor is None, truncated=True, stop_reason="output_budget", review_complete=False)
            if json_size(response) > MAX_OUTPUT_BYTES:
                return _failure(project_id, "migration_summary_too_large", "迁移范围摘要超过输出预算；请减少 moves 数量或路径长度。", complete=False, truncated=True, continuation_unavailable=True)
            return response
    except CursorTooLarge as exc:
        return _failure(project_id, "cursor_too_large", str(exc), complete=False, truncated=True, continuation_unavailable=True)
    except ReadBudgetExceeded as exc:
        return query_budget_error(project_id, exc.reason)
    except sqlite3.Error as exc:
        if any(reason in str(exc).casefold() for reason in ("interrupted", "locked", "busy")):
            return query_budget_error(project_id, "sqlite_budget")
        return _failure(project_id, "map_store_error", str(exc))


def _fit_evidence_page(
    project_id: str,
    response: dict[str, Any],
    page: list[dict[str, Any]],
    refs: list[dict[str, Any]],
    offset: int,
    page_size: int,
    semantic: Any,
    snapshot: Any,
    baseline: dict[str, Any],
    move_hash: str,
    move_index: int,
    owner_type: str,
    owner_id: str,
) -> dict[str, Any]:
    while json_size(response) > MAX_OUTPUT_BYTES and response["evidence_paths"]:
        if len(response["evidence_paths"]) == 1:
            return _failure(project_id, "migration_evidence_item_too_large", "单条 Evidence 路径超过输出预算。", complete=False, truncated=True, continuation_unavailable=True)
        response["evidence_paths"].pop()
    end = offset + len(response["evidence_paths"])
    next_cursor = None if end >= len(refs) else cursor_from(
        semantic, snapshot, kind="path_migration_evidence",
        payload={"move_hash": move_hash, "baseline": baseline, "move_index": move_index,
                 "owner_type": owner_type, "owner_id": owner_id, "offset": end, "limit": page_size},
    )
    response["evidence_page"].update(next_cursor=next_cursor, complete=next_cursor is None)
    if json_size(response) > MAX_OUTPUT_BYTES:
        return _failure(project_id, "migration_evidence_item_too_large", "Evidence 响应超过输出预算。", complete=False, truncated=True, continuation_unavailable=True)
    return response
