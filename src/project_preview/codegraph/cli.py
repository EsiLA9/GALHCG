from __future__ import annotations

import argparse
import asyncio
import errno
import json
import logging
import sys
from pathlib import Path

from ..registration import RegistrationError, canonical_workspace_root, paths_overlap
from .projects import Projects
from .store import CodeGraphError, Store


def _storage_options(parser, *, defaults: bool) -> None:
    parser.add_argument("--data-dir", type=Path,
                        default=Store.default_data_dir() if defaults else argparse.SUPPRESS)
    parser.add_argument("--allow-root", action="append", type=Path,
                        default=[] if defaults else argparse.SUPPRESS)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Unified CodeGraph stdio and project administration")
    _storage_options(parser, defaults=True)
    groups = parser.add_subparsers(dest="command")
    groups.add_parser("stdio")
    ui = groups.add_parser("ui")
    _storage_options(ui, defaults=False)
    ui.add_argument("--port", type=int, default=0)
    ui.add_argument("--no-browser", action="store_true")
    ui.add_argument("--dev", action="store_true")
    project = groups.add_parser("project")
    commands = project.add_subparsers(dest="action", required=True)
    add = commands.add_parser("add")
    add.add_argument("--root", required=True, type=Path)
    update = commands.add_parser("update")
    for command in (add, update):
        command.add_argument("--id", required=True)
        command.add_argument("--name", required=command is add)
        command.add_argument("--summary", default="" if command is add else None)
        excludes = command.add_mutually_exclusive_group()
        excludes.add_argument("--exclude", action="append", dest="excludes")
        if command is update:
            excludes.add_argument("--clear-excludes", action="store_const", const=[], dest="excludes")
    commands.add_parser("list")
    remove = commands.add_parser("remove")
    remove.add_argument("--id", required=True)
    remove.add_argument("--confirm", action="store_true", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "project" and args.action == "add" and args.data_dir.is_absolute():
            if paths_overlap(canonical_workspace_root(args.root), args.data_dir.resolve()):
                raise CodeGraphError("invalid_input", "项目根与数据目录重叠。")
        projects = Projects(Store(args.data_dir), allowed_roots=args.allow_root)
        if args.command == "ui":
            from .ui import serve_ui

            logging.basicConfig(level=logging.INFO)
            try:
                serve_ui(projects, port=args.port, open_browser=not args.no_browser, dev=args.dev)
            except OSError as exc:
                if args.port and (exc.errno == errno.EADDRINUSE or getattr(exc, "winerror", None) in (10013, 10048)):
                    parser.error(f"无法监听本地端口 {args.port}，请检查端口占用或更换 --port。")
                raise
            return 0
        if args.command != "project":
            from .server import run_stdio

            print(f"GALHCG CodeGraph database: {projects.store.path}", file=sys.stderr)
            asyncio.run(run_stdio(projects))
            return 0
        if args.action == "add":
            result = projects.add(args.id, args.root, args.name, summary=args.summary, excludes=args.excludes)
        elif args.action == "update":
            result = projects.update(args.id, name=args.name, summary=args.summary, excludes=args.excludes)
        elif args.action == "remove":
            projects.remove(args.id, confirm=args.confirm)
            result = {"removed": args.id}
        else:
            result = projects.list()
    except (CodeGraphError, RegistrationError) as exc:
        parser.error(f"{exc.code}: {exc}")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=True))
    return 0


def ui_main() -> int:
    return main(["ui", *sys.argv[1:]])


if __name__ == "__main__":
    raise SystemExit(main())
