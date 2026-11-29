from __future__ import annotations

import json
import os
import sqlite3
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


def _table_counts(database: Path, project_id: str) -> dict[str, int | str]:
    connection = sqlite3.connect(database)
    try:
        result: dict[str, int | str] = {
            "map_revision": connection.execute(
                "SELECT map_revision FROM projects WHERE project_id=?", (project_id,)
            ).fetchone()[0]
        }
        for table in (
            "map_nodes", "map_edges", "files", "refresh_runs", "node_evidence", "edge_evidence",
            "node_freshness", "edge_freshness",
        ):
            result[table] = connection.execute(
                f"SELECT COUNT(*) FROM {table} WHERE project_id=?", (project_id,)
            ).fetchone()[0]
        return result
    finally:
        connection.close()


class MaintenanceToolsStdioTests(unittest.IsolatedAsyncioTestCase):
    async def test_schema_project_selection_unicode_pages_and_read_only_calls(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            root = base / "项目" / "样例"
            (root / "旧" / "文档").mkdir(parents=True)
            (root / "证据").mkdir(parents=True)
            (root / "旧" / "文档" / "说明.md").write_text("说明\n", encoding="utf-8")
            (root / "旧" / "文档" / "附录.md").write_text("附录\n", encoding="utf-8")
            (root / "证据" / "一.md").write_text("evidence one\n", encoding="utf-8")
            (root / "证据" / "二.md").write_text("evidence two\n", encoding="utf-8")
            data_dir = base / "service-data"
            params = StdioServerParameters(
                command=str(Path(__import__("sys").executable).resolve()),
                args=["-m", "project_preview", "--root", str(root.resolve()), "--data-dir", str(data_dir.resolve())],
                cwd=base,
                env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")},
            )
            async with Client(params, mode="legacy", raise_exceptions=False) as client:
                tools = await client.list_tools()
                audit_tool = next(tool for tool in tools.tools if tool.name == "audit_map_quality")
                migration_tool = next(tool for tool in tools.tools if tool.name == "plan_path_migration")
                disk_audit_tool = next(tool for tool in tools.tools if tool.name == "audit_manifest_disk")
                audit_schema = audit_tool.input_schema["properties"]
                migration_schema = migration_tool.input_schema["properties"]
                self.assertEqual(_schema_bound(audit_schema["limit"], "maximum"), 10)
                self.assertEqual(_schema_bound(audit_schema["evidence_limit"], "maximum"), 20)
                self.assertEqual(_schema_bound(audit_schema["cursor"], "maxLength"), 8_192)
                self.assertEqual(_schema_bound(audit_schema["evidence_cursor"], "maxLength"), 8_192)
                self.assertEqual(_schema_bound(migration_schema["moves"], "maxItems"), 16)
                self.assertEqual(_schema_bound(migration_schema["limit"], "maximum"), 20)
                self.assertEqual(_schema_bound(migration_schema["evidence_limit"], "maximum"), 10)
                disk_audit_schema = disk_audit_tool.input_schema["properties"]
                self.assertEqual(_schema_bound(disk_audit_schema["limit"], "maximum"), 50)
                self.assertEqual(_schema_bound(disk_audit_schema["owner_limit"], "maximum"), 20)
                self.assertEqual(_schema_bound(disk_audit_schema["cursor"], "maxLength"), 8_192)

                missing_audit = _data(await client.call_tool("audit_map_quality", {"include_metadata": ['query'], "target_path": "旧/文档/说明.md"}))
                missing_plan = _data(await client.call_tool("plan_path_migration", {
                    "moves": [{"old_path": "旧", "new_path": "新", "kind": "directory"}],
                }))
                for missing in (missing_audit, missing_plan):
                    self.assertEqual(missing["error"], "project_id_required")
                    self.assertFalse(missing["request_executed"])
                unknown = _data(await client.call_tool("audit_map_quality", {"include_metadata": ['query'], 
                    "project_id": "not-registered", "target_path": "旧/文档/说明.md",
                }))
                self.assertEqual(unknown["error"], "unknown_project")
                self.assertFalse(unknown["request_executed"])

                refreshed = _data(await client.call_tool("refresh", {"project_id": "default"}))
                self.assertTrue(refreshed["ok"], refreshed)
                manifest = _data(await client.call_tool("list_files", {"project_id": "default"}))
                target = next(item["node_id"] for item in manifest["entries"] if item["path"] == "旧/文档/说明.md")
                token_a = _data(await client.call_tool("preview", {"project_id": "default", "path": "证据/一.md"}))
                token_b = _data(await client.call_tool("preview", {"project_id": "default", "path": "证据/二.md"}))
                update = _data(await client.call_tool("update_map", {
                    "project_id": "default",
                    "upsert_nodes": [
                        {"id": "concept:mcp-a", "type": "Concept", "name": "审计 A", "summary": "", "state": "tentative",
                         "lifecycle": "historical", "evidence": [
                             {"path": "证据/一.md", "version_token": token_a["version_token"]},
                             {"path": "证据/二.md", "version_token": token_b["version_token"]},
                         ]},
                        {"id": "concept:mcp-b", "type": "Concept", "name": "审计 B", "summary": "", "state": "tentative",
                         "lifecycle": "proposed", "evidence": []},
                    ],
                    "upsert_edges": [
                        {"source_id": "concept:mcp-a", "relation": "maps_to", "target_id": target,
                         "roles": ["documentation"], "evidence": [
                             {"path": "证据/一.md", "version_token": token_a["version_token"]},
                             {"path": "证据/二.md", "version_token": token_b["version_token"]},
                         ]},
                        {"source_id": "concept:mcp-b", "relation": "maps_to", "target_id": target},
                    ],
                }))
                self.assertTrue(update["ok"], update)

                configured = _data(await client.call_tool("initialize_project", {
                    "workspace_path": str(root.resolve()), "name": "MCP disk audit fixture", "dry_run": False,
                    "scope_presets": {"docs": {"directory": "旧", "include": ["**/*.md"]}},
                }))
                self.assertTrue(configured["ok"], configured)
                (root / "旧" / "文档" / "说明.md").unlink()
                (root / "旧" / "文档" / "附录.md").unlink()

                before = _table_counts(data_dir / "project-preview.sqlite3", "default")
                disk_audit = _data(await client.call_tool("audit_manifest_disk", {"include_metadata": ['query'], 
                    "project_id": "default", "scope_name": "docs", "limit": 1, "owner_limit": 1,
                }))
                self.assertTrue(disk_audit["ok"], disk_audit)
                self.assertEqual(disk_audit["effective_query"]["scope_name"], "docs")
                self.assertEqual(disk_audit["effective_query"]["directory"], "旧")
                self.assertEqual(disk_audit["differences"][0]["path"], "旧/文档/说明.md")
                self.assertTrue(disk_audit["differences"][0]["owners_next_cursor"])
                owner_page = _data(await client.call_tool("audit_manifest_disk", {"include_metadata": ['query'], 
                    "project_id": "default", "cursor": disk_audit["differences"][0]["owners_next_cursor"],
                }))
                self.assertTrue(owner_page["ok"], owner_page)
                self.assertEqual(owner_page["page_kind"], "owners")
                self.assertEqual(owner_page["entry"]["path"], "旧/文档/说明.md")
                self.assertTrue(owner_page["owners_page"]["complete"])
                disk_file_page = _data(await client.call_tool("audit_manifest_disk", {"include_metadata": ['query'], 
                    "project_id": "default", "cursor": disk_audit["file_page"]["next_cursor"],
                }))
                self.assertTrue(disk_file_page["ok"], disk_file_page)
                self.assertEqual(disk_file_page["effective_query"]["scope_name"], "docs")
                self.assertEqual(disk_file_page["differences"][0]["path"], "旧/文档/附录.md")
                self.assertFalse(disk_file_page["file_page"]["next_cursor"])
                self.assertFalse(disk_file_page["refresh_performed"])

                audit = _data(await client.call_tool("audit_map_quality", {"include_metadata": ['query'], 
                    "project_id": "default", "target_path": "旧/文档/说明.md", "limit": 1,
                }))
                self.assertTrue(audit["ok"], audit)
                self.assertEqual(audit["effective_query"]["target_path"], "旧/文档/说明.md")
                self.assertFalse(audit["freshness_checked_this_call"])
                self.assertTrue(audit["next_cursor"])
                first_entry = audit["entries"][0]
                self.assertEqual(first_entry["concept"]["node_id"], "concept:mcp-a")
                self.assertTrue(first_entry["concept"]["evidence"]["next_cursor"])
                concept_paths = {row["path"] for row in first_entry["concept"]["evidence"]["paths"]}
                evidence_page = _data(await client.call_tool("audit_map_quality", {"include_metadata": ['query'], 
                    "project_id": "default", "evidence_cursor": first_entry["concept"]["evidence"]["next_cursor"],
                }))
                self.assertTrue(evidence_page["ok"], evidence_page)
                concept_paths.update(row["path"] for row in evidence_page["evidence"])
                self.assertEqual(concept_paths, {"证据/一.md", "证据/二.md"})

                candidate_page = _data(await client.call_tool("audit_map_quality", {"include_metadata": ['query'], 
                    "project_id": "default", "cursor": audit["next_cursor"],
                }))
                self.assertTrue(candidate_page["ok"], candidate_page)
                self.assertEqual(candidate_page["entries"][0]["concept"]["node_id"], "concept:mcp-b")

                migration = _data(await client.call_tool("plan_path_migration", {
                    "project_id": "default", "moves": [{"old_path": "旧", "new_path": "新", "kind": "directory"}],
                    "limit": 1,
                }))
                self.assertTrue(migration["ok"], migration)
                self.assertTrue(migration["plan_only"])
                self.assertFalse(migration["execution_performed"])
                self.assertTrue(migration["next_cursor"])
                while migration["next_cursor"]:
                    migration = _data(await client.call_tool("plan_path_migration", {
                        "project_id": "default", "moves": [{"old_path": "旧", "new_path": "新", "kind": "directory"}],
                        "cursor": migration["next_cursor"], "limit": 1,
                    }))
                    self.assertTrue(migration["ok"], migration)
                self.assertTrue(migration["complete"])
                self.assertEqual(_table_counts(data_dir / "project-preview.sqlite3", "default"), before)


if __name__ == "__main__":
    unittest.main()
