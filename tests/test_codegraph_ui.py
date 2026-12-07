import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

from project_preview.codegraph.projects import Projects
from project_preview.codegraph.protocol import invoke
from project_preview.codegraph.store import Store
from project_preview.codegraph.ui import make_handler


class CodeGraphUiTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        base = Path(directory.name).resolve()
        root = base / "project"
        root.mkdir()
        self.root = root
        self.projects = Projects(Store(base / "data"))
        self.projects.add("demo", root, "Demo")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.projects, "token"))
        worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, path, value=None, origin=None, token="token"):
        connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        try:
            headers = {"Content-Type": "application/json", "X-Local-UI-Token": token}
            if origin:
                headers["Origin"] = origin
            connection.request("GET" if value is None else "POST", path,
                               body=None if value is None else json.dumps(value), headers=headers)
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def test_local_security_and_shared_query_contract(self):
        status, page = self.request("/")
        self.assertEqual(status, 200)
        self.assertIn(b'content="token"', page)
        for asset in ("codegraph-workspace.js", "source-view.js", "graph-view.js", "work-monitor.js",
                      "work-markdown.js", "markdown-it.min.js"):
            self.assertEqual(self.request("/assets/" + asset)[0], 200)
        self.assertEqual(self.request("/api/projects", {}, origin="https://example.invalid")[0], 403)
        self.assertEqual(self.request("/api/projects", {}, token="incorrect")[0], 403)
        arguments = {"project_id": "demo"}
        self.assertEqual(json.loads(self.request("/api/project", arguments)[1]),
                         invoke(self.projects, "graph_project", arguments))
        self.assertEqual(json.loads(self.request("/api/terms", arguments)[1])["error"], "invalid_input")
        self.assertEqual(self.request("/api/work-monitor", arguments, token="incorrect")[0], 403)
        work = json.loads(self.request("/api/work-monitor", arguments)[1])
        self.assertTrue(work["ok"])
        self.assertFalse(work["configured"])
        self.assertEqual(json.loads(self.request("/api/work-monitor", {**arguments, "revision": 0})[1])["error"],
                         "invalid_input")

    def test_work_links_recognize_existing_project_files_only(self):
        for path in ("ai/plan/task-0001-work.md", "ai/initiatives/group/README.md", "ai/guide/笔记.md"):
            file = self.root / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("", encoding="utf-8")
        (self.root.parent / "outside.md").write_text("", encoding="utf-8")
        body = {
            "project_id": "demo", "path": "ai/plan/task-0001-work.md",
            "references": [{"target": target, "wiki": wiki} for target, wiki in [
                ("ai/guide/笔记", True), ("../initiatives/group/README.md", False),
                ("task-0001-work", True), ("../../../outside.md", False),
                ("https://example.invalid/elsewhere.md", False), ("missing.md", True), ("task-0001", True),
            ]],
        }
        self.assertEqual(self.request("/api/work-links", body, token="incorrect")[0], 403)
        self.assertEqual(json.loads(self.request("/api/work-links", body)[1]), {
            "ok": True,
            "references": [
                {"path": "ai/guide/笔记.md"},
                {"path": "ai/initiatives/group/README.md", "view": "initiative", "id": "group"},
                {"path": "ai/plan/task-0001-work.md", "view": "task", "id": "task-0001"},
                None, None, None, {"path": "ai/plan/task-0001-work.md", "view": "task", "id": "task-0001"},
            ],
        })

    def test_file_reverse_roles_ancestry_coverage_and_continuation(self):
        source = self.root / "pkg_%"
        source.mkdir()
        for name in ("used.py", "orphan.py", "gone.py"):
            (source / name).write_text("", encoding="utf-8")
        sibling = self.root / "pkg_%2"
        sibling.mkdir()
        (sibling / "neighbor.py").write_text("", encoding="utf-8")
        self.assertTrue(invoke(self.projects, "graph_edit", {
            "project_id": "demo", "revision": 0, "changes": [
                {"op": "create", "name": "Top", "type": "Module", "summary": "Top module"},
                {"op": "create", "name": "Nested", "type": "Module", "parent": "Top", "summary": "Submodule"},
                {"op": "create", "name": "Owner", "type": "Concept", "parent": "Nested", "summary": "Owner"},
                {"op": "create", "name": "Detail", "type": "Concept", "parent": "Owner", "summary": "Detail"},
                {"op": "map", "name": "Owner", "path": "pkg_%/used.py", "roles": ["consumer"]},
                {"op": "map", "name": "Detail", "path": "pkg_%/used.py",
                 "roles": ["implementation", "consumer"], "symbols": ["f"], "note": "Implements f"},
                {"op": "map", "name": "Owner", "path": "pkg_%/gone.py", "roles": ["documentation"]},
                {"op": "map", "name": "Owner", "path": "pkg_%2/neighbor.py", "roles": ["implementation"]},
            ],
        })["committed"])
        (source / "gone.py").unlink()

        def reverse(**override):
            body = {"project_id": "demo", "kind": "directory", "path": "pkg_%", **override}
            return json.loads(self.request("/api/file-reverse", body)[1])

        key = reverse(roles=["contract", "implementation"])
        self.assertEqual((key["matched"], key["total"]), (1, 3))
        self.assertEqual(key["inventory"], {"files": 2, "mapped": 1, "complete": True,
                                            "unreadable_directories": 0, "outside_inventory": 1})
        row = key["mappings"][0]
        self.assertEqual([node["name"] for node in row["nodes"]], ["Top", "Nested", "Owner", "Detail"])
        self.assertEqual(row["roles"], ["implementation", "consumer"])
        self.assertEqual((row["symbols"], row["note"]), (["f"], "Implements f"))
        first = reverse(limit=1)
        self.assertEqual(first["mappings"][0]["file"]["status"], "path_missing")
        second = reverse(limit=1, offset=first["next_offset"], revision=first["revision"])
        self.assertEqual(second["mappings"][0]["path"], "pkg_%/used.py")
        self.assertEqual(reverse(offset=1, revision=0)["error"], "revision_conflict")
        self.assertEqual(reverse(offset=1)["error"], "invalid_input")
        self.assertEqual(reverse(kind="file", path="pkg_%/orphan.py")["total"], 0)
        self.assertEqual(reverse(path="../")["error"], "path_outside")
        self.assertEqual(self.request("/api/file-reverse", {}, token="incorrect")[0], 403)
        self.assertFalse(invoke(self.projects, "file_reverse", {})["ok"])
