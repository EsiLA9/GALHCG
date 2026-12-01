import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from project_preview.codegraph.paths import ProjectPaths, stored_file_path
from project_preview.codegraph.projects import Projects
from project_preview.codegraph.store import CodeGraphError, Store


class CodeGraphProjectTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.data_dir = self.base / "new-db"
        self.demo = self.base / "demo"
        self.demo2 = self.base / "demo2"
        for root in (self.demo, self.demo2):
            (root / "src").mkdir(parents=True)
            (root / "src" / "Sample.txt").write_text(root.name, encoding="utf-8")

    def command(self, *arguments, data_dir=None):
        return subprocess.run(
            [sys.executable, "-m", "project_preview.codegraph.cli",
             "--data-dir", str(data_dir or self.data_dir), "project", *arguments],
            capture_output=True, check=False, encoding="utf-8",
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )

    def cli(self, *arguments):
        result = self.command(*arguments)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_cli_restart_and_direct_read_without_a_graph(self):
        metadata = self.demo / ".galhcg"
        metadata.mkdir()
        for filename in ("project.toml", "glossary.toml"):
            (metadata / filename).write_text("ignored runtime configuration", encoding="utf-8")
        self.assertEqual(self.cli("list"), [])
        arguments = ("add", "--id", "demo", "--root", str(self.demo), "--name", "DemoGame")
        self.assertEqual(self.cli(*arguments)["revision"], 0)
        self.assertNotEqual(self.command(*arguments).returncode, 0)
        self.cli("add", "--id", "demo2", "--root", str(self.demo2), "--name", "DemoGame 2")
        self.assertEqual([project["project_id"] for project in self.cli("list")], ["demo", "demo2"])

        projects = Projects(Store(self.data_dir))
        paths = ProjectPaths(projects)
        for root in (self.demo, self.demo2):
            self.assertEqual(projects.match(root / "src")["project_id"], root.name)
            result = paths.read_file(root.name, "src/Sample.txt")
            self.assertEqual(result["lines"][0]["content"], root.name)
        with self.assertRaisesRegex(CodeGraphError, "工作目录") as failure:
            projects.match(self.base)
        self.assertEqual(failure.exception.code, "unregistered_workspace")
        self.assertEqual(paths.read_file("demo", ".galhcg/project.toml")["lines"][0]["content"],
                         "ignored runtime configuration")
        (metadata / "project.toml").write_text("summary = 'changed on disk'", encoding="utf-8")
        self.assertEqual(self.cli("list")[0]["summary"], "")
        with projects.store.transaction() as connection:
            self.assertEqual(connection.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            for table in ("nodes", "relations", "sources"):
                self.assertEqual(connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)
        self.assertNotEqual(self.command("remove", "--id", "demo").returncode, 0)
        with projects.store.transaction(write=True) as connection:
            connection.execute(
                "INSERT INTO nodes(project_id, type, name, name_key, summary) "
                "VALUES ('demo', 'Module', 'Content', 'content', 'Data contracts')"
            )
        self.cli("remove", "--id", "demo", "--confirm")
        self.assertEqual(self.cli("list")[0]["project_id"], "demo2")
        with projects.store.transaction() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM nodes").fetchone()[0], 0)
        self.assertTrue((self.demo / "src" / "Sample.txt").exists())

    def test_permissions_overlap_revision_and_offline_files(self):
        projects = Projects(Store(self.data_dir))
        for slug, root in (("Demo", self.demo), ("nested", self.data_dir)):
            with self.assertRaises(CodeGraphError):
                projects.add(slug, root, "Invalid")
        overlapping = self.demo / "uncreated-db"
        failed = self.command("add", "--id", "demo", "--root", str(self.demo), "--name", "Demo",
                              data_dir=overlapping)
        self.assertNotEqual(failed.returncode, 0)
        self.assertFalse(overlapping.exists())
        projects.add("demo", self.demo, "Demo", excludes=["a" * 512])
        with self.assertRaises(CodeGraphError):
            projects.add("nested", self.demo / "src", "Nested")
        with self.assertRaises(CodeGraphError):
            projects.update("demo", excludes=["x"] * 33)
        self.assertEqual(projects.update("demo", name="Demo")["revision"], 0)
        self.assertEqual(self.cli("update", "--id", "demo", "--clear-excludes")["revision"], 1)
        self.assertEqual(projects.update("demo", excludes=[])["revision"], 1)
        projects.add("demo2", self.demo2, "Demo 2")
        restricted = Projects(Store(self.data_dir), allowed_roots=(self.demo2,))
        self.assertEqual([item["project_id"] for item in restricted.list()], ["demo2"])
        with self.assertRaises(CodeGraphError) as failure:
            restricted.get("demo")
        self.assertEqual(failure.exception.code, "unknown_project")
        self.demo.rename(self.base / "offline")
        self.assertEqual(projects.get("demo")["revision"], 1)
        with self.assertRaises(CodeGraphError) as failure:
            ProjectPaths(projects).read_file("demo", "src/Sample.txt")
        self.assertEqual(failure.exception.code, "root_unavailable")

    def test_ignored_noncanonical_and_missing_paths(self):
        projects = Projects(Store(self.data_dir))
        projects.add("demo", self.demo, "Demo", excludes=["excluded.txt"])
        paths = ProjectPaths(projects)
        (self.demo / ".gitignore").write_text("hidden.txt\n", encoding="utf-8")
        for name in ("hidden.txt", "excluded.txt"):
            (self.demo / name).touch()
        cases = {
            "../demo2/src/Sample.txt": "path_outside",
            str(self.demo2 / "src" / "Sample.txt"): "path_outside",
            "src/Sample.txt:stream": "path_outside",
            "src": "path_type",
            "missing.txt": "path_missing",
            "hidden.txt": "path_excluded",
            "excluded.txt": "path_excluded",
        }
        for path, code in cases.items():
            with self.subTest(path=path), self.assertRaises(CodeGraphError) as failure:
                paths.read_file("demo", path)
            self.assertEqual(failure.exception.code, code)
        self.assertEqual(paths.resolve("demo", "src", directory=True)[0], "src")
        if os.name == "nt":
            self.assertEqual(paths.resolve("demo", r"src\sample.txt")[0], "src/Sample.txt")
        self.assertEqual(stored_file_path("src/removed.txt"), "src/removed.txt")
        with self.assertRaises(CodeGraphError):
            stored_file_path("../outside.txt")

    @unittest.skipUnless(os.name == "nt", "Windows directory junction integration")
    def test_junction_cannot_be_registered_or_used_for_reads(self):
        projects = Projects(Store(self.data_dir))
        projects.add("demo", self.demo, "Demo")
        link = self.demo / "linked"
        result = subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(self.demo2)],
                                capture_output=True)
        if result.returncode:
            self.skipTest("本机无法创建目录联接")
        self.addCleanup(link.rmdir)
        with self.assertRaises(CodeGraphError) as failure:
            ProjectPaths(projects).read_file("demo", "linked/src/Sample.txt")
        self.assertEqual(failure.exception.code, "path_outside")
        with self.assertRaises(CodeGraphError):
            projects.add("junction", link, "Junction")

    def test_old_unknown_and_empty_files_are_rejected_unchanged(self):
        self.data_dir.mkdir()
        database = self.data_dir / "codegraph.sqlite3"
        for content in (b"", b"not sqlite"):
            with self.subTest(content=content):
                database.write_bytes(content)
                self.assert_old_database_untouched(database)
        database.unlink()
        connection = sqlite3.connect(database)
        try:
            connection.executescript("CREATE TABLE schema_meta(version INTEGER); PRAGMA user_version=1;")
        finally:
            connection.close()
        self.assert_old_database_untouched(database)

    def assert_old_database_untouched(self, database):
        before = hashlib.sha256(database.read_bytes()).digest()
        with self.assertRaises(CodeGraphError) as failure:
            Store(self.data_dir)
        self.assertEqual(failure.exception.code, "unsupported_database")
        self.assertEqual(hashlib.sha256(database.read_bytes()).digest(), before)
        self.assertEqual(list(self.data_dir.iterdir()), [database])
