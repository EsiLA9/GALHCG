from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from collections.abc import Callable
from functools import partial
from sqlite3 import Connection, Row

from . import nodes, relations, sources
from .projects import Projects
from .query import MAX_OUTPUT_BYTES, json_size, validate_window
from .store import CodeGraphError


MAX_FOCUS = 8
Fragment = tuple[str, str, str | Callable[[], str]]


def _inline(value: str) -> str:
    return "".join(
        json.dumps(char)[1:-1] if ord(char) < 32 or char in "\u0085\u2028\u2029"
        else "\\" + char if char in "\\*[]<>#|" or char == chr(96) else char
        for char in value
    )


def _prose(value: str) -> str:
    # Bound multiline graph data so it cannot introduce its own headings or continuation.
    lines = value.split("\n")
    stripped = value.lstrip()
    if (len(lines) > 1 or stripped.startswith(("继续", "续读", "未展示", "---", "___", "===", "~~~", "- ", "+ "))
            or re.match(r"\d+[.)]\s", stripped)):
        return "\n".join("> " + _inline(line) for line in lines)
    return _inline(value)


def _page(
    project_id: str, revision: int, heading: str, fragments: list[Fragment],
    parameters: dict, *, offset: int, limit: int, budget: int, tail: str = "", allow_empty: bool = False,
) -> dict:
    if offset and offset >= len(fragments):
        raise CodeGraphError("invalid_input", "续读位置超出当前观察范围。")
    remaining = Counter(group for group, _, _ in fragments[offset:])
    lines = [heading]
    response = None
    previous_section = ""
    for i, (group, section, fragment) in enumerate(fragments[offset:offset + limit], start=offset + 1):
        if section and section != previous_section:
            lines.append(f"## {section}")
        previous_section = section
        lines.append(fragment if isinstance(fragment, str) else fragment())
        remaining[group] -= 1
        candidate = _response(project_id, revision, lines, remaining, parameters, i, tail)
        if json_size(candidate) > budget:
            break
        response = candidate
    if response is None and (not fragments or allow_empty):
        remaining = Counter(group for group, _, _ in fragments[offset:])
        response = _response(project_id, revision, [heading], remaining, parameters, offset, tail)
        if json_size(response) > budget:
            response = None
    if response is None:
        raise CodeGraphError("output_budget", "无法返回下一条完整观察片段，请缩小观察范围。")
    return response


def _response(project_id: str, revision: int, lines: list[str], remaining: Counter, parameters: dict, end: int,
              tail: str) -> dict:
    text = "\n\n".join([*lines, tail] if tail else lines)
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
    heading = f"# {_inline(project['name'])}\n{project_id} @{revision}"
    if offset == 0:
        summary = _prose(project["summary"]) if project["summary"].strip() else "尚未维护项目介绍。"
        heading += f"\n\n{summary}"
    if not root_available:
        heading += "\n工作区目录当前不可用，可继续查看已记录的图。"
    if not modules:
        heading += "\n\n工程图尚为空。"
    fragments = [("一级模块", "模块", f"### {_inline(row['name'])}\n\n{_prose(row['summary'])}") for row in modules]
    parameters = {"tool": "graph_project", "arguments": {"project_id": project_id, "view": "overview", "limit": limit}}
    return _page(project_id, revision, heading, fragments, parameters, offset=offset, limit=limit, budget=budget)


def _focus_text(node: Row, ancestry: tuple[str, ...], *, headed: bool) -> str:
    lines = [f"## {_inline(node['name'])}"] if headed else []
    if ancestry:
        lines.append("归属 · " + " › ".join(map(_inline, ancestry)))
    lines.append(_prose(node["summary"]))
    aliases = []
    for alias in json.loads(node["aliases_json"]):
        note = " — " + _inline(alias["note"]) if alias.get("note") else ""
        aliases.append(f"- {_inline(alias['text'])}{note}")
    if aliases:
        lines.append("用语\n" + "\n".join(aliases))
    return "\n\n".join(lines)


def _code(value: str) -> str:
    tick = chr(96)
    delimiter = tick
    while delimiter in value:
        delimiter += tick
    value = "".join(json.dumps(char)[1:-1] if ord(char) < 32 or char in "\u0085\u2028\u2029" else char
                    for char in value)
    pad = " " if value.startswith(tick) or value.endswith(tick) else ""
    return delimiter + pad + value + pad + delimiter


def _source_text(entry: dict, *, complete: bool) -> str:
    text = _code(entry["path"])
    if entry["symbols"]:
        text += " :: " + ", ".join(map(_code, entry["symbols"]))
    if complete:
        text += f" [{', '.join(entry['roles'])}]"
        if entry["note"]:
            text += "\n  " + _prose(entry["note"]).replace("\n", "\n  ")
    return "- " + text


Edge = tuple[str, str, str, str]


def _edge_text(edge: Edge) -> str:
    first, kind, second, note = edge
    arrow = "→" if kind == "depends_on" else "—"
    text = f"{_inline(first)} {arrow} {_inline(second)}"
    if not note:
        return "- " + text
    reason = _prose(note)
    if reason.startswith("> "):
        return "- " + text + "\n  " + reason.replace("\n", "\n  ")
    return "- " + text + " — " + reason


def _peripheral_text(
    connection: Connection, project_id: str, node: Row, edges: list[Edge], *,
    parent_shown: bool, simple_edge: bool = False,
) -> str:
    lines = [f"### {_inline(node['name'])}"]
    if node["parent_id"] is not None and not parent_shown:
        parent = connection.execute("SELECT name FROM nodes WHERE project_id = ? AND node_id = ?",
                                    (project_id, node["parent_id"])).fetchone()
        lines.append("归属 · " + _inline(parent["name"]))
    if edges:
        reason = edges[0][3]
        if simple_edge and reason:
            lines.append(_prose(reason))
        elif not simple_edge:
            lines.append("\n".join(map(_edge_text, edges)))
    lines.append(_prose(node["summary"]))
    if node["type"] == "Concept":
        mappings = sources.list_sources(connection, project_id, node["name"])
        if mappings:
            entry = min(mappings, key=lambda row: (not row["symbols"],
                                                   not {"contract", "implementation"}.intersection(row["roles"])))
            lines.append(_source_text(entry, complete=False))
    return "\n\n".join(lines)


def _neighbor_text(connection: Connection, project_id: str, name: str, edges: list[Edge], *,
                   simple_edge: bool, common_parent: int | None) -> str:
    node = nodes.lookup_name(connection, project_id, name)
    return _peripheral_text(connection, project_id, node, edges,
                            parent_shown=node["parent_id"] == common_parent, simple_edge=simple_edge)


def _fragments(connection: Connection, project_id: str, focus: dict[str, Row],
               ancestry: dict[str, tuple[str, ...]]) -> list[Fragment]:
    multiple = len(focus) > 1
    cards = [("焦点", "", _focus_text(row, ancestry[name], headed=multiple)) for name, row in focus.items()]
    children = {}
    edges = {}
    mappings = []
    for name, row in focus.items():
        children[name] = sorted(nodes.list_children(connection, project_id, row["node_id"]),
                                key=lambda child: child["type"] != "Module")
        if row["type"] == "Concept":
            section = f"{_inline(name)} / 源码" if multiple else "源码"
            entries = sources.list_sources(connection, project_id, name)
            if entries:
                mappings.extend(("焦点映射", section, _source_text(entry, complete=True)) for entry in entries)
            else:
                mappings.append(("映射状态", section, "尚未映射源码。"))
        for edge in relations.list_relations(connection, project_id, name):
            other = edge["name"]
            if edge["direction"] == "incoming":
                first, second = other, name
            elif edge["direction"] == "undirected":
                first, second = sorted((name, other), key=nodes.name_key)
            else:
                first, second = name, other
            edges[first, edge["relation"], second] = edge["note"]
    inner = []
    outside = defaultdict(list)
    for (first, kind, second), note in edges.items():
        edge = first, kind, second, note
        if first in focus and second in focus:
            inner.append(("关系", "焦点之间", _edge_text(edge)))
        else:
            outside[second if first in focus else first].append(edge)
    hierarchy = []
    for parent, direct in children.items():
        for child in direct:
            name = child["name"]
            label = "子模块" if child["type"] == "Module" else "子概念"
            section = f"{_inline(parent)} / {label}" if multiple else label
            body = f"- {_inline(name)}（本次焦点）" if name in focus else partial(
                _peripheral_text, connection, project_id, child, outside.pop(name, []), parent_shown=True)
            hierarchy.append(("子项", section, body))
    perimeter = []
    parents = {row["parent_id"] for row in focus.values()}
    common_parent = next(iter(parents)) if len(parents) == 1 else None
    for name, linked in outside.items():
        simple = not multiple and len(linked) == 1
        section = "相关概念"
        if simple:
            first, kind, _, _ = linked[0]
            section = "相关" if kind == "related_to" else "依赖" if first in focus else "被依赖"
        perimeter.append(("相关对象", section,
                          partial(_neighbor_text, connection, project_id, name, linked,
                                  simple_edge=simple, common_parent=common_parent)))
    return cards + inner + hierarchy + perimeter + mappings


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
            heading, fragments, parameters = focus_document(connection, project, names, limit=limit)
            return _page(project_id, actual, heading, fragments, parameters, offset=offset, limit=limit,
                         budget=output_budget)
    except CodeGraphError as exc:
        return {"ok": False, "error": exc.code, "message": str(exc)}


def focus_document(connection: Connection, project: dict, names: list[str], *, limit: int
                   ) -> tuple[str, list[Fragment], dict]:
    project_id, actual = project["project_id"], project["revision"]
    focus = {}
    for name in names:
        row = nodes.lookup_name(connection, project_id, name)
        focus[row["name"]] = row
    heading = "# " + (" / ".join(map(_inline, focus)) if focus else "图搜索")
    heading += f"\n{_inline(project['name'])} · {project_id} @{actual}"
    ancestry = {name: tuple(row["name"] for row in nodes.ancestors(connection, project_id, node["node_id"]))
                for name, node in focus.items()}
    paths = set(ancestry.values())
    if len(paths) == 1 and len(focus) > 1:
        common = next(iter(paths))
        if common:
            heading += "\n归属 · " + " › ".join(map(_inline, common))
            ancestry = dict.fromkeys(focus, ())
    parameters = {"tool": "graph_inspect", "arguments": {
        "project_id": project_id, "view": "observation", "names": list(focus), "limit": limit,
    }}
    return heading, _fragments(connection, project_id, focus, ancestry), parameters
