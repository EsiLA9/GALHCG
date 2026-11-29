"""Read-only, bounded comparison of the saved manifest with disk metadata."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
import time
from collections import Counter
from typing import Any

from project_preview.filesystem import ProjectFiles, ToolFailure
from project_preview.path_filters import compile_patterns
from project_preview.readonly_maintenance import (
    MAX_OUTPUT_BYTES,
    MAX_READ_SECONDS,
    CursorTooLarge,
    ReadBudgetExceeded,
    cursor_from,
    decode_cursor,
    json_size,
    open_read_snapshot,
    query_budget_error,
)
from project_preview.scope_presets import ScopePresetError, decode_scope_presets

MAX_DISK_SECONDS = 2.0
MAX_TOTAL_SECONDS = 6.5
MAX_DISK_ENTRIES = 5_000
MAX_DISK_PATH_BYTES = 1_048_576
MAX_COMPARE_PATHS = 5_000
MAX_SKIPPED_PATH_SAMPLES = 20
MAX_UNOBSERVED_SAMPLES = 20
MAX_FILE_PAGE = 50
MAX_OWNER_PAGE = 20


class DiskAuditBudget(RuntimeError):
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


def _constrain_snapshot_to_total(snapshot: Any, started: float) -> None:
    """Make the shared SQLite phase honor the audit-wide wall-clock ceiling."""
    remaining = MAX_TOTAL_SECONDS - (time.perf_counter() - started)
    if remaining <= 0:
        raise ReadBudgetExceeded("total_time_budget")
    if remaining < MAX_READ_SECONDS:
        snapshot.started -= MAX_READ_SECONDS - remaining
    snapshot.check()


def _failure(project_id: str, code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "project_id": project_id, "error": code, "message": message, **extra}


def _under(path: str, directory: str) -> bool:
    return not directory or path == directory or path.startswith(directory + "/")


def _excluded(path: str, *, is_dir: bool, patterns: list[str], spec: Any) -> bool:
    if not patterns:
        return False
    parts = path.split("/") if path else []
    prefixes = ["/".join(parts[:index]) for index in range(1, len(parts))]
    prefixes.append(path)
    for prefix in prefixes:
        if spec.match_file(prefix) or ((is_dir or prefix != path) and spec.match_file(prefix.rstrip("/") + "/")):
            return True
    return False


def _query_for(
    project: ProjectFiles,
    project_row: dict[str, Any],
    *,
    directory: str | None,
    scope_name: str | None,
    include: list[str] | None,
    exclude: list[str] | None,
    limit: int,
    owner_limit: int,
) -> tuple[dict[str, Any] | None, Any, Any, str | None]:
    if scope_name is not None and any(value is not None for value in (directory, include, exclude)):
        return None, None, None, "scope_name 不能与显式 directory/include/exclude 同传。"
    profile = None
    if scope_name is not None:
        if not isinstance(scope_name, str) or not scope_name or len(scope_name) > 64:
            return None, None, None, "scope_name 必须是 1–64 个字符的范围名称。"
        try:
            presets = decode_scope_presets(project_row.get("scope_presets_json") or "{}", project)
        except ScopePresetError as exc:
            return None, None, None, f"已保存的范围配置无效：{exc}"
        profile = presets.get(scope_name)
        if profile is None:
            return None, None, None, f"未知 scope_name：{scope_name}。"
        raw_directory = profile["directory"]
        raw_include = profile["include"]
        raw_exclude = profile["exclude"]
    else:
        raw_directory = "" if directory is None else directory
        raw_include = [] if include is None else include
        raw_exclude = [] if exclude is None else exclude
    try:
        normalized_directory = ProjectFiles._normalise_relative(raw_directory, allow_root=True)
        normalized_include, include_spec = compile_patterns(raw_include)
        normalized_exclude, exclude_spec = compile_patterns(raw_exclude)
    except (ToolFailure, TypeError, ValueError) as exc:
        message = exc.message if isinstance(exc, ToolFailure) else str(exc)
        return None, None, None, message
    if type(limit) is not int or not 1 <= limit <= MAX_FILE_PAGE:
        return None, None, None, f"limit 必须是 1–{MAX_FILE_PAGE} 的整数。"
    if type(owner_limit) is not int or not 1 <= owner_limit <= MAX_OWNER_PAGE:
        return None, None, None, f"owner_limit 必须是 1–{MAX_OWNER_PAGE} 的整数。"
    query = {
        "scope_name": scope_name,
        "directory": normalized_directory,
        "include": normalized_include,
        "exclude": normalized_exclude,
        "limit": limit,
        "owner_limit": owner_limit,
    }
    if profile is not None:
        query["scope_description"] = profile["description"]
    return query, include_spec, exclude_spec, None


def _cursor_query(query: dict[str, Any]) -> dict[str, Any]:
    """Keep saved named scopes compact even when their profile is near 64 KiB."""
    if query.get("scope_name") is None:
        return query
    profile_value = {
        "directory": query["directory"], "include": query["include"],
        "exclude": query["exclude"], "description": query.get("scope_description", ""),
    }
    profile_bytes = json.dumps(profile_value, ensure_ascii=False, sort_keys=True,
                               separators=(",", ":")).encode("utf-8", "strict")
    return {
        "scope_name": query["scope_name"],
        "scope_profile_hash": hashlib.sha256(profile_bytes).hexdigest(),
        "limit": query["limit"], "owner_limit": query["owner_limit"],
    }


def _resolve_request_query(
    project: ProjectFiles,
    project_row: dict[str, Any],
    requested: dict[str, Any],
    token_query: dict[str, Any] | None,
) -> tuple[dict[str, Any] | None, Any, Any, str | None]:
    if token_query is None:
        values = requested
    elif token_query.get("scope_name") is not None:
        values = {
            "directory": None,
            "scope_name": requested.get("scope_name") if requested.get("scope_name") is not None else token_query.get("scope_name"),
            "include": None, "exclude": None,
            "limit": requested.get("limit") if requested.get("limit") is not None else token_query.get("limit"),
            "owner_limit": requested.get("owner_limit") if requested.get("owner_limit") is not None else token_query.get("owner_limit"),
        }
    else:
        values = {
            key: requested.get(key) if requested.get(key) is not None else token_query.get(key)
            for key in ("directory", "scope_name", "include", "exclude", "limit", "owner_limit")
        }
    scope_name_value = values.get("scope_name")
    # A named preset owns its path filters. Resolved directory/include/exclude
    # values in the signed cursor are not caller-supplied conflicting filters.
    if scope_name_value is not None and token_query is not None:
        if any(requested.get(key) is not None for key in ("directory", "include", "exclude")):
            return None, None, None, "scope_name 不能与显式 directory/include/exclude 同传。"
        directory_value = include_value = exclude_value = None
    else:
        directory_value = values.get("directory")
        include_value = values.get("include")
        exclude_value = values.get("exclude")
    query, include_spec, exclude_spec, error = _query_for(
        project, project_row,
        directory=directory_value, scope_name=scope_name_value,
        include=include_value, exclude=exclude_value,
        limit=20 if values.get("limit") is None else values["limit"],
        owner_limit=5 if values.get("owner_limit") is None else values["owner_limit"],
    )
    if error:
        return None, None, None, error
    if token_query is not None:
        for key in ("directory", "scope_name", "include", "exclude", "limit", "owner_limit"):
            proposed = requested.get(key)
            if proposed is None:
                continue
            if key == "directory":
                try:
                    proposed = ProjectFiles._normalise_relative(proposed, allow_root=True)
                except ToolFailure:
                    return None, None, None, "游标 directory 无效。"
            elif key in {"include", "exclude"}:
                try:
                    proposed, _ = compile_patterns(proposed)
                except (TypeError, ValueError) as exc:
                    return None, None, None, str(exc)
            if proposed != query.get(key):
                return None, None, None, f"游标筛选或页大小 {key} 与本次请求不匹配。"
        if _cursor_query(query) != token_query:
            return None, None, None, "游标范围配置或筛选已变化。"
    return query, include_spec, exclude_spec, None


def _query_matches_path(query: dict[str, Any], path: str, *, is_dir: bool, include_spec: Any, exclude_spec: Any) -> bool:
    if not _under(path, query["directory"]):
        return False
    if _excluded(path, is_dir=is_dir, patterns=query["exclude"], spec=exclude_spec):
        return False
    # Include patterns select files. Directory rows remain structural scope
    # entries so type changes in the saved directory manifest stay visible.
    if not is_dir and query["include"] and not include_spec.match_file(path):
        return False
    return True


def _manifest_identity_in_scope(query: dict[str, Any], row: dict[str, Any], exclude_spec: Any) -> bool:
    path = row["path"]
    if not _under(path, query["directory"]):
        return False
    return not _excluded(path, is_dir=row["type"] == "directory",
                         patterns=query["exclude"], spec=exclude_spec)


def _kind(info: os.stat_result) -> str:
    if stat.S_ISDIR(info.st_mode):
        return "directory"
    if stat.S_ISREG(info.st_mode):
        return "file"
    return "special"


def _safe_scope_state(project: ProjectFiles, relative: str) -> tuple[str, os.stat_result | None, str | None]:
    """Lstat every existing component; unlike _path_for, retain missing ancestry evidence."""
    current = project.root
    if not relative:
        try:
            info = current.lstat()
        except PermissionError:
            return "unreadable", None, ""
        except OSError:
            return "unreadable", None, ""
        if project._is_reparse_or_symlink(info, current):
            return "link_disallowed", info, ""
        return "present", info, ""
    parts = relative.split("/")
    prefix = ""
    info: os.stat_result | None = None
    for part in parts:
        prefix = f"{prefix}/{part}" if prefix else part
        current = current / part
        try:
            info = current.lstat()
        except FileNotFoundError:
            try:
                if project._is_ignored(prefix, is_dir=True):
                    return "ignored", None, prefix
            except ToolFailure:
                return "ignore_rules_unavailable", None, prefix
            return "missing", None, prefix
        except PermissionError:
            return "unreadable", None, prefix
        except OSError:
            return "unreadable", None, prefix
        if project._is_reparse_or_symlink(info, current):
            return "link_disallowed", info, prefix
        kind = _kind(info)
        try:
            if project._is_ignored(prefix, is_dir=(kind == "directory")):
                return "ignored", info, prefix
        except ToolFailure:
            return "ignore_rules_unavailable", info, prefix
        if prefix != relative and kind != "directory":
            return "blocked_by_non_directory", info, prefix
    return "present", info, relative


def _ignore_rule_metadata(project: ProjectFiles) -> dict[str, Any]:
    """Capture parsed rules and metadata for filters used in this observation."""
    gitignore_files: list[dict[str, Any]] = []
    directories = sorted(
        project._ignore_cache,
        key=lambda path: path.relative_to(project.root).as_posix() if path != project.root else "",
    )
    for directory in directories:
        relative_dir = directory.relative_to(project.root).as_posix()
        if relative_dir == ".":
            relative_dir = ""
        relative = f"{relative_dir}/.gitignore" if relative_dir else ".gitignore"
        path = directory / ".gitignore"
        try:
            info = path.lstat()
        except FileNotFoundError:
            gitignore_files.append({"path": relative, "state": "missing"})
            continue
        except OSError:
            gitignore_files.append({"path": relative, "state": "unreadable"})
            continue
        if project._is_reparse_or_symlink(info, path):
            state = "link_disallowed"
        elif stat.S_ISREG(info.st_mode):
            state = "file"
        else:
            state = "unsupported"
        ignore_rules = project._ignore_cache.get(directory)
        parsed_rules = [
            {"pattern": rule.pattern, "include": rule.include}
            for rule in (ignore_rules.spec.patterns if ignore_rules is not None else [])
        ]
        rules_bytes = json.dumps(parsed_rules, ensure_ascii=False, sort_keys=True,
                                 separators=(",", ":")).encode("utf-8", "strict")
        gitignore_files.append({
            "source": "project_gitignore",
            "path": relative, "state": state,
            "size": int(info.st_size) if state == "file" else None,
            "mtime_ns": getattr(info, "st_mtime_ns", None) if state == "file" else None,
            "parsed_rule_count": len(parsed_rules),
            "parsed_rules_sha256": hashlib.sha256(rules_bytes).hexdigest(),
        })

    def spec_signature(spec: Any) -> dict[str, Any]:
        rules = [
            {"pattern": rule.pattern, "include": rule.include}
            for rule in getattr(spec, "patterns", [])
        ]
        encoded = json.dumps(rules, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":")).encode("utf-8", "strict")
        return {"rule_count": len(rules), "rules_sha256": hashlib.sha256(encoded).hexdigest()}

    return {
        "gitignore_files": gitignore_files,
        "service_default_excludes": spec_signature(project._default_excludes),
        "startup_extra_excludes": spec_signature(project._extra_excludes),
    }


def _gitignore_file_count(metadata: dict[str, Any]) -> int:
    return len(metadata.get("gitignore_files", []))


def _scan_disk(
    project: ProjectFiles,
    query: dict[str, Any],
    include_spec: Any,
    exclude_spec: Any,
    structural_paths: set[str],
    *,
    started: float,
) -> dict[str, Any]:
    project._ignore_cache = {}
    disk_started = time.perf_counter()
    disk_deadline = min(started + MAX_TOTAL_SECONDS, disk_started + MAX_DISK_SECONDS)
    entries: dict[str, dict[str, Any]] = {}
    observed_dirs: set[str] = set()
    skipped: list[dict[str, str]] = []
    skipped_counts: Counter[str] = Counter()
    skipped_prefixes: dict[str, str] = {}
    entry_count = 0
    path_bytes = 0
    root_metadata: dict[str, Any] | None = None
    complete = True
    stop_reason: str | None = None

    def check_budget() -> None:
        nonlocal complete, stop_reason
        if time.perf_counter() >= disk_deadline:
            complete = False
            stop_reason = "disk_time_budget" if time.perf_counter() - disk_started >= MAX_DISK_SECONDS else "total_time_budget"
            raise DiskAuditBudget(stop_reason)
        if time.perf_counter() - started >= MAX_TOTAL_SECONDS:
            complete = False
            stop_reason = "total_time_budget"
            raise DiskAuditBudget(stop_reason)

    def elapsed_budget_reason() -> str | None:
        now = time.perf_counter()
        if now - started >= MAX_TOTAL_SECONDS:
            return "total_time_budget"
        if now - disk_started >= MAX_DISK_SECONDS:
            return "disk_time_budget"
        return None

    def skip(path: str, reason: str, message: str = "") -> None:
        skipped_prefixes[path] = reason
        skipped_counts[reason] += 1
        if len(skipped) < MAX_SKIPPED_PATH_SAMPLES:
            skipped.append({"path": path, "reason": reason, **({"message": message[:240]} if message else {})})

    directory = query["directory"]
    if _excluded(directory, is_dir=True, patterns=query["exclude"], spec=exclude_spec):
        budget_reason = elapsed_budget_reason()
        return {
            "entries": entries, "observed_dirs": observed_dirs, "skipped": skipped,
            "skipped_counts": dict(skipped_counts), "skipped_prefixes": skipped_prefixes,
            "complete": budget_reason is None, "stop_reason": budget_reason, "scope_state": "excluded_by_filter",
            "scope_missing_prefix": None, "entry_count": 0, "path_bytes": 0,
            "fingerprint": _disk_fingerprint(entries, observed_dirs, None, "excluded_by_filter"),
            "ignore_rule_count": 0,
            "root_metadata": None, "disk_started": disk_started,
            "disk_elapsed_ms": int((time.perf_counter() - disk_started) * 1000),
        }
    state, scope_info, missing_prefix = _safe_scope_state(project, directory)
    scope_budget_reason = elapsed_budget_reason()
    if state == "missing":
        ignore_metadata = _ignore_rule_metadata(project)
        budget_reason = scope_budget_reason or elapsed_budget_reason()
        return {
            "entries": entries, "observed_dirs": observed_dirs, "skipped": skipped,
            "skipped_counts": dict(skipped_counts), "skipped_prefixes": skipped_prefixes,
            "complete": budget_reason is None, "stop_reason": budget_reason, "scope_state": state,
            "scope_missing_prefix": missing_prefix, "entry_count": 0, "path_bytes": 0,
            "fingerprint": _disk_fingerprint(entries, observed_dirs, None, state, ignore_metadata),
            "ignore_rule_count": _gitignore_file_count(ignore_metadata),
            "root_metadata": None, "disk_started": disk_started,
            "disk_elapsed_ms": int((time.perf_counter() - disk_started) * 1000),
        }
    if state == "ignored":
        skip(missing_prefix or directory, "ignored")
        ignore_metadata = _ignore_rule_metadata(project)
        budget_reason = scope_budget_reason or elapsed_budget_reason()
        return {
            "entries": entries, "observed_dirs": observed_dirs, "skipped": skipped,
            "skipped_counts": dict(skipped_counts), "skipped_prefixes": skipped_prefixes,
            "complete": budget_reason is None, "stop_reason": budget_reason, "scope_state": state,
            "scope_missing_prefix": None, "entry_count": 0, "path_bytes": 0,
            "fingerprint": _disk_fingerprint(entries, observed_dirs, None, state, ignore_metadata),
            "ignore_rule_count": _gitignore_file_count(ignore_metadata),
            "root_metadata": None, "disk_started": disk_started,
            "disk_elapsed_ms": int((time.perf_counter() - disk_started) * 1000),
        }
    if state != "present" or scope_info is None:
        reason = state
        skip(missing_prefix or directory, reason)
        complete = False
        state_out = state
        ignore_metadata = _ignore_rule_metadata(project)
        stop_reason = scope_budget_reason or elapsed_budget_reason() or "scope_unavailable"
        return {
            "entries": entries, "observed_dirs": observed_dirs, "skipped": skipped,
            "skipped_counts": dict(skipped_counts), "skipped_prefixes": skipped_prefixes,
            "complete": complete, "stop_reason": stop_reason, "scope_state": state_out,
            "scope_missing_prefix": None, "entry_count": 0, "path_bytes": 0,
            "fingerprint": _disk_fingerprint(entries, observed_dirs, None, state_out, ignore_metadata),
            "ignore_rule_count": _gitignore_file_count(ignore_metadata),
            "root_metadata": None, "disk_started": disk_started,
            "disk_elapsed_ms": int((time.perf_counter() - disk_started) * 1000),
        }
    if scope_budget_reason is not None:
        complete = False
        stop_reason = scope_budget_reason

    scope_kind = _kind(scope_info)
    root_metadata = {"kind": scope_kind, "size": int(scope_info.st_size) if scope_kind == "file" else None,
                     "mtime_ns": getattr(scope_info, "st_mtime_ns", None)}
    if directory and _query_matches_path(query, directory, is_dir=(scope_kind == "directory"),
                                         include_spec=include_spec, exclude_spec=exclude_spec):
        if scope_kind == "special":
            skip(directory, "unsupported_disk_type")
            complete = False
            stop_reason = "unsupported_disk_type"
        else:
            entries[directory] = {"path": directory, **root_metadata, "selected": True}

    if scope_kind == "file":
        if directory:
            entries[directory] = {"path": directory, **root_metadata,
                                  "selected": not bool(query["include"]) or include_spec.match_file(directory)}
        ignore_metadata = _ignore_rule_metadata(project)
        fingerprint = _disk_fingerprint(entries, observed_dirs, root_metadata, "file_present", ignore_metadata)
        post_scope_reason = elapsed_budget_reason()
        if post_scope_reason is not None:
            complete = False
            stop_reason = post_scope_reason
        return {
            "entries": entries, "observed_dirs": observed_dirs, "skipped": skipped,
            "skipped_counts": dict(skipped_counts), "skipped_prefixes": skipped_prefixes,
            "complete": complete, "stop_reason": stop_reason, "scope_state": "file_present",
            "scope_missing_prefix": None, "entry_count": 1, "path_bytes": len(directory.encode("utf-8")),
            "fingerprint": fingerprint,
            "ignore_rule_count": _gitignore_file_count(ignore_metadata),
            "root_metadata": root_metadata, "disk_started": disk_started,
            "disk_elapsed_ms": int((time.perf_counter() - disk_started) * 1000),
        }
    if scope_kind != "directory":
        skip(directory, "unsupported_disk_type")
        complete = False
        stop_reason = "unsupported_disk_type"
        ignore_metadata = _ignore_rule_metadata(project)
        fingerprint = _disk_fingerprint(entries, observed_dirs, root_metadata, "special_present", ignore_metadata)
        post_scope_reason = elapsed_budget_reason()
        if post_scope_reason is not None:
            complete = False
            stop_reason = post_scope_reason
        return {
            "entries": entries, "observed_dirs": observed_dirs, "skipped": skipped,
            "skipped_counts": dict(skipped_counts), "skipped_prefixes": skipped_prefixes,
            "complete": complete, "stop_reason": stop_reason, "scope_state": "special_present",
            "scope_missing_prefix": None, "entry_count": 1, "path_bytes": len(directory.encode("utf-8")),
            "fingerprint": fingerprint,
            "ignore_rule_count": _gitignore_file_count(ignore_metadata),
            "root_metadata": root_metadata, "disk_started": disk_started,
            "disk_elapsed_ms": int((time.perf_counter() - disk_started) * 1000),
        }

    stack = [directory]
    while stack:
        check_budget()
        current = stack.pop()
        current_abs = project.root.joinpath(*current.split("/")) if current else project.root
        if _excluded(current, is_dir=True, patterns=query["exclude"], spec=exclude_spec):
            skip(current, "excluded_by_filter")
            continue
        try:
            if current and project._is_ignored(current, is_dir=True):
                skip(current, "ignored")
                continue
        except ToolFailure as exc:
            skip(current, "ignore_rules_unavailable", str(exc))
            complete = False
            stop_reason = "ignore_rules_unavailable"
            continue
        try:
            directory_names: list[tuple[str, os.stat_result]] = []
            with os.scandir(current_abs) as iterator:
                for child in iterator:
                    check_budget()
                    entry_count += 1
                    relative = f"{current}/{child.name}" if current else child.name
                    try:
                        canonical = ProjectFiles._normalise_relative(relative, allow_root=False)
                        encoded = canonical.encode("utf-8", "strict")
                    except (ToolFailure, UnicodeEncodeError) as exc:
                        skip(relative[:240], "invalid_path", str(exc))
                        complete = False
                        stop_reason = "invalid_path"
                        continue
                    path_bytes += len(encoded)
                    if len(canonical) > 4_096:
                        skip(canonical[:240], "path_limit")
                        complete = False
                        stop_reason = "path_limit"
                        continue
                    if entry_count > MAX_DISK_ENTRIES:
                        complete = False
                        stop_reason = "disk_entry_budget"
                        raise DiskAuditBudget(stop_reason)
                    if path_bytes > MAX_DISK_PATH_BYTES:
                        complete = False
                        stop_reason = "disk_path_bytes_budget"
                        raise DiskAuditBudget(stop_reason)
                    if _excluded(canonical, is_dir=False, patterns=query["exclude"], spec=exclude_spec) or _excluded(
                        canonical, is_dir=True, patterns=query["exclude"], spec=exclude_spec
                    ):
                        skip(canonical, "excluded_by_filter")
                        continue
                    try:
                        info = child.stat(follow_symlinks=False)
                    except PermissionError as exc:
                        skip(canonical, "unreadable", str(exc))
                        complete = False
                        stop_reason = "unreadable_path"
                        continue
                    except OSError as exc:
                        skip(canonical, "unreadable", str(exc))
                        complete = False
                        stop_reason = "unreadable_path"
                        continue
                    child_path = os.path.abspath(child.path)
                    if project._is_reparse_or_symlink(info, project.root.__class__(child_path)):
                        skip(canonical, "link_disallowed")
                        complete = False
                        stop_reason = "unsupported_link"
                        continue
                    kind = _kind(info)
                    if kind == "special":
                        skip(canonical, "unsupported_disk_type")
                        complete = False
                        stop_reason = "unsupported_disk_type"
                        continue
                    try:
                        if project._is_ignored(canonical, is_dir=(kind == "directory")):
                            skip(canonical, "ignored")
                            continue
                    except ToolFailure as exc:
                        skip(canonical, "ignore_rules_unavailable", str(exc))
                        complete = False
                        stop_reason = "ignore_rules_unavailable"
                        continue
                    if kind == "directory":
                        entries[canonical] = {
                            "path": canonical, "kind": kind, "size": None,
                            "mtime_ns": getattr(info, "st_mtime_ns", None),
                        }
                        directory_names.append((canonical, info))
                    elif _query_matches_path(query, canonical, is_dir=False,
                                             include_spec=include_spec, exclude_spec=exclude_spec):
                        entries[canonical] = {
                            "path": canonical, "kind": kind, "size": int(info.st_size),
                            "mtime_ns": getattr(info, "st_mtime_ns", None), "selected": True,
                        }
                    elif kind == "file" and canonical in structural_paths:
                        # Retain metadata-only structural observations even when
                        # include filtered this file. A saved directory at the
                        # same path must be reported as type_changed, and old
                        # descendants must be blocked by that actual file.
                        entries[canonical] = {
                            "path": canonical, "kind": kind, "size": int(info.st_size),
                            "mtime_ns": getattr(info, "st_mtime_ns", None), "selected": False,
                        }
            observed_dirs.add(current)
            # Preserve deterministic traversal and permit early bounded stops.
            for child_relative, _info in reversed(directory_names):
                stack.append(child_relative)
        except DiskAuditBudget:
            break
        except PermissionError as exc:
            skip(current, "unreadable", str(exc))
            complete = False
            stop_reason = "unreadable_directory"
        except OSError as exc:
            skip(current, "unreadable", str(exc))
            complete = False
            stop_reason = "unreadable_directory"

    ignore_metadata = _ignore_rule_metadata(project)
    fingerprint = _disk_fingerprint(entries, observed_dirs, root_metadata, "present", ignore_metadata)
    post_fingerprint_reason = elapsed_budget_reason()
    if post_fingerprint_reason is not None:
        complete = False
        stop_reason = post_fingerprint_reason
    return {
        "entries": entries, "observed_dirs": observed_dirs, "skipped": skipped,
        "skipped_counts": dict(skipped_counts), "skipped_prefixes": skipped_prefixes,
        "complete": complete, "stop_reason": stop_reason, "scope_state": "present",
        "scope_missing_prefix": None, "entry_count": entry_count, "path_bytes": path_bytes,
        "fingerprint": fingerprint,
        "ignore_rule_count": _gitignore_file_count(ignore_metadata),
        "root_metadata": root_metadata, "disk_started": disk_started,
        "disk_elapsed_ms": int((time.perf_counter() - disk_started) * 1000),
    }


def _disk_fingerprint(entries: dict[str, dict[str, Any]], observed_dirs: set[str], root_metadata: Any,
                      scope_state: str, ignore_metadata: dict[str, Any] | None = None) -> str:
    digest = hashlib.sha256()
    stable_root = dict(root_metadata or {})
    if stable_root.get("kind") == "directory":
        # Directory mtime is unstable for membership on some filesystems and
        # may reflect children outside the selected file filter. The complete
        # observed path set below binds directory membership directly.
        stable_root.pop("mtime_ns", None)
    digest.update(json.dumps({"state": scope_state, "root": stable_root,
                              "ignore_rules": ignore_metadata or {}}, sort_keys=True,
                         separators=(",", ":")).encode("utf-8", "strict"))
    for path in sorted(entries):
        stable_entry = dict(entries[path])
        if stable_entry.get("kind") == "directory":
            stable_entry.pop("mtime_ns", None)
        digest.update(json.dumps(stable_entry, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8", "strict"))
        digest.update(b"\n")
    for path in sorted(observed_dirs):
        digest.update(b"D\0")
        digest.update(path.encode("utf-8", "strict"))
        digest.update(b"\n")
    return digest.hexdigest()


def _finalize_disk_fingerprint(project: ProjectFiles, scan: dict[str, Any]) -> None:
    """Bind all parsed ignore rules used by both walking and saved-path review."""
    ignore_metadata = _ignore_rule_metadata(project)
    scan["ignore_rule_count"] = _gitignore_file_count(ignore_metadata)
    scan["active_exclusion_rules"] = {
        "service_defaults": ignore_metadata["service_default_excludes"],
        "startup_extra_rules": ignore_metadata["startup_extra_excludes"],
        "parsed_gitignore_file_count": _gitignore_file_count(ignore_metadata),
    }
    scan["fingerprint"] = _disk_fingerprint(
        scan["entries"], scan["observed_dirs"], scan.get("root_metadata"),
        scan["scope_state"], ignore_metadata,
    )
    started = scan.get("disk_started", time.perf_counter())
    elapsed = time.perf_counter() - started
    scan["disk_elapsed_ms"] = int(elapsed * 1000)
    if elapsed >= MAX_DISK_SECONDS:
        scan["complete"] = False
        if scan.get("stop_reason") is None:
            scan["stop_reason"] = "disk_time_budget"
    if time.perf_counter() - started >= MAX_TOTAL_SECONDS:
        scan["complete"] = False
        scan["stop_reason"] = "total_time_budget"


def _prefix_reason(path: str, prefixes: dict[str, str]) -> tuple[str | None, str | None]:
    candidates = [(prefix, reason) for prefix, reason in prefixes.items() if not prefix or path == prefix or path.startswith(prefix + "/")]
    if not candidates:
        return None, None
    prefix, reason = max(candidates, key=lambda item: len(item[0]))
    return prefix, reason


def _disk_absence_state(path: str, scan: dict[str, Any], *, scope: str) -> str:
    prefix, reason = _prefix_reason(path, scan["skipped_prefixes"])
    if reason is not None:
        return reason
    if scan["scope_state"] == "missing":
        return "missing"
    if scan["scope_state"] in {"ignored", "excluded_by_filter"}:
        return scan["scope_state"]
    if scan["scope_state"] in {"unreadable", "link_disallowed", "ignore_rules_unavailable", "blocked_by_non_directory"}:
        return scan["scope_state"]
    if scan["scope_state"] == "file_present" and path != scope:
        return "blocked_by_type_change"
    parts = path.split("/") if path else []
    scope_parts = scope.split("/") if scope else []
    if scope and parts[:len(scope_parts)] != scope_parts:
        return "outside_scope"
    start = len(scope_parts)
    parent = scope
    for component in parts[start:]:
        parent_entry = scan["entries"].get(parent) if parent else None
        if parent_entry is not None and parent_entry.get("kind") == "file":
            return "blocked_by_type_change"
        if parent not in scan["observed_dirs"]:
            return "unobserved"
        candidate = f"{parent}/{component}" if parent else component
        if candidate not in scan["entries"]:
            prefix, reason = _prefix_reason(candidate, scan["skipped_prefixes"])
            if reason is not None:
                return reason
            return "missing"
        parent = candidate
    # The path is represented by an entry that was filtered from files or is a
    # special item; neither is an absence proof.
    return "unobserved"


def _make_differences(
    query: dict[str, Any],
    selected_files: list[dict[str, Any]],
    identity_files: list[dict[str, Any]],
    base_rows: dict[str, list[dict[str, Any]]],
    source_paths: list[str],
    mapped_paths: set[str],
    project: ProjectFiles,
    scan: dict[str, Any],
    include_spec: Any,
    exclude_spec: Any,
) -> tuple[list[dict[str, Any]], dict[str, Any], list[dict[str, str]]]:
    directory = query["directory"]
    manifest = {row["path"]: row for row in identity_files}
    selected_manifest_paths = {row["path"] for row in selected_files}
    evidence_origins: dict[str, set[str]] = {}
    for domain, label in (("node_evidence", "node_evidence"), ("edge_evidence", "edge_evidence")):
        for row in base_rows[domain]:
            path = row["file_path"]
            if path in source_paths and _query_matches_path(query, path, is_dir=False,
                                                            include_spec=include_spec, exclude_spec=exclude_spec):
                evidence_origins.setdefault(path, set()).add(label)
    manifest_paths = set(manifest)
    differences: list[dict[str, Any]] = []
    unobserved: list[dict[str, str]] = []
    unobserved_counts: Counter[str] = Counter()
    compared_manifest = 0
    compared_auxiliary = 0

    if len(source_paths) > MAX_COMPARE_PATHS:
        skipped_paths = source_paths[MAX_COMPARE_PATHS:]
        unobserved_counts["comparison_entry_budget"] = len(skipped_paths)
        for path in skipped_paths[:MAX_UNOBSERVED_SAMPLES]:
            unobserved.append({"path": path, "reason": "comparison_entry_budget"})
        if scan.get("stop_reason") is None:
            scan["stop_reason"] = "comparison_entry_budget"
        scan["complete"] = False
        source_paths = source_paths[:MAX_COMPARE_PATHS]

    for path in source_paths:
        row = manifest.get(path)
        expected = row["type"] if row else "file"
        try:
            canonical = ProjectFiles._normalise_relative(path, allow_root=False)
        except ToolFailure:
            unobserved_counts["invalid_saved_path"] += 1
            if len(unobserved) < MAX_UNOBSERVED_SAMPLES:
                unobserved.append({"path": path[:240], "reason": "invalid_saved_path"})
            continue
        if canonical != path:
            unobserved_counts["noncanonical_saved_path"] += 1
            if len(unobserved) < MAX_UNOBSERVED_SAMPLES:
                unobserved.append({"path": path[:240], "reason": "noncanonical_saved_path"})
            continue
        if row:
            compared_manifest += 1
        else:
            compared_auxiliary += 1
        actual = scan["entries"].get(path)
        origins = []
        if row:
            origins.append("manifest")
        origins.extend(sorted(evidence_origins.get(path, set())))
        if path in mapped_paths:
            origins.append("maps_to")
        if actual is not None:
            actual_kind = actual.get("kind") or actual.get("type")
            if expected != actual_kind:
                differences.append({
                    "kind": "type_changed", "path": path, "expected_type": expected,
                    "actual_type": actual_kind, "size": actual.get("size"),
                    "mtime_ns": actual.get("mtime_ns"), "manifest_member": row is not None,
                    "origins": origins,
                })
            elif expected == "file" and path in selected_manifest_paths and (
                row.get("size") != actual.get("size") or row.get("mtime_ns") != actual.get("mtime_ns")
            ):
                differences.append({
                    "kind": "metadata_changed", "path": path, "expected_type": "file",
                    "actual_type": "file", "saved_size": row.get("size"), "disk_size": actual.get("size"),
                    "saved_mtime_ns": row.get("mtime_ns"), "disk_mtime_ns": actual.get("mtime_ns"),
                    "manifest_member": True, "origins": origins,
                    "interpretation": "仅size/mtime元数据不同；不证明文件正文内容变化。",
                })
            continue
        absence = _disk_absence_state(path, scan, scope=directory)
        if absence == "missing":
            try:
                # The path need not currently exist: current ignore rules can
                # still exclude a stale saved path. Its ancestors were either
                # safely checked as the scope chain or completely traversed.
                if project._is_ignored(path, is_dir=(expected == "directory")):
                    absence = "ignored"
            except ToolFailure:
                absence = "ignore_rules_unavailable"
        if absence == "missing":
            differences.append({
                "kind": "missing", "path": path, "expected_type": expected,
                "actual_type": None, "manifest_member": row is not None, "origins": origins,
                "proof": "安全且完整枚举的父目录未包含该路径，或所选目录祖先已确认不存在。",
            })
        else:
            unobserved_counts[absence] += 1
            if len(unobserved) < MAX_UNOBSERVED_SAMPLES:
                unobserved.append({"path": path, "reason": absence})

    for path, actual in scan["entries"].items():
        if path in manifest_paths or not actual.get("selected", True):
            continue
        kind = actual.get("kind") or actual.get("type")
        origins = sorted(evidence_origins.get(path, set()))
        if path in mapped_paths:
            origins.append("maps_to")
        differences.append({
            "kind": "new_unindexed", "path": path, "expected_type": None,
            "actual_type": kind, "size": actual.get("size"), "mtime_ns": actual.get("mtime_ns"),
            "manifest_member": False, "origins": origins,
        })

    differences.sort(key=lambda item: (item["path"], item["kind"]))
    totals = {
        "selected_manifest_file_count": sum(row["type"] == "file" for row in selected_files),
        "selected_manifest_directory_count": sum(row["type"] == "directory" for row in selected_files),
        "compared_manifest_path_count": compared_manifest,
        "compared_evidence_or_mapping_only_path_count": compared_auxiliary,
        "observed_disk_file_count": sum((row.get("kind") or row.get("type")) == "file" and row.get("selected", True) for row in scan["entries"].values()),
        "observed_file_metadata_for_type_checks_count": sum(
            (row.get("kind") or row.get("type")) == "file" and not row.get("selected", True)
            for row in scan["entries"].values()
        ),
        "observed_disk_directory_count": sum((row.get("kind") or row.get("type")) == "directory" for row in scan["entries"].values()),
        "missing_file_count": sum(item["kind"] == "missing" and item["expected_type"] == "file" for item in differences),
        "missing_directory_count": sum(item["kind"] == "missing" and item["expected_type"] == "directory" for item in differences),
        "new_unindexed_file_count": sum(item["kind"] == "new_unindexed" and item["actual_type"] == "file" for item in differences),
        "new_unindexed_directory_count": sum(item["kind"] == "new_unindexed" and item["actual_type"] == "directory" for item in differences),
        "type_changed_count": sum(item["kind"] == "type_changed" for item in differences),
        "metadata_changed_file_count": sum(item["kind"] == "metadata_changed" for item in differences),
        "difference_count": len(differences),
        "unobserved_saved_path_count": sum(unobserved_counts.values()),
        "unobserved_saved_path_reasons": dict(unobserved_counts),
        "unobserved_unknown_path_count": sum(
            count for reason, count in unobserved_counts.items()
            if reason not in {"ignored", "excluded_by_filter", "outside_scope"}
        ),
    }
    return differences, totals, unobserved


def _owner_query(snapshot: Any, project_id: str, paths: list[str], *, path: str | None,
                 offset: int, limit: int) -> dict[str, dict[str, Any]]:
    if path is not None:
        selected_paths = [path]
    else:
        selected_paths = list(dict.fromkeys(paths))
    if not selected_paths:
        return {}
    marks = ",".join("?" for _ in selected_paths)
    sql = f"""
        WITH direct_owners AS (
            SELECT ne.file_path AS path, 'evidence' AS channel, 'node' AS owner_type,
                   n.node_id AS owner_id, n.name AS owner_name, n.type AS node_type,
                   NULL AS relation, NULL AS source_id, NULL AS target_id
              FROM node_evidence ne JOIN map_nodes n
                ON n.project_id=ne.project_id AND n.node_id=ne.node_id
             WHERE ne.project_id=? AND ne.file_path IN ({marks})
            UNION ALL
            SELECT ee.file_path AS path, 'evidence' AS channel, 'edge' AS owner_type,
                   e.edge_id AS owner_id, s.name || ' → ' || t.name AS owner_name, NULL AS node_type,
                   e.relation AS relation, e.source_id AS source_id, e.target_id AS target_id
              FROM edge_evidence ee JOIN map_edges e
                ON e.project_id=ee.project_id AND e.edge_id=ee.edge_id
              JOIN map_nodes s ON s.project_id=e.project_id AND s.node_id=e.source_id
              JOIN map_nodes t ON t.project_id=e.project_id AND t.node_id=e.target_id
             WHERE ee.project_id=? AND ee.file_path IN ({marks})
            UNION ALL
            SELECT f.path AS path, 'maps_to' AS channel, 'edge' AS owner_type,
                   e.edge_id AS owner_id, s.name || ' → ' || t.name AS owner_name, NULL AS node_type,
                   e.relation AS relation, e.source_id AS source_id, e.target_id AS target_id
              FROM map_edges e JOIN map_nodes f
                ON f.project_id=e.project_id AND f.node_id=e.target_id AND f.type='File'
              JOIN map_nodes s ON s.project_id=e.project_id AND s.node_id=e.source_id
              JOIN map_nodes t ON t.project_id=e.project_id AND t.node_id=e.target_id
             WHERE e.project_id=? AND e.relation='maps_to' AND f.path IN ({marks})
        ), grouped_owners AS (
            SELECT path, owner_type, owner_id, MAX(owner_name) AS owner_name,
                   MAX(node_type) AS node_type, MAX(relation) AS relation,
                   MAX(source_id) AS source_id, MAX(target_id) AS target_id,
                   GROUP_CONCAT(DISTINCT channel) AS owner_channels,
                   COUNT(DISTINCT channel) AS association_count
              FROM direct_owners
             GROUP BY path, owner_type, owner_id
        ), ranked AS (
            SELECT *, ROW_NUMBER() OVER (PARTITION BY path ORDER BY owner_type, owner_id) AS owner_row,
                   COUNT(*) OVER (PARTITION BY path) AS owner_total,
                   SUM(CASE WHEN instr(owner_channels, 'maps_to') > 0 THEN 1 ELSE 0 END) OVER (PARTITION BY path) AS mapping_owner_total,
                   SUM(CASE WHEN instr(owner_channels, 'evidence') > 0 THEN 1 ELSE 0 END) OVER (PARTITION BY path) AS evidence_owner_total,
                   SUM(association_count) OVER (PARTITION BY path) AS association_row_total
              FROM grouped_owners
        )
        SELECT * FROM ranked
         WHERE path IN ({marks}) AND owner_row>? AND owner_row<=?
         ORDER BY path, owner_row
    """
    repeated = (project_id, *selected_paths, project_id, *selected_paths, project_id, *selected_paths, *selected_paths)
    owner_rows = snapshot.read_rows(sql, (*repeated, offset, offset + limit))
    result: dict[str, dict[str, Any]] = {
        current: {"owners": [], "owner_total": 0, "mapping_owner_count": 0,
                  "evidence_owner_count": 0, "association_row_total": 0}
        for current in selected_paths
    }
    for row in owner_rows:
        current = row["path"]
        item = {
            "owner_type": row["owner_type"], "owner_id": row["owner_id"],
            "name": row["owner_name"], "node_type": row["node_type"], "relation": row["relation"],
            "source_id": row["source_id"], "target_id": row["target_id"],
        }
        channels = str(row["owner_channels"] or "").split(",")
        item["channels"] = sorted(set(channels))
        item.pop("channel", None)
        result[current]["owners"].append(item)
        result[current]["owner_total"] = row["owner_total"]
        result[current]["mapping_owner_count"] = row["mapping_owner_total"]
        result[current]["evidence_owner_count"] = row["evidence_owner_total"]
        result[current]["association_row_total"] = row["association_row_total"]
    return result


def audit_manifest_disk(
    semantic: Any,
    project_id: str,
    *,
    directory: str | None = None,
    scope_name: str | None = None,
    include: list[str] | None = None,
    exclude: list[str] | None = None,
    limit: int | None = None,
    owner_limit: int | None = None,
    cursor: str | None = None,
) -> dict[str, Any]:
    """Compare persisted manifest paths with a bounded, metadata-only disk observation."""
    started = time.perf_counter()
    if project_id not in semantic.projects:
        return _failure(project_id, "unknown_project", "未配置此项目。")
    if cursor is not None and (not isinstance(cursor, str) or not cursor or len(cursor) > 8192):
        return _failure(project_id, "invalid_cursor", "游标必须是最多 8192 字符的非空字符串。")

    requested = {
        "directory": directory, "scope_name": scope_name, "include": include,
        "exclude": exclude, "limit": limit, "owner_limit": owner_limit,
    }
    cursor_token: dict[str, Any] | None = None
    token_query: dict[str, Any] | None = None
    if cursor is not None:
        # Validate signature and query after opening the read snapshot.
        pass

    try:
        # Resolve the signed token and saved manifest against one database snapshot.
        with open_read_snapshot(semantic, project_id) as snapshot:
            if snapshot is None:
                return _failure(project_id, "map_store_error", "地图数据库缺少版本密钥或项目记录。")
            _constrain_snapshot_to_total(snapshot, started)
            baseline, base_rows = snapshot.baseline()
            if cursor is not None:
                cursor_token = decode_cursor(semantic, snapshot, cursor, kind="manifest_disk_audit")
                if cursor_token is None:
                    return _failure(project_id, "invalid_cursor", "游标与工具或项目不匹配。")
                if cursor_token.get("baseline") != baseline:
                    return _failure(project_id, "stale_cursor", "地图、清单、Evidence、freshness 或范围配置已变化；请重新查询。")
                token_query = cursor_token.get("query")
                if not isinstance(token_query, dict):
                    return _failure(project_id, "invalid_cursor", "审计游标缺少有效筛选。")
                page_kind = cursor_token.get("page_kind")
                offset = cursor_token.get("offset")
                if page_kind not in {"files", "owners"} or type(offset) is not int or offset < 0:
                    return _failure(project_id, "invalid_cursor", "审计游标页信息无效。")
                if page_kind == "owners":
                    path = cursor_token.get("path")
                    diff_kind = cursor_token.get("diff_kind")
                    if not isinstance(path, str) or diff_kind not in {"missing", "new_unindexed", "type_changed", "metadata_changed"}:
                        return _failure(project_id, "invalid_cursor", "owner 游标目标无效。")
                    effective, _include_spec, _exclude_spec, err = _resolve_request_query(
                        semantic.projects[project_id], snapshot.project, requested, token_query,
                    )
                    if err:
                        return _failure(project_id, "invalid_cursor", err)
                    if _cursor_query(effective) != token_query:
                        return _failure(project_id, "invalid_cursor", "owner 游标筛选与本次请求不匹配。")
                    owners = _owner_query(snapshot, project_id, [], path=path, offset=offset,
                                          limit=token_query["owner_limit"])
                    info = owners[path]
                    total = info["owner_total"]
                    if offset > total:
                        return _failure(project_id, "invalid_cursor", "owner 游标偏移超过当前 owner 总数。")
                    end = offset + len(info["owners"])
                    next_cursor = None
                    if end < total:
                        next_cursor = cursor_from(semantic, snapshot, kind="manifest_disk_audit", payload={
                            "baseline": baseline, "query": token_query, "page_kind": "owners",
                            "offset": end, "path": path, "diff_kind": diff_kind,
                        })
                    response = {
                        "ok": True, "project_id": project_id, "page_kind": "owners",
                        "effective_query": _public_query(effective), "baseline": baseline,
                        "disk_observation": {"performed_this_call": False,
                            "note": "此独立 owner 页只读取同一地图基线的直接 maps_to/Evidence owner；磁盘状态来自生成该游标的文件页。"},
                        "entry": {"kind": diff_kind, "path": path},
                        "owners": info["owners"],
                        "owners_page": {"offset": offset, "limit": token_query["owner_limit"],
                            "total": total, "mapping_owner_count": info["mapping_owner_count"],
                            "evidence_owner_count": info["evidence_owner_count"],
                            "association_row_total": info["association_row_total"],
                            "next_cursor": next_cursor, "complete": next_cursor is None},
                        "complete": next_cursor is None, "truncated": False,
                        "owner_scope": "仅直接 maps_to 关系与该路径的 node/edge Evidence，不沿语义邻接递归。",
                    }
                    if time.perf_counter() - started >= MAX_TOTAL_SECONDS:
                        return query_budget_error(project_id, "total_time_budget")
                    if json_size(response) > MAX_OUTPUT_BYTES:
                        return _failure(project_id, "audit_owner_item_too_large", "单页 owner 信息超过输出预算；请降低 owner_limit。", complete=False, truncated=True)
                    if time.perf_counter() - started >= MAX_TOTAL_SECONDS:
                        return query_budget_error(project_id, "total_time_budget")
                    return response
            else:
                page_kind = "files"
                offset = 0

            # Resolve explicit filters from the same DB snapshot as its saved profile.
            query, include_spec, exclude_spec, error = _resolve_request_query(
                semantic.projects[project_id], snapshot.project, requested, token_query,
            )
            if error:
                return _failure(project_id, "unknown_scope" if error.startswith("未知 scope_name") else "invalid_input", error)
            selected_files = [
                row for row in base_rows["files"]
                if _query_matches_path(query, row["path"], is_dir=row["type"] == "directory",
                                       include_spec=include_spec, exclude_spec=exclude_spec)
            ]
            identity_files = [
                row for row in base_rows["files"]
                if _manifest_identity_in_scope(query, row, exclude_spec)
            ]
            evidence = base_rows
            directory_value = query["directory"]
            sql = "SELECT DISTINCT f.path FROM map_edges e JOIN map_nodes f ON f.project_id=e.project_id AND f.node_id=e.target_id WHERE e.project_id=? AND e.relation='maps_to' AND f.type='File'"
            params: list[Any] = [project_id]
            if directory_value:
                sql += " AND (f.path=? OR substr(f.path,1,?)=?)"
                params.extend([directory_value, len(directory_value) + 1, directory_value + "/"])
            mapped_rows = snapshot.read_rows(sql, tuple(params))
            mapped_paths = {
                row["path"] for row in mapped_rows
                if _query_matches_path(query, row["path"], is_dir=False,
                                      include_spec=include_spec, exclude_spec=exclude_spec)
            }
            saved_paths = {row["path"] for row in selected_files}
            source_paths = set(saved_paths) | set(mapped_paths)
            for domain in ("node_evidence", "edge_evidence"):
                source_paths.update(
                    row["file_path"] for row in evidence[domain]
                    if _query_matches_path(query, row["file_path"], is_dir=False,
                                           include_spec=include_spec, exclude_spec=exclude_spec)
                )
            source_paths_sorted = sorted(source_paths)
            first_baseline = baseline
    except ReadBudgetExceeded as exc:
        return query_budget_error(project_id, exc.reason)
    except CursorTooLarge as exc:
        return _failure(project_id, "cursor_too_large", str(exc), complete=False, truncated=True)
    except sqlite3.Error as exc:
        if any(reason in str(exc).casefold() for reason in ("interrupted", "locked", "busy")):
            return query_budget_error(project_id, "sqlite_budget")
        return _failure(project_id, "map_store_error", str(exc))
    except (ToolFailure, UnicodeEncodeError, TypeError, ValueError) as exc:
        message = exc.message if isinstance(exc, ToolFailure) else str(exc)
        return _failure(project_id, "invalid_input", message)

    if time.perf_counter() - started >= MAX_TOTAL_SECONDS:
        return query_budget_error(project_id, "total_time_budget")
    include_spec, exclude_spec = include_spec, exclude_spec
    scan = _scan_disk(
        semantic.projects[project_id], query, include_spec, exclude_spec,
        {row["path"] for row in identity_files if row["type"] == "directory"},
        started=started,
    )
    # Include-filtered manifest files are not independently audited as missing,
    # but their saved identity is still needed to recognize a file↔directory
    # type transition at the same path.
    source_path_set = set(source_paths_sorted)
    selected_source_paths = set(source_paths_sorted)
    for row in identity_files:
        if row["type"] != "file" or row["path"] in selected_source_paths:
            continue
        observed = scan["entries"].get(row["path"])
        if observed is not None and observed.get("kind") != "file":
            source_path_set.add(row["path"])
    source_paths_sorted = sorted(source_path_set)
    differences, totals, unobserved_paths = _make_differences(
        query, selected_files, identity_files, evidence, source_paths_sorted, set(mapped_paths),
        semantic.projects[project_id], scan, include_spec, exclude_spec,
    )
    _finalize_disk_fingerprint(semantic.projects[project_id], scan)
    if cursor_token is not None:
        if cursor_token.get("disk_fingerprint") != scan["fingerprint"]:
            return _failure(project_id, "stale_cursor", "磁盘路径或size/mtime元数据观察已变化；请重新查询。",
                            complete=False, truncated=True)
    if time.perf_counter() - started >= MAX_TOTAL_SECONDS:
        return query_budget_error(project_id, "total_time_budget")

    # Reopen one bounded snapshot for owner details and make sure no DB change
    # slipped between saved-manifest selection and the metadata walk.
    try:
        with open_read_snapshot(semantic, project_id) as snapshot:
            if snapshot is None:
                return _failure(project_id, "map_store_error", "地图数据库缺少版本密钥或项目记录。")
            _constrain_snapshot_to_total(snapshot, started)
            current_baseline, _current_rows = snapshot.baseline()
            if current_baseline != first_baseline:
                return _failure(project_id, "stale_cursor", "扫描期间地图或清单基线发生变化；请重新查询。", complete=False, truncated=True)
            if cursor_token is not None and cursor_token.get("page_kind") == "files":
                offset = cursor_token["offset"]
            start = offset
            if scan["complete"]:
                page_items = differences[start:start + query["limit"]]
            else:
                # A partial traversal returns only a bounded sample and never
                # fabricates a continuation that could imply a complete scan.
                page_items = differences[:query["limit"]]
                start = 0
            owner_data = _owner_query(snapshot, project_id, [item["path"] for item in page_items],
                                      path=None, offset=0, limit=query["owner_limit"])
            entries: list[dict[str, Any]] = []
            for item in page_items:
                owner_info = owner_data.get(item["path"], {
                    "owners": [], "owner_total": 0, "mapping_owner_count": 0,
                    "evidence_owner_count": 0, "association_row_total": 0,
                })
                owner_end = len(owner_info["owners"])
                owner_next = None
                if owner_end < owner_info["owner_total"]:
                    owner_next = cursor_from(semantic, snapshot, kind="manifest_disk_audit", payload={
                        "baseline": first_baseline, "query": _cursor_query(query), "page_kind": "owners",
                        "offset": owner_end, "path": item["path"], "diff_kind": item["kind"],
                    })
                entries.append({
                    **item,
                    "owners": owner_info["owners"], "owner_total": owner_info["owner_total"],
                    "mapping_owner_count": owner_info["mapping_owner_count"],
                    "evidence_owner_count": owner_info["evidence_owner_count"],
                    "association_row_total": owner_info["association_row_total"],
                    "owners_complete": owner_next is None, "owners_next_cursor": owner_next,
                })
            end = start + len(entries)
            next_file_cursor = None
            if scan["complete"] and end < len(differences):
                next_file_cursor = cursor_from(semantic, snapshot, kind="manifest_disk_audit", payload={
                    "baseline": first_baseline, "query": _cursor_query(query), "page_kind": "files",
                    "offset": end, "disk_fingerprint": scan["fingerprint"],
                })
            public_query = _public_query(query)
            response = {
                "ok": True, "project_id": project_id, "page_kind": "files",
                "effective_query": public_query,
                "baseline": first_baseline,
                "manifest_scope": {
                    "basis": "持久化 files 清单 + 所选范围内已保存 Evidence / maps_to File 路径。",
                    "selected_manifest_file_count": totals["selected_manifest_file_count"],
                    "selected_manifest_directory_count": totals["selected_manifest_directory_count"],
                    "latest_refresh": _latest_refresh(evidence["refresh_runs"]),
                    "note": "局部或过滤刷新会留下范围外/历史目录项；本审计只按当前筛选逐路径对账。",
                },
                "disk_observation": {
                    "scope_state": scan["scope_state"], "complete": scan["complete"],
                    "stop_reason": scan["stop_reason"], "observed_file_count": totals["observed_disk_file_count"],
                    "observed_directory_count": totals["observed_disk_directory_count"],
                    "enumerated_entries": scan["entry_count"], "path_bytes": scan["path_bytes"],
                    "elapsed_ms": scan["disk_elapsed_ms"], "skipped_path_counts": scan["skipped_counts"],
                    "skipped_paths": scan["skipped"],
                    "fingerprint": scan["fingerprint"], "fingerprint_basis": "路径、类型、文件size/mtime_ns、实际解析的.gitignore pattern/include序列哈希、服务默认与当前启动额外排除规则签名；目录membership通过完整路径集合绑定，不使用目录mtime；不读取/哈希源码正文。",
                    "ignore_rule_file_count": scan.get("ignore_rule_count", 0),
                    "active_exclusion_rules": scan.get("active_exclusion_rules"),
                    "snapshot": False,
                    "ignore_rules": "由 ProjectFiles 当前规则执行；必要时读取边界内 .gitignore 规则文件，不读取源码正文。启动额外排除规则的完整列表不在本工具响应中。",
                    "metadata_changed_interpretation": "size/mtime变化只表示元数据不同，不证明内容变化。",
                },
                "totals": totals,
                "totals_exact": bool(scan["complete"] and not totals["unobserved_unknown_path_count"]),
                "unobserved_saved_paths": unobserved_paths,
                "differences": entries,
                "file_page": {
                    "offset": start, "limit": query["limit"], "known_total": len(differences),
                    "complete": bool(scan["complete"] and next_file_cursor is None),
                    "next_cursor": next_file_cursor,
                    "truncated": not scan["complete"],
                    "stop_reason": scan["stop_reason"] if not scan["complete"] else (None if next_file_cursor is None else "page_limit"),
                },
                "all_owners_complete": all(entry["owners_complete"] for entry in entries),
                "owner_scope": "仅直接 maps_to 关系与该路径的 node/edge Evidence，不沿语义邻接递归。",
                "complete": bool(scan["complete"] and next_file_cursor is None),
                "truncated": not scan["complete"],
                "stop_reason": scan["stop_reason"] if not scan["complete"] else (None if next_file_cursor is None else "page_limit"),
                "refresh_performed": False, "content_read_or_hashed": False,
                "graph_or_freshness_written": False,
                "budget": {
                    "max_disk_seconds": MAX_DISK_SECONDS, "max_total_seconds": MAX_TOTAL_SECONDS,
                    "max_disk_entries": MAX_DISK_ENTRIES, "max_disk_path_bytes": MAX_DISK_PATH_BYTES,
                    "max_compared_saved_paths": MAX_COMPARE_PATHS,
                    "database_snapshot_per_phase_seconds": 2.0, "max_output_bytes": MAX_OUTPUT_BYTES,
                },
                "elapsed_ms": int((time.perf_counter() - started) * 1000),
                "note": "移动/重命名仅显示各自 missing 与 new_unindexed 候选，不自动配对或断言语义等价；被排除、忽略、不可读、链接或预算中断覆盖的路径不会被报告为 missing。",
            }
            while json_size(response) > MAX_OUTPUT_BYTES and response["differences"]:
                if len(response["differences"]) == 1:
                    last = response["differences"][0]
                    if last["owners"]:
                        last["owners"].pop()
                        owner_end = (start + len(response["differences"]) - 1) * 0 + len(last["owners"])
                        if len(last["owners"]) < last["owner_total"]:
                            last["owners_complete"] = False
                            last["owners_next_cursor"] = cursor_from(semantic, snapshot, kind="manifest_disk_audit", payload={
                                "baseline": first_baseline, "query": _cursor_query(query), "page_kind": "owners",
                                "offset": len(last["owners"]), "path": last["path"], "diff_kind": last["kind"],
                            })
                        response["all_owners_complete"] = all(item["owners_complete"] for item in response["differences"])
                    else:
                        return _failure(project_id, "audit_item_too_large", "单条差异或摘要超过输出预算；请缩小范围。", complete=False, truncated=True, continuation_unavailable=True)
                elif scan["complete"]:
                    response["differences"].pop()
                    end = start + len(response["differences"])
                    next_file_cursor = cursor_from(semantic, snapshot, kind="manifest_disk_audit", payload={
                        "baseline": first_baseline, "query": _cursor_query(query), "page_kind": "files",
                        "offset": end, "disk_fingerprint": scan["fingerprint"],
                    }) if end < len(differences) else None
                    response["file_page"].update(next_cursor=next_file_cursor, complete=next_file_cursor is None,
                                                 stop_reason="output_budget", truncated=True)
                    response.update(complete=False, truncated=True, stop_reason="output_budget")
                else:
                    response["differences"].pop()
                    response["file_page"].update(complete=False, truncated=True, stop_reason="output_budget")
                    response.update(complete=False, truncated=True, stop_reason="output_budget")
            response["elapsed_ms"] = int((time.perf_counter() - started) * 1000)
            if json_size(response) > MAX_OUTPUT_BYTES:
                return _failure(project_id, "audit_output_too_large", "审计摘要超过输出预算；请缩小目录或范围。", complete=False, truncated=True)
            if time.perf_counter() - started >= MAX_TOTAL_SECONDS:
                return query_budget_error(project_id, "total_time_budget")
            return response
    except ReadBudgetExceeded as exc:
        return query_budget_error(project_id, exc.reason)
    except CursorTooLarge as exc:
        return _failure(project_id, "cursor_too_large", str(exc), complete=False, truncated=True)
    except sqlite3.Error as exc:
        if any(reason in str(exc).casefold() for reason in ("interrupted", "locked", "busy")):
            return query_budget_error(project_id, "sqlite_budget")
        return _failure(project_id, "map_store_error", str(exc))
    except DiskAuditBudget as exc:
        return query_budget_error(project_id, exc.reason)
    except (ToolFailure, UnicodeEncodeError, TypeError, ValueError) as exc:
        message = exc.message if isinstance(exc, ToolFailure) else str(exc)
        return _failure(project_id, "invalid_input", message)


def _latest_refresh(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not rows:
        return None
    row = max(rows, key=lambda item: (item.get("started_at") or "", item.get("refresh_id") or ""))
    return {key: row.get(key) for key in ("refresh_id", "scope", "filters_json", "status", "started_at", "finished_at")}


def _public_query(query: dict[str, Any]) -> dict[str, Any]:
    profile = {
        "directory": query["directory"], "include": query["include"], "exclude": query["exclude"],
        "scope_name": query["scope_name"],
    }
    encoded = json.dumps(profile, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8", "strict")
    result = {key: query[key] for key in ("scope_name", "directory", "limit", "owner_limit")}
    if len(encoded) <= 6_000:
        result.update(include=query["include"], exclude=query["exclude"])
    else:
        result["path_filters_summary"] = {
            "details_omitted_for_output_budget": True,
            "configuration_sha256": hashlib.sha256(encoded).hexdigest(),
            "include_pattern_count": len(query["include"]), "exclude_pattern_count": len(query["exclude"]),
        }
    if query.get("scope_description"):
        result["scope_description"] = query["scope_description"]
    result["directory_rows"] = "include 只筛选文件；所选目录中的目录行作为结构元数据仍参与差异比较。"
    return result
