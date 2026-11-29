"""Validation helpers for per-project, saved-manifest inventory scopes."""
from __future__ import annotations

import json
from typing import Any, Callable

from project_preview.filesystem import ProjectFiles, ToolFailure
from project_preview.path_filters import compile_patterns

MAX_SCOPE_PRESETS = 32
MAX_SCOPE_NAME_CHARS = 64
MAX_SCOPE_DESCRIPTION_CHARS = 256
MAX_SCOPE_PRESETS_BYTES = 64 * 1024


class ScopePresetError(ValueError):
    pass


def normalize_scope_presets(project: ProjectFiles, value: Any) -> dict[str, dict[str, Any]]:
    """Validate and normalize configured path scopes without touching the filesystem."""
    if type(value) is not dict:
        raise ScopePresetError("scope_presets 必须是名称到范围定义的对象。")
    if len(value) > MAX_SCOPE_PRESETS:
        raise ScopePresetError(f"scope_presets 最多接受 {MAX_SCOPE_PRESETS} 个范围。")

    normalized: dict[str, dict[str, Any]] = {}
    for name, definition in value.items():
        if (not isinstance(name, str) or not name or name != name.strip()
                or len(name) > MAX_SCOPE_NAME_CHARS or any(ord(char) < 32 for char in name)):
            raise ScopePresetError(
                f"范围名称必须是 1–{MAX_SCOPE_NAME_CHARS} 个字符，不能含首尾空白或控制字符。"
            )
        if type(definition) is not dict:
            raise ScopePresetError(f"范围 {name!r} 的定义必须是对象。")
        unexpected = set(definition) - {"directory", "include", "exclude", "description"}
        if unexpected:
            raise ScopePresetError(f"范围 {name!r} 含未知字段：{', '.join(sorted(map(str, unexpected)))}。")

        raw_directory = definition.get("directory", "")
        try:
            directory = ProjectFiles._normalise_relative(raw_directory, allow_root=True)
        except ToolFailure as exc:
            raise ScopePresetError(f"范围 {name!r} 的 directory 无效：{exc.message}") from exc

        try:
            include, _include_spec = compile_patterns(definition.get("include"))
            exclude, _exclude_spec = compile_patterns(definition.get("exclude"))
        except (TypeError, ValueError) as exc:
            raise ScopePresetError(f"范围 {name!r} 的 include/exclude 无效：{exc}") from exc

        description = definition.get("description", "")
        if (not isinstance(description, str) or len(description) > MAX_SCOPE_DESCRIPTION_CHARS
                or any(ord(char) < 32 and char not in "\t\n\r" for char in description)):
            raise ScopePresetError(
                f"范围 {name!r} 的 description 最多 {MAX_SCOPE_DESCRIPTION_CHARS} 个字符且不能含控制字符。"
            )

        normalized[name] = {
            "directory": directory,
            "include": include,
            "exclude": exclude,
            "description": description,
        }

    try:
        encoded = json.dumps(
            normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8", "strict")
    except UnicodeEncodeError as exc:
        raise ScopePresetError("scope_presets 必须包含有效 Unicode 文本。") from exc
    if len(encoded) > MAX_SCOPE_PRESETS_BYTES:
        raise ScopePresetError(f"scope_presets 规范化后不能超过 {MAX_SCOPE_PRESETS_BYTES} 字节。")
    return normalized


def encode_scope_presets(value: dict[str, dict[str, Any]]) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def decode_scope_presets(raw: Any, project: ProjectFiles) -> dict[str, dict[str, Any]]:
    try:
        value = json.loads(raw or "{}") if isinstance(raw, (str, bytes, bytearray)) else raw
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ScopePresetError("持久化 scope_presets 配置无法解析。") from exc
    return normalize_scope_presets(project, value)


def make_scope_matcher(profile: dict[str, Any]) -> Callable[[str], bool]:
    """Compile a validated profile to a root-relative path predicate."""
    directory = profile["directory"]
    include, include_spec = compile_patterns(profile["include"])
    exclude, exclude_spec = compile_patterns(profile["exclude"])

    def matches(path: str) -> bool:
        if directory and path != directory and not path.startswith(directory + "/"):
            return False
        if include and not include_spec.match_file(path):
            return False
        if exclude and exclude_spec.match_file(path):
            return False
        return True

    return matches
