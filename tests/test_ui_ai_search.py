"""HTTP acceptance checks for the UI's shared graph_search preview."""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from project_preview.filesystem import ProjectFiles
from project_preview.index import ProjectIndex
from project_preview.progressive_read import ProgressiveRead
from project_preview.store import IndexStore
from project_preview.ui_server import _handler_type


class UISearchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.root = self.base / "alpha"
        self.root.mkdir()
        (self.root / "session.py").write_text("# session token\nvalue = 1\n", encoding="utf-8")
        other = self.base / "beta"
        other.mkdir()
        self.store = IndexStore(self.base / "data")
        for pid, root in (("alpha", self.root), ("beta", other)):
            self.store.register_project(pid, root)
        self.index = ProjectIndex({"alpha": ProjectFiles(self.root), "beta": ProjectFiles(other)}, self.store)
        self.index.update_map("alpha", upsert_nodes=[
            {"id": "concept:session", "type": "Concept", "name": "Session token", "aliases": ["ST"], "summary": "credentials", "state": "tentative"},
            {"id": "concept:secondary", "type": "Concept", "name": "Secondary", "aliases": ["ST"], "summary": "session token is a phrase", "state": "tentative"},
        ])
        self.index.update_map("beta", upsert_nodes=[
            {"id": "concept:session", "type": "Concept", "name": "Beta only", "aliases": ["ST"], "state": "tentative"},
        ])
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _handler_type(self.index, "test-session", None))
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)
        self.temp.cleanup()

    def post(self, body, token="test-session"):
        request = Request(f"http://127.0.0.1:{self.httpd.server_port}/api/ai-search",
                          data=json.dumps(body).encode(), headers={
                              "Content-Type": "application/json", "X-Local-UI-Token": token,
                          })
        with urlopen(request) as response:
            return json.load(response)

    def test_graph_matches_agent_adapter_and_phrase_is_not_split(self):
        before = self.store.path.read_bytes()
        for query in ("ST", "session token", "missing phrase"):
            actual = self.post({"project_id": "alpha", "query": query})
            expected = ProgressiveRead(self.index).search("alpha", query, limit=20)
            for field in ("results", "effective_scope", "scope_result", "exact_term_count", "ambiguous"):
                self.assertEqual(actual[field], expected[field])
            self.assertFalse(actual["freshness_checked_this_call"])
        alias_hits = self.post({"project_id": "alpha", "query": "ST"})["results"]
        self.assertTrue(alias_hits)
        for hit in alias_hits:
            self.assertEqual(hit["matched_aliases"], ["ST"])
        name_hit = next(hit for hit in self.post({"project_id": "alpha", "query": "Secondary"})["results"])
        self.assertNotIn("matched_aliases", name_hit)
        self.assertEqual(before, self.store.path.read_bytes())

    def test_continuation_keeps_query_filters_and_other_project_is_isolated(self):
        first = self.post({"project_id": "alpha", "query": "ST", "limit": 1})
        self.assertTrue(first["ambiguous"])
        args = first["continuation"]["arguments"]
        self.assertEqual(args["offset"], first["next_offset"])
        second = self.post(args)
        self.assertNotEqual(first["results"][0]["id"], second["results"][0]["id"])
        self.assertTrue(second["complete"])
        beta = self.post({"project_id": "beta", "query": "ST"})
        self.assertEqual([hit["name"] for hit in beta["results"]], ["Beta only"])

    def test_path_and_source_search_current_disk_without_refresh(self):
        before = self.store.path.read_bytes()
        path = self.post({"project_id": "alpha", "query": "session", "target": "path"})
        self.assertEqual(path["results"][0]["path"], "session.py")
        source = self.post({"project_id": "alpha", "query": "session token", "target": "source"})
        self.assertTrue(source["ok"], source)
        self.assertEqual(source["results"][0]["line_number"], 1)
        self.assertIn("session token", source["results"][0]["snippet"])
        self.assertEqual(before, self.store.path.read_bytes())

    def test_invalid_arguments_are_reported_and_authentication_is_required(self):
        for args in ({"query": ""}, {"query": "x" * 513}, {"target": "unknown"},
                     {"limit": True}, {"offset": -1}, {"directory": []},
                     {"node_types": [{}]}, {"case_sensitive": "false"}):
            result = self.post({"project_id": "alpha", "query": "ST", **args})
            self.assertEqual(result["error"], "invalid_input", result)
        self.assertEqual(self.post({"project_id": "missing", "query": "ST"})["error"], "unknown_project")
        with self.assertRaises(HTTPError) as error:
            self.post({"project_id": "alpha", "query": "ST"}, token="wrong")
        self.assertEqual(error.exception.code, 403)

    def test_union_list_query_merges_hits_and_labels_sources(self):
        union = self.post({"project_id": "alpha", "query": ["ST", "session token"]})
        self.assertTrue(union["ok"], union)
        names = [hit["name"] for hit in union["results"]]
        self.assertEqual(len(names), len(set(names)))
        by_name = {hit["name"]: hit for hit in union["results"]}
        self.assertEqual(by_name["Session token"]["matched_queries"], ["session token", "ST"])
        # Secondary matches via its "ST" alias and its "session token is a phrase" summary;
        # matched_fields follows the canonical term order ("session token" sorts first).
        self.assertEqual(by_name["Secondary"]["matched_queries"], ["session token", "ST"])
        self.assertEqual(by_name["Secondary"]["matched_fields"], ["summary", "aliases"])
        expected = ProgressiveRead(self.index).search("alpha", ["ST", "session token"], limit=20)
        self.assertEqual(union["results"], expected["results"])

    def test_union_continuation_carries_the_term_list(self):
        first = self.post({"project_id": "alpha", "query": ["ST", "secondary"], "limit": 1})
        self.assertTrue(first["ok"], first)
        self.assertEqual(first["continuation"]["arguments"]["query"], ["secondary", "ST"])
        second = self.post(first["continuation"]["arguments"])
        self.assertNotEqual(first["results"][0]["id"], second["results"][0]["id"])

    def test_source_union_merges_same_position_hits_and_path_union_dedupes(self):
        (self.root / "session-0.py").write_text("x\n", encoding="utf-8")
        source = self.post({"project_id": "alpha", "query": ["session token", "token"], "target": "source"})
        self.assertTrue(source["ok"], source)
        first = source["results"][0]
        self.assertEqual((first["path"], first["line_number"]), ("session.py", 1))
        self.assertEqual(first["matched_queries"], ["session token", "token"])

        path = self.post({"project_id": "alpha", "query": ["session", "session-0"], "target": "path"})
        by_path = {hit["path"]: hit for hit in path["results"]}
        self.assertEqual(len(path["results"]), 2)
        self.assertEqual(by_path["session.py"]["matched_queries"], ["session"])
        self.assertEqual(by_path["session-0.py"]["matched_queries"], ["session", "session-0"])

    def test_list_query_invalid_shapes_are_rejected(self):
        for query in ([], ["", "x"], ["a", 1], [["x"]], [f"t{i}" for i in range(9)]):
            result = self.post({"project_id": "alpha", "query": query})
            self.assertEqual(result["error"], "invalid_input", query)

    def test_partial_disk_results_are_not_reported_as_complete(self):
        for number in range(3):
            (self.root / f"session-{number}.py").write_text("session token\n", encoding="utf-8")
        for target in ("source", "path"):
            result = self.post({"project_id": "alpha", "query": "session", "target": target, "limit": 1})
            self.assertTrue(result["truncated"], result)
            self.assertFalse(result["scope_result"]["complete"])
            self.assertFalse(isinstance(result.get("continuation"), dict))


if __name__ == "__main__":
    unittest.main()
