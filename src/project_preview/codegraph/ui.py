from __future__ import annotations

import secrets
from posixpath import dirname, join, normpath
from typing import Annotated

from pydantic import Field, ValidationError

from ..work_monitor import INITIATIVE_ID, PLAN, TASK_FILE, TASK_ID, WorkScan
from ..filesystem import ToolFailure
from ..ui_server import local_handler, serve_handler
from .file_reverse import reverse_files
from .projects import Projects
from .paths import ProjectPaths, _path_error, resolve_path
from .protocol import Closed, Limit, Offset, PathValue, ProjectId, invoke
from .query import MAX_OUTPUT_BYTES, page
from .store import CodeGraphError


ASSETS = {"app.css", "codegraph.css", "codegraph-workspace.js", "graph-view.js", "source-view.js",
          "graph-editor.js", "graph-health.js", "browse-instances.js", "file-directory.js", "file-reverse.js",
          "work-monitor.js", "work-markdown.js", "markdown-it.min.js"}
ROUTES = {"/api/" + name: "graph_" + name for name in ("project", "search", "inspect", "read", "edit", "health")}
ROUTES["/api/work-monitor"] = "work_monitor"


class DirectoryArgs(Closed):
    project_id: ProjectId
    path: PathValue = ""
    limit: Limit = 50
    offset: Offset = 0


class WorkReference(Closed):
    target: Annotated[str, Field(min_length=1, max_length=1024)]
    wiki: bool


class WorkLinksArgs(Closed):
    project_id: ProjectId
    path: PathValue
    references: Annotated[list[WorkReference], Field(max_length=16)]


def work_links(projects: Projects, body: dict) -> dict:
    try:
        args = WorkLinksArgs.model_validate(body)
        files = ProjectPaths(projects).files(args.project_id)
        source, _ = resolve_path(files, args.path)
    except ValidationError:
        return {"ok": False, "error": "invalid_input", "message": "工作正文链接查询参数不合法。"}
    except CodeGraphError as exc:
        return {"ok": False, "error": exc.code, "message": str(exc)}

    results = []
    task_candidates = None
    for reference in args.references:
        target = reference.target
        results.append(None)
        if target.startswith("//") or ":" in target or "\\" in target:
            continue
        if target.startswith("/"):
            candidates = [target[1:]]
        elif reference.wiki and not target.startswith(("./", "../")) and "/" in target:
            candidates = [target, join(dirname(source), target)]
        else:
            candidates = [join(dirname(source), target)]
            if reference.wiki and not target.startswith(("./", "../")):
                candidates.append(target)
        for candidate in candidates:
            names = [candidate]
            if reference.wiki and not candidate.lower().endswith(".md"):
                names.append(candidate + ".md")
            for name in names:
                try:
                    relative, _ = resolve_path(files, normpath(name))
                except CodeGraphError:
                    continue
                result = {"path": relative}
                parts = relative.split("/")
                task = TASK_FILE.fullmatch(parts[-1]) if parts[:2] == ["ai", "plan"] else None
                if task:
                    result.update(view="task", id=task[1])
                elif (len(parts) == 4 and parts[:2] == ["ai", "initiatives"] and parts[-1] == "README.md"
                      and parts[2] != "temp" and INITIATIVE_ID.fullmatch(parts[2])):
                    result.update(view="initiative", id=parts[2])
                results[-1] = result
                break
            if results[-1] is not None:
                break
        if results[-1] is None and TASK_ID.fullmatch(target):
            if task_candidates is None:
                scan = WorkScan(files, "overview", None)
                task_candidates = scan.task_candidates(scan.directory(PLAN, optional=True) or [])
                if scan.partial:
                    task_candidates = {}
            paths = task_candidates.get(target, [])
            if len(paths) == 1:
                try:
                    relative, _ = resolve_path(files, paths[0])
                except CodeGraphError:
                    continue
                results[-1] = {"path": relative, "view": "task", "id": target}
    return {"ok": True, "references": results}


def browse_directory(projects: Projects, body: dict) -> dict:
    try:
        args = DirectoryArgs.model_validate(body)
        files = ProjectPaths(projects).files(args.project_id)
        relative, directory = resolve_path(files, args.path, directory=True)
        entries = sorted(
            (entry for entry in files.list_directory(relative, directory) if len(entry["path"]) <= 4096),
            key=lambda entry: entry["type"] != "directory",
        )
        end = args.offset + args.limit
        return page({"ok": True, "path": relative}, "entries", entries[args.offset:end],
                    offset=args.offset, more=end < len(entries), budget=MAX_OUTPUT_BYTES)
    except ValidationError:
        return {"ok": False, "error": "invalid_input", "message": "文件目录查询参数不合法。"}
    except (CodeGraphError, ToolFailure) as exc:
        error = _path_error(exc.code, exc.message) if isinstance(exc, ToolFailure) else exc
        return {"ok": False, "error": error.code, "message": str(error)}


def make_handler(projects: Projects, token: str, *, dev: bool = False):
    def dispatch(path: str, body: dict) -> dict:
        if path == "/api/projects" and not body:
            return {"ok": True, "projects": [
                {key: project[key] for key in ("project_id", "name")} for project in projects.list()
            ]}
        if path == "/api/directory":
            return browse_directory(projects, body)
        if path == "/api/file-reverse":
            return reverse_files(projects, body)
        if path == "/api/work-links":
            return work_links(projects, body)
        return invoke(projects, ROUTES.get(path, ""), body)

    return local_handler(
        token, dev=dev, page_name="codegraph.html", assets=ASSETS,
        dispatch=dispatch, request_bytes=135168,
    )


def serve_ui(projects: Projects, *, port: int, open_browser: bool, dev: bool = False) -> None:
    if not 0 <= port <= 65535:
        raise ValueError("port 必须是 0–65535 的整数。")
    handler = make_handler(projects, secrets.token_hex(32), dev=dev)
    serve_handler(handler, projects.store.path, port=port, open_browser=open_browser)
