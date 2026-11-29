from __future__ import annotations

from project_preview.response_profile import output_json_size

import json
import sqlite3
import stat
import time
from typing import Any

from project_preview.filesystem import (
    MAX_PREVIEW_LINES,
    MAX_PREVIEW_OUTPUT_BYTES,
    ProjectFiles,
    ToolFailure,
)
from project_preview.page_contract import page_status
from project_preview.store import StoreError
from project_preview.versions import (
    MAX_VERSION_FILE_BYTES,
    MAX_VERSION_HASH_SECONDS,
    VERSION_CHUNK_BYTES,
    SnapshotResult,
    VersionResult,
    read_versioned_snapshot,
)


MAX_PREVIEW_BATCH_FILES = 8
MAX_PREVIEW_BATCH_REQUESTS = 128
MAX_PREVIEW_BATCH_INPUT_BYTES = 128_000
MAX_PREVIEW_BATCH_OUTPUT_BYTES = 48_000
MAX_PREVIEW_BATCH_HASH_BYTES = 64 * 1024 * 1024
MAX_PREVIEW_BATCH_SECONDS = 10.0
MAX_PREVIEW_BATCH_OFFSET = (1 << 63) - 1
_MIN_FALLBACK_SECONDS = 0.01


def _json_size(value: Any) -> int:
    return output_json_size(value)


def _bounded_json_size(value: Any, remaining: int, *, depth: int = 0) -> int:
    """Measure JSON input without constructing a serialized copy of a large request."""
    if remaining < 0 or depth > 20:
        return remaining + 1
    if value is None:
        return 4
    if value is True:
        return 4
    if value is False:
        return 5
    if type(value) is int:
        # Avoid converting an adversarially large integer just to reject it.
        if value.bit_length() > max(64, remaining * 4):
            return remaining + 1
        return len(str(value))
    if type(value) is float:
        return len(json.dumps(value, allow_nan=False))
    if type(value) is str:
        if len(value) > remaining:
            return remaining + 1
        return len(json.dumps(value, ensure_ascii=True, separators=(",", ":")))
    if type(value) is list:
        total = 2 + max(0, len(value) - 1)
        for item in value:
            left = remaining - total
            if left < 0:
                return remaining + 1
            total += _bounded_json_size(item, left, depth=depth + 1)
            if total > remaining:
                return remaining + 1
        return total
    if type(value) is dict:
        total = 2 + max(0, len(value) - 1)
        for key, item in value.items():
            left = remaining - total
            if left < 0 or type(key) is not str:
                return remaining + 1
            total += _bounded_json_size(key, left, depth=depth + 1) + 1
            left = remaining - total
            if left < 0:
                return remaining + 1
            total += _bounded_json_size(item, left, depth=depth + 1)
            if total > remaining:
                return remaining + 1
        return total
    return remaining + 1


def _invalid_batch(message: str, *, project_id: str, request_count: int | None = None) -> dict[str, Any]:
    response: dict[str, Any] = {
        "ok": False,
        "error": "invalid_input",
        "message": message,
        "project_id": project_id,
        "results": [],
    }
    if request_count is not None:
        response.update({"requested": request_count, "processed": 0, "remaining": request_count})
    return response


def _measure_requests(requests: list[Any]) -> int | None:
    try:
        size = _bounded_json_size(requests, MAX_PREVIEW_BATCH_INPUT_BYTES)
    except (TypeError, ValueError, RecursionError):
        return None
    return size if size <= MAX_PREVIEW_BATCH_INPUT_BYTES else None


def _is_utf8(value: str) -> bool:
    try:
        value.encode("utf-8")
        return True
    except UnicodeEncodeError:
        return False


def _set_unavailable(result: dict[str, Any], reason: str | None) -> None:
    result.update(
        version_token=None,
        version_token_status="unavailable",
        version_token_reason=reason or "unavailable",
        source_mtime_ns=None,
        source_size=None,
    )


def _apply_version(result: dict[str, Any], version: VersionResult | None) -> None:
    if version is not None and version.token:
        result.update(
            version_token=version.token,
            version_token_status="available",
            version_token_reason=None,
            source_mtime_ns=version.mtime_ns,
            source_size=version.size,
        )
    else:
        _set_unavailable(result, version.reason if version is not None else None)


def _capture_snapshot(
    project: ProjectFiles,
    project_id: str,
    path: str,
    secret: bytes,
    *,
    max_file_bytes: int,
    max_seconds: float,
) -> tuple[str | None, SnapshotResult]:
    """Use ProjectFiles path rules and the same one-read token snapshot primitive as preview."""
    project._ignore_cache = {}
    try:
        relative, file_path = project._path_for(path)
        info = file_path.lstat()
        if project._is_reparse_or_symlink(info, file_path):
            return relative, SnapshotResult(None, VersionResult(None, "path_changed", 0))
        if not stat.S_ISREG(info.st_mode):
            return relative, SnapshotResult(None, VersionResult(None, "not_regular_file", 0))
        if project._is_ignored(relative, is_dir=False):
            return relative, SnapshotResult(None, VersionResult(None, "ignored", 0))
        if info.st_size > MAX_VERSION_FILE_BYTES:
            return relative, SnapshotResult(None, VersionResult(None, "file_too_large", 0))
        if info.st_size > max_file_bytes:
            return relative, SnapshotResult(None, VersionResult(None, "batch_byte_budget", 0))
        snapshot = read_versioned_snapshot(
            file_path,
            project_id,
            relative,
            secret,
            max_file_bytes=max_file_bytes,
            max_seconds=max_seconds,
        )
        version = snapshot.version
        # The snapshot reader checks in 256 KiB chunks. Reserve one chunk at the
        # caller so a file that grows during reading cannot cross the batch cap.
        if version.reason == "file_too_large" and max_file_bytes < MAX_VERSION_FILE_BYTES:
            version = VersionResult(None, "batch_byte_budget", version.bytes_hashed)
            snapshot = SnapshotResult(None, version)
        return relative, snapshot
    except ToolFailure as exc:
        return None, SnapshotResult(None, VersionResult(None, exc.code, 0))
    except FileNotFoundError:
        return None, SnapshotResult(None, VersionResult(None, "not_found", 0))
    except PermissionError:
        return None, SnapshotResult(None, VersionResult(None, "unreadable", 0))
    except OSError:
        return None, SnapshotResult(None, VersionResult(None, "unavailable", 0))


def _preview_with_snapshot_metadata(
    project: ProjectFiles,
    *,
    path: str,
    start_line: int,
    line_count: int,
    snapshot: bytearray | None,
    version: VersionResult | None,
) -> dict[str, Any]:
    result = project.preview(
        path=path,
        start_line=start_line,
        line_count=line_count,
        _snapshot=snapshot,
    )
    if not result.get("ok"):
        _set_unavailable(
            result,
            (version.reason if version is not None else None)
            or result.get("error")
            or "preview_failed",
        )
        return result
    _apply_version(result, version)

    lines = result.get("lines", [])
    effective_count = min(line_count, MAX_PREVIEW_LINES)
    while lines and project._json_size(result) > MAX_PREVIEW_OUTPUT_BYTES:
        lines.pop()
        next_line = lines[-1]["line_number"] + 1 if lines else start_line
        result.update(
            truncated=True,
            reason="output_budget",
            next_start_line=next_line,
            continuation=(
                f"预览输出达到 {MAX_PREVIEW_OUTPUT_BYTES} 字节预算；再次调用 "
                f"preview(path={path!r}, start_line={next_line}, line_count={effective_count})。"
            ),
        )
        result.update(page_status(True, truncation_reason="output_budget"))
    return result


def _set_batch_output_truncation(item: dict[str, Any], *, fallback_start: int) -> None:
    lines = item.get("lines")
    if not isinstance(lines, list):
        return
    next_line = lines[-1]["line_number"] + 1 if lines else fallback_start
    item.update(
        truncated=True,
        reason="output_budget",
        next_start_line=next_line,
        continuation=f"批量输出达到预算；使用 next_start_line={next_line} 继续此文件。",
    )
    item.update(page_status(True, truncation_reason="output_budget"))


def _minimal_item(item: dict[str, Any], *, fallback_start: int) -> dict[str, Any]:
    compact = dict(item)
    compact["lines"] = []
    _set_batch_output_truncation(compact, fallback_start=fallback_start)
    message = compact.get("message")
    if isinstance(message, str):
        encoded = message.encode("utf-8")
        if len(encoded) > 512:
            compact["message"] = encoded[:509].decode("utf-8", errors="ignore") + "..."
    return compact


def _item_output_budget_error(request_index: int, raw_request: Any = None) -> dict[str, Any]:
    result = {
        "request_index": request_index,
        "ok": False,
        "error": "item_output_budget",
        "message": "此项无法在批量输出预算内返回；请单独调用 preview。",
        "version_token": None,
        "version_token_status": "unavailable",
        "version_token_reason": "output_budget",
        "lines": [],
        "truncated": True,
        "reason": "output_budget",
        "next_start_line": None,
        "continuation": None,
    }
    if isinstance(raw_request, dict):
        start_line = raw_request.get("start_line", 1)
        line_count = raw_request.get("line_count", 80)
        if type(start_line) is int and 1 <= start_line <= MAX_PREVIEW_BATCH_OFFSET:
            result["start_line"] = start_line
        if type(line_count) is int and 1 <= line_count <= MAX_PREVIEW_BATCH_OFFSET:
            result["line_count"] = min(line_count, MAX_PREVIEW_LINES)
    return result


def _response_size(response: dict[str, Any]) -> int:
    return _json_size(response)


def _update_page_fields(
    response: dict[str, Any], *, total_requests: int, offset: int, stop_reason: str | None
) -> None:
    processed = len(response["results"])
    remaining = max(0, total_requests - offset - processed)
    response.update(
        requested=total_requests,
        processed=processed,
        remaining=remaining,
        offset=offset,
        next_offset=(offset + processed) if remaining and stop_reason != "item_output_budget" else None,
        complete=(remaining == 0),
        truncated=(remaining > 0 and stop_reason not in {None, "page_limit"}),
        stop_reason=stop_reason if remaining else None,
        output_limited=(remaining > 0 and stop_reason in {"output_budget", "item_output_budget"}),
    )


def _finalize_response(response: dict[str, Any]) -> dict[str, Any]:
    response["work"]["output_bytes"] = 0
    for _ in range(4):
        size = _response_size(response)
        if response["work"]["output_bytes"] == size:
            break
        response["work"]["output_bytes"] = size
    return response


def _existing_version_secret(index: Any, *, deadline: float) -> bytes | None:
    """Read the persisted secret without creating it as ProjectIndex.preview does."""
    try:
        remaining_seconds = max(0.0, deadline - time.monotonic())
        busy_timeout_ms = max(0, int(remaining_seconds * 1000))
        with index.store._connection() as connection:
            connection.execute(f"PRAGMA busy_timeout = {busy_timeout_ms}")
            connection.execute("PRAGMA query_only = ON")
            row = connection.execute(
                "SELECT version_secret FROM map_metadata WHERE singleton = 1"
            ).fetchone()
        return bytes(row[0]) if row is not None else None
    except (StoreError, sqlite3.Error, OSError, ValueError):
        return None


def preview_many(
    index: Any,
    project_id: str,
    requests: list[dict[str, Any]],
    *,
    offset: int = 0,
) -> dict[str, Any]:
    """Return bounded, ordered previews; each item retains its own input index and token state.

    ``requested`` is the full input count; ``processed`` is this response page, and
    ``remaining`` excludes the already-consumed ``offset``. Reusing ``next_offset`` with
    the same list re-reads the next files and does not promise that they still have the
    same contents.
    """
    if type(offset) is not int or offset < 0 or offset > MAX_PREVIEW_BATCH_OFFSET:
        return _invalid_batch("offset 必须为受支持范围内的非负整数。", project_id=project_id)
    if not isinstance(requests, list):
        return _invalid_batch("requests 必须是数组。", project_id=project_id)
    if len(requests) > MAX_PREVIEW_BATCH_REQUESTS:
        return _invalid_batch(
            f"requests 最多包含 {MAX_PREVIEW_BATCH_REQUESTS} 项。", project_id=project_id
        )
    if offset > len(requests):
        return _invalid_batch("offset 不能超过 requests 项数。", project_id=project_id, request_count=len(requests))
    input_bytes = _measure_requests(requests)
    if input_bytes is None:
        return _invalid_batch(
            f"requests 序列化输入超过 {MAX_PREVIEW_BATCH_INPUT_BYTES} 字节预算。",
            project_id=project_id,
            request_count=len(requests),
        )
    project = index._project(project_id)
    if project is None:
        return {
            "ok": False,
            "error": "unknown_project",
            "message": f"未配置 project_id：{project_id}",
            "project_id": project_id,
            "results": [],
            "requested": len(requests),
            "processed": 0,
            "remaining": max(0, len(requests) - offset),
        }

    started = time.monotonic()
    deadline = started + MAX_PREVIEW_BATCH_SECONDS
    secret = _existing_version_secret(index, deadline=deadline)

    total_requests = len(requests)
    requested = total_requests - offset
    response: dict[str, Any] = {
        "ok": True,
        "project_id": project_id,
        "total_requests": total_requests,
        "results": [],
        "work": {
            "files_processed": 0,
            "bytes_hashed": 0,
            "hash_byte_limit": MAX_PREVIEW_BATCH_HASH_BYTES,
            "file_limit": MAX_PREVIEW_BATCH_FILES,
            "time_limit_ms": int(MAX_PREVIEW_BATCH_SECONDS * 1000),
            "input_bytes": input_bytes,
            "input_byte_limit": MAX_PREVIEW_BATCH_INPUT_BYTES,
            "output_bytes": 0,
            "output_byte_limit": MAX_PREVIEW_BATCH_OUTPUT_BYTES,
            "elapsed_ms": 0,
            "preview_fallback_time_bound": "soft; disk fallback starts only with remaining time, then the next item stops at the deadline",
        },
    }
    _update_page_fields(response, total_requests=total_requests, offset=offset, stop_reason=None)
    stop_reason: str | None = None
    hash_bytes = 0
    page_count = min(MAX_PREVIEW_BATCH_FILES, requested)

    for request_index in range(offset, offset + page_count):
        raw_request = requests[request_index]
        remaining_seconds = deadline - time.monotonic()
        if remaining_seconds <= 0:
            stop_reason = "time_budget"
            break

        # Check whether the next compact result fits both this page and a fresh page.
        path_hint = raw_request.get("path") if isinstance(raw_request, dict) else None
        path_output_hint = path_hint if isinstance(path_hint, str) and _is_utf8(path_hint) else None
        start_hint = raw_request.get("start_line", 1) if isinstance(raw_request, dict) else 1
        line_count_hint = raw_request.get("line_count", 80) if isinstance(raw_request, dict) else 80
        if type(start_hint) is not int or not 1 <= start_hint <= MAX_PREVIEW_BATCH_OFFSET:
            start_hint = 1
        if type(line_count_hint) is not int or not 1 <= line_count_hint <= MAX_PREVIEW_BATCH_OFFSET:
            line_count_hint = 80
        response["work"]["bytes_hashed"] = hash_bytes
        response["work"]["elapsed_ms"] = max(0, int((time.monotonic() - started) * 1000))
        candidate = {
            "request_index": request_index,
            "ok": False,
            "error": "preview_failed",
            "message": "x" * 512,
            "path": path_output_hint,
            "start_line": start_hint,
            "line_count": min(line_count_hint, MAX_PREVIEW_LINES),
            "lines": [],
            "truncated": True,
            "reason": "output_budget",
            "next_start_line": start_hint,
            "continuation": "x" * 128,
            "complete": False,
            "stop_reason": "output_budget",
            "version_token": "v1." + "x" * 43,
            "version_token_status": "available",
            "version_token_reason": None,
            "source_mtime_ns": MAX_PREVIEW_BATCH_OFFSET,
            "source_size": MAX_VERSION_FILE_BYTES,
        }
        probe = dict(response)
        probe["results"] = [*response["results"], candidate]
        _update_page_fields(probe, total_requests=total_requests, offset=offset, stop_reason="output_budget")
        if _response_size(probe) > MAX_PREVIEW_BATCH_OUTPUT_BYTES:
            empty_probe = dict(response)
            empty_probe["results"] = [candidate]
            _update_page_fields(
                empty_probe,
                total_requests=total_requests,
                offset=request_index,
                stop_reason="output_budget",
            )
            if _response_size(empty_probe) > MAX_PREVIEW_BATCH_OUTPUT_BYTES:
                compact_probe = dict(response)
                compact_probe["results"] = [
                    *response["results"],
                    _item_output_budget_error(request_index, raw_request),
                ]
                _update_page_fields(
                    compact_probe,
                    total_requests=total_requests,
                    offset=offset,
                    stop_reason=None,
                )
                if _response_size(compact_probe) <= MAX_PREVIEW_BATCH_OUTPUT_BYTES:
                    response["results"].append(_item_output_budget_error(request_index, raw_request))
                    response["work"]["files_processed"] = len(response["results"])
                    response["work"]["elapsed_ms"] = max(0, int((time.monotonic() - started) * 1000))
                    _update_page_fields(response, total_requests=total_requests, offset=offset, stop_reason=None)
                    continue
                empty_compact_probe = dict(response)
                empty_compact_probe["results"] = [_item_output_budget_error(request_index, raw_request)]
                _update_page_fields(
                    empty_compact_probe,
                    total_requests=total_requests,
                    offset=request_index,
                    stop_reason=None,
                )
                if _response_size(empty_compact_probe) <= MAX_PREVIEW_BATCH_OUTPUT_BYTES:
                    stop_reason = "output_budget"
                    break
                stop_reason = "item_output_budget"
                break
            # The item fits on its own; current output is full. Leave it untouched
            # for the next batch page rather than turning it into a false item error.
            stop_reason = "output_budget"
            break

        result: dict[str, Any]
        version: VersionResult | None = None
        snapshot_result: SnapshotResult | None = None
        relative_path: str | None = None
        request_valid = isinstance(raw_request, dict)
        if request_valid:
            unknown_keys = set(raw_request) - {"path", "start_line", "line_count"}
            path = raw_request.get("path")
            start_line = raw_request.get("start_line", 1)
            line_count = raw_request.get("line_count", 80)
            request_valid = (
                not unknown_keys
                and isinstance(path, str)
                and "\x00" not in path
                and _is_utf8(path)
                and type(start_line) is int
                and 1 <= start_line <= MAX_PREVIEW_BATCH_OFFSET
                and type(line_count) is int
                and 1 <= line_count <= MAX_PREVIEW_BATCH_OFFSET
            )
        else:
            path, start_line, line_count = None, 1, 80

        if not request_valid:
            result = {
                "ok": False,
                "error": "invalid_input",
                "message": "每项必须包含 path 字符串，以及可选的正整数 start_line、line_count；不接受其他字段。",
            }
            _set_unavailable(result, "invalid_input")
        else:
            assert isinstance(path, str)
            version_reason: str | None = None
            snapshot_bytes = 0
            snapshot: bytearray | None = None
            if secret is None:
                version_reason = "unavailable"
            else:
                hash_remaining = MAX_PREVIEW_BATCH_HASH_BYTES - hash_bytes
                # The reader may fetch one final chunk before detecting growth beyond
                # max_file_bytes, so reserve that chunk inside the aggregate hard cap.
                per_file_limit = min(
                    MAX_VERSION_FILE_BYTES,
                    max(0, hash_remaining - VERSION_CHUNK_BYTES),
                )
                if per_file_limit <= 0:
                    version_reason = "batch_byte_budget"
                else:
                    remaining_seconds = max(0.0, deadline - time.monotonic())
                    if remaining_seconds <= 0:
                        version_reason = "time_budget"
                    else:
                        snapshot_max_seconds = min(MAX_VERSION_HASH_SECONDS, remaining_seconds)
                        relative_path, snapshot_result = _capture_snapshot(
                            project,
                            project_id,
                            path,
                            secret,
                            max_file_bytes=per_file_limit,
                            max_seconds=snapshot_max_seconds,
                        )
                        version = snapshot_result.version
                        snapshot_bytes = version.bytes_hashed
                        hash_bytes += snapshot_bytes
                        snapshot = snapshot_result.content
                        version_reason = version.reason
                        if hash_bytes > MAX_PREVIEW_BATCH_HASH_BYTES:
                            # Keep actual work visible and discard any token if a reader
                            # violates the reserved-chunk aggregate cap unexpectedly.
                            version = VersionResult(None, "batch_byte_budget", snapshot_bytes)
                            version_reason = "batch_byte_budget"
                            snapshot = None
                            snapshot_result = SnapshotResult(None, version)

            try:
                remaining_seconds = deadline - time.monotonic()
                if remaining_seconds < _MIN_FALLBACK_SECONDS and snapshot is None:
                    result = {
                        "ok": False,
                        "error": "time_budget",
                        "message": "批量预览时间预算已用尽；此项没有生成预览或可用版本令牌。",
                    }
                    _set_unavailable(result, version_reason or "time_budget")
                    if relative_path:
                        result["path"] = relative_path
                else:
                    # A failed/over-budget snapshot follows single preview behavior and
                    # falls back to a bounded file read when time remains. This fallback
                    # cannot be interrupted inside ProjectFiles.preview, so it is a soft
                    # boundary; the deadline is checked before starting it and before the
                    # next item.
                    preview_path = relative_path or path
                    result = _preview_with_snapshot_metadata(
                        project,
                        path=preview_path,
                        start_line=start_line,
                        line_count=line_count,
                        snapshot=snapshot,
                        version=version if snapshot is not None else (
                            VersionResult(None, version_reason, snapshot_bytes) if version_reason else None
                        ),
                    )
            except (OSError, ValueError) as exc:
                result = {
                    "ok": False,
                    "error": "unreadable",
                    "message": f"预览读取失败：{exc}",
                }
                _set_unavailable(result, version_reason or "unavailable")
            finally:
                # Both locals hold the whole snapshot; release both before another item.
                snapshot = None
                snapshot_result = None
                del snapshot
                del snapshot_result
            result["request_index"] = request_index
            if "path" not in result and relative_path is not None:
                result["path"] = relative_path
            if "start_line" not in result:
                result["start_line"] = start_line
            result.setdefault("line_count", min(line_count, MAX_PREVIEW_LINES))
            result.setdefault("lines", [])
            result.setdefault("truncated", False)
            result.setdefault("reason", None)
            result.setdefault("next_start_line", None)
            result.setdefault("continuation", None)
            if "version_token_status" not in result:
                _set_unavailable(result, version_reason)

        result["request_index"] = request_index
        if "version_token_status" not in result:
            _set_unavailable(result, "invalid_input")

        # Make the current result fit the full serialized MCP response. Batch-level
        # output clipping is independent from per-file next_start_line continuation.
        response["results"].append(result)
        response["work"]["bytes_hashed"] = hash_bytes
        response["work"]["files_processed"] = len(response["results"])
        response["work"]["elapsed_ms"] = max(0, int((time.monotonic() - started) * 1000))
        _update_page_fields(response, total_requests=total_requests, offset=offset, stop_reason=None)
        while _response_size(response) > MAX_PREVIEW_BATCH_OUTPUT_BYTES and result.get("lines"):
            result["lines"].pop()
            _set_batch_output_truncation(result, fallback_start=start_line if request_valid else 1)
        if _response_size(response) > MAX_PREVIEW_BATCH_OUTPUT_BYTES:
            compact = _minimal_item(result, fallback_start=start_line if request_valid else 1)
            response["results"][-1] = compact
            result = compact
        if _response_size(response) > MAX_PREVIEW_BATCH_OUTPUT_BYTES:
            # The preflight reservation should make this unreachable. Keep a compact,
            # forward-progress record if an unusual path/error message still expands.
            response["results"].pop()
            stop_reason = "output_budget"
            break

        if time.monotonic() >= deadline and len(response["results"]) < requested:
            stop_reason = "time_budget"
            break

    if stop_reason is None and requested > len(response["results"]):
        stop_reason = "page_limit" if len(response["results"]) >= MAX_PREVIEW_BATCH_FILES else "time_budget"
    response["work"]["bytes_hashed"] = hash_bytes
    response["work"]["files_processed"] = len(response["results"])
    response["work"]["elapsed_ms"] = max(0, int((time.monotonic() - started) * 1000))
    _update_page_fields(response, total_requests=total_requests, offset=offset, stop_reason=stop_reason)
    if stop_reason == "item_output_budget" and response["remaining"]:
        response["next_offset"] = None
    _finalize_response(response)

    # Account for the final serialized form and guarantee the declared output limit.
    while response["work"]["output_bytes"] > MAX_PREVIEW_BATCH_OUTPUT_BYTES and response["results"]:
        last = response["results"][-1]
        if last.get("lines"):
            last["lines"].pop()
            _set_batch_output_truncation(last, fallback_start=last.get("start_line", 1))
        else:
            response["results"].pop()
            stop_reason = "output_budget"
            response["work"]["files_processed"] = len(response["results"])
            _update_page_fields(response, total_requests=total_requests, offset=offset, stop_reason=stop_reason)
        _finalize_response(response)
    return response
