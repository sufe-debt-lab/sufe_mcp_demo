"""Concurrent upstream bridge for the production-backed SUFE reference facade."""

import asyncio
from contextlib import asynccontextmanager
import json

from mcp import types
from mcp.shared.exceptions import MCPError

from catalog import KINDS, build_result_envelope

DEFAULT_MAX_CONCURRENCY = 2


@asynccontextmanager
async def open_bridge(command):
    process = await asyncio.create_subprocess_exec(
        *command,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        limit=16 * 1024 * 1024,
    )
    write_lock = asyncio.Lock()
    pending = {}
    request_id = 0
    closed_error = None

    def fail_all(exc):
        nonlocal closed_error
        if closed_error is None:
            closed_error = exc
        for future in list(pending.values()):
            if not future.done():
                future.set_exception(exc)
        pending.clear()

    async def reader_loop():
        try:
            while True:
                line = await process.stdout.readline()
                if not line:
                    fail_all(OSError("upstream bridge closed stdout"))
                    return
                response = json.loads(line)
                if not isinstance(response, dict):
                    fail_all(ValueError("invalid bridge response"))
                    return
                req_id = response.get("id")
                future = pending.pop(req_id, None)
                if future is None or future.done():
                    continue
                if "error" in response:
                    error = response["error"]
                    future.set_exception(
                        MCPError(code=error["code"], message=error["message"])
                    )
                elif isinstance(response.get("result"), dict):
                    future.set_result(response["result"])
                else:
                    future.set_exception(ValueError("missing result object"))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if process.returncode is None:
                process.kill()
            fail_all(exc)

    reader_task = asyncio.create_task(reader_loop())

    async def request(method, params=None):
        nonlocal request_id
        if closed_error is not None:
            raise closed_error
        loop = asyncio.get_running_loop()
        future = loop.create_future()
        async with write_lock:
            if closed_error is not None:
                raise closed_error
            request_id += 1
            req_id = request_id
            pending[req_id] = future
            payload = {"id": req_id, "method": method, "params": params or {}}
            try:
                process.stdin.write(
                    (json.dumps(payload, ensure_ascii=False) + "\n").encode()
                )
                await process.stdin.drain()
            except Exception as exc:
                pending.pop(req_id, None)
                if process.returncode is None:
                    process.kill()
                fail_all(exc)
                raise
        try:
            return await asyncio.wait_for(future, timeout=75)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            pending.pop(req_id, None)
            raise

    try:
        yield request
    finally:
        reader_task.cancel()
        try:
            await reader_task
        except asyncio.CancelledError:
            pass
        if not process.stdin.is_closing():
            process.stdin.close()
        try:
            await asyncio.wait_for(process.wait(), 3)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()


class LiveCatalog:
    def __init__(self, request, max_concurrency=DEFAULT_MAX_CONCURRENCY):
        self.request = request
        self.upstream_sem = asyncio.Semaphore(max(1, int(max_concurrency)))

    async def tool_specs(self):
        result = await self.request("tools/list")
        return [tool for tool in result["tools"] if tool["name"] in KINDS]

    async def call(self, cap, arguments):
        try:
            async with self.upstream_sem:
                result = await self.request(
                    "tools/call", {"name": cap.name, "arguments": arguments}
                )
        except asyncio.CancelledError:
            raise
        except MCPError as exc:
            return types.CallToolResult(
                is_error=True, content=[types.TextContent(text=str(exc))]
            )
        except (asyncio.TimeoutError, OSError, ValueError, KeyError):
            return types.CallToolResult(
                is_error=True,
                content=[
                    types.TextContent(text="上游连接中断或响应无效，未取得可用结果。")
                ],
            )

        if result.get("isError"):
            text = "\n".join(
                block["text"]
                for block in result.get("content", [])
                if block.get("type") == "text" and isinstance(block.get("text"), str)
            )
            return types.CallToolResult(
                is_error=True,
                content=[types.TextContent(text=text or "上游查询失败。")],
            )

        page = result.get("structuredContent")
        if page is None:
            for block in result.get("content", []):
                if block.get("type") == "text":
                    try:
                        page = json.loads(block["text"])
                    except (ValueError, TypeError):
                        continue
                    if isinstance(page, dict) and "items" in page:
                        break
        if (
            not isinstance(page, dict)
            or not isinstance(page.get("items"), list)
            or any(not isinstance(row, dict) for row in page["items"])
            or any(
                not isinstance(page.get(key), int) or isinstance(page.get(key), bool)
                for key in ("page", "size", "total")
            )
        ):
            return types.CallToolResult(
                is_error=True,
                content=[types.TextContent(text="上游查询未返回预期的分页结构。")],
            )

        enriched = build_result_envelope(cap, arguments, page)
        return types.CallToolResult(
            structured_content=enriched,
            content=[types.TextContent(text=json.dumps(enriched, ensure_ascii=False))],
        )
