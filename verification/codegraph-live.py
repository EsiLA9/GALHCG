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
FIXTURES = ROOT / "tests" / "fixtures" / "unified-codegraph"
PROBES = ("Node Names", "Lateral Relations", "Shared Requests", "Graph Health", "Source Mappings")
PROJECT_SUMMARY = ("GALHCG 保存项目的模块、概念、关系和源码入口。人类通过本地审阅台浏览和维护这份工程图，"
                   "Agent 通过 MCP 读取同一份知识。两端共用查询和编辑入口，并在需要核实时读取当前项目文件。")


async def verify(command: str, args: list[str], *, observation: str = ""):
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    params = StdioServerParameters(command=command, args=args, cwd=str(ROOT), env=env)
    async with Client(params, mode="legacy", raise_exceptions=False) as client:
        async def call(tool, arguments):
            result = await client.call_tool(tool, arguments)
            data = result.structured_content
            assert isinstance(data, dict) and data["ok"] and not result.is_error, (tool, data)
            return data, len(result.content[0].text.encode("utf-8"))

        schema = await client.list_tools()
        assert {tool.name for tool in schema.tools} == {
            "graph_project", "graph_search", "graph_inspect", "graph_read", "graph_edit", "graph_health", "work_monitor",
        }
        project, _ = await call("graph_project", {"workspace_path": str(ROOT / "src")})
        assert project["project_id"] == "galhcg" and project["revision"] == 0
        changes = json.loads((FIXTURES / "galhcg-graph-create.json").read_text(encoding="utf-8"))["changes"]
        preview, preview_bytes = await call("graph_edit", {
            "project_id": "galhcg", "revision": 0, "preview": True, "changes": changes,
        })
        assert not preview["committed"] and preview["revision"] == 0 and len(preview["preview"]) == len(changes)
        written, receipt = await call("graph_edit", {"project_id": "galhcg", "revision": 0, "changes": changes})
        assert written["committed"] and written["revision"] == 1
        if observation == "--observe-reading":
            await capture_reading(client, command, args, env)
            return
        if observation:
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
        assert "galhcg @1" in text and "未展示" not in text, text
        if tool == "graph_project":
            assert PROJECT_SUMMARY in text and text.count("\n### ") == 5, text
        else:
            if len(args["names"]) > 1:
                assert text.count("Shared Requests → Atomic Editing") == 1, text
                for name in args["names"]:
                    assert text.count(f"\n## {name}\n") == 1, text
            else:
                assert "\n## 依赖\n" in text and "\n### Atomic Editing\n" in text, text
        outputs.append(text)
        print(f"{tool} {json.dumps(args, ensure_ascii=False)}\n\n{text}\n")
    limited = {**calls[-1][1], "limit": 1}
    first = await client.call_tool("graph_inspect", limited)
    text = first.content[0].text
    assert "未展示 · 焦点 1" in text, text
    resume = json.loads(text.split("\n续读 · graph_inspect ", 1)[1])
    assert resume["offset"] == resume["revision"] == 1, resume
    second = await client.call_tool("graph_inspect", resume)
    assert not second.is_error and "\n## Atomic Editing\n" in second.content[0].text, second
    stale = await client.call_tool("graph_inspect", {**resume, "revision": 0})
    assert stale.is_error and stale.structured_content["error"] == "revision_conflict", stale
    same = await client.call_tool("graph_inspect", calls[-1][1])
    assert not same.is_error and same.content[0].text == outputs[-1], same


async def capture_reading(client, command, args, env):
    project = {"project_id": "galhcg"}
    inspect = {**project, "view": "observation"}

    async def capture(tool, params):
        result = await client.call_tool(tool, params)
        assert not result.is_error and result.structured_content is None and len(result.content) == 1, result
        text = result.content[0].text
        print(f"{tool} {json.dumps(params, ensure_ascii=False)}\n\n{text}\n")
        return text

    await capture("graph_project", {**project, "view": "overview"})
    for names in (["Review and Health"], ["Graph Health"], ["Review Capture"], ["Graph Health", "Review Capture"]):
        text = await capture("graph_inspect", {**inspect, "names": names})
        if names == ["Graph Health"] and "\n## 源码\n" in text:
            source = next(line for line in text.split("\n## 源码\n", 1)[1].splitlines()
                          if line.startswith("- ") and " [implementation]" in line)
            path, symbol = source[2:].split(" [implementation]", 1)[0].split(" :: ")
            result = await client.call_tool("graph_read", {
                **project, "path": path.strip(chr(96)), "symbol": symbol.strip(chr(96)), "line_count": 8,
            })
            assert result.structured_content["matched_line"] > 0, result
    params = {**inspect, "names": ["Graph Health", "Review Capture"], "limit": 1}
    for _ in range(32):
        text = await capture("graph_inspect", params)
        _, separator, continuation = text.rpartition("\n续读 · graph_inspect ")
        if not separator:
            break
        params = json.loads(continuation)
    else:
        raise AssertionError("Observation pagination did not finish")
    subprocess.run([command, *args, "project", "update", "--id", "galhcg", "--summary", ""],
                   env=env, check=True, stdout=subprocess.DEVNULL)
    await capture("graph_project", {**project, "view": "overview"})

    # Synthetic topology used only to exercise mixed presentation on the disposable graph.
    changes = [
        {"op": "create", "type": kind, "name": name, "parent": parent, "summary": summary}
        for kind, name, parent, summary in (
            ("Module", "Authoring", None, "组织作者内容。"),
            ("Module", "Working Copy", "Authoring", "组织工作文件、修订与持久化。"),
            ("Concept", "Project Read", "Authoring", "读取项目定义。"),
            ("Concept", "PackWorkingCopy", "Working Copy", "表达工作文件、基线、差量及修订。"),
            ("Concept", "Definition Editing", "Working Copy", "将定义变更转换为文件修改。"),
            ("Concept", "Working / Field Input (draft)", "PackWorkingCopy", "保存尚未转换的字段输入。"),
        )
    ]
    path = "src/project_preview/codegraph/protocol.py"
    changes += [
        {"op": "update", "name": "PackWorkingCopy", "aliases": [{"text": "工作状态", "note": "作者文件的修改状态。"}]},
        {"op": "map", "name": "PackWorkingCopy", "path": path, "roles": ["implementation"],
         "symbols": ["def invoke"], "note": "观察分发入口。"},
        {"op": "map", "name": "Definition Editing", "path": path, "roles": ["contract", "documentation"],
         "symbols": ["class InspectArgs"], "note": "观察正式参数。"},
        *[{"op": "link", "from": source, "to": target, "relation": relation, "note": note}
          for source, target, relation, note in (
              ("Working Copy", "Definition Editing", "related_to", "该子项也共享工作约定。"),
              ("PackWorkingCopy", "Definition Editing", "depends_on", "从定义变更取得文件修改。"),
              ("Definition Editing", "PackWorkingCopy", "depends_on", "使用工作副本的写入边界。"),
              ("PackWorkingCopy", "Definition Editing", "related_to", "共享工作文件约定。"),
              ("PackWorkingCopy", "Shared Requests", "depends_on", "复用请求。"),
              ("Definition Editing", "Shared Requests", "depends_on", "使用相同的请求边界。"),
          )],
    ]
    seeded = await client.call_tool("graph_edit", {**project, "revision": 2, "changes": changes})
    assert not seeded.is_error and seeded.structured_content["revision"] == 3, seeded
    for names in (["Authoring"], ["Working / Field Input (draft)"], ["Working Copy", "PackWorkingCopy"],
                  ["PackWorkingCopy", "Definition Editing"], ["PackWorkingCopy", "Shared Requests"]):
        await capture("graph_inspect", {**inspect, "names": names})


def main():
    if sys.argv[1:] == ["--browser"]:
        verify_browser()
        return
    if sys.argv[1:] not in ([], ["--observe"], ["--observe-reading"]):
        raise SystemExit("Usage: codegraph-live.py [--browser | --observe | --observe-reading]")
    observation = sys.argv[1] if len(sys.argv) == 2 else ""

    with TemporaryDirectory() as directory:
        console = Path(sys.executable).with_name("project-preview-mcp.exe" if os.name == "nt" else "project-preview-mcp")
        command, base = (str(console), []) if console.is_file() else (sys.executable, ["-m", "project_preview"])
        args = [*base, "--data-dir", directory]
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
        register = ["project", "add", "--id", "galhcg", "--root", str(ROOT), "--name", "GALHCG"]
        if observation:
            register += ["--summary", PROJECT_SUMMARY]
        subprocess.run([command, *args, *register], env=env, check=True, stdout=subprocess.DEVNULL)
        asyncio.run(verify(command, args, observation=observation))


def verify_browser():
    from zipfile import ZIP_DEFLATED, ZipFile

    from project_preview.codegraph.edit import edit
    from project_preview.codegraph.projects import Projects
    from project_preview.codegraph.protocol import invoke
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
        work_sample = base / "work-sample"
        long_label = "long-" + "directory-name-" * 5 + "end"
        for group in ("alpha", "beta", "empty"):
            directory = work_sample / "ai" / "initiatives" / group
            directory.mkdir(parents=True)
            (directory / "initiative.json").write_text(json.dumps(
                {"title": long_label if group == "empty" else group, "state": "active",
                 "tasks": [] if group == "empty" else ["task-0010"]}
            ), encoding="utf-8")
            (directory / "README.md").write_text(f"# {group}\n", encoding="utf-8")
        beta = work_sample / "ai/initiatives/beta"
        for folder in ("a10-folder", "a2-folder/nested", "z-folder"):
            (beta / folder).mkdir(parents=True)
        for name in ("z-intro.md", "part10.md", "part2.md", "a2-folder/nested/guide.md"):
            (beta / name).write_text("# Initiative 目录正文\n", encoding="utf-8")
        (work_sample / "ai/initiatives/focus.json").write_text('{"initiative":null,"task":null}', encoding="utf-8")
        (work_sample / "ai/plan").mkdir()
        for task in ("task-0002", "task-0010", "task-0100"):
            title = long_label if task == "task-0002" else task
            (work_sample / f"ai/plan/{task}-work.md").write_text(f"# {title}\n状态：待处理\n", encoding="utf-8")
        (work_sample / "ai/plan/task-0010-work.md").write_text(
            "# task-0010\n状态：待处理\n\n"
            "| 项目 | 结果 |\n| --- | --- |\n| **表格** | `测试值` |\n\n"
            "> 一段引用\n\n- [x] 完成项\n- 外层\n  1. *嵌套项*\n\n"
            "[[ai/guide/reading-note|可读取笔记]] [[不存在的笔记|不可读取笔记]] "
            "[[#验收标题|跳到小节]] [[task-0002|相关任务]] [外部链接](https://example.com)\n\n"
            "## 验收标题\n\n"
            "<script>throw new Error('markup must be plain text')</script>\n",
            encoding="utf-8",
        )
        (work_sample / "ai/archive").mkdir()
        with ZipFile(work_sample / "ai/archive/tasks.zip", "w", ZIP_DEFLATED) as archive:
            archive.writestr("ai/plan/task-0020-grouped.md",
                             "# 双组历史正文\n状态：已完成\n\n[[ai/guide/reading-note|归档中的现行笔记]]\n")
            archive.writestr("ai/plan/task-0021-unowned.md", "# 自由历史正文\n状态：已取消\n")
            archive.writestr("task-membership.json", json.dumps({"task-0020": ["alpha", "beta"]}))
        (work_sample / "ai/guide").mkdir()
        (work_sample / "ai/guide/reading-note.md").write_text(
            "# 已定位参考笔记\n\n| 章节 | 状态 |\n| --- | --- |\n| 未索引笔记 | 可阅读 |\n\n"
            "[下一份笔记](follow-up.MD#相关阅读) [[task-0002|关联任务]] "
            "[[ai/initiatives/alpha/README|关联任务组]] [[snippet.py|脚本文件]]\n",
            encoding="utf-8",
        )
        (work_sample / "ai/guide/follow-up.MD").write_text(
            "# 后续笔记\n\n## 相关阅读\n\n" + "\n" * 205 + "第二页末尾。\n", encoding="utf-8",
        )
        (work_sample / "ai/guide/snippet.py").write_text("print('测试其他类型文件')\n", encoding="utf-8")
        (work_sample / long_label).mkdir()
        (work_sample / long_label / "readme.txt").write_text("tree row", encoding="utf-8")
        projects.add("work-sample", work_sample, "Work Sample")
        assert edit(projects, "work-sample", [{"op": "create", "name": long_label, "type": "Module",
                                                "summary": "Tree row layout"}], revision=0)["committed"]
        work_root = os.environ.get("CODEGRAPH_WORK_ROOT")
        archive_sample = ""
        if work_root:
            work_root = Path(work_root).resolve(strict=True)
            projects.add("aronaclicker", work_root, "AronaClicker")
            args = {"project_id": "aronaclicker"}
            overview = invoke(projects, "work_monitor", args)
            assert overview["focus"]["state"] == "empty" and overview["diagnostics"]["count"] == 0, overview
            assert "task-0482" in {item["id"] for item in overview["ungrouped"]}
            for view, id in (("initiative", "authoring-package"), ("initiative", "game-package-pipeline"),
                             ("task", "task-0484")):
                detail = invoke(projects, "work_monitor", {**args, "view": view, "id": id})
                assert detail["ok"], detail
                local = (work_root / detail["item"]["path"]).read_bytes().decode("utf-8-sig")
                assert detail["body"] == local[:len(detail["body"])]
                if id == "authoring-package":
                    assert detail["members"] == []
                elif id == "game-package-pipeline":
                    assert len(detail["members"]) > 1
                else:
                    assert detail["item"]["path"].startswith("ai/plan/other-work/")
                    assert detail["item"]["state"] in local.splitlines()[2]
            listing = invoke(projects, "work_monitor", {**args, "view": "archive", "limit": 1})
            assert listing["ok"] and listing["tasks"], listing
            archive_sample = listing["tasks"][0]["id"]
            detail = invoke(projects, "work_monitor", {**args, "view": "archive_task", "id": archive_sample})
            assert detail["ok"], detail
            with ZipFile(work_root / listing["archive_path"]) as archive:
                actual = archive.read(detail["item"]["path"]).decode("utf-8-sig")
                assert detail["body"] == actual[:len(detail["body"])]
            print(f"Verified the actual AronaClicker archive: {listing['archive_path']} :: {archive_sample}.",
                  flush=True)
            assert invoke(projects, "graph_project", args)["revision"] == 0
            print(f"Verified the actual AronaClicker worktree: {overview['initiative_count']} initiatives, "
                  f"{overview['task_count']} tasks, {overview['ungrouped_count']} ungrouped.", flush=True)
        changes = json.loads((FIXTURES / "graph-create.json").read_text(encoding="utf-8"))["changes"]
        result = edit(projects, "demo", changes, revision=0)
        assert result["committed"], result
        projects.add("galhcg", ROOT, "GALHCG", summary=PROJECT_SUMMARY)
        changes = json.loads((FIXTURES / "galhcg-graph-create.json").read_text(encoding="utf-8"))["changes"]
        assert edit(projects, "galhcg", changes, revision=0)["committed"]
        extra = [
            {"op": "create", "name": f"Sample {i:02}", "type": "Module", "summary": "用于验证顶层模块分页。"}
            for i in range(10)
        ]
        extra += [
            {"op": "create", "name": "W" * 115, "type": "Concept", "parent": "Project Registry",
             "summary": "连续文本测试。" * 54},
            {"op": "map", "name": "Project Registry", "path": "src/project_preview/codegraph/store.py",
             "roles": ["consumer"], "note": "登记依赖图存储。"},
        ]
        extra += [
            {"op": "create", "name": f"Z Sample {i:02}", "type": "Concept", "parent": "MCP and Browser Consumers",
             "summary": "用于验证结构分支的独立续页。"}
            for i in range(18)
        ]
        assert edit(projects, "galhcg", extra, revision=1)["committed"]
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "CODEGRAPH_BROWSER_DB": str(base / "data"),
               "CODEGRAPH_WORK_SAMPLE": str(work_sample), "CODEGRAPH_ARCHIVE_SAMPLE": archive_sample,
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
