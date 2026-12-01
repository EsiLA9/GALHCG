import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from project_preview.codegraph import review
from project_preview.codegraph.edit import edit
from project_preview.codegraph.health import graph_health
from project_preview.codegraph.inspect import graph_inspect
from project_preview.codegraph.projects import Projects
from project_preview.codegraph.store import CodeGraphError, Store


FIXTURE = Path(__file__).resolve().parents[1] / "GALHCG-Unified-CodeGraph-Tasks" / "fixture"
WORLD = "src/contracts/world.ts"
CONTRACT = "PaymentOptionDef"
PURCHASE = "Spot Purchase"


class CodeGraphHealthTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name).resolve()
        self.root = shutil.copytree(FIXTURE / "DemoGame", base / "game")
        self.projects = Projects(Store(base / "data"))
        self.projects.add("demo", self.root, "Game")
        fixture = json.loads((FIXTURE / "graph-create.json").read_text(encoding="utf-8"))["changes"]
        self.assertTrue(edit(self.projects, "demo", fixture, revision=0)["ok"])

    def health(self, **options):
        return graph_health(self.projects, "demo", **options)

    def review(self, *names, **options):
        return edit(self.projects, "demo", [{"op": "review", "name": name} for name in names], **options)

    def status(self, **options):
        result = self.health(check="changed", path=WORLD, **options)
        self.assertTrue(result["ok"], result)
        return {item["name"]: item for item in result["results"]}

    def test_attention_is_a_bounded_read_only_structural_hint(self):
        quiet = self.health(check="attention")
        self.assertEqual((quiet["level"], quiet["results"]), ("quiet", []))
        changes = [{"op": "create", "name": "A Wide", "type": "Module", "summary": "Wide branch"}]
        changes.extend({"op": "create", "name": f"Child {i}", "type": "Concept",
                        "parent": "A Wide", "summary": "Child"} for i in range(8))
        parent = "Content"
        for depth in range(2, 8):
            name = f"Z Depth {depth}"
            changes.append({"op": "create", "name": name, "type": "Module", "parent": parent, "summary": "Nested"})
            parent = name
        self.assertTrue(edit(self.projects, "demo", changes, revision=1)["ok"])
        before = self.projects.store.path.read_bytes()
        with patch("project_preview.codegraph.review.observe") as observed:
            data = self.health(check="attention", limit=50, revision=2)
            observed.assert_not_called()
        self.assertEqual(data["results"], [
            {"name": "Z Depth 7", "depth": 7}, {"name": "Z Depth 6", "depth": 6},
            {"name": "A Wide", "children": 8},
        ])
        self.assertEqual(data["level"], "watch")
        self.assertNotIn("next_offset", data)
        self.assertEqual(self.health(check="attention", limit=1)["results"], data["results"][:1])
        self.assertEqual(self.health(check="attention", offset=1)["error"], "invalid_input")
        self.assertEqual(self.health(check="attention", revision=1)["error"], "revision_conflict")
        self.assertEqual(self.projects.store.path.read_bytes(), before)

    def test_independent_baselines_and_read_only_health(self):
        self.assertEqual({item["status"] for item in self.status().values()}, {"unreviewed"})
        with patch("project_preview.codegraph.review.observe", wraps=review.observe) as observed:
            trial = self.review(CONTRACT, PURCHASE, preview=True)
            self.assertIn(WORLD, trial["preview"][0]["paths"])
            observed.assert_not_called()
            committed = self.review(CONTRACT, PURCHASE, revision=1)
            self.assertTrue(committed["committed"], committed)
            self.assertEqual(committed["revision"], 2)
            self.assertEqual(sum(call.args[1] == WORLD for call in observed.call_args_list), 1)
        file = self.root / WORLD
        stamp = file.stat()
        os.utime(file, ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 1_000_000_000))
        self.assertEqual({item["status"] for item in self.status().values()}, {"unchanged"})
        body = file.read_bytes()
        file.write_bytes(body.replace(b"interface", b"interfAce", 1))
        os.utime(file, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        self.assertEqual({item["status"] for item in self.status().values()}, {"changed"})
        self.assertEqual(self.review(CONTRACT, revision=2)["revision"], 3)
        results = self.status()
        self.assertEqual((results[CONTRACT]["status"], results[PURCHASE]["status"]), ("unchanged", "changed"))
        self.assertEqual(edit(self.projects, "demo", [
            {"op": "update", "name": CONTRACT, "summary": "Confirmed structure."}
        ], revision=3)["revision"], 4)
        before = self.projects.store.path.read_bytes()
        self.assertIsNone(self.status()[CONTRACT]["reviewed_at"])
        self.assertEqual(self.status()[CONTRACT]["status"], "unchanged")
        card = graph_inspect(self.projects, "demo", CONTRACT)
        self.assertEqual(card["source_status"], "not_checked")
        self.assertEqual(self.projects.store.path.read_bytes(), before)

    def test_review_failure_and_graph_conflict_roll_back(self):
        file = self.root / WORLD
        data = file.read_bytes()
        file.unlink()
        self.assertEqual(self.review(CONTRACT, PURCHASE, revision=1)["error"], "review_failed")
        self.assertEqual({item["status"] for item in self.status().values()}, {"missing"})
        self.assertEqual(self.review("Content", revision=1)["error"], "review_requires_sources")
        file.write_bytes(data)
        original = review.observe

        def mutate(files, path, **options):
            result = original(files, path, **options)
            if path == WORLD:
                file.write_bytes(data + b"changed")
            return result
        with patch("project_preview.codegraph.review.observe", side_effect=mutate):
            self.assertEqual(self.review(CONTRACT, revision=1)["error"], "review_failed")
        self.assertEqual(self.projects.get("demo")["revision"], 1)
        self.assertEqual({item["status"] for item in self.status().values()}, {"unreviewed"})

        def edit_during_capture(files, path, **options):
            result = original(files, path, **options)
            if path == WORLD:
                self.assertTrue(edit(self.projects, "demo", [
                    {"op": "update", "name": CONTRACT, "summary": "Concurrent edit."}
                ], revision=1)["ok"])
            return result
        with patch("project_preview.codegraph.review.observe", side_effect=edit_during_capture):
            self.assertEqual(self.review(CONTRACT, revision=1)["error"], "revision_conflict")
        self.assertEqual({item["status"] for item in self.status().values()}, {"unreviewed"})

    def test_quality_and_neighbor_pagination(self):
        counts = self.health()["counts"]
        self.assertEqual((counts["modules"], counts["concepts"], counts["mappings"]), (5, 6, 11))
        changes = [{"op": "update", "name": CONTRACT, "aliases": [{"text": "支付"}]}]
        for index in range(10):
            name = f"Neighbor {index}"
            changes.extend([
                {"op": "create", "name": name, "type": "Concept", "summary": "Node.", "parent": "Content"},
                {"op": "link", "from": CONTRACT, "relation": "depends_on", "to": name},
            ])
        self.assertTrue(edit(self.projects, "demo", changes, revision=1)["ok"])
        issues = self.health(check="quality", name=CONTRACT)["results"]
        self.assertEqual(issues, [{"kind": "ambiguous_alias_without_note", "name": CONTRACT, "alias": "支付", "count": 3}])
        result = self.health(check="changed", path=WORLD, neighbors=True, limit=1)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["next_offset"], 1)
        self.assertEqual(len(result["neighbors"]), 8)
        self.assertTrue(all(hint["via"] == CONTRACT for hint in result["neighbors"]))
        self.assertGreater(result["neighbors_more"][0]["total"], 8)
        rest = self.health(check="changed", path=WORLD, offset=1, revision=result["revision"])
        self.assertTrue(rest["complete"])
        self.assertEqual(rest["results"][0]["name"], PURCHASE)
        with patch("project_preview.codegraph.review.MAX_FILE_BYTES", 0):
            self.assertEqual({item["status"] for item in self.status().values()}, {"inaccessible"})
        with patch("project_preview.codegraph.review.observe",
                   side_effect=CodeGraphError("file_changed", "changed while reading")) as capture:
            self.assertEqual({item["status"] for item in self.status().values()}, {"unstable"})
            self.assertEqual(capture.call_count, 1)
        with patch("project_preview.codegraph.review.MAX_TOTAL_BYTES", 0):
            self.assertEqual(self.health(check="changed", path=WORLD)["error"], "scan_budget")
