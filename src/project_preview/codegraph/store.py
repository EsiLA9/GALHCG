from __future__ import annotations

import os
import sqlite3
import stat
from contextlib import contextmanager
from pathlib import Path


class CodeGraphError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _schema(connection: sqlite3.Connection) -> tuple[int, list[tuple]]:
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    objects = connection.execute(
        "SELECT type, name, sql FROM sqlite_schema "
        "WHERE substr(name, 1, 7) <> 'sqlite_' ORDER BY type, name"
    )
    return version, [tuple(row) for row in objects]


class Store:
    @staticmethod
    def default_data_dir() -> Path:
        override = os.environ.get("GALHCG_DATA_DIR")
        return Path(override) if override else Path.home() / ".galhcg-codegraph"

    def __init__(self, data_dir: Path) -> None:
        if not data_dir.is_absolute():
            raise CodeGraphError("invalid_input", "数据目录必须是绝对路径。")
        self.data_dir = data_dir.resolve()
        self.path = self.data_dir / "codegraph.sqlite3"
        script = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
        reference = sqlite3.connect(":memory:")
        try:
            reference.executescript(script)
            self._expected_schema = _schema(reference)
        finally:
            reference.close()

        self.data_dir.mkdir(parents=True, exist_ok=True)
        try:
            info = self.path.lstat()
        except FileNotFoundError:
            if (self.data_dir / "project-preview.sqlite3").exists():
                raise CodeGraphError("unsupported_database", "请为 CodeGraph 使用独立的数据目录。")
            new_database = True
        else:
            new_database = False
            if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                raise CodeGraphError("unsupported_database", "数据库路径必须是普通文件。")
        with self._connection(mode="rwc" if new_database else "ro") as connection:
            connection.execute("BEGIN IMMEDIATE" if new_database else "BEGIN")
            if new_database and _schema(connection) == (0, []) and self.path.stat().st_size == 0:
                # Keep creation and the version marker in the same transaction.
                for statement in script.split(";"):
                    if statement.strip():
                        connection.execute(statement)
            self._verify_schema(connection)

    def _verify_schema(self, connection: sqlite3.Connection) -> None:
        if _schema(connection) != self._expected_schema:
            raise CodeGraphError("unsupported_database", "数据库格式与 Unified CodeGraph schema 不匹配。")

    @contextmanager
    def _connection(self, *, mode: str):
        connection = None
        try:
            connection = sqlite3.connect(f"{self.path.as_uri()}?mode={mode}", uri=True, timeout=5.0)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            with connection:
                yield connection
        except sqlite3.Error as exc:
            error_code = getattr(exc, "sqlite_errorcode", 0) & 0xff
            if error_code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise CodeGraphError("busy", "数据库正忙，请重试。") from exc
            if error_code in (sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_CORRUPT):
                raise CodeGraphError("unsupported_database", "无法识别数据库格式。") from exc
            raise
        finally:
            if connection is not None:
                connection.close()

    @contextmanager
    def transaction(self, *, write: bool = False):
        with self._connection(mode="rw" if write else "ro") as connection:
            connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            self._verify_schema(connection)
            yield connection
