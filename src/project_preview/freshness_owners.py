from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Any

from project_preview.page_contract import page_status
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


MAX_FRESHNESS_OWNER_PAGE = 20
_STATUSES = {"stale", "unknown", "unchecked", "fresh", "all"}
_OWNER_TYPES = {"node", "edge", "all"}
_FINGERPRINT_SQL = (
    "SELECT owner_type, owner_id, status, observed_at, stale_paths_json, checked_files, "
    "total_files, bytes_hashed, reason FROM ("
    "SELECT 'node' AS owner_type, node_id AS owner_id, status, observed_at, stale_paths_json, "
    "checked_files, total_files, bytes_hashed, reason FROM node_freshness WHERE project_id=? "
    "UNION ALL "
    "SELECT 'edge' AS owner_type, edge_id AS owner_id, status, observed_at, stale_paths_json, "
    "checked_files, total_files, bytes_hashed, reason FROM edge_freshness WHERE project_id=?"
    ") ORDER BY owner_type, owner_id"
)
_OWNERS_CTE = """
WITH raw_owners AS (
    SELECT 'node' AS owner_type, n.node_id AS owner_id, n.type AS node_type,
           n.name AS name, NULL AS relation, NULL AS source_id, NULL AS source_name,
           NULL AS target_id, NULL AS target_name,
           (SELECT COUNT(*) FROM node_evidence e
            WHERE e.project_id=n.project_id AND e.node_id=n.node_id) AS evidence_count,
           f.status AS saved_status, f.observed_at, f.stale_paths_json,
           f.checked_files, f.total_files, f.bytes_hashed, f.reason
    FROM map_nodes n
    LEFT JOIN node_freshness f ON f.project_id=n.project_id AND f.node_id=n.node_id
    WHERE n.project_id=? AND n.type IN ('Module','Concept')
    UNION ALL
    SELECT 'edge' AS owner_type, e.edge_id AS owner_id, NULL AS node_type,
           sn.name || ' —' || e.relation || '→ ' || tn.name AS name,
           e.relation, e.source_id, sn.name AS source_name, e.target_id, tn.name AS target_name,
           (SELECT COUNT(*) FROM edge_evidence ee
            WHERE ee.project_id=e.project_id AND ee.edge_id=e.edge_id) AS evidence_count,
           f.status AS saved_status, f.observed_at, f.stale_paths_json,
           f.checked_files, f.total_files, f.bytes_hashed, f.reason
    FROM map_edges e
    JOIN map_nodes sn ON sn.project_id=e.project_id AND sn.node_id=e.source_id
    JOIN map_nodes tn ON tn.project_id=e.project_id AND tn.node_id=e.target_id
    LEFT JOIN edge_freshness f ON f.project_id=e.project_id AND f.edge_id=e.edge_id
    WHERE e.project_id=? AND e.managed=0
), owners AS (
    SELECT *, CASE owner_type WHEN 'node' THEN 0 ELSE 1 END AS owner_rank,
           COALESCE(saved_status, 'unchecked') AS observation_status,
           CASE WHEN observed_at IS NOT NULL THEN 'latest_saved_observation'
                WHEN evidence_count=0 THEN 'no_evidence'
                ELSE 'never_checked' END AS observation_state
    FROM raw_owners
)
"""


def _fingerprint(rows: list[dict[str, Any]]) -> str:
    digest = hashlib.sha256()
    for row in rows:
        encoded = json.dumps(
            [row[key] for key in (
                "owner_type", "owner_id", "status", "observed_at", "stale_paths_json",
                "checked_files", "total_files", "bytes_hashed", "reason",
            )],
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        digest.update(len(encoded).to_bytes(8, "big"))
        digest.update(encoded)
    return digest.hexdigest()


def _owner_entry(row: dict[str, Any]) -> dict[str, Any]:
    evidence_count = int(row["evidence_count"])
    observed = row["observed_at"] is not None
    if observed:
        try:
            stale_paths = json.loads(row["stale_paths_json"] or "[]")
        except (TypeError, json.JSONDecodeError):
            stale_paths = []
        if not isinstance(stale_paths, list):
            stale_paths = []
        checked_files = int(row["checked_files"] or 0)
        total_files = int(row["total_files"] or 0)
        saved_observation_complete = row["reason"] is None and checked_files >= total_files
        reason = row["reason"]
    else:
        stale_paths = []
        checked_files = 0
        total_files = evidence_count
        saved_observation_complete = False
        reason = "no_evidence" if evidence_count == 0 else "not_checked"
    evidence_count_matches_observation = observed and total_files == evidence_count
    complete = (
        saved_observation_complete and evidence_count > 0
        and evidence_count_matches_observation
    )

    entry: dict[str, Any] = {
        "owner_type": row["owner_type"],
        "owner_id": row["owner_id"],
        "name": row["name"],
        "observation_status": row["observation_status"],
        "observation_state": row["observation_state"],
        "observed_at": row["observed_at"],
        "reason": reason,
        "checked_files": checked_files,
        "total_files": total_files,
        "complete": complete,
        "saved_observation_complete": saved_observation_complete,
        "evidence_count_matches_observation": evidence_count_matches_observation,
        "evidence_count": evidence_count,
        "has_evidence": evidence_count > 0,
        "current_evidence_state": "has_evidence" if evidence_count > 0 else "no_evidence",
        "observation_is_cached": True,
        "stale_paths": stale_paths,
    }
    if row["node_type"] is not None:
        entry["node_type"] = row["node_type"]
    if row["relation"] is not None:
        entry.update({
            "relation": row["relation"],
            "source_id": row["source_id"],
            "source_name": row["source_name"],
            "target_id": row["target_id"],
            "target_name": row["target_name"],
        })
    return entry


def list_freshness_owners(
    semantic_map: Any,
    project_id: str,
    *,
    observation_status: str | None = None,
    owner_type: str | None = None,
    limit: int | None = None,
    cursor: str | None = None,
) -> dict[str, Any]:
    """Read saved owner observations only; never read files or update freshness."""
    base = {"project_id": project_id}

    def invalid(code: str, message: str, **extra: Any) -> dict[str, Any]:
        return {"ok": False, **base, "error": code, "message": message, **extra}

    if project_id not in semantic_map.projects:
        return invalid("unknown_project", f"未配置 project_id：{project_id}")
    if observation_status is not None and observation_status not in _STATUSES:
        return invalid("invalid_input", "observation_status 必须是 stale、unknown、unchecked、fresh 或 all。")
    if owner_type is not None and owner_type not in _OWNER_TYPES:
        return invalid("invalid_input", "owner_type 必须是 node、edge 或 all。")
    if limit is not None and type(limit) is not int:
        return invalid("invalid_input", "limit 必须是正整数。")
    if cursor is not None and (
        not isinstance(cursor, str) or not cursor or len(cursor) > 8_192
    ):
        return invalid("invalid_input", "cursor 必须是最多 8192 字符的非空字符串。")

    provided = {
        "observation_status": observation_status,
        "owner_type": owner_type,
        "limit": limit,
    }
    try:
        with open_read_snapshot(semantic_map, project_id) as snapshot:
            if snapshot is None:
                return invalid("map_store_error", "项目或只读版本密钥不存在。")
            token = decode_cursor(semantic_map, snapshot, cursor, kind="list_freshness_owners") if cursor else None
            if cursor is not None and token is None:
                return invalid("invalid_cursor", "续页游标与此工具或项目不匹配；请从头查询。")

            if token is None:
                query = {
                    "observation_status": "all" if observation_status is None else observation_status,
                    "owner_type": "all" if owner_type is None else owner_type,
                    "limit": 20 if limit is None else limit,
                }
                after_rank, after_id = -1, ""
            else:
                query = {key: token.get(key) for key in provided}
                conflicts = [
                    name for name, value in provided.items()
                    if value is not None and token.get(name) != value
                ]
                if conflicts:
                    return invalid(
                        "invalid_cursor",
                        "续页参数与签名游标不一致：" + ", ".join(conflicts) +
                        "。省略这些参数以恢复原查询，或从头查询。",
                        conflicting_parameters=conflicts,
                    )
                after_rank, after_id = token.get("after_rank"), token.get("after_id")
                if (type(after_rank) is not int or after_rank not in {0, 1}
                        or not isinstance(after_id, str)):
                    return invalid("invalid_cursor", "freshness owner 游标位置无效；请从头查询。")

            if (query["observation_status"] not in _STATUSES
                    or query["owner_type"] not in _OWNER_TYPES
                    or type(query["limit"]) is not int
                    or not 1 <= query["limit"] <= MAX_FRESHNESS_OWNER_PAGE):
                return invalid("invalid_cursor" if token else "invalid_input", "owner 筛选或页大小无效；limit 必须为 1–20。")

            project_revision = int(snapshot.project["map_revision"])
            fingerprint_rows = snapshot.read_rows(_FINGERPRINT_SQL, (project_id, project_id))
            freshness_fingerprint = _fingerprint(fingerprint_rows)
            if token is not None:
                if token.get("map_revision") != project_revision:
                    return invalid(
                        "stale_cursor", "语义地图已变化；请从头查询 owner 列表。",
                        restart_required=True, change_reason="map_revision_changed",
                    )
                if token.get("freshness_fingerprint") != freshness_fingerprint:
                    return invalid(
                        "stale_cursor", "最近 freshness 观察已变化；请从头查询 owner 列表。",
                        restart_required=True, change_reason="freshness_observations_changed",
                    )

            status_filter = query["observation_status"]
            type_filter = query["owner_type"]
            owner_where = "1=1" if status_filter == "all" else "observation_status=?"
            type_where = "1=1" if type_filter == "all" else "owner_type=?"
            filters: list[Any] = []
            if status_filter != "all":
                filters.append(status_filter)
            if type_filter != "all":
                filters.append(type_filter)

            count = snapshot.read_one(
                _OWNERS_CTE +
                f"SELECT COUNT(*) AS total FROM owners WHERE {owner_where} AND {type_where}",
                (project_id, project_id, *filters),
            )
            if count is None:
                return invalid("map_store_error", "无法读取 freshness owner 总数。")
            total = int(count["total"])
            page_rows = snapshot.read_rows(
                _OWNERS_CTE +
                f"SELECT * FROM owners WHERE {owner_where} AND {type_where} "
                "AND (owner_rank>? OR (owner_rank=? AND owner_id>?)) "
                "ORDER BY owner_rank, owner_id LIMIT ?",
                (project_id, project_id, *filters, after_rank, after_rank, after_id, query["limit"] + 1),
            )
            has_more = len(page_rows) > query["limit"]
            entries = [_owner_entry(row) for row in page_rows[:query["limit"]]]
            response: dict[str, Any] = {
                "ok": True,
                **base,
                "effective_query": {
                    "observation_status": status_filter,
                    "owner_type": type_filter,
                    "limit": query["limit"],
                    "map_revision": project_revision,
                },
                "baseline": {
                    "map_revision": project_revision,
                    "freshness_fingerprint": freshness_fingerprint,
                    "observation_owner_count": len(fingerprint_rows),
                },
                "freshness_checked_this_call": False,
                "observation_is_cached": True,
                "total_owners": total,
                "returned_owners": len(entries),
                "entries": entries,
                "next_cursor": None,
                "output_limited": False,
            }
            while True:
                response["next_cursor"] = None
                response.pop("continuation_unavailable", None)
                if has_more and entries:
                    last = entries[-1]
                    response["next_cursor"] = cursor_from(
                        semantic_map,
                        snapshot,
                        kind="list_freshness_owners",
                        payload={
                            **query,
                            "map_revision": project_revision,
                            "freshness_fingerprint": freshness_fingerprint,
                            "after_rank": 0 if last["owner_type"] == "node" else 1,
                            "after_id": last["owner_id"],
                        },
                    )
                elif has_more:
                    response["continuation_unavailable"] = "no_progress_possible"
                response.update(page_status(
                    response["next_cursor"] is not None,
                    truncation_reason="output_budget" if response["output_limited"] or has_more and not entries else None,
                ))
                # Reserve space for the MCP layer's project-selection and read guidance.
                if json_size(response) <= MAX_OUTPUT_BYTES - 2_000:
                    break
                if not entries:
                    return query_budget_error(project_id, "output_budget")
                entries.pop()
                response["returned_owners"] = len(entries)
                response["output_limited"] = True
                has_more = True
            return response
    except CursorTooLarge:
        return query_budget_error(project_id, "cursor_budget")
    except ReadBudgetExceeded as exc:
        return query_budget_error(project_id, exc.reason)
    except sqlite3.OperationalError as exc:
        if "locked" in str(exc).casefold():
            return query_budget_error(project_id, "lock_wait_budget")
        return invalid("index_store_error", f"读取 freshness owner 列表失败：{exc}")
    except Exception as exc:
        return invalid("index_store_error", f"读取 freshness owner 列表失败：{exc}")
