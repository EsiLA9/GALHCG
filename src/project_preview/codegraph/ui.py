from __future__ import annotations

import secrets

from ..ui_server import local_handler, serve_handler
from .projects import Projects
from .protocol import invoke


ASSETS = {"app.css", "codegraph.css", "codegraph-workspace.js", "graph-view.js", "source-view.js",
          "graph-editor.js", "graph-health.js", "browse-instances.js"}
ROUTES = {"/api/" + name: "graph_" + name for name in ("project", "search", "inspect", "read", "edit", "health")}


def make_handler(projects: Projects, token: str, *, dev: bool = False):
    def dispatch(path: str, body: dict) -> dict:
        if path == "/api/projects" and not body:
            return {"ok": True, "projects": [
                {key: project[key] for key in ("project_id", "name")} for project in projects.list()
            ]}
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
