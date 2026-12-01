from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from mcp import Client

from project_preview.terminology import search_terms
from verification.progressive_fixture import PROJECT_ID, create_progressive_fixture


class TerminologyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.fixture = create_progressive_fixture(Path(directory.name))
        meta = self.fixture.root / ".galhcg"
        meta.mkdir(exist_ok=True)
        (meta / "project.toml").write_text(
            f'schema_version=1\nproject_id="{PROJECT_ID}"\nglossary=".galhcg/glossary.toml"\n',
            encoding="utf-8",
        )
        self.glossary = meta / "glossary.toml"
        self.glossary.write_text(
            '''schema_version = 1

[[terms]]
id = "refresh"
name = "刷新文件清单"
aliases = ["刷新", "修订"]
definition = "扫描目录并更新文件清单。"
node_ids = ["concept:cipher-engine", "concept:key-schedule", "concept:gone"]
confusable_with = ["verify"]

[[terms]]
id = "verify"
name = "重新核验依据"
aliases = ["核验", "修订"]
definition = "检查节点依据是否匹配当前文件版本。"
confusable_with = ["refresh"]
''', encoding="utf-8",
        )

    def test_shared_query_pagination_reverse_links_and_degraded_glossary(self) -> None:
        before = self.fixture.state_snapshot()
        index = self.fixture.index
        first = search_terms(index, PROJECT_ID, ["刷新", "依据", "cipher engine"], limit=1)
        self.assertTrue(first["ok"], first)
        self.assertEqual(first["total"], 3)
        entry = first["results"][0]
        self.assertEqual(entry["id"], "refresh")
        self.assertEqual(entry["confusable_with"][0]["id"], "verify")
        self.assertEqual([node["id"] for node in entry["nodes"] if not node.get("missing")],
                         ["concept:cipher-engine", "concept:key-schedule"])
        self.assertEqual(entry["nodes"][-1], {"id": "concept:gone", "missing": True})
        later = search_terms(index, PROJECT_ID, first["query"], offset=first["next_offset"])
        self.assertEqual([row["id"] for row in later["results"]], ["verify", "concept:cipher-engine"])
        projection = later["results"][-1]
        self.assertIn("cipher engine", projection["aliases"])
        self.assertEqual(projection["source"], {"node_id": "concept:cipher-engine"})
        reverse = search_terms(index, PROJECT_ID, node_id="concept:key-schedule")
        self.assertEqual([row["id"] for row in reverse["results"]], ["refresh"])
        self.assertTrue(search_terms(index, PROJECT_ID, "修订")["ambiguous"])
        self.glossary.write_text("invalid TOML", encoding="utf-8")
        fallback = search_terms(index, PROJECT_ID, "cipher engine")
        self.assertEqual(fallback["results"][0]["id"], "concept:cipher-engine")
        self.assertFalse(fallback["complete"])
        self.assertEqual(fallback["glossary_diagnostic"]["path"], ".galhcg/glossary.toml")
        self.assertEqual(self.fixture.state_snapshot(), before)

    async def test_mcp_terms_returns_explicit_candidates(self) -> None:
        before = self.fixture.state_snapshot()
        async with Client(self.fixture.stdio_params(profile="simple"), mode="legacy") as client:
            reply = await client.call_tool("graph_search", {
                "project_id": PROJECT_ID, "target": "terms", "query": ["刷新", "依据"],
            })
            self.assertFalse(reply.is_error)
            response = json.loads(reply.content[0].text)
            self.assertEqual(response["selection"], "candidates_only")
            self.assertEqual({row["id"] for row in response["results"]}, {"refresh", "verify"})
            self.assertTrue(response["read_only"])
            self.assertTrue(response["complete"])
            self.assertEqual(response["results"][0]["matches"][0]["kind"], "exact")
        self.assertEqual(self.fixture.state_snapshot(), before)
