from __future__ import annotations

import os
import stat
import time
from pathlib import Path

from ..filesystem import MAX_BROWSE_SCAN, ProjectFiles, ToolFailure
from .paths import ProjectPaths, _path_error, normalize_file_path, resolve_path
from .projects import Projects
from .query import MAX_OUTPUT_BYTES, json_size, query_terms, validate_window
from .source_read import MAX_FILE_BYTES, MAX_LINE_CHARS, checked_open, text_lines
from .store import CodeGraphError


MAX_VISITED = 2000
MAX_SEARCH_SECONDS = 2.0
MAX_SEARCH_BYTES = 32 * 1024 * 1024


def _parts(path: str) -> tuple[str, ...]:
    return tuple(path.split("/")) if path else ()


def _entries(directory: Path) -> list:
    entries = []
    try:
        with os.scandir(directory) as children:
            for entry in children:
                if len(entries) == MAX_BROWSE_SCAN:
                    raise CodeGraphError("scope_too_large", "单层目录项超过排序上限，请缩小目录。")
                entries.append(entry)
    except OSError as exc:
        raise CodeGraphError("path_unreadable", "目录不可读取。") from exc
    return sorted(entries, key=lambda entry: entry.name)


def _walk(files: ProjectFiles, root: Path, prefix: tuple, marker: tuple, resume_file: bool):
    queue = [(prefix, iter(_entries(root)))]
    while queue:
        parent, entries = queue[-1]
        entry = next(entries, None)
        if entry is None:
            queue.pop()
            continue
        parts = (*parent, entry.name)
        if parts < marker and parts != marker[:len(parts)]:
            continue
        relative = "/".join(parts)
        if len(relative) > 4096 or any(0xD800 <= ord(char) <= 0xDFFF for char in entry.name):
            continue
        try:
            if normalize_file_path(relative) != relative:
                continue
        except CodeGraphError:
            continue
        try:
            info = entry.stat(follow_symlinks=False)
            path = Path(entry.path)
            if files._is_reparse_or_symlink(info, path):
                continue
            is_directory = stat.S_ISDIR(info.st_mode)
            if not is_directory and not stat.S_ISREG(info.st_mode):
                continue
            if files._is_ignored(relative, is_dir=is_directory):
                continue
            if is_directory:
                _, directory = resolve_path(files, relative, directory=True)
                if parts > marker:
                    yield relative, "directory", None
                queue.append((parts, iter(_entries(directory))))
            elif parts > marker or (parts == marker and resume_file):
                yield relative, "file", None
        except (OSError, ToolFailure, CodeGraphError) as exc:
            if isinstance(exc, CodeGraphError) and exc.code == "scope_too_large":
                raise
            if parts >= marker:
                code = exc.code if isinstance(exc, CodeGraphError) else "path_unreadable"
                yield relative, None, code


def _after(value, target: str, prefix: tuple) -> tuple[tuple, int, bool]:
    if value is None:
        return prefix, 0, False
    if not isinstance(value, dict) or "path" not in value:
        raise CodeGraphError("invalid_input", "续页位置需要 path。")
    if target == "path" and value.keys() != {"path"}:
        raise CodeGraphError("invalid_input", "路径检索位置只接受 path。")
    if target == "source" and value.keys() not in ({"path", "line"}, {"path", "end"}):
        raise CodeGraphError("invalid_input", "源码检索位置需要 line 或 end。")
    path = normalize_file_path(value["path"])
    position = _parts(path)
    if path != value["path"] or position[:len(prefix)] != prefix or len(position) <= len(prefix):
        raise CodeGraphError("invalid_input", "续页位置须为目录范围内的规范路径。")
    line = value.get("line", 0)
    if type(line) is not int or line < 0 or ("end" in value and value["end"] is not True):
        raise CodeGraphError("invalid_input", "续页行号或文件结束标记不合法。")
    return position, line, target == "source" and "end" not in value


def search_files(
    projects: Projects, project_id: str, query: str | list[str], *, target: str,
    directory: str = "", after: dict | None = None, case_sensitive: bool | None = None,
    limit: int = 20, output_budget: int = MAX_OUTPUT_BYTES,
) -> dict:
    try:
        validate_window(limit, 0, None)
        if target not in ("path", "source") or (case_sensitive is not None and type(case_sensitive) is not bool):
            raise CodeGraphError("invalid_input", "文件检索的 target 或 case_sensitive 不合法。")
        case_sensitive = target == "source" if case_sensitive is None else case_sensitive
        terms = [(term, term if case_sensitive else term.casefold()) for term in query_terms(query)]
        files = ProjectPaths(projects).files(project_id)
        prefix, root = resolve_path(files, directory, directory=True)
        marker, resume_line, resume_file = _after(after, target, _parts(prefix))
        result = {"ok": True, "project_id": project_id, "target": target, "live": True, "results": [],
                  "skipped": [], "skipped_count": 0}
        records = result["results"]
        position = None
        visited = read_bytes = 0
        deadline = time.monotonic() + MAX_SEARCH_SECONDS

        def matched(text):
            key = text if case_sensitive else text.casefold()
            return [term for term, literal in terms if literal in key]

        def append(row, current):
            if len(records) >= limit:
                return "page_limit"
            records.append(row)
            sample = {**result, "complete": False, "next_after": current, "reason": "output_budget"}
            # Reserve space for skipped-file summaries encountered later on the same page.
            if json_size(sample) + min(4096, output_budget // 10) > output_budget:
                records.pop()
                if not records:
                    raise CodeGraphError("output_budget", "输出上限不足以返回一条完整命中。")
                return "output_budget"
            return None

        def stopped(reason):
            if position is None or position == after:
                raise CodeGraphError("scan_budget" if reason != "output_budget" else reason,
                                     "本次无法推进扫描位置，请缩小目录或重试。")
            response = {**result, "complete": False, "next_after": position}
            if reason != "page_limit":
                response["reason"] = reason
            if json_size(response) > output_budget:
                raise CodeGraphError("output_budget", "输出上限不足以返回完整续页位置。")
            return response

        def skip(path, code):
            result["skipped_count"] += 1
            if len(result["skipped"]) < 8:
                result["skipped"].append({"path": path[:256], "error": code})

        for path, kind, error in _walk(files, root, _parts(prefix), marker, resume_file):
            if visited >= MAX_VISITED or time.monotonic() >= deadline:
                return stopped("scan_budget")
            visited += 1
            current = {"path": path}
            if target == "path":
                if error:
                    skip(path, error)
                elif kind == "file" and matched(path):
                    if reason := append({"path": path}, current):
                        return stopped(reason)
                position = current
                continue
            if error or kind == "directory":
                if error:
                    skip(path, error)
                position = {**current, "end": True}
                continue
            initial_position = position
            row_start = len(records)
            try:
                with checked_open(files, path) as (_, stream, signature):
                    size = signature[2]
                    if size > MAX_FILE_BYTES:
                        raise CodeGraphError("file_too_large", "文件超过单文件扫描上限。")
                    if read_bytes + size > MAX_SEARCH_BYTES:
                        return stopped("scan_budget")
                    try:
                        for number, text in text_lines(stream, end=size, deadline=deadline):
                            if _parts(path) == marker and number <= resume_line:
                                continue
                            line_position = {**current, "line": number}
                            hits = matched(text)
                            if hits:
                                row = {"path": path, "line": number, "text": text[:MAX_LINE_CHARS], "matched": hits}
                                if len(text) > MAX_LINE_CHARS:
                                    row["clipped"] = True
                                if reason := append(row, line_position):
                                    return stopped(reason)
                            position = line_position
                    finally:
                        read_bytes += stream.tell()
            except CodeGraphError as exc:
                if exc.code == "scan_budget":
                    return stopped("scan_budget")
                if exc.code == "output_budget":
                    raise
                del records[row_start:]
                position = initial_position
                skip(path, exc.code)
            position = {**current, "end": True}
        result.update(complete=True, next_after=None)
        if json_size(result) > output_budget:
            raise CodeGraphError("output_budget", "输出上限不足以返回扫描结果。")
        return result
    except CodeGraphError as exc:
        return {"ok": False, "error": exc.code, "message": str(exc)}
