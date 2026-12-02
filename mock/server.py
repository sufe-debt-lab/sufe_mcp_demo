# /// script
# requires-python = ">=3.10"
# dependencies = ["mcp==2.3.0", "jsonschema>=4.20,<5"]
# ///
"""Run with uv run --script mock/server.py [--live]."""

import argparse
import asyncio
import json
from pathlib import Path
import sys

from jsonschema import Draft202012Validator
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server
from mcp.shared.exceptions import MCPError

from catalog import (
    build_output_schema,
    parse_capabilities,
    validate_datetime_range,
)
from live import LiveCatalog, open_bridge
from metadata import READER_GUIDE_RESOURCE, READER_GUIDE_URI, instructions, reader_guide
from offline import load_fixtures, search


async def make_server(live=None):
    online = live is not None
    if online:
        specs = await live.tool_specs()
        records = None
    else:
        specs, records = load_fixtures()

    # TODO(prod): 本地参考实现是单用户 stdio 进程，因此在启动时一次性计算能力与文案；
    # 生产为多租户 Streamable HTTP 服务，须按当前会话的 OAuth scope 动态生成 tools/instructions/guide，
    # 避免不同权限账号串用目录，同时移除本地 offline/mock 分支并沿用正式服务标识（intelligence-center）。
    caps = parse_capabilities(specs)
    cap_by_name = {c.name: c for c in caps}
    service_instructions = instructions(caps, online)
    guide_text = reader_guide(caps, online)
    output_schema = build_output_schema()

    tools = [
        types.Tool(
            name=c.name,
            title=f"检索{c.label}" + ("" if online else "（模拟）"),
            description=c.description,
            input_schema=c.input_schema,
            output_schema=output_schema,
            annotations=types.ToolAnnotations(
                read_only_hint=True,
                destructive_hint=False,
                idempotent_hint=True,
                open_world_hint=False,
            ),
        )
        for c in caps
    ]
    validators = {t.name: Draft202012Validator(t.input_schema) for t in tools}

    async def list_tools(ctx, params):
        return types.ListToolsResult(tools=tools)

    async def call_tool(ctx, params):
        cap = cap_by_name.get(params.name)
        if cap is None:
            raise MCPError(
                code=types.INVALID_PARAMS,
                message=f"当前连接无可用工具 {params.name}。请按 tools/list 选择。",
            )
        arguments = params.arguments or {}
        validator = validators[cap.name]
        issue = next(validator.iter_errors(arguments), None)
        if issue:
            location = ".".join(map(str, issue.path)) or "arguments"
            fields = "、".join(validator.schema.get("properties", {}))
            extra = ""
            if not cap.supports_keyword and "keyword" in arguments:
                scope = "、".join(cap.filter_labels) or "发表时间、地区或已知来源"
                extra = f"注意：{cap.name} 暂不支持 keyword，请改用{scope}筛选。"
            message = f"{cap.name} 的参数 {location} 无效：{issue.message}。允许的参数：{fields}。{extra}"
            return types.CallToolResult(
                is_error=True, content=[types.TextContent(text=message)]
            )
        date_error = validate_datetime_range(arguments)
        if date_error:
            return types.CallToolResult(
                is_error=True, content=[types.TextContent(text=date_error)]
            )
        try:
            if online:
                return await live.call(cap, arguments)
            page = search(cap, arguments, records)
            return types.CallToolResult(
                structured_content=page,
                content=[types.TextContent(text=json.dumps(page, ensure_ascii=False))],
            )
        except ValueError as exc:
            return types.CallToolResult(
                is_error=True, content=[types.TextContent(text=str(exc))]
            )

    async def list_resources(ctx, params):
        return types.ListResourcesResult(
            resources=[types.Resource(**READER_GUIDE_RESOURCE)]
        )

    async def list_resource_templates(ctx, params):
        return types.ListResourceTemplatesResult(resource_templates=[])

    async def read_resource(ctx, params):
        if params.uri != READER_GUIDE_URI:
            raise MCPError(code=-32002, message="此资源不可用。请按 resources/list 选择。")
        return types.ReadResourceResult(
            contents=[
                types.TextResourceContents(
                    uri=params.uri,
                    mime_type=READER_GUIDE_RESOURCE["mime_type"],
                    text=guide_text,
                )
            ]
        )

    return Server(
        "sufe-intelligence-live" if online else "sufe-intelligence-mock",
        version="2.2.0",
        instructions=service_instructions,
        on_list_tools=list_tools,
        on_call_tool=call_tool,
        on_list_resources=list_resources,
        on_list_resource_templates=list_resource_templates,
        on_read_resource=read_resource,
    )


async def run_stdio(bridge_command=None):
    async def serve(live=None):
        server = await make_server(live)
        async with stdio_server() as (reader, writer):
            await server.run(reader, writer, server.create_initialization_options())

    if bridge_command is None:
        await serve()
    else:
        async with open_bridge(bridge_command) as request:
            await serve(LiveCatalog(request))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live", action="store_true", help="通过本机 DSH 授权读取生产结果"
    )
    options = parser.parse_args()
    command = (
        ["node", str(Path(__file__).resolve().with_name("dsh_upstream.mjs"))]
        if options.live
        else None
    )
    try:
        asyncio.run(run_stdio(command))
    except (MCPError, OSError, ValueError, KeyError, asyncio.TimeoutError) as exc:
        reason = str(exc) if isinstance(exc, MCPError) else type(exc).__name__
        sys.exit(f"情报中心服务启动或连接失败：{reason}")
