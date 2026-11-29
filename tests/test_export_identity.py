from __future__ import annotations

import io
import unittest
from contextlib import redirect_stderr

from project_preview.export_history_markdown import _parser as history_parser
from project_preview.export_map_markdown import _parser as map_parser


class ExportIdentityTests(unittest.TestCase):
    def test_project_id_is_required_for_both_database_exports(self) -> None:
        for parser_factory in (map_parser, history_parser):
            parser = parser_factory()
            with self.subTest(prog=parser.prog):
                with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as result:
                    parser.parse_args([])
                self.assertEqual(result.exception.code, 2)

    def test_explicit_project_id_is_accepted_for_both_database_exports(self) -> None:
        for parser_factory in (map_parser, history_parser):
            parser = parser_factory()
            with self.subTest(prog=parser.prog):
                args = parser.parse_args(["--project-id", "app"])
                self.assertEqual(args.project_id, "app")


if __name__ == "__main__":
    unittest.main()
