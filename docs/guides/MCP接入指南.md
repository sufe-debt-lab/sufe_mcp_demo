# 情报中心 MCP 接入指南

**先在宿主里添加远程 MCP 地址：`https://106.14.197.115/mcp`。** 传输是 Streamable HTTP，首次连接时按宿主提示使用 OAuth 登录。先选下面与你的宿主匹配的配置；已有文件时只合并 `sufe` 条目，不要覆盖其他服务器。

**VS Code 编辑器管理的 `.vscode/mcp.json`**（与 Figma 安装指南中 `servers` 的写法相同）：

```json
{
  "servers": {
    "sufe": { "type": "http", "url": "https://106.14.197.115/mcp" }
  }
}
```

**Cursor 的 `.cursor/mcp.json`**（同叫 `mcp.json`，顶层键不同）：

```json
{
  "mcpServers": {
    "sufe": { "url": "https://106.14.197.115/mcp" }
  }
}
```

| 其他宿主 | 添加方式 |
| --- | --- |
| VS Code **Copilot 原生配置** | 新建项目配置时，微软推荐根目录 `.mcp.json`，顶层 `mcpServers`，条目为 `{"type":"http","url":"https://106.14.197.115/mcp","tools":["*"]}`，不是上面的 `.vscode/mcp.json`。 |
| Claude Code | `claude mcp add --scope project --transport http sufe https://106.14.197.115/mcp`，然后在会话中用 `/mcp` 登录。 |
| Codex CLI | `codex mcp add sufe --url https://106.14.197.115/mcp`；若需登录，执行 `codex mcp login sufe`。 |
| pi CLI | `pi mcp add sufe --url https://106.14.197.115/mcp --oauth-callback-port 19512 --exposure direct`，然后执行 `pi mcp login sufe`（固定回调端口 19512 匹配当前生产白名单）。 |
| DeepSeek Harness | [0.2.3-alpha.3 新增](https://github.com/deepseek-ai/deepseek-harness/releases/tag/dsh-v0.2.3-alpha.3)此入口，0.2.2-rc.5 不支持。在支持的 Web 或桌面版本中，依次打开 **侧栏**、**插件**、**实验性插件** 并启用 **连接器**，再打开 **连接器** 标签点击 **添加 MCP 服务器**，填写 `sufe`、远程 URL 与 OAuth，保存后点击 **连接**。须通过外部 patch 将默认预设设为标准模式，详见 [本地参考实现操作手册](../../mock/README.md#在-dsh-中连接本地参考实现) 与 [生产现状与问题诊断](../02-server-current-state.md)。 |

保存并在宿主中启动或连接，用具有情报查询权限（`user:search:view`）的账号在浏览器同意授权。然后试问：“用情报中心查 5 篇关于碳循环的论文。”能看到 `search_papers` 并得到查询结果才算端到端接通。不要把令牌粘贴进对话。

**适用条件。** 宿主须支持远程 Streamable HTTP、与服务有共同的 MCP 版本，并支持 OAuth 授权码加 PKCE S256 以及本服务可用的客户端注册方式。MCP 规定的是线上协议，不规定 `mcpServers` 配置文件、插件名或界面。裸模型 API 与仅支持 stdio 的宿主不能直接连接；自建 Agent 可在宿主中使用 [MCP SDK](https://modelcontextprotocol.io/docs/sdk) 实现客户端。同一流程适用于 DeepSeek Harness 和其他满足条件的宿主。

**当前并非所有客户端都能只填 URL 登录。** 生产部署对 OAuth 回调采用精确白名单，未接入过的客户端可能在注册阶段被拒绝。这是服务端准入策略，不是 MCP 要求所有 Agent 监听同一个端口。

## 首次连接：谁负责什么

| 步骤 | 客户端与服务端的交互 | 用户需要做什么 |
| --- | --- | --- |
| 1. 发现 | 客户端从 MCP URL 发起请求。无令牌时收到 `401`，解析 `WWW-Authenticate: Bearer` 的 `resource_metadata`；没有此参数时，按 RFC 9728 依次尝试带资源路径和根路径的 well-known 地址。 | 填 MCP URL。不必填写授权或令牌端点。 |
| 2. 识别客户端 | 核对受保护资源元数据中的 `resource` 与目标 MCP 资源匹配，从 `authorization_servers` 选择 issuer 并发现其元数据。核验返回的 `issuer` 精确匹配且声明支持 S256，再使用它列出的端点。 | 仅在部署要求时申请回调准入或预注册。 |
| 3. 用户授权 | 客户端监听或托管**自己的回调**，生成一次性 `state` 和 PKCE verifier，在浏览器发起授权。校验回调 `state` 和本服务声明支持的 `iss` 后，用授权码和 verifier 换令牌。授权与换令牌都带规范资源 URI：`resource=https://106.14.197.115/mcp`。 | 登录情报中心，核对应用和所需查询范围。 |
| 4. 发现并调用工具 | 宿主用 `Authorization: Bearer …` 访问 MCP URL。按共同支持的协议版本连接，用 `tools/list` 读取工具描述和 `inputSchema`；有 `nextCursor` 就继续翻页。模型选择工具和参数，**宿主**执行 `tools/call`，检查 JSON-RPC `error` 与 `result.isError`。 | 直接提出查询，不用逐条配置工具，也不用让模型执行 OAuth。 |

客户端应按 issuer、客户端、用户和资源隔离凭据；不要把令牌交给模型、写入日志、作为 URL 参数或转发给其他 API。本服务访问令牌约 10 分钟、授权最长 30 天。刷新携带同一 `resource`；同一授权串行刷新并原子替换轮换后的令牌。刷新返回 `invalid_grant` 时停止重试，请用户重新授权。用户可在[已授权应用](https://106.14.197.115/mcp-account/grants)撤销授权。

## 客户端注册与回调：当前能用什么

同时支持多种方式时，优先用该 issuer 的预注册信息，其次用服务端声明支持的 CIMD，再回退到服务端声明支持的 DCR。都不可用时，应提示用户提供有效的注册信息，而不是自行造一个 `client_id`。

| 客户端具备的条件 | 当前接法 |
| --- | --- |
| 已有本授权服务器发放、登记了本客户端回调的公开 `client_id` | 在宿主中使用该 ID；不要复用另一个客户端或 issuer 的 ID。公开客户端不配置共享 secret。 |
| 没有 ID，支持动态注册（DCR，RFC 7591） | 由宿主读取元数据中的 `registration_endpoint`，用自己的回调注册并保存 ID，不要每次登录重新注册。**该回调须先获本部署放行。** |
| 只支持用 HTTPS 元数据文档作为客户端 ID（CIMD） | 当前授权服务器元数据没有声明 `client_id_metadata_document_supported: true`，不能假定可以直连。需宿主支持其他共同方式，或服务端增加 CIMD。 |

**回调未获准怎么办？** 云端 Web 宿主使用它提供的完整 HTTPS 回调；桌面/CLI 使用浏览器能到达、由本机客户端监听的 loopback 回调。把客户端名称和实际 `redirect_uri` 发给运维，申请追加到 `MCP_REDIRECTURIS`。当前生产按完整 URI 匹配；已放行的 `http://127.0.0.1:19512/callback` 只适用于实际监听该地址的客户端。精确白名单无法覆盖每次随机分配端口的客户端；不要用路径通配符、开放重定向或关闭 TLS 校验来解决。

## 工具与版本

| 工具 | 所需 scope | 示例参数 |
| --- | --- | --- |
| `search_news` | `news:read` | `{"page":1,"size":5}`；不支持关键词 |
| `search_thinktanks` | `thinktanks:read` | `{"keyword":"能源","page":1,"size":5}` |
| `search_papers` | `papers:read` | `{"keyword":"碳循环","page":1,"size":5}` |

三个工具均只读。参数以 `tools/list` 返回的 schema 为准；业务结果在 `result.structuredContent`，含 `items`、`total`、`page`、`size`。账号权限不等于工具 scope。遇到 `403 insufficient_scope` 时按 challenge 提示让用户补授权；账号本身没有查询权限时，刷新令牌无效。

**不要把一个版本的握手写成所有 MCP 的前提。** 本服务已有验收记录的版本是 `2025-11-25`：先 `initialize`，接受双方都支持的版本后发送 `notifications/initialized`，后续 HTTP 请求带协商出的 `MCP-Protocol-Version`；若初始化分配了 `Mcp-Session-Id`，后续请求须带回。SDK 应能处理 JSON 和 SSE 响应。`2026-07-28` 改为逐请求声明版本，不要求这个握手；应按该版兼容规则选择协议，不能从 OAuth 发现成功推断本服务已支持新版。

## 服务方接入升级建议

使新客户端尽量“只填 URL 即可完成登录”的正式 HTTPS 域名、RFC 8252 §7.3 loopback 临时端口、CIMD 评估与黑盒验收规范，统一维护在 [服务端改造规范与验收清单](../03-server-improvement-spec.md#p0oauth-通用接入升级)。

**验证边界。** 2026-11-29 的无凭据检查确认 `/mcp` 返回带 `resource_metadata` 的 `401`，资源与授权服务器的发现端点均返回 `200`，元数据声明 S256、DCR 和三个查询 scope。独立客户端的生产授权、查询、刷新和撤销验收记录见 [手工联调附录](MCP手工联调.md)；这不是对所有宿主的端到端认证。

**规范依据。** [MCP 授权与发现（2025-11-25）](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization) · [Streamable HTTP（2025-11-25）](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports) · [版本互操作（2026-07-28）](https://modelcontextprotocol.io/specification/2026-07-28/basic/versioning) · [客户端注册与优先顺序（2026-07-28）](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization/client-registration) · [RFC 8252 §7.3：loopback 回调](https://www.rfc-editor.org/rfc/rfc8252#section-7.3)。
