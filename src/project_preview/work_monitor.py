"""Read the Initiative–Task contract from a registered project's current worktree."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import subprocess
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile
from zlib import error as DecompressionError

from .codegraph.paths import ProjectPaths, _path_error, resolve_path, stored_file_path
from .codegraph.query import MAX_OUTPUT_BYTES, json_size, page
from .codegraph.source_read import MAX_FILE_BYTES, checked_open
from .codegraph.store import CodeGraphError
from .filesystem import ToolFailure


INITIATIVES = "ai/initiatives"
PLAN = "ai/plan"
FOCUS = f"{INITIATIVES}/focus.json"
INITIATIVE_ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
TASK_ID = re.compile(r"task-[0-9]{4,}")
TASK_FILE = re.compile(r"(task-[0-9]{4,})-[a-z0-9]+(?:-[a-z0-9]+)*\.md")
INITIATIVE_STATES = ("active", "deferred", "completed", "retired")
TASK_STATES = ("待处理", "进行中", "受阻", "暂缓", "待验收", "已完成", "已取消")


def _commit(root: Path) -> str | None:
    if not (root / ".git").exists():
        return None
    try:
        result = subprocess.run(
            ["git", "--no-optional-locks", "-C", str(root), "rev-parse", "--verify", "HEAD"],
            capture_output=True, timeout=2, check=True, text=True, encoding="ascii",
            errors="replace", env={key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")},
        )
    except (OSError, subprocess.SubprocessError):
        return None
    commit = result.stdout.strip()
    return commit if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit) else None


def _status(body: str) -> str | None:
    header = re.split(r"^##[ \t]", body, maxsplit=1, flags=re.MULTILINE)[0]
    matches = re.findall(r"^状态：([^\r\n]*)\r?$", header, re.MULTILINE)
    return matches[0] if len(matches) == 1 and matches[0] in TASK_STATES else None


def _title(body: str, fallback: str) -> str:
    heading = re.search(r"^#[ \t]+([^\r\n]+)", body, re.MULTILINE)
    return ((heading[1].strip() if heading else "") or fallback)[:240]


class WorkScan:
    def __init__(self, files, selected_view: str, selected_id: str | None) -> None:
        self.files = files
        self.selected_view = selected_view
        self.selected_id = selected_id
        self.body = None
        self.diagnostics = []
        self.signatures = {}
        self.partial = False
        self.initiatives = {}
        self.tasks = {}
        self.claims = defaultdict(list)
        self.duplicates = set()

    def issue(self, code, path, message, **details):
        self.diagnostics.append(dict(code=code, path=path, message=message, **details))

    def directory(self, path, *, optional=False):
        try:
            relative, absolute = resolve_path(self.files, path, directory=True)
            return self.files.list_directory(relative, absolute)
        except (CodeGraphError, ToolFailure) as exc:
            failure = _path_error(exc.code, exc.message) if isinstance(exc, ToolFailure) else exc
            if failure.code == "path_missing" and optional:
                return None
            self.partial = True
            self.issue(failure.code, path, str(failure))
            return []

    def text(self, path):
        with checked_open(self.files, path) as (_, stream, signature):
            if signature[2] > MAX_FILE_BYTES:
                raise CodeGraphError("file_too_large", "工作文件超过读取上限。")
            raw = stream.read(MAX_FILE_BYTES + 1)
            if len(raw) > MAX_FILE_BYTES:
                raise CodeGraphError("file_too_large", "工作文件超过读取上限。")
            if b"\x00" in raw:
                raise CodeGraphError("invalid_encoding", "工作文件必须是 UTF-8 文本。")
            try:
                content = raw.decode("utf-8-sig")
            except UnicodeDecodeError as exc:
                raise CodeGraphError("invalid_encoding", "工作文件必须是 UTF-8 文本。") from exc
        self.signatures[path] = hashlib.sha256(raw).hexdigest()
        return content

    def json_file(self, path):
        content = self.text(path)

        def invalid_constant(value):
            raise ValueError(value)

        try:
            value = json.loads(content, parse_constant=invalid_constant)
        except (ValueError, RecursionError) as exc:
            raise CodeGraphError("invalid_json", "需要有效的 JSON 对象。") from exc
        if not isinstance(value, dict):
            raise CodeGraphError("invalid_json", "需要有效的 JSON 对象。")
        return value

    def task_candidates(self, entries):
        candidates = defaultdict(list)
        pending = list(reversed(entries))
        while pending:
            entry = pending.pop()
            path = entry["path"]
            if entry["type"] == "directory":
                pending.extend(reversed(self.directory(path)))
            elif match := TASK_FILE.fullmatch(path.rsplit("/", 1)[-1]):
                candidates[match[1]].append(path)
        return candidates

    def scan_tasks(self, entries):
        for task_id, paths in sorted(self.task_candidates(entries).items()):
            if len(paths) > 1:
                self.duplicates.add(task_id)
                self.issue("duplicate_task", paths[0], "Task 编号重复。", task=task_id, related_paths=paths[1:])
            for path in paths:
                body = None
                state = None
                try:
                    body = self.text(path)
                    state = _status(body)
                    if state is None:
                        self.issue("invalid_task_state", path, "首个二级标题前须有唯一的正式 Task 状态。", task=task_id)
                except CodeGraphError as exc:
                    self.issue(exc.code, path, str(exc), task=task_id)
                if task_id in self.duplicates:
                    continue
                self.tasks[task_id] = dict(
                    id=task_id, state=state, path=path, title=_title(body or "", path.rsplit("/", 1)[-1][:-3]),
                )
                if self.selected_view == "task" and self.selected_id == task_id:
                    self.body = body

    def scan_initiatives(self, entries):
        for entry in entries:
            path = entry["path"]
            initiative = path.rsplit("/", 1)[-1]
            if entry["type"] != "directory" or initiative == "temp" or not INITIATIVE_ID.fullmatch(initiative):
                continue
            manifest_path = f"{path}/initiative.json"
            body_path = f"{path}/README.md"
            try:
                body = self.text(body_path)
            except CodeGraphError as exc:
                body = None
                code = "missing_body" if exc.code == "path_missing" else exc.code
                self.issue(code, body_path, str(exc), initiative=initiative)
            try:
                manifest = self.json_file(manifest_path)
            except CodeGraphError as exc:
                self.issue("invalid_manifest", manifest_path, str(exc), initiative=initiative, cause=exc.code)
                continue
            title, state, members = (manifest.get(key) for key in ("title", "state", "tasks"))
            if not isinstance(title, str) or not title.strip() or not isinstance(members, list):
                self.issue("invalid_manifest", manifest_path, "清单需要非空 title、state 和 tasks 数组。", initiative=initiative)
                continue
            try:
                title.encode("utf-8")
            except UnicodeEncodeError:
                self.issue("invalid_manifest", manifest_path, "title 必须是有效的 UTF-8 文本。", initiative=initiative)
                continue
            if state not in INITIATIVE_STATES:
                self.issue("invalid_initiative_state", manifest_path, "Initiative 状态无效。", initiative=initiative)
                continue
            member_ids = []
            seen = set()
            for index, task in enumerate(members):
                if not isinstance(task, str) or not TASK_ID.fullmatch(task):
                    self.issue("invalid_member", manifest_path, "成员须使用正式 Task ID。",
                               initiative=initiative, member_index=index)
                    continue
                if task in seen:
                    self.issue("duplicate_membership", manifest_path, "同一清单重复收录 Task。",
                               initiative=initiative, task=task, member_index=index)
                    continue
                seen.add(task)
                self.claims[task].append(initiative)
                member_ids.append(task)
                if task not in self.tasks:
                    code = "ambiguous_member" if task in self.duplicates else "missing_member"
                    self.issue(code, manifest_path, "无法定位唯一的成员 Task。", initiative=initiative, task=task)
            self.initiatives[initiative] = dict(
                id=initiative, title=title.strip(), state=state, path=body_path,
                manifest_path=manifest_path, task_ids=member_ids, body_available=body is not None,
            )
            if self.selected_view == "initiative" and self.selected_id == initiative:
                self.body = body

    def resolve_members(self):
        for task_id, record in self.tasks.items():
            owners = self.claims.get(task_id, [])
            record["initiatives"] = owners
            record["initiative"] = owners[0] if len(owners) == 1 else None
            record["membership"] = "grouped" if owners else "ungrouped"

    def focus(self):
        unknown = dict(state="unresolved", initiative=None, task=None, path=FOCUS)
        try:
            focus = self.json_file(FOCUS)
        except CodeGraphError as exc:
            state = "missing" if exc.code == "path_missing" else "invalid" if exc.code == "invalid_json" else "unreadable"
            self.issue("focus_" + state, FOCUS, str(exc), cause=exc.code)
            return {**unknown, "state": state}
        initiative, task = focus.get("initiative"), focus.get("task")
        if not {"initiative", "task"} <= focus.keys() or any(
            value is not None and (not isinstance(value, str) or not pattern.fullmatch(value))
            for value, pattern in ((initiative, INITIATIVE_ID), (task, TASK_ID))
        ):
            self.issue("focus_invalid", FOCUS, "Focus 需要 initiative 和 task，值为对应的 ID 或 null。")
            return {**unknown, "state": "invalid"}
        reference = {**unknown, "initiative": initiative, "task": task}
        if initiative is None and task is None:
            return {**reference, "state": "empty"}
        if initiative is not None and initiative not in self.initiatives:
            self.issue("focus_initiative", FOCUS, "Focus 引用的 Initiative 不存在或清单无效。", initiative=initiative)
            return reference
        if task is not None:
            target = self.tasks.get(task)
            if not target or self.partial or target["state"] is None:
                self.issue("focus_task", FOCUS, "无法确认 Focus 引用的 Task 或其归属。", task=task)
                return reference
            if (initiative is None and target["initiatives"]) or (
                initiative is not None and initiative not in target["initiatives"]
            ):
                self.issue("focus_membership", FOCUS, "Focus 中的 Task 与 Initiative 归属不一致。",
                           initiative=initiative, task=task)
                return reference
        return {**reference, "state": "selected"}


def work_monitor(projects, *, project_id: str, view="overview", id=None, offset=0, limit=30, snapshot=None):
    """Scan on demand. A snapshot token guards continuation against worktree changes."""
    if view in {"archive", "archive_task"}:
        return work_archive(projects, project_id, view, id, offset, limit, snapshot)
    detail = view in {"initiative", "task"}
    pattern = INITIATIVE_ID if view == "initiative" else TASK_ID
    if (detail and (id is None or not pattern.fullmatch(id))) or (not detail and id is not None):
        return {"ok": False, "error": "invalid_input", "message": "详情查询需要对应的正式 ID。"}
    if offset and snapshot is None:
        return {"ok": False, "error": "invalid_input", "message": "继续读取需要上一次查询的 snapshot。"}
    try:
        files = ProjectPaths(projects).files(project_id)
        scan = WorkScan(files, view, id)
        initiatives = scan.directory(INITIATIVES, optional=True)
        tasks = scan.directory(PLAN, optional=True)
        if initiatives is not None and tasks is None:
            scan.partial = True
            scan.issue("path_missing", PLAN, "缺少正式 Task 目录。")
        scan.scan_tasks(tasks or [])
        configured = initiatives is not None or bool(scan.tasks or scan.duplicates)
        scan.scan_initiatives(initiatives or [])
        scan.resolve_members()
        focus = scan.focus() if configured else None
        fingerprint = hashlib.sha256(json.dumps(
            [str(files.root), configured, scan.signatures, scan.diagnostics], sort_keys=True, ensure_ascii=True,
        ).encode("ascii")).hexdigest()
        if snapshot is not None and snapshot != fingerprint:
            raise CodeGraphError("snapshot_changed", "工作文件已变化，请刷新 Work Monitor。")
        response = dict(
            ok=True, project_id=project_id, configured=configured, partial=scan.partial,
            root=str(files.root), read_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            git_head=_commit(files.root) if snapshot is None else None, snapshot=fingerprint,
        )
        if view == "diagnostics":
            end = offset + limit
            return page({**response, "count": len(scan.diagnostics)}, "diagnostics", scan.diagnostics[offset:end],
                        offset=offset, more=end < len(scan.diagnostics), budget=MAX_OUTPUT_BYTES)
        if detail:
            record = (scan.initiatives if view == "initiative" else scan.tasks).get(id)
            if record is None:
                if view == "task" and id in scan.duplicates:
                    raise CodeGraphError("ambiguous_task", "Task 编号重复，无法确定正文。请查看读取诊断。")
                raise CodeGraphError("work_not_found", "工作项已缺失或清单无效。请查看读取诊断。")
            response["item"] = record
            if view == "initiative":
                response["members"] = [{
                    "id": member, "item": scan.tasks.get(member),
                } for member in record["task_ids"]]
            else:
                response["owners"] = [{"id": owner, "title": scan.initiatives[owner]["title"],
                                       "state": scan.initiatives[owner]["state"]}
                                      for owner in record["initiatives"]]
            text = scan.body
            end = offset + 6000
            response.update(body=text[offset:end] if text is not None else None,
                            next_offset=end if text is not None and end < len(text) else None)
        else:
            counts = Counter(record["state"] for record in scan.tasks.values())
            groups = []
            for item in scan.initiatives.values():
                anchor = min((member for member in item["task_ids"] if member in scan.tasks),
                             key=lambda member: (len(member[5:].lstrip("0")), member[5:].lstrip("0"), member),
                             default=None)
                groups.append({key: item[key] for key in ("id", "title", "state", "path")} |
                              {"task_count": len(item["task_ids"]), "anchor_task": anchor})
            ungrouped = [item for item in scan.tasks.values() if item["membership"] == "ungrouped"]
            response.update(
                focus=focus, task_count=len(scan.tasks), task_states={state: counts[state] for state in TASK_STATES},
                invalid_task_count=counts[None], ambiguous_task_count=len(scan.duplicates),
                initiative_count=len(groups), ungrouped_count=len(ungrouped),
                diagnostics={"count": len(scan.diagnostics), "by_code": dict(Counter(
                    item["code"] for item in scan.diagnostics
                ))},
            )
            records = groups + ungrouped
            end = offset + limit
            response = page(response, "entries", records[offset:end], offset=offset,
                            more=end < len(records), budget=MAX_OUTPUT_BYTES)
            entries = response.pop("entries")
            split = max(0, len(groups) - offset)
            response.update(initiatives=entries[:split], ungrouped=entries[split:])
        if json_size(response) > MAX_OUTPUT_BYTES:
            raise CodeGraphError("output_budget", "工作查询超出输出上限。")
        return response
    except CodeGraphError as exc:
        return {"ok": False, "error": exc.code, "message": str(exc)}


TASK_ARCHIVES = ("ai/archive/tasks.zip", "ai/archive/history.zip")
ARCHIVE_MEMBERSHIP = "task-membership.json"
MAX_ARCHIVE_BYTES = 16 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = 4096
MAX_ARCHIVE_OWNERS = 32


@contextmanager
def open_task_archive(files):
    for path in TASK_ARCHIVES:
        # These two exact inputs are intentionally ignored by Git in archive-producing projects.
        # The registered project's explicit excludes and checked_open's file checks still apply.
        try:
            resolve_path(files, path, use_gitignore=False)
        except CodeGraphError as exc:
            if exc.code == "path_missing":
                continue
            raise
        with checked_open(files, path, use_gitignore=False) as (_, stream, signature):
            if signature[2] > MAX_ARCHIVE_BYTES:
                raise CodeGraphError("archive_limit", "任务归档包超过读取上限。")
            with ZipFile(stream) as archive:
                if len(archive.infolist()) > MAX_ARCHIVE_ENTRIES:
                    raise CodeGraphError("archive_limit", "任务归档的条目过多。")
                yield path, signature, archive
        return
    yield None, None, None


def archive_text(archive, entry, limit):
    if entry.file_size > limit:
        raise CodeGraphError("archive_entry_large", "归档条目超过读取上限。")
    with archive.open(entry) as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise CodeGraphError("archive_entry_large", "归档条目超过读取上限。")
    if b"\x00" in raw:
        raise CodeGraphError("invalid_encoding", "归档条目必须是 UTF-8 文本。")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise CodeGraphError("invalid_encoding", "归档条目必须是 UTF-8 文本。") from exc


def archive_task_id(path):
    parts = path.split("/")
    if (parts[:2] == ["ai", "plan"] or
            (parts[:2] == ["ai", "archive"] and len(parts) == 4 and re.fullmatch(r"[0-9]{4}", parts[2]))):
        match = TASK_FILE.fullmatch(parts[-1])
        if match:
            return match[1]
    return None


def archive_index(archive):
    entries = defaultdict(list)
    diagnostics = []
    metadata = []
    for entry in archive.infolist() if archive else ():
        name = entry.orig_filename
        try:
            stored_file_path(name.removesuffix("/"))
        except CodeGraphError:
            diagnostics.append({"code": "archive_entry_path", "path": name[:180], "message": "已跳过非规范归档路径。"})
            continue
        if entry.is_dir():
            continue
        task = archive_task_id(name)
        if not task and name != ARCHIVE_MEMBERSHIP:
            continue
        file_type = stat.S_IFMT(entry.external_attr >> 16)
        if (file_type not in {0, stat.S_IFREG} or entry.flag_bits & 1
                or entry.compress_type not in {ZIP_STORED, ZIP_DEFLATED}):
            diagnostics.append({"code": "archive_entry_type", "path": name[:180], "message": "已跳过不支持的归档条目。"})
        elif name == ARCHIVE_MEMBERSHIP:
            metadata.append(entry)
        else:
            entries[task].append(entry)

    memberships = {}
    if metadata:
        try:
            if len(metadata) != 1:
                raise ValueError
            data = json.loads(archive_text(archive, metadata[0], 512 * 1024))
            if not isinstance(data, dict):
                raise ValueError
            for task, owners in data.items():
                if (not TASK_ID.fullmatch(task) or not isinstance(owners, list)
                        or len(owners) > MAX_ARCHIVE_OWNERS
                        or any(not isinstance(owner, str) or len(owner) > 120 or
                               not INITIATIVE_ID.fullmatch(owner) or owner == "temp" for owner in owners)):
                    raise ValueError
            memberships = {task: sorted(set(owners)) for task, owners in data.items()}
        except (ValueError, RecursionError, BadZipFile, RuntimeError, EOFError, DecompressionError):
            diagnostics.append({"code": "archive_membership_invalid", "path": ARCHIVE_MEMBERSHIP,
                                "message": "无法读取归档中的历史归属。"})
    duplicates = {task for task, copies in entries.items() if len(copies) != 1}
    for task in sorted(duplicates):
        diagnostics.append({"code": "archive_task_duplicate", "path": task, "message": "归档 Task 编号重复。"})
    for task, copies in entries.items():
        if task not in duplicates and copies[0].file_size > MAX_FILE_BYTES:
            diagnostics.append({"code": "archive_entry_large", "path": task, "message": "归档正文超过读取上限。"})
    return entries, duplicates, memberships, diagnostics


def work_archive(projects, project_id, view, id, offset, limit, snapshot):
    detail = view == "archive_task"
    if (detail and (id is None or not TASK_ID.fullmatch(id))) or (not detail and id is not None):
        return {"ok": False, "error": "invalid_input", "message": "归档正文查询需要正式 Task ID。"}
    if offset and not snapshot:
        return {"ok": False, "error": "invalid_input", "message": "继续读取需要上一次查询的 snapshot。"}
    try:
        files = ProjectPaths(projects).files(project_id)
        response = dict(ok=True, project_id=project_id, root=str(files.root),
                        read_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        with open_task_archive(files) as (path, signature, archive):
            token = hashlib.sha256(json.dumps([str(files.root), path, signature], ensure_ascii=True).encode("ascii")).hexdigest()
            if snapshot is not None and snapshot != token:
                raise CodeGraphError("snapshot_changed", "任务归档已变化，请刷新归档目录。")
            entries, duplicates, memberships, diagnostics = archive_index(archive)
            response.update(snapshot=token, configured=bool(path), partial=bool(diagnostics),
                            archive_path=path, diagnostic_count=len(diagnostics), diagnostics=diagnostics[:6])
            if detail:
                if id in duplicates:
                    raise CodeGraphError("ambiguous_task", "归档 Task 编号重复，无法确定正文。")
                if id not in entries:
                    raise CodeGraphError("work_not_found", "未找到该归档 Task。")
                entry = entries[id][0]
                body = archive_text(archive, entry, MAX_FILE_BYTES)
                state = _status(body)
                if state not in {"已完成", "已取消"}:
                    response["diagnostics"] = [*response["diagnostics"], {
                        "code": "archive_task_state", "path": entry.filename[:180],
                        "message": "归档正文未登记为已完成或已取消。",
                    }]
                    response["diagnostic_count"] += 1
                    response["partial"] = True
                end = offset + 6000
                return {**response, "item": {"id": id, "path": entry.filename,
                        "state": state, "title": _title(body, id), "initiatives": memberships.get(id, [])},
                        "body": body[offset:end], "next_offset": end if end < len(body) else None}
            tasks = []
            for task in sorted(entries.keys() - duplicates, key=lambda value: (len(value[5:].lstrip("0")), value[5:].lstrip("0"), value)):
                entry = entries[task][0]
                slug = entry.filename.rsplit("/", 1)[-1][len(task) + 1:-3]
                tasks.append({"id": task, "title": slug.replace("-", " "), "initiatives": memberships.get(task, [])})
            end = offset + limit
            return page(response, "tasks", tasks[offset:end], offset=offset, more=end < len(tasks), budget=MAX_OUTPUT_BYTES)
    except CodeGraphError as exc:
        return {"ok": False, "error": exc.code, "message": str(exc)}
    except (BadZipFile, RuntimeError, NotImplementedError, EOFError, DecompressionError, UnicodeError):
        return {"ok": False, "error": "archive_invalid", "message": "任务归档包损坏或包含无法读取的条目。"}
