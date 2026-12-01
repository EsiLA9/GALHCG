from __future__ import annotations

import json
import time
from collections import defaultdict
from sqlite3 import Connection

from . import nodes, relations, review
from .paths import ProjectPaths, stored_file_path
from .projects import Projects
from .query import MAX_OUTPUT_BYTES, json_size, page, validate_window
from .store import CodeGraphError


ATTENTION_LIMIT = 3
ATTENTION_CHILDREN = 8
ATTENTION_DEPTH = 5


def _attention(connection: Connection, project_id: str, limit: int) -> dict:
    rows = connection.execute(
        """
        WITH RECURSIVE levels(node_id, depth) AS (
            SELECT node_id, 1 FROM nodes WHERE project_id = :project AND parent_id IS NULL
            UNION ALL
            SELECT node.node_id, levels.depth + 1
            FROM nodes AS node JOIN levels ON node.parent_id = levels.node_id
            WHERE node.project_id = :project
        ), child_counts AS (
            SELECT parent_id, count(*) AS children FROM nodes
            WHERE project_id = :project AND parent_id IS NOT NULL GROUP BY parent_id
        ), metrics AS (
            SELECT node.name, node.name_key, levels.depth, coalesce(child_counts.children, 0) AS children
            FROM levels JOIN nodes AS node ON node.node_id = levels.node_id
            LEFT JOIN child_counts ON child_counts.parent_id = node.node_id
        )
        SELECT name, depth, children FROM metrics
        WHERE children >= :children OR depth >= :depth
        ORDER BY max(1.0 * children / :children, 1.0 * depth / :depth) DESC, name_key
        LIMIT :limit
        """,
        {"project": project_id, "children": ATTENTION_CHILDREN, "depth": ATTENTION_DEPTH,
         "limit": min(limit, ATTENTION_LIMIT)},
    )
    results = []
    for row in rows:
        entry = {"name": row["name"]}
        if row["children"] >= ATTENTION_CHILDREN:
            entry["children"] = row["children"]
        if row["depth"] >= ATTENTION_DEPTH:
            entry["depth"] = row["depth"]
        results.append(entry)
    return {"level": "watch" if results else "quiet", "results": results}


def _summary(connection: Connection, project_id: str) -> dict:
    row = connection.execute(
        """
        SELECT count(*) FILTER (WHERE type = 'Module') AS modules,
               count(*) FILTER (WHERE type = 'Concept') AS concepts,
               count(*) FILTER (WHERE type = 'Concept' AND reviewed_at IS NULL) AS unreviewed_concepts,
               (SELECT count(*) FROM relations WHERE project_id = :project) AS relations,
               (SELECT count(*) FROM sources WHERE project_id = :project) AS mappings
        FROM nodes WHERE project_id = :project
        """,
        {"project": project_id},
    ).fetchone()
    return dict(row)


def _quality(connection: Connection, project_id: str, name: str | None) -> list[dict]:
    root = nodes.lookup_name(connection, project_id, name) if name is not None else None
    scope = None if root is None else {
        root["node_id"], *(row["node_id"] for row in nodes.descendants(connection, project_id, root["node_id"]))
    }
    records = connection.execute(
        """
        SELECT node_id, name, name_key, type, aliases_json,
               EXISTS (SELECT 1 FROM nodes AS child WHERE child.project_id = :project
                       AND child.parent_id = node.node_id) AS has_children,
               EXISTS (SELECT 1 FROM sources WHERE project_id = :project
                       AND sources.node_id = node.node_id) AS has_sources
        FROM nodes AS node WHERE project_id = :project ORDER BY name_key LIMIT 5001
        """,
        {"project": project_id},
    ).fetchall()
    if len(records) > 5000:
        raise CodeGraphError("scope_too_large", "词义质量核对需要完整项目词汇，项目超过 5000 节点。")
    occurrences = defaultdict(set)
    candidates = []
    issues = []
    for node in records:
        node_id = node["node_id"]
        included = scope is None or node_id in scope
        occurrences[node["name_key"]].add(node_id)
        for alias in json.loads(node["aliases_json"]):
            key = nodes.name_key(alias["text"])
            occurrences[key].add(node_id)
            if included and not alias.get("note", "").strip():
                candidates.append((key, node["name"], alias["text"]))
        if included and node["type"] == "Concept" and not node["has_children"] and not node["has_sources"]:
            issues.append({"kind": "unmapped_leaf", "name": node["name"]})
    issues.extend({"kind": "ambiguous_alias_without_note", "name": name, "alias": alias, "count": len(occurrences[key])}
                  for key, name, alias in candidates if len(occurrences[key]) > 1)
    rows = connection.execute(
        """
        SELECT node_id, name, path, note FROM sources JOIN nodes USING (project_id, node_id)
        WHERE project_id = :project ORDER BY path, name_key LIMIT 20001
        """,
        {"project": project_id},
    )
    for index, row in enumerate(rows):
        if index == 20000:
            raise CodeGraphError("scope_too_large", "质量核对超过映射上限。")
        if (scope is None or row["node_id"] in scope) and not row["note"].strip():
            issues.append({"kind": "source_without_note", "name": row["name"], "path": row["path"]})
    return sorted(issues, key=lambda item: (
        item["kind"], nodes.name_key(item["name"]), item.get("path", ""), item.get("alias", ""),
    ))


def _mapped_page(connection: Connection, project_id: str, name: str | None, path: str | None,
                 limit: int, offset: int) -> list:
    node_id = nodes.lookup_name(connection, project_id, name)["node_id"] if name is not None else None
    return connection.execute(
        """
        WITH RECURSIVE scope(node_id) AS (
            SELECT :node WHERE :node IS NOT NULL
            UNION ALL
            SELECT child.node_id FROM nodes AS child JOIN scope ON child.parent_id = scope.node_id
            WHERE child.project_id = :project
        )
        SELECT nodes.node_id, nodes.name, nodes.reviewed_at, sources.path, sources.review_digest
        FROM sources JOIN nodes USING (project_id, node_id)
        WHERE project_id = :project AND (:path IS NULL OR sources.path = :path)
          AND (:node IS NULL OR node_id IN (SELECT node_id FROM scope))
        ORDER BY sources.path, nodes.name_key
        LIMIT :limit OFFSET :offset
        """,
        {"project": project_id, "node": node_id, "path": path, "limit": limit, "offset": min(offset, (1 << 63) - 1)},
    ).fetchall()


def _neighbors(connection: Connection, project_id: str, rows: list) -> dict:
    result = {}
    for row in rows:
        node_id = row["node_id"]
        if node_id in result:
            continue
        entries = relations.list_relations(connection, project_id, row["name"], limit=8)
        count = connection.execute(
            "SELECT count(*) FROM relations WHERE project_id = ? AND (source_id = ? OR target_id = ?)",
            (project_id, node_id, node_id),
        ).fetchone()[0] if len(entries) == 8 else len(entries)
        result[node_id] = (entries, count)
    return result


def _changed(projects: Projects, result: dict, rows: list, adjacent: dict, *,
             offset: int, limit: int, budget: int) -> dict:
    observations = {}
    deadline = time.monotonic() + review.MAX_SECONDS
    remaining = review.MAX_TOTAL_BYTES
    items = []
    hints = []
    more_hints = []
    hinted = set()
    reason = None
    result["live"] = True
    project_id = result["project_id"]
    files = None
    if rows:
        try:
            files = ProjectPaths(projects).files(project_id)
        except CodeGraphError:
            pass

    for row in rows[:limit]:
        path = row["path"]
        if path not in observations:
            try:
                if files is None:
                    raise CodeGraphError("root_unavailable", "项目根不可用。")
                current = review.observe(files, path, deadline=deadline, remaining=remaining)
                observations[path] = (current.digest, None)
                remaining -= current.signature[2]
            except CodeGraphError as exc:
                if exc.code == "scan_budget":
                    reason = "scan_budget"
                    break
                status = {"path_missing": "missing", "file_changed": "unstable"}.get(exc.code, "inaccessible")
                observations[path] = (None, status)
        digest, status = observations[path]
        baseline = row["review_digest"]
        if status is None:
            status = "unreviewed" if baseline is None else "unchanged" if baseline == digest else "changed"
        item = {"name": row["name"], "path": path, "status": status, "reviewed_at": row["reviewed_at"]}
        node_id = row["node_id"]
        entries, count = adjacent.get(node_id, ([], 0))
        new_hints = []
        new_more = []
        if entries and node_id not in hinted and (status != "unchanged" or row["reviewed_at"] is None):
            for entry in entries:
                new_hints.append({
                    "name": entry["name"], "via": row["name"], "relation": entry["relation"],
                    "direction": entry["direction"], "reason": status if status != "unchanged" else "unreviewed",
                })
            if count > len(entries):
                new_more = [{"via": row["name"], "total": count, "returned": len(entries)}]
        candidate = {**result, "results": [*items, item], "complete": False,
                     "next_offset": offset + len(items) + 1, "reason": "output_budget"}
        if "neighbors" in result:
            candidate["neighbors"] = [*hints, *new_hints]
            if more_hints or new_more:
                candidate["neighbors_more"] = [*more_hints, *new_more]
        if json_size(candidate) > budget:
            reason = "output_budget"
            break
        items.append(item)
        if new_hints:
            hinted.add(node_id)
            hints.extend(new_hints)
            more_hints.extend(new_more)

    if reason and not items:
        raise CodeGraphError(reason, "本次无法返回完整核对结果，请缩小范围或重试。")
    complete = reason is None and len(rows) <= limit
    result.update(results=items, complete=complete, next_offset=None if complete else offset + len(items))
    if "neighbors" in result:
        result["neighbors"] = hints
        if more_hints:
            result["neighbors_more"] = more_hints
    if reason:
        result["reason"] = reason
    if json_size(result) > budget:
        raise CodeGraphError("output_budget", "输出上限不足以返回健康检查。")
    return result


def graph_health(
    projects: Projects, project_id: str, *, check: str = "summary", name: str | None = None,
    path: str | None = None, neighbors: bool = False, limit: int = 20, offset: int = 0,
    revision: int | None = None, output_budget: int = MAX_OUTPUT_BYTES,
) -> dict:
    try:
        validate_window(limit, offset, revision)
        if type(neighbors) is not bool or check not in ("attention", "summary", "quality", "changed"):
            raise CodeGraphError("invalid_input", "健康检查类型或 neighbors 不合法。")
        if (check != "changed" and (path is not None or neighbors)) or (
            check in ("attention", "summary") and (name is not None or offset != 0)
        ) or (name is not None and path is not None):
            raise CodeGraphError("invalid_input", "健康检查参数组合不合法。")
        if path is not None:
            path = stored_file_path(path)
        with projects.store.transaction() as connection:
            project = projects.get(project_id, connection=connection)
            actual = project["revision"]
            if revision is not None and revision != actual:
                return {"ok": False, "error": "revision_conflict", "message": "图已变化，请重新查询。", "revision": actual}
            result = {"ok": True, "project_id": project_id, "revision": actual, "check": check}
            if check == "attention":
                result.update(_attention(connection, project_id, limit))
                if json_size(result) > output_budget:
                    raise CodeGraphError("output_budget", "输出上限不足以返回健康概览。")
                return result
            if check == "summary":
                result["counts"] = _summary(connection, project_id)
                if json_size(result) > output_budget:
                    raise CodeGraphError("output_budget", "输出上限不足以返回摘要。")
                return result
            if check == "quality":
                issues = _quality(connection, project_id, name)
                return page(result, "results", issues[offset:offset + limit], offset=offset,
                            more=offset + limit < len(issues), budget=output_budget)
            rows = _mapped_page(connection, project_id, name, path, limit + 1, offset)
            adjacent = _neighbors(connection, project_id, rows[:limit]) if neighbors else {}
        if neighbors:
            result["neighbors"] = []
        return _changed(projects, result, rows, adjacent, offset=offset, limit=limit, budget=output_budget)
    except CodeGraphError as exc:
        return {"ok": False, "error": exc.code, "message": str(exc)}
