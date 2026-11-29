from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from project_preview.filesystem import ProjectFiles, ProjectSetupError
from project_preview.index import ProjectIndex
from project_preview.registration import (
    RegistrationError,
    canonical_workspace_root,
    paths_overlap,
)
from project_preview.server import make_server
from project_preview.store import IndexStore, StoreError, validate_project_id


def _parser(
    *, prog: str = "project-preview-mcp", description: str = "为 Coding Agent 提供本地项目浏览、搜索、预览及持久化文件清单。"
) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=prog,
        description=description,
    )
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument(
        "--root",
        help="兼容入口：项目 ID 固定为 default。已有 default 仅复用同一根目录；不同根目录会明确报错，不会替换原图。新配置优先使用 --project。",
    )
    selection.add_argument(
        "--project",
        action="append",
        metavar="ID=PATH",
        help="注册一个项目；可重复指定，ID 稳定且每个 ID 永久绑定一个工作目录。",
    )
    selection.add_argument(
        "--registry-only",
        action="store_true",
        help="只从服务数据目录的持久化注册表加载项目；MCP initialize_project 可按允许根目录动态接入。",
    )
    parser.add_argument(
        "--data-dir",
        help="服务独立数据目录（绝对路径）；默认使用当前用户的数据目录。",
    )
    parser.add_argument(
        "--allow-root",
        action="append",
        default=[],
        metavar="PATH",
        help="限制显式配置、注册表加载与 MCP 动态初始化可访问的项目根目录；可重复指定。省略时允许任意有效本机绝对目录。",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="PATTERN",
        help="应用于已配置项目的额外项目相对 Git 忽略式排除规则；可重复指定。",
    )
    parser.add_argument("--tool-profile", choices=["legacy", "simple"], default="legacy",
                        help="MCP 注册集合：legacy 保留既有工具；simple 使用七个渐进式入口。")
    parser.add_argument("--enable-admin", action="store_true",
                        help="simple 模式显式注册 initialize_project / refresh / verify_freshness。")
    return parser


def _project_specs(args: argparse.Namespace, parser: argparse.ArgumentParser) -> list[tuple[str, Path]]:
    if args.root is not None:
        return [("default", Path(args.root))]
    if getattr(args, "registry_only", False):
        return []
    specs: list[tuple[str, Path]] = []
    seen: set[str] = set()
    for value in args.project or []:
        if "=" not in value:
            parser.error(f"--project 格式必须是 ID=PATH：{value}")
        project_id, root_text = value.split("=", 1)
        try:
            validate_project_id(project_id)
        except StoreError as exc:
            parser.error(str(exc))
        if project_id in seen:
            parser.error(f"重复的 project_id：{project_id}")
        seen.add(project_id)
        specs.append((project_id, Path(root_text)))
    if not specs:
        parser.error("至少指定一个 --project ID=PATH。")
    return specs


def _allowed_roots(args: argparse.Namespace) -> list[Path]:
    roots: list[Path] = []
    for raw_path in getattr(args, "allow_root", []) or []:
        path = Path(raw_path)
        if not path.is_absolute():
            raise StoreError("--allow-root 必须使用绝对路径。")
        try:
            roots.append(canonical_workspace_root(path))
        except RegistrationError as exc:
            raise StoreError(f"--allow-root 无效：{raw_path}（{exc.message}）") from exc
    return roots


def _root_is_allowed(root: Path, allowed_roots: list[Path]) -> bool:
    if not allowed_roots:
        return True
    for allowed_root in allowed_roots:
        try:
            root.relative_to(allowed_root)
        except ValueError:
            continue
        return True
    return False


def create_runtime(args: argparse.Namespace, parser: argparse.ArgumentParser) -> tuple[
    dict[str, ProjectFiles], IndexStore, ProjectIndex
]:
    try:
        specs = _project_specs(args, parser)
        if args.root is not None:
            logging.getLogger(__name__).warning(
                "--root 是旧兼容入口，使用存储 ID 'default'；它不代表 Agent 工作目录。"
                "新配置使用 --project ID=PATH 或 --registry-only，并核对 resolve_project 返回身份。"
            )
        allowed_roots = _allowed_roots(args)
        canonical_specs: list[tuple[str, Path]] = []
        for project_id, root in specs:
            canonical_root = canonical_workspace_root(root)
            if not _root_is_allowed(canonical_root, allowed_roots):
                raise StoreError(
                    f"项目 '{project_id}' 根目录不在任何 --allow-root 之内：{canonical_root}"
                )
            for other_id, other_root in canonical_specs:
                if paths_overlap(canonical_root, other_root):
                    raise StoreError(
                        f"显式项目 '{project_id}' 与 '{other_id}' 的根目录存在嵌套或相同关系；"
                        "请为每个语义图使用互不重叠的项目根目录。"
                    )
            canonical_specs.append((project_id, canonical_root))

        data_dir = Path(args.data_dir) if args.data_dir else IndexStore.default_data_dir()
        if not data_dir.is_absolute():
            raise StoreError("--data-dir 必须是绝对路径。")
        normalized_data_dir = data_dir.resolve(strict=False)
        for project_id, root in canonical_specs:
            try:
                normalized_data_dir.relative_to(root)
            except ValueError:
                pass
            else:
                raise StoreError(
                    f"服务数据目录位于项目 '{project_id}' 根目录内；请将 --data-dir 放到所有项目之外，"
                    "避免把索引写入或扫描进源码项目。"
                )
            try:
                root.relative_to(normalized_data_dir)
            except ValueError:
                pass
            else:
                raise StoreError(
                    f"项目 '{project_id}' 位于服务数据目录内；不能把索引数据本身登记成项目根目录。"
                )

        store = IndexStore(normalized_data_dir)
        persisted = {
            str(item["project_id"]): item for item in store.registered_projects()
        }
        projects: dict[str, ProjectFiles] = {}
        for project_id, root in canonical_specs:
            persisted_item = persisted.get(project_id)
            same_registered_root = (
                isinstance(persisted_item, dict)
                and Path(str(persisted_item.get("root", ""))).resolve(strict=False) == root
            )
            stored_excludes = (
                persisted_item.get("excludes", [])
                if same_registered_root and isinstance(persisted_item, dict)
                else []
            )
            effective_excludes = list(args.exclude) if args.exclude else list(stored_excludes)
            project = ProjectFiles(root, extra_excludes=effective_excludes)
            projects[project_id] = project
            store.register_project(
                project_id,
                project.root,
                name=None,
                excludes=list(args.exclude) if args.exclude else None,
            )
        index = ProjectIndex(projects, store, allowed_roots=allowed_roots)
        index.sync_projects()
        return projects, store, index
    except (ProjectSetupError, StoreError, OSError, ValueError) as exc:
        parser.error(str(exc))
        raise AssertionError("ArgumentParser.error should exit")


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stderr,
        format="%(levelname)s %(name)s: %(message)s",
    )
    parser = _parser()
    args = parser.parse_args()
    projects, store, index = create_runtime(args, parser)
    logging.getLogger(__name__).info("GALHCG data directory: %s", store.path)
    server = make_server(projects, store, index, extra_excludes=args.exclude,
                         tool_profile=args.tool_profile, enable_admin=args.enable_admin)
    server.run(transport="stdio")
