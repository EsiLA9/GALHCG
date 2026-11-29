"""Read-only batching plans for semantic-map upserts.

Planning checks graph structure only. It deliberately does not read source
contents or validate file-version tokens; every returned batch still requires
the regular update_map dry run immediately before submission.
"""

from __future__ import annotations

from project_preview.response_profile import output_json_size, response_for_budget

import json
import os
import sqlite3
import time
from typing import Any

from project_preview.filesystem import ToolFailure
from project_preview.semantic_map import (
    MAX_DELETE_EDGES,
    MAX_DELETE_NODES,
    MAX_EVIDENCE_REFERENCES,
    MAX_MAP_OUTPUT_BYTES,
    MAX_UPSERT_EDGES,
    MAX_UPSERT_NODES,
    MapFailure,
    SemanticMap,
    VERSION_TOKEN_RE,
)


MAX_PLAN_NODE_OPERATIONS = 500
MAX_PLAN_EDGE_OPERATIONS = 1_000
MAX_PLAN_INPUT_BYTES = 256_000
MAX_PLAN_GRAPH_ROWS = 100_000
MAX_PLAN_SECONDS = 2.0
_FETCH_ROWS = 1_000
_ERROR_SAMPLE_LIMIT = 50


def plan_map_updates(
    semantic: SemanticMap,
    project_id: str,
    *,
    upsert_nodes: Any = None,
    upsert_edges: Any = None,
    delete_node_ids: Any = None,
    delete_edges: Any = None,
) -> dict[str, Any]:
    """Return a deterministic, non-mutating plan for complete upsert input.

    The planner keeps node and edge operations indivisible and preserves the
    original index from each input array. It accepts deletes only as empty or
    omitted arrays so it can identify them explicitly without attempting to
    reorder destructive operations.
    """
    started = time.monotonic()
    deadline = started + MAX_PLAN_SECONDS
    project = semantic.projects.get(project_id)
    if project is None:
        return _failure(
            project_id, MapFailure("unknown_project", f"未配置 project_id：{project_id}")
        )

    delete_error = _validate_delete_arrays(delete_node_ids, delete_edges)
    if delete_error is not None:
        return _failure(project_id, delete_error)

    node_inputs, node_error = _input_array(upsert_nodes, "upsert_nodes")
    if node_error is not None:
        return _failure(project_id, node_error)
    edge_inputs, edge_error = _input_array(upsert_edges, "upsert_edges")
    if edge_error is not None:
        return _failure(project_id, edge_error)
    assert node_inputs is not None and edge_inputs is not None

    if len(node_inputs) > MAX_PLAN_NODE_OPERATIONS:
        return _failure(
            project_id,
            MapFailure(
                "plan_input_limit",
                f"规划最多接受 {MAX_PLAN_NODE_OPERATIONS} 个节点 upsert。",
                operation="upsert_nodes", operation_count=len(node_inputs),
                operation_limit=MAX_PLAN_NODE_OPERATIONS,
            ),
        )
    if len(edge_inputs) > MAX_PLAN_EDGE_OPERATIONS:
        return _failure(
            project_id,
            MapFailure(
                "plan_input_limit",
                f"规划最多接受 {MAX_PLAN_EDGE_OPERATIONS} 条边 upsert。",
                operation="upsert_edges", operation_count=len(edge_inputs),
                operation_limit=MAX_PLAN_EDGE_OPERATIONS,
            ),
        )

    request = {"upsert_nodes": node_inputs, "upsert_edges": edge_inputs}
    input_bytes, size_error = _bounded_json_size(request, MAX_PLAN_INPUT_BYTES, deadline)
    if size_error == "time":
        return _failure(project_id, _time_budget_failure())
    if size_error == "encoding":
        return _failure(
            project_id,
            MapFailure("invalid_input", "规划输入必须是可序列化的 JSON 值。"),
        )
    if size_error == "limit":
        return _failure(
            project_id,
            MapFailure(
                "plan_input_budget",
                f"规划输入超过 {MAX_PLAN_INPUT_BYTES} 字节上限。",
                input_byte_limit=MAX_PLAN_INPUT_BYTES,
                input_bytes_at_least=MAX_PLAN_INPUT_BYTES + 1,
            ),
        )
    assert input_bytes is not None

    try:
        nodes = _parse_items(
            node_inputs, "upsert_nodes", MAX_PLAN_NODE_OPERATIONS,
            SemanticMap._parse_node, deadline,
        )
        edges = _parse_items(
            edge_inputs, "upsert_edges", MAX_PLAN_EDGE_OPERATIONS,
            SemanticMap._parse_edge, deadline,
        )
        _reject_duplicate_identities(nodes, edges)
        _validate_evidence_shape(nodes, "upsert_nodes", project, deadline)
        _validate_evidence_shape(edges, "upsert_edges", project, deadline)
        conflict = _check_upsert_delete_conflicts(
            nodes, edges, delete_node_ids, delete_edges,
        )
        if conflict is not None:
            raise conflict
        delete_block = _block_deletes(delete_node_ids, delete_edges)
        if delete_block is not None:
            raise delete_block
        if time.monotonic() >= deadline:
            raise _time_budget_failure()

        snapshot = _read_snapshot(semantic, project_id, deadline)
        if isinstance(snapshot, MapFailure):
            raise snapshot
        revision, node_rows, edge_rows = snapshot

        shadow = sqlite3.connect(":memory:")
        shadow.row_factory = sqlite3.Row
        shadow.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1_000)
        try:
            _create_shadow(shadow)
            _load_shadow(shadow, node_rows, edge_rows)
            _check_contains_cycles(shadow, project_id, [])
            _apply_nodes(shadow, project_id, nodes)
            _apply_edges(shadow, project_id, edges)
            _check_contains_cycles(shadow, project_id, edges)
            SemanticMap._check_proposal_lifecycles(shadow, project_id)

            node_batches = _partition(nodes, MAX_UPSERT_NODES)
            edge_batches = _partition(edges, MAX_UPSERT_EDGES)
            node_batch_for_id = {
                operation["id"]: batch_index
                for batch_index, batch in enumerate(node_batches)
                for operation in batch
            }
            snapshot_node_ids = {row["node_id"] for row in node_rows}

            # Rebuild the same in-memory snapshot, then validate the precise
            # intermediate states produced by the plan.
            shadow.execute("DELETE FROM map_edges")
            shadow.execute("DELETE FROM map_nodes")
            _load_shadow(shadow, node_rows, edge_rows)
            batches: list[dict[str, Any]] = []
            for batch_index, batch in enumerate(node_batches):
                _apply_nodes(shadow, project_id, batch)
                _check_contains_cycles(shadow, project_id, [])
                SemanticMap._check_proposal_lifecycles(shadow, project_id)
                batches.append(_batch_record(
                    len(batches), batch, [], "upsert_nodes",
                    depends_on_batches=[],
                ))
                if time.monotonic() >= deadline:
                    raise _time_budget_failure()

            for batch in edge_batches:
                _apply_edges(shadow, project_id, batch)
                _check_contains_cycles(shadow, project_id, batch)
                SemanticMap._check_proposal_lifecycles(shadow, project_id)
                edge_dependencies = sorted({
                    node_batch_for_id[node_id]
                    for edge in batch
                    for node_id in (edge["source_id"], edge["target_id"])
                    if node_id in node_batch_for_id and node_id not in snapshot_node_ids
                })
                batches.append(_batch_record(
                    len(batches), [], batch, "upsert_edges",
                    depends_on_batches=edge_dependencies,
                ))
                if time.monotonic() >= deadline:
                    raise _time_budget_failure()

            evidence_references = sum(len(item["evidence"]) for item in [*nodes, *edges])
            unique_paths = len(_unique_evidence_paths([*nodes, *edges]))
            elapsed_ms = max(0, int((time.monotonic() - started) * 1000))
            if time.monotonic() >= deadline:
                raise _time_budget_failure()
            result = {
                "ok": True,
                "project_id": project_id,
                "map_revision": revision,
                "plan_complete": True,
                "structure_complete": True,
                "evidence_verified": False,
                "operation_counts": {
                    "upsert_nodes": len(nodes), "upsert_edges": len(edges),
                    "delete_node_ids": 0, "delete_edges": 0,
                },
                "evidence_references": evidence_references,
                "unique_paths": unique_paths,
                "input_bytes": input_bytes,
                "limits": {
                    "upsert_nodes_per_batch": MAX_UPSERT_NODES,
                    "upsert_edges_per_batch": MAX_UPSERT_EDGES,
                    "evidence_references_per_batch": MAX_EVIDENCE_REFERENCES,
                    "input_nodes": MAX_PLAN_NODE_OPERATIONS,
                    "input_edges": MAX_PLAN_EDGE_OPERATIONS,
                    "input_bytes": MAX_PLAN_INPUT_BYTES,
                    "snapshot_rows": MAX_PLAN_GRAPH_ROWS,
                    "planning_time_ms": int(MAX_PLAN_SECONDS * 1000),
                    "output_bytes": MAX_MAP_OUTPUT_BYTES,
                },
                "validation_work": {
                    "snapshot_nodes": len(node_rows),
                    "snapshot_edges": len(edge_rows),
                    "snapshot_rows": len(node_rows) + len(edge_rows),
                    "elapsed_ms": elapsed_ms,
                    "source_bytes_hashed": 0,
                },
                "batches": batches,
                "next_step": "对每批原始操作单独调用 update_map(dry_run=true)，再提交通过的批次。",
            }
            output_size, output_error = _bounded_json_size(response_for_budget(result), MAX_MAP_OUTPUT_BYTES, deadline)
            if output_error == "time":
                raise _time_budget_failure()
            if output_error == "limit":
                return _failure(
                    project_id,
                    MapFailure(
                        "plan_output_budget",
                        "规划结果超过输出预算；未返回不完整计划。",
                        output_byte_limit=MAX_MAP_OUTPUT_BYTES,
                    ),
                )
            if output_error == "encoding" or output_size is None:
                return _failure(
                    project_id,
                    MapFailure("invalid_input", "规划结果无法序列化为 JSON。"),
                )
            return result
        finally:
            shadow.close()
    except MapFailure as exc:
        return _failure(project_id, exc)
    except sqlite3.Error as exc:
        if time.monotonic() >= deadline or "interrupt" in str(exc).casefold():
            return _failure(project_id, _time_budget_failure())
        return _failure(
            project_id,
            MapFailure("map_store_error", "读取或模拟语义图结构失败。"),
        )


def _input_array(value: Any, operation: str) -> tuple[list[Any] | None, MapFailure | None]:
    if value is None:
        return [], None
    if type(value) is not list:
        return None, MapFailure("invalid_input", f"{operation} 必须是数组。", operation=operation)
    return value, None


def _validate_delete_arrays(delete_node_ids: Any, delete_edges: Any) -> MapFailure | None:
    for operation, value, maximum in (
        ("delete_node_ids", delete_node_ids, MAX_DELETE_NODES),
        ("delete_edges", delete_edges, MAX_DELETE_EDGES),
    ):
        if value is None:
            continue
        if type(value) is not list:
            return MapFailure("invalid_input", f"{operation} 必须是数组。", operation=operation)
        if len(value) > maximum:
            return MapFailure(
                "invalid_input", f"{operation} 最多接受 {maximum} 项。",
                operation=operation, operation_count=len(value), operation_limit=maximum,
            )
    return None


def _check_upsert_delete_conflicts(
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    delete_node_ids: Any,
    delete_edges: Any,
) -> MapFailure | None:
    node_indices = {node["id"]: node["_index"] for node in nodes}
    for index, node_id in enumerate(delete_node_ids or []):
        if isinstance(node_id, str) and node_id in node_indices:
            return MapFailure(
                "conflicting_node_operations",
                "同一节点不能同时 upsert 和 delete。",
                operation="delete_node_ids", index=index, upsert_index=node_indices[node_id],
            )

    edge_indices = {
        (edge["source_id"], edge["relation"], edge["target_id"]): edge["_index"]
        for edge in edges
    }
    for index, raw_edge in enumerate(delete_edges or []):
        try:
            edge = SemanticMap._parse_edge(raw_edge, deleting=True)
        except MapFailure as exc:
            exc.details.update(operation="delete_edges", index=index)
            return exc
        key = (edge["source_id"], edge["relation"], edge["target_id"])
        if key in edge_indices:
            return MapFailure(
                "conflicting_edge_operations",
                "同一关系不能同时 upsert 和 delete。",
                operation="delete_edges", index=index, upsert_index=edge_indices[key],
            )
    return None


def _block_deletes(delete_node_ids: Any, delete_edges: Any) -> MapFailure | None:
    for operation, value in (
        ("delete_node_ids", delete_node_ids),
        ("delete_edges", delete_edges),
    ):
        if value:
            return MapFailure(
                "planner_delete_unsupported",
                "当前批次规划仅支持纯 upsert；delete 操作未被重排或修改。",
                operation=operation,
                operation_count=len(value),
                blocked_indices=list(range(min(len(value), _ERROR_SAMPLE_LIMIT))),
                blocked_indices_complete=len(value) <= _ERROR_SAMPLE_LIMIT,
            )
    return None


def _bounded_json_size(
    value: Any, byte_limit: int, deadline: float,
) -> tuple[int | None, str | None]:
    encoder = json.JSONEncoder(ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    total = 0
    try:
        for chunk in encoder.iterencode(value):
            if time.monotonic() >= deadline:
                return None, "time"
            total += len(chunk.encode("utf-8"))
            if total > byte_limit:
                return None, "limit"
    except (TypeError, ValueError, UnicodeEncodeError, RecursionError):
        return None, "encoding"
    return total, None


def _parse_items(
    values: list[Any], operation: str, maximum: int, parser, deadline: float,
) -> list[dict[str, Any]]:
    parsed: list[dict[str, Any]] = []
    for index, raw in enumerate(values):
        if time.monotonic() >= deadline:
            raise _time_budget_failure()
        try:
            item = parser(raw)
        except MapFailure as exc:
            exc.details.update(operation=operation, index=index)
            raise
        item["_index"] = index
        parsed.append(item)
    if len(parsed) > maximum:
        raise MapFailure("plan_input_limit", f"{operation} 超出规划输入上限。", operation=operation)
    return parsed


def _reject_duplicate_identities(
    nodes: list[dict[str, Any]], edges: list[dict[str, Any]],
) -> None:
    seen_nodes: dict[str, int] = {}
    for node in nodes:
        node_id = node["id"]
        if node_id in seen_nodes:
            raise MapFailure(
                "duplicate_node_operation", "完整输入重复操作了同一节点；未合并或丢弃操作。",
                operation="upsert_nodes", index=node["_index"], duplicate_of_index=seen_nodes[node_id],
            )
        seen_nodes[node_id] = node["_index"]

    seen_edges: dict[tuple[str, str, str], int] = {}
    for edge in edges:
        key = (edge["source_id"], edge["relation"], edge["target_id"])
        if key in seen_edges:
            raise MapFailure(
                "duplicate_edge", "完整输入重复操作了同一关系；未合并或丢弃操作。",
                operation="upsert_edges", index=edge["_index"], duplicate_of_index=seen_edges[key],
            )
        seen_edges[key] = edge["_index"]


def _validate_evidence_shape(
    operations: list[dict[str, Any]], operation: str, project, deadline: float,
) -> None:
    """Validate bounded Evidence syntax without checking a file or token freshness."""
    for owner in operations:
        normalized_paths: set[str] = set()
        normalized: list[str] = []
        for evidence_index, item in enumerate(owner["evidence"]):
            if time.monotonic() >= deadline:
                raise _time_budget_failure()
            if not isinstance(item, dict) or set(item) != {"path", "version_token"}:
                raise MapFailure(
                    "invalid_evidence", "每项 evidence 必须只包含 path 和 version_token。",
                    operation=operation, index=owner["_index"], evidence_index=evidence_index,
                )
            try:
                canonical = project._normalise_relative(item["path"], allow_root=False)
            except ToolFailure as exc:
                raise MapFailure(
                    "invalid_evidence", exc.message,
                    operation=operation, index=owner["_index"], evidence_index=evidence_index,
                ) from exc
            token = item["version_token"]
            if not isinstance(token, str) or not VERSION_TOKEN_RE.fullmatch(token):
                raise MapFailure(
                    "invalid_version_token", "Evidence version_token 格式无效。",
                    operation=operation, index=owner["_index"], evidence_index=evidence_index,
                )
            comparison_path = canonical.casefold() if os.name == "nt" else canonical
            if comparison_path in normalized_paths:
                raise MapFailure(
                    "duplicate_evidence", "同一 owner 的 evidence 列表重复引用了规范化路径。",
                    operation=operation, index=owner["_index"], evidence_index=evidence_index,
                )
            normalized_paths.add(comparison_path)
            normalized.append(canonical)
        owner["_normalized_evidence_paths"] = normalized


def _read_snapshot(
    semantic: SemanticMap, project_id: str, deadline: float,
) -> tuple[int, list[sqlite3.Row], list[sqlite3.Row]] | MapFailure:
    try:
        with semantic.store._connection() as connection:
            remaining_ms = max(0, int((deadline - time.monotonic()) * 1000))
            connection.execute(f"PRAGMA busy_timeout = {remaining_ms}")
            connection.execute("PRAGMA query_only = ON")
            connection.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1_000)
            if time.monotonic() >= deadline:
                return _time_budget_failure()
            connection.execute("BEGIN")
            project = connection.execute(
                "SELECT map_revision FROM projects WHERE project_id = ?", (project_id,),
            ).fetchone()
            if time.monotonic() >= deadline:
                return _time_budget_failure()
            if project is None:
                return MapFailure("unknown_project", f"未配置 project_id：{project_id}")
            node_count = int(connection.execute(
                "SELECT COUNT(*) FROM map_nodes WHERE project_id = ?", (project_id,),
            ).fetchone()[0])
            if time.monotonic() >= deadline:
                return _time_budget_failure()
            edge_count = int(connection.execute(
                "SELECT COUNT(*) FROM map_edges WHERE project_id = ?", (project_id,),
            ).fetchone()[0])
            if time.monotonic() >= deadline:
                return _time_budget_failure()
            total = node_count + edge_count
            if total > MAX_PLAN_GRAPH_ROWS:
                return MapFailure(
                    "plan_snapshot_limit",
                    f"当前项目图结构有 {total} 条节点/边记录，超过 {MAX_PLAN_GRAPH_ROWS} 行规划上限。",
                    snapshot_rows=total, snapshot_row_limit=MAX_PLAN_GRAPH_ROWS,
                )
            node_rows = _fetch_snapshot_rows(
                connection,
                "SELECT node_id, project_id, type, managed, lifecycle FROM map_nodes WHERE project_id = ? ORDER BY node_id",
                project_id, node_count, deadline,
            )
            edge_rows = _fetch_snapshot_rows(
                connection,
                "SELECT project_id, source_id, relation, target_id, managed FROM map_edges "
                "WHERE project_id = ? ORDER BY source_id, relation, target_id",
                project_id, edge_count, deadline,
            )
            return int(project["map_revision"]), node_rows, edge_rows
    except sqlite3.Error as exc:
        if time.monotonic() >= deadline or "interrupt" in str(exc).casefold():
            return _time_budget_failure()
        raise


def _fetch_snapshot_rows(
    connection: sqlite3.Connection,
    query: str,
    project_id: str,
    expected_count: int,
    deadline: float,
) -> list[sqlite3.Row]:
    cursor = connection.execute(query, (project_id,))
    rows: list[sqlite3.Row] = []
    while True:
        if time.monotonic() >= deadline:
            raise _time_budget_failure()
        page = cursor.fetchmany(_FETCH_ROWS)
        if not page:
            break
        rows.extend(page)
    if len(rows) != expected_count:
        raise MapFailure(
            "plan_snapshot_incomplete", "规划快照记录数与计数查询不一致；未返回部分计划。",
            expected_count=expected_count, read_count=len(rows),
        )
    return rows


def _create_shadow(connection: sqlite3.Connection) -> None:
    connection.executescript(
        "CREATE TABLE map_nodes ("
        "node_id TEXT NOT NULL, project_id TEXT NOT NULL, type TEXT NOT NULL, managed INTEGER NOT NULL, "
        "lifecycle TEXT NOT NULL DEFAULT 'unspecified', "
        "PRIMARY KEY(project_id, node_id));"
        "CREATE TABLE map_edges ("
        "project_id TEXT NOT NULL, source_id TEXT NOT NULL, relation TEXT NOT NULL, target_id TEXT NOT NULL, "
        "managed INTEGER NOT NULL, UNIQUE(project_id, relation, source_id, target_id));"
    )


def _load_shadow(
    connection: sqlite3.Connection,
    nodes: list[sqlite3.Row],
    edges: list[sqlite3.Row],
) -> None:
    connection.executemany(
        "INSERT INTO map_nodes(node_id, project_id, type, managed, lifecycle) VALUES (?, ?, ?, ?, ?)",
        ((row["node_id"], row["project_id"], row["type"], row["managed"], row["lifecycle"]) for row in nodes),
    )
    connection.executemany(
        "INSERT INTO map_edges(project_id, source_id, relation, target_id, managed) VALUES (?, ?, ?, ?, ?)",
        ((row["project_id"], row["source_id"], row["relation"], row["target_id"], row["managed"])
         for row in edges),
    )


def _apply_nodes(
    connection: sqlite3.Connection, project_id: str, nodes: list[dict[str, Any]],
) -> None:
    for node in nodes:
        existing = connection.execute(
            "SELECT type, managed, lifecycle FROM map_nodes WHERE project_id = ? AND node_id = ?",
            (project_id, node["id"]),
        ).fetchone()
        if existing and (existing["managed"] or existing["type"] != node["type"]):
            raise MapFailure(
                "node_identity_conflict",
                f"节点 ID 已用于不可修改或不同类型节点：{node['id']}",
                operation="upsert_nodes", index=node["_index"],
            )
        lifecycle = node["lifecycle"]
        if existing and not node["_lifecycle_supplied"]:
            lifecycle = existing["lifecycle"]
        connection.execute(
            "INSERT INTO map_nodes(node_id, project_id, type, managed, lifecycle) VALUES (?, ?, ?, 0, ?) "
            "ON CONFLICT(project_id, node_id) DO UPDATE SET type = excluded.type, managed = excluded.managed, "
            "lifecycle = excluded.lifecycle",
            (node["id"], project_id, node["type"], lifecycle),
        )


def _apply_edges(
    connection: sqlite3.Connection, project_id: str, edges: list[dict[str, Any]],
) -> None:
    for edge in edges:
        try:
            SemanticMap._allowed_relation(connection, project_id, edge)
        except MapFailure as exc:
            exc.details.update(operation="upsert_edges", index=edge["_index"])
            raise
        existing = connection.execute(
            "SELECT managed FROM map_edges WHERE project_id = ? AND source_id = ? AND relation = ? AND target_id = ?",
            (project_id, edge["source_id"], edge["relation"], edge["target_id"]),
        ).fetchone()
        if existing:
            if existing["managed"]:
                raise MapFailure(
                    "managed_edge", "项目与文件间的自动 contains 关系由服务维护。",
                    operation="upsert_edges", index=edge["_index"],
                )
            continue
        connection.execute(
            "INSERT INTO map_edges(project_id, source_id, relation, target_id, managed) VALUES (?, ?, ?, ?, 0)",
            (project_id, edge["source_id"], edge["relation"], edge["target_id"]),
        )


def _partition(operations: list[dict[str, Any]], maximum: int) -> list[list[dict[str, Any]]]:
    batches: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    evidence_count = 0
    for operation in operations:
        references = len(operation["evidence"])
        if references > MAX_EVIDENCE_REFERENCES:
            raise MapFailure(
                "invalid_evidence", f"单个 owner 的 Evidence 超过 {MAX_EVIDENCE_REFERENCES} 条，不能拆分。",
                index=operation["_index"], evidence_references=references,
                evidence_limit=MAX_EVIDENCE_REFERENCES,
            )
        if current and (
            len(current) >= maximum or evidence_count + references > MAX_EVIDENCE_REFERENCES
        ):
            batches.append(current)
            current = []
            evidence_count = 0
        current.append(operation)
        evidence_count += references
    if current:
        batches.append(current)
    return batches


def _batch_record(
    batch_index: int,
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    phase: str,
    *,
    depends_on_batches: list[int],
) -> dict[str, Any]:
    operations = [*nodes, *edges]
    return {
        "batch_index": batch_index,
        "phase": phase,
        "node_indices": [node["_index"] for node in nodes],
        "edge_indices": [edge["_index"] for edge in edges],
        "upsert_nodes": len(nodes),
        "upsert_edges": len(edges),
        "evidence_references": sum(len(item["evidence"]) for item in operations),
        "unique_paths": len(_unique_evidence_paths(operations)),
        "depends_on_batches": depends_on_batches,
    }


def _unique_evidence_paths(operations: list[dict[str, Any]]) -> set[str]:
    paths: set[str] = set()
    for owner in operations:
        paths.update(owner.get("_normalized_evidence_paths", []))
    return paths


def _check_contains_cycles(
    connection: sqlite3.Connection, project_id: str, candidate_edges: list[dict[str, Any]],
) -> None:
    try:
        SemanticMap._check_contains_cycles(connection, project_id)
    except MapFailure as exc:
        if exc.code == "contains_cycle":
            candidate_indices = [
                edge["_index"] for edge in candidate_edges if edge["relation"] == "contains"
            ]
            exc.details.update(
                operation="upsert_edges" if candidate_indices else "snapshot",
                candidate_indices=candidate_indices,
                existing_graph_invalid=not bool(candidate_indices),
            )
        raise


def _time_budget_failure() -> MapFailure:
    return MapFailure(
        "plan_time_budget",
        f"结构规划超过 {int(MAX_PLAN_SECONDS * 1000)} 毫秒预算；未返回部分计划。",
        time_limit_ms=int(MAX_PLAN_SECONDS * 1000),
    )


def _failure(project_id: str, failure: MapFailure) -> dict[str, Any]:
    error = {
        "error": failure.code,
        "message": str(failure),
        **failure.details,
    }
    response = {
        "ok": False,
        "project_id": project_id,
        "plan_complete": False,
        "structure_complete": False,
        "evidence_verified": False,
        "batches": [],
        "errors": [error],
        **{key: value for key, value in error.items() if key in {"error", "message"}},
    }
    if _json_size(response) > MAX_MAP_OUTPUT_BYTES:
        return {
            "ok": False, "project_id": project_id, "plan_complete": False,
            "structure_complete": False, "evidence_verified": False, "batches": [],
            "error": "plan_output_budget", "message": "错误响应超过输出预算。",
        }
    return response


def _json_size(value: Any) -> int:
    return output_json_size(value)
