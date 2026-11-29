"""Bounded, read-only project descriptions; never registers or selects a project."""
from __future__ import annotations

from project_preview.response_profile import output_json_size

import hashlib
import json
import sqlite3
import stat
import tomllib
from typing import Any

from project_preview.filesystem import ProjectFiles, ToolFailure
from project_preview.scope_presets import ScopePresetError, decode_scope_presets, normalize_scope_presets
from project_preview.store import StoreError
from project_preview.page_contract import page_status, read_guidance
from project_preview.versions import read_versioned_snapshot

METADATA_PATH = ".galhcg/project.toml"
MAX_METADATA_BYTES = 16 * 1024
DEFAULTS = {"limit": 20, "case_sensitive": False, "node_types": ["Concept", "Module"]}
NODE_TYPES = {"Project", "Module", "Concept", "File"}
LIFECYCLES = {"unspecified", "proposed", "implemented", "historical"}


class MetadataError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _object(value: Any, allowed: set[str], label: str) -> dict:
    if type(value) is not dict or set(value) - allowed:
        raise MetadataError("invalid_metadata", f"{label} 必须是对象且不能含未知字段。")
    return value


def _text(value: Any, label: str, maximum: int = 1000) -> str:
    if not isinstance(value, str) or len(value) > maximum or any(ord(c) < 32 and c not in "\n\r\t" for c in value):
        raise MetadataError("invalid_metadata", f"{label} 文本无效或超过 {maximum} 字符。")
    return value


def validate_filter(value: Any, choices: set[str], label: str) -> list[str]:
    if type(value) is not list or not value or len(value) > len(choices) or any(type(v) is not str or v not in choices for v in value):
        raise MetadataError("invalid_input", f"{label} 必须为非空的合法选项数组。")
    return sorted(set(value))


def _filters(raw: Any, *, defaults: bool = False) -> dict:
    allowed = {"node_types", "lifecycles", "description"}
    if defaults:
        allowed = {"node_types", "lifecycles", "limit", "case_sensitive"}
    raw = _object(raw, allowed, "defaults" if defaults else "map_scope")
    result = {}
    for key, choices in (("node_types", NODE_TYPES), ("lifecycles", LIFECYCLES)):
        if key in raw:
            result[key] = validate_filter(raw[key], choices, key)
    if "description" in raw:
        result["description"] = _text(raw["description"], "description", 256)
    if "limit" in raw:
        if type(raw["limit"]) is not int or not 1 <= raw["limit"] <= 100:
            raise MetadataError("invalid_metadata", "defaults.limit 必须在 1–100 之间。")
        result["limit"] = raw["limit"]
    if "case_sensitive" in raw:
        if type(raw["case_sensitive"]) is not bool:
            raise MetadataError("invalid_metadata", "defaults.case_sensitive 必须是布尔值。")
        result["case_sensitive"] = raw["case_sensitive"]
    return result


def _path(value: Any) -> str:
    value = _text(value, "入口路径", 512)
    return ProjectFiles._normalise_relative(value, allow_root=False)


def load_project_info(index, project_id: str) -> dict[str, Any]:
    project = index.projects.get(project_id)
    if project is None:
        return {"ok": False, "error": "unknown_project", "project_id": project_id}
    try:
        project._ignore_cache = {}
        raw = {}
        content_hash = None
        configured = False
        try:
            relative, path = project._path_for(METADATA_PATH)
        except ToolFailure as exc:
            if exc.code != "not_found":
                raise
        else:
            if project._is_ignored(relative, is_dir=False):
                raise MetadataError("metadata_ignored", "项目元信息被项目忽略规则排除。")
            snapshot = read_versioned_snapshot(path, project_id, relative, b"metadata-read-only", max_file_bytes=MAX_METADATA_BYTES, max_seconds=2.0)
            if snapshot.content is None:
                raise MetadataError("metadata_unavailable", f"无法读取元信息：{snapshot.version.reason}")
            # Recheck parent components after the bounded read as well.
            project._path_for(METADATA_PATH)
            content = bytes(snapshot.content)
            content_hash = hashlib.sha256(content).hexdigest()
            raw = tomllib.loads(content.decode("utf-8-sig"))
            configured = True
            _object(raw, {"schema_version", "project_id", "display_name", "summary", "entrypoints", "glossary", "defaults", "map_scopes", "source_scopes"}, "project.toml")
            if type(raw.get("schema_version")) is not int or raw["schema_version"] != 1:
                raise MetadataError("invalid_metadata", "schema_version 必须为 1。")
            if raw.get("project_id") != project_id:
                raise MetadataError("metadata_identity_conflict", "元信息 project_id 与当前已登记项目不一致。")
        metadata_defaults = _filters(raw.get("defaults", {}), defaults=True)
        map_scopes = raw.get("map_scopes", {})
        if type(map_scopes) is not dict or len(map_scopes) > 32:
            raise MetadataError("invalid_metadata", "map_scopes 最多 32 项。")
        clean_map_scopes = {}
        for name, scope in map_scopes.items():
            if not name or name != name.strip() or len(name) > 64 or any(ord(c) < 32 for c in name):
                raise MetadataError("invalid_metadata", "map_scope 名称无效。")
            clean_map_scopes[name] = _filters(scope)
        source_scopes = normalize_scope_presets(project, raw.get("source_scopes", {}))
        source_origins = {name: "project_metadata" for name in source_scopes}
        with index.store._connection() as connection:
            connection.execute("PRAGMA busy_timeout = 2000")
            row = connection.execute("SELECT display_name, scope_presets_json, map_revision FROM projects WHERE project_id=?", (project_id,)).fetchone()
        if row is None:
            raise MetadataError("unknown_project", "项目已不在登记表中。")
        for name, scope in decode_scope_presets(row["scope_presets_json"], project).items():
            if name in source_scopes and scope != source_scopes[name]:
                raise MetadataError("scope_definition_conflict", f"范围 {name} 的本地定义与登记配置冲突。")
            if name not in source_scopes:
                source_scopes[name] = scope
                source_origins[name] = "registry"
            else:
                source_origins[name] = "project_metadata_and_registry"
        entries = raw.get("entrypoints", [])
        if type(entries) is not list or len(entries) > 16:
            raise MetadataError("invalid_metadata", "entrypoints 最多 16 项。")
        entries = [_path(p) for p in entries]
        glossary = _path(raw["glossary"]) if "glossary" in raw else None
        diagnostics = []
        for p in dict.fromkeys([*entries, *([glossary] if glossary else [])]):
            try:
                rel, target = project._path_for(p)
                info = target.lstat()
                if not stat.S_ISREG(info.st_mode):
                    raise ToolFailure("not_file", "入口必须指向普通文件。")
                if project._is_ignored(rel, is_dir=False):
                    raise ToolFailure("ignored", "入口被忽略规则排除。")
            except ToolFailure as exc:
                diagnostics.append({"path": p, "error": exc.code, "message": exc.message})
        return {
            "ok": True, "project_id": project_id, "root_path": str(project.root),
            "metadata_path": METADATA_PATH, "metadata_status": "configured" if configured else "absent",
            "metadata_hash": content_hash, "schema_version": 1,
            "display_name": _text(raw.get("display_name", row["display_name"] or project.root.name), "display_name", 128),
            "summary": _text(raw.get("summary", ""), "summary"),
            "entrypoints": entries, "glossary": glossary, "diagnostics": diagnostics,
            "defaults": {**DEFAULTS, **metadata_defaults},
            "default_sources": {key: "project_metadata" if key in metadata_defaults else "service_default" for key in {**DEFAULTS, **metadata_defaults}},
            "map_scopes": clean_map_scopes, "source_scopes": source_scopes, "source_scope_origins": source_origins,
            "map_revision": row["map_revision"], "read_only": True, "freshness_checked_this_call": False,
            "resource_uri": f"galhcg://projects/{project_id}/info",
            "scope_contract": {"map_scopes": "lookup/grep: node_types, lifecycles; no file expansion", "source_scopes": "search(source): directory/include/exclude; inventory uses registry scopes only"},
        }
    except (MetadataError, ToolFailure) as exc:
        return {"ok": False, "project_id": project_id, "error": exc.code, "message": str(exc), "request_executed": False}
    except sqlite3.Error as exc:
        return {"ok": False, "project_id": project_id, "error": "metadata_store_unavailable", "message": str(exc), "request_executed": False}
    except (ValueError, UnicodeError, OSError, StoreError, ScopePresetError) as exc:
        return {"ok": False, "project_id": project_id, "error": "invalid_metadata", "message": str(exc), "request_executed": False}


def project_info_page(index, project_id: str, *, scope_offset: int = 0, scope_limit: int = 8) -> dict:
    """Page potentially large registry scopes without truncating definitions."""
    if type(scope_offset) is not int or not 0 <= scope_offset <= (1 << 63) - 1 or type(scope_limit) is not int or not 1 <= scope_limit <= 32:
        return {"ok": False, "project_id": project_id, "error": "invalid_input", "message": "scope_offset 必须为非负整数，scope_limit 为 1–32。"}
    info = load_project_info(index, project_id)
    if not info.get("ok"):
        return info
    maps, sources, origins = (info.pop(k) for k in ("map_scopes", "source_scopes", "source_scope_origins"))
    definitions = [("map", name, definition) for name, definition in sorted(maps.items())]
    definitions += [("source", name, definition) for name, definition in sorted(sources.items())]
    entries = definitions[scope_offset:scope_offset + scope_limit]
    limited = False
    while True:
        info["map_scopes"] = {name: definition for kind, name, definition in entries if kind == "map"}
        info["source_scopes"] = {name: definition for kind, name, definition in entries if kind == "source"}
        info["source_scope_origins"] = {name: origins[name] for name in info["source_scopes"]}
        next_offset = scope_offset + len(entries) if scope_offset + len(entries) < len(definitions) else None
        if limited and not entries:
            next_offset = None
        info.update(scope_offset=scope_offset, scope_limit=scope_limit, scope_total=len(definitions), next_scope_offset=next_offset,
                    output_limited=limited, snapshot=False)
        info.update(page_status(next_offset is not None, truncation_reason="output_budget" if limited else None))
        info["read_guidance"] = read_guidance(info, continuation_field="next_scope_offset",
            continuation_arguments={"project_id": project_id, "scope_limit": scope_limit},
            continuation_note="；scope_offset 使用 next_scope_offset。范围定义按 map/source、名称排序；跨页非快照。",
            scope_note="入口与默认值完整返回，map_scopes/source_scopes 为本页范围定义。", freshness_note="元信息读取不核验 Evidence freshness。")
        if output_json_size(info) <= 44_000 or not entries:
            return info
        entries.pop()
        limited = True


def source_scope(index, project_id: str, scope_name: str) -> dict:
    info = load_project_info(index, project_id)
    if not info.get("ok"):
        return info
    if scope_name not in info["source_scopes"]:
        return {"ok": False, "project_id": project_id, "error": "unknown_scope", "request_executed": False}
    return {"ok": True, "profile": info["source_scopes"][scope_name], "origin": info["source_scope_origins"][scope_name], "metadata_hash": info["metadata_hash"]}
