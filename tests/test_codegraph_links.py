import json
import shutil
import tempfile
import unittest
from pathlib import Path

from project_preview.codegraph import nodes, relations, sources
from project_preview.codegraph.paths import ProjectPaths
from project_preview.codegraph.projects import Projects
from project_preview.codegraph.store import CodeGraphError, Store


FIXTURE = Path(__file__).resolve().parents[1] / "GALHCG-Unified-CodeGraph-Tasks" / "fixture"
EDITOR = "Payment Editor"
CONTRACT = "PaymentOptionDef"
PURCHASE = "Spot Purchase"
UI = "src/ui/payment.ts"
WORLD = "src/contracts/world.ts"


class CodeGraphLinkTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name).resolve()
        self.root = shutil.copytree(FIXTURE / "DemoGame", base / "game")
        other = shutil.copytree(FIXTURE / "DemoGame", base / "other")
        self.store = Store(base / "data")
        projects = Projects(self.store)
        projects.add("demo", self.root, "Game")
        projects.add("other", other, "Other")
        self.paths = ProjectPaths(projects)
        changes = json.loads((FIXTURE / "graph-create.json").read_text(encoding="utf-8"))["changes"]
        with self.store.transaction(write=True) as connection:
            for op in changes:
                if op["op"] == "create":
                    nodes.create_node(connection, "demo", name=op["name"], node_type=op["type"],
                                      parent=op["parent"], summary=op["summary"], aliases=op.get("aliases"))
            nodes.create_node(connection, "other", name="Foreign", node_type="Module", summary="Foreign project.")

    def assert_code(self, code, operation, *args, **kwargs):
        with self.assertRaises(CodeGraphError) as failure:
            operation(*args, **kwargs)
        self.assertEqual(failure.exception.code, code)

    def test_directions_rename_and_review_invalidation(self):
        with self.store.transaction(write=True) as con:
            self.assertTrue(relations.link(con, "demo", EDITOR, "depends_on", CONTRACT, note="Contract"))
            self.assertTrue(relations.link(con, "demo", EDITOR, "related_to", PURCHASE))
            self.assertTrue(relations.link(con, "demo", PURCHASE, "related_to", EDITOR, note="Shared data"))
            self.assertTrue(relations.link(con, "demo", CONTRACT, "depends_on", EDITOR))
            self.assert_code("name_not_found", relations.link, con, "demo", EDITOR, "related_to", "Foreign")
            self.assert_code("invalid_input", relations.link, con, "demo", EDITOR, "related_to", EDITOR)
            con.execute("UPDATE nodes SET reviewed_at = 'time' WHERE type = 'Concept'")
            self.assertFalse(relations.link(con, "demo", EDITOR, "depends_on", CONTRACT))
            self.assertFalse(relations.link(con, "demo", EDITOR, "related_to", PURCHASE, note="Shared data"))
            self.assertEqual(nodes.lookup_name(con, "demo", CONTRACT)["reviewed_at"], "time")
            nodes.rename_node(con, "demo", EDITOR, "Payment Authoring")

        with Store(self.store.data_dir).transaction(write=True) as con:
            edges = relations.list_relations(con, "demo", "Payment Authoring")
            self.assertEqual([edge["direction"] for edge in edges], ["outgoing", "incoming", "undirected"])
            self.assertEqual(edges[2]["note"], "Shared data")
            self.assertEqual(set(edges[0]), {"name", "type", "summary", "note", "relation", "direction"})
            self.assertEqual(relations.list_relations(con, "demo", CONTRACT)[1]["name"], "Payment Authoring")
            relations.unlink(con, "demo", PURCHASE, "related_to", "Payment Authoring")
            self.assert_code("relation_not_found", relations.unlink, con, "demo", "Payment Authoring", "related_to", PURCHASE)
            self.assertIsNone(nodes.lookup_name(con, "demo", PURCHASE)["reviewed_at"])
            self.assertEqual(nodes.lookup_name(con, "demo", CONTRACT)["reviewed_at"], "time")

    def test_shared_sources_baselines_missing_files_and_rollback(self):
        content = (self.root / UI).read_bytes()
        with self.store.transaction(write=True) as con:
            self.assertTrue(sources.map_source(con, "demo", self.paths, EDITOR, UI, roles=["implementation"],
                                              symbols=["editPayment", "editPayment"]))
            self.assertTrue(sources.map_source(con, "demo", self.paths, CONTRACT, WORLD,
                                              roles=["documentation", "contract", "contract"], note="Definition"))
            self.assertTrue(sources.map_source(con, "demo", self.paths, PURCHASE, WORLD,
                                              roles=["consumer"], note="Consumption"))
            self.assert_code("invalid_input", sources.map_source, con, "demo", self.paths, "Content", UI,
                             roles=["contract"])
            self.assert_code("path_outside", sources.map_source, con, "demo", self.paths, PURCHASE, "../other/" + UI,
                             roles=["contract"])
            self.assert_code("invalid_input", sources.map_source, con, "demo", self.paths, EDITOR, UI, roles=[])
            self.assert_code("invalid_input", sources.map_source, con, "demo", self.paths, EDITOR, UI, symbols=[""])
            con.execute("UPDATE nodes SET reviewed_at = 'time' WHERE type = 'Concept'")
            con.execute("UPDATE sources SET review_digest = 'baseline'")
            self.assertFalse(sources.map_source(con, "demo", self.paths, EDITOR, UI, symbols=["editPayment"]))
            self.assertEqual(nodes.lookup_name(con, "demo", EDITOR)["reviewed_at"], "time")

        self.assertEqual((self.root / UI).read_bytes(), content)
        (self.root / WORLD).unlink()
        with self.assertRaisesRegex(RuntimeError, "rollback"):
            with self.store.transaction(write=True) as con:
                sources.unmap_source(con, "demo", PURCHASE, WORLD)
                raise RuntimeError("rollback")
        with Store(self.store.data_dir).transaction(write=True) as con:
            shared = sources.list_mapped_nodes(con, "demo", WORLD)
            self.assertEqual([item["name"] for item in shared], [CONTRACT, PURCHASE])
            self.assertEqual(shared[0]["roles"], ["contract", "documentation"])
            self.assertEqual(sources.list_mapped_nodes(con, "other", WORLD), [])
            self.assertTrue(sources.map_source(con, "demo", self.paths, CONTRACT, WORLD, note="Updated"))
            self.assertIsNone(nodes.lookup_name(con, "demo", CONTRACT)["reviewed_at"])
            digest = con.execute("SELECT review_digest FROM sources WHERE path = ? AND note = 'Updated'", (WORLD,))
            self.assertEqual(digest.fetchone()[0], "baseline")
            sources.unmap_source(con, "demo", PURCHASE, WORLD)
            nodes.rename_node(con, "demo", EDITOR, "Payment Authoring")
            self.assertEqual(sources.list_sources(con, "demo", "Payment Authoring"),
                             [{"path": UI, "roles": ["implementation"], "symbols": ["editPayment"], "note": ""}])
            self.assertEqual(len(sources.list_mapped_nodes(con, "demo", WORLD)), 1)
        self.assertEqual((self.root / UI).read_bytes(), content)
