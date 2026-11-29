"""Shared bounded, read-only SQLite helpers for maintenance planning tools."""
from __future__ import annotations

from project_preview.response_profile import output_json_size

import hashlib
import json
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Iterator


MAX_READ_SECONDS = 2.0
MAX_READ_ROWS = 100_000
MAX_READ_BYTES = 16 * 1024 * 1024
MAX_SQL_STEPS = 5_000_000
MAX_OUTPUT_BYTES = 48_000
MAX_CURSOR_CHARS = 8_192


class ReadBudgetExceeded(RuntimeError):
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


class CursorTooLarge(ValueError):
    pass


def _row_size(value: dict[str, Any]) -> int:
    safe = {
        key: (f"<bytes:{len(item)}>" if isinstance(item, bytes) else item)
        for key, item in value.items()
    }
    try:
        return len(json.dumps(safe, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    except (TypeError, ValueError):
        return MAX_READ_BYTES + 1


@dataclass
class ReadSnapshot:
    connection: sqlite3.Connection
    project_id: str
    project: dict[str, Any]
    secret: bytes
    started: float
    rows_read: int = 0
    bytes_read: int = 0
    sql_steps: int = 0
    baseline_value: dict[str, Any] | None = None
    baseline_rows: dict[str, list[dict[str, Any]]] | None = None

    def remaining_ms(self) -> int:
        return max(0, int((MAX_READ_SECONDS - (time.perf_counter() - self.started)) * 1000))

    def check(self) -> None:
        elapsed = time.perf_counter() - self.started
        if elapsed >= MAX_READ_SECONDS:
            raise ReadBudgetExceeded("time_budget")
        if self.rows_read > MAX_READ_ROWS:
            raise ReadBudgetExceeded("row_budget")
        if self.bytes_read > MAX_READ_BYTES:
            raise ReadBudgetExceeded("byte_budget")
        if self.sql_steps > MAX_SQL_STEPS:
            raise ReadBudgetExceeded("sql_step_budget")

    def iter_checked(self, values: Any, *, interval: int = 64) -> Iterator[Any]:
        """Iterate Python-side snapshot work under the same elapsed-time budget."""
        self.check()
        for index, value in enumerate(values):
            if index % interval == 0:
                self.check()
            yield value
        self.check()

    def progress(self) -> int:
        self.sql_steps += 1_000
        try:
            self.check()
        except ReadBudgetExceeded:
            return 1
        return 0

    def read_rows(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        self.check()
        self.connection.execute(f"PRAGMA busy_timeout = {self.remaining_ms()}")
        result: list[dict[str, Any]] = []
        for raw in self.connection.execute(sql, params):
            item = dict(raw)
            self.rows_read += 1
            self.bytes_read += _row_size(item)
            self.check()
            result.append(item)
        self.check()
        return result

    def read_one(self, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
        self.check()
        self.connection.execute(f"PRAGMA busy_timeout = {self.remaining_ms()}")
        raw = self.connection.execute(sql, params).fetchone()
        if raw is None:
            return None
        item = dict(raw)
        self.rows_read += 1
        self.bytes_read += _row_size(item)
        self.check()
        return item

    def baseline(self) -> tuple[dict[str, Any], dict[str, list[dict[str, Any]]]]:
        if self.baseline_value is not None and self.baseline_rows is not None:
            return self.baseline_value, self.baseline_rows

        domains: tuple[tuple[str, str], ...] = (
            ("files", "SELECT path,type,size,mtime_ns,indexed_at,node_id FROM files WHERE project_id=? ORDER BY path"),
            ("refresh_runs", "SELECT refresh_id,scope,filters_json,status,started_at,finished_at FROM refresh_runs WHERE project_id=? ORDER BY started_at,refresh_id"),
            ("node_evidence", "SELECT node_id,file_path,version_token,created_at,captured_mtime_ns,captured_size FROM node_evidence WHERE project_id=? ORDER BY node_id,file_path"),
            ("edge_evidence", "SELECT edge_id,file_path,version_token,created_at,captured_mtime_ns,captured_size FROM edge_evidence WHERE project_id=? ORDER BY edge_id,file_path"),
            ("node_freshness", "SELECT node_id,status,observed_at,stale_paths_json,checked_files,total_files,bytes_hashed,reason FROM node_freshness WHERE project_id=? ORDER BY node_id"),
            ("edge_freshness", "SELECT edge_id,status,observed_at,stale_paths_json,checked_files,total_files,bytes_hashed,reason FROM edge_freshness WHERE project_id=? ORDER BY edge_id"),
        )
        digest = hashlib.sha256()
        snapshot_rows: dict[str, list[dict[str, Any]]] = {}
        for name, sql in domains:
            rows = self.read_rows(sql, (self.project_id,))
            snapshot_rows[name] = rows
            digest.update(name.encode("ascii"))
            digest.update(b"\0")
            for row in self.iter_checked(rows):
                digest.update(json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))
                digest.update(b"\n")
            digest.update(b"\0")

        scope_raw = str(self.project.get("scope_presets_json") or "{}")
        scope_hash = hashlib.sha256(scope_raw.encode("utf-8")).hexdigest()
        baseline = {
            "map_revision": self.project["map_revision"],
            "manifest_evidence_token": digest.hexdigest(),
            "root_key": self.project["root_key"],
            "scope_presets_hash": scope_hash,
        }
        self.baseline_value = baseline
        self.baseline_rows = snapshot_rows
        return baseline, snapshot_rows


@contextmanager
def open_read_snapshot(semantic: Any, project_id: str) -> Iterator[ReadSnapshot]:
    """Open one SQLite read transaction with bounded lock, VM, row, byte, and time work."""
    started = time.perf_counter()
    with semantic.store._connection() as connection:
        connection.execute("PRAGMA query_only = ON")
        snapshot = ReadSnapshot(
            connection=connection,
            project_id=project_id,
            project={},
            secret=b"",
            started=started,
        )
        connection.execute(f"PRAGMA busy_timeout = {snapshot.remaining_ms()}")
        connection.set_progress_handler(snapshot.progress, 1_000)
        connection.execute("BEGIN")
        metadata = snapshot.read_one("SELECT version_secret FROM map_metadata WHERE singleton=1")
        if metadata is None:
            yield None  # type: ignore[misc]
            return
        snapshot.secret = bytes(metadata["version_secret"])
        project_row = snapshot.read_one(
            "SELECT root_key,map_revision,scope_presets_json FROM projects WHERE project_id=?",
            (project_id,),
        )
        if project_row is None:
            yield None  # type: ignore[misc]
            return
        snapshot.project = project_row
        try:
            snapshot.check()
            yield snapshot
        finally:
            connection.set_progress_handler(None, 0)


def cursor_from(semantic: Any, snapshot: ReadSnapshot, *, kind: str, payload: dict[str, Any]) -> str:
    cursor = semantic._make_signed_cursor(
        snapshot.secret,
        {"kind": kind, "project_id": snapshot.project_id, **payload},
    )
    if len(cursor) > MAX_CURSOR_CHARS:
        raise CursorTooLarge(f"续读游标超过 {MAX_CURSOR_CHARS} 字符；请缩小路径/范围输入后重试。")
    return cursor


def decode_cursor(semantic: Any, snapshot: ReadSnapshot, cursor: str, *, kind: str) -> dict[str, Any] | None:
    if not isinstance(cursor, str) or not cursor or len(cursor) > MAX_CURSOR_CHARS:
        return None
    value = semantic._read_signed_cursor(snapshot.secret, cursor)
    if value is None or value.get("kind") != kind or value.get("project_id") != snapshot.project_id:
        return None
    return value


def json_size(value: Any) -> int:
    return output_json_size(value)


def query_budget_error(project_id: str, reason: str) -> dict[str, Any]:
    return {
        "ok": False,
        "project_id": project_id,
        "error": "maintenance_query_budget_exceeded",
        "message": "只读维护查询达到行数、字节、SQLite 指令或时间预算；请缩小范围后重试。",
        "complete": False,
        "truncated": True,
        "stop_reason": reason,
        "totals_exact": False,
    }
