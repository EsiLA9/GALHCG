from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from project_preview.filesystem import ProjectFiles
from project_preview.index import ProjectIndex
from project_preview.map_ids import project_node_id
from project_preview.server import make_server
from project_preview.store import IndexStore


MAX_TOOL_OUTPUT_BYTES = 48_000
TOKEN = "v1." + ("A" * 43)


class IdentityWorkflowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.base = Path(self.temporary.name)
        self.roots = {
            "default": self.base / "Project A",
            "beta": self.base / "Project B",
        }
        for root in self.roots.values():
            root.mkdir()
        self.store = IndexStore(self.base / "service-data")
        self.projects = {
            project_id: ProjectFiles(root)
            for project_id, root in self.roots.items()
        }
        for project_id, project in self.projects.items():
            self.store.register_project(project_id, project.root)
        self.index = ProjectIndex(self.projects, self.store)
        self.server = make_server(self.projects, self.store, self.index)

    async def asyncTearDown(self) -> None:
        self.temporary.cleanup()

    async def call(self, name: str, arguments: dict[str, object]) -> dict[str, object]:
        result = await self.server.call_tool(name, arguments)
        structured = getattr(result, "structured_content", None)
        if isinstance(structured, dict):
            return structured
        raise AssertionError(f"{name} did not return structured content: {result}")

    @staticmethod
    def output_size(response: dict[str, object]) -> int:
        return len(json.dumps(response, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))

    async def test_project_identity_requires_explicit_id_and_resolves_nested_workspace(self) -> None:
        (self.roots["default"] / "private.txt").write_text("only A", encoding="utf-8")
        nested = self.roots["beta"] / "agent" / "task"
        nested.mkdir(parents=True)
        (self.roots["beta"] / "private.txt").write_text("only B", encoding="utf-8")

        missing = await self.call("browse", {"include_metadata": ['identity'], })
        self.assertEqual(missing["error"], "project_id_required")
        self.assertFalse(missing["request_executed"])
        self.assertEqual(missing["selection_reason"], "project_id_not_supplied")
        self.assertEqual(missing["candidate_count"], 2)

        resolved = await self.call("resolve_project", {"include_metadata": ['identity'], "workspace_path": str(nested)})
        self.assertTrue(resolved["ok"], resolved)
        self.assertEqual(resolved["project_id"], "beta")
        self.assertEqual(Path(resolved["root_path"]), self.roots["beta"])
        self.assertEqual(Path(resolved["workspace_path"]), nested)
        self.assertFalse(resolved["selection_is_persistent"])

        beta_listing = await self.call("browse", {"include_metadata": ['identity'], "project_id": "beta"})
        self.assertTrue(beta_listing["ok"], beta_listing)
        self.assertEqual(beta_listing["project_selection"]["mode"], "explicit")
        self.assertIn({"path": "private.txt", "type": "file"}, beta_listing["entries"])
        default_listing = await self.call("browse", {"include_metadata": ['identity'], "project_id": "default"})
        self.assertIn({"path": "private.txt", "type": "file"}, default_listing["entries"])

        outside = self.base / "unregistered"
        outside.mkdir()
        unresolved = await self.call("resolve_project", {"include_metadata": ['identity'], "workspace_path": str(outside)})
        self.assertEqual(unresolved["error"], "workspace_not_configured")
        self.assertFalse(unresolved["request_executed"])
        unknown = await self.call("browse", {"include_metadata": ['identity'], "project_id": "not-configured"})
        self.assertEqual(unknown["error"], "unknown_project")
        self.assertFalse(unknown["request_executed"])

    async def test_refresh_migration_does_not_rebuild_semantic_mapping(self) -> None:
        old_path = self.roots["beta"] / "legacy"
        new_path = self.roots["beta"] / "current"
        old_path.mkdir()
        new_path.mkdir()
        old_file = old_path / "same-name.md"
        new_file = new_path / "same-name.md"
        old_file.write_text("old implementation detail", encoding="utf-8")
        self.assertTrue(self.index.refresh("beta")["ok"])

        old_preview = self.index.preview("beta", "legacy/same-name.md")
        old_node = self.index.resolve_paths("beta", ["legacy/same-name.md"])["results"][0]["node_id"]
        created = self.index.update_map(
            "beta",
            upsert_nodes=[{
                "id": "concept:legacy-mechanism",
                "type": "Concept",
                "name": "Legacy mechanism",
                "summary": "Historical implementation notes.",
                "state": "confirmed",
                "lifecycle": "historical",
                "evidence": [{"path": "legacy/same-name.md", "version_token": old_preview["version_token"]}],
            }],
            upsert_edges=[{
                "source_id": "concept:legacy-mechanism",
                "relation": "maps_to",
                "target_id": old_node,
                "roles": ["documentation"],
                "evidence": [{"path": "legacy/same-name.md", "version_token": old_preview["version_token"]}],
            }],
        )
        self.assertTrue(created["ok"], created)

        old_file.unlink()
        new_file.write_text("different proposal with the same basename", encoding="utf-8")
        old_refresh = await self.call("refresh", {"include_metadata": ['guidance'], "project_id": "beta", "directory": "legacy"})
        new_refresh = await self.call("refresh", {"include_metadata": ['guidance'], "project_id": "beta", "directory": "current"})
        self.assertTrue(old_refresh["ok"], old_refresh)
        self.assertTrue(new_refresh["ok"], new_refresh)
        guidance = new_refresh["migration_guidance"]
        self.assertFalse(guidance["semantic_rebuild_performed"])
        self.assertTrue(guidance["human_review_required"])
        self.assertTrue(any("同名" in item for item in guidance["issues_to_review"]))
        tool_names = {
            "refresh", "map_inventory", "review_changes", "search", "resolve_paths",
            "preview_many", "plan_map_updates", "update_map",
        }
        for step in guidance["suggested_steps"]:
            calls = list(step.get("tools", []))
            if step.get("tool"):
                calls.append(step["tool"])
            calls.extend(
                call["tool"] for call in step.get("argument_templates", [])
                if isinstance(call, dict) and call.get("tool")
            )
            self.assertTrue(calls, step)
            self.assertTrue(set(calls) <= tool_names, step)

        manifest = self.index.list_files("beta")["entries"]
        self.assertEqual([item["path"] for item in manifest], ["current/same-name.md"])
        self.assertEqual(
            self.index.search_file("beta", "current/same-name.md", "proposal")["results"][0]["path"],
            "current/same-name.md",
        )
        mapped = self.index.traverse(
            "beta", "concept:legacy-mechanism", relations=["maps_to"], direction="outgoing",
            max_depth=1, node_limit=50, edge_limit=100,
        )
        self.assertEqual(mapped["total_edges"], 0)
        new_node = self.index.resolve_paths("beta", ["current/same-name.md"])["results"][0]["node_id"]
        self.assertNotEqual(old_node, new_node)
        search = await self.call("search", {
            "project_id": "beta", "mode": "map", "query": "Legacy mechanism",
            "node_types": ["Concept"],
        })
        self.assertEqual(search["results"][0]["id"], "concept:legacy-mechanism")
        review = self.index.review_changes("beta", path="legacy/same-name.md", include_unchanged=True)
        self.assertTrue(review["ok"], review)
        self.assertTrue(any(entry["path"] == "legacy/same-name.md" for entry in review["entries"]))

        new_file.unlink()
        deleted = await self.call("refresh", {"include_metadata": ['guidance'], "project_id": "beta", "directory": "current"})
        self.assertTrue(deleted["ok"], deleted)
        self.assertEqual(self.index.list_files("beta")["total"], 0)

    async def test_plan_counts_evidence_per_owner_and_keeps_endpoint_dependencies(self) -> None:
        node_evidence = [{"path": f"src/ref-{index:02d}.md", "version_token": TOKEN} for index in range(28)]
        edge_evidence = [{"path": f"src/ref-{index:02d}.md", "version_token": TOKEN} for index in range(16)]
        nodes = [
            {
                "id": "concept:proposal",
                "type": "Concept",
                "name": "Proposal",
                "summary": "A proposed change.",
                "state": "confirmed",
                "lifecycle": "proposed",
                "evidence": node_evidence,
            },
            {
                "id": "concept:implementation",
                "type": "Concept",
                "name": "Implementation",
                "summary": "Current implementation.",
                "state": "tentative",
                "lifecycle": "implemented",
            },
        ]
        edges = [{
            "source_id": "concept:proposal",
            "relation": "proposes_for",
            "target_id": "concept:implementation",
            "evidence": edge_evidence,
        }]
        plan = await self.call("plan_map_updates", {
            "project_id": "beta", "upsert_nodes": nodes, "upsert_edges": edges,
        })
        self.assertTrue(plan["ok"], plan)
        self.assertTrue(plan["plan_complete"])
        self.assertFalse(plan["evidence_verified"])
        self.assertEqual(plan["evidence_references"], 44)
        self.assertEqual([batch["evidence_references"] for batch in plan["batches"]], [28, 16])
        self.assertEqual(plan["batches"][1]["depends_on_batches"], [0])
        self.assertEqual(
            [owner["references"] for batch in plan["batches"] for owner in batch["evidence_owners"]],
            [28, 16],
        )
        self.assertEqual(sum(owner["references"] for batch in plan["batches"] for owner in batch["evidence_owners"]), 44)
        self.assertLessEqual(self.output_size(plan), MAX_TOOL_OUTPUT_BYTES)

    async def test_preview_pages_and_stale_later_batch_keep_earlier_batch(self) -> None:
        source_dir = self.roots["beta"] / "src"
        source_dir.mkdir()
        requests: list[dict[str, str]] = []
        for index in range(33):
            path = source_dir / f"evidence-{index:02d}.md"
            path.write_text(f"evidence {index}", encoding="utf-8")
            requests.append({"path": f"src/evidence-{index:02d}.md"})
        self.assertTrue(self.index.refresh("beta")["ok"])

        token_by_path: dict[str, str] = {}
        page_offset = 0
        page_sizes: list[int] = []
        while True:
            page = self.index.preview_many("beta", requests, offset=page_offset)
            self.assertTrue(page["ok"], page)
            page_sizes.append(page["processed"])
            self.assertLessEqual(page["processed"], 8)
            for item in page["results"]:
                self.assertTrue(item["ok"], item)
                self.assertEqual(item["version_token_status"], "available")
                token_by_path[item["path"]] = item["version_token"]
            if page["next_offset"] is None:
                self.assertTrue(page["complete"])
                break
            self.assertFalse(page["truncated"])
            self.assertEqual(page["stop_reason"], "page_limit")
            page_offset = page["next_offset"]
        self.assertEqual(len(token_by_path), 33)
        self.assertEqual(page_sizes, [8, 8, 8, 8, 1])

        nodes = [
            {
                "id": "concept:first-batch",
                "type": "Concept",
                "name": "First batch",
                "summary": "The first atomically committed batch.",
                "state": "confirmed",
                "evidence": [
                    {"path": f"src/evidence-{index:02d}.md", "version_token": token_by_path[f"src/evidence-{index:02d}.md"]}
                    for index in range(32)
                ],
            },
            {
                "id": "concept:second-batch",
                "type": "Concept",
                "name": "Second batch",
                "summary": "This owner will become stale.",
                "state": "confirmed",
                "evidence": [{
                    "path": "src/evidence-32.md",
                    "version_token": token_by_path["src/evidence-32.md"],
                }],
            },
        ]
        plan = self.index.plan_map_updates("beta", upsert_nodes=nodes)
        self.assertTrue(plan["ok"], plan)
        self.assertEqual([item["node_indices"] for item in plan["batches"]], [[0], [1]])

        first_batch = {"upsert_nodes": [nodes[index] for index in plan["batches"][0]["node_indices"]]}
        first_preflight = self.index.update_map("beta", **first_batch, dry_run=True)
        self.assertTrue(first_preflight["valid"], first_preflight)
        self.assertTrue(first_preflight["errors_complete"])
        first_commit = self.index.update_map("beta", **first_batch)
        self.assertTrue(first_commit["ok"], first_commit)

        (source_dir / "evidence-32.md").write_text("changed after first commit", encoding="utf-8")
        second_batch = {"upsert_nodes": [nodes[index] for index in plan["batches"][1]["node_indices"]]}
        second_preflight = self.index.update_map("beta", **second_batch, dry_run=True)
        self.assertFalse(second_preflight["valid"])
        self.assertEqual(second_preflight["error"], "preflight_errors")
        self.assertEqual(second_preflight["errors"][0]["error"], "stale_evidence")
        self.assertTrue(self.index.context("beta", "concept:first-batch")["ok"])
        self.assertEqual(self.index.context("beta", "concept:second-batch")["error"], "node_not_found")

    async def test_context_uses_cached_freshness_until_explicit_reverification(self) -> None:
        path = self.roots["beta"] / "evidence.md"
        path.write_text("initial evidence", encoding="utf-8")
        self.assertTrue(self.index.refresh("beta")["ok"])
        preview = self.index.preview("beta", "evidence.md")
        node = {
            "id": "concept:freshness",
            "type": "Concept",
            "name": "Freshness sample",
            "summary": "Used to distinguish cached and current checks.",
            "state": "confirmed",
            "evidence": [{"path": "evidence.md", "version_token": preview["version_token"]}],
        }
        self.assertTrue(self.index.update_map("beta", upsert_nodes=[node])["ok"])

        first = await self.call("context", {"include_metadata": ['guidance'], "project_id": "beta", "node_id": "concept:freshness"})
        self.assertTrue(first["ok"], first)
        self.assertEqual(first["node_freshness"]["status"], "unknown")
        self.assertFalse(first["freshness_check"]["performed"])
        self.assertFalse(first["freshness_guidance"]["checked_this_call"])
        self.assertEqual(first["freshness_guidance"]["next_action"]["tool"], "verify_freshness")

        verified = self.index.verify_freshness("beta", "node", "concept:freshness")
        self.assertEqual(verified["freshness"]["status"], "fresh")
        observed_at = verified["freshness"]["observed_at"]
        cached = await self.call("context", {"include_metadata": ['guidance'], "project_id": "beta", "node_id": "concept:freshness"})
        self.assertEqual(cached["node_freshness"]["status"], "fresh")
        self.assertEqual(cached["node_freshness"]["observed_at"], observed_at)
        self.assertFalse(cached["node_freshness"]["current_check"])
        self.assertFalse(cached["freshness_guidance"]["checked_this_call"])

        path.write_text("changed after the saved observation", encoding="utf-8")
        still_cached = await self.call("context", {"include_metadata": ['guidance'], "project_id": "beta", "node_id": "concept:freshness"})
        self.assertEqual(still_cached["node_freshness"]["status"], "fresh")
        reverified = self.index.verify_freshness("beta", "node", "concept:freshness")
        self.assertEqual(reverified["freshness"]["status"], "stale")
        latest = await self.call("context", {"include_metadata": ['guidance'], "project_id": "beta", "node_id": "concept:freshness"})
        self.assertEqual(latest["node_freshness"]["status"], "stale")
        self.assertNotEqual(latest["node_freshness"]["observed_at"], observed_at)

    async def test_overview_pages_budget_and_effective_scope_are_distinguished(self) -> None:
        small_nodes = [
            {"id": "module:small", "type": "Module", "name": "Small", "summary": "one module", "state": "tentative"},
            {"id": "concept:small", "type": "Concept", "name": "Small concept", "summary": "one concept", "state": "tentative"},
        ]
        small_edges = [
            {"source_id": project_node_id("default"), "relation": "contains", "target_id": "module:small"},
            {"source_id": "module:small", "relation": "contains", "target_id": "concept:small"},
        ]
        self.assertTrue(self.index.update_map("default", upsert_nodes=small_nodes, upsert_edges=small_edges)["ok"])
        bounded = await self.call("overview", {"include_metadata": ['query', 'guidance'], "project_id": "default"})
        self.assertTrue(bounded["ok"], bounded)
        self.assertTrue(bounded["complete"])
        self.assertEqual(bounded["effective_query"]["max_depth"], 2)
        self.assertEqual(bounded["read_guidance"]["page_state"], "complete_within_effective_scope")
        self.assertLessEqual(self.output_size(bounded), MAX_TOOL_OUTPUT_BYTES)

        many_nodes = [{
            "id": "module:large",
            "type": "Module",
            "name": "Large module",
            "summary": "Many children force a second page.",
            "state": "tentative",
        }]
        many_nodes.extend({
            "id": f"concept:page-{index:02d}",
            "type": "Concept",
            "name": f"Page concept {index:02d}",
            "summary": "A bounded overview child.",
            "state": "tentative",
        } for index in range(35))
        many_edges = [{
            "source_id": project_node_id("beta"), "relation": "contains", "target_id": "module:large",
        }]
        many_edges.extend({
            "source_id": "module:large", "relation": "contains", "target_id": f"concept:page-{index:02d}",
        } for index in range(35))
        self.assertTrue(self.index.update_map("beta", upsert_nodes=many_nodes, upsert_edges=many_edges)["ok"])
        first = await self.call("overview", {"include_metadata": ['query', 'guidance'], "project_id": "beta"})
        self.assertFalse(first["complete"])
        self.assertFalse(first["truncated"])
        self.assertEqual(first["stop_reason"], "page_limit")
        self.assertEqual(first["read_guidance"]["page_state"], "more_pages")
        self.assertEqual(first["read_guidance"]["continuation_field"], "next_cursor")
        self.assertIsNotNone(first["next_cursor"])
        second = await self.call("overview", {"include_metadata": ['query', 'guidance'], "project_id": "beta", "cursor": first["next_cursor"]})
        self.assertTrue(second["complete"])
        self.assertEqual(second["read_guidance"]["page_state"], "complete_within_effective_scope")
        self.assertLessEqual(self.output_size(first), MAX_TOOL_OUTPUT_BYTES)
        self.assertLessEqual(self.output_size(second), MAX_TOOL_OUTPUT_BYTES)

        budget_result = {
            "ok": True,
            "project_id": "beta",
            "start_node_id": project_node_id("beta"),
            "relations": ["contains"],
            "direction": "outgoing",
            "max_depth": 2,
            "node_limit": 30,
            "edge_limit": 60,
            "revision": 1,
            "nodes": [],
            "edges": [],
            "next_cursor": "opaque-cursor",
            "complete": False,
            "truncated": True,
            "stop_reason": "output_budget",
        }
        with patch.object(self.index, "traverse", return_value=budget_result):
            budget_page = await self.call("overview", {"include_metadata": ['query', 'guidance'], "project_id": "beta"})
        self.assertTrue(budget_page["truncated"])
        self.assertEqual(budget_page["read_guidance"]["page_state"], "budget_limited")
        self.assertEqual(budget_page["read_guidance"]["stop_reason"], "output_budget")
        self.assertLessEqual(self.output_size(budget_page), MAX_TOOL_OUTPUT_BYTES)

    async def test_enrichment_never_exceeds_output_budget_or_slices_results(self) -> None:
        oversized = {"ok": True, "results": [{"value": "x" * 48_100}], "read_guidance": {"note": "advisory"}}
        from project_preview.server import _bound_output

        bounded = _bound_output(oversized, project_id="beta")
        self.assertLessEqual(self.output_size(bounded), MAX_TOOL_OUTPUT_BYTES)
        self.assertEqual(bounded["error"], "output_budget")
        self.assertTrue(bounded["result_omitted"])
        self.assertNotIn("results", bounded)


if __name__ == "__main__":
    unittest.main()
