"""Black-box MCP tests and pure unit tests for SUFE MCP v2.2 reference server."""

import asyncio
import itertools
import json
from pathlib import Path
import subprocess
import sys
import unittest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import catalog as sufe_catalog
import metadata as sufe_metadata

PROTOCOL = "2025-11-25"
DAY = {
    "country": "中国",
    "publishStart": "2026-11-28T00:00:00",
    "publishEnd": "2026-11-28T23:59:59",
}
READER_GUIDE = "sufe://catalog/reader-guide"


class StdioCase(unittest.IsolatedAsyncioTestCase):
    def server_command(self):
        return ["uv", "run", "--script", str(HERE / "server.py")]

    async def asyncSetUp(self):
        self.server = await asyncio.create_subprocess_exec(
            *self.server_command(),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            limit=4 * 1024 * 1024,
        )
        self.addAsyncCleanup(self.stop_server)
        self.request_id = 0
        self.hello = await self.rpc(
            "initialize",
            {
                "protocolVersion": PROTOCOL,
                "capabilities": {},
                "clientInfo": {"name": "sufe-mock-black-box", "version": "2.2"},
            },
        )
        self.assertEqual(self.hello["protocolVersion"], PROTOCOL)
        await self.send({"method": "notifications/initialized"})

    async def stop_server(self):
        self.server.stdin.close()
        try:
            await asyncio.wait_for(self.server.wait(), timeout=5)
        except asyncio.TimeoutError:
            self.server.kill()
            await self.server.wait()
            self.fail("MCP server did not exit after stdin closed")

    async def send(self, message):
        line = json.dumps({"jsonrpc": "2.0", **message}, ensure_ascii=False)
        self.server.stdin.write((line + "\n").encode())
        await self.server.stdin.drain()

    async def rpc(self, method, params=None, *, error_code=None):
        self.request_id += 1
        await self.send({"id": self.request_id, "method": method, "params": params or {}})
        line = await asyncio.wait_for(self.server.stdout.readline(), timeout=60)
        self.assertTrue(line, f"Server closed stdout during {method}. See stderr above.")
        response = json.loads(line)
        self.assertEqual(response["jsonrpc"], "2.0")
        self.assertEqual(response["id"], self.request_id)
        if error_code is not None:
            self.assertNotIn("result", response)
            self.assertEqual(response["error"]["code"], error_code)
            self.assertTrue(response["error"]["message"].strip())
            return
        self.assertNotIn("error", response, f"{method}: {response.get('error')}")
        return response["result"]

    async def search(self, name, **arguments):
        result = await self.rpc("tools/call", {"name": name, "arguments": arguments})
        self.assertFalse(result.get("isError"), result["content"])
        page = result["structuredContent"]
        self.assertEqual(json.loads(result["content"][0]["text"]), page)
        self.assertEqual(
            set(page.keys()),
            {"appliedFilters", "total", "page", "size", "hasMore", "duplicatesMerged", "items"},
        )
        for item in page["items"]:
            self.assertNotIn("kind", item)
        return page


class ProtocolTest(StdioCase):
    async def test_handshake_tools_and_reader_guide(self):
        self.assertEqual(self.hello["serverInfo"]["version"], "2.2.0")
        self.assertTrue({"tools", "resources"} <= self.hello["capabilities"].keys())
        self.assertNotIn("prompts", self.hello["capabilities"])

        directory = (await self.rpc("resources/list"))["resources"]
        self.assertEqual([r["uri"] for r in directory], [READER_GUIDE])
        templates = (await self.rpc("resources/templates/list"))["resourceTemplates"]
        self.assertEqual(templates, [])
        guide_entry = directory[0]
        self.assertEqual(guide_entry["name"], "资料使用指南")
        self.assertEqual(guide_entry["mimeType"], "text/plain")
        self.assertIn("筛选边界", guide_entry["description"])
        (content,) = (await self.rpc("resources/read", {"uri": READER_GUIDE}))["contents"]
        self.assertEqual(content["mimeType"], "text/plain")
        self.assertIn("【开放资料与筛选范围】", content["text"])
        self.assertIn("【各资料库字段与数据边界】", content["text"])
        self.assertIn("【未接入模块与检索说明】", content["text"])
        self.assertNotEqual(content["text"].strip(), self.hello["instructions"].splitlines()[0].strip())

        for text in (content["text"], self.hello["instructions"]):
            for label in ("学术论文", "国际财经新闻", "智库与评级报告", "已知来源", "模拟"):
                self.assertIn(label, text)
            for forbidden in (
                "search_", "publishStart", "publishEnd", "size=", "sourceId",
                "inputSchema", "keyword", "sufe://", "债务研究", "晨会剪报", "复查笔记",
            ):
                self.assertNotIn(forbidden, text)

        await self.rpc("resources/read", {"uri": "sufe://catalog/unknown"}, error_code=-32002)

        snapshot = json.loads((HERE.parent / "docs/evidence/sufe-tools-list-input-schema.json").read_text())
        expected_schemas = {t["name"]: t["inputSchema"] for t in snapshot}
        tools = (await self.rpc("tools/list"))["tools"]
        self.assertEqual({t["name"] for t in tools}, set(expected_schemas))
        for tool in tools:
            self.assertIn("《资料使用指南》", tool["description"])
            self.assertIn("单页去重", tool["description"])
            raw_props = expected_schemas[tool["name"]]["properties"]
            enriched_props = tool["inputSchema"]["properties"]
            self.assertEqual(set(enriched_props), set(raw_props))
            self.assertFalse(tool["inputSchema"]["additionalProperties"])
            self.assertTrue(tool["annotations"]["readOnlyHint"])
            self.assertFalse(tool["annotations"]["destructiveHint"])
            self.assertTrue(tool["annotations"]["idempotentHint"])
            self.assertFalse(tool["annotations"]["openWorldHint"])
            self.assertIn("hasMore", tool["outputSchema"]["properties"])
            for out_field in ("total", "duplicatesMerged", "hasMore", "items"):
                self.assertTrue(tool["outputSchema"]["properties"][out_field].get("description"))
            self.assertNotIn("notes", tool["outputSchema"]["properties"])
            self.assertNotIn("provenance", tool["outputSchema"]["properties"])
            for key, raw_spec in raw_props.items():
                for constraint in ("type", "minimum", "maximum", "maxLength"):
                    if constraint in raw_spec:
                        self.assertEqual(enriched_props[key][constraint], raw_spec[constraint])
                self.assertTrue(enriched_props[key].get("description"))

    async def test_search_dedup_pagination_and_errors(self):
        # 1) Cross-source duplicate papers merged into standard paginated response without prose notes.
        papers = await self.search("search_papers", **DAY, keyword="政府债务", size=10)
        self.assertEqual((papers["total"], len(papers["items"]), papers["duplicatesMerged"]), (2, 1, 1))
        self.assertIs(papers["hasMore"], False)
        self.assertEqual(papers["items"][0]["id"], 21005)

        # 2) Zero-match search returns standard empty page without injected prompt hints.
        empty_multi = await self.search("search_papers", **DAY, keyword="中国政府债务 地方政府债务")
        self.assertEqual((empty_multi["total"], empty_multi["items"], empty_multi["duplicatesMerged"]), (0, [], 0))
        self.assertIs(empty_multi["hasMore"], False)

        # 3) Pagination & hasMore accuracy across pages.
        complete = await self.search("search_news", **DAY, size=20)
        self.assertEqual(complete["total"], 3)
        self.assertIs(complete["hasMore"], False)
        ids = []
        for number in range(1, complete["total"] + 1):
            page = await self.search("search_news", **DAY, page=number, size=1)
            self.assertIs(page["hasMore"], number < complete["total"])
            ids.append(page["items"][0]["id"])
        self.assertEqual(ids, [item["id"] for item in complete["items"]])

        last_paper = await self.search("search_papers", **DAY, keyword="政府债务", page=2, size=1)
        self.assertIs(last_paper["hasMore"], False)

        # 4) SEP-1303 actionable parameter errors.
        for args in (
            {"keyword": "政府债务"},
            {"size": 21},
            {"publishStart": "2026-02-30T08:00:00"},
            {"publishEnd": "2026-11-28"},
            {"publishStart": DAY["publishEnd"], "publishEnd": DAY["publishStart"]},
        ):
            with self.subTest(arguments=args):
                result = await self.rpc("tools/call", {"name": "search_news", "arguments": args})
                self.assertIs(result["isError"], True)
                self.assertNotIn("structuredContent", result)
                text = result["content"][0]["text"]
                self.assertTrue(text.strip())
                if "keyword" in args:
                    self.assertIn("不支持 keyword", text)


class CatalogUnitTest(unittest.TestCase):
    def test_dedup_doi_conflict_ambiguous_key_and_metadata_merge(self):
        # 1) Conflicting DOIs never merge AND mark (title, venue) ambiguous regardless of input order (all 6 permutations).
        conflict_and_ambiguous = [
            {"id": 1, "title": "季度宏观展望", "journal": "金融研究", "doi": "10.1000/a", "abstract": "第一期长摘要", "url": "https://example.org/a"},
            {"id": 2, "title": "季度宏观展望", "journal": "金融研究", "doi": "10.1000/b", "abstract": "第二期摘要", "url": "https://example.org/b"},
            {"id": 3, "title": "季度宏观展望", "journal": "金融研究", "doi": None, "abstract": "第三期无DOI摘要", "url": "https://example.org/c"},
        ]
        for perm in itertools.permutations(conflict_and_ambiguous):
            with self.subTest(order=[row["id"] for row in perm]):
                merged, dups = sufe_catalog.deduplicate_items("papers", [dict(r) for r in perm])
                self.assertEqual((len(merged), dups), (3, 0))

        # 2) Same normalized DOI merges despite prefix/case differences and keeps alternateUrls.
        same_doi = [
            {"id": 4, "title": "专项债与隐性债务", "journal": "金融研究", "doi": "https://doi.org/10.1000/XYZ", "abstract": "短", "url": "https://example.org/1", "authors": "张三"},
            {"id": 5, "title": "专项债与隐性债务（网络首发）", "journal": "金融研究", "doi": "doi: 10.1000/xyz", "abstract": "更完整的摘要内容，包含样本期与方法。", "url": "https://example.org/2"},
        ]
        merged, dups = sufe_catalog.deduplicate_items("papers", same_doi)
        self.assertEqual((len(merged), dups), (1, 1))
        self.assertEqual(merged[0]["id"], 5)
        self.assertEqual(merged[0]["authors"], "张三")
        self.assertEqual(merged[0]["alternateUrls"], ["https://example.org/1"])

        # 3) Missing DOI/URL/authors on primary filled from secondary without duplicating primary url.
        complementary = [
            {"id": 6, "title": "财政可持续性评估", "journal": "经济研究", "doi": None, "url": None, "abstract": "很长的完整摘要内容。"},
            {"id": 7, "title": "财政可持续性评估", "journal": "经济研究", "doi": "10.1000/eco.2026.01", "url": "https://example.org/eco-1", "authors": "李四", "abstract": "短"},
        ]
        merged, dups = sufe_catalog.deduplicate_items("papers", complementary)
        self.assertEqual((len(merged), dups), (1, 1))
        self.assertEqual((merged[0]["id"], merged[0]["doi"], merged[0]["url"], merged[0]["authors"]),
                         (6, "10.1000/eco.2026.01", "https://example.org/eco-1", "李四"))
        self.assertNotIn("alternateUrls", merged[0])

        # 4) Generic title without venue/source and without DOI must not be merged.
        no_venue = [
            {"id": 8, "title": "年度展望", "journal": "", "source": "", "doi": None, "abstract": "A"},
            {"id": 9, "title": "年度展望", "journal": None, "source": None, "doi": None, "abstract": "B"},
        ]
        merged, dups = sufe_catalog.deduplicate_items("papers", no_venue)
        self.assertEqual((len(merged), dups), (2, 0))

    def test_capability_parsing_and_output_schema_validation(self):
        # Dynamic keyword detection on search_news removes "暂不支持" across description, summary, instructions, guide.
        news_with_kw = [
            {
                "name": "search_news",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "keyword": {"type": "string"},
                        "publishStart": {"type": "string"},
                        "publishEnd": {"type": "string"},
                        "country": {"type": "string"},
                        "sourceId": {"type": "integer"},
                    },
                },
            }
        ]
        caps = sufe_catalog.parse_capabilities(news_with_kw)
        self.assertTrue(caps[0].supports_keyword)
        for text in (
            caps[0].description,
            sufe_metadata.capability_summary(caps, live=True),
            sufe_metadata.instructions(caps, live=True),
            sufe_metadata.reader_guide(caps, live=True),
        ):
            self.assertNotIn("暂不支持", text)

        # Validate real offline envelopes against Draft202012Validator(build_output_schema()).
        checker = f"""
import sys
sys.path.insert(0, {str(HERE)!r})
from jsonschema import Draft202012Validator
import catalog, offline

schema = catalog.build_output_schema()
Draft202012Validator.check_schema(schema)
v = Draft202012Validator(schema)
specs, records = offline.load_fixtures()
caps = {{c.name: c for c in catalog.parse_capabilities(specs)}}
for name, args in [
    ("search_news", {{"country": "中国", "publishStart": "2026-11-28T00:00:00", "publishEnd": "2026-11-28T23:59:59", "size": 20}}),
    ("search_papers", {{"country": "中国", "keyword": "政府债务", "size": 10}}),
    ("search_papers", {{"country": "中国", "keyword": "空结果 多词", "size": 10}}),
    ("search_thinktanks", {{"country": "中国", "size": 10}}),
]:
    v.validate(offline.search(caps[name], args, records))
"""
        proc = subprocess.run(
            ["uv", "run", "--with", "jsonschema>=4.20,<5", "python", "-c", checker],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
