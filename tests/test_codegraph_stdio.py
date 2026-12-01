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
TOOLS = {"graph_project", "graph_search", "graph_inspect", "graph_read", "graph_edit", "graph_health"}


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
