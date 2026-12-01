from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable
from functools import partial
from sqlite3 import Connection, Row

from . import nodes, relations, sources
from .projects import Projects
from .query import MAX_OUTPUT_BYTES, json_size, validate_window
from .store import CodeGraphError


MAX_FOCUS = 8
Fragment = tuple[str, str | Callable[[], str]]


def _literal(value: str) -> str:
    # Graph data stays inside one quoted field, even with embedded line separators.
    return (json.dumps(value, ensure_ascii=False)
            .replace("\u0085", "\\u0085").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def _page(
    project_id: str, revision: int, heading: str, fragments: list[Fragment],
    parameters: dict, *, offset: int, limit: int, budget: int,
) -> dict:
    if offset and offset >= len(fragments):
        raise CodeGraphError("invalid_input", "续读位置超出当前观察范围。")
    remaining = Counter(group for group, _ in fragments[offset:])
    lines = [heading]
    response = None
    for i, (group, fragment) in enumerate(fragments[offset:offset + limit], start=offset + 1):
        lines.append(fragment if isinstance(fragment, str) else fragment())
        remaining[group] -= 1
        candidate = _response(project_id, revision, lines, remaining, parameters, i)
        if json_size(candidate) > budget:
            break
        response = candidate
    if response is None and not fragments:
        response = _response(project_id, revision, lines, remaining, parameters, offset)
        if json_size(response) > budget:
            response = None
    if response is None:
        raise CodeGraphError("output_budget", "无法返回下一条完整观察片段，请缩小观察范围。")
    return response


def _response(project_id: str, revision: int, lines: list[str], remaining: Counter, parameters: dict, end: int) -> dict:
    text = "\n\n".join(lines)
    counts = {group: count for group, count in remaining.items() if count}
    if counts:
        tool, arguments = parameters["tool"], parameters["arguments"]
        resume = {**arguments, "revision": revision, "offset": end}
        text += "\n\n未展示 · " + "、".join(f"{group} {count}" for group, count in counts.items())
        text += f"\n续读 · {tool} {json.dumps(resume, ensure_ascii=False)}"
    return {"ok": True, "project_id": project_id, "revision": revision, "text": text,
            "complete": not counts, "next_offset": end if counts else None}


def overview(project: dict, modules: list[Row], *, limit: int, offset: int, budget: int,
             root_available: bool) -> dict:
    project_id, revision = project["project_id"], project["revision"]
    heading = f"环顾 {_literal(project['name'])} · {project_id} @ {revision}"
    summary = _literal(project["summary"]) if project["summary"].strip() else "尚未维护整体介绍。"
    heading += f"\n整体 · {summary}"
    if not root_available:
        heading += "\n工作区目录当前不可用，可继续查看已记录的图。"
    if not modules:
        heading += "\n尚无一级模块。"
    fragments = [("一级模块", f"模块 {_literal(row['name'])} · {_literal(row['summary'])}") for row in modules]
    parameters = {"tool": "graph_project", "arguments": {"project_id": project_id, "view": "overview", "limit": limit}}
    return _page(project_id, revision, heading, fragments, parameters, offset=offset, limit=limit, budget=budget)


def _node_text(connection: Connection, project_id: str, node: Row, *, focus: bool) -> str:
    if node["parent_id"] is None:
        parent = "项目根"
    else:
        row = connection.execute(
            "SELECT name FROM nodes WHERE project_id = ? AND node_id = ?", (project_id, node["parent_id"])
        ).fetchone()
        parent = _literal(row["name"])
    label = "焦点" if focus else "邻居"
    text = f"{label} {_literal(node['name'])} · {node['type']} · 属于 {parent}\n职责 · {_literal(node['summary'])}"
    if focus:
        for alias in json.loads(node["aliases_json"]):
            note = " · " + _literal(alias["note"]) if alias.get("note") else ""
            text += f"\n别名 · {_literal(alias['text'])}{note}"
    elif node["type"] == "Concept":
        mappings = sources.list_sources(connection, project_id, node["name"])
        if mappings:
            entry = min(mappings, key=lambda row: (not row["symbols"],
                                                   not {"contract", "implementation"}.intersection(row["roles"])))
            text += "\n" + _source_text(node["name"], entry)
    return text


def _source_text(owner: str, entry: dict) -> str:
    text = f"入口 {_literal(owner)} · {_literal(entry['path'])} · {', '.join(entry['roles'])}"
    if entry["symbols"]:
        text += " · " + ", ".join(map(_literal, entry["symbols"]))
    if entry["note"]:
        text += "\n阅读理由 · " + _literal(entry["note"])
    return text


def _neighbor_text(connection: Connection, project_id: str, name: str) -> str:
    return _node_text(connection, project_id, nodes.lookup_name(connection, project_id, name), focus=False)


def _fragments(connection: Connection, project_id: str, focus: dict[str, Row]) -> list[Fragment]:
    cards = [("焦点", _node_text(connection, project_id, row, focus=True)) for row in focus.values()]
    hierarchy = {}
    edges = {}
    mappings = []
    neighbors = {}
    for name, row in focus.items():
        for child in nodes.list_children(connection, project_id, row["node_id"]):
            child_name = child["name"]
            hierarchy[name, child_name] = f"包含 {_literal(name)} → {_literal(child_name)}"
            neighbors[child_name] = None
        if row["type"] == "Concept":
            mappings.extend(("焦点映射", _source_text(name, entry))
                            for entry in sources.list_sources(connection, project_id, name))
        for edge in relations.list_relations(connection, project_id, name):
            other = edge["name"]
            if edge["direction"] == "incoming":
                first, second = other, name
            elif edge["direction"] == "undirected":
                first, second = sorted((name, other), key=nodes.name_key)
            else:
                first, second = name, other
            kind = edge["relation"]
            edges[first, kind, second] = edge["note"]
            neighbors[other] = None
    inner, outer = [], []
    for (first, kind, second), note in edges.items():
        text = f"{_literal(first)} {'→' if kind == 'depends_on' else '—'} {_literal(second)} · {kind}"
        if note:
            text += "\n关系理由 · " + _literal(note)
        (inner if first in focus and second in focus else outer).append(("关系", text))
    perimeter = [
        ("邻居", partial(_neighbor_text, connection, project_id, name)) for name in neighbors if name not in focus
    ]
    return cards + inner + [("子级", text) for text in hierarchy.values()] + outer + mappings + perimeter


def observe(
    projects: Projects, project_id: str, names: list[str], *, limit: int = 32, offset: int = 0,
    revision: int | None = None, output_budget: int = MAX_OUTPUT_BYTES,
) -> dict:
    try:
        validate_window(limit, offset, revision)
        if not isinstance(names, list) or not 1 <= len(names) <= MAX_FOCUS or (offset and revision is None):
            raise CodeGraphError("invalid_input", "请指定 1–8 个正式名称，续读需提供图修订。")
        with projects.store.transaction() as connection:
            project = projects.get(project_id, connection=connection)
            actual = project["revision"]
            if revision is not None and revision != actual:
                return {"ok": False, "error": "revision_conflict", "message": "图已变化，请重新查询。", "revision": actual}
            focus = {}
            for name in names:
                row = nodes.lookup_name(connection, project_id, name)
                focus[row["name"]] = row
            heading = f"观察 {_literal(project['name'])} · {project_id} @ {actual}"
            heading += "\n本次焦点 · " + "、".join(map(_literal, focus))
            parameters = {"tool": "graph_inspect", "arguments": {
                "project_id": project_id, "view": "observation", "names": list(focus), "limit": limit,
            }}
            return _page(project_id, actual, heading, _fragments(connection, project_id, focus), parameters,
                         offset=offset, limit=limit, budget=output_budget)
    except CodeGraphError as exc:
        return {"ok": False, "error": exc.code, "message": str(exc)}
