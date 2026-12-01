from __future__ import annotations

import json
from sqlite3 import Connection

from . import nodes, relations, review, sources
from .paths import ProjectPaths, normalize_file_path, stored_file_path
from .projects import Projects
from .store import CodeGraphError


MAX_OPERATIONS = 32
MAX_INPUT_BYTES = 128 * 1024
MAX_OUTPUT_BYTES = 48 * 1024
MAX_CHANGED = 256
_SOURCE_FIELDS = {"roles", "symbols", "note"}
_FIELDS = {
    "create": ({"name", "type", "summary"}, {"parent", "aliases", "sources"}),
    "update": ({"name"}, {"summary", "aliases"}),
    "rename": ({"name", "new_name"}, set()),
    "move": ({"name", "parent"}, set()),
    "delete": ({"name"}, {"recursive"}),
    "link": ({"from", "to", "relation"}, {"note"}),
    "unlink": ({"from", "to", "relation"}, set()),
    "map": ({"name", "path"}, _SOURCE_FIELDS),
    "unmap": ({"name", "path"}, set()),
    "review": ({"name"}, set()),
}


def _json_size(value) -> int:
    try:
        return len(json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8"))
    except (TypeError, ValueError, RecursionError) as exc:
        raise CodeGraphError("invalid_input", "输入必须是有效 JSON。") from exc


def _fields(value, required: set, optional: set) -> None:
    if not isinstance(value, dict) or required - value.keys() or value.keys() - required - optional:
        raise CodeGraphError("invalid_input", "操作字段缺失或包含未知字段。")
    if any(field != "parent" and item is None for field, item in value.items()):
        raise CodeGraphError("invalid_input", "只有 Module 的 parent 可以是 null。")


def _operation(change: dict) -> str:
    op = change.get("op") if isinstance(change, dict) else None
    if not isinstance(op, str) or op not in _FIELDS:
        raise CodeGraphError("invalid_input", "无效的改图操作。")
    required, optional = _FIELDS[op]
    _fields(change, required | {"op"}, optional)
    if op == "update" and optional.isdisjoint(change):
        raise CodeGraphError("invalid_input", "update 至少需要一个更新字段。")
    if "recursive" in change and type(change["recursive"]) is not bool:
        raise CodeGraphError("invalid_input", "recursive 必须是布尔值。")
    if "sources" in change:
        entries = change["sources"]
        if change["type"] != "Concept" or not isinstance(entries, list) or len(entries) > 12:
            raise CodeGraphError("invalid_input", "只有 Concept 可以附带最多 12 条源码映射。")
        for entry in entries:
            _fields(entry, {"path", "roles"}, _SOURCE_FIELDS - {"roles"})
    return op


def _node_view(connection: Connection, project_id: str, node) -> dict:
    parent = connection.execute(
        "SELECT name FROM nodes WHERE project_id = ? AND node_id = ?", (project_id, node["parent_id"])
    ).fetchone()
    return {
        "name": node["name"], "type": node["type"], "summary": node["summary"],
        "aliases": json.loads(node["aliases_json"]), "parent": parent["name"] if parent else None,
    }


def _delete(connection: Connection, project_id: str, change: dict, remaining: int):
    name = change["name"]
    recursive = change.get("recursive", False)
    try:
        scope = nodes.deletion_scope(connection, project_id, name, recursive=recursive)
    except CodeGraphError as exc:
        if exc.code != "scope_too_large":
            raise
        raise CodeGraphError("edit_limit", "删除范围超过本批上限，请拆小。") from exc
    affected = {row["node_id"]: row["name"] for row in scope}
    if len(affected) > remaining:
        raise CodeGraphError("edit_limit", "删除范围超过本批上限，请拆小。")

    placeholders = ",".join("?" for _ in affected)
    edges = connection.execute(
        f"""
        SELECT source_id, target_id, source.name AS "from", target.name AS "to", relation, note,
               source.reviewed_at AS source_review, target.reviewed_at AS target_review
        FROM relations
        JOIN nodes AS source ON source.node_id = source_id
        JOIN nodes AS target ON target.node_id = target_id
        WHERE relations.project_id = ?
          AND (source_id IN ({placeholders}) OR target_id IN ({placeholders}))
        ORDER BY source.name_key, relation, target.name_key
        LIMIT ?
        """,
        (project_id, *affected, *affected, remaining + 1),
    ).fetchall()
    files = connection.execute(
        f"""
        SELECT nodes.name, sources.path FROM sources JOIN nodes USING (project_id, node_id)
        WHERE project_id = ? AND node_id IN ({placeholders})
        ORDER BY nodes.name_key, path LIMIT ?
        """,
        (project_id, *affected, remaining + 1),
    ).fetchall()
    count = len(affected) + len(edges) + len(files)
    if count > remaining:
        raise CodeGraphError("edit_limit", "删除范围超过本批上限，请拆小。")
    survivors = {}
    for edge in edges:
        for side, field in (("source", "from"), ("target", "to")):
            node_id = edge[f"{side}_id"]
            if node_id not in affected and edge[f"{side}_review"] is not None:
                survivors[node_id] = edge[field]
    count += len(survivors)
    if count > remaining:
        raise CodeGraphError("edit_limit", "删除范围超过本批上限，请拆小。")
    nodes.clear_reviews(connection, project_id, *survivors)
    nodes.delete_node(connection, project_id, name, recursive=recursive)
    return ({
        "name": scope[0]["name"], "nodes": list(affected.values()),
        "relations": [{key: edge[key] for key in ("from", "to", "relation", "note")} for edge in edges],
        "files": [dict(row) for row in files],
    }, affected | survivors, set(survivors), count)


def _map(
    connection: Connection, project_id: str, paths: ProjectPaths, node, op: str, change: dict
) -> tuple[dict, bool]:
    if node["type"] != "Concept":
        raise CodeGraphError("invalid_input", "文件映射只能属于 Concept。")
    normalized = stored_file_path(change["path"]) if op == "unmap" else normalize_file_path(change["path"])
    before = sources.get_source(connection, project_id, node["node_id"], normalized)
    if op == "map":
        if before is None:
            normalized, _ = paths.resolve(project_id, normalized, connection=connection)
            before = sources.get_source(connection, project_id, node["node_id"], normalized)
        changed = sources.map_source(
            connection, project_id, paths, node["name"], normalized,
            **{field: change[field] for field in _SOURCE_FIELDS if field in change},
        )
        after = sources.get_source(connection, project_id, node["node_id"], normalized)
    else:
        sources.unmap_source(connection, project_id, node["name"], normalized)
        changed, after = True, None
    return {"path": normalized, "before": before, "after": after}, changed


def _apply(connection: Connection, project_id: str, paths: ProjectPaths, op: str, ch: dict, remaining: int):
    if op == "delete":
        return _delete(connection, project_id, ch, remaining)
    if op in ("link", "unlink"):
        left = nodes.lookup_name(connection, project_id, ch["from"])
        right = nodes.lookup_name(connection, project_id, ch["to"])
        key = (connection, project_id, left["name"], ch["relation"], right["name"])
        before = relations.relation_note(*key)
        if op == "link":
            changed = relations.link(*key, note=ch.get("note"))
            after = relations.relation_note(*key)
        else:
            relations.unlink(*key)
            changed, after = True, None
        touched = {node["node_id"]: node["name"] for node in (left, right)} if changed else {}
        invalidated = {node["node_id"] for node in (left, right) if changed and node["reviewed_at"] is not None}
        return ({"from": left["name"], "to": right["name"], "relation": ch["relation"],
                 "before": before, "after": after}, touched, invalidated, int(changed) + len(invalidated))

    name = ch["name"]
    if op == "create":
        node_id = nodes.create_node(
            connection, project_id, name=name, node_type=ch["type"], summary=ch["summary"],
            parent=ch.get("parent"), aliases=ch.get("aliases"),
        )
        node = nodes.lookup_name(connection, project_id, name)
        attached = []
        count = 1
        for entry in ch.get("sources", []):
            diff, changed = _map(connection, project_id, paths, node, "map", entry)
            attached.append(diff)
            count += int(changed)
        detail = _node_view(connection, project_id, node)
        if "sources" in ch:
            detail["sources"] = attached
        return detail, {node_id: node["name"]}, set(), count

    node = nodes.lookup_name(connection, project_id, name)
    if op in ("map", "unmap"):
        detail, changed = _map(connection, project_id, paths, node, op, ch)
        detail["name"] = node["name"]
        mapped = True
    else:
        if op == "rename":
            changed = nodes.rename_node(connection, project_id, name, ch["new_name"])
            name = ch["new_name"]
        elif op == "move":
            changed = nodes.move_node(connection, project_id, name, ch["parent"])
        else:
            changed = nodes.update_node(connection, project_id, name, summary=ch.get("summary"), aliases=ch.get("aliases"))
        before = _node_view(connection, project_id, node)
        after = _node_view(connection, project_id, nodes.lookup_name(connection, project_id, name))
        detail = {"name": after["name"], "before": before, "after": after}
        mapped = False
    touched = {node["node_id"]: detail["name"]} if changed else {}
    invalidated = set(touched) if node["reviewed_at"] is not None else set()
    return detail, touched, invalidated, int(changed) + (len(invalidated) if mapped else 0)


def edit(
    projects: Projects, project_id: str, changes: list[dict], *, revision: int | None = None,
    preview: bool = False, output_budget: int = MAX_OUTPUT_BYTES,
) -> dict:
    """Execute one ordered batch on the shared store and return a serializable receipt."""
    operation = None
    actual_revision = None
    try:
        if type(preview) is not bool or (revision is not None and (type(revision) is not int or revision < 0)):
            raise CodeGraphError("invalid_input", "preview 或 revision 不合法。")
        if not preview and revision is None:
            raise CodeGraphError("invalid_input", "正式提交必须提供 revision。")
        if not isinstance(changes, list) or not 1 <= len(changes) <= MAX_OPERATIONS:
            raise CodeGraphError("edit_limit", "每批允许 1–32 项改图操作。")
        if _json_size(changes) > MAX_INPUT_BYTES:
            raise CodeGraphError("edit_limit", "改图输入超过 128 KiB。")
        if any(isinstance(change, dict) and change.get("op") == "review" for change in changes):
            for operation, change in enumerate(changes):
                if _operation(change) != "review":
                    raise CodeGraphError("invalid_input", "复核必须在独立批次执行。")
            return review.execute(projects, project_id, changes, revision=revision, preview=preview,
                                  output_budget=output_budget, max_changed=MAX_CHANGED)

        with projects.store.transaction(write=True) as connection:
            actual_revision = projects.get(project_id, connection=connection)["revision"]
            if revision is not None and revision != actual_revision:
                raise CodeGraphError("revision_conflict", "图已变化，请重新查询后提交。")
            if preview:
                connection.execute("SAVEPOINT preview")
            paths = ProjectPaths(projects)
            affected: dict[int, str] = {}
            invalidated: set[int] = set()
            details = []
            remaining = MAX_CHANGED
            for operation, change in enumerate(changes):
                op = _operation(change)
                detail, touched, cleared, count = _apply(connection, project_id, paths, op, change, remaining)
                remaining -= count
                if remaining < 0:
                    raise CodeGraphError("edit_limit", "改图超过本批变更上限，请拆小。")
                if preview:
                    details.append({"op": op, **detail})
                affected.update(touched)
                invalidated.update(cleared)

            changed = remaining != MAX_CHANGED
            result = {
                "ok": True, "project_id": project_id, "revision": actual_revision,
                "committed": not preview,
            }
            if preview:
                result.update(preview=details, invalidated_reviews=sorted(
                    (affected[node_id] for node_id in invalidated), key=nodes.name_key
                ))
            else:
                result.update(changed=changed, affected=sorted(affected.values(), key=nodes.name_key))
                if changed:
                    result["revision"] += 1
            operation = None
            if _json_size(result) > output_budget:
                raise CodeGraphError("output_budget", "完整改图回执超过输出上限，请拆小。")
            if preview:
                connection.execute("ROLLBACK TO preview")
                connection.execute("RELEASE preview")
            elif changed:
                connection.execute("UPDATE projects SET revision = revision + 1 WHERE project_id = ?", (project_id,))
        return result
    except CodeGraphError as exc:
        result = {"ok": False, "error": exc.code, "message": str(exc), "committed": False}
        if operation is not None:
            result["operation"] = operation
        if exc.code == "revision_conflict":
            result["revision"] = actual_revision
        return result
