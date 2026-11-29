from __future__ import annotations

import hashlib
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from project_preview.filesystem import ProjectFiles
from project_preview.index import ProjectIndex
from project_preview.preview_batch import (
    MAX_PREVIEW_BATCH_FILES,
    MAX_PREVIEW_BATCH_OUTPUT_BYTES,
    preview_many,
)
from project_preview.store import IndexStore
from project_preview.versions import SnapshotResult, VersionResult, make_version_token, read_versioned_snapshot


class PreviewBatchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.root_a = self.base / "项目 A"
        self.root_b = self.base / "项目 B"
        self.root_a.mkdir()
        self.root_b.mkdir()
        self.store = IndexStore(self.base / "service-data")
        self.projects = {
            "alpha": ProjectFiles(self.root_a),
            "beta": ProjectFiles(self.root_b),
        }
        for project_id, project in self.projects.items():
            self.store.register_project(project_id, project.root)
        self.index = ProjectIndex(self.projects, self.store)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_mixed_items_keep_order_duplicates_and_isolate_path_errors(self) -> None:
        (self.root_a / "notes.txt").write_text("one\ntwo\nthree\nfour\n", encoding="utf-8")
        (self.root_a / ".gitignore").write_text("private.txt\n", encoding="utf-8")
        (self.root_a / "private.txt").write_text("secret\n", encoding="utf-8")

        result = preview_many(self.index, "alpha", [
            {"path": "notes.txt", "start_line": 1, "line_count": 1},
            {"path": "notes.txt", "start_line": 3, "line_count": 2},
            {"path": "missing.txt"},
            {"path": "private.txt"},
            {"path": "../outside.txt"},
        ])

        self.assertTrue(result["ok"], result)
        self.assertEqual(result["requested"], 5)
        self.assertEqual(result["processed"], 5)
        self.assertEqual(result["remaining"], 0)
        self.assertIsNone(result["next_offset"])
        items = result["results"]
        self.assertEqual([item["request_index"] for item in items], [0, 1, 2, 3, 4])
        self.assertEqual(items[0]["lines"], [{"line_number": 1, "content": "one"}])
        self.assertEqual(items[1]["lines"], [
            {"line_number": 3, "content": "three"},
            {"line_number": 4, "content": "four"},
        ])
        self.assertEqual(items[0]["version_token_status"], "available")
        self.assertEqual((items[0]["start_line"], items[0]["line_count"]), (1, 1))
        self.assertEqual((items[1]["start_line"], items[1]["line_count"]), (3, 2))
        self.assertEqual(items[0]["version_token"], items[1]["version_token"])
        self.assertEqual([items[i]["error"] for i in (2, 3, 4)], ["not_found", "ignored", "invalid_path"])
        self.assertTrue(all(items[i]["version_token"] is None for i in (2, 3, 4)))

    def test_invalid_unicode_path_does_not_hide_successful_neighbors(self) -> None:
        (self.root_a / "ok.txt").write_text("visible\n", encoding="utf-8")
        result = preview_many(self.index, "alpha", [
            {"path": "ok.txt"},
            {"path": "bad\ud800"},
            {"path": "ok.txt"},
        ])

        self.assertEqual(result["processed"], 3)
        self.assertEqual([item["request_index"] for item in result["results"]], [0, 1, 2])
        self.assertTrue(result["results"][0]["ok"])
        self.assertEqual(result["results"][1]["error"], "invalid_input")
        self.assertEqual(result["results"][1]["version_token_status"], "unavailable")
        self.assertTrue(result["results"][2]["ok"])

    def test_token_matches_the_exact_snapshot_used_for_preview(self) -> None:
        original = b"before\n"
        source = self.root_a / "notes.txt"
        source.write_bytes(original)
        real_read = read_versioned_snapshot

        def replace_after_capture(path, project_id, relative_path, secret, **kwargs):
            snapshot = real_read(path, project_id, relative_path, secret, **kwargs)
            if snapshot.content is not None:
                path.write_bytes(b"after\n")
            return snapshot

        with patch("project_preview.preview_batch.read_versioned_snapshot", side_effect=replace_after_capture):
            result = preview_many(self.index, "alpha", [{"path": "notes.txt", "line_count": 1}])

        item = result["results"][0]
        secret = self.store._connection
        with secret() as connection:
            version_secret = bytes(connection.execute(
                "SELECT version_secret FROM map_metadata WHERE singleton=1"
            ).fetchone()[0])
        expected = make_version_token(version_secret, "alpha", "notes.txt", hashlib.sha256(original).digest())
        self.assertTrue(item["ok"], item)
        self.assertEqual(item["lines"], [{"line_number": 1, "content": "before"}])
        self.assertEqual(item["version_token"], expected)
        self.assertEqual(source.read_bytes(), b"after\n")

    def test_unstable_snapshot_falls_back_without_returning_a_token(self) -> None:
        source = self.root_a / "changing.txt"
        source.write_text("before\n", encoding="utf-8")

        def change_during_capture(path, project_id, relative_path, secret, **kwargs):
            path.write_text("current\n", encoding="utf-8")
            return SnapshotResult(None, VersionResult(None, "file_changed", 4))

        with patch("project_preview.preview_batch.read_versioned_snapshot", side_effect=change_during_capture):
            result = preview_many(self.index, "alpha", [{"path": "changing.txt", "line_count": 1}])

        item = result["results"][0]
        self.assertTrue(item["ok"], item)
        self.assertEqual(item["lines"], [{"line_number": 1, "content": "current"}])
        self.assertEqual(item["version_token_status"], "unavailable")
        self.assertEqual(item["version_token_reason"], "file_changed")
        self.assertIsNone(item["version_token"])

    def test_oversized_file_gets_no_token_and_does_not_stop_following_items(self) -> None:
        too_large = self.root_a / "too-large.bin"
        with too_large.open("wb") as stream:
            stream.truncate(101)
        (self.root_a / "after.txt").write_text("after\n", encoding="utf-8")

        with patch("project_preview.preview_batch.MAX_VERSION_FILE_BYTES", 100):
            result = preview_many(self.index, "alpha", [
                {"path": "too-large.bin"},
                {"path": "after.txt"},
            ])

        self.assertEqual(result["results"][0]["version_token_status"], "unavailable")
        self.assertEqual(result["results"][0]["version_token_reason"], "file_too_large", result)
        self.assertIsNone(result["results"][0]["version_token"])
        self.assertTrue(result["results"][1]["ok"])

    def test_serialized_input_budget_is_reported_as_a_batch_error(self) -> None:
        result = preview_many(self.index, "alpha", [{"path": "x" * 128_000}])
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "invalid_input")
        self.assertIn("序列化输入", result["message"])
        self.assertEqual(result["results"], [])

    def test_batch_pages_preserve_total_counts_and_input_indices(self) -> None:
        paths = []
        for number in range(MAX_PREVIEW_BATCH_FILES + 2):
            name = f"{number}.txt"
            (self.root_a / name).write_text(f"file {number}\n", encoding="utf-8")
            paths.append({"path": name})

        first = preview_many(self.index, "alpha", paths)
        second = preview_many(self.index, "alpha", paths, offset=first["next_offset"])
        self.assertEqual((first["requested"], first["processed"], first["remaining"]), (10, 8, 2))
        self.assertEqual(first["next_offset"], 8)
        self.assertEqual(first["stop_reason"], "page_limit")
        self.assertFalse(first["truncated"])
        self.assertEqual([item["request_index"] for item in first["results"]], list(range(8)))
        self.assertEqual((second["requested"], second["processed"], second["remaining"]), (10, 2, 0))
        self.assertEqual([item["request_index"] for item in second["results"]], [8, 9])
        self.assertTrue(second["complete"])

    def test_response_budget_trims_lines_and_keeps_file_continuation(self) -> None:
        requests = []
        for number in range(3):
            name = f"large-{number}.txt"
            (self.root_a / name).write_text(("x" * 900 + "\n") * 20, encoding="utf-8")
            requests.append({"path": name, "line_count": 20})

        result = preview_many(self.index, "alpha", requests)
        serialized_size = len(json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        self.assertLessEqual(serialized_size, MAX_PREVIEW_BATCH_OUTPUT_BYTES)
        self.assertEqual(result["work"]["output_bytes"], serialized_size)
        clipped = result["results"][-1]
        self.assertTrue(clipped["truncated"])
        self.assertEqual(clipped["reason"], "output_budget")
        self.assertIsNotNone(clipped["next_start_line"])
        self.assertLess(len(clipped["lines"]), 20)
        self.assertIsNone(result["next_offset"])

    def test_full_first_preview_leaves_next_short_request_for_next_page(self) -> None:
        (self.root_a / "large.txt").write_text(("x" * 240 + "\n") * 200, encoding="utf-8")
        (self.root_a / "small.txt").write_text("small\n", encoding="utf-8")
        requests = [
            {"path": "large.txt", "line_count": 200},
            {"path": "small.txt"},
        ]

        first = preview_many(self.index, "alpha", requests)
        self.assertEqual(first["processed"], 1)
        self.assertEqual(first["remaining"], 1)
        self.assertEqual(first["next_offset"], 1)
        self.assertTrue(first["results"][0]["ok"])
        second = preview_many(self.index, "alpha", requests, offset=first["next_offset"])
        self.assertTrue(second["results"][0]["ok"])
        self.assertEqual(second["results"][0]["request_index"], 1)
        self.assertEqual(second["results"][0]["lines"], [{"line_number": 1, "content": "small"}])

    def test_oversized_single_item_is_reported_then_later_item_runs(self) -> None:
        (self.root_a / "ok.txt").write_text("later item\n", encoding="utf-8")
        result = preview_many(self.index, "alpha", [
            {"path": "x" * 50_000},
            {"path": "ok.txt"},
        ])
        self.assertEqual(result["processed"], 2)
        self.assertEqual(result["remaining"], 0)
        self.assertEqual(result["results"][0]["error"], "item_output_budget")
        self.assertEqual(result["results"][0]["request_index"], 0)
        self.assertTrue(result["results"][1]["ok"])
        self.assertEqual(result["results"][1]["request_index"], 1)

    def test_hash_budget_is_aggregate_and_later_item_gets_no_token(self) -> None:
        first = self.root_a / "first.txt"
        second = self.root_a / "second.txt"
        first.write_bytes(b"x\n" * 65_000)
        second.write_bytes(b"y\n" * 10_000)
        test_hash_limit = 400_000

        with patch("project_preview.preview_batch.MAX_PREVIEW_BATCH_HASH_BYTES", test_hash_limit):
            result = preview_many(self.index, "alpha", [
                {"path": "first.txt", "line_count": 1},
                {"path": "second.txt", "line_count": 1},
            ])

        self.assertEqual(result["work"]["bytes_hashed"], 130_000, result)
        self.assertLessEqual(result["work"]["bytes_hashed"], test_hash_limit)
        self.assertEqual(result["results"][0]["version_token_status"], "available")
        self.assertEqual(result["results"][1]["version_token_status"], "unavailable")
        self.assertEqual(result["results"][1]["version_token_reason"], "batch_byte_budget")

    def test_snapshot_time_receives_remaining_deadline_and_stops_next_item(self) -> None:
        (self.root_a / "first.txt").write_text("first\n", encoding="utf-8")
        (self.root_a / "second.txt").write_text("second\n", encoding="utf-8")
        calls: list[float] = []

        def slow_snapshot(path, project_id, relative_path, secret, **kwargs):
            calls.append(kwargs["max_seconds"])
            time.sleep(0.06)
            return SnapshotResult(None, VersionResult(None, "hash_timeout", 0))

        with (
            patch("project_preview.preview_batch.MAX_PREVIEW_BATCH_SECONDS", 0.05),
            patch("project_preview.preview_batch.read_versioned_snapshot", side_effect=slow_snapshot),
        ):
            result = preview_many(self.index, "alpha", [
                {"path": "first.txt"},
                {"path": "second.txt"},
            ])

        self.assertEqual(len(calls), 1)
        self.assertLessEqual(calls[0], 0.05)
        self.assertEqual(result["processed"], 1)
        self.assertEqual(result["remaining"], 1)
        self.assertEqual(result["stop_reason"], "time_budget")
        self.assertEqual(result["next_offset"], 1)
        self.assertEqual(result["results"][0]["error"], "time_budget")
        self.assertEqual(result["results"][0]["version_token_status"], "unavailable")
        self.assertGreaterEqual(result["work"]["elapsed_ms"], 50)

    def test_missing_secret_is_not_created_by_batch_preview(self) -> None:
        (self.root_a / "notes.txt").write_text("visible\n", encoding="utf-8")
        with self.store._connection() as connection:
            connection.execute("DELETE FROM map_metadata WHERE singleton=1")

        result = preview_many(self.index, "alpha", [{"path": "notes.txt"}])
        with self.store._connection() as connection:
            count = connection.execute(
                "SELECT COUNT(*) FROM map_metadata WHERE singleton=1"
            ).fetchone()[0]

        self.assertTrue(result["results"][0]["ok"])
        self.assertEqual(result["results"][0]["version_token_status"], "unavailable")
        self.assertEqual(result["results"][0]["version_token_reason"], "unavailable")
        self.assertEqual(count, 0)

    def test_same_path_in_separate_projects_gets_project_bound_tokens(self) -> None:
        (self.root_a / "same.txt").write_text("same\n", encoding="utf-8")
        (self.root_b / "same.txt").write_text("same\n", encoding="utf-8")

        alpha = preview_many(self.index, "alpha", [{"path": "same.txt"}])["results"][0]
        beta = preview_many(self.index, "beta", [{"path": "same.txt"}])["results"][0]
        self.assertTrue(alpha["ok"])
        self.assertTrue(beta["ok"])
        self.assertNotEqual(alpha["version_token"], beta["version_token"])


if __name__ == "__main__":
    unittest.main()
