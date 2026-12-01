from __future__ import annotations

import json
from sqlite3 import Connection, Row

from .nodes import clear_reviews, lookup_name, validate_text
from .paths import ProjectPaths, normalize_file_path, stored_file_path
from .store import CodeGraphError


ROLES = ("contract", "implementation", "consumer", "test", "documentation")


def _concept_id(connection: Connection, project_id: str, name: str) -> int:
    node = lookup_name(connection, project_id, name)
    if node["type"] != "Concept":
        raise CodeGraphError("invalid_input", "文件映射只能属于 Concept。")
    return node["node_id"]


def _get(connection: Connection, project_id: str, node_id: int, path: str) -> Row | None:
    return connection.execute(
        "SELECT roles_json, symbols_json, note FROM sources WHERE project_id = ? AND node_id = ? AND path = ?",
        (project_id, node_id, path),
    ).fetchone()


def _roles(roles: list[str]) -> list[str]:
    if not isinstance(roles, list) or not roles or any(role not in ROLES for role in roles):
        raise CodeGraphError("invalid_input", "映射角色必须是有效的非空数组。")
    return [role for role in ROLES if role in roles]


def _symbols(symbols: list[str]) -> list[str]:
    if not isinstance(symbols, list) or len(symbols) > 12:
        raise CodeGraphError("invalid_input", "映射最多接受 12 个定位词。")
    return list(dict.fromkeys(validate_text(value, "定位词", 160, required=True) for value in symbols))


def map_source(connection: Connection, project_id: str, paths: ProjectPaths, name: str, path: str, *,
               roles: list[str] | None = None, symbols: list[str] | None = None,
               note: str | None = None) -> bool:
    node_id = _concept_id(connection, project_id, name)
    path = normalize_file_path(path)
    existing = _get(connection, project_id, node_id, path)
    if existing is None:
        path, _ = paths.resolve(project_id, path, connection=connection)
        existing = _get(connection, project_id, node_id, path)
    current_roles = json.loads(existing["roles_json"]) if existing else []
    current_symbols = json.loads(existing["symbols_json"]) if existing else []
    current_note = existing["note"] if existing else ""
    roles = _roles(roles) if roles is not None else current_roles
    symbols = _symbols(symbols) if symbols is not None else current_symbols
    note = validate_text(note, "映射注记", 240) if note is not None else current_note
    if not roles:
        raise CodeGraphError("invalid_input", "新映射必须指定角色。")
    if existing and (roles, symbols, note) == (current_roles, current_symbols, current_note):
        return False
    connection.execute(
        "INSERT INTO sources(project_id, node_id, path, roles_json, symbols_json, note) VALUES (?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(project_id, node_id, path) DO UPDATE "
        "SET roles_json = excluded.roles_json, symbols_json = excluded.symbols_json, note = excluded.note",
        (project_id, node_id, path, json.dumps(roles), json.dumps(symbols, ensure_ascii=False), note),
    )
    clear_reviews(connection, project_id, node_id)
    return True


def unmap_source(connection: Connection, project_id: str, name: str, path: str) -> None:
    node_id = _concept_id(connection, project_id, name)
    path = stored_file_path(path)
    deleted = connection.execute(
        "DELETE FROM sources WHERE project_id = ? AND node_id = ? AND path = ?",
        (project_id, node_id, path),
    )
    if not deleted.rowcount:
        raise CodeGraphError("source_not_found", "指定的映射不存在。")
    clear_reviews(connection, project_id, node_id)


def _source(row: Row) -> dict:
    return {
        "path": row["path"], "roles": json.loads(row["roles_json"]),
        "symbols": json.loads(row["symbols_json"]), "note": row["note"],
    }


def get_source(connection: Connection, project_id: str, node_id: int, path: str) -> dict | None:
    path = stored_file_path(path)
    row = _get(connection, project_id, node_id, path)
    return {"path": path, "roles": json.loads(row["roles_json"]),
            "symbols": json.loads(row["symbols_json"]), "note": row["note"]} if row is not None else None


def list_sources(connection: Connection, project_id: str, name: str, *,
                 limit: int = -1, offset: int = 0) -> list[dict]:
    node_id = lookup_name(connection, project_id, name)["node_id"]
    rows = connection.execute(
        "SELECT path, roles_json, symbols_json, note FROM sources "
        "WHERE project_id = ? AND node_id = ? ORDER BY path LIMIT ? OFFSET ?",
        (project_id, node_id, limit, offset),
    )
    return [_source(row) for row in rows]


def list_mapped_nodes(connection: Connection, project_id: str, path: str, *,
                      limit: int = -1, offset: int = 0) -> list[dict]:
    rows = connection.execute(
        "SELECT nodes.name, sources.path, roles_json, symbols_json, note FROM sources "
        "JOIN nodes USING (project_id, node_id) WHERE project_id = ? AND path = ? "
        "ORDER BY nodes.name_key LIMIT ? OFFSET ?",
        (project_id, stored_file_path(path), limit, offset),
    )
    return [{"name": row["name"], **_source(row)} for row in rows]
