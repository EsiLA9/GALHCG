from __future__ import annotations

import asyncio
import json

from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server
from mcp.types import CallToolResult, ListToolsResult, TextContent, Tool, ToolAnnotations

from .projects import Projects
from .protocol import TOOLS, invoke


async def run_stdio(projects: Projects) -> None:
    tools = [
        Tool(name=name, description=description, input_schema=model.model_json_schema(),
             annotations=ToolAnnotations(read_only_hint=name != "graph_edit"))
        for name, (model, description, _) in TOOLS.items()
    ]

    async def list_tools(_context, _params):
        return ListToolsResult(tools=tools)

    async def call_tool(_context, params):
        result = await asyncio.to_thread(invoke, projects, params.name, params.arguments or {})
        if result["ok"] and "text" in result:
            return CallToolResult(content=[TextContent(text=result["text"])])
        return CallToolResult(
            content=[TextContent(text=json.dumps(result, ensure_ascii=False))],
            structured_content=result, is_error=not result["ok"],
        )

    server = Server(
        "GALHCG Unified CodeGraph",
        instructions="Identify the project by workspace, then use its returned project_id. "
                     "Inspect by formal name and read current source only when needed. "
                     "Use work_monitor to read the project's live Initiative and Task files.",
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )
    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())
