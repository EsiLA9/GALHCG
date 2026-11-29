from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from project_preview.filesystem import ProjectFiles
from project_preview.path_filters import compile_patterns


class PathFilterTests(unittest.TestCase):
    def test_patterns_are_root_anchored_case_sensitive_and_bounded(self):
        patterns, spec = compile_patterns(["src\\**\\*.py", "中文 空格/"])
        self.assertEqual(patterns, ["src/**/*.py", "中文 空格/"])
        self.assertTrue(spec.match_file("src/a.py"))
        self.assertTrue(spec.match_file("src/sub/a.py"))
        self.assertFalse(spec.match_file("Src/a.py"))
        self.assertFalse(spec.match_file("else/src/a.py"))
        self.assertTrue(spec.match_file("中文 空格/a.txt"))
        _, root = compile_patterns(["*.py"])
        self.assertTrue(root.match_file("a.py"))
        self.assertFalse(root.match_file("src/a.py"))
        for value in [["!private/**"], ["../out"], ["/abs"], ["C:\\foo"], ["a\x00"],
                      ["#foo"], [""], ["./foo"], ["a//b"], ["x" * 257], ["a"] * 33, "a"]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                compile_patterns(value)

    @unittest.skipUnless(shutil.which("rg"), "ripgrep unavailable")
    def test_search_filters_preserve_ignore_and_directory_boundaries(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name in ["src/a.py", "src/generated/b.py", "src2/a.py", "archive/a.py",
                         "private/a.py", "中文 空格/样例.py", "node_modules/x.py"]:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("needle [x]\n", encoding="utf-8")
            (root / ".gitignore").write_text("private/\n", encoding="utf-8")
            service = ProjectFiles(root)
            plain = service.search(mode="source", query="needle [x]")
            empty = service.search(mode="source", query="needle [x]", include=[], exclude=[])
            self.assertEqual(sorted(plain["results"], key=lambda item: item["path"]),
                             sorted(empty["results"], key=lambda item: item["path"]))
            filtered = service.search(mode="source", query="needle [x]", include=["**/*.py"],
                                      exclude=["archive/", "src/generated/", "src2/"])
            self.assertEqual({x["path"] for x in filtered["results"]}, {"src/a.py", "中文 空格/样例.py"})
            scoped = service.search(mode="source", query="needle [x]", directory="src",
                                    include=["**/*.py"], exclude=["src/generated/"])
            self.assertEqual([x["path"] for x in scoped["results"]], ["src/a.py"])
            absent = service.search(mode="source", query="needle", include=["private/**"])
            self.assertEqual(absent["outcome"], "no_results")
            ignored = service.search(mode="source", query="needle", directory="private", include=["**"])
            self.assertEqual(ignored["error"], "ignored")
            self.assertEqual(service.search(mode="path", query="a", include=[])["error"], "invalid_input")
            self.assertEqual(service.search(mode="source", query="a", exclude=["../x"])["error"], "invalid_input")
            self.assertEqual(filtered["effective_query"]["exclude"], ["archive/", "src/generated/", "src2/"])
            with patch("project_preview.filesystem.MAX_SEARCH_OUTPUT_BYTES", 800):
                limited = service.search(mode="source", query="needle", include=["**/*.py"])
                self.assertLessEqual(service._json_size({**limited, "project_id": "a" * 64}), 800)
                self.assertTrue(limited["truncated"])
                self.assertFalse(limited["complete"])
                self.assertEqual(limited["stop_reason"], "output_limit")


if __name__ == "__main__":
    unittest.main()
