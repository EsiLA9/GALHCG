"""Bounded, explicit edits for the progressive graph interface."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from project_preview.semantic_map import (
    MAX_DELETE_EDGES,
    MAX_DELETE_NODES,
    MAX_EVIDENCE_REFERENCES,
    MAX_MAP_OUTPUT_BYTES,
    MAX_UPSERT_EDGES,
    MAX_UPSERT_NODES,
    SEMANTIC_TYPES,
    MapFailure,
    SemanticMap,
)


MAX_EDIT_INPUT_BYTES = 256_000
MAX_EDIT_OPERATIONS = 32
MAX_CASCADE_EDGES = 100
_NODE_FIELDS = {"name", "summary", "aliases", "state", "lifecycle", "evidence"}
_EDGE_FIELDS = {"roles", "evidence"}
_OPERATIONS = {
    "create_node", "patch_node", "delete_node",
    "create_edge", "patch_edge", "delete_edge",
}


class ProgressiveEdit:
    """Plan or explicitly apply one bounded semantic-map edit batch.

    A plan is a complete response, not a stored handle. Apply callers resubmit
    the same changes and the revision returned by that plan.
    """

    def __init__(self, index: Any) -> None:
        self.index = index

    def edit(
        self,
        project_id: str,
        changes: list[dict[str, Any]],
        phase: str = "plan",
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        if not isinstance(phase, str) or phase not in {"plan", "apply"}:
            return self._failure(project_id, "invalid_input", "phase 必须是 plan 或 apply。")
        if type(changes) is not list or not changes:
            return self._failure(project_id, "invalid_input", "changes 必须是非空数组。")
        if len(changes) > MAX_EDIT_OPERATIONS:
            return self._failure(
                project_id, "edit_operation_limit",
                f"单次 edit 最多接受 {MAX_EDIT_OPERATIONS} 项。",
                operation_count=len(changes), operation_limit=MAX_EDIT_OPERATIONS,
            )
        if expected_revision is not None and (type(expected_revision) is not int or expected_revision < 0):
            return self._failure(project_id, "invalid_input", "expected_revision 必须是非负整数。")
        if phase == "apply" and expected_revision is None:
            return self._failure(project_id, "expected_revision_required", "apply 必须携带 plan 返回的 expected_revision。")
        try:
            encoded = json.dumps(changes, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        except (TypeError, ValueError, UnicodeEncodeError):
            return self._failure(project_id, "invalid_input", "changes 必须是可序列化的 JSON 数据。")
        if len(encoded) > MAX_EDIT_INPUT_BYTES:
            return self._failure(
                project_id, "edit_input_limit", f"changes 超过 {MAX_EDIT_INPUT_BYTES} 字节上限。",
                input_bytes=len(encoded), input_byte_limit=MAX_EDIT_INPUT_BYTES,
            )
        if project_id not in self.index.projects:
            return self._failure(project_id, "unknown_project", f"未配置 project_id：{project_id}")

        prepared, input_errors = self._prepare_operations(changes)
        if input_errors:
            return self._validation_failure(
                project_id, input_errors, phase=phase,
                errors_complete=not prepared,
                unvalidated=(
                    ["其余可解析操作的实体状态、Evidence 与关系组合校验"] if prepared else None
                ),
            )

        try:
            revision, normalized, preview, impacts, errors = self._compile(project_id, prepared)
        except (sqlite3.Error, ValueError, TypeError) as exc:
            return self._failure(project_id, "edit_read_error", f"读取当前语义图失败：{exc}")
        if errors:
            has_valid_operations = any(normalized.values())
            return self._validation_failure(
                project_id, errors, map_revision=revision, phase=phase,
                errors_complete=not has_valid_operations,
                unvalidated=(
                    ["未单独验证其余有效操作与失败操作之间的依赖"] if has_valid_operations else None
                ),
            )

        if phase == "apply" and expected_revision != revision:
            return self._revision_conflict(project_id, expected_revision, revision, preview, impacts)
        revision_guard = revision if phase == "plan" else expected_revision
        preflight = self.index.update_map(
            project_id,
            **normalized,
            dry_run=True,
            expected_revision=revision_guard,
        )
        if not preflight.get("ok") or preflight.get("valid") is not True or preflight.get("errors_complete") is False:
            response = {
                "ok": False,
                "project_id": project_id,
                "phase": phase,
                "map_revision": revision,
                "expected_revision": revision_guard,
                "changes_preview": preview,
                "impact": impacts,
                "validation": preflight,
                "errors": preflight.get("errors", []),
                "errors_complete": preflight.get("errors_complete", True),
                "commit": None,
                "committed": False,
                "read_only": True,
            }
            return self._bounded_or_limit_error(project_id, response, phase)

        if phase == "plan":
            response = {
                "ok": True,
                "project_id": project_id,
                "phase": "plan",
                "map_revision": revision,
                "expected_revision": revision,
                "changes_preview": preview,
                "impact": impacts,
                "validation": preflight,
                "errors": [],
                "errors_complete": True,
                "commit": None,
                "read_only": True,
                "next_step": "复核差异后，以相同 changes 和 expected_revision 调用 phase='apply'。",
            }
            return self._bounded_or_limit_error(project_id, response, phase)

        apply_preview = {
            "project_id": project_id, "phase": "apply", "map_revision": revision,
            "expected_revision": expected_revision, "changes_preview": preview,
            "impact": impacts, "validation": preflight,
        }
        if self._json_size(apply_preview) > MAX_MAP_OUTPUT_BYTES:
            return self._failure(
                project_id, "edit_output_limit",
                "差异和校验回执超过单次输出上限；请缩小本次 edit。",
                output_byte_limit=MAX_MAP_OUTPUT_BYTES, commit=None, read_only=True,
            )

        committed = self.index.update_map(
            project_id,
            **normalized,
            dry_run=False,
            expected_revision=expected_revision,
        )
        if not committed.get("ok"):
            return {
                "ok": False,
                "project_id": project_id,
                "phase": "apply",
                "map_revision": revision,
                "expected_revision": expected_revision,
                "changes_preview": preview,
                "impact": impacts,
                "validation": preflight,
                "errors": [self._native_error(committed)],
                "errors_complete": True,
                "commit": None,
                "committed": False,
                "read_only": True,
            }
        receipt = {
            "committed": True,
            "map_revision": committed["map_revision"],
            "expected_revision": expected_revision,
            "operation_counts": preflight.get("operation_counts", {}),
            "upserted_node_ids": committed.get("upserted_node_ids", []),
            "deleted_node_ids": committed.get("deleted_node_ids", []),
            "upserted_edge_ids": committed.get("upserted_edge_ids", []),
            "deleted_edge_count": committed.get("deleted_edge_count", 0),
        }
        response = {
            "ok": True,
            "project_id": project_id,
            "phase": "apply",
            "map_revision": committed["map_revision"],
            "expected_revision": expected_revision,
            "changes_preview": preview,
            "impact": impacts,
            "validation": preflight,
            "errors": [],
            "errors_complete": True,
            "commit": receipt,
            "read_only": False,
        }
        return self._bounded_or_limit_error(project_id, response, "apply", committed=True)

    def transfer_edge(
        self,
        project_id: str,
        source_id: Any,
        target_id: Any,
        edge_id: Any,
        phase: str = "plan",
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        # shortcut: one edge per transaction; add batching only when reviewed bulk transfers are needed.
        """Rewire one incident semantic edge, preserving its roles and Evidence."""
        if phase not in {"plan", "apply"}:
            return self._failure(project_id, "invalid_input", "phase 必须是 plan 或 apply。")
        if project_id not in self.index.projects:
            return self._failure(project_id, "unknown_project", f"未配置 project_id：{project_id}")
        if not isinstance(edge_id, str) or not edge_id or len(edge_id) > 128:
            return self._failure(project_id, "invalid_input", "edge_id 格式无效。")
        try:
            source_id = SemanticMap._node_id(source_id)
            target_id = SemanticMap._node_id(target_id)
        except MapFailure as exc:
            return self._failure(project_id, exc.code, str(exc), **exc.details)
        if source_id == target_id:
            return self._failure(project_id, "invalid_input", "源节点与目标节点必须不同。")

        def failure(code: str, message: str, **details: Any) -> dict[str, Any]:
            return {
                "ok": False, "project_id": project_id, "phase": phase,
                "error": code, "message": message, "errors": [
                    {"operation_index": 0, "field": "edge_id", "error": code,
                     "message": message, **({"details": details} if details else {})}
                ],
                "errors_complete": True, "committed": False, "read_only": True,
            }

        try:
            with self.index.store._connection() as connection:
                connection.execute("BEGIN")
                source = connection.execute(
                    "SELECT type, managed FROM map_nodes WHERE project_id = ? AND node_id = ?",
                    (project_id, source_id),
                ).fetchone()
                target = connection.execute(
                    "SELECT type, managed FROM map_nodes WHERE project_id = ? AND node_id = ?",
                    (project_id, target_id),
                ).fetchone()
                if not source or source["type"] not in SEMANTIC_TYPES or source["managed"]:
                    return failure("invalid_source", "源节点必须是用户维护的 Module 或 Concept。")
                if not target or target["type"] not in SEMANTIC_TYPES or target["managed"]:
                    return failure("invalid_target", "目标节点必须是当前项目的 Module 或 Concept。")
                edge = connection.execute(
                    "SELECT edge_id, source_id, relation, target_id, roles_json, managed "
                    "FROM map_edges WHERE project_id = ? AND edge_id = ?",
                    (project_id, edge_id),
                ).fetchone()
                if not edge:
                    return failure("missing_edge", "待转移的关系已不存在；请重新载入关系。")
                if edge["managed"]:
                    return failure("managed_edge", "服务管理的关系不能转移。")
                if source_id not in {edge["source_id"], edge["target_id"]}:
                    return failure("edge_not_incident", "所选关系不连接当前源节点。")
                evidence = [dict(row) for row in connection.execute(
                    "SELECT file_path AS path, version_token FROM edge_evidence "
                    "WHERE project_id = ? AND edge_id = ? ORDER BY file_path",
                    (project_id, edge_id),
                )]
                try:
                    roles = json.loads(edge["roles_json"] or "[]")
                except (TypeError, ValueError):
                    return failure("invalid_edge_data", "关系角色数据无法解析；未执行转移。")
                if not isinstance(roles, list) or any(not isinstance(role, str) for role in roles):
                    return failure("invalid_edge_data", "关系角色数据无效；未执行转移。")
                new_edge: dict[str, Any] = {
                    "source_id": target_id if edge["source_id"] == source_id else edge["source_id"],
                    "relation": edge["relation"],
                    "target_id": target_id if edge["target_id"] == source_id else edge["target_id"],
                    "evidence": evidence,
                }
                if edge["relation"] == "maps_to":
                    new_edge["roles"] = roles
                try:
                    new_edge = SemanticMap._parse_edge(new_edge)
                except MapFailure as exc:
                    return failure(exc.code, str(exc), **exc.details)
                conflict = connection.execute(
                    "SELECT edge_id, roles_json FROM map_edges WHERE project_id = ? AND source_id = ? "
                    "AND relation = ? AND target_id = ?",
                    (project_id, new_edge["source_id"], new_edge["relation"], new_edge["target_id"]),
                ).fetchone()
                if conflict:
                    conflict_evidence = [row[0] for row in connection.execute(
                        "SELECT file_path FROM edge_evidence WHERE project_id = ? AND edge_id = ? ORDER BY file_path",
                        (project_id, conflict["edge_id"]),
                    )]
                    try:
                        conflict_roles = json.loads(conflict["roles_json"] or "[]")
                    except (TypeError, ValueError):
                        conflict_roles = []
                    message = "目标位置已有相同关系；为避免覆盖内容，本次未执行转移。"
                    details = {
                        "existing_edge": {
                            "edge_id": conflict["edge_id"],
                            "source_id": new_edge["source_id"],
                            "relation": new_edge["relation"],
                            "target_id": new_edge["target_id"],
                            "roles": conflict_roles,
                            "evidence_paths": conflict_evidence,
                        },
                        "proposed_edge": {
                            "source_id": new_edge["source_id"],
                            "relation": new_edge["relation"],
                            "target_id": new_edge["target_id"],
                            "roles": roles if edge["relation"] == "maps_to" else [],
                            "evidence_paths": [item["path"] for item in evidence],
                        },
                    }
                    return failure("transfer_conflict", message, **details)

            changes = [
                {"op": "create_edge", "edge": new_edge},
                {"op": "delete_edge", "source_id": edge["source_id"],
                 "relation": edge["relation"], "target_id": edge["target_id"]},
            ]
        except sqlite3.Error as exc:
            return self._failure(project_id, "transfer_read_error", f"读取待转移关系失败：{exc}")
        return self.edit(project_id, changes, phase=phase, expected_revision=expected_revision)

    def _prepare_operations(self, changes: list[Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        errors: list[dict[str, Any]] = []
        prepared: list[dict[str, Any]] = []
        seen: dict[tuple[Any, ...], int] = {}
        for index, raw in enumerate(changes):
            if not isinstance(raw, dict):
                errors.append(self._error(index, "operation", "invalid_input", "每个 change 必须是对象。"))
                continue
            op = raw.get("op")
            if not isinstance(op, str) or op not in _OPERATIONS:
                errors.append(self._error(index, "op", "invalid_operation", "op 必须是受支持的 node 或 edge 操作。"))
                continue
            allowed_keys = {
                "create_node": {"op", "node"},
                "patch_node": {"op", "id", "fields"},
                "delete_node": {"op", "id"},
                "create_edge": {"op", "edge"},
                "patch_edge": {"op", "source_id", "relation", "target_id", "fields"},
                "delete_edge": {"op", "source_id", "relation", "target_id"},
            }[op]
            extra = set(raw) - allowed_keys
            missing = allowed_keys - set(raw)
            if extra or missing:
                errors.append(self._error(
                    index, "change", "invalid_input",
                    "change 字段不匹配操作 schema。",
                    unknown_fields=sorted(extra), missing_fields=sorted(missing),
                ))
                continue
            item: dict[str, Any] = {"op": op, "index": index}
            try:
                if op in {"create_node", "create_edge"}:
                    container = "node" if op == "create_node" else "edge"
                    value = raw.get(container)
                    if not isinstance(value, dict):
                        raise ValueError(f"{container} 必须是对象。")
                    if any(child is None for child in value.values()):
                        raise ValueError(f"{container} 字段不接受 null；省略字段以使用默认值。")
                    item[container] = dict(value)
                    identity = self._identity_for_create(op, value)
                elif op in {"patch_node", "delete_node"}:
                    node_id = SemanticMap._node_id(raw.get("id"))
                    item["id"] = node_id
                    if op == "patch_node":
                        fields = raw.get("fields")
                        if not isinstance(fields, dict) or not fields:
                            raise ValueError("patch_node.fields 必须是非空对象。")
                        unknown = set(fields) - _NODE_FIELDS
                        if unknown:
                            raise ValueError(f"不可 patch 的 node 字段：{', '.join(sorted(unknown))}。")
                        if any(value is None for value in fields.values()):
                            raise ValueError("patch 字段不接受 null；省略字段表示保留原值。")
                        item["fields"] = dict(fields)
                    identity = ("node", node_id)
                else:
                    parsed = SemanticMap._parse_edge({
                        "source_id": raw.get("source_id"),
                        "relation": raw.get("relation"),
                        "target_id": raw.get("target_id"),
                    }, deleting=True)
                    key = (parsed["source_id"], parsed["relation"], parsed["target_id"])
                    item.update(source_id=key[0], relation=key[1], target_id=key[2])
                    if op == "patch_edge":
                        fields = raw.get("fields")
                        if not isinstance(fields, dict) or not fields:
                            raise ValueError("patch_edge.fields 必须是非空对象。")
                        unknown = set(fields) - _EDGE_FIELDS
                        if unknown:
                            raise ValueError(f"不可 patch 的 edge 字段：{', '.join(sorted(unknown))}。")
                        if any(value is None for value in fields.values()):
                            raise ValueError("patch 字段不接受 null；省略字段表示保留原值。")
                        item["fields"] = dict(fields)
                    identity = ("edge", *key)
            except MapFailure as exc:
                errors.append(self._error(index, exc.details.get("field", "change"), exc.code, str(exc), **{
                    key: value for key, value in exc.details.items() if key not in {"field", "operation", "index"}
                }))
                continue
            except (ValueError, TypeError) as exc:
                errors.append(self._error(index, "change", "invalid_input", str(exc)))
                continue
            prior = seen.get(identity)
            if prior is not None:
                errors.append(self._error(
                    index, "change", "duplicate_identity",
                    f"同一实体不能在一批 changes 中重复操作（首次出现在第 {prior} 项）。",
                    first_index=prior,
                ))
                continue
            seen[identity] = index
            prepared.append(item)
        return prepared, errors

    @staticmethod
    def _identity_for_create(op: str, value: dict[str, Any]) -> tuple[Any, ...]:
        if op == "create_node":
            node_type = value.get("type")
            if node_type not in SEMANTIC_TYPES:
                raise ValueError("create_node 只允许 Module 或 Concept。")
            node_id = SemanticMap._node_id(value.get("id"), node_type)
            return ("node", node_id)
        parsed = SemanticMap._parse_edge(value)
        return ("edge", parsed["source_id"], parsed["relation"], parsed["target_id"])

    def _compile(
        self,
        project_id: str,
        operations: list[dict[str, Any]],
    ) -> tuple[int, dict[str, list[Any]], list[dict[str, Any]], dict[str, Any], list[dict[str, Any]]]:
        semantic = self.index.semantic_map
        node_cache: dict[str, dict[str, Any] | None] = {}
        edge_cache: dict[tuple[str, str, str], dict[str, Any] | None] = {}
        cascade_cache: dict[str, list[dict[str, Any]]] = {}
        errors: list[dict[str, Any]] = []
        preview: list[dict[str, Any]] = []
        normalized: dict[str, list[Any]] = {
            "upsert_nodes": [], "delete_node_ids": [], "upsert_edges": [], "delete_edges": [],
        }
        explicit_delete_edges = {
            (item["source_id"], item["relation"], item["target_id"])
            for item in operations if item["op"] == "delete_edge"
        }
        impacts = {"created_nodes": 0, "patched_nodes": 0, "deleted_nodes": 0,
                   "created_edges": 0, "patched_edges": 0, "deleted_edges": 0,
                   "cascaded_edges": 0, "cascaded_evidence_references": 0,
                   "cascade_complete": True}
        cascaded_keys: set[tuple[str, str, str]] = set()

        with self.index.store._connection() as connection:
            connection.execute("BEGIN")
            project_row = connection.execute(
                "SELECT map_revision FROM projects WHERE project_id = ?", (project_id,)
            ).fetchone()
            if project_row is None:
                raise ValueError(f"未配置 project_id：{project_id}")
            revision = int(project_row["map_revision"])

            def load_node(node_id: str) -> dict[str, Any] | None:
                if node_id not in node_cache:
                    row = connection.execute(
                        "SELECT node_id, type, name, summary, state, lifecycle, managed "
                        "FROM map_nodes WHERE project_id = ? AND node_id = ?",
                        (project_id, node_id),
                    ).fetchone()
                    if row is None:
                        node_cache[node_id] = None
                    else:
                        aliases = [item["alias"] for item in connection.execute(
                            "SELECT alias FROM map_aliases WHERE project_id = ? AND node_id = ? "
                            "ORDER BY alias_fold, alias", (project_id, node_id),
                        )]
                        evidence = [dict(item) for item in connection.execute(
                            "SELECT file_path AS path, version_token FROM node_evidence "
                            "WHERE project_id = ? AND node_id = ? ORDER BY file_path",
                            (project_id, node_id),
                        )]
                        node_cache[node_id] = {
                            "id": row["node_id"], "type": row["type"], "name": row["name"],
                            "summary": row["summary"], "aliases": aliases,
                            "state": row["state"], "lifecycle": row["lifecycle"],
                            "evidence": evidence, "managed": bool(row["managed"]),
                        }
                return node_cache[node_id]

            def load_edge(key: tuple[str, str, str]) -> dict[str, Any] | None:
                if key not in edge_cache:
                    row = connection.execute(
                        "SELECT edge_id, source_id, relation, target_id, roles_json, managed "
                        "FROM map_edges WHERE project_id = ? AND source_id = ? AND relation = ? AND target_id = ?",
                        (project_id, *key),
                    ).fetchone()
                    if row is None:
                        edge_cache[key] = None
                    else:
                        try:
                            roles = json.loads(row["roles_json"] or "[]")
                        except (TypeError, ValueError):
                            roles = []
                        evidence = [dict(item) for item in connection.execute(
                            "SELECT file_path AS path, version_token FROM edge_evidence "
                            "WHERE project_id = ? AND edge_id = ? ORDER BY file_path",
                            (project_id, row["edge_id"]),
                        )]
                        edge_cache[key] = {
                            "edge_id": row["edge_id"], "source_id": row["source_id"],
                            "relation": row["relation"], "target_id": row["target_id"],
                            "roles": roles, "evidence": evidence, "managed": bool(row["managed"]),
                        }
                return edge_cache[key]

            def load_incident_edges(node_id: str) -> list[dict[str, Any]]:
                if node_id not in cascade_cache:
                    count = int(connection.execute(
                        "SELECT COUNT(*) FROM map_edges WHERE project_id = ? AND (source_id = ? OR target_id = ?)",
                        (project_id, node_id, node_id),
                    ).fetchone()[0])
                    if count > MAX_CASCADE_EDGES:
                        errors.append(self._error(
                            next(item["index"] for item in operations if item.get("id") == node_id and item["op"] == "delete_node"),
                            "id", "cascade_limit", "删除该节点会影响过多关系；请先分批显式处理关系。",
                            cascade_edge_count=count, cascade_edge_limit=MAX_CASCADE_EDGES,
                        ))
                        cascade_cache[node_id] = []
                    else:
                        rows = connection.execute(
                            "SELECT source_id, relation, target_id FROM map_edges WHERE project_id = ? "
                            "AND (source_id = ? OR target_id = ?) ORDER BY relation, source_id, target_id",
                            (project_id, node_id, node_id),
                        ).fetchall()
                        cascade_cache[node_id] = [
                            edge for row in rows
                            if (edge := load_edge((row["source_id"], row["relation"], row["target_id"]))) is not None
                        ]
                return cascade_cache[node_id]

            for item in operations:
                op = item["op"]
                index = item["index"]
                if op == "create_node":
                    raw = item["node"]
                    try:
                        parsed = SemanticMap._parse_node(raw)
                    except MapFailure as exc:
                        errors.append(self._error(index, exc.details.get("field", "node"), exc.code, str(exc), **{
                            key: value for key, value in exc.details.items() if key not in {"field", "operation", "index"}
                        }))
                        continue
                    node_id = parsed["id"]
                    if load_node(node_id) is not None:
                        errors.append(self._error(index, "node.id", "already_exists", f"节点已存在：{node_id}"))
                        continue
                    payload = self._node_payload(parsed)
                    normalized["upsert_nodes"].append(payload)
                    preview.append({"index": index, "operation": op, "target": {"id": node_id},
                                    "before": None, "after": payload, "changed_fields": list(payload)})
                    impacts["created_nodes"] += 1
                elif op == "patch_node":
                    node_id = item["id"]
                    before = load_node(node_id)
                    if before is None:
                        errors.append(self._error(index, "id", "missing_node", f"节点不存在：{node_id}"))
                        continue
                    if before["managed"] or before["type"] not in SEMANTIC_TYPES:
                        errors.append(self._error(index, "id", "managed_node", "Project 和 File 节点由服务维护，不能 patch。"))
                        continue
                    merged = {key: value for key, value in before.items() if key != "managed"}
                    merged.update(item["fields"])
                    try:
                        parsed = SemanticMap._parse_node(merged)
                    except MapFailure as exc:
                        errors.append(self._error(index, exc.details.get("field", "fields"), exc.code, str(exc), **{
                            key: value for key, value in exc.details.items() if key not in {"field", "operation", "index"}
                        }))
                        continue
                    after = self._node_payload(parsed)
                    normalized["upsert_nodes"].append(after)
                    changed = [key for key in after if after[key] != before.get(key)]
                    preview.append({"index": index, "operation": op, "target": {"id": node_id},
                                    "before": self._public_node(before), "after": after,
                                    "changed_fields": changed})
                    impacts["patched_nodes"] += 1
                elif op == "delete_node":
                    node_id = item["id"]
                    before = load_node(node_id)
                    if before is None:
                        errors.append(self._error(index, "id", "missing_node", f"节点不存在：{node_id}"))
                        continue
                    if before["managed"] or before["type"] not in SEMANTIC_TYPES:
                        errors.append(self._error(index, "id", "managed_node", "Project 和 File 节点由服务维护，不能删除。"))
                        continue
                    cascading = []
                    for edge in load_incident_edges(node_id):
                        key = (edge["source_id"], edge["relation"], edge["target_id"])
                        if key in explicit_delete_edges or key in cascaded_keys:
                            continue
                        cascading.append(edge)
                        cascaded_keys.add(key)
                    cascade_evidence = sum(len(edge["evidence"]) for edge in cascading) + len(before["evidence"])
                    normalized["delete_node_ids"].append(node_id)
                    preview.append({
                        "index": index, "operation": op, "target": {"id": node_id},
                        "before": self._public_node(before), "after": None,
                        "changed_fields": [],
                        "cascade": {
                            "deleted_edges": [self._public_edge(edge) for edge in cascading],
                            "edge_count": len(cascading),
                            "evidence_reference_count": cascade_evidence,
                            "freshness_records": "removed by database cascade",
                        },
                    })
                    impacts["deleted_nodes"] += 1
                    impacts["cascaded_edges"] += len(cascading)
                    impacts["cascaded_evidence_references"] += cascade_evidence
                elif op == "create_edge":
                    try:
                        parsed = SemanticMap._parse_edge(item["edge"])
                    except MapFailure as exc:
                        errors.append(self._error(index, exc.details.get("field", "edge"), exc.code, str(exc), **{
                            key: value for key, value in exc.details.items() if key not in {"field", "operation", "index"}
                        }))
                        continue
                    key = (parsed["source_id"], parsed["relation"], parsed["target_id"])
                    if load_edge(key) is not None:
                        errors.append(self._error(index, "edge", "already_exists", "关系已存在。"))
                        continue
                    payload = self._edge_payload(parsed)
                    normalized["upsert_edges"].append(payload)
                    preview.append({"index": index, "operation": op,
                                    "target": self._edge_key(payload), "before": None,
                                    "after": payload, "changed_fields": list(payload)})
                    impacts["created_edges"] += 1
                elif op == "patch_edge":
                    key = (item["source_id"], item["relation"], item["target_id"])
                    before = load_edge(key)
                    if before is None:
                        errors.append(self._error(index, "edge", "missing_edge", "要 patch 的关系不存在。"))
                        continue
                    if before["managed"]:
                        errors.append(self._error(index, "edge", "managed_edge", "服务管理的结构关系不能 patch。"))
                        continue
                    merged = {key_name: value for key_name, value in before.items()
                              if key_name not in {"edge_id", "managed"}
                              and (key_name != "roles" or before["relation"] == "maps_to")}
                    merged.update(item["fields"])
                    try:
                        parsed = SemanticMap._parse_edge(merged)
                    except MapFailure as exc:
                        errors.append(self._error(index, exc.details.get("field", "fields"), exc.code, str(exc), **{
                            key: value for key, value in exc.details.items() if key not in {"field", "operation", "index"}
                        }))
                        continue
                    payload = self._edge_payload(parsed)
                    normalized["upsert_edges"].append(payload)
                    changed = [key_name for key_name in item["fields"]
                               if payload.get(key_name, []) != before.get(key_name, [])]
                    preview.append({"index": index, "operation": op,
                                    "target": self._edge_key(payload),
                                    "before": self._public_edge(before), "after": payload,
                                    "changed_fields": changed})
                    impacts["patched_edges"] += 1
                else:
                    key = (item["source_id"], item["relation"], item["target_id"])
                    before = load_edge(key)
                    if before is None:
                        errors.append(self._error(index, "edge", "missing_edge", "要删除的关系不存在。"))
                        continue
                    if before["managed"]:
                        errors.append(self._error(index, "edge", "managed_edge", "服务管理的结构关系不能删除。"))
                        continue
                    normalized["delete_edges"].append({
                        "source_id": key[0], "relation": key[1], "target_id": key[2],
                    })
                    preview.append({"index": index, "operation": op,
                                    "target": self._edge_key(before),
                                    "before": self._public_edge(before), "after": None,
                                    "changed_fields": [],
                                    "cascade": {"evidence_reference_count": len(before["evidence"]),
                                                "freshness_record": "removed by database cascade"}})
                    impacts["deleted_edges"] += 1

            explicit_node_deletes = set(normalized["delete_node_ids"])
            if explicit_node_deletes:
                deleted_keys = {(item["source_id"], item["relation"], item["target_id"])
                                for item in normalized["delete_edges"]}
                # A single edge cannot be counted both as an explicit delete and a node cascade.
                for entry in preview:
                    if entry["operation"] != "delete_node" or not entry.get("cascade"):
                        continue
                    edge_list = entry["cascade"]["deleted_edges"]
                    edge_list = [edge for edge in edge_list
                                 if (edge["source_id"], edge["relation"], edge["target_id"]) not in deleted_keys]
                    entry["cascade"]["deleted_edges"] = edge_list
                    entry["cascade"]["edge_count"] = len(edge_list)
                impacts["cascaded_edges"] = sum(
                    entry.get("cascade", {}).get("edge_count", 0)
                    for entry in preview if entry["operation"] == "delete_node"
                )

        counts = {
            "upsert_nodes": len(normalized["upsert_nodes"]),
            "delete_node_ids": len(normalized["delete_node_ids"]),
            "upsert_edges": len(normalized["upsert_edges"]),
            "delete_edges": len(normalized["delete_edges"]),
        }
        limits = {
            "upsert_nodes": MAX_UPSERT_NODES, "delete_node_ids": MAX_DELETE_NODES,
            "upsert_edges": MAX_UPSERT_EDGES, "delete_edges": MAX_DELETE_EDGES,
        }
        for operation, count in counts.items():
            if count > limits[operation]:
                errors.append(self._error(
                    None, operation, "operation_limit", f"{operation} 超过单批上限 {limits[operation]}。",
                    operation_count=count, operation_limit=limits[operation],
                ))
        evidence_refs = sum(len(item.get("evidence", [])) for item in normalized["upsert_nodes"])
        evidence_refs += sum(len(item.get("evidence", [])) for item in normalized["upsert_edges"])
        if evidence_refs > MAX_EVIDENCE_REFERENCES:
            errors.append(self._error(
                None, "evidence", "evidence_limit", f"单批最多校验 {MAX_EVIDENCE_REFERENCES} 条 Evidence。",
                evidence_references=evidence_refs, evidence_limit=MAX_EVIDENCE_REFERENCES,
            ))
        impacts["cascaded_evidence_references"] = sum(
            entry.get("cascade", {}).get("evidence_reference_count", 0)
            for entry in preview if entry["operation"] == "delete_node"
        )
        return revision, normalized, preview, impacts, errors

    @staticmethod
    def _node_payload(node: dict[str, Any]) -> dict[str, Any]:
        return {key: node[key] for key in ("id", "type", "name", "summary", "aliases", "state", "lifecycle", "evidence")}

    @staticmethod
    def _edge_payload(edge: dict[str, Any]) -> dict[str, Any]:
        result = {"source_id": edge["source_id"], "relation": edge["relation"],
                  "target_id": edge["target_id"], "evidence": edge.get("evidence", [])}
        if edge["relation"] == "maps_to":
            result["roles"] = edge.get("roles", ["unspecified"])
        return result

    @staticmethod
    def _public_node(node: dict[str, Any]) -> dict[str, Any]:
        return {key: node.get(key) for key in ("id", "type", "name", "summary", "aliases", "state", "lifecycle", "evidence")}

    @staticmethod
    def _public_edge(edge: dict[str, Any]) -> dict[str, Any]:
        result = {key: edge[key] for key in ("source_id", "relation", "target_id")}
        if edge["relation"] == "maps_to":
            result["roles"] = edge.get("roles", [])
        result["evidence"] = edge.get("evidence", [])
        return result

    @staticmethod
    def _edge_key(edge: dict[str, Any]) -> dict[str, str]:
        return {key: edge[key] for key in ("source_id", "relation", "target_id")}

    @staticmethod
    def _error(
        index: int | None,
        field: str,
        code: str,
        message: str,
        **details: Any,
    ) -> dict[str, Any]:
        result: dict[str, Any] = {"operation_index": index, "field": field, "error": code, "message": message}
        if details:
            result["details"] = details
        return result

    @classmethod
    def _validation_failure(
        cls,
        project_id: str,
        errors: list[dict[str, Any]],
        *,
        map_revision: int | None = None,
        phase: str = "plan",
        errors_complete: bool = True,
        unvalidated: list[str] | None = None,
    ) -> dict[str, Any]:
        result = {
            "ok": False, "project_id": project_id, "phase": phase,
            "map_revision": map_revision, "error": "edit_validation_failed",
            "errors": errors, "errors_complete": errors_complete, "commit": None,
            "read_only": True,
        }
        if unvalidated:
            result["unvalidated"] = unvalidated
        return result

    @classmethod
    def _failure(cls, project_id: str, code: str, message: str, **details: Any) -> dict[str, Any]:
        return {
            "ok": False, "project_id": project_id, "error": code,
            "message": message, **details,
        }

    @classmethod
    def _revision_conflict(
        cls,
        project_id: str,
        expected: int | None,
        actual: int,
        preview: list[dict[str, Any]],
        impacts: dict[str, Any],
    ) -> dict[str, Any]:
        return {
            "ok": False, "project_id": project_id, "phase": "apply",
            "error": "map_revision_conflict",
            "message": "语义图在计划后已发生变化；请重新规划并复核差异。",
            "expected_revision": expected, "actual_revision": actual,
            "map_revision": actual, "changes_preview": preview, "impact": impacts,
            "errors": [{"operation": "batch", "field": "expected_revision",
                        "error": "map_revision_conflict", "message": "计划版本已过期。"}],
            "errors_complete": True, "commit": None, "read_only": True,
        }

    @staticmethod
    def _native_error(result: dict[str, Any]) -> dict[str, Any]:
        excluded = {"ok", "project_id", "dry_run", "valid", "validation_work"}
        return {key: value for key, value in result.items() if key not in excluded}

    @staticmethod
    def _json_size(value: Any) -> int:
        return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))

    @classmethod
    def _bounded_or_limit_error(
        cls,
        project_id: str,
        response: dict[str, Any],
        phase: str,
        *,
        committed: bool = False,
    ) -> dict[str, Any]:
        if cls._json_size(response) <= MAX_MAP_OUTPUT_BYTES:
            return response
        return {
            "ok": False,
            "project_id": project_id,
            "phase": phase,
            "error": "edit_output_limit",
            "message": "完整差异或诊断超过单次输出上限；请缩小本次 edit。",
            "output_byte_limit": MAX_MAP_OUTPUT_BYTES,
            "errors": [],
            "errors_complete": False,
            "commit": response.get("commit") if committed else None,
            "committed": committed,
            "read_only": not committed,
            "unvalidated": ["完整差异、校验详情或错误列表未能在输出上限内返回"],
        }
