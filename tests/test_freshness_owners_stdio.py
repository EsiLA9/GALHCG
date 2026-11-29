from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from mcp import Client, StdioServerParameters


def _data(result: object) -> dict[str, object]:
    structured = getattr(result, "structured_content", None)
    if structured is not None:
        return structured
    for item in getattr(result, "content", []):
        if getattr(item, "type", None) == "text":
            value = json.loads(item.text)
            if isinstance(value, dict):
                return value
    raise AssertionError("MCP 工具没有返回可解析的数据。")


class FreshnessOwnersStdioTests(unittest.IsolatedAsyncioTestCase):
    async def test_owner_navigation_is_registered_read_only_and_cursor_paged(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "project"
            source = root / "src" / "main.py"
            source.parent.mkdir(parents=True)
            source.write_text("def main(): return True\n", encoding="utf-8")
            params = StdioServerParameters(
                command=str(Path(__import__("sys").executable).resolve()),
                args=[
                    "-m", "project_preview", "--root", str(root.resolve()),
                    "--data-dir", str((Path(temporary) / "service-data").resolve()),
                ],
                cwd=temporary,
                env={
                    **os.environ,
                    "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
                },
            )
            async with Client(params, mode="legacy", raise_exceptions=False) as client:
                tools = await client.list_tools()
                owner_tool = next(tool for tool in tools.tools if tool.name == "list_freshness_owners")
                self.assertIn("不读取源码、不哈希、不写freshness", owner_tool.description)
                refresh = _data(await client.call_tool("refresh", {"project_id": "default"}))
                self.assertTrue(refresh["ok"], refresh)
                nodes = [
                    {
                        "id": f"concept:owner-{suffix}",
                        "type": "Concept",
                        "name": f"Owner {suffix}",
                        "summary": "",
                        "aliases": [],
                        "state": "tentative",
                        "lifecycle": "implemented",
                        "evidence": [],
                    }
                    for suffix in ("a", "b")
                ]
                saved = _data(await client.call_tool("update_map", {
                    "project_id": "default",
                    "upsert_nodes": nodes,
                    "upsert_edges": [{
                        "source_id": "concept:owner-a",
                        "relation": "related_to",
                        "target_id": "concept:owner-b",
                    }],
                }))
                self.assertTrue(saved["ok"], saved)

                first = _data(await client.call_tool("list_freshness_owners", {"include_metadata": ['guidance'], 
                    "project_id": "default", "observation_status": "unchecked", "limit": 1,
                }))
                self.assertEqual(first["total_owners"], 3)
                self.assertTrue(first["next_cursor"], first)
                self.assertEqual(first["read_guidance"]["continuation_arguments"], {
                    "project_id": "default",
                })
                pages = [first]
                while pages[-1]["next_cursor"]:
                    page = _data(await client.call_tool("list_freshness_owners", {"include_metadata": ['guidance'], 
                        "project_id": "default", "cursor": pages[-1]["next_cursor"],
                    }))
                    self.assertTrue(page["ok"], page)
                    pages.append(page)
                owners = [entry for page in pages for entry in page["entries"]]
                self.assertEqual(len({entry["owner_id"] for entry in owners}), 3)
                self.assertTrue(pages[-1]["complete"], pages[-1])
                self.assertTrue(all(entry["observation_state"] == "no_evidence" for entry in owners))
                self.assertTrue(all(entry["complete"] is False for entry in owners))
                self.assertTrue(all(page["freshness_checked_this_call"] is False for page in pages))

                checked = _data(await client.call_tool("verify_freshness", {
                    "project_id": "default", "owner_type": "node", "owner_id": "concept:owner-a",
                }))
                self.assertEqual(checked["freshness"]["status"], "unknown")
                self.assertEqual(checked["freshness"]["reason"], "no_evidence")
                unknown = _data(await client.call_tool("list_freshness_owners", {"include_metadata": ['guidance'], 
                    "project_id": "default", "observation_status": "unknown",
                }))
                self.assertEqual(len(unknown["entries"]), 1)
                self.assertEqual(unknown["entries"][0]["owner_id"], "concept:owner-a")
                self.assertEqual(unknown["entries"][0]["reason"], "no_evidence")


if __name__ == "__main__":
    unittest.main()
