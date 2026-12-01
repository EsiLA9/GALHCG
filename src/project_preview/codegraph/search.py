from __future__ import annotations

import json
from collections import Counter, defaultdict
from sqlite3 import Connection, Row

from . import nodes
from .projects import Projects
from .query import MAX_OUTPUT_BYTES, page, query_terms, validate_window
from .store import CodeGraphError


MAX_NODES = 5000
MAX_MAPPINGS = 20000


def _scope(connection: Connection, project_id: str, under: str | None) -> tuple[list[Row], dict[int, str]]:
    if under is None:
        rows = connection.execute(
            "SELECT * FROM nodes WHERE project_id = ? ORDER BY name_key LIMIT ?", (project_id, MAX_NODES + 1)
        ).fetchall()
        if len(rows) > MAX_NODES:
            raise CodeGraphError("scope_too_large", "图检索范围超过节点上限，请缩小 under。")
        return rows, {row["node_id"]: row["name"] for row in rows}
    root = nodes.lookup_name(connection, project_id, under)
    rows = [root, *nodes.descendants(connection, project_id, root["node_id"], max_nodes=MAX_NODES - 1)]
    names = {row["node_id"]: row["name"] for row in rows}
    if root["parent_id"] is not None:
        parent = connection.execute(
            "SELECT name FROM nodes WHERE project_id = ? AND node_id = ?", (project_id, root["parent_id"])
        ).fetchone()
        names[root["parent_id"]] = parent["name"]
    return rows, names


def _symbols(connection: Connection, project_id: str, node_ids: list[int]) -> dict:
    by_node = defaultdict(list)
    remaining = MAX_MAPPINGS
    for start in range(0, len(node_ids), 500):
        chunk = node_ids[start:start + 500]
        placeholders = ",".join("?" for _ in chunk)
        rows = connection.execute(
            f"SELECT node_id, symbols_json FROM sources WHERE project_id = ? AND node_id IN ({placeholders}) "
            "ORDER BY node_id, path LIMIT ?",
            (project_id, *chunk, remaining + 1),
        )
        for row in rows:
            remaining -= 1
            if remaining < 0:
                raise CodeGraphError("scope_too_large", "图检索范围超过映射上限，请缩小 under。")
            by_node[row["node_id"]].extend(json.loads(row["symbols_json"]))
    return by_node


def _match(query: str, key: str, fields: list[tuple], summary_key: str) -> tuple[int, dict] | None:
    for rank, field, value, normalized, note in fields:
        if key == normalized:
            hit = {"query": query, "field": field, "kind": "exact", "value": value}
            if note:
                hit["alias_note"] = note
            return rank, hit
    for _, field, value, normalized, note in fields:
        if key in normalized:
            hit = {"query": query, "field": field, "kind": "literal", "value": value}
            if note:
                hit["alias_note"] = note
            return 3, hit
    if key in summary_key:
        return 4, {"query": query, "field": "summary", "kind": "literal", "value": query}
    return None


def _results(rows: list[Row], parents: dict, symbols: dict, terms: dict[str, str], match: str) -> tuple[list, list]:
    ranked = []
    ambiguity = Counter()
    for row in rows:
        fields = [(0, "name", row["name"], row["name_key"], "")]
        fields.extend(
            (1, "alias", alias["text"], nodes.name_key(alias["text"]), alias.get("note", ""))
            for alias in json.loads(row["aliases_json"])
        )
        fields.extend(
            (2, "symbol", value, nodes.name_key(value), "") for value in symbols.get(row["node_id"], ())
        )
        summary = nodes.name_key(row["summary"]) if match == "all" else ""
        hits = []
        best = 5
        for key, query in terms.items():
            hit = _match(query, key, fields, summary)
            if hit is None:
                continue
            rank, projection = hit
            best = min(best, rank)
            hits.append(projection)
            if rank < 2:
                ambiguity[key] += 1
        if hits:
            ranked.append(((best, -len(hits), row["name_key"]), {
                "name": row["name"], "type": row["type"], "parent": parents.get(row["parent_id"]),
                "summary": row["summary"], "matched": hits,
            }))
    ranked.sort(key=lambda entry: entry[0])
    ambiguous = [{"query": query, "count": ambiguity[key]} for key, query in terms.items() if ambiguity[key] > 1]
    return [entry[1] for entry in ranked], ambiguous


def search_graph(
    projects: Projects, project_id: str, query: str | list[str], *, target: str = "graph",
    under: str | None = None, type: str | None = None, match: str = "all",
    limit: int = 20, offset: int = 0, revision: int | None = None, output_budget: int = MAX_OUTPUT_BYTES,
) -> dict:
    try:
        if target != "graph" or match not in ("all", "names") or type not in (None, "Module", "Concept"):
            raise CodeGraphError("invalid_input", "图检索的 target、match 或 type 不合法。")
        validate_window(limit, offset, revision)
        terms = {}
        for term in query_terms(query):
            key = nodes.name_key(term)
            if not key:
                raise CodeGraphError("invalid_input", "检索词归一后为空。")
            terms.setdefault(key, term)
        with projects.store.transaction() as connection:
            actual = projects.get(project_id, connection=connection)["revision"]
            if revision is not None and revision != actual:
                return {"ok": False, "error": "revision_conflict", "message": "图已变化，请重新查询。", "revision": actual}
            rows, parents = _scope(connection, project_id, under)
            rows = [row for row in rows if type is None or row["type"] == type]
            symbols = _symbols(connection, project_id, [row["node_id"] for row in rows]) if match == "all" else {}
        results, ambiguous = _results(rows, parents, symbols, terms, match)
        return page(
            {"ok": True, "project_id": project_id, "revision": actual, "target": "graph", "ambiguous_terms": ambiguous},
            "results", results[offset:offset + limit], offset=offset, more=offset + limit < len(results),
            budget=output_budget,
        )
    except CodeGraphError as exc:
        return {"ok": False, "error": exc.code, "message": str(exc)}
