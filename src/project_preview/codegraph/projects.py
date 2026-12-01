from __future__ import annotations

import json
import re
from pathlib import Path
from sqlite3 import Connection, Row

from ..filesystem import ProjectFiles, ProjectSetupError
from ..registration import RegistrationError, canonical_workspace_root, is_within, paths_overlap
from .nodes import delete_project_nodes
from .store import CodeGraphError, Store


def _project_id(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", value):
        raise CodeGraphError("invalid_input", "项目 ID 必须是 1–64 个字符的小写 ASCII slug。")
    return value


def _root(value: str | Path) -> Path:
    try:
        return canonical_workspace_root(value)
    except RegistrationError as exc:
        raise CodeGraphError("invalid_input", str(exc)) from exc


def _settings(name: str, summary: str, excludes: list[str]) -> tuple[str, str, str]:
    if not isinstance(name, str) or not name.strip() or len(name) > 120 or "\x00" in name:
        raise CodeGraphError("invalid_input", "项目显示名必须为 1–120 字符。")
    if not isinstance(summary, str) or len(summary) > 500 or "\x00" in summary:
        raise CodeGraphError("invalid_input", "项目简介最多 500 字符。")
    if not isinstance(excludes, list) or len(excludes) > 32 or any(
        not isinstance(pattern, str) or not pattern or len(pattern) > 512 for pattern in excludes
    ):
        raise CodeGraphError("invalid_input", "最多可提供 32 条排除规则，每条 1–512 字符。")
    try:
        ProjectFiles._compile_extra_excludes(excludes)
    except ProjectSetupError as exc:
        raise CodeGraphError("invalid_input", str(exc)) from exc
    return name.strip(), summary, json.dumps(excludes, ensure_ascii=False)


def _project(row: Row) -> dict:
    project = dict(row)
    project["excludes"] = json.loads(project.pop("excludes_json"))
    return project


class Projects:
    def __init__(self, store: Store, *, allowed_roots: tuple[Path, ...] = ()) -> None:
        self.store = store
        self.allowed_roots = tuple(_root(root) for root in allowed_roots)

    def _allowed(self, root: Path) -> bool:
        return not self.allowed_roots or any(is_within(root, allowed) for allowed in self.allowed_roots)

    def _row(self, connection: Connection, project_id: str) -> Row:
        row = connection.execute(
            "SELECT * FROM projects WHERE project_id = ?", (_project_id(project_id),)
        ).fetchone()
        if row is None or not self._allowed(Path(row["root"])):
            raise CodeGraphError("unknown_project", "未找到允许访问的登记项目。")
        return row

    def list(self, *, connection: Connection | None = None) -> list[dict]:
        if connection is None:
            with self.store.transaction() as active:
                return self.list(connection=active)
        rows = connection.execute("SELECT * FROM projects ORDER BY project_id")
        return [_project(row) for row in rows if self._allowed(Path(row["root"]))]

    def get(self, project_id: str, *, connection: Connection | None = None) -> dict:
        if connection is not None:
            return _project(self._row(connection, project_id))
        with self.store.transaction() as connection:
            return _project(self._row(connection, project_id))

    def match(self, workspace_path: str | Path, *, connection: Connection | None = None) -> dict:
        workspace = _root(workspace_path)
        for project in self.list(connection=connection):
            if is_within(workspace, Path(project["root"])):
                return project
        raise CodeGraphError("unregistered_workspace", "工作目录不属于已登记且允许访问的项目。")

    def add(self, project_id: str, root: str | Path, name: str, *, summary: str = "",
            excludes: list[str] | None = None) -> dict:
        _project_id(project_id)
        root = _root(root)
        if not self._allowed(root) or paths_overlap(root, self.store.data_dir):
            raise CodeGraphError("invalid_input", "项目根越出允许范围或与数据目录重叠。")
        settings = _settings(name, summary, [] if excludes is None else excludes)
        with self.store.transaction(write=True) as connection:
            for row in connection.execute("SELECT project_id, root FROM projects"):
                if row["project_id"] == project_id or paths_overlap(root, Path(row["root"])):
                    raise CodeGraphError("invalid_input", "项目 ID 已登记或项目根有重叠。")
            connection.execute(
                "INSERT INTO projects(project_id, root, name, summary, excludes_json) VALUES (?, ?, ?, ?, ?)",
                (project_id, str(root), *settings),
            )
            return _project(self._row(connection, project_id))

    def update(self, project_id: str, *, name: str | None = None, summary: str | None = None,
               excludes: list[str] | None = None) -> dict:
        with self.store.transaction(write=True) as connection:
            row = self._row(connection, project_id)
            settings = _settings(
                row["name"] if name is None else name,
                row["summary"] if summary is None else summary,
                json.loads(row["excludes_json"]) if excludes is None else excludes,
            )
            if settings != (row["name"], row["summary"], row["excludes_json"]):
                connection.execute(
                    "UPDATE projects SET name=?, summary=?, excludes_json=?, revision=revision+1 WHERE project_id=?",
                    (*settings, project_id),
                )
                row = self._row(connection, project_id)
            return _project(row)

    def remove(self, project_id: str, *, confirm: bool = False) -> None:
        if confirm is not True:
            raise CodeGraphError("invalid_input", "删除登记需要显式确认。")
        with self.store.transaction(write=True) as connection:
            self._row(connection, project_id)
            delete_project_nodes(connection, project_id)
            connection.execute("DELETE FROM projects WHERE project_id = ?", (project_id,))
