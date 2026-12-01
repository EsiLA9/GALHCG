"""Create and inspect a disposable CodeGraph of this checkout over real stdio."""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

from mcp import Client, StdioServerParameters


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "src/project_preview/"
CODE = PACKAGE + "codegraph/"
GROUPS = {
    "Projects and Storage": (
        ("Project Registry", CODE + "projects.py", "class Projects", "Explicitly registers project roots and resolves an allowed workspace."),
        ("SQLite Store", CODE + "store.py", "class Store", "Recognizes the four-table database and owns transaction boundaries."),
        ("Workspace Safety", PACKAGE + "registration.py", "def canonical_workspace_root", "Validates absolute directory components before project matching."),
        ("Safe File Access", CODE + "paths.py", "def resolve_path", "Resolves a permitted relative path to a regular file or directory."),
    ),
    "Graph Entities and Edits": (
        ("Node Names", CODE + "nodes.py", "def name_key", "Normalizes names and distinguishes display names from stable internal keys."),
        ("Lateral Relations", CODE + "relations.py", "def link", "Stores directed dependencies and canonical undirected relationships."),
        ("Source Mappings", CODE + "sources.py", "def map_source", "Attaches permitted files directly to Concept nodes and preserves prior baselines."),
        ("Atomic Editing", CODE + "edit.py", "def edit", "Applies ordered edits at a known revision and rolls back invalid operations."),
    ),
    "Discovery and Source": (
        ("Graph Search", CODE + "search.py", "def search_graph", "Ranks saved names, aliases, literal symbols and summaries inside the selected project."),
        ("Concept Cards", CODE + "inspect.py", "def graph_inspect", "Reads the node and its direct neighborhood at one graph revision."),
        ("Source Reading", CODE + "source_read.py", "def graph_read", "Reads bounded current UTF-8 lines and literal symbol candidates."),
        ("File Search", CODE + "source_search.py", "def search_files", "Walks authorized current paths in a stable order and returns resumable positions."),
    ),
    "Review and Health": (
        ("Graph Health", CODE + "health.py", "def graph_health", "Returns graph counts, structural quality or current file comparisons without writing."),
        ("Review Capture", CODE + "review.py", "def observe", "Reads the actual file to compute a private comparison digest."),
        ("File Signature", PACKAGE + "file_state.py", "def capture_file_signature", "Observes file identity and metadata without reading file bytes."),
        ("Live Read Guard", CODE + "source_read.py", "def checked_open", "Checks an open file against its path before and after reading."),
    ),
    "MCP and Browser Consumers": (
        ("Stdio Server", CODE + "server.py", "async def run_stdio", "Exposes six typed tools through the SDK and preserves tool errors."),
        ("Shared Requests", CODE + "protocol.py", "def invoke", "Validates closed tool input and calls the same business functions from both transports."),
        ("Review Workspace", PACKAGE + "static/codegraph-workspace.js", "async function call", "Keeps project identity, requests and visible revision coherent in the browser."),
        ("Local HTTP", PACKAGE + "ui_server.py", "def local_handler", "Gates same-origin browser requests and serves local application assets."),
    ),
}
ALIASES = {
    "Graph Search": [{"text": "查找", "note": "查找已记录的概念、别名及定位词"}],
    "File Search": [{"text": "查找", "note": "查看当前磁盘路径或实际文本命中"}],
    "Atomic Editing": [{"text": "修订", "note": "事务中校验并递增图的持久整数"}],
    "Review Workspace": [{"text": "修订", "note": "浏览器向用户显示并绑定编辑草稿的当前图版本"}],
}


def fixture():
    changes = []
    for group, entries in GROUPS.items():
        changes.append({"op": "create", "type": "Module", "name": group, "summary": group + " contracts and behavior."})
        for name, path, symbol, summary in entries:
            changes.append({
                "op": "create", "type": "Concept", "name": name, "parent": group, "summary": summary,
                "aliases": ALIASES.get(name, []),
                "sources": [{"path": path, "roles": ["implementation"], "symbols": [symbol], "note": summary}],
            })
    for source, target, note in (
        ("Shared Requests", "Atomic Editing", "Both transports send edits through this transaction boundary."),
        ("Local HTTP", "Shared Requests", "The local HTTP dispatcher serves the shared request contract."),
        ("Stdio Server", "Shared Requests", "SDK tool handlers delegate to the same dispatcher."),
        ("Source Mappings", "Safe File Access", "New mappings validate just the selected path."),
        ("Graph Health", "Review Capture", "Changed checks reuse safe digest capture without performing review writes."),
        ("Lateral Relations", "Node Names", "Resolve names once and store stable node keys in both endpoints."),
    ):
        changes.append({"op": "link", "from": source, "relation": "depends_on", "to": target, "note": note})
    return changes


async def verify(command: str, args: list[str]):
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    params = StdioServerParameters(command=command, args=args, cwd=str(ROOT), env=env)
    async with Client(params, mode="legacy", raise_exceptions=False) as client:
        async def call(tool, arguments):
            result = await client.call_tool(tool, arguments)
            data = result.structured_content
            assert isinstance(data, dict) and data["ok"] and not result.is_error, (tool, data)
            return data, len(result.content[0].text.encode("utf-8"))

        schema = await client.list_tools()
        assert len(schema.tools) == 6
        project, _ = await call("graph_project", {"workspace_path": str(ROOT / "src")})
        assert project["project_id"] == "galhcg" and project["revision"] == 0
        written, receipt = await call("graph_edit", {"project_id": "galhcg", "revision": 0, "changes": fixture()})
        assert written["committed"] and written["revision"] == 1
        root, _ = await call("graph_project", {"project_id": "galhcg"})
        assert len(root["modules"]) == 5
        measured = {}
        for word in ("查找", "修订"):
            found, size = await call("graph_search", {"project_id": "galhcg", "query": word, "match": "names"})
            assert found["ambiguous_terms"] == [{"query": word, "count": 2}], found
            measured[word] = size
            for result in found["results"]:
                print(word, result["name"], result["matched"][0]["alias_note"], sep=" | ")
        for name in ("Node Names", "Lateral Relations", "Shared Requests", "Graph Health", "Source Mappings"):
            card, card_bytes = await call("graph_inspect", {"project_id": "galhcg", "name": name})
            source = card["files"][0]
            read, source_bytes = await call("graph_read", {
                "project_id": "galhcg", "path": source["path"], "symbol": source["symbols"][0], "line_count": 12,
            })
            assert read["matched_line"] > 0, (name, read)
            assert any(source["symbols"][0] in row["text"] for row in read["lines"])
            print(f"{name} | {source['path']}:{read['matched_line']} | {card_bytes}+{source_bytes} bytes")
        relation, _ = await call("graph_inspect", {"project_id": "galhcg", "name": "Lateral Relations"})
        changed, _ = await call("graph_edit", {"project_id": "galhcg", "revision": 1, "changes": [
            {"op": "rename", "name": "Lateral Relations", "new_name": "Horizontal Relations"},
        ]})
        renamed, _ = await call("graph_inspect", {"project_id": "galhcg", "name": "Horizontal Relations"})
        assert renamed["files"] == relation["files"] and renamed["depends_on"] == relation["depends_on"]
        health, _ = await call("graph_health", {"project_id": "galhcg", "check": "changed",
                                                 "name": "Source Mappings", "revision": changed["revision"]})
        assert health["results"][0]["status"] == "unreviewed"
        final, _ = await call("graph_project", {"project_id": "galhcg"})
        assert final["revision"] == changed["revision"] == 2
        size = len(schema.model_dump_json(by_alias=True, exclude_none=True).encode("utf-8"))
        print(json.dumps({"schema_bytes": size, "search_bytes": measured, "edit_receipt_bytes": receipt,
                          "root_modules": 5, "concepts": 20, "final_revision": 2}, ensure_ascii=False))


def main():
    if sys.argv[1:] == ["--browser"]:
        verify_browser()
        return
    if sys.argv[1:]:
        raise SystemExit("Usage: codegraph-live.py [--browser]")

    with TemporaryDirectory() as directory:
        console = Path(sys.executable).with_name("project-preview-mcp.exe" if os.name == "nt" else "project-preview-mcp")
        command, base = (str(console), []) if console.is_file() else (sys.executable, ["-m", "project_preview"])
        args = [*base, "--data-dir", directory]
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
        subprocess.run([command, *args, "project", "add", "--id", "galhcg", "--root", str(ROOT), "--name", "GALHCG"],
                       env=env, check=True, stdout=subprocess.DEVNULL)
        asyncio.run(verify(command, args))


def verify_browser():
    from project_preview.codegraph.edit import edit
    from project_preview.codegraph.projects import Projects
    from project_preview.codegraph.store import Store
    from project_preview.codegraph.ui import make_handler

    fixture_root = ROOT / "GALHCG-Unified-CodeGraph-Tasks" / "fixture"
    with TemporaryDirectory() as directory:
        base = Path(directory).resolve()
        project = shutil.copytree(fixture_root / "DemoGame", base / "demo")
        other = base / "other"
        other.mkdir()
        projects = Projects(Store(base / "data"))
        projects.add("demo", project, "DemoGame")
        projects.add("other", other, "Other")
        changes = json.loads((fixture_root / "graph-create.json").read_text(encoding="utf-8"))["changes"]
        result = edit(projects, "demo", changes, revision=0)
        assert result["committed"], result
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "CODEGRAPH_BROWSER_DB": str(base / "data"),
               "CODEGRAPH_BROWSER_ROOT": str(project), "CODEGRAPH_BROWSER_PYTHON": sys.executable}
        with ThreadingHTTPServer(("127.0.0.1", 0), make_handler(projects, "test-session")) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                subprocess.run(["node", "verification/codegraph-browser.cjs", f"http://127.0.0.1:{server.server_port}/"],
                               cwd=ROOT, env=env, check=True)
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    main()
