from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from datetime import datetime, timezone

from ..file_state import capture_file_signature
from ..filesystem import ProjectFiles
from .nodes import lookup_name, name_key
from .paths import ProjectPaths, resolve_path
from .projects import Projects
from .query import json_size
from .source_read import checked_open
from .store import CodeGraphError


MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_TOTAL_BYTES = 128 * 1024 * 1024
MAX_SECONDS = 5.0


@dataclass(frozen=True)
class Observation:
    digest: str
    signature: tuple[int, ...]


def observe(files: ProjectFiles, path: str, *, deadline: float, remaining: int) -> Observation:
    with checked_open(files, path) as (_, stream, signature):
        size = signature[2]
        if size > MAX_FILE_BYTES:
            raise CodeGraphError("file_too_large", "文件超过内容比较的单文件上限。")
        if size > remaining or time.monotonic() >= deadline:
            raise CodeGraphError("scan_budget", "已达到内容比较预算。")
        digest = hashlib.sha256()
        consumed = 0
        while consumed < size:
            if time.monotonic() >= deadline:
                raise CodeGraphError("scan_budget", "已达到内容比较时间上限。")
            chunk = stream.read(min(128 * 1024, size - consumed))
            if not chunk:
                raise CodeGraphError("file_changed", "文件在比较时提前结束。")
            digest.update(chunk)
            consumed += len(chunk)
        return Observation(digest.hexdigest(), signature)


def _mappings(connection, project_id, node_id, limit):
    return tuple(row["path"] for row in connection.execute(
        "SELECT path FROM sources WHERE project_id = ? AND node_id = ? ORDER BY path LIMIT ?",
        (project_id, node_id, limit),
    ))


def execute(
    projects: Projects, project_id: str, changes: list[dict], *, revision: int | None, preview: bool,
    output_budget: int, max_changed: int,
) -> dict:
    operation = None
    try:
        remaining = max_changed
        selected = {}
        inputs = {}
        details = []
        with projects.store.transaction() as connection:
            actual = projects.get(project_id, connection=connection)["revision"]
            if revision is not None and revision != actual:
                return _conflict(actual)
            for operation, change in enumerate(changes):
                node = lookup_name(connection, project_id, change["name"])
                if node["type"] != "Concept":
                    raise CodeGraphError("review_requires_sources", "只有具备源码映射的 Concept 可以复核。")
                node_id = node["node_id"]
                if node_id not in selected:
                    paths = _mappings(connection, project_id, node_id, remaining + 1)
                    if not paths:
                        raise CodeGraphError("review_requires_sources", "复核要求至少一条源码映射。")
                    remaining -= 1 + len(paths)
                    if remaining < 0:
                        raise CodeGraphError("edit_limit", "复核超过本批变更上限，请拆小。")
                    selected[node_id] = node["name"], paths
                    for path in paths:
                        inputs.setdefault(path, operation)
                details.append({"op": "review", "name": node["name"], "paths": list(selected[node_id][1])})

        result = {"ok": True, "project_id": project_id, "revision": actual, "committed": not preview}
        operation = None
        if preview:
            result.update(preview=details, invalidated_reviews=[])
        else:
            result.update(revision=actual + 1, changed=True,
                          affected=sorted((name for name, _ in selected.values()), key=name_key))
        if json_size(result) > output_budget:
            raise CodeGraphError("output_budget", "完整复核回执超过输出上限，请拆小。")
        if preview:
            return result

        observations = {}
        remaining_bytes = MAX_TOTAL_BYTES
        deadline = time.monotonic() + MAX_SECONDS
        access = ProjectPaths(projects)
        try:
            files = access.files(project_id)
            for path, operation in inputs.items():
                observation = observe(files, path, deadline=deadline, remaining=remaining_bytes)
                observations[path] = observation
                remaining_bytes -= observation.signature[2]
        except CodeGraphError as exc:
            raise CodeGraphError("review_failed", f"未能捕获完整文件基线：{exc}") from exc

        operation = None
        with projects.store.transaction(write=True) as connection:
            current = projects.get(project_id, connection=connection)["revision"]
            if current != actual:
                return _conflict(current)
            for node_id, (_, paths) in selected.items():
                if _mappings(connection, project_id, node_id, len(paths) + 1) != paths:
                    raise CodeGraphError("review_failed", "复核期间映射集合发生变化。")
            try:
                files = access.files(project_id, connection)
                for path, operation in inputs.items():
                    canonical, absolute = resolve_path(files, path)
                    if canonical != path or capture_file_signature(absolute) != observations[path].signature:
                        raise CodeGraphError("file_changed", "复核期间文件发生可观察变化。")
            except CodeGraphError as exc:
                raise CodeGraphError("review_failed", str(exc)) from exc
            operation = None
            reviewed_at = datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
            for node_id, (_, paths) in selected.items():
                connection.executemany(
                    "UPDATE sources SET review_digest = ? WHERE project_id = ? AND node_id = ? AND path = ?",
                    [(observations[path].digest, project_id, node_id, path) for path in paths],
                )
                connection.execute(
                    "UPDATE nodes SET reviewed_at = ? WHERE project_id = ? AND node_id = ?",
                    (reviewed_at, project_id, node_id),
                )
            connection.execute("UPDATE projects SET revision = revision + 1 WHERE project_id = ?", (project_id,))
        return result
    except CodeGraphError as exc:
        result = {"ok": False, "error": exc.code, "message": str(exc), "committed": False}
        if operation is not None:
            result["operation"] = operation
        return result


def _conflict(actual: int) -> dict:
    return {"ok": False, "error": "revision_conflict", "message": "图已变化，请重新查询后提交。",
            "committed": False, "revision": actual}
