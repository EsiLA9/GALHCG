from __future__ import annotations

import stat
from pathlib import Path
from sqlite3 import Connection

from ..filesystem import ProjectFiles, ProjectSetupError, ToolFailure
from ..registration import RegistrationError, canonical_workspace_root
from .projects import Projects
from .store import CodeGraphError


_PATH_ERRORS = {
    "invalid_path": "path_outside",
    "path_escape": "path_outside",
    "link_disallowed": "path_outside",
    "path_alias_disallowed": "path_outside",
    "ignored": "path_excluded",
    "not_found": "path_missing",
    "not_file": "path_type",
    "binary": "binary_file",
    "unsupported_encoding": "invalid_encoding",
    "invalid_input": "invalid_input",
    "output_limit": "output_budget",
}


def _path_error(code: str, message: str) -> CodeGraphError:
    return CodeGraphError(_PATH_ERRORS.get(code, "path_unreadable"), message)


def normalize_file_path(path: str) -> str:
    try:
        return ProjectFiles._normalise_relative(path, allow_root=False)
    except ToolFailure as exc:
        raise _path_error(exc.code, exc.message) from exc


def stored_file_path(path: str) -> str:
    """Validate the canonical spelling of a stored mapping, even after file removal."""
    relative = normalize_file_path(path)
    if relative != path:
        raise CodeGraphError("path_outside", "已存映射路径必须使用规范相对路径。")
    return relative


class ProjectPaths:
    def __init__(self, projects: Projects) -> None:
        self.projects = projects

    def files(self, project_id: str, connection: Connection | None = None) -> ProjectFiles:
        project = self.projects.get(project_id, connection=connection)
        root = Path(project["root"])
        try:
            if canonical_workspace_root(root) != root:
                raise CodeGraphError("root_unavailable", "登记根已不可用。")
            return ProjectFiles(root, project["excludes"])
        except (RegistrationError, ProjectSetupError) as exc:
            raise CodeGraphError("root_unavailable", str(exc)) from exc

    def resolve(
        self, project_id: str, path: str, *, directory: bool = False, connection: Connection | None = None
    ) -> tuple[str, Path]:
        return resolve_path(self.files(project_id, connection), path, directory=directory)

    def read_file(self, project_id: str, path: str) -> dict:
        """Read a bounded text preview without a mapping, scan or content hash."""
        result = self.files(project_id).preview(path=path)
        if not result["ok"]:
            raise _path_error(result["error"], result["message"])
        return result


def resolve_path(files: ProjectFiles, path: str, *, directory: bool = False) -> tuple[str, Path]:
    try:
        relative, absolute = files._path_for(path, allow_root=directory)
        mode = absolute.lstat().st_mode
        expected = stat.S_ISDIR if directory else stat.S_ISREG
        if not expected(mode):
            raise CodeGraphError("path_type", "路径的文件类型与操作不符。")
        if files._is_ignored(relative, is_dir=directory):
            raise CodeGraphError("path_excluded", "路径已被项目忽略规则排除。")
        return relative, absolute
    except ToolFailure as exc:
        raise _path_error(exc.code, exc.message) from exc
    except FileNotFoundError as exc:
        raise CodeGraphError("path_missing", "路径已不存在。") from exc
    except OSError as exc:
        raise CodeGraphError("path_unreadable", "无法读取路径。") from exc
