from __future__ import annotations

import argparse
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from project_preview.registration import (
    RegistrationError,
    canonical_workspace_root,
    paths_overlap,
    root_key,
)
from project_preview.store import IndexStore, StoreError, validate_project_id


@dataclass(frozen=True)
class ProjectSelection:
    project_id: str
    reused_existing: bool
    display_name: str | None


class LauncherSelectionError(ValueError):
    """A safe project identity cannot be selected from the stored registry."""


def select_frontend_project(
    workspace_root: str | Path,
    data_dir: Path,
    *,
    new_project_id: str = "galhcg",
) -> ProjectSelection:
    """Read the registry without initializing or modifying the SQLite database."""
    try:
        root = canonical_workspace_root(workspace_root)
        validate_project_id(new_project_id)
    except (RegistrationError, StoreError) as exc:
        message = getattr(exc, "message", str(exc))
        raise LauncherSelectionError(message) from exc
    if not data_dir.is_absolute():
        raise LauncherSelectionError("--data-dir 必须是绝对路径。")

    normalized_data_dir = data_dir.resolve(strict=False)
    if paths_overlap(root, normalized_data_dir):
        raise LauncherSelectionError("服务数据目录与项目根目录相同或存在包含关系。")
    database = normalized_data_dir / "project-preview.sqlite3"
    if not database.is_file():
        return ProjectSelection(new_project_id, False, None)

    try:
        connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=3.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only=ON")
        try:
            tables = {
                str(row[0])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            if "projects" not in tables:
                if tables:
                    raise LauncherSelectionError(
                        "数据文件存在但没有项目注册表；为避免覆盖未知数据库，启动已停止。"
                    )
                return ProjectSelection(new_project_id, False, None)

            columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(projects)")
            }
            if not {"project_id", "root"}.issubset(columns):
                raise LauncherSelectionError(
                    "项目注册表缺少身份字段；无法安全选择项目 ID。"
                )
            selected_columns = ["project_id", "root"]
            if "root_key" in columns:
                selected_columns.append("root_key")
            if "display_name" in columns:
                selected_columns.append("display_name")
            rows = [dict(row) for row in connection.execute(
                f"SELECT {', '.join(selected_columns)} FROM projects ORDER BY project_id"
            )]
        finally:
            connection.close()
    except LauncherSelectionError:
        raise
    except (sqlite3.Error, OSError, ValueError) as exc:
        raise LauncherSelectionError(
            f"无法只读核对服务项目注册表：{exc}；未选择或登记任何项目。"
        ) from exc

    current_key = root_key(root)
    exact_matches: list[dict[str, Any]] = []
    normalized_rows: list[tuple[dict[str, Any], Path, str]] = []
    for row in rows:
        stored_id = row.get("project_id")
        if not isinstance(stored_id, str):
            raise LauncherSelectionError("注册表中的项目 ID 格式无效；无法安全选择项目 ID。")
        try:
            validate_project_id(stored_id)
        except StoreError as exc:
            raise LauncherSelectionError(
                f"注册表中的项目 ID 无效（{stored_id!r}）；无法安全选择项目 ID。"
            ) from exc
        raw_root = row.get("root")
        if not isinstance(raw_root, str) or not raw_root or not Path(raw_root).is_absolute():
            raise LauncherSelectionError(
                f"注册表中的项目 '{row.get('project_id')}' 根目录无效；无法安全选择项目 ID。"
            )
        stored_root = Path(raw_root).resolve(strict=False)
        stored_key = row.get("root_key")
        if not isinstance(stored_key, str) or not stored_key:
            stored_key = root_key(stored_root)
        normalized_rows.append((row, stored_root, stored_key))
        if stored_key == current_key:
            exact_matches.append(row)

    if len(exact_matches) > 1:
        ids = ", ".join(str(row["project_id"]) for row in exact_matches)
        raise LauncherSelectionError(
            f"该根目录已有多个项目 ID（{ids}）；请先人工复核注册表，启动未选择项目。"
        )
    if exact_matches:
        row = exact_matches[0]
        return ProjectSelection(
            str(row["project_id"]),
            True,
            str(row.get("display_name") or Path(str(row["root"])).name or row["project_id"]),
        )

    for row, stored_root, _stored_key in normalized_rows:
        if row["project_id"] == new_project_id:
            raise LauncherSelectionError(
                f"项目 ID '{new_project_id}' 已绑定到其他根目录（{stored_root}）；启动未新增此根目录。"
            )
        if paths_overlap(root, stored_root):
            raise LauncherSelectionError(
                f"目标根目录与已登记项目 '{row['project_id']}'（{stored_root}）存在嵌套关系；"
                "请先人工核对项目边界，启动未新增身份。"
            )

    return ProjectSelection(new_project_id, False, None)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="project-preview-select-project",
        description="只读服务注册表，按明确根目录选择已登记的项目 ID。",
    )
    parser.add_argument("--root", required=True, help="要启动的明确项目根目录，必须是绝对路径。")
    parser.add_argument(
        "--new-project-id", default="galhcg",
        help="无精确根目录匹配时用于新登记的 ID；默认 galhcg。",
    )
    parser.add_argument("--data-dir", help="服务 SQLite 数据目录；默认使用当前用户数据目录。")
    return parser


def main() -> None:
    parser = _parser()
    args, _unknown = parser.parse_known_args()
    data_dir = Path(args.data_dir) if args.data_dir else IndexStore.default_data_dir()
    try:
        selection = select_frontend_project(
            args.root, data_dir, new_project_id=args.new_project_id
        )
    except LauncherSelectionError as exc:
        parser.error(str(exc))
    if selection.reused_existing:
        if selection.project_id == "default":
            print(
                f"检测到该根目录已使用旧存储 ID 'default'；本次将原样沿用该空间，保留原图和名称（{selection.display_name}）。",
                file=sys.stderr,
            )
        else:
            print(
                f"将复用该根目录已登记的项目 ID '{selection.project_id}'（{selection.display_name}）。",
                file=sys.stderr,
            )
    else:
        print(
            f"该根目录尚未登记；将以明确项目 ID '{selection.project_id}' 创建登记。",
            file=sys.stderr,
        )
    print(selection.project_id)


if __name__ == "__main__":
    main()
