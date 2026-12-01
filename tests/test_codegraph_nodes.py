import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

from project_preview.codegraph import nodes
from project_preview.codegraph.projects import Projects
from project_preview.codegraph.store import CodeGraphError, Store


class CodeGraphNodeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name).resolve()
        self.store = Store(base / "data")
        self.projects = Projects(self.store)
        for project_id in ("demo", "demo2"):
            root = base / project_id
            root.mkdir()
            self.projects.add(project_id, root, project_id)

    def assert_code(self, code, operation, *args, **kwargs):
        with self.assertRaises(CodeGraphError) as failure:
            operation(*args, **kwargs)
        self.assertEqual(failure.exception.code, code)

    def create(self, connection, name, *, kind="Module", parent=None, aliases=None, project="demo"):
        return nodes.create_node(
            connection, project, name=name, node_type=kind, summary="Node responsibility.",
            parent=parent, aliases=aliases,
        )

    def test_formal_names_and_shared_alias_contexts(self):
        with self.store.transaction(write=True) as connection:
            root = self.create(connection, " Story Editor ")
            self.assertEqual(nodes.lookup_name(connection, "demo", "ＳＴＯＲＹ　   editor")["node_id"], root)
            self.assertEqual(nodes.lookup_name(connection, "demo", "story editor")["name"], "Story Editor")
            self.assert_code("name_conflict", self.create, connection, "story  editor", kind="Concept",
                             parent="Story Editor")
            self.create(connection, "story editor", project="demo2")
            self.create(connection, "Definition Editing", kind="Concept", parent="Story Editor",
                        aliases=[{"text": "保存", "note": "作者提交副本"}, {"text": "文件修改"}])
            self.create(connection, "Game Save", kind="Concept", parent="Story Editor",
                        aliases=[{"text": "保存", "note": "玩家保存进度"}])
            self.create(connection, "保存")
            self.assertEqual(nodes.lookup_name(connection, "demo", "保存")["type"], "Module")
            self.assert_code("name_not_found", nodes.lookup_name, connection, "demo", "文件修改")
            self.assert_code("invalid_input", nodes.update_node, connection, "demo", "Definition Editing",
                             aliases=[{"text": "ＳＡＶＥ"}, {"text": "Save"}])
            self.assert_code("name_conflict", nodes.update_node, connection, "demo", "Definition Editing",
                             aliases=[{"text": "Ｄｅｆｉｎｉｔｉｏｎ　Editing"}])
            self.assert_code("name_conflict", nodes.rename_node, connection, "demo", "Definition Editing",
                             "文件修改")
            for invalid in ("has\nnewline", "has\x00NUL", "has\u2028separator", "has\tspecial space"):
                self.assert_code("invalid_input", self.create, connection, invalid)

            connection.execute("UPDATE nodes SET reviewed_at = '2026-12-01T00:00:00Z' WHERE type = 'Concept'")
            self.assertFalse(nodes.update_node(connection, "demo", "Definition Editing",
                                               aliases=[{"text": "保存", "note": "作者提交副本"}, {"text": "文件修改"}]))
            self.assertIsNotNone(nodes.lookup_name(connection, "demo", "Definition Editing")["reviewed_at"])
            self.assertTrue(nodes.update_node(connection, "demo", "Definition Editing",
                                              aliases=[{"text": "保存", "note": "提交文本修改"}, {"text": "文件修改"}]))
            self.assertIsNone(nodes.lookup_name(connection, "demo", "Definition Editing")["reviewed_at"])
            game = nodes.lookup_name(connection, "demo", "Game Save")
            self.assertIsNotNone(game["reviewed_at"])
            self.assertEqual(json.loads(game["aliases_json"]), [{"text": "保存", "note": "玩家保存进度"}])

        restarted = Store(self.store.data_dir)
        with restarted.transaction() as connection:
            row = nodes.lookup_name(connection, "demo", "Definition Editing")
            self.assertEqual(json.loads(row["aliases_json"])[0], {"text": "保存", "note": "提交文本修改"})
            self.assertEqual(self.projects.get("demo")["revision"], 0)

    def test_tree_scope_move_rename_and_delete(self):
        with self.store.transaction(write=True) as connection:
            authoring = self.create(connection, "Authoring")
            content = self.create(connection, "Content")
            work = self.create(connection, "Working Copy", parent="Authoring", aliases=[{"text": "工作区"}])
            self.create(connection, "Z Module", parent="Working Copy")
            concept = self.create(connection, "Save", kind="Concept", parent="Working Copy")
            child = self.create(connection, "A Child", kind="Concept", parent="Save")
            foreign = self.create(connection, "Foreign Module", project="demo2")
            for kind, parent in (("Concept", None), ("Module", "Save"), ("Concept", "Foreign Module")):
                self.assert_code("invalid_parent", self.create, connection, "Invalid", kind=kind, parent=parent)
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("UPDATE nodes SET parent_id = ? WHERE node_id = ?", (foreign, work))
            self.assert_code("contains_cycle", nodes.move_node, connection, "demo", "Authoring", "Z Module")
            self.assert_code("contains_cycle", nodes.move_node, connection, "demo", "Save", "Save")
            self.assertFalse(nodes.move_node(connection, "demo", "Working Copy", "Authoring"))
            connection.execute("UPDATE nodes SET reviewed_at = '2026-12-01T00:00:00Z' WHERE type = 'Concept'")
            self.assertFalse(nodes.move_node(connection, "demo", "Save", "Working Copy"))
            self.assertIsNotNone(nodes.lookup_name(connection, "demo", "Save")["reviewed_at"])
            self.assertTrue(nodes.move_node(connection, "demo", "Save", "Authoring"))
            self.assertTrue(nodes.move_node(connection, "demo", "Save", "Working Copy"))
            self.assertIsNone(nodes.lookup_name(connection, "demo", "Save")["reviewed_at"])
            self.assertIsNotNone(nodes.lookup_name(connection, "demo", "A Child")["reviewed_at"])

            self.assertTrue(nodes.rename_node(connection, "demo", "Working Copy", "Working Model"))
            self.assertTrue(nodes.move_node(connection, "demo", "Working Model", "Content"))
            self.assert_code("name_not_found", nodes.lookup_name, connection, "demo", "Working Copy")
            moved = nodes.lookup_name(connection, "demo", "Working Model")
            self.assertEqual((moved["node_id"], moved["parent_id"]), (work, content))
            self.assertEqual(json.loads(moved["aliases_json"]), [{"text": "工作区"}])
            self.assertEqual(nodes.lookup_name(connection, "demo", "Save")["node_id"], concept)
            self.assertEqual([row["name"] for row in nodes.ancestors(connection, "demo", child)],
                             ["Content", "Working Model", "Save"])
            self.assertEqual([row["name"] for row in nodes.list_children(connection, "demo", work)],
                             ["Save", "Z Module"])
            self.assertEqual([row["name"] for row in nodes.descendants(connection, "demo", work)],
                             ["A Child", "Save", "Z Module"])
            self.assertEqual(nodes.ancestors(connection, "demo", foreign), [])
            self.assertEqual(nodes.descendants(connection, "demo2", work), [])
            self.assertEqual(nodes.list_children(connection, "demo", authoring), [])
            self.assert_code("scope_too_large", nodes.descendants, connection, "demo", work, max_nodes=2)

            self.assert_code("non_leaf", nodes.delete_node, connection, "demo", "Working Model")
            scope = nodes.deletion_scope(connection, "demo", "Working Model", recursive=True)
            self.assertEqual([row["name"] for row in scope], ["Working Model", "A Child", "Save", "Z Module"])
            self.assertEqual(nodes.delete_node(connection, "demo", "Working Model", recursive=True),
                             ["Working Model", "A Child", "Save", "Z Module"])
            self.assertEqual([row["name"] for row in nodes.list_children(connection, "demo", None)],
                             ["Authoring", "Content"])
            self.assertEqual(nodes.lookup_name(connection, "demo2", "Foreign Module")["node_id"], foreign)

    def test_caller_rollback_and_deep_tree_delete(self):
        with self.assertRaisesRegex(RuntimeError, "rollback"):
            with self.store.transaction(write=True) as connection:
                self.create(connection, "Draft")
                raise RuntimeError("rollback")
        with self.store.transaction(write=True) as connection:
            self.assert_code("name_not_found", nodes.lookup_name, connection, "demo", "Draft")
            root = self.create(connection, "Root")
            parent = root
            for index in range(1001):
                name = f"Node {index:04d}"
                cursor = connection.execute(
                    "INSERT INTO nodes (project_id, type, name, name_key, parent_id, summary) "
                    "VALUES ('demo', 'Module', ?, ?, ?, 'Deep test')",
                    (name, nodes.name_key(name), parent),
                )
                parent = cursor.lastrowid
            self.assert_code("contains_cycle", nodes.move_node, connection, "demo", "Root", name)
            self.assertEqual(len(nodes.ancestors(connection, "demo", parent)), 1001)
            connection.execute("SAVEPOINT before_delete")
            self.assertEqual(len(nodes.delete_node(connection, "demo", "Root", recursive=True)), 1002)
            connection.execute("ROLLBACK TO before_delete")
            connection.execute("RELEASE before_delete")
        self.projects.remove("demo", confirm=True)
        self.assertEqual([project["project_id"] for project in self.projects.list()], ["demo2"])

    def test_concurrent_writers_share_the_database_unique_constraint(self):
        ready = Barrier(2)

        def write(name):
            store = Store(self.store.data_dir)
            ready.wait(timeout=5)
            try:
                with store.transaction(write=True) as connection:
                    self.create(connection, name)
            except CodeGraphError as failure:
                return failure.code
            return "created"

        with ThreadPoolExecutor(max_workers=2) as executor:
            self.assertCountEqual(executor.map(write, ["Story Editor", "Ｓｔｏｒｙ  editor"]),
                                  ["created", "name_conflict"])
        with self.store.transaction() as connection:
            self.assertEqual(len(nodes.list_children(connection, "demo", None)), 1)
