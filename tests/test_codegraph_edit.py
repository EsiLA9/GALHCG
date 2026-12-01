import json
import shutil
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from project_preview.codegraph import nodes
from project_preview.codegraph.edit import edit
from project_preview.codegraph.projects import Projects
from project_preview.codegraph.store import Store


FIXTURE = Path(__file__).resolve().parents[1] / "GALHCG-Unified-CodeGraph-Tasks" / "fixture"


class CodeGraphEditTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name).resolve()
        self.root = shutil.copytree(FIXTURE / "DemoGame", base / "game")
        self.projects = Projects(Store(base / "data"))
        self.projects.add("demo", self.root, "DemoGame")
        self.fixture = json.loads((FIXTURE / "graph-create.json").read_text(encoding="utf-8"))["changes"]

    def run_edit(self, changes, **options):
        return edit(self.projects, "demo", changes, **options)

    def assert_failure(self, error, result, operation=None):
        self.assertEqual(result.get("error"), error, result)
        self.assertFalse(result["committed"])
        if operation is not None:
            self.assertEqual(result["operation"], operation)

    @staticmethod
    def create(name):
        return {"op": "create", "type": "Module", "name": name, "summary": "Organizes responsibilities."}

    def counts(self):
        with self.projects.store.transaction() as connection:
            return [connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                    for table in ("nodes", "relations", "sources")]

    def test_preview_and_real_fixture_without_persisted_plan(self):
        preview = self.run_edit(self.fixture, preview=True)
        self.assertTrue(preview["ok"], preview)
        self.assertFalse(preview["committed"])
        self.assertEqual(len(preview["preview"]), len(self.fixture))
        self.assertEqual(self.counts(), [0, 0, 0])
        committed = self.run_edit(self.fixture, revision=0)
        self.assertTrue(committed.get("committed"), committed)
        self.assertEqual(committed["revision"], 1)
        self.assertEqual(self.counts(), [11, 5, 11])
        with Store(self.projects.store.data_dir).transaction() as connection:
            roots = nodes.list_children(connection, "demo", None)
            self.assertEqual([node["name"] for node in roots], ["Authoring", "Authoring UI", "Content", "Game Runtime"])
            self.assertEqual(min(row["node_id"] for row in roots), 1)

    def test_validation_atomic_failure_and_receipt_budget(self):
        create = self.create("Draft")
        self.assert_failure("invalid_input", self.run_edit([create]))
        self.assert_failure("invalid_input", self.run_edit([create, {"op": "update", "name": "Draft"}], revision=0), 1)
        self.assert_failure("invalid_input", self.run_edit([create, {**self.create("Other"), "extra": True}], revision=0), 1)
        self.assert_failure("invalid_input", self.run_edit([create, {**self.create("Other"), "aliases": None}], revision=0), 1)
        failed = [create, {
            "op": "create", "type": "Concept", "name": "Bad", "parent": "Draft", "summary": "Invalid path.",
            "sources": [{"path": "../outside", "roles": ["implementation"]}],
        }]
        self.assert_failure("path_outside", self.run_edit(failed, revision=0), 1)
        self.assert_failure("path_outside", self.run_edit(failed, preview=True), 1)
        self.assert_failure("output_budget", self.run_edit([create], revision=0, output_budget=32))
        self.assert_failure("output_budget", self.run_edit([create], preview=True, output_budget=32))
        self.assert_failure("edit_limit", self.run_edit([create] * 33, revision=0))
        self.assertEqual(self.counts(), [0, 0, 0])
        self.assertEqual(self.projects.get("demo")["revision"], 0)

    def test_revision_concurrency_busy_and_noops(self):
        ready = Barrier(2)

        def write(name):
            projects = Projects(Store(self.projects.store.data_dir))
            ready.wait(timeout=5)
            return edit(projects, "demo", [self.create(name)], revision=0)

        with ThreadPoolExecutor(2) as executor:
            first, second = sorted(executor.map(write, ("First", "Second")), key=lambda result: not result["committed"])
        self.assertTrue(first["committed"])
        self.assert_failure("revision_conflict", second)
        self.assertEqual(second["revision"], 1)
        name = first["affected"][0]
        update = {"op": "update", "name": name, "summary": self.create(name)["summary"]}
        noop = self.run_edit([update], revision=1)
        self.assertTrue(noop["committed"])
        self.assertFalse(noop["changed"])
        self.assertEqual(noop["revision"], 1)
        changed = self.run_edit([{**update, "summary": "Temporary"}, update], revision=1)
        self.assertEqual(changed["revision"], 2)

        import sqlite3
        connect = sqlite3.connect
        def without_wait(*args, **kwargs):
            return connect(*args, **{**kwargs, "timeout": 0})
        with self.projects.store.transaction(write=True), patch(
            "project_preview.codegraph.store.sqlite3.connect", side_effect=without_wait
        ):
            self.assert_failure("busy", self.run_edit([self.create("Busy")], revision=2))

    def test_delete_preview_scope_and_surviving_reviews(self):
        self.assertTrue(self.run_edit(self.fixture, revision=0)["ok"])
        with self.projects.store.transaction(write=True) as connection:
            connection.execute("UPDATE nodes SET reviewed_at = 'old' WHERE type = 'Concept'")
        delete = {"op": "delete", "name": "Authoring UI"}
        self.assert_failure("non_leaf", self.run_edit([delete], revision=1), 0)
        delete["recursive"] = True
        preview = self.run_edit([delete], preview=True)
        self.assertTrue(preview["ok"], preview)
        impact = preview["preview"][0]
        self.assertEqual(impact["nodes"], ["Authoring UI", "Payment Editor"])
        self.assertTrue(impact["relations"])
        self.assertTrue(impact["files"])
        self.assertIn("PaymentOptionDef", preview["invalidated_reviews"])
        self.assertEqual(self.counts(), [11, 5, 11])
        with patch("project_preview.codegraph.edit.MAX_CHANGED", 2):
            self.assert_failure("edit_limit", self.run_edit([delete], revision=1), 0)
        source = self.root / "src/ui/payment.ts"
        content = source.read_bytes()
        result = self.run_edit([delete], revision=1)
        self.assertTrue(result["committed"], result)
        self.assertEqual(source.read_bytes(), content)
        with self.projects.store.transaction() as connection:
            self.assertIsNone(nodes.lookup_name(connection, "demo", "PaymentOptionDef")["reviewed_at"])

    def test_rename_move_link_and_unmap_missing_file(self):
        self.assertTrue(self.run_edit(self.fixture, revision=0)["ok"])
        path = "src/ui/payment.ts"
        (self.root / path).unlink()
        result = self.run_edit([
            {"op": "rename", "name": "Payment Editor", "new_name": "Payment Authoring"},
            {"op": "move", "name": "Payment Authoring", "parent": "Content"},
            {"op": "link", "from": "Payment Authoring", "relation": "related_to", "to": "Game Save"},
            {"op": "unmap", "name": "Payment Authoring", "path": path},
        ], revision=1)
        self.assertTrue(result["committed"], result)
        self.assertIn("Payment Authoring", result["affected"])
        self.assertNotIn("Payment Editor", result["affected"])
        self.assertFalse((self.root / path).exists())
