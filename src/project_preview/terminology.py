"""Read-only terminology candidates for the review UI and MCP."""
from __future__ import annotations

import json
import re
import sqlite3
import tomllib

from project_preview.content_query import normalize_query_terms, query_nodes
from project_preview.filesystem import ToolFailure
from project_preview.project_metadata import load_project_info
from project_preview.versions import read_versioned_snapshot


def _text(value, field, limit, *, required=False):
    if not isinstance(value, str) or "\x00" in value or len(value) > limit or (required and not value.strip()):
        raise ValueError(f"{field} 必须是有效文字，最多 {limit} 字符。")
    return value.strip()


def _strings(value, field, limit):
    if not isinstance(value, list) or len(value) > 8:
        raise ValueError(f"{field} 必须是最多 8 项的列表。")
    return list(dict.fromkeys(_text(item, field, limit, required=True) for item in value))


def _glossary(project, project_id, path):
    if not path.casefold().endswith(".toml"):
        raise ValueError("术语查询需要 TOML 术语表，现有文件仍可按原文读取。")
    relative, target = project._path_for(path)
    if project._is_ignored(relative, is_dir=False):
        raise ValueError("术语表被项目忽略规则排除。")
    snapshot = read_versioned_snapshot(target, project_id, relative, b"terms-read-only",
                                       max_file_bytes=65_536, max_seconds=2.0)
    if snapshot.content is None:
        raise ValueError(f"无法读取术语表：{snapshot.version.reason}")
    project._path_for(path)
    data = tomllib.loads(bytes(snapshot.content).decode("utf-8-sig"))
    rows = data.get("terms")
    if type(data.get("schema_version")) is not int or data["schema_version"] != 1 or set(data) - {"schema_version", "terms"}:
        raise ValueError("术语表只支持 schema_version = 1 和 terms。")
    if not isinstance(rows, list) or len(rows) > 200:
        raise ValueError("术语表必须包含 terms 列表，最多 200 项。")
    terms = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) - {
            "id", "name", "aliases", "definition", "scope", "node_ids", "confusable_with",
        }:
            raise ValueError("术语条目含未知字段。")
        term_id = _text(row.get("id"), "id", 64, required=True)
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", term_id) or term_id in terms:
            raise ValueError(f"术语 id 无效或重复：{term_id}")
        terms[term_id] = {
            "kind": "glossary", "id": term_id, "source": {"path": path},
            "name": _text(row.get("name"), "name", 120, required=True),
            "definition": _text(row.get("definition"), "definition", 500, required=True),
            "scope": _text(row.get("scope", ""), "scope", 120),
            "aliases": _strings(row.get("aliases", []), "aliases", 80),
            "node_ids": _strings(row.get("node_ids", []), "node_ids", 128),
            "confusable_with": _strings(row.get("confusable_with", []), "confusable_with", 64),
        }
    for term in terms.values():
        related = term["confusable_with"]
        if term["id"] in related or any(identifier not in terms for identifier in related):
            raise ValueError(f"{term['id']} 的 confusable_with 必须引用其他现有术语。")
        term["confusable_with"] = [
            {key: terms[identifier][key] for key in ("id", "name", "definition")} for identifier in related
        ]
    return list(terms.values())


def _matches(queries, name, aliases):
    matches = []
    for query in queries:
        needle = query.casefold()
        for field, values in (("name", [name]), ("alias", aliases)):
            for value in values:
                folded = value.casefold()
                if needle in folded:
                    matches.append({"query": query, "value": value, "field": field,
                                    "kind": "exact" if needle == folded else "literal"})
    return sorted(matches, key=lambda match: match["kind"] != "exact")


def search_terms(index, project_id, query="", *, limit=None, offset=0, node_id=None):
    if limit is None:
        limit = 10
    try:
        if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or not 0 <= offset < (1 << 63):
            raise ValueError("limit 必须为 1–100，offset 必须是合法非负整数。")
        if node_id is not None:
            node_id = _text(node_id, "node_id", 128, required=True)
        queries = [] if isinstance(query, str) and not query.strip() else normalize_query_terms(query, max_chars=256)
    except ValueError as exc:
        return {"ok": False, "error": "invalid_input", "project_id": project_id, "message": str(exc)}
    limit = min(limit, 10)
    info = load_project_info(index, project_id)
    if not info.get("ok"):
        return info
    path = info["glossary"]
    diagnostic = None
    terms = []
    if path:
        try:
            terms = _glossary(index.projects[project_id], project_id, path)
        except ToolFailure as exc:
            diagnostic = {"path": path, "code": exc.code, "message": exc.message}
        except (OSError, ValueError) as exc:
            diagnostic = {"path": path, "code": "glossary_unavailable", "message": str(exc)}
    terms = [term for term in terms if node_id is None or node_id in term["node_ids"]]
    for term in terms:
        term["matches"] = _matches(queries, term["name"], term["aliases"])
    terms = [term for term in terms if not queries or term["matches"]]
    terms.sort(key=lambda term: (
        not any(match["kind"] == "exact" for match in term["matches"]), term["name"].casefold(), term["id"],
    ))
    entries = terms[offset:offset + limit]
    graph_total = graph_exact = 0
    graph_rows = []
    budget_limited = False
    if queries and node_id is None:
        result = query_nodes(index, project_id, queries, fields=["name", "aliases"], node_types=["Concept", "Module"],
                             case_sensitive=False, limit=max(1, limit - len(entries)),
                             offset=max(0, offset - len(terms)), with_aliases=True)
        if not result.get("ok"):
            return result
        graph_total = result["total"]
        graph_exact = result["exact_term_count"]
        if len(entries) < limit:
            graph_rows = result["results"]
            budget_limited = result["output_limited"]

    ids = {identifier for term in entries for identifier in term["node_ids"]}
    try:
        nodes = {}
        if ids:
            placeholders = ",".join("?" for _ in ids)
            with index.store._connection() as connection:
                rows = connection.execute(
                    f"SELECT node_id,type,name,path FROM map_nodes WHERE project_id=? AND node_id IN ({placeholders})",
                    [project_id, *ids],
                )
                nodes = {row["node_id"]: dict(row) for row in rows}
    except sqlite3.Error:
        return {"ok": False, "error": "index_store_error", "project_id": project_id, "message": "无法读取术语关联节点。"}

    def node_ref(identifier):
        if identifier not in nodes:
            return {"id": identifier, "missing": True}
        return {key: nodes[identifier][key] for key in ("type", "name", "path")} | {"id": identifier}

    for term in entries:
        term["nodes"] = [node_ref(identifier) for identifier in term.pop("node_ids")]
    for row in graph_rows:
        aliases = row["aliases"]
        entries.append({
            "kind": "node", "id": row["id"], "name": row["name"], "definition": row["summary"],
            "aliases": aliases, "matches": _matches(queries, row["name"], aliases),
            "source": {"node_id": row["id"]},
            "nodes": [{key: row[key] for key in ("id", "name", "type")}],
        })
    total = len(terms) + graph_total
    exact = sum(any(match["kind"] == "exact" for match in term["matches"]) for term in terms) + graph_exact
    response = {"ok": True, "target": "terms", "project_id": project_id, "query": queries, "total": total,
                "exact_candidate_count": exact, "ambiguous": exact > 1, "selection": "candidates_only",
                "results": entries, "glossary": path, "glossary_diagnostic": diagnostic, "read_only": True,
                "scope_note": "术语与节点 Alias 只返回候选。根据对象、操作与预期结果消歧；需要事实依据时检查节点或读取来源。"}
    while entries and len(json.dumps(response, ensure_ascii=False).encode("utf-8")) > 36_000:
        entries.pop()
        budget_limited = True
    following = offset + len(entries) if entries and offset + len(entries) < total else None
    response.update(next_offset=following, complete=following is None and not budget_limited and diagnostic is None,
                    reason="output_budget" if budget_limited else None)
    if following is not None and queries and node_id is None:
        response["continuation"] = {"tool": "graph_search", "arguments": {
            "project_id": project_id, "target": "terms", "query": queries, "offset": following, "limit": limit,
        }}
    return response
