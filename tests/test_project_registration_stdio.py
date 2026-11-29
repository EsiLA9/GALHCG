from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from mcp import Client, StdioServerParameters

from project_preview.filesystem import ProjectFiles
from project_preview.server import make_server
from project_preview.store import IndexStore


def _tool_data(result: object) -> dict[str, object]:
    structured = getattr(result, "structured_content", None)
    if isinstance(structured, dict):
        return structured
    for item in getattr(result, "content", []):
        if getattr(item, "type", None) == "text":
            value = json.loads(item.text)
            if isinstance(value, dict):
                return value
    raise AssertionError("MCP 工具没有返回可解析的数据。")


def _stdio_params(data_dir: Path, allowed_root: Path, *, project: tuple[str, Path] | None = None):
    args = ["-m", "project_preview"]
    if project is None:
        args.append("--registry-only")
    else:
        project_id, root = project
        args.extend(["--project", f"{project_id}={root.resolve()}"])
    args.extend([
        "--data-dir", str(data_dir.resolve()),
        "--allow-root", str(allowed_root.resolve()),
    ])
    return StdioServerParameters(
        command=str(Path(__import__("sys").executable).resolve()),
        args=args,
        cwd=str(allowed_root.parent),
        env={
            **os.environ,
            "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
        },
    )


class ProjectRegistrationStdioTests(unittest.IsolatedAsyncioTestCase):
    async def test_single_projectfiles_uses_registered_id_without_default_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            root = base / "actual-project"
            outside = base / "unregistered-project"
            root.mkdir()
            outside.mkdir()
            store = IndexStore(base / "service-data")
            store.register_project("stable-project", root, name="Actual project")

            server = make_server(ProjectFiles(root), store)
            response = _tool_data(await server.call_tool(
                "resolve_project", {"workspace_path": str(root.resolve())}
            ))
            self.assertEqual(response["project_id"], "stable-project")
            self.assertNotEqual(response["project_id"], "default")
            with self.assertRaisesRegex(ValueError, "不会自动使用或创建 default"):
                make_server(ProjectFiles(outside), store)

    async def test_initialize_refresh_map_and_cross_process_registry_sync(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            allowed = base / "workspaces"
            alpha = allowed / "alpha"
            beta = allowed / "beta"
            outside = base / "outside"
            (alpha / "src").mkdir(parents=True)
            (beta / "src").mkdir(parents=True)
            outside.mkdir()
            alpha_file = alpha / "src" / "main.py"
            beta_file = beta / "src" / "main.py"
            alpha_file.write_text("ALPHA_PRIVATE = True\n", encoding="utf-8")
            beta_file.write_text("BETA_PRIVATE = True\n", encoding="utf-8")
            data_dir = base / "service-data"
            params_a = _stdio_params(data_dir, allowed, project=("alpha", alpha))
            params_b = _stdio_params(data_dir, allowed)

            async with Client(params_a, mode="legacy", raise_exceptions=True) as client_a:
                before_init = _tool_data(await client_a.call_tool(
                    "resolve_project", {"workspace_path": str(beta.resolve())}
                ))
                self.assertEqual(before_init["error"], "workspace_not_configured")
                self.assertFalse(before_init["request_executed"])

                dry_run = _tool_data(await client_a.call_tool(
                    "initialize_project", {"workspace_path": str(beta.resolve()), "name": "Beta project"}
                ))
                self.assertTrue(dry_run["ok"], dry_run)
                self.assertTrue(dry_run["dry_run"])
                self.assertTrue(dry_run["would_create"])
                self.assertTrue(str(dry_run["project_id"]).startswith("path-"))
                dry_status = _tool_data(await client_a.call_tool("status", {}))
                self.assertEqual(dry_status["total"], 1)
                self.assertEqual([item["project_id"] for item in dry_status["projects"]], ["alpha"])
                denied = _tool_data(await client_a.call_tool(
                    "initialize_project",
                    {"workspace_path": str(outside.resolve()), "name": "Outside project"},
                ))
                self.assertFalse(denied["ok"], denied)
                self.assertEqual(denied["error"], "outside_allowed_roots")

                async with Client(params_b, mode="legacy", raise_exceptions=True) as client_b:
                    created = _tool_data(await client_a.call_tool(
                        "initialize_project",
                        {"workspace_path": str(beta.resolve()), "name": "Beta project", "dry_run": False},
                    ))
                    self.assertTrue(created["ok"], created)
                    self.assertTrue(created["created"])
                    self.assertFalse(created["dry_run"])
                    beta_id = str(created["project_id"])
                    self.assertEqual(created["display_name"], "Beta project")

                    # A separately running server discovers the new registration on its next tool call.
                    resolved_b = _tool_data(await client_b.call_tool(
                        "resolve_project", {"workspace_path": str(beta.resolve())}
                    ))
                    self.assertTrue(resolved_b["ok"], resolved_b)
                    self.assertEqual(resolved_b["project_id"], beta_id)
                    self.assertEqual(Path(resolved_b["root_path"]), beta.resolve())

                    empty_status = _tool_data(await client_b.call_tool(
                        "status", {"project_id": beta_id}
                    ))
                    self.assertEqual(empty_status["projects"][0]["discovered_file_count"], 0)
                    self.assertFalse(_tool_data(await client_b.call_tool(
                        "overview", {"project_id": beta_id}
                    ))["truncated"])

                    repeated = _tool_data(await client_b.call_tool(
                        "initialize_project",
                        {"workspace_path": str(beta.resolve()), "name": "A different name", "dry_run": False},
                    ))
                    self.assertTrue(repeated["ok"], repeated)
                    self.assertFalse(repeated["created"])
                    self.assertEqual(repeated["project_id"], beta_id)
                    self.assertEqual(repeated["display_name"], "Beta project")

                    refreshed = _tool_data(await client_b.call_tool(
                        "refresh", {"project_id": beta_id}
                    ))
                    self.assertTrue(refreshed["ok"], refreshed)
                    preview = _tool_data(await client_b.call_tool(
                        "preview", {"project_id": beta_id, "path": "src/main.py"}
                    ))
                    self.assertEqual(preview["version_token_status"], "available")
                    resolved_file = _tool_data(await client_b.call_tool(
                        "resolve_paths", {"project_id": beta_id, "paths": ["src/main.py"]}
                    ))
                    file_id = resolved_file["results"][0]["node_id"]
                    map_payload = {
                        "project_id": beta_id,
                        "upsert_nodes": [{
                            "id": "concept:beta-entry",
                            "type": "Concept",
                            "name": "Beta-only entry",
                            "summary": "A concept registered only in beta.",
                            "state": "confirmed",
                            "evidence": [{"path": "src/main.py", "version_token": preview["version_token"]}],
                        }],
                        "upsert_edges": [{
                            "source_id": "concept:beta-entry",
                            "relation": "maps_to",
                            "target_id": file_id,
                            "roles": ["implementation"],
                            "evidence": [{"path": "src/main.py", "version_token": preview["version_token"]}],
                        }],
                    }
                    map_dry_run = _tool_data(await client_b.call_tool(
                        "update_map", {**map_payload, "dry_run": True}
                    ))
                    self.assertTrue(map_dry_run["valid"], map_dry_run)
                    self.assertEqual(_tool_data(await client_b.call_tool(
                        "search", {
                            "project_id": beta_id, "mode": "map", "query": "Beta-only entry",
                            "node_types": ["Concept"],
                        }
                    ))["total"], 0)
                    committed = _tool_data(await client_b.call_tool("update_map", map_payload))
                    self.assertTrue(committed["ok"], committed)
                    beta_search = _tool_data(await client_b.call_tool(
                        "search", {
                            "project_id": beta_id, "mode": "map", "query": "Beta-only entry",
                            "node_types": ["Concept"],
                        }
                    ))
                    self.assertEqual(beta_search["results"][0]["id"], "concept:beta-entry")
                    alpha_search = _tool_data(await client_b.call_tool(
                        "search", {
                            "project_id": "alpha", "mode": "map", "query": "Beta-only entry",
                            "node_types": ["Concept"],
                        }
                    ))
                    self.assertEqual(alpha_search["total"], 0)
                    traversal = _tool_data(await client_b.call_tool(
                        "traverse", {"include_metadata": ['stats'], 
                            "project_id": beta_id,
                            "start_node_id": "concept:beta-entry",
                            "relations": ["maps_to"],
                            "direction": "outgoing",
                            "max_depth": 1,
                        }
                    ))
                    self.assertEqual(traversal["total_nodes"], 2)
                    self.assertEqual(traversal["edges"][0]["target_id"], file_id)
                    alpha_resolved = _tool_data(await client_a.call_tool(
                        "resolve_project", {"workspace_path": str(alpha.resolve())}
                    ))
                    self.assertEqual(alpha_resolved["project_id"], "alpha")

            # A fresh process loads the same registry and semantic graph from disk.
            async with Client(params_b, mode="legacy", raise_exceptions=True) as restarted:
                resolved_after_restart = _tool_data(await restarted.call_tool(
                    "resolve_project", {"workspace_path": str(beta.resolve())}
                ))
                self.assertEqual(resolved_after_restart["project_id"], beta_id)
                persisted_search = _tool_data(await restarted.call_tool(
                    "search", {
                        "project_id": beta_id, "mode": "map", "query": "Beta-only entry",
                        "node_types": ["Concept"],
                    }
                ))
                self.assertEqual(persisted_search["total"], 1)
                status = _tool_data(await restarted.call_tool("status", {}))
                self.assertEqual(
                    {item["project_id"] for item in status["projects"]}, {"alpha", beta_id}
                )


if __name__ == "__main__":
    unittest.main()
