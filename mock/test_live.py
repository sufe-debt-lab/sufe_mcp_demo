"""Black-box tests for the live reference facade using a local upstream double."""

import asyncio
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from test_protocol import DAY, READER_GUIDE, StdioCase


def upstream(log_path):
    snapshot = json.loads(
        (HERE.parent / "docs/evidence/sufe-tools-list-input-schema.json").read_text()
    )
    # Account can read news and papers; upstream also advertises an unrelated tool.
    tools = [t for t in snapshot if t["name"] != "search_thinktanks"]
    news_schema = next(t["inputSchema"] for t in tools if t["name"] == "search_news")
    news_schema["properties"]["size"]["description"] = "Changed by the test upstream"
    tools.append(
        {"name": "unrelated_tool", "description": "unrelated", "inputSchema": {"type": "object"}}
    )
    state_lock = threading.Lock()
    write_lock = threading.Lock()
    inflight = 0
    peak_inflight = 0
    threads = []

    def send_reply(reply):
        with write_lock:
            print(json.dumps(reply, ensure_ascii=False), flush=True)

    def handle_concurrent(request):
        nonlocal inflight, peak_inflight
        with state_lock:
            inflight += 1
            if inflight > peak_inflight:
                peak_inflight = inflight
        time.sleep(0.15)
        with state_lock:
            observed_peak = peak_inflight
            inflight -= 1
        page = {
            "items": [
                {
                    "id": request["id"],
                    "source": "并发替身",
                    "journal": "并发替身",
                    "country": "中国",
                    "publishTime": "2026-11-28T12:00:00",
                    "title": f"peak={observed_peak}",
                    "abstract": "并发上限验证记录",
                    "doi": None,
                    "url": f"https://example.org/conc/{request['id']}",
                }
            ],
            "page": 1,
            "size": 1,
            "total": observed_peak,
        }
        send_reply(
            {
                "id": request["id"],
                "result": {
                    "structuredContent": page,
                    "content": [{"type": "text", "text": json.dumps(page, ensure_ascii=False)}],
                },
            }
        )

    for line in sys.stdin:
        request = json.loads(line)
        with open(log_path, "a", encoding="utf-8") as log:
            log.write(json.dumps(request, ensure_ascii=False) + "\n")
        reply = {"id": request["id"]}
        if request["method"] == "tools/list":
            result = {"tools": tools}
        else:
            name, args = request["params"]["name"], request["params"]["arguments"]
            if args.get("keyword") == "并发上限验证":
                t = threading.Thread(target=handle_concurrent, args=(request,))
                t.start()
                threads.append(t)
                continue
            if args.get("page") == 2:
                result = {
                    "isError": True,
                    "content": [{"type": "text", "text": "quota exhausted for this minute"}],
                }
            elif args.get("page") in (3, 4):
                code, message = {
                    3: (-32602, "invalid query"),
                    4: (-32001, "authorization lost"),
                }[args["page"]]
                reply["error"] = {"code": code, "message": message}
                send_reply(reply)
                continue
            elif args.get("keyword") == "人口流动":
                items = [
                    {
                        "id": 36608,
                        "source": "财贸经济",
                        "journal": "财贸经济",
                        "country": "中国",
                        "publishTime": "2026-08-15T00:00:00",
                        "title": "县域新型城镇化、家庭化迁移与家庭消费",
                        "abstract": "基于2012—2018年流动人口动态监测数据，研究发现家庭化迁移显著提升消费。",
                        "doi": "10.19795/j.cnki.cn11-1166/f.2026.08.010",
                        "url": "https://www.ncpssd.org/Literature/articleinfo?id=CMJJ2026008010",
                    },
                    {
                        "id": 35582,
                        "source": "财贸经济",
                        "journal": "财贸经济",
                        "country": "中国",
                        "publishTime": "2026-08-10T00:00:00",
                        "title": "县域新型城镇化、家庭化迁移与家庭消费",
                        "abstract": "基于2012—2018年流动人口动态监测数据。",
                        "doi": None,
                        "url": "https://cmjj.ajcass.com/Magazine/Show?id=99999",
                    },
                ]
                page = {"items": items, "page": 1, "size": 10, "total": 2}
                result = {
                    "structuredContent": page,
                    "content": [{"type": "text", "text": json.dumps(page, ensure_ascii=False)}],
                }
            elif args.get("keyword") == "政府债务 财政风险":
                page = {"items": [], "page": 1, "size": 10, "total": 0}
                result = {
                    "structuredContent": page,
                    "content": [{"type": "text", "text": json.dumps(page, ensure_ascii=False)}],
                }
            else:
                item = {
                    "id": 42,
                    "source": "同源检索",
                    "country": "中国",
                    "publishTime": "2026-11-28T12:00:00",
                    "title": name,
                    "url": "https://example.org/source/" + name,
                }
                if name == "search_news":
                    item["summary"] = None
                else:
                    # Larger than asyncio's default 64-KiB stream reader limit.
                    item.update(abstract="研究" * 18000, journal="测试期刊", doi=None)
                page = {"items": [item], "page": 1, "size": 1, "total": 17}
                result = {
                    "structuredContent": page,
                    "content": [{"type": "text", "text": json.dumps(page, ensure_ascii=False)}],
                }
        reply["result"] = result
        send_reply(reply)
    for t in threads:
        t.join()


class LiveOverlayTest(StdioCase):
    def server_command(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.log = Path(temp.name) / "requests.jsonl"
        entry = Path(temp.name) / "entry.py"
        metadata = (HERE / "server.py").read_text().split("# ///\n", 2)[0]
        entry.write_text(
            metadata
            + "# ///\n"
            + f"""
import asyncio, sys
sys.path.insert(0, {str(HERE)!r})
from server import run_stdio
asyncio.run(run_stdio(bridge_command=[sys.executable, {str(Path(__file__).resolve())!r}, "--test-upstream", {str(self.log)!r}]))
"""
        )
        return ["uv", "run", "--script", str(entry)]

    async def test_authorized_tools_guide_dedup_and_errors(self):
        directory = (await self.rpc("tools/list"))["tools"]
        self.assertEqual({t["name"] for t in directory}, {"search_news", "search_papers"})
        for tool in directory:
            self.assertTrue(tool["annotations"]["readOnlyHint"])
            self.assertFalse(tool["annotations"]["destructiveHint"])
            self.assertTrue(tool["annotations"]["idempotentHint"])
            self.assertFalse(tool["annotations"]["openWorldHint"])
            self.assertIn("hasMore", tool["outputSchema"]["properties"])

        news = next(t for t in directory if t["name"] == "search_news")
        self.assertEqual(
            news["inputSchema"]["properties"]["size"]["description"],
            "Changed by the test upstream",
        )

        self.assertIn("开放 2 类资料", self.hello["instructions"])
        self.assertNotIn("智库", self.hello["instructions"])
        (guide,) = (await self.rpc("resources/read", {"uri": READER_GUIDE}))["contents"]
        self.assertIn("学术论文", guide["text"])
        self.assertNotIn("智库", guide["text"])
        self.assertNotIn("sourceId", guide["text"])

        for denied in ("search_thinktanks", "unrelated_tool"):
            await self.rpc("tools/call", {"name": denied, "arguments": {}}, error_code=-32602)

        # Forward real calls including >64 KiB payload.
        calls = []
        for tool in ("search_news", "search_papers"):
            args = {**DAY, "page": 1, "size": 1}
            page = await self.search(tool, **args)
            self.assertEqual((page["total"], page["page"], page["size"]), (17, 1, 1))
            self.assertIs(page["hasMore"], True)
            self.assertEqual(page["appliedFilters"]["country"], "中国")
            (item,) = page["items"]
            self.assertEqual(item["url"], "https://example.org/source/" + tool)
            self.assertNotIn("recordUri", item)
            if tool == "search_news":
                self.assertIsNone(item["summary"])
            else:
                self.assertEqual(item["abstract"], "研究" * 18000)
            calls.append({"name": tool, "arguments": args})

        # Dedup & empty page return standard structured fields without injected notes.
        dup = await self.search("search_papers", keyword="人口流动", country="中国", size=10)
        self.assertEqual((dup["total"], len(dup["items"]), dup["duplicatesMerged"]), (2, 1, 1))
        self.assertEqual(dup["items"][0]["id"], 36608)
        self.assertEqual(dup["items"][0]["alternateUrls"], ["https://cmjj.ajcass.com/Magazine/Show?id=99999"])
        calls.append({"name": "search_papers", "arguments": {"keyword": "人口流动", "country": "中国", "size": 10}})

        empty = await self.search("search_papers", keyword="政府债务 财政风险", country="中国")
        self.assertEqual((empty["total"], empty["items"], empty["duplicatesMerged"]), (0, [], 0))
        self.assertIs(empty["hasMore"], False)
        calls.append({"name": "search_papers", "arguments": {"keyword": "政府债务 财政风险", "country": "中国"}})

        # Upstream isError and JSON-RPC error pass through without structuredContent.
        for page_num, expected_snippet in ((2, "quota exhausted"), (3, "invalid query"), (4, "authorization lost")):
            res = await self.rpc("tools/call", {"name": "search_news", "arguments": {"page": page_num}})
            self.assertIs(res["isError"], True)
            self.assertIn(expected_snippet, res["content"][0]["text"])
            self.assertNotIn("structuredContent", res)
            calls.append({"name": "search_news", "arguments": {"page": page_num}})

        sent = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertEqual([r["params"] for r in sent if r["method"] == "tools/call"], calls)

    async def test_upstream_concurrency_exactly_capped_at_two(self):
        ids = []
        for _ in range(4):
            self.request_id += 1
            ids.append(self.request_id)
            await self.send(
                {
                    "id": self.request_id,
                    "method": "tools/call",
                    "params": {
                        "name": "search_papers",
                        "arguments": {"keyword": "并发上限验证", "country": "中国", "size": 1},
                    },
                }
            )
        peaks = []
        seen_ids = set()
        for _ in range(4):
            line = await asyncio.wait_for(self.server.stdout.readline(), timeout=30)
            resp = json.loads(line)
            self.assertNotIn("error", resp)
            seen_ids.add(resp["id"])
            peaks.append(resp["result"]["structuredContent"]["total"])
        self.assertEqual(seen_ids, set(ids))
        # Proves requests actually ran concurrently (peak > 1) AND stayed capped at 2.
        self.assertEqual(max(peaks), 2)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--test-upstream"]:
        upstream(sys.argv[2])
    else:
        unittest.main()
