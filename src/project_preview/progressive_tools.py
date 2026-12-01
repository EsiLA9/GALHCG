"""Typed public registration for the static progressive MCP profile."""
from __future__ import annotations

import json
from typing import Annotated, Any, Literal

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from project_preview.server import (
    _EvidenceInput, _MapEdgeInput, _MapNodeInput, _MigrationMoveInput,
    _NodeIdInput, _ProjectIdInput,
)
from project_preview.semantic_map import MAX_NODE_SUMMARY_CHARS, MAX_ALIASES

Relation = Literal['contains', 'depends_on', 'related_to', 'maps_to', 'proposes_for']
Lifecycle = Literal['unspecified', 'proposed', 'implemented', 'historical']
NodeType = Literal['Project', 'Module', 'Concept', 'File']
PathInput = Annotated[str, Field(max_length=4096)]
Cursor = Annotated[str, Field(max_length=8192)]
Patterns = Annotated[list[Annotated[str, Field(min_length=1, max_length=256)]], Field(max_length=32)]
# One literal term, or a union list of at most 8 terms searched and merged server-side.
QueryInput = (
    Annotated[str, Field(min_length=1, max_length=512)]
    | Annotated[list[Annotated[str, Field(min_length=1, max_length=512)]], Field(min_length=1, max_length=8)]
)


class ClosedInput(BaseModel):
    model_config = ConfigDict(extra='forbid')


class ReadRequest(ClosedInput):
    path: Annotated[str, Field(min_length=1, max_length=4096)]
    start_line: Annotated[int, Field(ge=1)] = 1
    line_count: Annotated[int, Field(ge=1, le=500)] = 80


class NodePatch(ClosedInput):
    name: Annotated[str, Field(min_length=1, max_length=120)] | None = None
    summary: Annotated[str, Field(max_length=MAX_NODE_SUMMARY_CHARS)] | None = None
    aliases: Annotated[list[Annotated[str, Field(min_length=1, max_length=120)]], Field(max_length=MAX_ALIASES)] | None = None
    state: Literal['tentative', 'confirmed'] | None = None
    lifecycle: Lifecycle | None = None
    evidence: Annotated[list[_EvidenceInput], Field(max_length=32)] | None = None


class EdgePatch(ClosedInput):
    roles: Annotated[list[Literal['implementation', 'documentation', 'test', 'unspecified']], Field(min_length=1, max_length=4)] | None = None
    evidence: Annotated[list[_EvidenceInput], Field(max_length=32)] | None = None


class CreateNode(ClosedInput):
    op: Literal['create_node']
    node: _MapNodeInput


class PatchNode(ClosedInput):
    op: Literal['patch_node']
    id: _NodeIdInput
    fields: NodePatch


class DeleteNode(ClosedInput):
    op: Literal['delete_node']
    id: _NodeIdInput


class EdgeIdentity(ClosedInput):
    source_id: _NodeIdInput
    relation: Relation
    target_id: _NodeIdInput


class CreateEdge(ClosedInput):
    op: Literal['create_edge']
    edge: _MapEdgeInput


class PatchEdge(EdgeIdentity):
    op: Literal['patch_edge']
    fields: EdgePatch


class DeleteEdge(EdgeIdentity):
    op: Literal['delete_edge']


Change = Annotated[CreateNode | PatchNode | DeleteNode | CreateEdge | PatchEdge | DeleteEdge, Field(discriminator='op')]


class HealthOptions(ClosedInput):
    """Known query fields; the selected check rejects inapplicable fields."""
    path: PathInput | None = None
    scope_name: Annotated[str, Field(min_length=1, max_length=64)] | None = None
    concept_id: _NodeIdInput | None = None
    target_path: PathInput | None = None
    selection: Literal['all', 'unmapped', 'unassociated'] | None = None
    roles: list[Literal['implementation', 'documentation', 'test', 'unspecified']] | None = None
    include: Patterns | None = None
    exclude: Patterns | None = None
    limit: Annotated[int, Field(ge=1, le=50)] | None = None
    owner_limit: Annotated[int, Field(ge=1, le=20)] | None = None
    evidence_limit: Annotated[int, Field(ge=1, le=20)] | None = None
    offset: Annotated[int, Field(ge=0)] | None = None
    owner_offset: Annotated[int, Field(ge=0)] | None = None
    owner_cursor: Cursor | None = None
    cursor: Cursor | None = None
    evidence_cursor: Cursor | None = None
    include_unchanged: bool | None = None


def _json_result(result: dict[str, Any], *, is_error: bool = False) -> CallToolResult:
    # One text block also works for clients that only read MCP content.
    payload = json.dumps(result, ensure_ascii=False, separators=(',', ':'))
    return CallToolResult(content=[TextContent(type='text', text=payload)], is_error=is_error)


class SimpleMCPServer(MCPServer):
    async def call_tool(self, name, arguments, context=None):
        try:
            return await super().call_tool(name, arguments, context)
        except ToolError as exc:
            validation = exc.__cause__
            if not name.startswith('graph_') or not isinstance(validation, ValidationError):
                raise
            errors = validation.errors(include_input=False, include_context=False, include_url=False)
            return _json_result({
                'ok': False, 'error': 'invalid_input', 'request_executed': False,
                'errors': [{'field': '.'.join(map(str, error['loc'])), 'message': error['msg']}
                           for error in errors[:5]],
                'errors_complete': len(errors) <= 5,
            }, is_error=True)


def register_progressive_tools(server, index, select_project, sync_runtime_projects, *, enable_admin=False):
    from project_preview.progressive_read import ProgressiveRead
    from project_preview.progressive_edit import ProgressiveEdit
    from project_preview.progressive_health import ProgressiveHealth

    names = {'graph_project', 'graph_search', 'graph_inspect', 'graph_read', 'graph_edit', 'graph_health', 'graph_help'}
    if enable_admin:
        names.update({'initialize_project', 'refresh', 'verify_freshness'})
    read = ProgressiveRead(index, registered_tools=names)
    edit = ProgressiveEdit(index)
    health = ProgressiveHealth(index)

    def selected(project_id):
        result = select_project(project_id)
        return result if isinstance(result, dict) else None

    def present(result) -> CallToolResult:
        """Keep facts, scope boundaries, and the fields needed for the next call."""
        optional = {'work', 'budget', 'elapsed_ms', 'parameter_feedback', 'parameter_sources',
                    'default_sources', 'read_guidance', 'freshness_guidance',
                    'migration_guidance', 'batch_guidance'}
        result = {key: value for key, value in result.items() if key not in optional}
        if result.get('ok') and 'module_page' in result:
            result.pop('effective_scope', None)
            for key in ('metadata_diagnostic', 'glossary'):
                if result.get(key) is None:
                    result.pop(key, None)
            for key in ('module_page', 'scope_page', 'semantic_catalog'):
                page = result.get(key)
                if isinstance(page, dict) and 'continuation' in page:
                    result[key] = {field: value for field, value in page.items()
                                   if field not in {'continue_with', 'continuation_arguments'}}
        if result.get('ok') and 'scope_result' in result:
            scope = result.get('effective_scope') or {}
            result['scope_result'] = {key: value for key, value in result['scope_result'].items()
                                      if key not in result or result[key] != value}
            for field in ('effective_query', 'scope_note', 'selection', 'mode'):
                result.pop(field, None)
            result['effective_scope'] = {
                key: value for key, value in scope.items()
                if key in {'query', 'scope_name', 'node_types', 'lifecycles', 'case_sensitive',
                           'directory', 'file_path', 'include', 'exclude'}
                and value is not None and (key not in result or result[key] != value)
            }
            if result.get('target') == 'graph' and result.get('next_offset') is None and not scope.get('offset'):
                for field in ('metadata_hash', 'revision', 'snapshot'):
                    result.pop(field, None)
        if result.get('ok') and result.get('kind') in {'file', 'batch'}:
            result.pop('effective_scope', None)
            result['source'] = {key: value for key, value in result['source'].items()
                                if key not in {'index_status', 'version_token_status'}}
        if result.get('ok') and result.get('view') == 'evidence':
            result.pop('freshness_check', None)
            if result.get('evidence_page') == result.get('edge_evidence_page'):
                result.pop('evidence_page', None)
            result['completeness'] = {
                key: value for key, value in result['completeness'].items()
                if value != result.get(f'{key}_page')
            }
            if not result['completeness']:
                del result['completeness']
        if result.get('view') == 'card' and isinstance(result.get('selection'), dict):
            result['selection'] = {key: value for key, value in result['selection'].items()
                                   if key not in {'ordering', 'remaining_access'}}
        # These declared edge fields are prose explanations, not graph facts.
        # Keep actual relation/direction/endpoints/roles and independent pages.
        for field in ('edges', 'key_neighbors', 'shortest_path'):
            if isinstance(result.get(field), list):
                result[field] = [{key: value for key, value in item.items() if key != 'relation_semantics'}
                                 if isinstance(item, dict) else item for item in result[field]]
        structure = result.get('owning_structure')
        if isinstance(structure, dict) and isinstance(structure.get('parents'), list):
            result['owning_structure'] = {**structure, 'parents': [
                {key: value for key, value in item.items() if key != 'relation_semantics'}
                for item in structure['parents']]}
        if isinstance(result.get('relation_groups'), list):
            result['relation_groups'] = [item for item in result['relation_groups'] if item.get('total')]
            result['relation_group_display'] = 'nonempty_direct_groups'
        reply = _json_result(result)
        size = len(reply.content[0].text.encode('utf-8'))
        if size <= 48_000:
            return reply
        return _json_result({'ok': False, 'project_id': result.get('project_id'), 'error': 'output_budget',
                'message': '必要结果和导航超过输出预算；请缩小范围或页大小重新查询。',
                'effective_scope': result.get('effective_scope', result.get('scope')),
                'complete': False, 'truncated': True, 'stop_reason': 'output_budget',
                'errors_complete': False, 'output_byte_limit': 48_000,
                'request_executed': True, 'read_only': True})

    @server.tool()
    def graph_project(
        workspace_path: Annotated[str, Field(min_length=1, max_length=4096)] | None = None,
        project_id: _ProjectIdInput | None = None,
        expand: bool = False,
        scope_offset: Annotated[int, Field(ge=0)] = 0,
        scope_limit: Annotated[int, Field(ge=1, le=32)] = 8,
        module_offset: Annotated[int, Field(ge=0)] = 0,
        module_limit: Annotated[int, Field(ge=1, le=32)] = 8,
        catalog_offset: Annotated[int, Field(ge=0)] = 0,
        catalog_limit: Annotated[int, Field(ge=1, le=32)] = 8,
    ) -> CallToolResult:
        """认识项目：路径与 ID 二选一，核对身份、简介和直接模块；expand 显式展开。"""
        if (workspace_path is None) == (project_id is None):
            return _json_result({'ok': False, 'error': 'invalid_input', 'message': 'workspace_path 与 project_id 必须二选一。', 'request_executed': False})
        if project_id is not None:
            error = selected(project_id)
            if error:
                return _json_result(error)
        else:
            diagnostics = sync_runtime_projects()
            if diagnostics.get('ok') is not True:
                return _json_result(diagnostics)
        return present(read.project(workspace_path=workspace_path, project_id=project_id, expand=expand,
                            scope_offset=scope_offset, scope_limit=scope_limit,
                            module_offset=module_offset, module_limit=module_limit,
                            catalog_offset=catalog_offset, catalog_limit=catalog_limit))

    @server.tool()
    def graph_search(
        project_id: _ProjectIdInput,
        query: QueryInput,
        target: Literal['graph', 'path', 'source', 'terms'] = 'graph',
        limit: Annotated[int, Field(ge=1, le=100)] | None = None,
        offset: Annotated[int, Field(ge=0)] = 0,
        directory: PathInput = '',
        include: Patterns | None = None,
        exclude: Patterns | None = None,
        case_sensitive: bool | None = None,
        node_types: list[NodeType] | None = None,
        lifecycles: list[Lifecycle] | None = None,
        context_lines: Annotated[int, Field(ge=0, le=5)] = 0,
        scope_name: Annotated[str, Field(min_length=1, max_length=64)] | None = None,
    ) -> CallToolResult:
        """找实体：query 为字符串或最多 8 个词组的列表，服务端按并集去重排序并以 matched_queries 标注命中来源；显式选择 path、source 或 terms；terms 查术语、节点 Alias 和易混淆项，只返回候选。"""
        error = selected(project_id)
        if error:
            return _json_result(error)
        return present(read.search(project_id, query, target=target, limit=limit, offset=offset,
                           directory=directory, include=include, exclude=exclude,
                           case_sensitive=case_sensitive, node_types=node_types, lifecycles=lifecycles,
                           context_lines=context_lines, scope_name=scope_name))

    @server.tool()
    def graph_inspect(
        project_id: _ProjectIdInput,
        node_id: _NodeIdInput,
        view: Literal['card', 'structure', 'dependencies', 'files', 'relations', 'traverse', 'evidence'] = 'card',
        relations: list[Relation] | None = None,
        direction: Literal['outgoing', 'incoming', 'both'] | None = None,
        max_depth: Annotated[int, Field(ge=0, le=8)] | None = None,
        node_limit: Annotated[int, Field(ge=1, le=50)] | None = None,
        edge_limit: Annotated[int, Field(ge=1, le=100)] | None = None,
        cursor: Cursor | None = None,
        evidence_offset: Annotated[int, Field(ge=0)] = 0,
        evidence_limit: Annotated[int, Field(ge=1, le=20)] = 10,
        edge_id: Annotated[str, Field(min_length=1, max_length=160)] | None = None,
        evidence_owner: Literal['node', 'edge'] = 'node',
        limit: Annotated[int, Field(ge=1, le=20)] = 8,
    ) -> CallToolResult:
        """看节点：默认卡片与可解释邻居选集；关系、文件、Evidence 和多跳按视图展开。"""
        error = selected(project_id)
        if error:
            return _json_result(error)
        return present(read.inspect(project_id, node_id, view=view, relations=relations, direction=direction,
                            max_depth=max_depth, node_limit=node_limit, edge_limit=edge_limit, cursor=cursor,
                            evidence_offset=evidence_offset, evidence_limit=evidence_limit,
                            edge_id=edge_id, evidence_owner=evidence_owner, limit=limit))

    @server.tool()
    def graph_read(
        project_id: _ProjectIdInput,
        path: PathInput | None = None,
        kind: Literal['file', 'directory', 'batch'] = 'file',
        requests: Annotated[list[ReadRequest], Field(min_length=1, max_length=128)] | None = None,
        offset: Annotated[int, Field(ge=0)] = 0,
        directory: PathInput = '',
        start_line: Annotated[int, Field(ge=1)] = 1,
        line_count: Annotated[int, Field(ge=1, le=500)] = 80,
        limit: Annotated[int, Field(ge=1, le=500)] = 100,
        include_directories: bool = False,
    ) -> CallToolResult:
        """读磁盘：有界源码、行号和版本令牌；显式目录/批读，索引状态独立，不刷新。"""
        error = selected(project_id)
        if error:
            return _json_result(error)
        items = [item.model_dump(exclude_unset=True) for item in requests] if requests is not None else None
        return present(read.read(project_id, path=path, kind=kind, requests=items, offset=offset,
                         directory=directory, start_line=start_line, line_count=line_count,
                         limit=limit, include_directories=include_directories))

    @server.tool()
    def graph_edit(
        project_id: _ProjectIdInput,
        changes: Annotated[list[Change], Field(min_length=1, max_length=32)],
        phase: Literal['plan', 'apply'] = 'plan',
        expected_revision: Annotated[int, Field(ge=0)] | None = None,
    ) -> CallToolResult:
        """改语义图：默认差异预览；apply 重传变更及预览修订，事务内复验后原子提交。"""
        error = selected(project_id)
        if error:
            return _json_result(error)
        return _json_result(edit.edit(project_id, [item.model_dump(exclude_unset=True) for item in changes],
                          phase=phase, expected_revision=expected_revision))

    @server.tool()
    def graph_health(
        project_id: _ProjectIdInput,
        check: Literal['summary', 'changed', 'quality', 'density', 'inventory', 'migration', 'disk', 'refresh_history'] = 'summary',
        directory: PathInput | None = None,
        node_id: _NodeIdInput | None = None,
        moves: Annotated[list[_MigrationMoveInput], Field(min_length=1, max_length=16)] | None = None,
        options: HealthOptions | None = None,
    ) -> CallToolResult:
        """局部只读诊断：默认保存状态；显式 changed/disk 才检查磁盘，不刷新或自动修复。"""
        error = selected(project_id)
        if error:
            return _json_result(error)
        return present(health.health(project_id, check=check, directory=directory, node_id=node_id,
                             moves=[item.model_dump(exclude_unset=True) for item in moves] if moves is not None else None,
                             **(options.model_dump(exclude_unset=True) if options is not None else {})))

    @server.tool()
    async def graph_help(
        topic: Literal['start', 'search', 'inspect', 'read', 'edit', 'health', 'admin', 'errors'] = 'start',
        detail: Literal['brief', 'examples', 'schema'] = 'brief',
    ) -> CallToolResult:
        """按主题查看真实注册能力、字段与示例；不解锁工具，不是其他操作的前提。"""
        tools = await server.list_tools()
        chosen = {'start': ['graph_project', 'graph_search', 'graph_inspect', 'graph_read'],
                  'admin': ['initialize_project', 'refresh', 'verify_freshness'],
                  'errors': []}.get(topic, ['graph_' + topic])
        actual = [tool for tool in tools if tool.name in chosen]
        result = {'ok': True, 'topic': topic, 'registered': [tool.name for tool in tools],
                  'tools': [{'name': tool.name, 'description': tool.description} for tool in actual],
                  'workflow': 'project → search → inspect → read；next 是动作建议，分页字段继续原查询。',
                  'read_only': True}
        if topic == 'errors':
            result['errors'] = {'unknown_project': '重新按绝对工作目录核对项目身份。',
                                'invalid_cursor': '查询条件或修订变化，重新开始该查询。',
                                'scoped_miss': '只表示声明域和范围内未命中，其他域尚未查询。',
                                'map_revision_conflict': '重新读取、审查差异并预览；不要盲目重试提交。'}
        if detail == 'schema':
            result['tools'] = [{'name': tool.name, 'input_schema': tool.input_schema} for tool in actual]
        if detail == 'examples':
            # Deliberately schematic examples are never returned as executable next.
            examples = {
                'graph_project': {'project_id': 'example-project'},
                'graph_search': {'project_id': 'example-project', 'query': 'authentication'},
                'graph_inspect': {'project_id': 'example-project', 'node_id': 'concept:authentication', 'view': 'dependencies'},
                'graph_read': {'project_id': 'example-project', 'path': 'src/auth.py', 'line_count': 40},
                'graph_edit': {'project_id': 'example-project', 'changes': [{'op': 'patch_node', 'id': 'concept:authentication', 'fields': {'aliases': ['sign in']}}]},
                'graph_health': {'project_id': 'example-project', 'check': 'density', 'node_id': 'concept:authentication'},
                'initialize_project': {'workspace_path': 'C:/workspace/example', 'name': 'Example', 'dry_run': True},
                'refresh': {'project_id': 'example-project', 'directory': 'src'},
                'verify_freshness': {'project_id': 'example-project', 'owner_type': 'node', 'owner_id': 'concept:authentication'},
            }
            result['examples'] = [{'tool': tool.name, 'arguments': examples[tool.name],
                                   'illustrative_only': True,
                                   'note': '示例值不是可执行 next；项目、实体及路径须取自本次真实结果。'} for tool in actual]
        if topic == 'admin' and not enable_admin:
            result['message'] = '当前未注册管理工具；重连时显式设置 --enable-admin，帮助调用不会启用它们。'
        return present(result)
