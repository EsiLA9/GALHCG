from __future__ import annotations

import os
import stat
import time
from contextlib import contextmanager
from typing import BinaryIO

from ..filesystem import ProjectFiles
from ..versions import capture_file_signature
from .paths import ProjectPaths, _path_error, resolve_path
from .projects import Projects
from .query import MAX_OUTPUT_BYTES, json_size, page, validate_window
from .store import CodeGraphError


MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_READ_SECONDS = 2.0
MAX_LINE_CHARS = 4000


def _signature(stream: BinaryIO) -> tuple[int, ...]:
    info = os.fstat(stream.fileno())
    if not stat.S_ISREG(info.st_mode):
        raise CodeGraphError("file_changed", "目标已变更为非常规文件。")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@contextmanager
def checked_open(files: ProjectFiles, path: str):
    relative, absolute = resolve_path(files, path)
    before = capture_file_signature(absolute)
    if before is None:
        raise CodeGraphError("file_changed", "文件在打开前发生变化。")
    flags = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        with open(absolute, "rb", opener=lambda name, mode: os.open(name, mode | flags)) as stream:
            opened = _signature(stream)
            # Windows exposes different ctime values for a path and its open handle.
            if opened[:4] != before[:4]:
                raise CodeGraphError("file_changed", "文件在打开时发生变化。")
            try:
                yield relative, stream, before
            finally:
                try:
                    _, current = resolve_path(files, relative)
                except CodeGraphError as exc:
                    raise CodeGraphError("file_changed", "文件路径在读取时发生变化。") from exc
                if _signature(stream) != opened or capture_file_signature(current) != before:
                    raise CodeGraphError("file_changed", "文件在读取时发生变化。")
    except OSError as exc:
        if capture_file_signature(absolute) != before:
            raise CodeGraphError("file_changed", "文件在读取时发生变化。") from exc
        raise CodeGraphError("path_unreadable", "无法打开或读取文件。") from exc


def text_lines(stream: BinaryIO, *, end: int, deadline: float):
    """Yield actual UTF-8 line numbers, with a bounded amount of input."""
    number = 0
    while stream.tell() < end:
        remaining = MAX_FILE_BYTES - stream.tell()
        if remaining <= 0 or time.monotonic() >= deadline:
            raise CodeGraphError("scan_budget", "已达到文件扫描上限。")
        raw = stream.readline(remaining + 1)
        if not raw:
            break
        if len(raw) > remaining:
            raise CodeGraphError("scan_budget", "已达到文件扫描上限。")
        number += 1
        if number == 1 and raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            raise CodeGraphError("invalid_encoding", "文件必须是 UTF-8 文本。")
        if b"\x00" in raw:
            raise CodeGraphError("binary_file", "文件含有二进制 NUL 字节。")
        try:
            text = raw.decode("utf-8-sig" if number == 1 else "utf-8")
        except UnicodeDecodeError as exc:
            raise CodeGraphError("invalid_encoding", "文件必须是 UTF-8 文本。") from exc
        yield number, text.removesuffix("\n").removesuffix("\r")


def _window(stream: BinaryIO, result: dict, start: int, amount: int, end: int, deadline: float, budget: int) -> dict:
    lines = []
    reason = None
    try:
        for number, text in text_lines(stream, end=end, deadline=deadline):
            if number < start:
                continue
            item = {"line": number, "text": text[:MAX_LINE_CHARS]}
            if len(text) > MAX_LINE_CHARS:
                item["clipped"] = True
            candidate = {**result, "start_line": start, "lines": [*lines, item], "complete": False,
                         "next_start_line": number + 1, "reason": "output_budget"}
            if json_size(candidate) > budget:
                if not lines:
                    raise CodeGraphError("output_budget", "输出上限不足以返回下一行。")
                reason = "output_budget"
                break
            lines.append(item)
            if len(lines) == amount:
                break
    except CodeGraphError as exc:
        if exc.code != "scan_budget" or not lines:
            raise
        reason = "scan_budget"
    complete = reason is None and stream.tell() >= end
    result.update(start_line=start, lines=lines, complete=complete,
                  next_start_line=None if complete else lines[-1]["line"] + 1)
    if reason:
        result["reason"] = reason
    if json_size(result) > budget:
        raise CodeGraphError("output_budget", "输出上限不足以返回文件信息。")
    return result


def _find_symbol(stream: BinaryIO, result: dict, symbol: str, amount: int, end: int, deadline: float, budget: int) -> dict:
    matches = []
    count = 0
    complete_scan = True
    try:
        for number, text in text_lines(stream, end=end, deadline=deadline):
            if symbol in text:
                count += 1
                if len(matches) < 20:
                    index = max(0, text.index(symbol) - 60)
                    matches.append({"line": number, "excerpt": text[index:index + 240]})
    except CodeGraphError as exc:
        if exc.code != "scan_budget":
            raise
        complete_scan = False
    if count == 0:
        if complete_scan:
            raise CodeGraphError("symbol_not_found", "未找到字面定位词。")
        raise CodeGraphError("symbol_search_incomplete", "扫描预算耗尽，尚未找到定位词。")
    if count == 1 and complete_scan:
        line = matches[0]["line"]
        stream.seek(0)
        return _window(stream, {**result, "matched_line": line}, max(1, line - min(5, amount - 1)),
                       amount, end, time.monotonic() + MAX_READ_SECONDS, budget)
    while matches:
        response = {
            **result, "matches": matches, "complete": complete_scan and len(matches) == count,
            "more_matches": not complete_scan or len(matches) < count,
        }
        if complete_scan:
            response["match_count"] = count
            if len(matches) < min(count, 20):
                response["reason"] = "output_budget"
        else:
            response["reason"] = "scan_budget"
        if json_size(response) <= budget:
            return response
        matches.pop()
    raise CodeGraphError("output_budget", "输出上限不足以返回候选。")


def _file(files: ProjectFiles, project_id: str, path, symbol, start_line, line_count, budget: int) -> dict:
    if not isinstance(path, str) or not path:
        raise CodeGraphError("invalid_input", "文件读取需要 path。")
    if type(line_count) is not int or not 1 <= line_count <= 200:
        raise CodeGraphError("invalid_input", "line_count 必须在 1–200 之间。")
    if start_line is not None and (type(start_line) is not int or start_line < 1 or symbol is not None):
        raise CodeGraphError("invalid_input", "起始行必须为正整数，且不能与 symbol 同时使用。")
    if symbol is not None and (not isinstance(symbol, str) or not symbol.strip() or len(symbol) > 160 or "\x00" in symbol):
        raise CodeGraphError("invalid_input", "symbol 必须是 1–160 字符的字面定位词。")
    with checked_open(files, path) as (relative, stream, signature):
        result = {"ok": True, "project_id": project_id, "path": relative, "live": True}
        deadline = time.monotonic() + MAX_READ_SECONDS
        if symbol is not None:
            return _find_symbol(stream, result, symbol, line_count, signature[2], deadline, budget)
        return _window(stream, result, start_line or 1, line_count, signature[2], deadline, budget)


def graph_read(
    projects: Projects, project_id: str, *, kind: str = "file", path: str | None = None,
    symbol: str | None = None, start_line: int | None = None, line_count: int | None = None,
    requests: list[dict] | None = None, offset: int = 0, limit: int = 50, output_budget: int = MAX_OUTPUT_BYTES,
) -> dict:
    try:
        validate_window(limit, offset, None)
        files = ProjectPaths(projects).files(project_id)
        if kind == "file" and requests is None and offset == 0 and limit == 50:
            return _file(files, project_id, path, symbol, start_line, 80 if line_count is None else line_count,
                         output_budget)
        if kind != "file" and any(value is not None for value in (symbol, start_line, line_count)):
            raise CodeGraphError("invalid_input", "目录和批读的顶层不接受文件文本选项。")
        result = {"ok": True, "project_id": project_id, "live": True}
        if kind == "directory" and requests is None and isinstance(path, str):
            relative, _ = resolve_path(files, path, directory=True)
            if offset > 10_000:
                raise CodeGraphError("scope_too_large", "目录分页超出单层浏览范围，请缩小目录。")
            listing = files.browse(directory=relative, limit=limit, offset=offset)
            if not listing["ok"]:
                raise _path_error(listing["error"], listing["message"])
            pagination = listing["pagination"]
            if pagination["enumeration_limited"]:
                raise CodeGraphError("scope_too_large", "目录项超过单层浏览上限，请缩小目录。")
            return page({**result, "path": relative}, "entries", listing["entries"], offset=offset,
                        more=pagination["has_more"], budget=output_budget)
        if kind == "batch" and path is None and isinstance(requests, list) and 1 <= len(requests) <= 12:
            items = []
            for index, request in enumerate(requests[offset:offset + limit], offset):
                try:
                    if not isinstance(request, dict) or "path" not in request or request.keys() - {
                        "path", "symbol", "start_line", "line_count"
                    } or any(value is None for value in request.values()):
                        raise CodeGraphError("invalid_input", "批读项的字段不合法。")
                    item = _file(files, project_id, request["path"], request.get("symbol"),
                                 request.get("start_line"), request.get("line_count", 80), output_budget - 144)
                except CodeGraphError as exc:
                    item = {"ok": False, "error": exc.code, "message": str(exc)}
                items.append({"index": index, **item})
                if json_size(items) > output_budget:
                    break
            return page(result, "items", items, offset=offset, more=offset + len(items) < len(requests),
                        budget=output_budget)
        raise CodeGraphError("invalid_input", "读取类型或参数组合不合法。")
    except CodeGraphError as exc:
        return {"ok": False, "error": exc.code, "message": str(exc)}
