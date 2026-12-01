from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import unquote

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ResourceError, ResourceNotFoundError
from pydantic import BaseModel, ConfigDict, Field

from project_preview.response_profile import metadata_response, output_json_size
from project_preview.filesystem import ProjectFiles
from project_preview.index import ProjectIndex
from project_preview.map_ids import project_node_id
from project_preview.semantic_map import (
    MAX_ALIASES,
    MAX_ALIAS_CHARS,
    MAX_DELETE_EDGES,
    MAX_DELETE_NODES,
    MAX_EVIDENCE_REFERENCES,
    MAX_NODE_ID_CHARS,
    MAX_NODE_NAME_CHARS,
    MAX_NODE_SUMMARY_CHARS,
    MAX_MAP_OUTPUT_BYTES,
    MAX_TRAVERSE_DEPTH,
    MAX_TRAVERSE_PAGE_EDGES,
    MAX_TRAVERSE_PAGE_NODES,
    MAX_UPSERT_EDGES,
    MAX_UPSERT_NODES,
    NODE_ID_RE,
    VERSION_TOKEN_RE,
)
from project_preview.page_contract import context_read_guidance, freshness_read_guidance, read_guidance
from project_preview.registration import RegistrationError, canonical_workspace_root
from project_preview.store import MAX_PROJECT_ID_LENGTH, IndexStore


_NodeIdInput = Annotated[
    str, Field(min_length=1, max_length=MAX_NODE_ID_CHARS, pattern=NODE_ID_RE.pattern)
]
_ProjectIdInput = Annotated[
    str,
    Field(
        min_length=1,
        max_length=MAX_PROJECT_ID_LENGTH,
        pattern=rf"^[A-Za-z0-9][A-Za-z0-9._-]{{0,{MAX_PROJECT_ID_LENGTH - 1}}}$",
    ),
]
# One literal term, or a union list of at most 8 terms searched and merged server-side.
# The per-term char cap follows each domain's existing limit (graph 256, path/source 512).
_LookupQueryInput = (
    Annotated[str, Field(min_length=1, max_length=256)]
    | Annotated[list[Annotated[str, Field(min_length=1, max_length=256)]], Field(min_length=1, max_length=8)]
)
_SearchQueryInput = (
    Annotated[str, Field(min_length=1, max_length=512)]
    | Annotated[list[Annotated[str, Field(min_length=1, max_length=512)]], Field(min_length=1, max_length=8)]
)


class _ClosedToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _EvidenceInput(_ClosedToolInput):
    path: str = Field(min_length=1)
    version_token: str = Field(pattern=VERSION_TOKEN_RE.pattern)


class _MapNodeInput(_ClosedToolInput):
    id: _NodeIdInput
    type: Literal["Module", "Concept"]
    name: str = Field(min_length=1, max_length=MAX_NODE_NAME_CHARS)
    summary: str = Field(default="", max_length=MAX_NODE_SUMMARY_CHARS)
    aliases: list[Annotated[str, Field(min_length=1, max_length=MAX_ALIAS_CHARS)]] = Field(
        default_factory=list, max_length=MAX_ALIASES
    )
    state: Literal["tentative", "confirmed"]
    # Omitted lifecycle is kept out of the upsert payload so existing values survive.
    lifecycle: Literal["unspecified", "proposed", "implemented", "historical"] = "unspecified"
    evidence: list[_EvidenceInput] = Field(default_factory=list, max_length=MAX_EVIDENCE_REFERENCES)


class _MapEdgeInput(_ClosedToolInput):
    source_id: _NodeIdInput
    relation: Literal["contains", "maps_to", "depends_on", "related_to", "proposes_for"]
    target_id: _NodeIdInput
    evidence: list[_EvidenceInput] = Field(default_factory=list, max_length=MAX_EVIDENCE_REFERENCES)
    roles: list[Literal["implementation", "documentation", "test", "unspecified"]] = Field(
        default_factory=lambda: ["unspecified"], min_length=1, max_length=4,
        description="仅 maps_to 关系适用；省略时按 unspecified 处理。",
    )


class _DeleteEdgeInput(_ClosedToolInput):
    source_id: _NodeIdInput
    relation: Literal["contains", "maps_to", "depends_on", "related_to", "proposes_for"]
    target_id: _NodeIdInput


class _ScopePresetInput(_ClosedToolInput):
    directory: str = Field(default="", max_length=4_096)
    include: list[Annotated[str, Field(min_length=1, max_length=256)]] = Field(default_factory=list, max_length=32)
    exclude: list[Annotated[str, Field(min_length=1, max_length=256)]] = Field(default_factory=list, max_length=32)
    description: str = Field(default="", max_length=256)


class _MigrationMoveInput(_ClosedToolInput):
    old_path: str = Field(min_length=1, max_length=4_096, description="项目根相对的现有/历史路径；缺失时仍会查数据库风险。")
    new_path: str = Field(min_length=1, max_length=4_096, description="项目根相对的候选新路径。")
    kind: Literal["file", "directory"] = Field(default="file", description="显式声明迁移的是文件还是目录前缀。")


def _tool_input_dict(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(exclude_unset=True)
    return value


def make_server(
    projects: dict[str, ProjectFiles] | ProjectFiles,
    store: IndexStore | None = None,
    index: ProjectIndex | None = None,
    *,
    extra_excludes: list[str] | None = None,
    tool_profile: Literal["legacy", "simple"] = "legacy",
    enable_admin: bool = False,
) -> MCPServer:
    if store is None:
        raise ValueError("make_server 必须接收已经注册项目的 IndexStore；由 CLI 配置服务数据目录。")
    if isinstance(projects, ProjectFiles):
        root_key = os.path.normcase(os.path.normpath(str(projects.root)))
        registered_matches: list[str] = []
        for project_id in store.configured_project_ids():
            registered_root = store.project_root(project_id)
            if registered_root is None:
                continue
            try:
                canonical_registered_root = canonical_workspace_root(registered_root)
            except RegistrationError:
                continue
            if os.path.normcase(os.path.normpath(str(canonical_registered_root))) == root_key:
                registered_matches.append(project_id)
        if len(registered_matches) != 1:
            raise ValueError(
                "单 ProjectFiles 服务构造要求 Store 中恰有一个相同根目录的项目登记；"
                f"匹配到 {len(registered_matches)} 项，不会自动使用或创建 default。"
            )
        configured_projects = {registered_matches[0]: projects}
    else:
        configured_projects = dict(projects)
    if index is None:
        index = ProjectIndex(configured_projects, store)

    registry_diagnostics: dict[str, Any] = {}
    registry_sync_lock = threading.RLock()

    def sync_runtime_projects() -> dict[str, Any]:
        nonlocal registry_diagnostics
        with registry_sync_lock:
            registry_diagnostics = index.sync_projects()
            # Keep this closure and ProjectIndex on the same live registration set.
            configured_projects.clear()
            configured_projects.update(index.projects)
            return registry_diagnostics

    def select_project(project_id: str | None) -> tuple[str, ProjectFiles] | dict[str, Any]:
        diagnostics = sync_runtime_projects()
        if diagnostics.get("ok") is not True:
            return {
                "ok": False,
                "error": diagnostics.get("error", "index_store_error"),
                "message": diagnostics.get("message", "无法同步持久化项目注册表；本次请求未执行。"),
                "request_executed": False,
                "registry_diagnostics": _bounded_registry_diagnostics(diagnostics),
            }
        if project_id is not None and any(
            isinstance(item, dict) and item.get("project_id") == project_id
            for field in ("unavailable", "conflicts")
            for item in diagnostics.get(field, [])
        ):
            return {
                "ok": False,
                "error": "project_unavailable",
                "message": "项目已登记，但当前服务实例无法按允许根目录或路径规则加载。",
                "project_id": project_id,
                "request_executed": False,
                "registry_diagnostics": _bounded_registry_diagnostics(diagnostics),
            }
        selected = _select_project(index, project_id)
        return selected

    # Existing registrations are loaded before the server begins accepting requests.
    sync_runtime_projects()

    if tool_profile not in {"legacy", "simple"}:
        raise ValueError("tool_profile must be legacy or simple")

    if tool_profile == "simple":
        from project_preview.progressive_tools import SimpleMCPServer

        server = SimpleMCPServer(
            "project-preview-mcp",
            instructions=(
                "GALHCG：先将任务的绝对工作目录传给 graph_project，并核对返回的项目根目录。"
                "后续显式传入返回的 project_id，使用 graph_search、graph_inspect 和 graph_read。"
                '项目用语不确定时可用 graph_search(target="terms") 取得术语、节点 Alias 和易混淆候选。'
                "按 next 选择下一步，按各结果的分页字段续读。"
                "读取不更新图、清单或 freshness。graph_edit 默认预览，提交需要显式 apply 和预览修订。"
                "用 graph_help 查看当前连接的实际注册能力与参数。"
            ),
        )
    else:
        server = MCPServer(
            "project-preview-mcp",
            instructions=(
                "GALHCG 是本地项目地图与源码导航服务。除 status（可省略 ID 以发现项目）、resolve_project 和 initialize_project（需显式传 workspace_path/name，默认 dry_run=true）外，"
                "每次项目相关工具调用都必须显式传 project_id，即使只配置了一个项目。首次先把 Agent 的绝对工作目录传给 resolve_project，"
                "核对返回的 workspace_path 与 root_path，再把返回的 project_id 显式用于后续每次调用。"
                "resolve_project 不读取客户端 cwd、不自动注册或保存选择；未登记根目录经显式 initialize_project 预检/确认后可建立独立项目空间。"
                "project_id 是项目命名空间选择值，不是用户角色或访问权限边界。"
                "overview、search、map_view、preview 用于导航；refresh 更新清单但不重建概念或语义映射。"
                "project_info 读取可选 .galhcg/project.toml；也可按 galhcg://projects/{project_id}/info 读取元信息资源。"
                "lookup 用于查名称/别名的含义，歧义返回多个候选；grep 严格搜索图内名称、摘要、别名，不展开源码或词变体。"
                "仅 query 与 project_id 即可使用简洁查询，默认只返回施工数据；include_metadata 可按组开启详情，all 独占返回完整详情；source 的 scope_name 使用文件范围。"
                "refresh 可用 include/exclude 限定本次清单刷新；过滤不会覆盖项目忽略规则，范围外旧清单会保留。"
                "迁移时结合 map_inventory、review_changes、resolve_paths、preview_many、plan_map_updates 和逐批 update_map。"
                "context 纯读；verify_freshness 显式记录最新核验；update_map 修改语义地图。"
                "结果的查询范围、完整性、续读方式与 freshness 状态以各工具说明和响应字段为准。"
            ),
        )

    def register_legacy_tool():
        def register(function):
            if tool_profile == "legacy" or (enable_admin and function.__name__ in {"initialize_project", "refresh", "verify_freshness"}):
                return server.tool()(function)
            return function
        return register

    def add_effective_query(result: dict[str, Any], preset: str) -> dict[str, Any]:
        if not result.get("ok"):
            return result
        query_fields = (
            "project_id", "start_node_id", "target_node_id", "relations", "direction",
            "max_depth", "node_types", "lifecycles", "node_limit", "edge_limit", "scope", "revision",
        )
        enriched = {
            **result,
            "preset": preset,
            "effective_query": {key: result.get(key) for key in query_fields},
        }
        continuation_arguments: dict[str, object] = {
            "project_id": result.get("project_id"),
        }
        continuation_note = None
        if preset == "traverse":
            continuation_arguments["start_node_id"] = result.get("start_node_id")
            continuation_note = (
                "；其余查询条件由签名游标恢复，显式提供时须与原查询一致。地图 revision 变化后须从起点重查。"
            )
        elif preset in {"structure", "dependencies", "files"}:
            continuation_arguments.update({
                "view": preset,
                "node_id": result.get("start_node_id"),
            })
        enriched["read_guidance"] = read_guidance(
            result,
            continuation_field="next_cursor",
            scope_note="complete 表示在 effective_query 的关系、方向、节点类型、lifecycle、深度与预算范围内完成；lifecycles 仅筛 Module/Concept，且不匹配节点会被剪枝、不会作为中间跳板。续页游标绑定该筛选；不代表整个语义图均已遍历。",
            freshness_note="此结构查询不读取源文件或核验 freshness；概况中的 freshness 是最近已保存的观察。",
            continuation_arguments=continuation_arguments,
            continuation_note=continuation_note,
        )
        return enriched

    @register_legacy_tool()
    @metadata_response
    def resolve_project(workspace_path: Annotated[str, Field(min_length=1, max_length=4_096)]) -> dict[str, Any]:
        """按调用方显式传入的 Agent 绝对工作目录匹配已登记项目；不读取 MCP 客户端 cwd、不保存选择。未登记项目可先用 initialize_project 显式预检或初始化。核对 workspace_path 与 root_path 后，把返回的 project_id 显式传给每次后续项目工具调用。"""
        diagnostics = sync_runtime_projects()
        if diagnostics.get("ok") is not True:
            return {
                "ok": False,
                "error": diagnostics.get("error", "index_store_error"),
                "message": diagnostics.get("message", "无法同步持久化项目注册表；本次请求未执行。"),
                "request_executed": False,
                "registry_diagnostics": _bounded_registry_diagnostics(diagnostics),
            }
        result = _resolve_project_by_workspace_path(index, workspace_path)
        selected_id = result.get("project_id")
        if selected_id is not None and any(
            isinstance(item, dict) and item.get("project_id") == selected_id
            for field in ("unavailable", "conflicts")
            for item in diagnostics.get(field, [])
        ):
            result = {
                **result,
                "ok": False,
                "error": "project_unavailable",
                "message": "项目已登记，但当前服务实例无法按允许根目录或路径规则加载。",
                "request_executed": False,
            }
        if diagnostics.get("unavailable") or diagnostics.get("conflicts"):
            result["registry_diagnostics"] = _bounded_registry_diagnostics(diagnostics)
        return _bound_output(result)

    @register_legacy_tool()
    @metadata_response
    def initialize_project(
        workspace_path: Annotated[str, Field(min_length=1, max_length=4_096)],
        name: Annotated[str, Field(min_length=1, max_length=120)],
        dry_run: bool = True,
        scope_presets: Annotated[dict[str, _ScopePresetInput], Field(max_length=32)] | None = None,
    ) -> dict[str, Any]:
        """以明确绝对根目录预检或初始化项目。scope_presets 仅在显式传入时替换该项目的已保存盘点范围，省略则保留；空对象 {} 明确清空。dry_run=true 只预览，正式写入需 dry_run=false。登记/配置不会扫描文件或建立概念，其他项目设置与语义图保持不变。"""
        if not dry_run:
            diagnostics_before = sync_runtime_projects()
            if diagnostics_before.get("ok") is not True:
                return {
                    "ok": False,
                    "error": diagnostics_before.get("error", "index_store_error"),
                    "message": diagnostics_before.get("message", "无法同步持久化项目注册表；本次请求未执行。"),
                    "request_executed": False,
                    "registry_diagnostics": _bounded_registry_diagnostics(diagnostics_before),
                }
        result = index.initialize_project(
            workspace_path,
            name,
            dry_run=dry_run,
            excludes=list(extra_excludes or []),
            scope_presets=(
                {key: _tool_input_dict(value) for key, value in scope_presets.items()}
                if scope_presets is not None else None
            ),
        )
        if result.get("ok") and not dry_run:
            diagnostics = sync_runtime_projects()
            project_id = result.get("project_id")
            if project_id not in index.projects:
                result = {
                    **result,
                    "ok": False,
                    "error": "runtime_registration_unavailable",
                    "message": "项目已持久化登记，但当前进程无法加载该项目；请检查 registry_diagnostics。",
                    "registry_diagnostics": _bounded_registry_diagnostics(diagnostics),
                }
            else:
                result["registry_sync"] = _bounded_registry_diagnostics(diagnostics)
        return _bound_output(result)

    @register_legacy_tool()
    @metadata_response
    def browse(
        directory: str = "", limit: int = 100, offset: int = 0, project_id: _ProjectIdInput | None = None
    ) -> dict[str, Any]:
        """列出项目内目录的直接子项。分页状态见 complete/truncated/stop_reason；按 pagination.next_offset 续读。"""
        selected = select_project(project_id)
        if isinstance(selected, dict):
            return selected
        selected_id, project = selected
        result = project.browse(directory=directory, limit=limit, offset=offset)
        return _with_read_guidance(
            result,
            selected_id,
            continuation_field="pagination.next_offset",
            scope_note="browse 列出所选目录的直接子项，不递归读取整个项目。",
        )

    @register_legacy_tool()
    @metadata_response
    def preview(
        path: str, start_line: int = 1, line_count: int = 80, project_id: _ProjectIdInput | None = None
    ) -> dict[str, Any]:
        """按 1 起始行号预览 UTF-8 文本；返回行号、截断原因和续读信息。"""
        selected = select_project(project_id)
        if isinstance(selected, dict):
            return selected
        selected_id, project = selected
        return _with_read_guidance(
            index.preview(selected_id, path, start_line=start_line, line_count=line_count),
            selected_id,
            continuation_field="next_start_line",
            scope_note="preview 只返回指定文件的行范围；单文件续读使用 next_start_line。",
            freshness_note="version_token 对应本次实际预览快照；这不会写入语义 Evidence freshness 观察。",
        )

    @register_legacy_tool()
    @metadata_response
    def preview_many(
        requests: Annotated[list[dict[str, Any]], Field(min_length=1, max_length=128)],
        offset: Annotated[int, Field(ge=0)] = 0,
        project_id: _ProjectIdInput | None = None,
    ) -> dict[str, Any]:
        """批量预览项目文件，requests 每项为 {path,start_line?,line_count?}。完整列表最多128项/128KB；每次最多8项，但输出、哈希或时间预算可能更早停止，不能假设页大小固定。逐项检查原 request_index、ok/error、version_token_status 与 truncated；整批用响应的 next_offset 和同一原列表续读，单文件用 next_start_line 续行。available 令牌对应该项实际读取快照，提交 update_map 时仍须重新预检。跨次不锁定快照；超长单项不保证有可续读令牌，必要时单独调用 preview。"""
        selected = select_project(project_id)
        if isinstance(selected, dict):
            return selected
        selected_id, _project = selected
        return _with_read_guidance(
            index.preview_many(selected_id, requests=requests, offset=offset),
            selected_id,
            continuation_field="next_offset",
            scope_note="preview_many 的批次最多处理 8 项；next_offset 续整批，单项 next_start_line 续该文件。",
            freshness_note="可用 version_token 对应该项实际快照；批量预览不会写入地图 freshness。",
        )

    @register_legacy_tool()
    @metadata_response
    def search(
        mode: Literal["path", "source", "map"],
        query: _SearchQueryInput,
        directory: str = "",
        limit: int = 20,
        context_lines: int = 0,
        case_sensitive: bool = True,
        offset: int = 0,
        include: Annotated[list[Annotated[str, Field(min_length=1, max_length=256)]], Field(max_length=32)] | None = None,
        exclude: Annotated[list[Annotated[str, Field(min_length=1, max_length=256)]], Field(max_length=32)] | None = None,
        project_id: _ProjectIdInput | None = None,
        node_types: Annotated[
            list[Literal["Project", "Module", "Concept", "File"]],
            Field(min_length=1, max_length=4),
        ] | None = None,
        lifecycles: Annotated[
            list[Literal["unspecified", "proposed", "implemented", "historical"]],
            Field(min_length=1, max_length=4),
        ] | None = None,
        scope_name: str | None = None,
    ) -> dict[str, Any]:
        """搜索 path、source 或 map。path 按路径片段查找，source 搜源码字面量；map 查节点名称、别名和摘要，未筛选时也可能返回 File。query 可为字符串或最多 8 个词组的列表（path/source 按并集去重返回，结果附 matched_queries；map 仅接受单字符串）。只看概念时传 node_types=[\"Concept\"]；map 不接受 directory/context_lines。map 可传 lifecycles（unspecified/proposed/implemented/historical）筛选 Module/Concept；Project/File 自动节点不受影响，默认不筛选。include/exclude 仅供 source：项目根相对、大小写敏感的 Git wildmatch 模式，Windows 分隔符转 /；include 任一匹配（空集不限制）、exclude 优先，不能开放原忽略文件。最多各 32 条、每条 256 字符；不接受绝对路径、.. 或 ! 规则。map 页用 next_offset 续读；path/source 没有续读游标，预算或不可读后代路径导致结果不完整时检查 truncated、reason 和 skipped_paths。"""
        selected = select_project(project_id)
        if isinstance(selected, dict):
            return selected
        selected_id, project = selected
        named_scope = None
        if scope_name is not None:
            if mode != "source" or directory or include is not None or exclude is not None:
                return {"ok": False, "error": "invalid_input", "message": "scope_name 仅用于 source 且不能与 directory/include/exclude 同传。", "project_id": selected_id}
            from project_preview.project_metadata import source_scope
            named_scope = source_scope(index, selected_id, scope_name)
            if not named_scope.get("ok"):
                return named_scope
            profile = named_scope["profile"]
            directory, include, exclude = profile["directory"], profile["include"], profile["exclude"]
        if mode != "source" and (include is not None or exclude is not None):
            return {"ok": False, "error": "invalid_input", "message": "include/exclude 仅适用于 source 搜索。", "project_id": selected_id}
        if mode == "map":
            if not isinstance(query, str):
                return {"ok": False, "error": "invalid_input", "message": "map 搜索只接受单个字符串 query；多词组并集请使用 lookup/grep 或 source/path。", "project_id": selected_id}
            if directory or context_lines != 0:
                return {"ok": False, "error": "invalid_input", "message": "map 搜索不接受 directory 或 context_lines。", "project_id": selected_id}
            result = index.search_map(
                selected_id, query, limit=limit, offset=offset, case_sensitive=case_sensitive,
                node_types=node_types, lifecycles=lifecycles,
            )
            return _with_read_guidance(
                result,
                selected_id,
                continuation_field="next_offset",
                scope_note="map 搜索只计 effective_query 的匹配范围；lifecycles 仅筛 Module/Concept，未指定 node_types 时可能返回 File。next_offset 不是签名游标，续页时保留这些筛选并将 offset 设为 next_offset。",
                freshness_note="map 搜索不读取源码或核验 freshness。",
                continuation_arguments={
                    "project_id": selected_id,
                    "mode": "map",
                    "query": query,
                    "case_sensitive": case_sensitive,
                    "node_types": node_types,
                    "lifecycles": lifecycles,
                    "limit": result.get("limit", limit),
                },
                continuation_note="；将 offset 更新为响应 next_offset，查询条件保持不变。",
            )
        if node_types is not None:
            return {"ok": False, "error": "invalid_input", "message": "node_types 仅适用于 map 搜索。", "project_id": selected_id}
        if lifecycles is not None:
            return {"ok": False, "error": "invalid_input", "message": "lifecycles 仅适用于 map 搜索。", "project_id": selected_id}
        if offset != 0:
            return {"ok": False, "error": "invalid_input", "message": "offset 仅适用于 map 搜索。", "project_id": selected_id}
        result = project.search(
            mode=mode,
            query=query,
            directory=directory,
            limit=limit,
            context_lines=context_lines,
            case_sensitive=case_sensitive,
            include=include,
            exclude=exclude,
        )
        if named_scope is not None:
            result["named_scope"] = {"name": scope_name, "origin": named_scope["origin"], "profile": named_scope["profile"], "metadata_hash": named_scope["metadata_hash"]}
        return _with_read_guidance(
            result,
            selected_id,
            continuation_field="next_offset",
            scope_note=(
                "path 搜索查项目文件路径片段；没有分页游标时，预算截断需缩小目录或查询词。"
                if mode == "path" else
                "source 搜索查所选范围内的源码字面量；它不等同于 map 概念搜索，预算截断需缩小范围。"
            ),
            freshness_note="path/source 搜索不会写入语义 Evidence freshness 观察。",
        )

    @register_legacy_tool()
    @metadata_response
    def project_info(project_id: _ProjectIdInput | None = None, scope_offset: int = 0, scope_limit: int = 8) -> dict[str, Any]:
        """只读项目元信息、入口、默认值和命名范围；缺少配置时使用服务默认值。不注册、不刷新、不写图。项目资源 galhcg://projects/{project_id}/info 保留本工具的完整详情。"""
        selected = select_project(project_id)
        if isinstance(selected, dict):
            return selected
        return _with_project_selection(index.project_info(selected[0], scope_offset=scope_offset, scope_limit=scope_limit), selected[0])

    @register_legacy_tool()
    @metadata_response
    def lookup(
        query: _LookupQueryInput,
        project_id: _ProjectIdInput | None = None,
        scope_name: str | None = None,
        limit: int | None = None,
        offset: int = 0,
        case_sensitive: bool | None = None,
        node_types: list[Literal["Project", "Module", "Concept", "File"]] | None = None,
        lifecycles: list[Literal["unspecified", "proposed", "implemented", "historical"]] | None = None,
    ) -> dict[str, Any]:
        """查词义：精确名称/别名优先，其次名称/别名包含、摘要包含。query 可为字符串或最多 8 个词组的列表（服务端并集去重、统一排序，结果以 matched_queries 标注命中词组）。返回释义摘要、歧义候选和上下文入口，不自动选定含义、不做词变体。只传 query/project_id 使用项目默认；scope_name 是节点范围。分页使用 next_offset，查询非快照。"""
        selected = select_project(project_id)
        if isinstance(selected, dict):
            return selected
        return _with_project_selection(index.lookup(selected[0], query, scope_name=scope_name, limit=limit, offset=offset,
            case_sensitive=case_sensitive, node_types=node_types, lifecycles=lifecycles), selected[0])

    @register_legacy_tool()
    @metadata_response
    def grep(
        query: _LookupQueryInput,
        project_id: _ProjectIdInput | None = None,
        fields: list[Literal["name", "summary", "aliases"]] | None = None,
        scope_name: str | None = None,
        limit: int | None = None,
        offset: int = 0,
        case_sensitive: bool | None = None,
        node_types: list[Literal["Project", "Module", "Concept", "File"]] | None = None,
        lifecycles: list[Literal["unspecified", "proposed", "implemented", "historical"]] | None = None,
    ) -> dict[str, Any]:
        """GALHCGgrep：严格字面量搜索图内 name(title)/summary/aliases，可选字段并返回命中片段。query 可为字符串或最多 8 个词组的列表（服务端并集去重，片段按词组分组，matched_queries 标注命中来源）。不扩展词变体、不搜索关联文件/子节点。无项目类型默认值时查询全部节点类型；项目默认与 scope_name 可筛选类型。续页使用 next_offset。"""
        selected = select_project(project_id)
        if isinstance(selected, dict):
            return selected
        return _with_project_selection(index.grep(selected[0], query, fields=fields, scope_name=scope_name, limit=limit, offset=offset,
            case_sensitive=case_sensitive, node_types=node_types, lifecycles=lifecycles), selected[0])

    @server.resource("galhcg://projects/{project_id}/info", mime_type="application/json", description="项目元信息和查询默认值；project_id 必须来自已核对的项目身份。")
    def project_info_resource(project_id: str) -> str:
        result = project_info(project_id, include_metadata=["all"])
        if not result.get("ok"):
            error_type = ResourceNotFoundError if result.get("error") == "unknown_project" else ResourceError
            raise error_type(f"{result.get('error')}: {result.get('message', '')}")
        return json.dumps(result, ensure_ascii=False)

    @server.resource("galhcg://projects/{project_id}/nodes/{node_id}", mime_type="application/json", description="节点纯读上下文；不重读源码或核验 freshness。")
    def node_context_resource(project_id: str, node_id: str) -> str:
        selected = select_project(project_id)
        if isinstance(selected, dict):
            error_type = ResourceNotFoundError if selected.get("error") == "unknown_project" else ResourceError
            raise error_type(selected.get("error", "project_unavailable"))
        result = index.context(selected[0], unquote(node_id), check_freshness=False)
        if not result.get("ok"):
            error_type = ResourceNotFoundError if result.get("error") == "node_not_found" else ResourceError
            raise error_type(result.get("error", "resource_unavailable"))
        return json.dumps(_with_project_selection(result, selected[0]), ensure_ascii=False)

    @register_legacy_tool()
    @metadata_response
    def refresh(
        directory: str = "",
        include: Annotated[list[Annotated[str, Field(min_length=1, max_length=256)]], Field(max_length=32)] | None = None,
        exclude: Annotated[list[Annotated[str, Field(min_length=1, max_length=256)]], Field(max_length=32)] | None = None,
        project_id: _ProjectIdInput | None = None,
    ) -> dict[str, Any]:
        """刷新整个项目或指定目录的文件清单；directory 必须是项目根或其下目录，传文件路径会返回 not_directory。include/exclude 是项目根相对的 Git wildmatch 文件/目录模式；例如根级单文件用 directory=\"\"、include=[\"README.md\"]，嵌套文件用 directory=\"docs\"、include=[\"docs/guide.md\"]。include 筛选纳入的文件，不缩小 directory 扫描范围，也不保证单文件扫描成本。exclude 会在扫描前剪枝。过滤不会覆盖 .gitignore、默认忽略或链接边界；范围外旧 File 项保留，扫描失败保留旧清单并记录失败。刷新不重建 Concept 或 maps_to；移除旧 File 节点可能连带移除直接映射，路径 Evidence 仍需复核。"""
        selected = select_project(project_id)
        if isinstance(selected, dict):
            return selected
        selected_id, _project = selected
        return _with_project_selection(
            index.refresh(selected_id, directory=directory, include=include, exclude=exclude),
            selected_id,
        )

    @register_legacy_tool()
    @metadata_response
    def refresh_history(
        limit: int = 20, offset: int = 0, project_id: _ProjectIdInput | None = None
    ) -> dict[str, Any]:
        """按项目查询可分页的索引构建记录，包括耗时、文件/目录数、元数据字节和失败信息。用 next_offset 续读；complete/truncated/stop_reason 表示分页状态。"""
        selected = select_project(project_id)
        if isinstance(selected, dict):
            return selected
        selected_id, _project = selected
        return _with_read_guidance(
            index.refresh_history(selected_id, limit=limit, offset=offset),
            selected_id,
            continuation_field="next_offset",
            scope_note="refresh_history 仅返回该项目的刷新运行记录页。",
        )

    @register_legacy_tool()
    @metadata_response
    def status(project_id: _ProjectIdInput | None = None, limit: int = 20, offset: int = 0) -> dict[str, Any]:
        """报告文件清单、最近刷新情况、语义关联覆盖和最近已保存的 freshness 观察；不会实时重算全库状态。多项目状态分页用 next_offset，分页状态见 complete/truncated/stop_reason。"""
        diagnostics = sync_runtime_projects()
        if diagnostics.get("ok") is not True:
            return {
                "ok": False,
                "error": diagnostics.get("error", "index_store_error"),
                "message": diagnostics.get("message", "无法同步持久化项目注册表；本次请求未执行。"),
                "request_executed": False,
                "registry_diagnostics": _bounded_registry_diagnostics(diagnostics),
            }
        if project_id is not None:
            if any(
                isinstance(item, dict) and item.get("project_id") == project_id
                for field in ("unavailable", "conflicts")
                for item in diagnostics.get(field, [])
            ):
                return {
                    "ok": False,
                    "error": "project_unavailable",
                    "message": "项目已登记，但当前服务实例无法按允许根目录或路径规则加载。",
                    "project_id": project_id,
                    "request_executed": False,
                    "registry_diagnostics": _bounded_registry_diagnostics(diagnostics),
                }
            selected = _select_project(index, project_id)
            if isinstance(selected, dict):
                return selected
        result = index.status(project_id, limit=limit, offset=offset)
        if diagnostics.get("unavailable") or diagnostics.get("conflicts"):
            result["registry_diagnostics"] = _bounded_registry_diagnostics(diagnostics)
        return _with_read_guidance(
            result,
            project_id,
            continuation_field="next_offset",
            scope_note="status 汇总已保存清单和最近观察；complete 只表示本次返回的项目页已读完。",
            freshness_note="freshness 是最近已保存观察的汇总，不会在 status 调用中实时重算文件哈希。",
        )

    @register_legacy_tool()
    @metadata_response
    def overview(
        cursor: str | None = None,
        project_id: _ProjectIdInput | None = None,
        lifecycles: Annotated[
            list[Literal["unspecified", "proposed", "implemented", "historical"]],
            Field(min_length=1, max_length=4),
        ] | None = None,
    ) -> dict[str, Any]:
        """读取单个项目的概况和 Project→Module→Concept 结构。可选 lifecycles 筛选 Module/Concept，Project 根不受影响；默认保留全部生命周期，含 historical。过滤后不穿过被筛掉的语义节点。默认最多两跳；complete 只表示 effective_query 范围内读完。stats 组的 project.semantic_map 汇总与 freshness 仍是全项目范围且来自最近已保存观察，本次不会核验。"""
        selected = select_project(project_id)
        if isinstance(selected, dict):
            return selected
        selected_id, _project = selected
        status_result = index.status(selected_id, limit=1, offset=0)
        if not status_result.get("ok"):
            return status_result
        projects_page = status_result.get("projects", [])
        if not projects_page:
            return {"ok": False, "error": "unknown_project", "message": f"未找到项目：{selected_id}", "project_id": selected_id}
        result = index.traverse(
            selected_id, project_node_id(selected_id), relations=["contains"], direction="outgoing",
            max_depth=2, node_limit=30, edge_limit=60, cursor=cursor,
            node_types=["Project", "Module", "Concept"],
            lifecycles=lifecycles,
        )
        result = add_effective_query(result, "overview")
        if not result.get("ok"):
            return result
        project = projects_page[0]
        summary = project.get("semantic_map", {})
        project_summary = {
            key: project.get(key)
            for key in (
                "project_id", "root", "root_truncated", "root_fingerprint",
                "discovered_file_count", "discovered_directory_count",
            )
        }
        project_summary["semantic_map"] = {
            key: summary.get(key)
            for key in (
                "semantic_node_count", "semantic_edge_count", "mapped_file_count",
                "evidence_file_count", "unassociated_file_count", "node_counts",
                "relation_counts", "freshness",
            )
        }
        project_summary["semantic_map_scope"] = {
            "lifecycle_filter_applied": False,
            "scope": "whole_project",
            "note": "overview 返回的结构节点可按 lifecycles 过滤；此汇总计数与 freshness 仍覆盖全项目。",
        }
        return _with_project_selection({**result, "project": project_summary}, selected_id)

    @register_legacy_tool()
    @metadata_response
    def map_view(
        node_id: _NodeIdInput,
        view: Literal["structure", "dependencies", "files"],
        cursor: str | None = None,
        project_id: _ProjectIdInput | None = None,
    ) -> dict[str, Any]:
        """view 取 structure、dependencies 或 files；前两项从 Module/Concept 开始，files 从 Concept 开始。query 组返回 effective_query；项目根用 overview，高级关系组合用 traverse。"""
        selected = select_project(project_id)
        if isinstance(selected, dict):
            return selected
        selected_id, _project = selected
        accepted_prefixes = {
            "structure": ("module:", "concept:"),
            "dependencies": ("module:", "concept:"),
            "files": ("concept:",),
        }[view]
        if not node_id.startswith(accepted_prefixes):
            return {
                "ok": False,
                "error": "invalid_input",
                "message": f"view={view} 的起点必须是 {', '.join(prefix.rstrip(':') for prefix in accepted_prefixes)} 节点。",
                "project_id": selected_id,
            }
        query = {
            "structure": {
                "relations": ["contains"], "direction": "outgoing", "max_depth": 2,
                "node_types": ["Module", "Concept"],
            },
            "dependencies": {
                "relations": ["depends_on"], "direction": "outgoing", "max_depth": 1,
                "node_types": ["Module", "Concept"],
            },
            "files": {
                "relations": ["maps_to"], "direction": "outgoing", "max_depth": 1,
                "node_types": ["Concept", "File"],
            },
        }[view]
        result = index.traverse(
            selected_id, node_id, **query, node_limit=50, edge_limit=100, cursor=cursor,
        )
        return _with_project_selection(add_effective_query(result, view), selected_id)

    @register_legacy_tool()
    @metadata_response
    def map_inventory(
        directory: str | None = None,
        scope_name: Annotated[str, Field(min_length=1, max_length=64)] | None = None,
        selection: Literal["all", "unmapped", "unassociated"] | None = None,
        concept_id: _NodeIdInput | None = None,
        roles: Annotated[list[Literal["implementation", "documentation", "test", "unspecified"]], Field(max_length=4)] | None = None,
        limit: Annotated[int, Field(ge=1, le=100)] | None = None,
        owner_limit: Annotated[int, Field(ge=1, le=50)] | None = None,
        cursor: Annotated[str, Field(max_length=8192)] | None = None,
        project_id: _ProjectIdInput | None = None,
    ) -> dict[str, Any]:
        """迁移后纯读盘点持久化清单与语义关联，不读取正文、哈希文件或写 freshness。可用项目初始化时配置的 scope_name 预设限定已保存清单；与 directory 同传会拒绝。scope 预设不扫描磁盘，也不覆盖 .gitignore、服务默认或项目额外排除；清单外范围不在统计中。refresh 成功不代表语义迁移完成：检查 all/unmapped/unassociated 和旧 Evidence，再核对新路径；同名文件不构成语义等价。unmapped=F−M、unassociated=F−(M∪E)；next_cursor 续文件页，entries[].owners_next_cursor 独立续 owner 页，始终跟随返回游标。预算停止与总量精确性见 stop_reason/complete/truncated；局部刷新不代表全项目刷新，历史路径磁盘状态未核验。"""
        selected = select_project(project_id)
        if isinstance(selected, dict):
            return selected
        selected_id, _project = selected
        return _with_read_guidance(
            index.map_inventory(selected_id, directory=directory, scope_name=scope_name, selection=selection,
                concept_id=concept_id, roles=roles, limit=limit, owner_limit=owner_limit, cursor=cursor),
            selected_id,
            continuation_field="next_cursor",
            scope_note="map_inventory 只盘点已保存清单与地图关系；命名范围只缩小该清单，不是磁盘全集；文件页和每文件 owner 页分别续读。",
        )

    @register_legacy_tool()
    @metadata_response
    def audit_map_quality(
        directory: Annotated[str, Field(max_length=4_096)] | None = None,
        scope_name: Annotated[str, Field(min_length=1, max_length=64)] | None = None,
        concept_id: _NodeIdInput | None = None,
        target_path: Annotated[str, Field(min_length=1, max_length=4_096)] | None = None,
        limit: Annotated[int, Field(ge=1, le=10)] | None = None,
        cursor: Annotated[str, Field(max_length=8_192)] | None = None,
        evidence_cursor: Annotated[str, Field(max_length=8_192)] | None = None,
        evidence_limit: Annotated[int, Field(ge=1, le=20)] | None = None,
        project_id: _ProjectIdInput | None = None,
    ) -> dict[str, Any]:
        """只读审计已保存的 Concept→File maps_to 候选。确定性提示缺失/unspecified角色、缺Evidence、最近已保存stale/unknown观察及proposed/historical人工复核；不读磁盘、不写freshness、不自动修改图。directory 与 scope_name 互斥，后者只过滤预先保存的清单范围。候选页用 next_cursor；每个Concept/关系 owner 的Evidence另有独立 next_cursor，分别检查 complete。路径和freshness只反映存储值，可能过时。"""
        selected = select_project(project_id)
        if isinstance(selected, dict):
            return selected
        selected_id, _project = selected
        result = index.audit_map_quality(
            selected_id, directory=directory, scope_name=scope_name, concept_id=concept_id,
            target_path=target_path, limit=limit, cursor=cursor,
            evidence_cursor=evidence_cursor, evidence_limit=evidence_limit,
        )
        return _with_project_selection(result, selected_id)

    @register_legacy_tool()
    @metadata_response
    def plan_path_migration(
        moves: Annotated[list[_MigrationMoveInput], Field(min_length=1, max_length=16)],
        limit: Annotated[int, Field(ge=1, le=20)] | None = None,
        cursor: Annotated[str, Field(max_length=8_192)] | None = None,
        evidence_cursor: Annotated[str, Field(max_length=8_192)] | None = None,
        evidence_limit: Annotated[int, Field(ge=1, le=10)] | None = None,
        project_id: _ProjectIdInput | None = None,
    ) -> dict[str, Any]:
        """只读盘点显式旧/新文件或目录路径。即使旧路径已缺失仍查询保存的Evidence和关系；分列maps_to、contains与其他直接边，并提示File级联风险和忽略/缺失停点。不会refresh、hash文件、删除或更新语义图；plan_only=true、execution_performed=false表示本工具未执行，不是提交许可。每页都须重传同一moves；impact next_cursor 与每owner Evidence next_cursor 分别续读，检查目录展开、页complete和每owner evidence_complete；磁盘观察带时间且跨页不构成快照。"""
        selected = select_project(project_id)
        if isinstance(selected, dict):
            return selected
        selected_id, _project = selected
        result = index.plan_path_migration(
            selected_id,
            moves=[_tool_input_dict(item) for item in moves],
            limit=limit, cursor=cursor, evidence_cursor=evidence_cursor,
            evidence_limit=evidence_limit,
        )
        return _with_project_selection(result, selected_id)

    @register_legacy_tool()
    @metadata_response
    def audit_manifest_disk(
        directory: Annotated[str, Field(max_length=4_096)] | None = None,
        scope_name: Annotated[str, Field(min_length=1, max_length=64)] | None = None,
        include: Annotated[list[Annotated[str, Field(min_length=1, max_length=256)]], Field(max_length=32)] | None = None,
        exclude: Annotated[list[Annotated[str, Field(min_length=1, max_length=256)]], Field(max_length=32)] | None = None,
        limit: Annotated[int, Field(ge=1, le=50)] | None = None,
        owner_limit: Annotated[int, Field(ge=1, le=20)] | None = None,
        cursor: Annotated[str, Field(max_length=8_192)] | None = None,
        project_id: _ProjectIdInput | None = None,
    ) -> dict[str, Any]:
        """只读对账持久化文件/目录清单、保存的Evidence/maps_to路径与当前磁盘元数据。directory/include/exclude 使用项目根相对路径模式；include只筛文件，目录行仍作结构元数据比较；也可用初始化时保存的scope_name，不能与显式路径过滤同传。只检查类型、size和mtime，不读取或哈希源码正文；必要时沿现有安全边界读取.gitignore规则。只在完整枚举父目录时证明清单路径missing，忽略/排除/链接/不可读/预算中断路径不会冒报missing。返回missing、new_unindexed、type_changed和文件metadata_changed；后者不是内容变化证明，移动/重命名不自动配对。文件页next_cursor与每条差异的owners_next_cursor分别续读，owner只含该路径直接maps_to和node/edge Evidence引用，不递归扩图。文件页complete表示本次磁盘范围扫描及文件分页完整，all_owners_complete另看owner分页；磁盘fingerprint绑定路径/类型、文件size/mtime、已解析.gitignore pattern/include序列哈希和服务默认/当前启动额外排除规则签名，不是磁盘快照或内容哈希。命名scope游标仅存名称、profile哈希和页大小；显式过滤过大导致续读token超过8192字符时返回cursor_too_large。预算限制2秒磁盘、5000项、1MiB路径累计及6.5秒总耗时；扫描不刷新清单、不写地图或freshness。"""
        selected = select_project(project_id)
        if isinstance(selected, dict):
            return selected
        selected_id, _project = selected
        return _with_project_selection(index.audit_manifest_disk(
            selected_id, directory=directory, scope_name=scope_name,
            include=include, exclude=exclude, limit=limit,
            owner_limit=owner_limit, cursor=cursor,
        ), selected_id)

    @register_legacy_tool()
    @metadata_response
    def review_changes(
        directory: str | None = None,
        path: str | None = None,
        limit: int | None = None,
        offset: int | None = None,
        cursor: Annotated[str, Field(max_length=8_192)] | None = None,
        owner_offset: int | None = None,
        owner_limit: int | None = None,
        include_unchanged: bool | None = None,
        project_id: _ProjectIdInput | None = None,
    ) -> dict[str, Any]:
        """只读复核有直接 Evidence 或 maps_to 关联的文件。limit 默认 20、最大生效值 20；owner_limit 默认 5、最大生效值 5；两者须为正整数，超过上限会钳制并在 query 组的 parameter_feedback 返回 requested/effective/request_sources/adjustments。续读时传 next_cursor 与 project_id 即可恢复筛选和页大小；显式重传的条件须匹配。旧 offset/owner_offset 可用但不能与 cursor 混用。version_token 用于确认内容变化，mtime 仅作线索。complete/truncated/stop_reason 区分普通续页与预算停止。path 与 directory 不能同时指定；查询不会刷新清单、写 freshness 或改语义图。"""
        selected = select_project(project_id)
        if isinstance(selected, dict):
            return selected
        selected_id, _project = selected
        return _with_read_guidance(index.review_changes(
            selected_id,
            directory=directory,
            path=path,
            limit=limit,
            offset=offset,
            cursor=cursor,
            owner_offset=owner_offset,
            owner_limit=owner_limit,
            include_unchanged=include_unchanged,
        ), selected_id,
            continuation_field="next_cursor",
            scope_note="review_changes 只检查所选目录/路径中直接关联的 Evidence 与 maps_to 文件；不会沿 Concept 邻接递归。",
            freshness_note="本调用可以读取并哈希直接依据以报告变化，但不会写入 verify_freshness 的观察记录。",
            continuation_arguments={"project_id": selected_id},
            continuation_note="；原筛选和页大小由签名游标恢复，显式传入时必须匹配。",
        )

    @register_legacy_tool()
    @metadata_response
    def verify_freshness(
        owner_type: Literal["node", "edge"], owner_id: _NodeIdInput, project_id: _ProjectIdInput | None = None
    ) -> dict[str, Any]:
        """显式重查一个语义节点或关系的 Evidence，并写入带 observed_at 的最新 freshness 观察；不会改动节点、关系或 Evidence。fresh/stale 只描述本次观察时刻；预算不足或无 Evidence 会返回 unknown/不完整。context 和 overview 只读最近已保存观察，不替代本工具。"""
        selected = select_project(project_id)
        if isinstance(selected, dict):
            return selected
        selected_id, _project = selected
        return _with_project_selection(index.verify_freshness(selected_id, owner_type, owner_id), selected_id)

    @register_legacy_tool()
    @metadata_response
    def list_freshness_owners(
        observation_status: Literal["stale", "unknown", "unchecked", "fresh", "all"] | None = None,
        owner_type: Literal["node", "edge", "all"] | None = None,
        limit: Annotated[int, Field(ge=1, le=20)] | None = None,
        cursor: Annotated[str, Field(max_length=8_192)] | None = None,
        project_id: _ProjectIdInput | None = None,
    ) -> dict[str, Any]:
        """只读分页导航语义owner最近保存的freshness观察。observation_status可筛stale/unknown/unchecked/fresh/all，默认all；owner_type可筛node/edge/all，默认all。每页1–20项，完整按next_cursor续读。返回Evidence数量、最近观察时间、检查覆盖与stale路径；unchecked区分never_checked和no_evidence。纯读SQLite快照，不读取源码、不哈希、不写freshness；游标绑定地图revision和所有观察字段，地图或观察变化后须从头查询。"""
        selected = select_project(project_id)
        if isinstance(selected, dict):
            return selected
        selected_id, _project = selected
        return _with_read_guidance(
            index.list_freshness_owners(
                selected_id,
                observation_status=observation_status,
                owner_type=owner_type,
                limit=limit,
                cursor=cursor,
            ),
            selected_id,
            continuation_field="next_cursor",
            scope_note="只枚举语义节点和非服务管理关系的已保存freshness观察状态，不核验磁盘或写入观察。",
            continuation_arguments={"project_id": selected_id},
            continuation_note="；筛选和页大小由签名游标恢复，显式提供时须匹配。地图或freshness观察变化后从头查询。",
        )

    @register_legacy_tool()
    @metadata_response
    def list_files(
        directory: str = "",
        limit: int = 100,
        offset: int = 0,
        include_directories: bool = False,
        project_id: _ProjectIdInput | None = None,
    ) -> dict[str, Any]:
        """查询上次成功刷新的持久化清单，按相对路径稳定排序并分页。输出预算可能使实际条数少于 limit；始终按响应的 next_offset 续读，直到 next_offset 为 null，不要自行递增。complete/truncated/stop_reason 区分普通续页与预算停止。"""
        selected = select_project(project_id)
        if isinstance(selected, dict):
            return selected
        selected_id, _project = selected
        return _with_read_guidance(index.list_files(
            selected_id,
            directory=directory,
            include_directories=include_directories,
            limit=limit,
            offset=offset,
        ), selected_id,
            continuation_field="next_offset",
            scope_note="list_files 查询上次成功刷新的持久化清单，不会重新扫描磁盘。",
        )

    @register_legacy_tool()
    @metadata_response
    def plan_map_updates(
        upsert_nodes: Annotated[list[_MapNodeInput], Field(max_length=500)] | None = None,
        upsert_edges: Annotated[list[_MapEdgeInput], Field(max_length=1000)] | None = None,
        delete_node_ids: Annotated[list[_NodeIdInput], Field(max_length=MAX_DELETE_NODES)] | None = None,
        delete_edges: Annotated[list[_DeleteEdgeInput], Field(max_length=MAX_DELETE_EDGES)] | None = None,
        project_id: _ProjectIdInput | None = None,
    ) -> dict[str, Any]:
        """只读规划纯 upsert 批次，不提交、不读正文、不哈希 Evidence、不写 freshness。计划逐批列出原输入索引、按 owner 计数的 Evidence 引用、阶段和端点依赖；相同文件由不同 owner 引用仍分别计数。按顺序用原始数组索引重建每批，先 dry_run 再正式提交；单 owner 不拆，非空 delete、重复身份、缺端点、非法关系或 contains 环明确阻断。计划校验结构但不验证令牌（evidence_verified=false）。每批分别提交；遇错停止并记录已提交索引范围和失败批次，不保证多批整体事务或自动回滚。"""
        selected = select_project(project_id)
        if isinstance(selected, dict):
            return selected
        selected_id, _project = selected
        nodes = [_tool_input_dict(item) for item in upsert_nodes] if upsert_nodes is not None else []
        edges = [_tool_input_dict(item) for item in upsert_edges] if upsert_edges is not None else []
        result = index.plan_map_updates(
            selected_id,
            upsert_nodes=nodes,
            upsert_edges=edges,
            delete_node_ids=delete_node_ids,
            delete_edges=[_tool_input_dict(item) for item in delete_edges] if delete_edges is not None else None,
        )
        return _with_project_selection(_enrich_plan_owner_counts(result, nodes, edges), selected_id)

    @register_legacy_tool()
    @metadata_response
    def update_map(
        upsert_nodes: Annotated[list[_MapNodeInput], Field(max_length=MAX_UPSERT_NODES)] | None = None,
        delete_node_ids: Annotated[list[_NodeIdInput], Field(max_length=MAX_DELETE_NODES)] | None = None,
        upsert_edges: Annotated[list[_MapEdgeInput], Field(max_length=MAX_UPSERT_EDGES)] | None = None,
        delete_edges: Annotated[list[_DeleteEdgeInput], Field(max_length=MAX_DELETE_EDGES)] | None = None,
        project_id: _ProjectIdInput | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """原子提交一个语义图批次。节点字段含 name/summary/aliases/state/evidence 与 lifecycle（unspecified/proposed/implemented/historical，和 state 相互独立；省略时保留已有值）。边关系含 proposes_for（提案/历史源节点指向目标实现）以及 contains/maps_to/depends_on/related_to；maps_to 可带 roles。Evidence 为 {path,version_token}。每批最多校验32条 owner Evidence，相同文件被不同 owner 引用仍分别计数；不得删依据或拆开单 owner。使用 plan_map_updates 保留端点依赖和原输入索引，然后 dry_run=true；只有 valid=true 且完整时才立即正式提交同一批。失败时停止后续批次；本次响应说明这一批的预检/提交结果，多批没有整体事务或自动回滚。"""
        selected = select_project(project_id)
        if isinstance(selected, dict):
            return selected
        selected_id, _project = selected
        result = index.update_map(
            selected_id,
            upsert_nodes=[_tool_input_dict(item) for item in upsert_nodes] if upsert_nodes is not None else None,
            delete_node_ids=delete_node_ids,
            upsert_edges=[_tool_input_dict(item) for item in upsert_edges] if upsert_edges is not None else None,
            delete_edges=[_tool_input_dict(item) for item in delete_edges] if delete_edges is not None else None,
            dry_run=dry_run,
        )
        return _with_update_batch_guidance(
            result,
            dry_run=dry_run,
            selected_id=selected_id,
            nodes=[_tool_input_dict(item) for item in upsert_nodes] if upsert_nodes is not None else [],
            edges=[_tool_input_dict(item) for item in upsert_edges] if upsert_edges is not None else [],
        )

    @register_legacy_tool()
    @metadata_response
    def context(
        node_id: _NodeIdInput,
        neighbor_limit: int = 10,
        project_id: _ProjectIdInput | None = None,
        evidence_offset: int = 0,
        evidence_limit: int = 20,
    ) -> dict[str, Any]:
        """纯读查询稳定 ID 对应的节点、完整性标记、可分页依据、最近记录的新鲜度和局部结构；不会检查当前源码或写 freshness。neighbor_limit 默认 10、最大生效值 20（允许 0）；evidence_limit 默认 20、最大生效值 20（须为正整数）。超过上限会钳制，query 组的 parameter_feedback 返回 requested/effective/request_sources/adjustments。freshness 的 observed_at 表示最近观察时刻，不是本次实时保证；unknown/not_checked 时用 verify_freshness 明确重查。按 completeness、next_offset、continue_with 与 stop_reason 续读或改用 traverse。"""
        selected = select_project(project_id)
        if isinstance(selected, dict):
            return selected
        selected_id, _project = selected
        result = index.context(
            selected_id, node_id, neighbor_limit=neighbor_limit,
            evidence_offset=evidence_offset, evidence_limit=evidence_limit,
            check_freshness=False,
        )
        if not result.get("ok"):
            return _with_project_selection(result, selected_id)
        enriched = {
            **result,
            "read_guidance": context_read_guidance(result, node_id, selected_id),
            "freshness_guidance": freshness_read_guidance(
                node_id, selected_id,
                result.get("node_freshness") if isinstance(result.get("node_freshness"), dict) else {},
            ),
        }
        return _with_project_selection(enriched, selected_id)

    @register_legacy_tool()
    @metadata_response
    def traverse(
        start_node_id: _NodeIdInput,
        target_node_id: _NodeIdInput | None = None,
        relations: Annotated[
            list[Literal["contains", "maps_to", "depends_on", "related_to", "proposes_for"]],
            Field(min_length=1, max_length=5),
        ] | None = None,
        direction: Literal["outgoing", "incoming", "both"] | None = None,
        max_depth: Annotated[int, Field(ge=0, le=MAX_TRAVERSE_DEPTH)] | None = None,
        node_limit: Annotated[int, Field(ge=1, le=MAX_TRAVERSE_PAGE_NODES)] | None = None,
        edge_limit: Annotated[int, Field(ge=1, le=MAX_TRAVERSE_PAGE_EDGES)] | None = None,
        cursor: str | None = None,
        node_types: Annotated[
            list[Literal["Project", "Module", "Concept", "File"]],
            Field(min_length=1, max_length=4),
        ] | None = None,
        project_id: _ProjectIdInput | None = None,
        lifecycles: Annotated[
            list[Literal["unspecified", "proposed", "implemented", "historical"]],
            Field(min_length=1, max_length=4),
        ] | None = None,
    ) -> dict[str, Any]:
        """按关系方向作有界多跳遍历。direction/max_depth/node_limit/edge_limit 省略时使用默认值或从 next_cursor 恢复；显式冲突游标查询会拒绝。范围为 depth 0–8、每页 1–50 nodes 和 1–100 edges，超过上限由 MCP 拒绝。可选 lifecycles 筛选 Module/Concept；Project/File 不受影响，缺省包含全部阶段。被筛掉的语义节点不返回且阻断其邻接遍历，不会形成隐藏节点桥接边。筛选绑定 next_cursor；起点被筛掉时返回空结果并标明 filter_reason。proposes_for 是有向关系，按 source→target 遍历；related_to 仍无向。complete 只适用于 effective_query 范围。预算停止为 truncated=true；普通续页为 complete=false、truncated=false、stop_reason=page_limit，并用 next_cursor 原样续读。guidance 组的 read_guidance 提供当前范围与后续动作。"""
        selected = select_project(project_id)
        if isinstance(selected, dict):
            return selected
        selected_id, _project = selected
        result = index.traverse(
            selected_id, start_node_id, target_node_id=target_node_id,
            relations=relations, direction=direction, max_depth=max_depth,
            node_limit=node_limit, edge_limit=edge_limit, cursor=cursor,
            node_types=node_types, lifecycles=lifecycles,
        )
        return _with_project_selection(add_effective_query(result, "traverse"), selected_id)

    @register_legacy_tool()
    @metadata_response
    def resolve_paths(paths: list[str], project_id: _ProjectIdInput | None = None) -> dict[str, Any]:
        """在指定项目内解析精确相对路径并返回已索引文件节点 ID。"""
        selected = select_project(project_id)
        if isinstance(selected, dict):
            return selected
        selected_id, _project = selected
        return _with_read_guidance(
            index.resolve_paths(selected_id, paths),
            selected_id,
            continuation_field="next_cursor",
            scope_note="resolve_paths 精确解析调用中列出的相对路径，不会自动刷新清单。",
        )

    if tool_profile == "simple":
        from project_preview.progressive_tools import register_progressive_tools
        register_progressive_tools(server, index, select_project, sync_runtime_projects, enable_admin=enable_admin)
    return server


def _resolve_project_by_workspace_path(
    index: ProjectIndex, workspace_path: str
) -> dict[str, Any]:
    if not isinstance(workspace_path, str) or not workspace_path.strip() or "\x00" in workspace_path:
        return {
            "ok": False,
            "error": "invalid_workspace_path",
            "message": "workspace_path 必须是非空的绝对目录路径。",
        }
    try:
        supplied_path = Path(workspace_path).expanduser()
    except (OSError, RuntimeError, ValueError):
        return {
            "ok": False,
            "error": "invalid_workspace_path",
            "message": "workspace_path 无法解析为本机目录路径。",
        }
    if not supplied_path.is_absolute():
        return {
            "ok": False,
            "error": "workspace_path_not_absolute",
            "message": "workspace_path 必须是绝对路径；请传入 Agent 的项目工作目录。",
        }
    try:
        resolved_path = supplied_path.resolve(strict=True)
    except FileNotFoundError:
        return {
            "ok": False,
            "error": "workspace_path_not_found",
            "message": "workspace_path 不存在，请检查 Agent 当前工作目录。",
        }
    except (OSError, RuntimeError, ValueError):
        return {
            "ok": False,
            "error": "workspace_path_unavailable",
            "message": "workspace_path 无法解析；请检查路径或符号链接。",
        }
    if not resolved_path.is_dir():
        return {
            "ok": False,
            "error": "workspace_path_not_directory",
            "message": "workspace_path 必须指向目录。",
        }

    matches: list[tuple[int, str, str]] = []
    for project_id, project in index.projects.items():
        root_path = project.root
        try:
            common_path = os.path.commonpath((str(resolved_path), str(root_path)))
        except ValueError:
            # Windows paths on different drives do not share a common path.
            continue
        if os.path.normcase(os.path.normpath(common_path)) != os.path.normcase(os.path.normpath(str(root_path))):
            continue
        matches.append((len(root_path.parts), project_id, str(root_path)))

    if not matches:
        return {
            "ok": False,
            "error": "workspace_not_configured",
            "message": "Agent 工作目录不在当前服务可访问的已登记项目根目录内。若这是应纳入的新项目，可显式调用 initialize_project 预检或初始化。",
            "workspace_path": str(resolved_path),
            "selection_is_persistent": False,
            "request_executed": False,
            "initialization_hint": {
                "tool": "initialize_project",
                "required_inputs": ["workspace_path", "name"],
                "dry_run_default": True,
            },
            **_project_candidates(index),
        }

    deepest_root = max(depth for depth, _project_id, _root in matches)
    best_matches = [match for match in matches if match[0] == deepest_root]
    if len(best_matches) != 1:
        candidates = [
            {
                "project_id": project_id,
                "root_path": root_path[:511] + "…" if len(root_path) > 512 else root_path,
                "root_path_truncated": len(root_path) > 512,
            }
            for _depth, project_id, root_path in best_matches[:8]
        ]
        return {
            "ok": False,
            "error": "ambiguous_workspace_path",
            "message": "此工作目录匹配多个同等深度的已配置项目；请显式选择 project_id。",
            "workspace_path": str(resolved_path),
            "selection_is_persistent": False,
            "candidate_count": len(best_matches),
            "candidates_truncated": len(best_matches) > len(candidates),
            "candidates": candidates,
            "request_executed": False,
        }

    _depth, project_id, root_path = best_matches[0]
    return {
        "ok": True,
        "project_id": project_id,
        "root_path": root_path,
        "workspace_path": str(resolved_path),
        "match_type": "project_root" if os.path.normcase(root_path) == os.path.normcase(str(resolved_path)) else "subdirectory",
        "selection_reason": "unique_registered_root_contains_workspace",
        "selection_is_persistent": False,
        "project_selection": {
            "mode": "resolved_from_workspace_path",
            "reason": "unique_registered_root_contains_workspace",
            "selection_is_persistent": False,
        },
        "next_action": "核对 root_path 与预期项目根目录一致，然后在每次后续项目工具调用中显式传入此 project_id。",
    }


def _bounded_registry_diagnostics(value: Any, *, max_items: int = 8) -> dict[str, Any]:
    """Keep cross-process registry reports small and safe for MCP output limits."""
    if not isinstance(value, dict):
        return {"ok": False, "error": "registry_sync_failed"}
    result: dict[str, Any] = {"ok": value.get("ok", True) is True}
    for key in (
        "registered_project_count", "loaded_project_count", "added_project_count",
        "unavailable_count", "conflict_count", "diagnostics_truncated",
    ):
        item = value.get(key)
        if isinstance(item, (str, int, bool)) or item is None:
            result[key] = item
    for field in ("unavailable", "conflicts"):
        items = value.get(field)
        if not isinstance(items, list):
            continue
        bounded: list[dict[str, Any]] = []
        for raw in items[:max_items]:
            if not isinstance(raw, dict):
                continue
            entry: dict[str, Any] = {}
            for key in ("project_id", "root_path", "error", "message"):
                item = raw.get(key)
                if isinstance(item, str):
                    entry[key] = item[:512] + ("…" if len(item) > 512 else "")
            bounded.append(entry)
        result[field] = bounded
        result[f"{field}_truncated"] = bool(value.get(f"{field}_truncated")) or len(items) > max_items
        result[f"{field}_count"] = value.get(f"{field}_count", len(items))
    return result


def _select_project(
    index: ProjectIndex, project_id: str | None
) -> tuple[str, ProjectFiles] | dict[str, Any]:
    if project_id is None:
        return {
            "ok": False,
            "error": "project_id_required",
            "message": (
                "未提供 project_id；请求未执行。先用 Agent 的绝对工作目录调用 resolve_project，"
                "核对返回的 workspace_path/root_path，再显式传入其 project_id。服务不会读取客户端 cwd 或记住项目选择。"
            ),
            "selection_reason": "project_id_not_supplied",
            "selection_is_persistent": False,
            "request_executed": False,
            "identity_resolution": {
                "tool": "resolve_project",
                "required_input": "Agent 当前任务的绝对工作目录",
                "steps": [
                    "显式调用 resolve_project(workspace_path=...)。",
                    "核对返回的 workspace_path 与 root_path 确认项目身份。",
                    "将返回的 project_id 显式传给每次后续项目工具调用。",
                ],
            },
            **_project_candidates(index),
        }
    project = index.projects.get(project_id)
    if project is None:
        return {
            "ok": False,
            "error": "unknown_project",
            "message": f"未配置 project_id：{project_id}；请求未执行。请从 status 或 resolve_project 核对已登记项目。",
            "project_id": project_id,
            "selection_reason": "unknown_explicit_project_id",
            "selection_is_persistent": False,
            "request_executed": False,
            **_project_candidates(index),
        }
    return project_id, project


def _project_candidates(index: ProjectIndex, *, max_candidates: int = 8) -> dict[str, Any]:
    project_ids = index.project_ids()
    candidates = []
    for candidate_id in project_ids[:max_candidates]:
        root_path = str(index.projects[candidate_id].root)
        truncated = len(root_path) > 512
        candidates.append({
            "project_id": candidate_id,
            "root_path": root_path[:511] + "…" if truncated else root_path,
            "root_path_truncated": truncated,
        })
    return {
        "candidate_count": len(project_ids),
        "candidates_truncated": len(project_ids) > max_candidates,
        "candidates": candidates,
        "available_project_ids": project_ids[:32],
        "available_project_ids_truncated": len(project_ids) > 32,
    }


def _enrich_plan_owner_counts(
    result: dict[str, Any], nodes: list[Any], edges: list[Any]
) -> dict[str, Any]:
    """Attach compact per-owner counts to each planned batch without counting paths uniquely."""
    if not result.get("ok") or not isinstance(result.get("batches"), list):
        return result
    enriched = {**result}
    batches: list[dict[str, Any]] = []
    for raw_batch in result["batches"]:
        if not isinstance(raw_batch, dict):
            batches.append(raw_batch)
            continue
        batch = {**raw_batch}
        owners: list[dict[str, Any]] = []
        for operation, values, index_field, identity_fields in (
            ("upsert_nodes", nodes, "node_indices", ("id",)),
            ("upsert_edges", edges, "edge_indices", ("source_id", "relation", "target_id")),
        ):
            indices = batch.get(index_field, [])
            if not isinstance(indices, list):
                continue
            for input_index in indices:
                if type(input_index) is not int or not (0 <= input_index < len(values)):
                    continue
                owner = values[input_index]
                if not isinstance(owner, dict):
                    continue
                evidence = owner.get("evidence", [])
                references = len(evidence) if isinstance(evidence, list) else 0
                if references == 0:
                    continue
                entry: dict[str, Any] = {
                    "operation": operation,
                    "input_index": input_index,
                    "references": references,
                }
                identity = {field: owner[field] for field in identity_fields if field in owner}
                if operation == "upsert_nodes":
                    entry["owner_id"] = identity.get("id")
                else:
                    entry["edge"] = identity
                owners.append(entry)
        batch["evidence_owners"] = owners
        batches.append(batch)
    enriched["batches"] = batches
    return enriched


def _owner_evidence_counts(
    nodes: list[Any], edges: list[Any]
) -> tuple[list[dict[str, Any]], int]:
    owners: list[dict[str, Any]] = []
    total = 0
    for operation, values, identity_fields in (
        ("upsert_nodes", nodes, ("id",)),
        ("upsert_edges", edges, ("source_id", "relation", "target_id")),
    ):
        for input_index, owner in enumerate(values):
            if not isinstance(owner, dict):
                continue
            evidence = owner.get("evidence", [])
            references = len(evidence) if isinstance(evidence, list) else 0
            total += references
            if references == 0:
                continue
            entry: dict[str, Any] = {
                "operation": operation,
                "input_index": input_index,
                "references": references,
            }
            identity = {field: owner[field] for field in identity_fields if field in owner}
            if operation == "upsert_nodes":
                entry["owner_id"] = identity.get("id")
            else:
                entry["edge"] = identity
            owners.append(entry)
    return owners, total


def _with_update_batch_guidance(
    result: dict[str, Any], *, dry_run: bool, selected_id: str,
    nodes: list[Any], edges: list[Any],
) -> dict[str, Any]:
    owners, total_references = _owner_evidence_counts(nodes, edges)
    errors_complete = result.get("errors_complete") is True
    if dry_run:
        can_commit = result.get("valid") is True and errors_complete
        guidance = {
            "phase": "preflight",
            "valid": result.get("valid") is True,
            "complete": errors_complete,
            "evidence_references": result.get("evidence_references", total_references),
            "evidence_limit": result.get("evidence_limit", MAX_EVIDENCE_REFERENCES),
            "next_action": (
                "仅在本批预检完整且 valid=true 时，按原样立即正式提交同一批。"
                if can_commit else
                "停止本批提交；复核完整错误和依赖后重新规划，不得删减 Evidence 或跳过无效操作。"
            ),
        }
    else:
        guidance = {
            "phase": "commit",
            "committed_this_batch": result.get("ok") is True,
            "transaction_scope": "仅本次原子批次；多批不是整体事务。",
            "later_failure_effect": "若后续批次失败，本批不会自动回滚；记录已提交批次后停止后续批次。",
            "next_action": "写后用 search/map_view/context 回读本批结果；新批次仍需单独完整预检。",
        }
    enriched = {
        **result,
        "batch_guidance": guidance,
        "evidence_owners": owners,
        "evidence_references_by_owner_total": total_references,
    }
    if not result.get("ok"):
        enriched["batch_guidance"]["valid"] = False
        enriched["batch_guidance"]["complete"] = errors_complete
    return _with_project_selection(enriched, selected_id)


def _bound_output(
    result: dict[str, Any], *, project_id: str | None = None
) -> dict[str, Any]:
    """Keep all enriched MCP responses within 48 KB without slicing result data."""
    response = dict(result)
    if project_id is not None:
        response["project_id"] = project_id
        if response.get("ok"):
            response["project_selection"] = {
                "mode": "explicit",
                "reason": "caller_supplied_project_id",
                "selection_is_persistent": False,
            }

    if _json_size(response) <= MAX_MAP_OUTPUT_BYTES:
        return response

    omitted: list[str] = []
    advisory_fields = (
        "migration_guidance",
        "read_guidance",
        "freshness_guidance",
        "batch_guidance",
        "effective_query",
        "preset",
        "evidence_owners",
    )
    for field in advisory_fields:
        if field not in response:
            continue
        response.pop(field)
        omitted.append(field)
        candidate = {**response, "advisory_omitted": omitted}
        if _json_size(candidate) <= MAX_MAP_OUTPUT_BYTES:
            return candidate

    batches = response.get("batches")
    if isinstance(batches, list):
        batch_copies = [dict(item) if isinstance(item, dict) else item for item in batches]
        removed_owner_details = False
        for item in batch_copies:
            if isinstance(item, dict) and "evidence_owners" in item:
                item.pop("evidence_owners", None)
                removed_owner_details = True
        if removed_owner_details:
            response["batches"] = batch_copies
            omitted.append("batches[].evidence_owners")
            candidate = {**response, "advisory_omitted": omitted}
            if _json_size(candidate) <= MAX_MAP_OUTPUT_BYTES:
                return candidate

    # Never cut arrays, paths, evidence, or query results mid-record. Return an explicit
    # bounded diagnostic so the caller can narrow the request and rerun it.
    compact: dict[str, Any] = {
        "ok": False,
        "error": "output_budget",
        "message": (
            "完整结果与必要项目选择信息超过 48000 字节；未返回部分结果。请缩小查询范围后重试。"
        ),
        "request_executed": True,
        "result_omitted": True,
        "complete": False,
        "truncated": True,
        "stop_reason": "output_budget",
        "advisory_omitted": omitted,
    }
    if project_id is not None:
        compact["project_id"] = project_id
    if _json_size(compact) > MAX_MAP_OUTPUT_BYTES:
        return {
            "ok": False,
            "error": "output_budget",
            "request_executed": True,
            "result_omitted": True,
            "project_id": project_id,
        }
    return compact


def _with_project_selection(result: dict[str, Any], project_id: str) -> dict[str, Any]:
    return _bound_output(result, project_id=project_id)


def _with_read_guidance(
    result: dict[str, Any],
    project_id: str | None,
    *,
    continuation_field: str,
    scope_note: str,
    freshness_note: str | None = None,
    continuation_arguments: dict[str, object] | None = None,
    continuation_note: str | None = None,
) -> dict[str, Any]:
    if not result.get("ok"):
        return _with_project_selection(result, project_id) if project_id is not None else _bound_output(result)
    enriched = {
        **result,
        "read_guidance": read_guidance(
            result,
            continuation_field=continuation_field,
            scope_note=scope_note,
            freshness_note=freshness_note,
            continuation_arguments=continuation_arguments,
            continuation_note=continuation_note,
        ),
    }
    return _with_project_selection(enriched, project_id) if project_id is not None else _bound_output(enriched)


def _json_size(value: object) -> int:
    return output_json_size(value)
