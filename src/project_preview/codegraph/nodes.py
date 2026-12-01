from __future__ import annotations

import json
import sqlite3
import unicodedata

from .store import CodeGraphError


def name_key(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).split()).casefold()


def _name(text: str) -> tuple[str, str]:
    if not isinstance(text, str) or any(
        unicodedata.category(char) in ("Cc", "Cs", "Zl", "Zp") for char in text
    ):
        raise CodeGraphError("invalid_input", "名称不能包含控制字符、换行或无效 Unicode 字符。")
    display = text.strip()
    key = name_key(display)
    if not key or len(display) > 120:
        raise CodeGraphError("invalid_input", "名称必须为 1–120 个字符。")
    return display, key


def validate_text(value: str, label: str, limit: int, *, required: bool = False) -> str:
    if (
        not isinstance(value, str)
        or len(value) > limit
        or (required and not value.strip())
        or any(char == "\x00" or unicodedata.category(char) == "Cs" for char in value)
    ):
        raise CodeGraphError("invalid_input", f"{label}必须为有效文本，长度上限为 {limit}。")
    return value


def _aliases(value: list[dict], own_key: str) -> str:
    if not isinstance(value, list) or len(value) > 20:
        raise CodeGraphError("invalid_input", "别名必须是最多 20 项的对象数组。")
    aliases = []
    keys = set()
    for alias in value:
        if not isinstance(alias, dict) or "text" not in alias or alias.keys() - {"text", "note"}:
            raise CodeGraphError("invalid_input", "每个别名必须有 text，可选 note。")
        display, key = _name(alias["text"])
        if key == own_key:
            raise CodeGraphError("name_conflict", "别名与本节点正式名称等价，请先移除该别名。")
        if key in keys:
            raise CodeGraphError("invalid_input", "同一节点的别名重复。")
        keys.add(key)
        note = validate_text(alias.get("note", ""), "别名语境", 160)
        aliases.append({"text": display, "note": note} if note else {"text": display})
    return json.dumps(aliases, ensure_ascii=False)


def lookup_name(connection: sqlite3.Connection, project_id: str, name: str) -> sqlite3.Row:
    _, key = _name(name)
    row = connection.execute(
        "SELECT * FROM nodes WHERE project_id = ? AND name_key = ?", (project_id, key)
    ).fetchone()
    if row is None:
        raise CodeGraphError("name_not_found", f"未找到正式名称：{name}")
    return row


def _parent_id(connection: sqlite3.Connection, project_id: str, node_type: str, parent: str | None) -> int | None:
    if parent is None:
        if node_type != "Module":
            raise CodeGraphError("invalid_parent", "Concept 必须有父节点。")
        return None
    try:
        row = lookup_name(connection, project_id, parent)
    except CodeGraphError as exc:
        raise CodeGraphError("invalid_parent", f"无效的父节点正式名称：{parent}") from exc
    if node_type == "Module" and row["type"] != "Module":
        raise CodeGraphError("invalid_parent", "Module 的父节点必须是 Module。")
    return row["node_id"]


def _write_name(connection: sqlite3.Connection, statement: str, parameters: tuple) -> sqlite3.Cursor:
    try:
        return connection.execute(statement, parameters)
    except sqlite3.IntegrityError as exc:
        if exc.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_UNIQUE:
            raise CodeGraphError("name_conflict", "项目内已有等价的正式名称。") from exc
        raise


def create_node(
    connection: sqlite3.Connection,
    project_id: str,
    *,
    name: str,
    node_type: str,
    summary: str,
    parent: str | None = None,
    aliases: list[dict] | None = None,
) -> int:
    if node_type not in ("Module", "Concept"):
        raise CodeGraphError("invalid_input", "节点类型必须是 Module 或 Concept。")
    display, key = _name(name)
    summary = validate_text(summary, "摘要", 500, required=True)
    aliases_json = _aliases([] if aliases is None else aliases, key)
    parent_id = _parent_id(connection, project_id, node_type, parent)
    cursor = _write_name(
        connection,
        "INSERT INTO nodes(project_id, type, name, name_key, parent_id, summary, aliases_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (project_id, node_type, display, key, parent_id, summary, aliases_json),
    )
    return cursor.lastrowid


def update_node(
    connection: sqlite3.Connection,
    project_id: str,
    name: str,
    *,
    summary: str | None = None,
    aliases: list[dict] | None = None,
) -> bool:
    node = lookup_name(connection, project_id, name)
    new_summary = node["summary"] if summary is None else validate_text(summary, "摘要", 500, required=True)
    new_aliases = node["aliases_json"] if aliases is None else _aliases(aliases, node["name_key"])
    if new_summary == node["summary"] and json.loads(new_aliases) == json.loads(node["aliases_json"]):
        return False
    connection.execute(
        "UPDATE nodes SET summary = ?, aliases_json = ?, reviewed_at = NULL "
        "WHERE project_id = ? AND node_id = ?",
        (new_summary, new_aliases, project_id, node["node_id"]),
    )
    return True


def rename_node(connection: sqlite3.Connection, project_id: str, name: str, new_name: str) -> bool:
    node = lookup_name(connection, project_id, name)
    display, key = _name(new_name)
    if display == node["name"]:
        return False
    _aliases(json.loads(node["aliases_json"]), key)
    _write_name(
        connection,
        "UPDATE nodes SET name = ?, name_key = ?, reviewed_at = NULL WHERE project_id = ? AND node_id = ?",
        (display, key, project_id, node["node_id"]),
    )
    return True


def ancestors(connection: sqlite3.Connection, project_id: str, node_id: int) -> list[sqlite3.Row]:
    return connection.execute(
        """
        WITH RECURSIVE lineage(node_id, parent_id, depth) AS (
            SELECT node_id, parent_id, 0 FROM nodes WHERE project_id = :project AND node_id = :node
            UNION ALL
            SELECT parent.node_id, parent.parent_id, lineage.depth + 1
            FROM nodes AS parent JOIN lineage ON parent.node_id = lineage.parent_id
            WHERE parent.project_id = :project
        )
        SELECT nodes.* FROM lineage JOIN nodes USING (node_id)
        WHERE lineage.depth > 0 ORDER BY lineage.depth DESC
        """,
        {"project": project_id, "node": node_id},
    ).fetchall()


def move_node(connection: sqlite3.Connection, project_id: str, name: str, parent: str | None) -> bool:
    node = lookup_name(connection, project_id, name)
    parent_id = _parent_id(connection, project_id, node["type"], parent)
    if parent_id == node["parent_id"]:
        return False
    if parent_id is not None and (
        parent_id == node["node_id"]
        or any(row["node_id"] == node["node_id"] for row in ancestors(connection, project_id, parent_id))
    ):
        raise CodeGraphError("contains_cycle", "移动会使节点成为自身的祖先。")
    connection.execute(
        "UPDATE nodes SET parent_id = ?, reviewed_at = NULL WHERE project_id = ? AND node_id = ?",
        (parent_id, project_id, node["node_id"]),
    )
    return True


def list_children(
    connection: sqlite3.Connection, project_id: str, parent_id: int | None, *, limit: int = -1, offset: int = 0
) -> list[sqlite3.Row]:
    return connection.execute(
        "SELECT * FROM nodes WHERE project_id = ? AND parent_id IS ? ORDER BY name_key LIMIT ? OFFSET ?",
        (project_id, parent_id, limit, offset),
    ).fetchall()


def descendants(
    connection: sqlite3.Connection, project_id: str, node_id: int, *, max_nodes: int = 5000
) -> list[sqlite3.Row]:
    rows = connection.execute(
        """
        WITH RECURSIVE subtree(node_id, depth) AS (
            SELECT node_id, 0 FROM nodes WHERE project_id = :project AND node_id = :node
            UNION ALL
            SELECT child.node_id, subtree.depth + 1
            FROM nodes AS child JOIN subtree ON child.parent_id = subtree.node_id
            WHERE child.project_id = :project
            LIMIT :probe
        )
        SELECT nodes.*, subtree.depth FROM subtree JOIN nodes USING (node_id)
        WHERE subtree.depth > 0 ORDER BY nodes.name_key
        """,
        {"project": project_id, "node": node_id, "probe": max_nodes + 2},
    ).fetchall()
    if len(rows) > max_nodes:
        raise CodeGraphError("scope_too_large", "子树超过查询上限，请缩小范围。")
    return rows


def deletion_scope(
    connection: sqlite3.Connection, project_id: str, name: str, *, recursive: bool = False
) -> list[sqlite3.Row]:
    node = lookup_name(connection, project_id, name)
    if recursive is not True:
        if list_children(connection, project_id, node["node_id"], limit=1):
            raise CodeGraphError("non_leaf", "删除有子节点的节点需要显式 recursive=true。")
        return [node]
    return [node, *descendants(connection, project_id, node["node_id"])]


def delete_node(connection: sqlite3.Connection, project_id: str, name: str, *, recursive: bool = False) -> list[str]:
    scope = deletion_scope(connection, project_id, name, recursive=recursive)
    # Removing leaves first avoids SQLite's foreign-key cascade recursion limit.
    deepest_first = sorted(scope[1:], key=lambda row: -row["depth"]) + scope[:1]
    connection.executemany(
        "DELETE FROM nodes WHERE project_id = ? AND node_id = ?",
        ((project_id, node["node_id"]) for node in deepest_first),
    )
    return [node["name"] for node in scope]


def delete_project_nodes(connection: sqlite3.Connection, project_id: str) -> None:
    rows = connection.execute(
        """
        WITH RECURSIVE tree(node_id, depth) AS (
            SELECT node_id, 0 FROM nodes WHERE project_id = :project AND parent_id IS NULL
            UNION ALL
            SELECT nodes.node_id, tree.depth + 1
            FROM nodes JOIN tree ON nodes.parent_id = tree.node_id
            WHERE nodes.project_id = :project
        )
        SELECT node_id FROM tree ORDER BY depth DESC
        """,
        {"project": project_id},
    ).fetchall()
    connection.executemany(
        "DELETE FROM nodes WHERE project_id = ? AND node_id = ?",
        ((project_id, node["node_id"]) for node in rows),
    )


def clear_reviews(connection: sqlite3.Connection, project_id: str, *node_ids: int) -> None:
    connection.executemany(
        "UPDATE nodes SET reviewed_at = NULL WHERE project_id = ? AND node_id = ? AND reviewed_at IS NOT NULL",
        ((project_id, node_id) for node_id in node_ids),
    )
