from __future__ import annotations

import json
from time import monotonic
from typing import Literal

from pydantic import ValidationError

from ..filesystem import ToolFailure
from .inspect import _conflict
from .paths import ProjectPaths, _path_error, resolve_path
from .projects import Projects
from .protocol import Closed, Limit, Offset, PathValue, ProjectId, Role
from .query import MAX_OUTPUT_BYTES, page
from .sources import ROLES
from .store import CodeGraphError


MAX_FILE_SCAN = 10_000
MAX_SCAN_SECONDS = 2


class ReverseArgs(Closed):
    project_id: ProjectId
    path: PathValue
    kind: Literal["file", "directory"]
    roles: list[Role] | None = None
    limit: Limit = 30
    offset: Offset = 0
    revision: Offset | None = None


def _coverage(files, relative: str, mapped: set[str]) -> dict:
    pending = [relative]
    examined = total = matched = unreadable = 0
    deadline = monotonic() + MAX_SCAN_SECONDS
    truncated = False
    while pending and examined < MAX_FILE_SCAN and monotonic() < deadline:
        current = pending.pop()
        try:
            canonical, directory = resolve_path(files, current, directory=True)
            children = files.list_directory(canonical, directory)
        except (CodeGraphError, ToolFailure):
            unreadable += 1
            continue
        for child in children:
            if examined == MAX_FILE_SCAN or monotonic() >= deadline:
                truncated = True
                break
            examined += 1
            if child["type"] == "directory":
                pending.append(child["path"])
            else:
                total += 1
                matched += child["path"] in mapped
    complete = not pending and not unreadable and not truncated
    return {"files": total, "mapped": matched, "complete": complete, "unreadable_directories": unreadable,
            "outside_inventory": len(mapped) - matched if complete else None}


def reverse_files(projects: Projects, body: dict) -> dict:
    try:
        args = ReverseArgs.model_validate(body)
        if args.offset and args.revision is None:
            raise CodeGraphError("invalid_input", "反查续页需要图修订。")
        if args.roles is not None and len(args.roles) > len(ROLES):
            raise CodeGraphError("invalid_input", "映射角色筛选最多接受五项。")
        roles = list(ROLES) if args.roles is None else args.roles
        with projects.store.transaction() as connection:
            project = projects.get(args.project_id, connection=connection)
            revision = project["revision"]
            if args.revision is not None and args.revision != revision:
                return _conflict(revision)
            files = ProjectPaths(projects).files(args.project_id, connection)
            folder = args.kind == "directory"
            relative, _ = resolve_path(files, args.path, directory=folder)
            where = "s.project_id = ?"
            values = [args.project_id]
            if folder and relative:
                where += " AND s.path >= ? AND s.path < ?"
                values.extend([relative + "/", relative + "0"])
            elif not folder:
                where += " AND s.path = ?"
                values.append(relative)
            match = "EXISTS (SELECT 1 FROM json_each(s.roles_json) r WHERE r.value IN (SELECT value FROM json_each(?)))"
            condition = " FROM sources s WHERE " + where
            totals = connection.execute("SELECT count(*), coalesce(sum(" + match + "), 0)" + condition,
                                        [json.dumps(roles), *values]).fetchone()
            rows = connection.execute(
                "SELECT s.*" + condition + " AND " + match + " ORDER BY s.path, s.node_id LIMIT ? OFFSET ?",
                [*values, json.dumps(roles), args.limit + 1, min(args.offset, (1 << 63) - 1)],
            ).fetchall()
            mapped = None
            if args.revision is None and folder:
                mapped = {row[0] for row in connection.execute("SELECT DISTINCT s.path" + condition, values)}
            records = []
            nodes = {}
            for row in rows[:args.limit]:
                chain = []
                node_id = row["node_id"]
                while node_id is not None:
                    if node_id not in nodes:
                        nodes[node_id] = connection.execute(
                            "SELECT node_id, parent_id, name, type FROM nodes WHERE project_id = ? AND node_id = ?",
                            (args.project_id, node_id),
                        ).fetchone()
                    node = nodes[node_id]
                    chain.append({"id": node_id, "name": node["name"], "type": node["type"]})
                    node_id = node["parent_id"]
                records.append({"path": row["path"], "nodes": chain[::-1], "roles": json.loads(row["roles_json"]),
                                "symbols": json.loads(row["symbols_json"]), "note": row["note"]})

        inventory = None
        if args.revision is None:
            inventory = _coverage(files, relative, mapped) if folder else {
                "files": 1, "mapped": int(totals[0] > 0), "complete": True,
            }

        path_status = {}
        for record in records:
            path = record["path"]
            if path not in path_status:
                try:
                    resolve_path(files, path)
                except CodeGraphError as exc:
                    path_status[path] = {"status": exc.code, "message": str(exc)}
                else:
                    path_status[path] = {"status": "available"}
            record["file"] = path_status[path]

        return page({"ok": True, "project": project["name"], "path": relative, "revision": revision,
                     "total": totals[0], "matched": totals[1], "inventory": inventory},
                    "mappings", records, offset=args.offset, more=len(rows) > args.limit, budget=MAX_OUTPUT_BYTES)
    except ValidationError:
        return {"ok": False, "error": "invalid_input", "message": "文件反查参数不合法。"}
    except CodeGraphError as exc:
        return {"ok": False, "error": exc.code, "message": str(exc)}
