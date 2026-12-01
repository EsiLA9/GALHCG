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
FIXTURES = ROOT / "GALHCG-Unified-CodeGraph-Tasks" / "fixture"
PROBES = ("Node Names", "Lateral Relations", "Shared Requests", "Graph Health", "Source Mappings")
PROJECT_SUMMARY = ("GALHCG 保存项目的模块、概念、关系和源码入口。人类通过本地审阅台浏览和维护这份工程图，"
                   "Agent 通过 MCP 读取同一份知识。两端共用查询和编辑入口，并在需要核实时读取当前项目文件。")


async def verify(command: str, args: list[str], *, show_observation: bool = False):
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
        changes = json.loads((FIXTURES / "galhcg-graph-create.json").read_text(encoding="utf-8"))["changes"]
        preview, preview_bytes = await call("graph_edit", {
            "project_id": "galhcg", "revision": 0, "preview": True, "changes": changes,
        })
        assert not preview["committed"] and preview["revision"] == 0 and len(preview["preview"]) == len(changes)
        written, receipt = await call("graph_edit", {"project_id": "galhcg", "revision": 0, "changes": changes})
        assert written["committed"] and written["revision"] == 1
        if show_observation:
            await verify_observation(client)
            return
        root, _ = await call("graph_project", {"project_id": "galhcg"})
        assert len(root["modules"]) == 5
        measured = {}
        for word in ("查找", "修订", "复核"):
            found, size = await call("graph_search", {"project_id": "galhcg", "query": word, "match": "names"})
            assert found["ambiguous_terms"] == [{"query": word, "count": 2}], found
            measured[word] = size
            for result in found["results"]:
                print(word, result["name"], result["matched"][0]["alias_note"], sep=" | ")
        for name in PROBES:
            card, card_bytes = await call("graph_inspect", {"project_id": "galhcg", "name": name})
            requests = [
                {"path": source["path"], "symbol": symbol, "line_count": 12}
                for source in card["files"] for symbol in source["symbols"]
            ]
            read, source_bytes = await call("graph_read", {
                "project_id": "galhcg", "kind": "batch", "requests": requests,
            })
            assert read["complete"] and len(read["items"]) == len(requests)
            for item, request in zip(read["items"], requests, strict=True):
                assert item["ok"] and item["matched_line"] > 0, (name, item)
                assert any(request["symbol"] in row["text"] for row in item["lines"])
                print(f"{name} | {item['path']}:{item['matched_line']}")
            print(f"{card_bytes}+{source_bytes} bytes")
        quality, _ = await call("graph_health", {"project_id": "galhcg", "check": "quality", "revision": 1})
        assert quality["complete"] and not quality["results"], quality
        baseline, _ = await call("graph_edit", {"project_id": "galhcg", "revision": 1, "changes": [
            {"op": "review", "name": name} for name in PROBES
        ]})
        assert baseline["revision"] == 2
        relation, _ = await call("graph_inspect", {"project_id": "galhcg", "name": "Lateral Relations"})
        changed, _ = await call("graph_edit", {"project_id": "galhcg", "revision": 2, "changes": [
            {"op": "rename", "name": "Lateral Relations", "new_name": "Horizontal Relations"},
        ]})
        renamed, _ = await call("graph_inspect", {"project_id": "galhcg", "name": "Horizontal Relations"})
        assert renamed["files"] == relation["files"] and renamed["depends_on"] == relation["depends_on"]
        assert relation["reviewed_at"] and renamed["reviewed_at"] is None
        health, _ = await call("graph_health", {"project_id": "galhcg", "check": "changed",
                                                 "name": "Horizontal Relations", "revision": changed["revision"]})
        assert len(health["results"]) == 2
        assert all(item["status"] == "unchanged" and item["reviewed_at"] is None for item in health["results"])
        final, _ = await call("graph_project", {"project_id": "galhcg"})
        assert final["revision"] == changed["revision"] == 3
        size = len(schema.model_dump_json(by_alias=True, exclude_none=True).encode("utf-8"))
        print(json.dumps({"schema_bytes": size, "search_bytes": measured, "edit_preview_bytes": preview_bytes,
                          "edit_receipt_bytes": receipt, "root_modules": 5, "concepts": 20,
                          "final_revision": final["revision"]}, ensure_ascii=False))


async def verify_observation(client):
    project = {"project_id": "galhcg"}
    calls = [
        ("graph_project", {**project, "view": "overview"}),
        ("graph_inspect", {**project, "view": "observation", "names": ["Shared Requests"]}),
        ("graph_inspect", {**project, "view": "observation", "names": ["Shared Requests", "Atomic Editing"]}),
    ]
    outputs = []
    for tool, args in calls:
        result = await client.call_tool(tool, args)
        assert not result.is_error and result.structured_content is None and len(result.content) == 1, result
        text = result.content[0].text
        assert "galhcg @ 1" in text and "未展示" not in text, text
        if tool == "graph_project":
            assert PROJECT_SUMMARY in text and text.count("模块 ") == 5, text
        else:
            assert text.count('"Shared Requests" → "Atomic Editing" · depends_on') == 1, text
            for name in args["names"]:
                assert text.count(f'\n焦点 "{name}"') == 1, text
        outputs.append(text)
        print(f"{tool} {json.dumps(args, ensure_ascii=False)}\n\n{text}\n")
    limited = {**calls[-1][1], "limit": 1}
    first = await client.call_tool("graph_inspect", limited)
    text = first.content[0].text
    assert "未展示 · 焦点 1" in text, text
    resume = json.loads(text.split("\n续读 · graph_inspect ", 1)[1])
    assert resume["offset"] == resume["revision"] == 1, resume
    second = await client.call_tool("graph_inspect", resume)
    assert not second.is_error and '\n焦点 "Atomic Editing"' in second.content[0].text, second
    stale = await client.call_tool("graph_inspect", {**resume, "revision": 0})
    assert stale.is_error and stale.structured_content["error"] == "revision_conflict", stale
    same = await client.call_tool("graph_inspect", calls[-1][1])
    assert not same.is_error and same.content[0].text == outputs[-1], same


def main():
    if sys.argv[1:] == ["--browser"]:
        verify_browser()
        return
    if sys.argv[1:] not in ([], ["--observe"]):
        raise SystemExit("Usage: codegraph-live.py [--browser | --observe]")
    show_observation = sys.argv[1:] == ["--observe"]

    with TemporaryDirectory() as directory:
        console = Path(sys.executable).with_name("project-preview-mcp.exe" if os.name == "nt" else "project-preview-mcp")
        command, base = (str(console), []) if console.is_file() else (sys.executable, ["-m", "project_preview"])
        args = [*base, "--data-dir", directory]
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
        register = ["project", "add", "--id", "galhcg", "--root", str(ROOT), "--name", "GALHCG"]
        if show_observation:
            register += ["--summary", PROJECT_SUMMARY]
        subprocess.run([command, *args, *register], env=env, check=True, stdout=subprocess.DEVNULL)
        asyncio.run(verify(command, args, show_observation=show_observation))


def verify_browser():
    from project_preview.codegraph.edit import edit
    from project_preview.codegraph.projects import Projects
    from project_preview.codegraph.store import Store
    from project_preview.codegraph.ui import make_handler

    with TemporaryDirectory() as directory:
        base = Path(directory).resolve()
        project = shutil.copytree(FIXTURES / "DemoGame", base / "demo")
        other = base / "other"
        other.mkdir()
        projects = Projects(Store(base / "data"))
        projects.add("demo", project, "DemoGame")
        projects.add("other", other, "Other")
        changes = json.loads((FIXTURES / "graph-create.json").read_text(encoding="utf-8"))["changes"]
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
