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


def _schema_bound(schema: object, key: str) -> object:
    if isinstance(schema, dict):
        if key in schema:
            return schema[key]
        for value in schema.values():
            found = _schema_bound(value, key)
            if found is not None:
                return found
    if isinstance(schema, list):
        for value in schema:
            found = _schema_bound(value, key)
            if found is not None:
                return found
    return None


class QueryContractsStdioTests(unittest.IsolatedAsyncioTestCase):
    async def test_mcp_traverse_minimal_cursor_resume_and_published_bounds(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "project"
            source = root / "src" / "main.py"
            source.parent.mkdir(parents=True)
            source.write_text("def entry(): return True\n", encoding="utf-8")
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
                traverse_tool = next(tool for tool in tools.tools if tool.name == "traverse")
                properties = traverse_tool.input_schema["properties"]
                self.assertEqual(_schema_bound(properties["max_depth"], "maximum"), 8)
                self.assertEqual(_schema_bound(properties["node_limit"], "maximum"), 50)
                self.assertEqual(_schema_bound(properties["edge_limit"], "maximum"), 100)
                review_tool = next(tool for tool in tools.tools if tool.name == "review_changes")
                self.assertIn("最大生效值 20", review_tool.description)
                self.assertIn("最大生效值 5", review_tool.description)
                context_tool = next(tool for tool in tools.tools if tool.name == "context")
                self.assertIn("最大生效值 20", context_tool.description)

                refreshed = _data(await client.call_tool("refresh", {"project_id": "default"}))
                self.assertTrue(refreshed["ok"], refreshed)
                manifest = _data(await client.call_tool("list_files", {"project_id": "default"}))
                file_id = next(item["node_id"] for item in manifest["entries"] if item["path"] == "src/main.py")
                node_ids = [f"concept:mcp-page-{number}" for number in range(7)]
                upsert_nodes = [
                    {
                        "id": node_id,
                        "type": "Concept",
                        "name": f"MCP page {number}",
                        "summary": "",
                        "aliases": [],
                        "state": "tentative",
                        "lifecycle": "implemented",
                        "evidence": [],
                    }
                    for number, node_id in enumerate(node_ids)
                ]
                upsert_edges = [
                    {
                        "source_id": node_ids[number],
                        "relation": "contains",
                        "target_id": node_ids[number + 1],
                    }
                    for number in range(6)
                ]
                upsert_edges.extend([
                    {
                        "source_id": node_id,
                        "relation": "maps_to",
                        "target_id": file_id,
                        "roles": ["implementation"],
                    }
                    for node_id in node_ids
                ])
                saved = _data(await client.call_tool("update_map", {
                    "project_id": "default",
                    "upsert_nodes": upsert_nodes,
                    "upsert_edges": upsert_edges,
                }))
                self.assertTrue(saved["ok"], saved)

                context = _data(await client.call_tool("context", {"include_metadata": ['query'], 
                    "project_id": "default", "node_id": node_ids[0],
                    "neighbor_limit": 100, "evidence_limit": 100,
                }))
                self.assertEqual(
                    context["parameter_feedback"]["requested"],
                    {"neighbor_limit": 100, "evidence_limit": 100},
                )
                self.assertEqual(
                    context["parameter_feedback"]["effective"],
                    {"neighbor_limit": 20, "evidence_limit": 20},
                )

                review = _data(await client.call_tool("review_changes", {"include_metadata": ['query'], 
                    "project_id": "default", "path": "src/main.py",
                    "limit": 30, "owner_limit": 20, "include_unchanged": True,
                }))
                self.assertEqual(review["parameter_feedback"]["requested"], {
                    "limit": 30, "owner_limit": 20,
                })
                self.assertEqual(review["parameter_feedback"]["effective"], {
                    "limit": 20, "owner_limit": 5,
                })
                self.assertTrue(review["next_cursor"], review)
                review_resumed = _data(await client.call_tool("review_changes", {"include_metadata": ['query'], 
                    "project_id": "default", "cursor": review["next_cursor"],
                }))
                self.assertEqual(review_resumed["parameter_feedback"]["request_sources"], {
                    "limit": "signed_cursor", "owner_limit": "signed_cursor",
                })

                first = _data(await client.call_tool("traverse", {"include_metadata": ['query', 'stats', 'guidance'], 
                    "project_id": "default",
                    "start_node_id": node_ids[0],
                    "target_node_id": node_ids[6],
                    "relations": ["contains"],
                    "direction": "both",
                    "max_depth": 6,
                    "node_types": ["Concept"],
                    "lifecycles": ["implemented"],
                    "node_limit": 1,
                    "edge_limit": 1,
                }))
                self.assertTrue(first["ok"], first)
                self.assertEqual(first["direction"], "both")
                self.assertEqual(first["max_depth"], 6)
                self.assertTrue(first["next_cursor"], first)
                self.assertEqual(first["read_guidance"]["continuation_arguments"], {
                    "project_id": "default", "start_node_id": node_ids[0],
                })

                pages = [first]
                while pages[-1]["next_cursor"]:
                    page = _data(await client.call_tool("traverse", {"include_metadata": ['query', 'stats', 'guidance'], 
                        "project_id": "default",
                        "start_node_id": node_ids[0],
                        "cursor": pages[-1]["next_cursor"],
                    }))
                    self.assertTrue(page["ok"], page)
                    self.assertEqual(page["direction"], "both")
                    self.assertEqual(page["max_depth"], 6)
                    self.assertEqual(page["lifecycles"], ["implemented"])
                    pages.append(page)
                all_nodes = [node for page in pages for node in page["nodes"]]
                all_edges = [edge for page in pages for edge in page["edges"]]
                self.assertTrue(pages[-1]["complete"], pages[-1])
                self.assertEqual(len({node["node_id"] for node in all_nodes}), first["total_nodes"])
                self.assertEqual(len({edge["edge_id"] for edge in all_edges}), first["total_edges"])

                too_large = await client.call_tool("traverse", {"include_metadata": ['query', 'stats', 'guidance'], 
                    "project_id": "default",
                    "start_node_id": node_ids[0],
                    "node_limit": 100,
                    "edge_limit": 150,
                })
                self.assertTrue(too_large.is_error)


if __name__ == "__main__":
    unittest.main()
