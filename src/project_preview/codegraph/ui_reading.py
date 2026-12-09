from __future__ import annotations

from collections import deque
from hashlib import sha256
import json
from posixpath import split
from typing import Annotated

from pydantic import Field, ValidationError

from ..filesystem import ToolFailure
from ..work_monitor import INITIATIVE_ID, INITIATIVES
from .paths import ProjectPaths, _path_error, resolve_path, stored_file_path
from .protocol import Closed, PathValue, ProjectId
from .query import json_size
from .source_read import checked_open
from .store import CodeGraphError


MAX_DOCUMENT_BYTES = 512 * 1024
MAX_TREE_BYTES = 512 * 1024
MAX_TREE_DIRECTORIES = 128
MAX_TREE_ENTRIES = 2_000


class ReadingArgs(Closed):
    project_id: ProjectId
    path: PathValue
    version: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")] | None = None


def _version(*parts) -> str:
    return sha256(json.dumps(parts, ensure_ascii=True).encode("ascii")).hexdigest()


def initiative_tree(files, args: ReadingArgs) -> dict:
    root = stored_file_path(args.path)
    parent, name = split(root)
    if parent != INITIATIVES or name == "temp" or not INITIATIVE_ID.fullmatch(name):
        raise CodeGraphError("invalid_input", "请指定 Initiative 根目录。")
    queue = deque([root])
    directories = {}
    nodes, size = 0, 0
    complete = True
    inspected = 0
    while queue and inspected < MAX_TREE_DIRECTORIES:
        path = queue.popleft()
        inspected += 1
        try:
            relative, absolute = resolve_path(files, path, directory=True)
            entries = [row for row in files.list_directory(relative, absolute) if len(row["path"]) <= 4096]
        except (CodeGraphError, ToolFailure) as exc:
            if path == root and exc.code != "scope_too_large":
                raise
            complete = False
            continue
        cost = json_size({path: entries})
        if nodes + len(entries) > MAX_TREE_ENTRIES or size + cost > MAX_TREE_BYTES:
            complete = False
            continue
        directories[path] = entries
        nodes += len(entries)
        size += cost
        queue.extend(row["path"] for row in entries if row["type"] == "directory")
    complete = complete and not queue
    version = _version(str(files.root), root, directories, complete)
    if version == args.version:
        return {"version": version, "unchanged": True}
    return {"version": version, "directories": directories, "complete": complete}


def markdown_document(files, args: ReadingArgs) -> dict:
    if not args.path.lower().endswith(".md"):
        raise CodeGraphError("invalid_input", "正文读取需要 Markdown 路径。")
    with checked_open(files, args.path) as (path, stream, signature):
        version = _version(str(files.root), path, signature)
        if version == args.version:
            return {"version": version, "unchanged": True}
        if signature[2] > MAX_DOCUMENT_BYTES:
            return {"version": version, "path": path, "paged": True}
        raw = stream.read(MAX_DOCUMENT_BYTES + 1)
        if len(raw) > MAX_DOCUMENT_BYTES:
            raise CodeGraphError("file_changed", "文件在读取时发生变化。")
        if b"\x00" in raw:
            raise CodeGraphError("binary_file", "文件含有二进制 NUL 字节。")
        try:
            body = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise CodeGraphError("invalid_encoding", "文件必须是 UTF-8 文本。") from exc
    return {"version": version, "path": path, "body": body}


def browse_reading(projects, body: dict, read) -> dict:
    try:
        args = ReadingArgs.model_validate(body)
        files = ProjectPaths(projects).files(args.project_id)
        return {"ok": True, **read(files, args)}
    except ValidationError:
        return {"ok": False, "error": "invalid_input", "message": "浏览读取参数不合法。"}
    except (CodeGraphError, ToolFailure) as exc:
        error = _path_error(exc.code, exc.message) if isinstance(exc, ToolFailure) else exc
        return {"ok": False, "error": error.code, "message": str(error)}
