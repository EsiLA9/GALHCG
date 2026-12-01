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
        for asset in ("codegraph-workspace.js", "source-view.js", "graph-view.js"):
            self.assertEqual(self.request("/assets/" + asset)[0], 200)
        self.assertEqual(self.request("/api/projects", {}, origin="https://example.invalid")[0], 403)
        self.assertEqual(self.request("/api/projects", {}, token="incorrect")[0], 403)
        arguments = {"project_id": "demo"}
        self.assertEqual(json.loads(self.request("/api/project", arguments)[1]),
                         invoke(self.projects, "graph_project", arguments))
        self.assertEqual(json.loads(self.request("/api/terms", arguments)[1])["error"], "invalid_input")
