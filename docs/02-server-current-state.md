# 情报中心 MCP 生产现状与问题诊断

本文记录上海财经大学智能情报中心生产 MCP（`intelligence-center 1.0.0`，端点 `https://106.14.197.115/mcp`）的协议契约、客户端接入阻塞点与后端数据缺陷。对应的改造规范与验收清单见 [服务端改造规范与验收清单](03-server-improvement-spec.md)。

## 生产接口契约现状

生产端点通过 Streamable HTTP 提供 JSON-RPC 2.0 服务，已验收协议版本为 `2025-11-25`。认证采用 OAuth 2.1 授权码模式与 PKCE S256，支持公开客户端与动态客户端注册（DCR），尚未声明支持 CIMD（Client ID Metadata Document）。访问令牌有效期约为 10 分钟，授权最长 30 天，用户账号须具备 `user:search:view` 权限。

当前服务仅暴露 3 个只读分页检索工具，完整原始输入 schema 快照见 [sufe-tools-list-input-schema.json](evidence/sufe-tools-list-input-schema.json)。

| 工具名 | 所需 Scope | 支持的可选参数 | 返回结构与已知限制 |
| --- | --- | --- | --- |
| `search_news` | `news:read` | `publishStart`、`publishEnd`、`country`、`sourceId`、`page`（1 至 1000）、`size`（1 至 20） | 不支持 `keyword`。返回 `items`、`total`、`page`、`size`，部分记录的 `summary` 为 `null`。 |
| `search_papers` | `papers:read` | 上述 6 项及 `keyword`（最长 200 字符） | 返回标题、`abstract`、期刊、可空 `doi` 与原文链接。 |
| `search_thinktanks` | `thinktanks:read` | 上述 6 项及 `keyword`（最长 200 字符） | 返回标题、`summary`、机构名与原文链接。`summary` 普遍截断为 200 字。 |

生产元数据核查结果如下。

- 三个工具均声明 `additionalProperties: false`。
- 时间参数仅在 `description` 中注明 `YYYY-MM-DDTHH:mm:ss`，JSON Schema 层未校验日期合法性。
- 握手 `initialize.result.instructions` 仅返回 19 字符，缺少资料库边界、检索策略和统计口径说明。
- 三个工具已携带 `readOnlyHint: true`、`destructiveHint: false` 和 `openWorldHint: false`，缺少 `title`、`idempotentHint`、`outputSchema` 与字段级中文说明。
- 服务尚未声明 `resources` 与 `prompts` 能力。

## 网页端已有但 MCP 未覆盖的模块

在情报中心网页端（`https://106.14.197.115/main/global`）已观察到以下对金融与债务研究价值很高的能力，目前均未通过 MCP 暴露。

- **国际新闻关键词检索与全文查看**。网页端支持按标题和正文检索新闻并查看全文，MCP 的 `search_news` 尚未开放 `keyword` 与正文读取。
- **论文全文与智库报告正文**。网页端提供正文与下载入口，MCP 仅返回列表摘要。
- **国际组织文献**。包含 IMF、World Bank 等机构报告，目前仅网页端可用。
- **宏观经济指标库**。支持按指标查询月度数据表与趋势图，含单位、频率和基期，目前仅网页端可用。
- **来源覆盖目录**。MCP 要求查询入参传正整数 `sourceId`，但列表记录普遍不返回 `sourceId`，也缺少来源目录接口。
- **自动化报告系统与政策模拟工作台**。属于独立任务和模拟系统，不在只读检索型 MCP 范围内。

## 客户端接入与宿主兼容现状

### OAuth 回调白名单限制

生产 `admin-service` 的环境变量 `MCP_REDIRECTURIS` 采用完整 URI 精确白名单（例如已放行本机示例 `http://127.0.0.1:19512/callback`），不支持 RFC 8252 §7.3 的 loopback 临时端口，也未声明支持 CIMD。此外，裸 IP 端点 `https://106.14.197.115/mcp` 在部分托管平台存在兼容性障碍。

这一部署策略导致 Cursor、Claude Code、Codex 以及未提前登记固定端口回调的桌面宿主，目前无法做到“只填 URL 即可完成登录”。各宿主的现行配置与申请流程见 [MCP 接入指南](guides/MCP接入指南.md)。

### DeepSeek Harness 宿主兼容边界

在干净版 `dsh-v0.2.3-alpha.3` 上已核实两项宿主行为。

1. **PTC 模式将参数类型退化为 `unknown`**。DSH 默认预设 `ptc` 在将工具 schema 转为 TypeScript 声明时，其 `jsonSchemaToTs` 仅支持 8 个关键字子集。遇到生产 schema 中的 `minimum`、`maximum`、`maxLength` 时，整棵参数对象会退化为 `unknown`。早期实测中，这一退化曾诱发模型循环试参 198 次并触发 113 次限流。现行零源码改动方案是通过外部配置 `~/.dsh/profiles/desktop/cordis.patch.yml` 将 `agent-preset-registry.selectedDefault` 设为 `standard`，完整透传 JSON Schema 2020-12。不要为了适配 PTC 删除服务端的输入约束。
2. **协议能力桥接边界**。当前版本 DSH 支持 `initialize.result.instructions` 和 `resources`（`list_mcp_resources`、`read_mcp_resource`），尚未将 `prompts/list` 与 `prompts/get` 暴露给模型。标准模式渲染工具输出时读取 `content` 文本块，因此服务端应在 `structuredContent` 与 `content` 中同步输出关键 JSON 数据。

## 真实生产数据暴露的五类短板

围绕金融与财政债务研究开展生产只读检索后，确认以下五类后端数据与契约短板（按影响程度排序）。

1. **`search_news` 缺少关键词检索**。单日中国新闻常达 500 至 1000 条（例如 2026 年 11 月 28 日为 594 条）。缺少 `keyword` 时，专题检索要么只能抽查前 1 至 2 页，要么诱发模型连续翻页并触碰限流。
2. **学术论文存在跨源重复收录**。在人口流动、城镇化等查询中，约 30% 至 50% 的返回条目为同一篇论文在不同平台（例如期刊官网与国家哲学社会科学文献中心）的重复记录。它们的 `id`、`url` 和收录时间不同，但题名、期刊和摘要实质一致，挤占分页名额并扭曲 `total`。
3. **多词空格易零命中且报错缺少修正引导**。模型常传入空格拼接的复合词（例如 `"地方政府债务 财政风险"`），生产端直接返回 0 条且无拆词提示。非法入参（例如向 `search_news` 传 `keyword`）走 JSON-RPC `-32602`，未使用 MCP SEP-1303 建议的 `CallToolResult(isError=true)` 可修正错误。
4. **字段语义与证据边界不完整**。新闻的 `country="中国"` 包含国内媒体对境外事件的报道，不等于事件发生地。智库 `summary` 普遍截断为 200 字，且记录缺少摘要完整状态与机构类型（券商、评级机构或智库）。批量抽样记录未返回 `sourceId`，无法反查特定期刊或评级机构。
5. **缺少服务级能力边界说明与筛选回显**。生产端 `instructions` 过短且返回体不回显实际生效的筛选条件与 `hasMore`。能力咨询容易诱发模型试查业务库，成稿也容易混淆库内匹配数、本页取回数、去重独立篇数与实际采用数。
