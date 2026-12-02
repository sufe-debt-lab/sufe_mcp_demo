# 附录：用 curl 手工联调情报中心 MCP

Agent 宿主请先看[通用接入指南](MCP接入指南.md)。以下是针对当前生产端点、DCR 和 `2025-11-25` 的人工诊断脚本，不是每种 Agent 都要执行的安装流程。脚本显式列出端点便于核对；通用客户端应从元数据读取，不应从 MCP URL 猜测 `/oauth2/*`。仅在自己的终端运行，不要启用 `set -x` 或将交互输出上传日志。

| 项目 | 值 |
| --- | --- |
| MCP 地址及 OAuth `resource` | `https://106.14.197.115/mcp` |
| OAuth issuer | `https://106.14.197.115` |
| 传输 | Streamable HTTP，JSON-RPC 2.0，向 MCP 地址发送 `POST` |
| OAuth | 授权码 + PKCE S256，公开客户端，令牌端点认证 `none` |
| 用户权限 | 情报中心账号具有情报查询权限（`user:search:view`） |

## 1. 先申请回调白名单

第三方准备一个由自己控制的 HTTPS 回调，例如 `https://partner.example.com/oauth/callback`，将**客户端名称和完整回调地址**发给情报中心运维。运维在生产 `admin-service` 的 `MCP_REDIRECTURIS` 中追加该地址，保留已有条目，应用配置后通知接入方。

- 生产已放行的本机回调为 `http://127.0.0.1:19512/callback`，适用于在用户电脑上监听该端口的客户端。下面使用第三方 HTTPS 回调作为示例，须先替换成实际获准的地址。
- 协议、主机、端口、路径和末尾斜杠须精确匹配。白名单使用完整地址，禁止通配符。注册、发起授权、换令牌三个步骤使用同一个 `redirect_uri`。
- 回调变更后，先申请新地址并使用它重新注册客户端，再发起授权。白名单配置由情报中心运维维护。

运维在 `admin-service` 的环境变量中以逗号分隔追加地址。下面是配置格式示例：

```yaml
environment:
  MCP_REDIRECTURIS: "http://127.0.0.1:19512/callback,https://partner.example.com/oauth/callback"
```

## 2. 发现端点并注册客户端

示例可在同一个 Bash 会话中依次执行，需要 `curl`、`jq` 和 `openssl`。将回调和客户端名称替换为自己的值。只请求集成需要的范围，示例覆盖三个查询工具。

```bash
BASE='https://106.14.197.115'
RESOURCE="$BASE/mcp"
REDIRECT_URI='https://partner.example.com/oauth/callback'
CLIENT_NAME='第三方情报查询'
SCOPES='news:read thinktanks:read papers:read'

curl -fsS "$BASE/.well-known/oauth-protected-resource/mcp"
curl -fsS "$BASE/.well-known/oauth-authorization-server"

REGISTRATION=$(jq -cn \
  --arg name "$CLIENT_NAME" --arg redirect "$REDIRECT_URI" --arg scope "$SCOPES" \
  --arg type 'web' \
  '{client_name:$name,application_type:$type,redirect_uris:[$redirect],scope:$scope,
    token_endpoint_auth_method:"none",
    grant_types:["authorization_code","refresh_token"],response_types:["code"]}')

CLIENT_ID=$(
  curl -fsS "$BASE/oauth2/register" \
    -H 'Content-Type: application/json' \
    --data-binary "$REGISTRATION" | jq -er '.client_id'
) || exit 1
```

以上为远程 HTTPS Web 客户端；本机 loopback 客户端应将 `--arg type 'web'` 改为 `--arg type 'native'`。注册成功返回 `201`。按 issuer 和客户端登记信息保存并复用 `client_id`，无需在每次用户授权时重新注册。

## 3. 浏览器授权并用 curl 换令牌

为每次授权生成新的 `state` 和 PKCE verifier。实际集成应将这两个值与发起授权的用户会话绑定。用浏览器打开下面输出的授权链接，由用户登录并选择查询范围。

```bash
STATE=$(openssl rand -hex 24)
VERIFIER=$(openssl rand -hex 32)
CHALLENGE=$(
  printf '%s' "$VERIFIER" | openssl dgst -sha256 -binary |
    openssl base64 -A | tr '/+' '_-' | tr -d '='
)

AUTH_URL=$(jq -nr \
  --arg base "$BASE" --arg client "$CLIENT_ID" --arg redirect "$REDIRECT_URI" \
  --arg scope "$SCOPES" --arg resource "$RESOURCE" --arg state "$STATE" \
  --arg challenge "$CHALLENGE" '
  $base + "/oauth2/authorize?" +
  ({response_type:"code",client_id:$client,redirect_uri:$redirect,scope:$scope,
    resource:$resource,state:$state,code_challenge:$challenge,code_challenge_method:"S256"}
   | to_entries | map(.key + "=" + (.value | @uri)) | join("&"))')
printf '%s\n' "$AUTH_URL"
```

用户同意后，浏览器返回你的回调。回调程序验证 `state` 与会话中的值一致、`iss` 与发现元数据中的 issuer（此处为 `BASE`）精确一致；收到 OAuth `error` 时不要换令牌。手工联调时，可以在同一 Bash 会话中输入回调程序解析出的值。授权码只能使用一次，应立即兑换。

```bash
read -r -p '回调 state: ' CALLBACK_STATE
read -r -p '回调 iss: ' CALLBACK_ISS
if [ "$CALLBACK_STATE" != "$STATE" ] || [ "$CALLBACK_ISS" != "$BASE" ]; then
  printf '%s\n' '回调校验失败，停止换令牌。' >&2
  exit 1
fi
read -r -s -p '回调 code: ' AUTH_CODE
printf '\n'

TOKEN_RESPONSE=$(curl -fsS "$BASE/oauth2/token" \
  --data-urlencode 'grant_type=authorization_code' \
  --data-urlencode "client_id=$CLIENT_ID" \
  --data-urlencode "code=$AUTH_CODE" \
  --data-urlencode "redirect_uri=$REDIRECT_URI" \
  --data-urlencode "code_verifier=$VERIFIER" \
  --data-urlencode "resource=$RESOURCE") || exit 1

ACCESS_TOKEN=$(jq -er '.access_token' <<< "$TOKEN_RESPONSE") || exit 1
REFRESH_TOKEN=$(jq -er '.refresh_token' <<< "$TOKEN_RESPONSE") || exit 1
unset TOKEN_RESPONSE AUTH_CODE VERIFIER STATE CALLBACK_STATE CALLBACK_ISS AUTH_URL
```

回调和令牌交换应由接入方程序完成。令牌按用户存放在接入方受保护的凭据存储中，避免写入日志。

## 4. 使用 curl 查询新闻、智库和论文

本脚本只实现 `2025-11-25`。先检查初始化响应头和正文（可能是 SSE 中的 `data`），确认没有 JSON-RPC 错误，且 `result.capabilities` 包含 `tools`。把 `result.protocolVersion` 和可选的 `Mcp-Session-Id` 响应头输入下方提示，再发后续请求。未协商到脚本支持的版本就停止；不要仅改请求头强行继续。

```bash
MCP_HEADERS=()
mcp_post() {
  curl -fsS "$RESOURCE" "$@" \
    -H "Authorization: Bearer $ACCESS_TOKEN" \
    -H 'Content-Type: application/json' \
    -H 'Accept: application/json, text/event-stream' \
    "${MCP_HEADERS[@]}" --data-binary @-
}

mcp_post --include <<'JSON' || exit 1
{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"partner-integration","version":"1.0.0"}}}
JSON

read -r -p '初始化结果 protocolVersion: ' MCP_VERSION
[[ "$MCP_VERSION" == '2025-11-25' ]] || { printf '%s\n' '脚本不支持此版本，停止。' >&2; exit 1; }
MCP_HEADERS=(-H "MCP-Protocol-Version: $MCP_VERSION")
read -r -s -p '响应头 Mcp-Session-Id（没有则回车）: ' MCP_SESSION_ID; printf '\n'
if [[ -n "$MCP_SESSION_ID" ]]; then MCP_HEADERS+=(-H "Mcp-Session-Id: $MCP_SESSION_ID"); fi

mcp_post <<'JSON'
{"jsonrpc":"2.0","method":"notifications/initialized"}
JSON

mcp_post <<'JSON'
{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}
JSON
```

新闻，需 `news:read`。支持按发布时间、国家或地区、来源和页码筛选。当前版本暂不支持新闻关键词。

```bash
mcp_post <<'JSON'
{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"search_news","arguments":{"publishStart":"2026-11-01T00:00:00","publishEnd":"2026-11-17T23:59:59","page":1,"size":5}}}
JSON
```

智库，需 `thinktanks:read`。

```bash
mcp_post <<'JSON'
{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"search_thinktanks","arguments":{"keyword":"能源","page":1,"size":5}}}
JSON
```

论文，需 `papers:read`。

```bash
mcp_post <<'JSON'
{"jsonrpc":"2.0","id":5,"method":"tools/call","params":{"name":"search_papers","arguments":{"keyword":"碳循环","page":1,"size":5}}}
JSON
```

三个工具都是只读。共同支持 `publishStart`、`publishEnd`、`country`、`sourceId`、`page` 和 `size`。时间格式为 `YYYY-MM-DDTHH:mm:ss`，`sourceId` 为正整数，`page` 为 1～1000，默认 1，`size` 为 1～20，默认 10。智库和论文的 `keyword` 最长 200 字符。查询结果位于 `result.structuredContent`，包含 `items`、`total`、`page` 和 `size`。客户端还应检查 JSON-RPC 的 `error` 和 `result.isError`。

## 5. 刷新令牌

访问令牌有效期约 10 分钟，授权最长 30 天。刷新成功后保存返回的两枚新令牌，同一授权的刷新操作串行执行。

```bash
REFRESH_RESPONSE=$(curl -fsS "$BASE/oauth2/token" \
  --data-urlencode 'grant_type=refresh_token' \
  --data-urlencode "client_id=$CLIENT_ID" \
  --data-urlencode "refresh_token=$REFRESH_TOKEN" \
  --data-urlencode "resource=$RESOURCE") || exit 1

NEW_ACCESS_TOKEN=$(jq -er '.access_token' <<< "$REFRESH_RESPONSE") || exit 1
NEW_REFRESH_TOKEN=$(jq -er '.refresh_token' <<< "$REFRESH_RESPONSE") || exit 1
ACCESS_TOKEN=$NEW_ACCESS_TOKEN
REFRESH_TOKEN=$NEW_REFRESH_TOKEN
unset REFRESH_RESPONSE NEW_ACCESS_TOKEN NEW_REFRESH_TOKEN
```

## 6. 撤销授权

```bash
curl -fsS "$BASE/oauth2/revoke" \
  --data-urlencode "client_id=$CLIENT_ID" \
  --data-urlencode "token=$REFRESH_TOKEN" \
  --data-urlencode 'token_type_hint=refresh_token' &&
  unset ACCESS_TOKEN REFRESH_TOKEN
```

本次授权的访问令牌和刷新令牌都会失效。查询将返回 `401`，刷新将返回 `400 invalid_grant`。用户也可以从情报中心的[已授权应用](https://106.14.197.115/mcp-account/grants)撤销。

| 常见返回 | 排查 |
| --- | --- |
| `400 invalid_client_metadata` | 核对注册时使用的精确回调、范围和 `token_endpoint_auth_method` |
| `400 invalid_target` | 授权、换令牌和刷新统一使用 `https://106.14.197.115/mcp` 作为 `resource` |
| `400 invalid_grant` | 检查授权码是否已用或超时、verifier 是否匹配、刷新令牌是否已轮换或撤销。必要时重新授权 |
| `401` | 检查 Bearer 令牌是否有效 |
| `403` | 工具调用时检查 scope，浏览器授权时检查账号的情报查询权限 |
| `429` | 按 `Retry-After` 等待再试 |

历史验收记录（2026-11-17）：独立客户端完成生产登录、三类查询、主动刷新和撤销。同期 ChatGPT 在裸 IP 上未完成换令牌；这不是协议禁止裸 IP 的结论，也不代表其他宿主已完成端到端验收。
