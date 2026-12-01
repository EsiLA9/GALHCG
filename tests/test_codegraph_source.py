import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from project_preview.codegraph import source_read
from project_preview.codegraph.projects import Projects
from project_preview.codegraph.source_read import graph_read
from project_preview.codegraph.source_search import search_files
from project_preview.codegraph.store import Store


FIXTURE = Path(__file__).resolve().parents[1] / "GALHCG-Unified-CodeGraph-Tasks" / "fixture" / "DemoGame"
CONTROLLER = "src/ui/large-controller.ts"


class CodeGraphSourceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name).resolve()
        self.root = shutil.copytree(FIXTURE, base / "game")
        self.projects = Projects(Store(base / "data"))
        self.projects.add("demo", self.root, "Game")
        self.before = self.projects.store.path.read_bytes()

    def tearDown(self):
        self.assertEqual(self.projects.store.path.read_bytes(), self.before)

    def read(self, **options):
        return graph_read(self.projects, "demo", **options)

    def search(self, query, **options):
        return search_files(self.projects, "demo", query, **options)

    def test_symbol_candidates_and_live_changes(self):
        unique = self.read(path=CONTROLLER, symbol="openPaymentEditor")
        self.assertEqual((unique["matched_line"], unique["start_line"]), (3500, 3495), unique)
        self.assertEqual(self.read(path=CONTROLLER, symbol="openPaymentEditor", line_count=1)["lines"][0]["line"], 3500)
        multiple = self.read(path=CONTROLLER, symbol="updateView")
        self.assertEqual(multiple["match_count"], 2)
        self.assertEqual(len(multiple["matches"]), 2)
        self.assertEqual(self.read(path=CONTROLLER, symbol="missingSymbol!")["error"], "symbol_not_found")
        with patch("project_preview.codegraph.source_read.MAX_FILE_BYTES", 100):
            self.assertEqual(self.read(path=CONTROLLER, symbol="openPaymentEditor")["error"], "symbol_search_incomplete")

        path = self.root / "changing.txt"
        path.write_text("one", encoding="utf-8")
        original_lines = source_read.text_lines
        def mutate(*args, **kwargs):
            with path.open("a", encoding="utf-8") as stream:
                stream.write(" changed")
            return original_lines(*args, **kwargs)
        with patch("project_preview.codegraph.source_read.text_lines", side_effect=mutate):
            self.assertEqual(self.read(path="changing.txt")["error"], "file_changed")

    def test_text_errors_directory_and_batch_pagination(self):
        (self.root / "lines.txt").write_bytes(b"\xef\xbb\xbfstart\r\n\n" + ("字" * 4503).encode() + b"\nfinal")
        (self.root / "invalid.txt").write_bytes(b"\x80")
        (self.root / "binary.txt").write_bytes(b"a\0")
        (self.root / "empty.txt").touch()
        lines = self.read(path="lines.txt", line_count=2)
        self.assertEqual(lines["lines"], [{"line": 1, "text": "start"}, {"line": 2, "text": ""}])
        rest = self.read(path="lines.txt", start_line=lines["next_start_line"])
        self.assertTrue(rest["complete"])
        self.assertEqual(len(rest["lines"][0]["text"]), 4000)
        self.assertTrue(rest["lines"][0]["clipped"])
        self.assertEqual(self.read(path="lines.txt", start_line=20)["lines"], [])
        self.assertTrue(self.read(path="empty.txt")["complete"])
        self.assertEqual(self.read(path="invalid.txt")["error"], "invalid_encoding")
        self.assertEqual(self.read(path="binary.txt")["error"], "binary_file")
        self.assertEqual(self.read(path="../invalid.txt")["error"], "path_outside")
        first = self.read(kind="directory", path="src", limit=2)
        second = self.read(kind="directory", path="src", offset=first["next_offset"])
        self.assertTrue(second["complete"])
        paths = [item["path"] for item in first["entries"] + second["entries"]]
        self.assertEqual(paths, sorted(set(paths)))
        batch = [{"path": "empty.txt"}, {"path": "invalid.txt"}, {"path": "lines.txt", "line_count": 1}]
        first = self.read(kind="batch", requests=batch, limit=2)
        second = self.read(kind="batch", requests=batch, offset=first["next_offset"])
        self.assertEqual([item["ok"] for item in first["items"] + second["items"]], [True, False, True])

    def test_live_search_resumes_after_removed_file_and_nonmatches(self):
        data = self.root / "page"
        data.mkdir()
        for index in range(5):
            (data / f"f{index}.txt").write_text("a\nNeedle and Needle\nneedle\n", encoding="utf-8")
        (data / ".gitignore").write_text("secret.txt", encoding="utf-8")
        (data / "secret.txt").write_text("Needle", encoding="utf-8")
        first = self.search("f", target="path", directory="page", limit=1)
        (self.root / first["results"][0]["path"]).unlink()
        rest = self.search("f", target="path", directory="page", after=first["next_after"])
        self.assertEqual([row["path"] for row in rest["results"]], [f"page/f{i}.txt" for i in range(1, 5)])
        results = []
        after = None
        while True:
            response = self.search(["Needle", "and"], target="source", directory="page", limit=1, after=after)
            self.assertTrue(response["ok"], response)
            results.extend(response["results"])
            after = response["next_after"]
            if not after:
                break
        self.assertEqual([row["line"] for row in results], [2] * 4)
        self.assertEqual(results[0]["matched"], ["Needle", "and"])
        with patch("project_preview.codegraph.source_search.MAX_VISITED", 1):
            none = self.search("unmatched", target="source", directory="page")
            self.assertFalse(none["complete"], none)
            self.assertEqual(none["results"], [])
            following = self.search("unmatched", target="source", directory="page", after=none["next_after"])
            self.assertNotEqual(none["next_after"], following["next_after"])
        self.assertEqual(self.search("Needle", target="source", directory="page",
                                     after={"path": "outside/x.txt", "line": 0})["error"], "invalid_input")
