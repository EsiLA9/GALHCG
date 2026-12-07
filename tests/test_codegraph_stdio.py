import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from mcp import Client, StdioServerParameters

from project_preview.codegraph.projects import Projects
from project_preview.codegraph.store import Store


PROJECT = Path(__file__).resolve().parents[1]
FIXTURE = PROJECT / "GALHCG-Unified-CodeGraph-Tasks" / "fixture"
TOOLS = {"graph_project", "graph_search", "graph_inspect", "graph_read", "graph_edit", "graph_health", "work_monitor"}


class CodeGraphStdioTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name).resolve()
        self.root = shutil.copytree(FIXTURE / "DemoGame", base / "game")
        other = base / "other"
        other.mkdir()
        projects = Projects(Store(base / "data"))
        projects.add("demo", self.root, "游戏")
        projects.add("other", other, "Other")
        self.params = StdioServerParameters(
            command=sys.executable, args=["-m", "project_preview.codegraph.cli", "--data-dir", str(base / "data")],
            cwd=str(PROJECT), env={**os.environ, "PYTHONPATH": str(PROJECT / "src"), "PYTHONIOENCODING": "utf-8"},
        )
        self.fixture = json.loads((FIXTURE / "graph-create.json").read_text(encoding="utf-8"))
        self.bytes = []

    async def call(self, client, name, arguments, error=None):
        result = await client.call_tool(name, arguments)
        data = result.structured_content
        self.assertIsInstance(data, dict, result)
        self.assertEqual(result.is_error, error is not None, result)
        self.assertEqual(data["ok"], error is None, result)
        if error:
            self.assertEqual(data["error"], error, data)
        encoded = result.content[0].text.encode("utf-8")
        self.assertLessEqual(len(encoded), 48 * 1024)
        self.assertEqual(json.loads(encoded), data)
        self.bytes.append((name, len(encoded)))
        return data

    async def test_real_tools_schema_and_end_to_end(self):
        async with Client(self.params, mode="legacy", raise_exceptions=False) as client:
            listed = await client.list_tools()
            by_name = {tool.name: tool for tool in listed.tools}
            self.assertEqual(set(by_name), TOOLS)
            self.assertTrue(all(tool.input_schema["additionalProperties"] is False for tool in listed.tools))
            operations = by_name["graph_edit"].input_schema["properties"]["changes"]["items"]["discriminator"]
            self.assertEqual(len(operations["mapping"]), 10)
            schema_bytes = len(listed.model_dump_json(by_alias=True, exclude_none=True).encode("utf-8"))
            empty = await self.call(client, "graph_project", {"workspace_path": str(self.root / "src")})
            self.assertEqual((empty["name"], empty["modules"], empty["revision"]), ("游戏", [], 0))
            self.assertTrue(by_name["work_monitor"].annotations.read_only_hint)
            work = await self.call(client, "work_monitor", {"project_id": "demo"})
            self.assertFalse(work["configured"])
            work_file = self.root / "ai/plan/other-work/task-0484-demo.md"
            work_file.parent.mkdir(parents=True)
            work_file.write_text("# 读任务\n状态：待验收\n", encoding="utf-8")
            task = await self.call(client, "work_monitor", {"project_id": "demo", "view": "task", "id": "task-0484"})
            self.assertEqual(task["item"]["state"], "待验收")
            self.assertIn("读任务", task["body"])
            await self.call(client, "work_monitor", {"project_id": "demo", "revision": 0}, "invalid_input")
            attention = await self.call(client, "graph_health", {"project_id": "demo", "check": "attention"})
            self.assertEqual((attention["level"], attention["results"]), ("quiet", []))
            await self.call(client, "graph_inspect", {"project_id": "demo", "node_id": "old"}, "invalid_input")
            await self.call(client, "graph_search", {"project_id": "demo", "query": "保存", "target": "terms"}, "invalid_input")
            written = await self.call(client, "graph_edit", self.fixture)
            self.assertEqual(written["revision"], 1)
            hit = await self.call(client, "graph_search", {"project_id": "demo", "query": "保存", "limit": 1})
            self.assertEqual(hit["ambiguous_terms"][0]["count"], 2)
            await self.call(client, "graph_search", {"project_id": "demo", "query": "保存", "offset": hit["next_offset"]})
            card = await self.call(client, "graph_inspect", {"project_id": "demo", "name": "Payment Editor"})
            self.assertEqual(len(card["depends_on"]), 2)
            file = await self.call(client, "graph_read", {"project_id": "demo", "path": "src/ui/large-controller.ts",
                                                            "symbol": "openPaymentEditor"})
            self.assertEqual(file["matched_line"], 3500)
            await self.call(client, "graph_read", {"project_id": "demo", "path": "../outside.txt"}, "path_outside")
            foreign = await self.call(client, "graph_search", {"project_id": "other", "query": "保存"})
            self.assertEqual(foreign["results"], [])
            review = await self.call(client, "graph_edit", {
                "project_id": "demo", "revision": 1, "changes": [{"op": "review", "name": "PaymentOptionDef"}],
            })
            self.assertEqual(review["revision"], 2)
            health = await self.call(client, "graph_health", {
                "project_id": "demo", "check": "changed", "path": "src/contracts/world.ts",
            })
            self.assertIn("unchanged", [row["status"] for row in health["results"]])
        async with Client(self.params, mode="legacy", raise_exceptions=False) as restarted:
            current = await self.call(restarted, "graph_project", {"project_id": "demo"})
            self.assertEqual(current["revision"], 2)
            self.assertEqual(len(current["modules"]), 4)
        print(f"CodeGraph tools/list: {schema_bytes} UTF-8 bytes. Calls: {self.bytes}")

    async def test_two_stdio_clients_share_revision(self):
        async with Client(self.params, mode="legacy", raise_exceptions=False) as first, Client(
            self.params, mode="legacy", raise_exceptions=False
        ) as second:
            await self.call(first, "graph_project", {"project_id": "demo"})
            await self.call(second, "graph_project", {"project_id": "demo"})
            await self.call(first, "graph_edit", self.fixture)
            conflict = await self.call(second, "graph_edit", self.fixture, "revision_conflict")
            self.assertFalse(conflict["committed"])
            self.assertEqual(conflict["revision"], 1)

    async def test_fixture_paging_moves_and_relocation_over_stdio(self):
        async with Client(self.params, mode="legacy", raise_exceptions=False) as client:
            preview = await self.call(client, "graph_edit", {**self.fixture, "preview": True})
            self.assertFalse(preview["committed"])
            self.assertEqual((await self.call(client, "graph_project", {"project_id": "demo"}))["modules"], [])
            await self.call(client, "graph_edit", self.fixture)

            async def call(tool, error=None, **arguments):
                return await self.call(client, tool, {"project_id": "demo", **arguments}, error)

            payments = await call("graph_search", query=["支付", "保存"], match="names", limit=1)
            self.assertEqual([term["count"] for term in payments["ambiguous_terms"]], [3, 2])
            scoped = await call("graph_search", query="保存", match="names", under="Authoring")
            self.assertEqual([row["name"] for row in scoped["results"]], ["Definition Editing"])
            self.assertTrue((await call("graph_search", query="commitCopy"))["results"])
            self.assertFalse((await call("graph_search", query="commitCopy", match="names"))["results"])
            children = await call("graph_inspect", name="Working Copy", view="children")
            self.assertEqual(len(children["children"]), 2)
            controller = "src/ui/large-controller.ts"
            hits = await call("graph_read", path=controller, symbol="updateView")
            self.assertEqual(hits["match_count"], 2)
            await call("graph_read", "symbol_not_found", path=controller, symbol="No such word!")

            invalid = await call("graph_edit", "name_conflict", revision=1, changes=[
                {"op": "update", "name": "Content", "summary": "Must roll back."},
                {"op": "create", "type": "Module", "name": "ｃｏｎｔｅｎｔ", "summary": "Duplicate"},
            ])
            self.assertEqual(invalid["operation"], 1)
            original = await call("graph_inspect", name="Definition Editing")
            result = await call("graph_edit", revision=1, changes=[
                {"op": "rename", "name": "Definition Editing", "new_name": "Author Definition Editing"},
                {"op": "move", "name": "Working Copy", "parent": "Content"},
            ])
            self.assertEqual(result["revision"], 2)
            renamed = await call("graph_inspect", name="Author Definition Editing")
            self.assertEqual(renamed["files"], original["files"])
            self.assertEqual(renamed["aliases"], original["aliases"])
            self.assertEqual(renamed["ancestors"], ["Content", "Working Copy"])
            await call("graph_edit", "contains_cycle", revision=2, changes=[
                {"op": "move", "name": "Content", "parent": "Working Copy"},
            ])

            owners = await call("graph_health", check="changed", path=controller)
            owner = owners["results"][0]["name"]
            reviewed = await call("graph_edit", revision=2, changes=[{"op": "review", "name": owner}])
            self.assertEqual(reviewed["revision"], 3)
            relocated = "src/ui/relocated-controller.ts"
            (self.root / controller).rename(self.root / relocated)
            lost = await call("graph_health", check="changed", path=controller)
            self.assertEqual(lost["results"][0]["status"], "missing")
            await call("graph_edit", revision=3, changes=[
                {"op": "unmap", "name": owner, "path": controller},
                {"op": "map", "name": owner, "path": relocated, "roles": ["implementation"]},
            ])
            fresh_path = await call("graph_health", check="changed", path=relocated)
            self.assertEqual(fresh_path["results"][0]["status"], "unreviewed")
            await call("graph_edit", "non_leaf", revision=4, changes=[{"op": "delete", "name": "Working Copy"}])
            deletion = await call("graph_edit", preview=True, changes=[
                {"op": "delete", "name": "Working Copy", "recursive": True},
            ])
            self.assertEqual(len(deletion["preview"][0]["nodes"]), 3)
            self.assertTrue((self.root / relocated).exists())


    async def test_search_observation_text_and_reverse_mapping_over_stdio(self):
        async with Client(self.params, mode="legacy", raise_exceptions=False) as client:
            await self.call(client, "graph_edit", self.fixture)
            args = {"project_id": "demo", "query": ["Payment Editor", "支付", "commitCopy"], "view": "observation"}
            response = await client.call_tool("graph_search", args)
            self.assertFalse(response.is_error)
            self.assertIsNone(response.structured_content)
            self.assertEqual(len(response.content), 1)
            body = response.content[0].text
            self.assertIn("→ Payment Editor", body)
            self.assertIn("精确歧义 3", body)
            self.assertIn("working-copy.ts", body)
            self.assertLessEqual(len(body.encode("utf-8")), 48 * 1024)
            weak = next(json.loads(line.split("graph_search ", 1)[1]) for line in body.splitlines()
                        if line.startswith("补查") and '"query": "支付"' in line)
            self.assertEqual(weak["hits"], "weak")
            self.assertEqual((await self.call(client, "graph_search", weak))["total"], 2)
            first = await self.call(client, "graph_inspect", {"project_id": "demo", "view": "files",
                                                              "path": "src/contracts/world.ts", "limit": 1})
            self.assertEqual(first["mappings"][0]["name"], "PaymentOptionDef")
            self.assertEqual(first["next_offset"], 1)
            self.assertNotIn("lines", first)
