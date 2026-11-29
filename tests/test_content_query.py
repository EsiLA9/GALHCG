from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mcp import Client, MCPError, StdioServerParameters

from project_preview.index import ProjectIndex
from project_preview.filesystem import ProjectFiles
from project_preview.store import IndexStore
from project_preview.project_metadata import source_scope


class ContentQueryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / "alpha"
        self.root.mkdir()
        (self.root / "README.md").write_text("read me", encoding="utf-8")
        self.store = IndexStore(self.base / "data")
        self.project = ProjectFiles(self.root)
        self.store.register_project("alpha", self.root)
        other = self.base / "beta"
        other.mkdir()
        self.store.register_project("beta", other)
        self.index = ProjectIndex({"alpha": self.project, "beta": ProjectFiles(other)}, self.store)
        nodes = [
            {"id": "concept:session", "type": "Concept", "name": "Session token", "summary": "版本凭据用于校验实际读取的字节。", "aliases": ["ST", "会话令牌", "旧凭据"], "state": "tentative", "lifecycle": "implemented"},
            {"id": "concept:ambiguous", "type": "Concept", "name": "Storage", "summary": "存储", "aliases": ["ST"], "state": "tentative", "lifecycle": "proposed"},
            {"id": "concept:variant", "type": "Concept", "name": "地区目标达成", "summary": "", "state": "tentative"},
            {"id": "concept:unicode", "type": "Concept", "name": "Straße", "summary": "", "state": "tentative"},
        ]
        self.assertTrue(self.index.update_map("alpha", upsert_nodes=nodes)["ok"])
        self.assertTrue(self.index.update_map("beta", upsert_nodes=[{**nodes[0], "name": "Beta session"}])["ok"])

    def metadata(self, extra="", project_id="alpha"):
        directory = self.root / ".galhcg"
        directory.mkdir(exist_ok=True)
        (directory / "project.toml").write_text(f'schema_version = 1\nproject_id = "{project_id}"\n' + extra, encoding="utf-8")

    def test_absent_defaults_and_queries_do_not_write_database(self):
        before = self.store.path.read_bytes()
        info = self.index.project_info("alpha")
        self.assertEqual(info["metadata_status"], "absent")
        self.assertEqual(self.index.lookup("alpha", "会话令牌")["results"][0]["id"], "concept:session")
        self.assertEqual(before, self.store.path.read_bytes())

    def test_metadata_identity_validation_entry_diagnostics_and_reload(self):
        self.metadata('entrypoints=["README.md", "missing.md"]\n[defaults]\nlimit=1\n')
        info = self.index.project_info("alpha")
        self.assertEqual(info["diagnostics"][0]["error"], "not_found")
        result = self.index.lookup("alpha", "ST")
        self.assertTrue(result["ambiguous"])
        self.assertEqual(result["exact_term_count"], 2)
        self.assertEqual(result["next_offset"], 1)
        self.assertEqual(result["parameter_sources"]["limit"], "project_metadata")
        self.metadata('[defaults]\nlimit=2\n')
        reloaded = self.index.lookup("alpha", "ST")
        self.assertEqual(reloaded["effective_query"]["limit"], 2)
        self.assertEqual(len(reloaded["results"]), 2)
        self.assertNotEqual(result["metadata_hash"], reloaded["metadata_hash"])
        self.metadata(project_id="beta")
        self.assertEqual(self.index.lookup("alpha", "ST")["error"], "metadata_identity_conflict")
        for content in ('schema_version=true\nproject_id="alpha"', 'schema_version=1\nproject_id="alpha"\nunknown=1', 'broken = ['):
            (self.root / ".galhcg/project.toml").write_text(content, encoding="utf-8")
            self.assertFalse(self.index.project_info("alpha")["ok"])

    def test_metadata_ignored_oversized_and_path_escape(self):
        self.metadata('entrypoints=["../escape.md"]')
        self.assertFalse(self.index.project_info("alpha")["ok"])
        self.metadata()
        (self.root / ".gitignore").write_text(".galhcg/", encoding="utf-8")
        self.assertEqual(self.index.project_info("alpha")["error"], "metadata_ignored")
        (self.root / ".gitignore").unlink()
        (self.root / ".galhcg/project.toml").write_text("#" + "x" * 17000, encoding="utf-8")
        self.assertEqual(self.index.project_info("alpha")["error"], "metadata_unavailable")

    def test_metadata_symlink_is_rejected(self):
        self.metadata()
        path = self.root / ".galhcg/project.toml"
        path.unlink()
        outside = self.base / "outside.toml"
        outside.write_text('schema_version=1\nproject_id="alpha"')
        try:
            path.symlink_to(outside)
        except OSError:
            self.skipTest("symlinks unavailable on this host")
        self.assertEqual(self.index.project_info("alpha")["error"], "link_disallowed")

    def test_literal_fields_unicode_and_curated_variants(self):
        self.assertEqual(self.index.grep("alpha", "区域成就目标")["total"], 0)
        self.assertEqual(self.index.search_map("alpha", "区域成就目标")["total"], 1)
        self.assertEqual(self.index.grep("alpha", "凭据", fields=["name"])["total"], 0)
        result = self.index.grep("alpha", "凭据", fields=["summary"])
        self.assertEqual(result["results"][0]["matched_fields"], ["summary"])
        result = self.index.grep("alpha", "STRASSE")
        snippet = result["results"][0]["snippets"][0]
        self.assertEqual(snippet["text"][snippet["match_start"]:snippet["match_end"]], "Straße")
        self.assertEqual(self.index.grep("alpha", "STRASSE", case_sensitive=True)["total"], 0)

    def test_lookup_reports_matched_aliases(self):
        result = self.index.lookup("alpha", "会话令牌")
        entry = result["results"][0]
        self.assertEqual(entry["matched_fields"], ["aliases"])
        self.assertEqual(entry["matched_aliases"], ["会话令牌"])
        folded = self.index.lookup("alpha", "st")
        self.assertEqual([hit["matched_aliases"] for hit in folded["results"] if "matched_aliases" in hit], [["ST"], ["ST"]])
        substring = self.index.lookup("alpha", "旧")
        self.assertEqual(substring["results"][0]["matched_aliases"], ["旧凭据"])
        self.assertEqual(substring["results"][0]["match_mode"], "literal")
        name_only = self.index.lookup("alpha", "Storage")
        self.assertEqual(name_only["results"][0]["matched_fields"], ["name"])
        self.assertNotIn("matched_aliases", name_only["results"][0])
        grepped = self.index.grep("alpha", "会话令牌")
        self.assertNotIn("matched_aliases", grepped["results"][0])
        self.assertTrue(any(snippet["field"] == "aliases" for snippet in grepped["results"][0]["snippets"]))

    def test_lookup_union_accepts_term_lists(self):
        single = self.index.lookup("alpha", "会话令牌")
        listed = self.index.lookup("alpha", ["会话令牌"])
        self.assertEqual(single["results"], listed["results"])
        self.assertEqual(listed["effective_query"]["query"], ["会话令牌"])

        union = self.index.lookup("alpha", ["会话令牌", "存储"])
        by_id = {hit["id"]: hit for hit in union["results"]}
        self.assertEqual(len(union["results"]), 2)
        self.assertEqual(by_id["concept:session"]["matched_queries"], ["会话令牌"])
        self.assertEqual(by_id["concept:ambiguous"]["matched_queries"], ["存储"])
        # Canonical order: terms sort by (casefold, raw), independent of input order.
        self.assertEqual(union["effective_query"]["query"], ["会话令牌", "存储"])
        self.assertEqual(union, self.index.lookup("alpha", ["存储", "会话令牌"]))

        overlap = self.index.lookup("alpha", ["ST", "Session"])
        session = next(hit for hit in overlap["results"] if hit["id"] == "concept:session")
        self.assertEqual(session["matched_queries"], ["Session", "ST"])
        self.assertEqual(session["matched_aliases"], ["ST"])
        self.assertEqual(session["matched_fields"], ["name", "aliases"])

    def test_lookup_union_ranks_more_hit_terms_first_and_pages_the_deduped_union(self):
        ranked = self.index.lookup("alpha", ["Storage", "ST"])
        # Both concepts hit "ST" exactly; ambiguous also matches "Storage" exactly and
        # wins the hit-count tiebreak. "Straße" only contains "st" literally and trails.
        self.assertEqual([hit["id"] for hit in ranked["results"]],
                         ["concept:ambiguous", "concept:session", "concept:unicode"])
        self.assertEqual(ranked["results"][0]["matched_queries"], ["ST", "Storage"])
        self.assertEqual(ranked["results"][1]["matched_queries"], ["ST"])
        self.assertEqual(ranked["results"][2]["matched_queries"], ["ST"])

        nodes = [{"id": f"concept:u{i}", "type": "Concept", "name": f"Union {i}", "aliases": ["U"], "state": "tentative"}
                 for i in range(5)]
        self.assertTrue(self.index.update_map("alpha", upsert_nodes=nodes)["ok"])
        page = self.index.lookup("alpha", ["U", "Union"], limit=3)
        self.assertEqual(page["total"], 5)
        self.assertEqual(page["next_offset"], 3)
        self.assertEqual([hit["name"] for hit in page["results"]], ["Union 0", "Union 1", "Union 2"])
        for hit in page["results"]:
            self.assertEqual(hit["match_mode"], "exact_term")
            self.assertEqual(hit["matched_queries"], ["U", "Union"])
        rest = self.index.lookup("alpha", ["U", "Union"], limit=3, offset=3)
        self.assertEqual([hit["name"] for hit in rest["results"]], ["Union 3", "Union 4"])

    def test_grep_union_groups_snippets_by_term(self):
        result = self.index.grep("alpha", ["会话令牌", "ST"], fields=["aliases"])
        session = next(hit for hit in result["results"] if hit["id"] == "concept:session")
        self.assertEqual(session["matched_queries"], ["ST", "会话令牌"])
        self.assertEqual(len(session["snippets"]), 2)
        self.assertNotIn("matched_aliases", session)

    def test_query_term_validation_and_search_map_stays_single_term(self):
        for bad in ([], ["", " "], [f"s{i}" for i in range(9)], [["x"]], [None], "x" * 257):
            self.assertEqual(self.index.lookup("alpha", bad)["error"], "invalid_input", bad)
            self.assertEqual(self.index.grep("alpha", bad)["error"], "invalid_input", bad)
        folded = self.index.lookup("alpha", ["  ST  ", "ST"])
        self.assertEqual(folded["effective_query"]["query"], ["ST"])
        self.assertEqual(self.index.search_map("alpha", ["ST", "会话令牌"])["error"], "invalid_input")

    def test_scopes_and_explicit_override(self):
        self.metadata('[map_scopes.current]\nnode_types=["Concept"]\nlifecycles=["implemented"]\n')
        result = self.index.lookup("alpha", "ST", scope_name="current")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["parameter_sources"]["lifecycles"], "map_scope")
        result = self.index.lookup("alpha", "ST", scope_name="current", lifecycles=["proposed"])
        self.assertEqual(result["results"][0]["id"], "concept:ambiguous")
        self.assertEqual(result["parameter_sources"]["lifecycles"], "current_call")

    def test_metadata_scope_pages_and_registry_conflicts(self):
        self.metadata(''.join(f'[map_scopes.scope{i}]\nnode_types=["Concept"]\n' for i in range(10)))
        first = self.index.project_info("alpha", scope_limit=3)
        self.assertFalse(first["complete"])
        self.assertEqual(first["next_scope_offset"], 3)
        found = list(first["map_scopes"])
        offset = first["next_scope_offset"]
        while offset is not None:
            page = self.index.project_info("alpha", scope_limit=3, scope_offset=offset)
            found.extend(page["map_scopes"])
            offset = page["next_scope_offset"]
        self.assertEqual(len(set(found)), 10)
        self.assertFalse(self.index.project_info("alpha", scope_limit=0)["ok"])
        self.metadata('[source_scopes.docs]\ninclude=["README.md"]\n')
        with self.store._connection() as connection:
            connection.execute("UPDATE projects SET scope_presets_json=? WHERE project_id='alpha'", (json.dumps({"docs": {"include": ["README.md"]}}),))
        self.assertEqual(source_scope(self.index, "alpha", "docs")["origin"], "project_metadata_and_registry")
        with self.store._connection() as connection:
            connection.execute("UPDATE projects SET scope_presets_json=? WHERE project_id='alpha'", (json.dumps({"docs": {"include": ["other.md"]}}),))
        self.assertEqual(self.index.project_info("alpha")["error"], "scope_definition_conflict")

    def test_grep_includes_managed_nodes_and_lookup_keeps_semantic_default(self):
        self.assertTrue(self.index.refresh("alpha")["ok"])
        result = self.index.grep("alpha", "README.md")
        self.assertEqual(result["results"][0]["type"], "File")
        self.assertEqual(self.index.lookup("alpha", "README.md")["total"], 0)
        self.assertEqual(self.index.grep("alpha", "alpha", fields=["name"])["results"][0]["type"], "Project")

    def test_missing_and_unreadable_entrypoints_are_diagnostic_only(self):
        self.metadata('entrypoints=["README.md"]\nglossary="missing.md"\n')
        original = self.project._path_for
        def unreadable(path, **options):
            if path == "README.md":
                from project_preview.filesystem import ToolFailure
                raise ToolFailure("unreadable", "cannot read entry")
            return original(path, **options)
        with patch.object(self.project, "_path_for", side_effect=unreadable):
            info = self.index.project_info("alpha")
        self.assertTrue(info["ok"])
        self.assertEqual({d["error"] for d in info["diagnostics"]}, {"unreadable", "not_found"})

    def test_invalid_zero_results_and_interleaved_projects(self):
        for options in ({"fields": []}, {"fields": ["body"]}, {"offset": True}, {"limit": 0}, {"node_types": []}, {"case_sensitive": 1}):
            self.assertFalse(self.index.grep("alpha", "ST", **options)["ok"])
        self.assertFalse(self.index.lookup("alpha", "ST", scope_name="missing")["ok"])
        self.assertTrue(self.index.lookup("alpha", "absent")["complete"])
        self.assertEqual(self.index.lookup("alpha", "absent")["total"], 0)
        self.assertFalse(self.index.lookup("unknown", "ST")["ok"])
        for pid in ("alpha", "beta", "alpha"):
            self.assertEqual(self.index.lookup(pid, "会话令牌")["results"][0]["project_id"], pid)

    def test_budget_pagination_is_complete_without_dropping_candidates(self):
        nodes = [{"id": f"concept:big-{i}", "type": "Concept", "name": f"needle-{i}", "summary": "needle" + "字" * 490, "state": "tentative"} for i in range(40)]
        self.assertTrue(self.index.update_map("alpha", upsert_nodes=nodes)["ok"])
        with patch("project_preview.content_query.MAX_QUERY_OUTPUT_BYTES", 6000):
            first = self.index.grep("alpha", "needle", limit=100)
            self.assertTrue(first["truncated"])
            self.assertEqual(first["stop_reason"], "output_budget")
            ids = [e["id"] for e in first["results"]]
            offset = first["next_offset"]
            while offset is not None:
                page = self.index.grep("alpha", "needle", limit=100, offset=offset)
                ids.extend(e["id"] for e in page["results"])
                offset = page["next_offset"]
            self.assertEqual(len(ids), 40)
            self.assertEqual(len(set(ids)), 40)


def tool_data(result):
    return result.structured_content or json.loads(next(c.text for c in result.content if c.type == "text"))


class ContentQueryStdioTests(unittest.IsolatedAsyncioTestCase):
    async def test_tools_and_resources_on_legacy_and_current_connections(self):
        for mode in ("legacy", "auto"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temporary:
                base = Path(temporary)
                root = base / "project"
                (root / ".galhcg").mkdir(parents=True)
                (root / "README.md").write_text("needle", encoding="utf-8")
                (root / ".galhcg/project.toml").write_text('schema_version=1\nproject_id="alpha"\n[source_scopes.docs]\ninclude=["README.md"]', encoding="utf-8")
                params = StdioServerParameters(command=__import__("sys").executable,
                    args=["-m", "project_preview", "--project", f"alpha={root}", "--data-dir", str(base / "data")],
                    env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}, cwd=temporary)
                async with Client(params, mode=mode, raise_exceptions=True) as client:
                    tools = await client.list_tools()
                    self.assertTrue({"lookup", "grep", "project_info"}.issubset(t.name for t in tools.tools))
                    missing = tool_data(await client.call_tool("lookup", {"query": "term"}))
                    self.assertEqual(missing["error"], "project_id_required")
                    templates = await client.list_resource_templates()
                    self.assertEqual(len(templates.resource_templates), 2)
                    with self.assertRaises(MCPError) as missing_resource:
                        await client.read_resource("galhcg://projects/unknown/info")
                    self.assertEqual(missing_resource.exception.code, -32602)
                    with self.assertRaises(MCPError) as missing_node:
                        await client.read_resource("galhcg://projects/alpha/nodes/concept%3Amissing")
                    self.assertEqual(missing_node.exception.code, -32602)
                    resource = await client.read_resource("galhcg://projects/alpha/info")
                    info = json.loads(resource.contents[0].text)
                    self.assertEqual(info["metadata_status"], "configured")
                    node = {"id": "concept:term", "type": "Concept", "name": "Term", "summary": "释义", "aliases": ["T"], "state": "tentative"}
                    saved = tool_data(await client.call_tool("update_map", {"project_id": "alpha", "upsert_nodes": [node]}))
                    self.assertTrue(saved["ok"], saved)
                    result = tool_data(await client.call_tool("lookup", {"project_id": "alpha", "query": "T"}))
                    self.assertEqual(result["results"][0]["id"], "concept:term")
                    detail = await client.read_resource(result["results"][0]["resource_uri"])
                    self.assertTrue(json.loads(detail.contents[0].text)["ok"])
                    source = tool_data(await client.call_tool("search", {"include_metadata": ['query'], "project_id": "alpha", "mode": "source", "query": "needle", "scope_name": "docs"}))
                    self.assertTrue(source["ok"], source)
                    self.assertEqual(source["named_scope"]["origin"], "project_metadata")
                    conflict = tool_data(await client.call_tool("search", {"include_metadata": ['query'], "project_id": "alpha", "mode": "source", "query": "needle", "scope_name": "docs", "include": []}))
                    self.assertFalse(conflict["ok"])


if __name__ == "__main__":
    unittest.main()
