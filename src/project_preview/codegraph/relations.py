from __future__ import annotations

from sqlite3 import Connection

from .nodes import clear_reviews, lookup_name, validate_text
from .store import CodeGraphError


def _key(connection: Connection, project_id: str, source: str, relation: str, target: str) -> tuple:
    if relation not in ("depends_on", "related_to"):
        raise CodeGraphError("invalid_input", "无效的横向关系类型。")
    first = lookup_name(connection, project_id, source)["node_id"]
    second = lookup_name(connection, project_id, target)["node_id"]
    if first == second:
        raise CodeGraphError("invalid_input", "横向关系必须连接两个不同节点。")
    if relation == "related_to":
        first, second = sorted((first, second))
    return project_id, first, relation, second


def link(connection: Connection, project_id: str, source: str, relation: str, target: str,
         *, note: str | None = None) -> bool:
    key = _key(connection, project_id, source, relation, target)
    existing = connection.execute(
        "SELECT note FROM relations WHERE project_id = ? AND source_id = ? AND relation = ? AND target_id = ?",
        key,
    ).fetchone()
    if note is None:
        if existing is not None:
            return False
        note = ""
    validate_text(note, "关系注记", 240)
    if existing is not None and existing["note"] == note:
        return False
    connection.execute(
        "INSERT INTO relations(project_id, source_id, relation, target_id, note) VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(project_id, source_id, relation, target_id) DO UPDATE SET note = excluded.note",
        (*key, note),
    )
    clear_reviews(connection, project_id, key[1], key[3])
    return True


def relation_note(connection: Connection, project_id: str, source: str, relation: str, target: str) -> str | None:
    row = connection.execute(
        "SELECT note FROM relations WHERE project_id = ? AND source_id = ? AND relation = ? AND target_id = ?",
        _key(connection, project_id, source, relation, target),
    ).fetchone()
    return row["note"] if row is not None else None


def unlink(connection: Connection, project_id: str, source: str, relation: str, target: str) -> None:
    key = _key(connection, project_id, source, relation, target)
    deleted = connection.execute(
        "DELETE FROM relations WHERE project_id = ? AND source_id = ? AND relation = ? AND target_id = ?", key
    )
    if deleted.rowcount == 0:
        raise CodeGraphError("relation_not_found", "指定的横向关系不存在。")
    clear_reviews(connection, project_id, key[1], key[3])


def list_relations(connection: Connection, project_id: str, name: str, *,
                   limit: int = -1, offset: int = 0, direction: str | None = None) -> list[dict]:
    node_id = lookup_name(connection, project_id, name)["node_id"]
    rows = connection.execute(
        """
        WITH incident AS (
            SELECT target_id AS neighbor, relation, note,
                   CASE WHEN relation = 'related_to' THEN 'undirected' ELSE 'outgoing' END AS direction
            FROM relations WHERE project_id = :project AND source_id = :node
            UNION ALL
            SELECT source_id, relation, note,
                   CASE WHEN relation = 'related_to' THEN 'undirected' ELSE 'incoming' END
            FROM relations WHERE project_id = :project AND target_id = :node
        )
        SELECT relation, direction, nodes.name, nodes.type, nodes.summary, incident.note
        FROM incident JOIN nodes ON nodes.node_id = incident.neighbor
        WHERE :direction IS NULL OR direction = :direction
        ORDER BY CASE direction WHEN 'outgoing' THEN 0 WHEN 'incoming' THEN 1 ELSE 2 END, nodes.name_key
        LIMIT :limit OFFSET :offset
        """,
        {"project": project_id, "node": node_id, "limit": limit, "offset": offset, "direction": direction},
    )
    return [dict(row) for row in rows]
