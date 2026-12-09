from __future__ import annotations

import json
from pathlib import Path
from sqlite3 import Connection

from ..registration import RegistrationError, canonical_workspace_root
from . import nodes, observation, relations, sources
from .paths import ProjectPaths
from .projects import Projects
from .query import MAX_OUTPUT_BYTES, json_size, page, validate_window
from .store import CodeGraphError


_DIRECTION = {"depends_on": "outgoing", "used_by": "incoming", "related_to": "undirected"}
_CARD_PRIORITY = ("files", "depends_on", "children", "related_to", "used_by")
_SQLITE_MAX = (1 << 63) - 1


def _error(exc: CodeGraphError) -> dict:
    return {"ok": False, "error": exc.code, "message": str(exc)}


def _conflict(revision: int) -> dict:
    return {"ok": False, "error": "revision_conflict", "message": "图已变化，请重新查询。", "revision": revision}


def _alias_labels(row) -> dict:
    labels = [alias["text"] for alias in json.loads(row["aliases_json"])]
    return {"alias_labels": labels} if labels else {}


def graph_project(
    projects: Projects, *, workspace_path: str | Path | None = None, project_id: str | None = None,
    limit: int = 12, offset: int = 0, revision: int | None = None, output_budget: int = MAX_OUTPUT_BYTES,
    view: str = "modules", card_aliases: bool = False,
) -> dict:
    try:
        if (workspace_path is None) == (project_id is None):
            raise CodeGraphError("invalid_input", "请在 workspace_path 和 project_id 中选择一项。")
        if view not in ("modules", "overview") or (view == "overview" and offset and revision is None):
            raise CodeGraphError("invalid_input", "环顾续读需提供图修订。")
        validate_window(limit, offset, revision)
        with projects.store.transaction() as connection:
            project = (
                projects.get(project_id, connection=connection) if project_id is not None
                else projects.match(workspace_path, connection=connection)
            )
            if revision is not None and revision != project["revision"]:
                return _conflict(project["revision"])
            if view == "overview":
                rows = nodes.list_children(connection, project["project_id"], None)
            else:
                rows = nodes.list_children(
                    connection, project["project_id"], None, limit=limit + 1, offset=min(offset, _SQLITE_MAX)
                )
        try:
            root_available = workspace_path is not None or canonical_workspace_root(project["root"]) == Path(project["root"])
        except RegistrationError:
            root_available = False
        if view == "overview":
            return observation.overview(project, rows, limit=limit, offset=offset,
                                        budget=output_budget, root_available=root_available)
        result = {key: project[key] for key in ("project_id", "name", "root", "summary", "revision")}
        result.update(ok=True, root_available=root_available)
        modules = [{"name": row["name"], "summary": row["summary"]} |
                   (_alias_labels(row) if card_aliases else {}) for row in rows[:limit]]
        return page(result, "modules", modules,
                    offset=offset, more=len(rows) > limit, budget=output_budget)
    except CodeGraphError as exc:
        return _error(exc)


def _children(connection: Connection, project_id: str, node_id: int, limit: int, offset: int = 0,
              *, browser_fields: bool = False) -> list[dict]:
    rows = connection.execute(
        """
        SELECT child.name, child.type, child.summary, child.aliases_json,
               EXISTS(SELECT 1 FROM nodes WHERE project_id = :project AND parent_id = child.node_id) AS has_children,
               :browser AND EXISTS(SELECT 1 FROM sources WHERE project_id = :project AND node_id = child.node_id)
                 AS has_files
        FROM nodes AS child WHERE child.project_id = :project AND child.parent_id = :node
        ORDER BY child.name_key LIMIT :limit OFFSET :offset
        """,
        {"project": project_id, "node": node_id, "limit": limit, "offset": offset, "browser": browser_fields},
    )
    return [{"name": row["name"], "type": row["type"], "summary": row["summary"],
             "has_children": bool(row["has_children"])} |
            (_alias_labels(row) | {"has_files": bool(row["has_files"])} if browser_fields else {}) for row in rows]


def _total_groups(connection: Connection, project_id: str, node_id: int) -> dict:
    totals = connection.execute(
        """
        SELECT
          (SELECT count(*) FROM nodes WHERE project_id = :project AND parent_id = :node) AS children,
          (SELECT count(*) FROM sources WHERE project_id = :project AND node_id = :node) AS files,
          (SELECT count(*) FROM relations WHERE project_id = :project AND source_id = :node
             AND relation = 'depends_on') AS depends_on,
          (SELECT count(*) FROM relations WHERE project_id = :project AND target_id = :node
             AND relation = 'depends_on') AS used_by,
          (SELECT count(*) FROM relations WHERE project_id = :project AND source_id = :node
             AND relation = 'related_to')
          + (SELECT count(*) FROM relations WHERE project_id = :project AND target_id = :node
             AND relation = 'related_to') AS related_to
        """,
        {"project": project_id, "node": node_id},
    ).fetchone()
    return dict(totals)


def _card(connection: Connection, project_id: str, node, result: dict, limit: int, budget: int) -> dict:
    name = node["name"]
    node_id = node["node_id"]
    ancestors = [row["name"] for row in nodes.ancestors(connection, project_id, node_id)]
    parent = ancestors[-1] if ancestors else None
    groups = {"children": _children(connection, project_id, node_id, limit)}
    for group, direction in _DIRECTION.items():
        groups[group] = [
            {key: row[key] for key in ("name", "type", "summary", "note")}
            for row in relations.list_relations(connection, project_id, name, limit=limit, direction=direction)
        ]
    if node["type"] == "Concept":
        groups["files"] = sources.list_sources(connection, project_id, name, limit=limit)
        result.update(reviewed_at=node["reviewed_at"], source_status="not_checked")
    totals = _total_groups(connection, project_id, node_id)
    result.update(
        summary=node["summary"], aliases=json.loads(node["aliases_json"]), parent=parent, **groups,
    )
    visible = ancestors.copy() if len(ancestors) <= 16 else ancestors[:8] + ancestors[-8:]
    while True:
        result["ancestors"] = visible
        if len(visible) < len(ancestors):
            result["ancestors_omitted"] = len(ancestors) - len(visible)
        result["more"] = {
            group: {"total": totals[group], "returned": len(rows)}
            for group, rows in groups.items() if len(rows) < totals[group]
        }
        if json_size(result) <= budget:
            return result
        removable = max(reversed(_CARD_PRIORITY), key=lambda group: len(groups.get(group, ())))
        if groups.get(removable):
            groups[removable].pop()
            result["reason"] = "output_budget"
        elif len(visible) > 1:
            visible.pop(len(visible) // 2 if len(visible) > 2 else 0)
            result["reason"] = "output_budget"
        else:
            raise CodeGraphError("output_budget", "输出上限不足以返回完整概念信息。")


def graph_inspect(
    projects: Projects, project_id: str, name: str | None = None, *, path: str | None = None,
    view: str = "card", limit: int | None = None,
    offset: int = 0, revision: int | None = None, output_budget: int = MAX_OUTPUT_BYTES, browser_fields: bool = False,
) -> dict:
    try:
        if view not in ("card", "children", "relations", "files") or (view == "card" and offset != 0):
            raise CodeGraphError("invalid_input", "卡片不接受 offset，需为直接列表选择视图。")
        if (name is None) == (path is None) or (path is not None and view != "files"):
            raise CodeGraphError("invalid_input", "文件反查只在 files 视图接受 path，其他调用使用 name。")
        if path is not None and offset and revision is None:
            raise CodeGraphError("invalid_input", "文件反查续页需提供图修订。")
        if limit is None:
            limit = 8 if view == "card" else 20
        validate_window(limit, offset, revision, max_limit=20 if view == "card" else 50)
        with projects.store.transaction() as connection:
            project = projects.get(project_id, connection=connection)
            if revision is not None and revision != project["revision"]:
                return _conflict(project["revision"])
            if path is not None:
                relative, _ = ProjectPaths(projects).resolve(project_id, path, connection=connection)
                rows = sources.list_mapped_nodes(connection, project_id, relative, limit=limit + 1,
                                                 offset=min(offset, _SQLITE_MAX))
                return page({"ok": True, "project_id": project_id, "revision": project["revision"], "path": relative},
                            "mappings", rows[:limit], offset=offset, more=len(rows) > limit, budget=output_budget)
            node = nodes.lookup_name(connection, project_id, name)
            result = {
                "ok": True, "project_id": project_id, "revision": project["revision"],
                "name": node["name"], "type": node["type"],
            }
            if view == "card":
                return _card(connection, project_id, node, result, limit, output_budget)
            sql_offset = min(offset, _SQLITE_MAX)
            if view == "children":
                rows = _children(connection, project_id, node["node_id"], limit + 1, sql_offset,
                                 browser_fields=browser_fields)
                for child in rows:
                    child["parent"] = node["name"]
            elif view == "relations":
                rows = relations.list_relations(connection, project_id, node["name"], limit=limit + 1, offset=sql_offset)
            else:
                rows = sources.list_sources(connection, project_id, node["name"], limit=limit + 1, offset=sql_offset)
        return page(result, view, rows[:limit], offset=offset, more=len(rows) > limit, budget=output_budget)
    except CodeGraphError as exc:
        return _error(exc)
