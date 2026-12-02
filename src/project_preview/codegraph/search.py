from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from sqlite3 import Connection, Row

from . import nodes, observation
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
            f"SELECT node_id, path, symbols_json FROM sources WHERE project_id = ? AND node_id IN ({placeholders}) "
            "ORDER BY node_id, path LIMIT ?",
            (project_id, *chunk, remaining + 1),
        )
        for row in rows:
            remaining -= 1
            if remaining < 0:
                raise CodeGraphError("scope_too_large", "图检索范围超过映射上限，请缩小 under。")
            by_node[row["node_id"]].extend((row["path"], symbol) for symbol in json.loads(row["symbols_json"]))
    return by_node


def _match(query: str, key: str, fields: list[tuple], summary_key: str) -> tuple[int, dict] | None:
    for rank, field, value, normalized, note, path in fields:
        if key == normalized:
            hit = {"query": query, "field": field, "kind": "exact", "value": value}
            if note:
                hit["alias_note"] = note
            if path:
                hit["path"] = path
            return rank, hit
    for _, field, value, normalized, note, path in fields:
        if key in normalized:
            hit = {"query": query, "field": field, "kind": "literal", "value": value}
            if note:
                hit["alias_note"] = note
            if path:
                hit["path"] = path
            return 3, hit
    if key in summary_key:
        return 4, {"query": query, "field": "summary", "kind": "literal", "value": query}
    return None


def _results(rows: list[Row], parents: dict, symbols: dict, terms: list[tuple[str, str]], match: str) -> tuple[list, list]:
    ranked = []
    ambiguity = Counter()
    for row in rows:
        fields = [(0, "name", row["name"], row["name_key"], "", "")]
        fields.extend(
            (1, "alias", alias["text"], nodes.name_key(alias["text"]), alias.get("note", ""), "")
            for alias in json.loads(row["aliases_json"])
        )
        fields.extend(
            (2, "symbol", value, nodes.name_key(value), "", path) for path, value in symbols.get(row["node_id"], ())
        )
        summary = nodes.name_key(row["summary"]) if match == "all" else ""
        hits = []
        best = 5
        for key, query in terms:
            hit = _match(query, key, fields, summary)
            if hit is None:
                continue
            rank, projection = hit
            best = min(best, rank)
            hits.append(projection | {"rank": rank})
            if rank < 2:
                ambiguity[query] += 1
        if hits:
            ranked.append(((best, -len(hits), row["name_key"]), {
                "name": row["name"], "type": row["type"], "parent": parents.get(row["parent_id"]),
                "summary": row["summary"], "matched": hits,
            }))
    ranked.sort(key=lambda entry: entry[0])
    ambiguous = [{"query": query, "count": ambiguity[query]} for _, query in terms if ambiguity[query] > 1]
    return [entry[1] for entry in ranked], ambiguous


def search_graph(
    projects: Projects, project_id: str, query: str | list[str], *, target: str = "graph",
    under: str | None = None, type: str | None = None, match: str = "all",
    view: str = "candidates", hits: str = "all", limit: int = 20, offset: int = 0,
    revision: int | None = None, output_budget: int = MAX_OUTPUT_BYTES,
) -> dict:
    try:
        if target != "graph" or match not in ("all", "names") or type not in (None, "Module", "Concept"):
            raise CodeGraphError("invalid_input", "图检索的 target、match 或 type 不合法。")
        validate_window(limit, offset, revision)
        if view not in ("candidates", "observation") or hits not in ("all", "exact", "weak"):
            raise CodeGraphError("invalid_input", "图检索的 view 或 hits 不合法。")
        if view == "observation" and (hits != "all" or limit != 20 or offset):
            raise CodeGraphError("invalid_input", "搜索观察只提供首屏，不接受候选过滤或非默认分页。")
        if hits != "all" and (isinstance(query, list) and len(query) != 1):
            raise CodeGraphError("invalid_input", "hits 过滤只用于单词的图候选查询。")
        if hits != "all" and offset and revision is None:
            raise CodeGraphError("invalid_input", "候选过滤续页需提供图修订。")
        terms = []
        seen = set()
        for term in query_terms(query):
            key = nodes.name_key(term)
            if not key:
                raise CodeGraphError("invalid_input", "检索词归一后为空。")
            if view == "observation" or key not in seen:
                terms.append((key, term))
                seen.add(key)
        with projects.store.transaction() as connection:
            project = projects.get(project_id, connection=connection)
            actual = project["revision"]
            if revision is not None and revision != actual:
                return {"ok": False, "error": "revision_conflict", "message": "图已变化，请重新查询。", "revision": actual}
            rows, parents = _scope(connection, project_id, under)
            rows = [row for row in rows if type is None or row["type"] == type]
            symbols = _symbols(connection, project_id, [row["node_id"] for row in rows]) if match == "all" else {}
            results, ambiguous = _results(rows, parents, symbols, terms, match)
            if view == "observation":
                return _reading(connection, project, results, [term for _, term in terms], under=under, type=type,
                                match=match, budget=output_budget)
        result = {"ok": True, "project_id": project_id, "revision": actual, "target": "graph",
                  "ambiguous_terms": ambiguous}
        if hits != "all":
            exact = hits == "exact"
            results = [row for row in results if _exact(row["matched"][0]) == exact]
            result["total"] = len(results)
        for row in results[offset:offset + limit]:
            for hit in row["matched"]:
                hit.pop("path", None)
                hit.pop("rank")
        return page(
            result,
            "results", results[offset:offset + limit], offset=offset, more=offset + limit < len(results),
            budget=output_budget,
        )
    except CodeGraphError as exc:
        return {"ok": False, "error": exc.code, "message": str(exc)}


def _exact(hit: dict) -> bool:
    return hit["kind"] == "exact" and hit["field"] in ("name", "alias")


def _summary_window(summary: str, query: str) -> str:
    key = nodes.name_key(query)
    sentence = next((part for part in re.split(r"(?<=[。！？!?\n])", summary)
                     if key in nodes.name_key(part)), summary).strip()
    if len(sentence) <= 160:
        return sentence
    end = next((index for index in range(1, len(sentence) + 1)
                if key in nodes.name_key(sentence[:index])), len(sentence))
    start = max(0, end - max(96, len(query) + 24))
    stop = end + 56
    return ("…" if start else "") + sentence[start:stop] + ("…" if stop < len(sentence) else "")


def _candidate(row: dict, hit: dict, focus: dict) -> str:
    name = observation._inline(row["name"])
    parent = f" · 归属 {observation._inline(row['parent'])}" if row["parent"] else ""
    if row["name"] in focus:
        parent = "（见上方焦点）"
    field, value = hit["field"], hit["value"]
    if field == "symbol":
        evidence = "符号 " + observation._code(hit["path"]) + " :: " + observation._code(value)
    elif field == "summary":
        evidence = "摘要 " + observation._code(_summary_window(row["summary"], hit["query"]))
    else:
        evidence = ("正式名 " if field == "name" else "别名 ") + observation._code(value)
        if hit.get("alias_note"):
            evidence += " — " + observation._inline(hit["alias_note"])
    return f"- {name}{parent} · {evidence}"


def _reading(connection: Connection, project: dict, results: list, terms: list[str], *,
             under: str | None, type: str | None, match: str, budget: int) -> dict:
    matches = {term: {"exact": [], "weak": []} for term in terms}
    for row in results:
        for hit in row["matched"]:
            matches[hit["query"]]["exact" if _exact(hit) else "weak"].append((row, hit))

    def candidate_rank(pair: tuple[dict, dict]) -> tuple[int, str]:
        row, hit = pair
        return hit["rank"], nodes.name_key(row["name"])

    focus = {}
    visible = {}
    counts = {}
    pending = []
    for term, groups in matches.items():
        exact, weak = groups["exact"], groups["weak"]
        exact.sort(key=candidate_rank)
        weak.sort(key=candidate_rank)
        if len(exact) == 1:
            row, _ = exact[0]
            focus[row["name"]] = None
        elif exact or weak:
            pending.append((term, "exact" if exact else "weak"))
        visible[term] = []
        counts[term] = {"exact": 0, "weak": 0}
    project_id, revision = project["project_id"], project["revision"]
    arguments = {"project_id": project_id, "match": match, "revision": revision}
    if under is not None:
        arguments["under"] = under
    if type is not None:
        arguments["type"] = type

    def search_again(term: str, group: str, offset: int) -> str:
        args = {**arguments, "query": term, "hits": group, "offset": offset}
        return "补查 · graph_search " + json.dumps(args, ensure_ascii=False)

    def sections() -> tuple[str, str]:
        status, choices = ["## 查询词"], []
        for term, groups in matches.items():
            exact, weak = groups["exact"], groups["weak"]
            label = observation._code(term)
            if len(exact) == 1:
                row, hit = exact[0]
                note = " — " + observation._inline(hit["alias_note"]) if hit.get("alias_note") else ""
                status.append(f"- {label} → {observation._inline(row['name'])}{note} · 精确 1，弱命中 {len(weak)}")
            elif exact:
                status.append(f"- {label} · 精确歧义 {len(exact)}，弱命中 {len(weak)}")
            elif weak:
                status.append(f"- {label} · 无精确命中，弱命中 {len(weak)}")
            else:
                status.append(f"- {label} · 图内未找到")
            more = []
            for group, items in groups.items():
                if group == "exact" and len(exact) == 1:
                    continue
                shown = counts[term][group]
                if shown < len(items):
                    more.append(search_again(term, group, shown))
            if visible[term] or more:
                choices.extend([f"### {label}", *visible[term], *more])
        return "\n".join(status), "\n\n".join(["## 候选与补查", "选定概念后，用 graph_inspect 按正式名阅读。", *choices]) if choices else ""

    limit = 32
    heading, fragments, parameters = observation.focus_document(connection, project, list(focus), limit=limit)

    def render(window: int) -> dict:
        status, candidates = sections()
        return observation._page(project_id, revision, heading + "\n\n" + status, fragments, parameters,
                                 offset=0, limit=window, budget=budget, tail=candidates, allow_empty=True)

    def shown(response: dict) -> int:
        offset = response["next_offset"]
        return len(fragments) if offset is None else offset

    reserved = shown(render(len(focus)))
    remaining = max(5, len(pending))
    blocked = set()

    def add(term: str, group: str) -> bool:
        nonlocal remaining
        index = counts[term][group]
        if not remaining or (term, group) in blocked or index == len(matches[term][group]):
            return False
        row, hit = matches[term][group][index]
        counts[term][group] += 1
        visible[term].append(_candidate(row, hit, focus))
        try:
            fits = shown(render(len(focus))) >= reserved
        except CodeGraphError as exc:
            if exc.code != "output_budget":
                raise
            fits = False
        if not fits:
            counts[term][group] -= 1
            visible[term].pop()
            blocked.add((term, group))
            return False
        remaining -= 1
        return True

    for term, group in pending:
        add(term, group)
    for group in ("exact", "weak"):
        eligible = [term for term, category in pending if category == group]
        while remaining and eligible:
            eligible = [term for term in eligible if add(term, group)]
    result = render(limit)
    return {key: result[key] for key in ("ok", "project_id", "revision", "text")}
