from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from project_preview.filesystem import ProjectFiles
from project_preview.index import ProjectIndex
from project_preview.progressive_edit import ProgressiveEdit
from project_preview.store import IndexStore


class ProgressiveEditTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.base = Path(self.temporary.name)
        self.root = self.base / "project"
        self.root.mkdir()
        self.source = self.root / "src" / "auth.py"
        self.source.parent.mkdir()
        self.source.write_text("def login():\n    return 'ok'\n", encoding="utf-8")
        self.store = IndexStore(self.base / "service-data")
        self.store.register_project("alpha", self.root, name="Alpha")
        self.index = ProjectIndex({"alpha": ProjectFiles(self.root)}, self.store)
        self.assertTrue(self.index.refresh("alpha")["ok"])
        self.edit = ProgressiveEdit(self.index)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def token(self) -> str:
        preview = self.index.preview("alpha", "src/auth.py")
        self.assertTrue(preview["ok"], preview)
        return preview["version_token"]

    def revision(self) -> int:
        with self.store._connection() as connection:
            return int(connection.execute(
                "SELECT map_revision FROM projects WHERE project_id='alpha'"
            ).fetchone()[0])

    def node(self, node_id: str, *, name: str = "Login", evidence=None) -> dict[str, object]:
        return {
            "id": node_id,
            "type": "Concept",
            "name": name,
            "summary": "Stable summary",
            "aliases": ["sign in"],
            "state": "confirmed",
            "lifecycle": "implemented",
            "evidence": evidence if evidence is not None else [
                {"path": "src/auth.py", "version_token": self.token()},
            ],
        }

    def test_plan_is_read_only_and_patch_preserves_omitted_fields_and_evidence(self) -> None:
        saved = self.index.update_map(
            "alpha", upsert_nodes=[self.node("concept:login")],
        )
        self.assertTrue(saved["ok"], saved)
        revision = self.revision()
        changes = [{"op": "patch_node", "id": "concept:login", "fields": {"name": "Login flow"}}]

        planned = self.edit.edit("alpha", changes)

        self.assertTrue(planned["ok"], planned)
        self.assertTrue(planned["read_only"])
        self.assertIsNone(planned["commit"])
        self.assertEqual(planned["map_revision"], revision)
        self.assertEqual(self.revision(), revision)
        after = planned["changes_preview"][0]["after"]
        self.assertEqual(after["name"], "Login flow")
        self.assertEqual(after["summary"], "Stable summary")
        self.assertEqual(after["aliases"], ["sign in"])
        self.assertEqual(after["state"], "confirmed")
        self.assertEqual(after["evidence"], self.node("concept:login")["evidence"])
        context = self.index.context("alpha", "concept:login")
        self.assertEqual(context["node"]["name"], "Login")

        applied = self.edit.edit(
            "alpha", changes, phase="apply", expected_revision=planned["expected_revision"],
        )
        self.assertTrue(applied["ok"], applied)
        self.assertTrue(applied["commit"]["committed"])
        self.assertGreater(applied["commit"]["map_revision"], revision)
        context = self.index.context("alpha", "concept:login")
        self.assertEqual(context["node"]["name"], "Login flow")
        self.assertEqual(context["node"]["summary"], "Stable summary")
        self.assertEqual(context["evidence"][0]["path"], "src/auth.py")

    def test_create_delete_and_node_cascade_are_previewed_and_applied_atomically(self) -> None:
        created = self.index.update_map(
            "alpha",
            upsert_nodes=[
                {"id": "concept:parent", "type": "Concept", "name": "Parent", "state": "tentative"},
                {"id": "concept:child", "type": "Concept", "name": "Child", "state": "tentative"},
            ],
            upsert_edges=[{"source_id": "concept:parent", "relation": "related_to", "target_id": "concept:child"}],
        )
        self.assertTrue(created["ok"], created)
        changes = [{"op": "delete_node", "id": "concept:parent"}]
        planned = self.edit.edit("alpha", changes)
        self.assertTrue(planned["ok"], planned)
        cascade = planned["changes_preview"][0]["cascade"]
        self.assertEqual(cascade["edge_count"], 1)
        self.assertEqual(cascade["deleted_edges"][0]["relation"], "related_to")
        result = self.edit.edit("alpha", changes, phase="apply", expected_revision=planned["expected_revision"])
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["commit"]["deleted_node_ids"], ["concept:parent"])
        self.assertIsNone(self.index.context("alpha", "concept:parent").get("node"))
        self.assertEqual(self.index.context("alpha", "concept:child")["node"]["name"], "Child")

    def test_stale_evidence_blocks_plan_without_writing(self) -> None:
        old_token = self.token()
        self.source.write_text("def login():\n    return 'changed'\n", encoding="utf-8")
        revision = self.revision()
        result = self.edit.edit("alpha", [{
            "op": "create_node",
            "node": self.node("concept:stale", evidence=[{"path": "src/auth.py", "version_token": old_token}]),
        }])
        self.assertFalse(result["ok"], result)
        errors = result["errors"]
        self.assertTrue(any(error.get("error") == "stale_evidence" for error in errors), errors)
        self.assertEqual(self.revision(), revision)
        self.assertIsNone(self.index.context("alpha", "concept:stale").get("node"))

    def test_stale_plan_revision_is_rejected(self) -> None:
        changes = [{"op": "create_node", "node": {
            "id": "concept:planned", "type": "Concept", "name": "Planned", "state": "tentative",
        }}]
        planned = self.edit.edit("alpha", changes)
        self.assertTrue(planned["ok"], planned)
        concurrent = self.index.update_map("alpha", upsert_nodes=[{
            "id": "concept:concurrent", "type": "Concept", "name": "Concurrent", "state": "tentative",
        }])
        self.assertTrue(concurrent["ok"], concurrent)

        applied = self.edit.edit(
            "alpha", changes, phase="apply", expected_revision=planned["expected_revision"],
        )

        self.assertFalse(applied["ok"], applied)
        self.assertEqual(applied["error"], "map_revision_conflict")
        self.assertIsNone(self.index.context("alpha", "concept:planned").get("node"))
        self.assertEqual(self.index.context("alpha", "concept:concurrent")["node"]["name"], "Concurrent")

    def test_revision_is_checked_again_inside_commit_transaction(self) -> None:
        changes = [{"op": "create_node", "node": {
            "id": "concept:planned", "type": "Concept", "name": "Planned", "state": "tentative",
        }}]
        planned = self.edit.edit("alpha", changes)
        self.assertTrue(planned["ok"], planned)
        original_update = self.index.update_map
        injected = False

        def concurrent_update(project_id: str, **options):
            nonlocal injected
            if not options.get("dry_run") and not injected:
                injected = True
                changed = original_update(project_id, upsert_nodes=[{
                    "id": "concept:between", "type": "Concept", "name": "Between", "state": "tentative",
                }])
                self.assertTrue(changed["ok"], changed)
            return original_update(project_id, **options)

        self.index.update_map = concurrent_update
        applied = self.edit.edit(
            "alpha", changes, phase="apply", expected_revision=planned["expected_revision"],
        )
        self.index.update_map = original_update

        self.assertFalse(applied["ok"], applied)
        self.assertIsNone(applied["commit"])
        self.assertTrue(any(error.get("error") == "map_revision_conflict"
                            for error in applied.get("errors", [])), applied)
        self.assertIsNone(self.index.context("alpha", "concept:planned").get("node"))
        self.assertEqual(self.index.context("alpha", "concept:between")["node"]["name"], "Between")

    def test_management_ids_and_null_patch_values_are_rejected(self) -> None:
        revision = self.revision()
        project_id = "project:alpha"
        cases = [
            [{"op": "delete_node", "id": project_id}],
            [{"op": "patch_node", "id": "file:src/auth.py", "fields": {"name": "replacement"}}],
            [{"op": "patch_node", "id": "concept:missing", "fields": {"summary": None}}],
        ]
        for changes in cases:
            result = self.edit.edit("alpha", changes)
            self.assertFalse(result["ok"], result)
            self.assertTrue(result["errors_complete"], result)
            self.assertIsNone(result["commit"])
        self.assertEqual(self.revision(), revision)

    def test_create_and_patch_edges_use_one_atomic_update(self) -> None:
        saved = self.index.update_map("alpha", upsert_nodes=[
            {"id": "concept:source", "type": "Concept", "name": "Source", "state": "tentative"},
            {"id": "concept:target", "type": "Concept", "name": "Target", "state": "tentative"},
        ])
        self.assertTrue(saved["ok"], saved)
        changes = [{
            "op": "create_edge",
            "edge": {"source_id": "concept:source", "relation": "depends_on", "target_id": "concept:target"},
        }]
        plan = self.edit.edit("alpha", changes)
        self.assertTrue(plan["ok"], plan)
        applied = self.edit.edit("alpha", changes, phase="apply", expected_revision=plan["expected_revision"])
        self.assertTrue(applied["ok"], applied)
        self.assertEqual(applied["commit"]["upserted_edge_ids"].__len__(), 1)


if __name__ == "__main__":
    unittest.main()
