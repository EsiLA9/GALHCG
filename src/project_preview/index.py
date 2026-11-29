from __future__ import annotations

from project_preview.response_profile import output_json_size

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

from project_preview.filesystem import (
    MAX_PREVIEW_OUTPUT_BYTES,
    ProjectFiles,
    ProjectSetupError,
    ToolFailure,
)
from project_preview.page_contract import page_status
from project_preview.registration import (
    RegistrationError,
    canonical_workspace_root,
    is_within,
    paths_overlap,
    validate_display_name,
    validate_excludes,
)
from project_preview.scope_presets import ScopePresetError, normalize_scope_presets
from project_preview.store import (
    DEFAULT_LIST_LIMIT,
    MAX_LIST_LIMIT,
    IndexStore,
    StoreError,
)
from project_preview.semantic_map import SemanticMap
from project_preview.versions import MAX_VERSION_HASH_SECONDS


MAX_STATUS_LIMIT = 50
MAX_STATUS_OUTPUT_BYTES = 48_000
MAX_STATUS_OFFSET = (1 << 63) - 1
_REFRESH_LOCKS: dict[tuple[str, str], threading.Lock] = {}
_REFRESH_LOCKS_GUARD = threading.Lock()


def _refresh_lock(store: IndexStore, project_id: str) -> threading.Lock:
    key = (os.path.normcase(str(store.path)), project_id)
    with _REFRESH_LOCKS_GUARD:
        lock = _REFRESH_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _REFRESH_LOCKS[key] = lock
        return lock


class ProjectIndex:
    """Coordinates safe filesystem scans with atomic persistent manifest updates."""

    def __init__(
        self,
        projects: dict[str, ProjectFiles],
        store: IndexStore,
        *,
        allowed_roots: list[str | Path] | None = None,
    ) -> None:
        self.projects = dict(projects)
        self._startup_project_ids = set(projects)
        self._startup_projects = dict(projects)
        self._registry_excludes: dict[str, list[str]] = {}
        self.store = store
        self.semantic_map = SemanticMap(store, self.projects)
        self._refresh_locks = {
            project_id: _refresh_lock(store, project_id) for project_id in projects
        }
        self._registry_lock = threading.RLock()
        self.allowed_roots: tuple[Path, ...] | None = None
        if allowed_roots:
            roots: list[Path] = []
            for raw_root in allowed_roots:
                try:
                    roots.append(canonical_workspace_root(raw_root))
                except RegistrationError as exc:
                    raise ValueError(f"无效的 allowed_root：{exc.message}") from exc
            self.allowed_roots = tuple(roots)
        self.sync_projects()

    def project_ids(self) -> list[str]:
        return sorted(self.projects)

    def _path_allowed(self, root: Path) -> bool:
        return self.allowed_roots is None or any(
            is_within(root, allowed_root) for allowed_root in self.allowed_roots
        )

    def _stored_root_allowed(self, value: str) -> bool:
        if self.allowed_roots is None:
            return True
        try:
            root = Path(value)
            if not root.is_absolute() or ".." in root.parts:
                return False
            root = Path(os.path.normpath(str(root)))
            return self._path_allowed(root)
        except (OSError, TypeError, ValueError):
            return False

    def _root_has_data_directory_overlap(self, root: Path) -> bool:
        return paths_overlap(root, self.store.data_dir)

    def _unload_project(self, project_id: str) -> None:
        lock = self._refresh_locks.get(project_id)
        if lock is None:
            self.projects.pop(project_id, None)
            self._registry_excludes.pop(project_id, None)
            return
        # Do not invalidate a lock while an in-flight refresh is using it.
        with lock:
            self.projects.pop(project_id, None)
            self._registry_excludes.pop(project_id, None)
            self._refresh_locks.pop(project_id, None)

    def sync_projects(self) -> dict[str, Any]:
        """Merge valid persisted roots into this process without changing graph contents."""
        unavailable: list[dict[str, str]] = []
        conflicts: list[dict[str, str]] = []
        added = 0
        registered_count = 0
        with self._registry_lock:
            try:
                registrations = self.store.registered_projects()
                registered_count = len(registrations)
            except StoreError as exc:
                for project_id in list(self.projects):
                    if project_id not in self._startup_project_ids:
                        self._unload_project(project_id)
                return {
                    "ok": False,
                    "error": "index_store_error",
                    "message": str(exc),
                    "registered_project_count": 0,
                    "loaded_project_count": len(self.projects),
                    "added_project_count": 0,
                    "unavailable_count": 0,
                    "unavailable": [],
                    "conflict_count": 0,
                    "conflicts": [],
                    "diagnostics_truncated": False,
                }

            ambiguous_registry: dict[str, tuple[str, str]] = {}
            for left_index, left in enumerate(registrations):
                left_id = str(left["project_id"])
                for right in registrations[left_index + 1 :]:
                    right_id = str(right["project_id"])
                    if left.get("root_key") == right.get("root_key"):
                        ambiguous_registry[left_id] = (
                            "ambiguous_root",
                            "多个持久化项目 ID 绑定到同一根目录；当前进程拒绝选择其中任一项。",
                        )
                        ambiguous_registry[right_id] = ambiguous_registry[left_id]
                        continue
                    try:
                        overlaps = paths_overlap(Path(str(left["root"])), Path(str(right["root"])))
                    except (OSError, TypeError, ValueError):
                        overlaps = False
                    if overlaps:
                        diagnostic = (
                            "nested_project",
                            "多个持久化项目根目录存在嵌套关系；当前进程拒绝加载相关项目。",
                        )
                        ambiguous_registry[left_id] = diagnostic
                        ambiguous_registry[right_id] = diagnostic

            seen_project_ids: set[str] = set()
            for registration in registrations:
                project_id = str(registration["project_id"])
                seen_project_ids.add(project_id)
                overlap_issue = ambiguous_registry.get(project_id)
                if overlap_issue is not None:
                    self._unload_project(project_id)
                    conflicts.append(
                        {"project_id": project_id, "error": overlap_issue[0], "message": overlap_issue[1]}
                    )
                    continue
                registry_error = registration.get("registry_error")
                if registry_error:
                    self._unload_project(project_id)
                    unavailable.append(
                        {
                            "project_id": project_id,
                            "error": "invalid_registry_config",
                            "message": str(registry_error)[:500],
                        }
                    )
                    continue
                raw_root = Path(str(registration["root"]))
                if self.allowed_roots is not None and not self._stored_root_allowed(str(raw_root)):
                    self._unload_project(project_id)
                    unavailable.append(
                        {
                            "project_id": project_id,
                            "error": "outside_allowed_roots",
                            "message": "持久化项目根目录不在当前服务允许范围内。",
                        }
                    )
                    continue
                if raw_root.is_absolute() and self._root_has_data_directory_overlap(
                    Path(os.path.normpath(str(raw_root)))
                ):
                    self._unload_project(project_id)
                    unavailable.append(
                        {
                            "project_id": project_id,
                            "error": "data_directory_conflict",
                            "message": "项目根目录与服务数据目录相同或存在包含关系。",
                        }
                    )
                    continue
                try:
                    root = canonical_workspace_root(raw_root)
                except RegistrationError as exc:
                    self._unload_project(project_id)
                    unavailable.append({"project_id": project_id, "error": exc.code, "message": exc.message})
                    continue
                expected_root_key = str(registration["root_key"])
                actual_root_key = os.path.normcase(os.path.normpath(str(root)))
                if actual_root_key != expected_root_key:
                    self._unload_project(project_id)
                    unavailable.append(
                        {
                            "project_id": project_id,
                            "error": "root_changed",
                            "message": "持久化根目录解析结果已变化；为避免切换项目身份，本进程未加载该项目。",
                        }
                    )
                    continue
                if not self._path_allowed(root):
                    self._unload_project(project_id)
                    unavailable.append(
                        {
                            "project_id": project_id,
                            "error": "outside_allowed_roots",
                            "message": "持久化项目根目录不在当前服务允许范围内。",
                        }
                    )
                    continue
                if self._root_has_data_directory_overlap(root):
                    self._unload_project(project_id)
                    unavailable.append(
                        {
                            "project_id": project_id,
                            "error": "data_directory_conflict",
                            "message": "项目根目录与服务数据目录相同或存在包含关系。",
                        }
                    )
                    continue

                configured = self.projects.get(project_id) or self._startup_projects.get(project_id)
                if configured is not None:
                    configured_key = os.path.normcase(os.path.normpath(str(configured.root)))
                    if configured_key != expected_root_key:
                        self._unload_project(project_id)
                        conflicts.append(
                            {
                                "project_id": project_id,
                                "error": "configured_root_conflict",
                                "message": "当前启动配置与持久化项目根目录不一致；已保留当前运行对象。",
                            }
                        )
                        continue
                    if project_id not in self.projects:
                        self.projects[project_id] = configured
                        self._refresh_locks[project_id] = _refresh_lock(self.store, project_id)
                    excludes = list(registration["excludes"])
                    previous_excludes = self._registry_excludes.get(project_id)
                    try:
                        compiled = ProjectFiles._compile_extra_excludes(excludes)
                    except ProjectSetupError as exc:
                        self._unload_project(project_id)
                        unavailable.append(
                            {
                                "project_id": project_id,
                                "error": "invalid_project_config",
                                "message": str(exc)[:500],
                            }
                        )
                        continue
                    if previous_excludes is not None and previous_excludes != excludes:
                        configured._extra_excludes = compiled
                        configured._ignore_cache.clear()
                    self._registry_excludes[project_id] = excludes
                    continue

                nested_id = None
                for existing_id, existing in self.projects.items():
                    try:
                        if paths_overlap(root, existing.root):
                            nested_id = existing_id
                            break
                    except (OSError, ValueError):
                        continue
                if nested_id is not None:
                    self._unload_project(project_id)
                    conflicts.append(
                        {
                            "project_id": project_id,
                            "error": "nested_project",
                            "message": f"持久化根目录与已加载项目 '{nested_id}' 存在嵌套关系。",
                        }
                    )
                    continue
                try:
                    project = ProjectFiles(root, list(registration["excludes"]))
                except (ProjectSetupError, OSError, TypeError) as exc:
                    self._unload_project(project_id)
                    unavailable.append(
                        {
                            "project_id": project_id,
                            "error": "invalid_project_config",
                            "message": str(exc)[:500],
                        }
                    )
                    continue
                self.projects[project_id] = project
                self._refresh_locks[project_id] = _refresh_lock(self.store, project_id)
                self._registry_excludes[project_id] = list(registration["excludes"])
                added += 1

            for project_id in list(self.projects):
                if project_id not in seen_project_ids and project_id not in self._startup_project_ids:
                    self._unload_project(project_id)

            # SemanticMap holds this same mapping; assignment is defensive for older callers.
            self.semantic_map.projects = self.projects

        max_diagnostics = 20
        all_diagnostics = len(unavailable) + len(conflicts)
        return {
            "ok": True,
            "registered_project_count": registered_count,
            "loaded_project_count": len(self.projects),
            "added_project_count": added,
            "unavailable_count": len(unavailable),
            "unavailable": unavailable[:max_diagnostics],
            "conflict_count": len(conflicts),
            "conflicts": conflicts[:max_diagnostics],
            "diagnostics_truncated": all_diagnostics > max_diagnostics,
        }

    def initialize_project(
        self,
        workspace_path: str,
        name: str,
        *,
        dry_run: bool = True,
        excludes: list[str] | None = None,
        scope_presets: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if type(dry_run) is not bool:
            return {"ok": False, "error": "invalid_input", "message": "dry_run 必须是布尔值。"}
        try:
            if not isinstance(workspace_path, str) or not workspace_path:
                raise RegistrationError("invalid_path", "workspace_path 必须是非空的绝对本地路径。")
            raw_root = Path(workspace_path)
            if not raw_root.is_absolute():
                raise RegistrationError("invalid_path", "workspace_path 必须是绝对路径。")
            if ".." in raw_root.parts:
                raise RegistrationError("invalid_path", "workspace_path 不能包含 .. 路径段。")
            raw_root = Path(os.path.normpath(str(raw_root)))
            if not self._path_allowed(raw_root):
                return {
                    "ok": False,
                    "error": "outside_allowed_roots",
                    "message": "项目根目录不在当前服务允许范围内。",
                }
            if self._root_has_data_directory_overlap(raw_root):
                return {
                    "ok": False,
                    "error": "data_directory_conflict",
                    "message": "项目根目录与服务数据目录相同或存在包含关系。",
                }
            root = canonical_workspace_root(workspace_path)
            display_name = validate_display_name(name)
            extra_excludes = validate_excludes(excludes)
            # Compile patterns before the transaction so bad rules never leave a partial registration.
            prepared_project = ProjectFiles(root, extra_excludes)
            normalized_scope_presets = (
                normalize_scope_presets(prepared_project, scope_presets)
                if scope_presets is not None else None
            )
        except RegistrationError as exc:
            return {"ok": False, "error": exc.code, "message": exc.message}
        except ScopePresetError as exc:
            return {"ok": False, "error": "invalid_scope_presets", "message": str(exc)}
        except ProjectSetupError as exc:
            return {"ok": False, "error": "invalid_excludes", "message": str(exc)}
        with self._registry_lock:
            if not dry_run:
                self.sync_projects()
            try:
                decision = (
                    self.store.preview_project_initialization(
                        root, display_name, extra_excludes, normalized_scope_presets
                    )
                    if dry_run
                    else self.store.initialize_project(
                        root, display_name, extra_excludes, normalized_scope_presets
                    )
                )
            except StoreError as exc:
                return {"ok": False, "error": "index_store_error", "message": str(exc)}
            if not decision.get("ok"):
                return {**decision, "dry_run": dry_run, "scan_performed": False}

            if dry_run:
                return {
                    **decision,
                    "dry_run": True,
                    "created": False,
                    "would_create": bool(decision.get("would_create")),
                    "scan_performed": False,
                    "next_steps": [
                        "确认返回的根目录和 project_id。",
                        (
                            "检查 scope_presets_update；以 dry_run=false 显式保存范围预设。"
                            if normalized_scope_presets is not None and not decision.get("would_create") else
                            "以 dry_run=false 显式创建空项目空间；初始化不会扫描文件。"
                        ),
                        "按需调用 refresh 建立文件清单，再人工审阅并维护语义图。",
                    ],
                }

            # Recheck the filesystem boundary immediately after the persistent transaction.
            try:
                verified_root = canonical_workspace_root(workspace_path)
            except RegistrationError as exc:
                return {
                    "ok": False,
                    "error": "runtime_unavailable",
                    "message": f"项目已持久登记，但运行时重新校验失败：{exc.message}",
                    "persistent_created": bool(decision.get("created")),
                    "project_id": decision.get("project_id"),
                }
            if os.path.normcase(os.path.normpath(str(verified_root))) != os.path.normcase(
                os.path.normpath(str(root))
            ):
                return {
                    "ok": False,
                    "error": "runtime_unavailable",
                    "message": "项目已持久登记，但根目录校验结果变化；运行时未切换项目身份。",
                    "persistent_created": bool(decision.get("created")),
                    "project_id": decision.get("project_id"),
                }

            sync_result = self.sync_projects()
            project_id = str(decision["project_id"])
            if not sync_result.get("ok") or project_id not in self.projects:
                issue = next(
                    (
                        entry
                        for entry in [*sync_result.get("unavailable", []), *sync_result.get("conflicts", [])]
                        if entry.get("project_id") == project_id
                    ),
                    None,
                )
                detail = issue.get("message") if issue else sync_result.get("message", "项目未能加入当前进程。")
                return {
                    "ok": False,
                    "error": "runtime_unavailable",
                    "message": f"项目已持久登记，但当前进程无法安全加载：{detail}",
                    "persistent_created": bool(decision.get("created")),
                    "project_id": project_id,
                    "runtime_available": False,
                }
            if decision.get("created"):
                next_steps = [
                    "已创建空语义图根；本次没有扫描文件或建立清单。",
                    "按需调用 refresh 建立文件清单，随后人工审阅源码并维护语义图。",
                ]
            elif decision.get("scope_presets_updated"):
                next_steps = [
                    "已更新该项目的范围预设；项目名称、忽略配置、地图和文件清单均未更改。",
                    "按需调用 map_inventory(scope_name=...) 使用新预设；旧范围游标需重新查询。",
                ]
            else:
                next_steps = [
                    "已复用现有项目；既有语义图和文件清单均未更改。",
                    "核对返回的 project_id 后可继续使用该项目。",
                ]
            return {
                **decision,
                "ok": True,
                "dry_run": False,
                "scan_performed": False,
                "runtime_available": True,
                "next_steps": next_steps,
            }

    def _project(self, project_id: str) -> ProjectFiles | None:
        return self.projects.get(project_id)

    def refresh(
        self,
        project_id: str,
        directory: str = "",
        *,
        include: list[str] | None = None,
        exclude: list[str] | None = None,
    ) -> dict[str, Any]:
        project = self._project(project_id)
        if project is None:
            return {"ok": False, "error": "unknown_project", "message": f"未配置 project_id：{project_id}", "project_id": project_id}
        from project_preview.path_filters import compile_patterns

        try:
            requested_scope = project._normalise_relative(directory, allow_root=True)
            includes, _include_spec = compile_patterns(include)
            excludes, _exclude_spec = compile_patterns(exclude)
        except ToolFailure as exc:
            return project._failure(exc)
        except ValueError as exc:
            return project._failure(ToolFailure("invalid_input", str(exc)))
        filters = {"include": includes, "exclude": excludes} if includes or excludes else {}
        with _refresh_lock(self.store, project_id):
            try:
                refresh_id = self.store.start_refresh(project_id, requested_scope, filters=filters)
            except StoreError as exc:
                return {"ok": False, "error": "index_store_error", "message": str(exc)}

            scan_started = time.perf_counter()
            try:
                scope, entries = project.scan_manifest(
                    requested_scope,
                    include=includes,
                    exclude=excludes,
                )
                scan_duration_ms = max(0, int((time.perf_counter() - scan_started) * 1_000))
                counts = self.store.complete_refresh(
                    refresh_id,
                    project_id,
                    scope,
                    entries,
                    scan_duration_ms=scan_duration_ms,
                    include=includes,
                    exclude=excludes,
                )
                elapsed_ms = max(0, int((time.perf_counter() - scan_started) * 1_000))
                return {
                    "ok": True,
                    "project_id": project_id,
                    "scope": scope or ".",
                    "filters": filters,
                    "filtering_applied": bool(filters),
                    "status": "succeeded",
                    "refresh_id": refresh_id,
                    "discovered_file_count": counts["files"],
                    "discovered_directory_count": counts["directories"],
                    "removed_entry_count": counts["removed"],
                    "indexed_bytes": counts["indexed_bytes"],
                    "scan_duration_ms": counts["scan_duration_ms"],
                    "elapsed_ms": elapsed_ms,
                    "migration_guidance": {
                        "semantic_rebuild_performed": False,
                        "scope": scope or ".",
                        "human_review_required": True,
                        "issues_to_review": [
                            "确认旧目录和新目录是否都属于本项目的检索范围，并按本项目自身忽略/归档规则判断。",
                            "刷新只覆盖响应中的目录范围；仅刷新新目录不会清理旧目录的清单项。",
                            "若本次使用 include/exclude，过滤范围之外及被排除子树中的旧清单项会保留；需完整盘点时另做未过滤刷新。",
                            "旧路径 Evidence、旧映射和新文件内容须分别核对；同名不能证明语义等价。",
                            "路径/source 可检索不代表 Concept 已建立或 maps_to 正确。",
                        ],
                        "note": (
                            "刷新更新文件清单，不会重建 Concept 或推断新 maps_to。移除旧 File 节点可能级联删除其映射边；"
                            "路径 Evidence 仍需单独核对。若文件跨目录搬迁，只刷新新目录不会清除旧目录的清单项，也不会盘点范围外的旧 Evidence；"
                            "应按实际迁移分别复核旧、新目录，以及可能位于所选目录范围之外的历史 Evidence。新旧文件同名不能证明语义等价。"
                            + ("本次附带路径过滤，未选路径和排除子树中的旧清单项未清理。" if filters else "")
                        ),
                        "suggested_steps": [
                            {
                                "tool": "refresh",
                                "purpose": "若本次只刷新了新目录，另行刷新旧目录以移除旧路径清单项；分别记录实际范围。",
                                "argument_template": {"project_id": project_id, "directory": "<old_directory>"},
                                "placeholder_fields": ["directory"],
                            },
                            {
                                "tool": "map_inventory",
                                "purpose": "分别盘点旧目录与新目录的当前映射、Evidence 与未关联文件；新目录结果不覆盖旧目录。",
                                "argument_templates": [
                                    {"project_id": project_id, "directory": "<old_directory>", "selection": "all"},
                                    {"project_id": project_id, "directory": "<new_directory>", "selection": "all"},
                                ],
                                "placeholder_fields": ["directory"],
                            },
                            {
                                "tool": "review_changes",
                                "purpose": "分别复核旧目录和新目录的直接 Evidence；读取文件版本，确认 changed/missing。",
                                "argument_templates": [
                                    {"project_id": project_id, "directory": "<old_directory>"},
                                    {"project_id": project_id, "directory": "<new_directory>"},
                                    {"project_id": project_id, "path": "<old_or_moved_file_path>"},
                                ],
                                "placeholder_fields": ["directory", "path"],
                            },
                            {
                                "tool": "search",
                                "purpose": "按 path/source 搜索新路径或内容；这只证明文件可检索，不代表概念已关联。",
                                "argument_templates": [
                                    {"project_id": project_id, "mode": "path", "query": "<new_path_fragment>"},
                                    {"project_id": project_id, "mode": "source", "query": "<stable_source_literal>"},
                                ],
                                "placeholder_fields": ["query"],
                            },
                            {
                                "tool": "resolve_paths",
                                "purpose": "对经人工确认的目标文件取得当前 File 节点 ID。",
                                "argument_template": {"project_id": project_id, "paths": ["<reviewed_relative_path>"]},
                                "placeholder_fields": ["paths[0]"],
                            },
                            {
                                "tool": "preview_many",
                                "purpose": "读取候选依据并逐项检查 version_token_status、失败项和续读字段。",
                                "argument_template": {"project_id": project_id, "requests": [{"path": "<reviewed_relative_path>"}]},
                                "placeholder_fields": ["requests[0].path"],
                            },
                            {
                                "tools": ["plan_map_updates", "update_map"],
                                "purpose": "人工审阅概念和关系后先规划；每批单独 dry_run，再提交并用 search/context/map_view 回读。",
                                "write_requires_review": True,
                                "batch_failure": "记录已成功批次及待处理批次；多批不具整体事务或自动回滚保证。",
                                "argument_templates": [
                                    {
                                        "tool": "plan_map_updates",
                                        "arguments": {
                                            "project_id": project_id,
                                            "upsert_nodes": [],
                                            "upsert_edges": [],
                                        },
                                        "placeholder_fields": ["upsert_nodes", "upsert_edges"],
                                    },
                                    {
                                        "tool": "update_map",
                                        "arguments": {
                                            "project_id": project_id,
                                            "upsert_nodes": [],
                                            "upsert_edges": [],
                                            "dry_run": True,
                                        },
                                        "placeholder_fields": ["upsert_nodes", "upsert_edges"],
                                        "note": "按计划中的原输入索引重建单批；通过完整 dry-run 后，对同一批才提交。",
                                    },
                                ],
                            },
                        ],
                    },
                }
            except ToolFailure as exc:
                scan_duration_ms = max(0, int((time.perf_counter() - scan_started) * 1_000))
                try:
                    self.store.fail_refresh(
                        refresh_id, exc.code, exc.message, scan_duration_ms=scan_duration_ms
                    )
                except StoreError:
                    pass
                elapsed_ms = max(0, int((time.perf_counter() - scan_started) * 1_000))
                result = project._failure(exc)
                result.update({
                    "project_id": project_id,
                    "scope": requested_scope or ".",
                    "status": "failed",
                    "refresh_id": refresh_id,
                    "scan_duration_ms": scan_duration_ms,
                    "elapsed_ms": elapsed_ms,
                })
                return result
            except StoreError as exc:
                scan_duration_ms = max(0, int((time.perf_counter() - scan_started) * 1_000))
                try:
                    self.store.fail_refresh(
                        refresh_id,
                        "index_store_error",
                        str(exc),
                        scan_duration_ms=scan_duration_ms,
                    )
                except StoreError:
                    pass
                elapsed_ms = max(0, int((time.perf_counter() - scan_started) * 1_000))
                return {
                    "ok": False,
                    "error": "index_store_error",
                    "message": str(exc),
                    "project_id": project_id,
                    "scope": requested_scope or ".",
                    "status": "failed",
                    "refresh_id": refresh_id,
                    "scan_duration_ms": scan_duration_ms,
                    "elapsed_ms": elapsed_ms,
                }

    def refresh_history(
        self, project_id: str, *, limit: int = 20, offset: int = 0
    ) -> dict[str, object]:
        if project_id not in self.projects:
            return {"ok": False, "error": "unknown_project", "message": f"未配置 project_id：{project_id}", "project_id": project_id}
        return self.store.refresh_history(project_id, limit=limit, offset=offset)

    def preview(
        self,
        project_id: str,
        path: str,
        *,
        start_line: int = 1,
        line_count: int = 80,
    ) -> dict[str, Any]:
        project = self._project(project_id)
        if project is None:
            return {"ok": False, "error": "unknown_project", "message": f"未配置 project_id：{project_id}", "project_id": project_id}
        try:
            secret = self.store.version_secret()
        except StoreError:
            secret = None
        snapshot_result = (
            project.capture_versioned_snapshot(
                path, project_id, secret, max_seconds=MAX_VERSION_HASH_SECONDS
            )
            if secret else None
        )
        snapshot = snapshot_result.content if snapshot_result else None
        result = project.preview(
            path=path,
            start_line=start_line,
            line_count=line_count,
            _snapshot=snapshot,
        )
        if not result.get("ok"):
            return result
        version = snapshot_result.version if snapshot_result else None
        if version and version.token:
            result["version_token"] = version.token
            result["version_token_status"] = "available"
            result["version_token_reason"] = None
            result["source_mtime_ns"] = version.mtime_ns
            result["source_size"] = version.size
        else:
            result["version_token"] = None
            result["version_token_status"] = "unavailable"
            result["version_token_reason"] = version.reason if version and version.reason else "unavailable"
            result["source_mtime_ns"] = None
            result["source_size"] = None
        lines = result.get("lines", [])
        while lines and project._json_size(result) > MAX_PREVIEW_OUTPUT_BYTES:
            lines.pop()
            next_line = lines[-1]["line_number"] + 1 if lines else start_line
            result.update(
                truncated=True,
                reason="output_budget",
                next_start_line=next_line,
                continuation=f"预览输出达到 {MAX_PREVIEW_OUTPUT_BYTES} 字节预算；再次调用 preview(path={path!r}, start_line={next_line}, line_count={line_count})。",
            )
        return result

    def preview_many(self, project_id: str, requests: list[dict[str, Any]], *, offset: int = 0) -> dict[str, Any]:
        from project_preview.preview_batch import preview_many
        return preview_many(self, project_id, requests, offset=offset)

    def preview_tail(self, project_id: str, path: str, *, line_count: int = 80) -> dict[str, Any]:
        project = self._project(project_id)
        if project is None:
            return {"ok": False, "error": "unknown_project", "message": f"未配置 project_id：{project_id}", "project_id": project_id}
        return {**project.preview_tail(path=path, line_count=line_count), "project_id": project_id}

    def update_map(self, project_id: str, **changes: Any) -> dict[str, Any]:
        return self.semantic_map.update_map(project_id, **changes)

    def search_map(
        self,
        project_id: str,
        query: str,
        *,
        limit: int = 20,
        offset: int = 0,
        case_sensitive: bool = True,
        node_types: list[str] | None = None,
        lifecycles: list[str] | None = None,
    ) -> dict[str, Any]:
        return self.semantic_map.search(
            project_id, query, limit=limit, offset=offset, case_sensitive=case_sensitive,
            node_types=node_types, lifecycles=lifecycles,
        )

    def project_info(self, project_id: str, **options: Any) -> dict[str, Any]:
        from project_preview.project_metadata import project_info_page
        return project_info_page(self, project_id, **options)

    def lookup(self, project_id: str, query: str, **options: Any) -> dict[str, Any]:
        from project_preview.content_query import query_nodes
        return query_nodes(self, project_id, query, mode="lookup", **options)

    def grep(self, project_id: str, query: str, **options: Any) -> dict[str, Any]:
        from project_preview.content_query import query_nodes
        return query_nodes(self, project_id, query, mode="grep", **options)

    def search_file(
        self, project_id: str, path: str, query: str, *, limit: int = 20,
        context_lines: int = 2, case_sensitive: bool = False,
    ) -> dict[str, Any]:
        project = self._project(project_id)
        if project is None:
            return {"ok": False, "error": "unknown_project", "message": f"未配置 project_id：{project_id}", "project_id": project_id}
        result = project.search(
            mode="source", query=query, file_path=path, limit=limit,
            context_lines=context_lines, case_sensitive=case_sensitive,
        )
        return {**result, "project_id": project_id, "file_path": path}

    def context(
        self, project_id: str, node_id: str, *, neighbor_limit: int = 10,
        evidence_offset: int = 0, evidence_limit: int = 20, check_freshness: bool = False,
    ) -> dict[str, Any]:
        return self.semantic_map.context(
            project_id, node_id, neighbor_limit=neighbor_limit,
            evidence_offset=evidence_offset, evidence_limit=evidence_limit,
            check_freshness=check_freshness,
        )

    def verify_freshness(self, project_id: str, owner_type: str, owner_id: str) -> dict[str, Any]:
        return self.semantic_map.verify_freshness(project_id, owner_type, owner_id)

    def list_freshness_owners(self, project_id: str, **options: Any) -> dict[str, Any]:
        from project_preview.freshness_owners import list_freshness_owners
        return list_freshness_owners(self.semantic_map, project_id, **options)

    def review_changes(self, project_id: str, **options: Any) -> dict[str, Any]:
        return self.semantic_map.review_changes(project_id, **options)

    def map_inventory(self, project_id: str, **options: Any) -> dict[str, Any]:
        from project_preview.inventory import map_inventory
        return map_inventory(self.semantic_map, project_id, **options)

    def audit_map_quality(self, project_id: str, **options: Any) -> dict[str, Any]:
        from project_preview.maintenance_audit import audit_map_quality
        return audit_map_quality(self.semantic_map, project_id, **options)

    def plan_path_migration(self, project_id: str, **options: Any) -> dict[str, Any]:
        from project_preview.migration_plan import plan_path_migration
        return plan_path_migration(self.semantic_map, project_id, **options)

    def audit_manifest_disk(self, project_id: str, **options: Any) -> dict[str, Any]:
        from project_preview.manifest_audit import audit_manifest_disk
        return audit_manifest_disk(self.semantic_map, project_id, **options)

    def plan_map_updates(self, project_id: str, **changes: Any) -> dict[str, Any]:
        from project_preview.planner import plan_map_updates
        return plan_map_updates(self.semantic_map, project_id, **changes)

    def traverse(self, project_id: str, start_node_id: str, **options: Any) -> dict[str, Any]:
        return self.semantic_map.traverse(project_id, start_node_id, **options)

    def resolve_paths(self, project_id: str, paths: list[str]) -> dict[str, Any]:
        return self.semantic_map.resolve_paths(project_id, paths)

    def status(
        self,
        project_id: str | None = None,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> dict[str, Any]:
        registry_sync = self.sync_projects()
        if not registry_sync.get("ok"):
            return registry_sync
        if project_id is not None and project_id not in self.projects:
            return {"ok": False, "error": "unknown_project", "message": f"未配置 project_id：{project_id}", "project_id": project_id}
        if type(limit) is not int or limit < 1:
            return {"ok": False, "error": "invalid_input", "message": "limit 必须是正整数。"}
        if type(offset) is not int or offset < 0 or offset > MAX_STATUS_OFFSET:
            return {"ok": False, "error": "invalid_input", "message": "offset 必须是非负整数。"}
        effective_limit = min(limit, MAX_STATUS_LIMIT)
        project_ids = [project_id] if project_id is not None else self.project_ids()
        total = len(project_ids)
        page_ids = project_ids[offset : offset + effective_limit]
        try:
            result = self.store.status(project_ids=page_ids)
            entries = result["projects"]
            for entry in entries:
                coverage = self.semantic_map.coverage(entry["project_id"])
                if coverage.get("ok"):
                    entry["semantic_map"] = coverage["coverage"]
            response: dict[str, Any] = {
                "ok": True,
                "configured_project_count": len(self.projects),
                "limit": effective_limit,
                "offset": offset,
                "total": total,
                "projects": entries,
                "next_offset": None,
                "output_limited": False,
                "reason": None,
                "registry_sync": {
                    "registered_project_count": registry_sync["registered_project_count"],
                    "unavailable_count": registry_sync["unavailable_count"],
                    "unavailable": registry_sync["unavailable"],
                    "conflict_count": registry_sync["conflict_count"],
                    "conflicts": registry_sync["conflicts"],
                    "diagnostics_truncated": registry_sync["diagnostics_truncated"],
                },
            }
            limited = False
            while entries and _json_size(response) > MAX_STATUS_OUTPUT_BYTES:
                entries.pop()
                limited = True
            response["next_offset"] = offset + len(entries) if offset + len(entries) < total else None
            response["output_limited"] = limited
            response["reason"] = "output_budget" if limited else None
            truncation_reason = "output_budget" if limited else None
            if limited and response["next_offset"] == offset and offset < total:
                response["next_offset"] = None
            response.update(page_status(
                response["next_offset"] is not None,
                truncation_reason=truncation_reason,
            ))
            return response
        except StoreError as exc:
            return {"ok": False, "error": "index_store_error", "message": str(exc)}

    def list_files(
        self,
        project_id: str,
        directory: str = "",
        *,
        include_directories: bool = False,
        limit: int = DEFAULT_LIST_LIMIT,
        offset: int = 0,
    ) -> dict[str, Any]:
        project = self._project(project_id)
        if project is None:
            return {"ok": False, "error": "unknown_project", "message": f"未配置 project_id：{project_id}", "project_id": project_id}
        try:
            scope = project._normalise_relative(directory, allow_root=True)
        except ToolFailure as exc:
            return project._failure(exc)
        if type(limit) is int and limit > MAX_LIST_LIMIT:
            limit = MAX_LIST_LIMIT
        result = self.store.list_files(
            project_id,
            scope,
            include_directories=include_directories,
            limit=limit,
            offset=offset,
        )
        return result


def _json_size(value: object) -> int:
    return output_json_size(value)
