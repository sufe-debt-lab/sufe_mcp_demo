// Temporary local JSONL bridge for dsh-v0.2.3-alpha.3 testing (not for production migration).
// OAuth stays inside the DSH local credential provider.
import { createRequire } from 'node:module';
import { existsSync } from 'node:fs';
import { appendFile } from 'node:fs/promises';
import { homedir } from 'node:os';
import { join, resolve } from 'node:path';
import { createInterface } from 'node:readline';
import { pathToFileURL } from 'node:url';

const endpoint = 'https://106.14.197.115/mcp';
const credentialKey = process.env.SUFE_CREDENTIAL_KEY || 'mcp-client/sufe-data';
const allowed = new Set(['search_news', 'search_papers', 'search_thinktanks']);
const auditFields = ['country', 'keyword', 'publishStart', 'publishEnd', 'sourceId', 'page', 'size'];
const checkout = resolve(process.env.DSH_REPO || join(homedir(), 'Desktop/curiosity/agent-harness/deepseek-harness'));
const load = (resolver, name) => import(pathToFileURL(resolver.resolve(name)).href);
let oauthFailure = () => undefined;

class BridgeError extends Error {
  constructor(code, message) {
    super(message);
    this.code = code;
  }
}

function sanitizeUpstreamText(text) {
  if (typeof text !== 'string') return '';
  const cleaned = text
    .replace(/Bearer\s+[A-Za-z0-9._~+/=-]+/gi, 'Bearer [REDACTED]')
    .replace(/(access_token|refresh_token|authorization)\s*[:=]\s*\S+/gi, '$1=[REDACTED]')
    .replace(/\s+/g, ' ')
    .trim();
  return cleaned.slice(0, 400);
}

// Never include upstream headers, tokens, raw error objects or response bodies in diagnostics.
function publicError(error) {
  if (error instanceof BridgeError) return { code: error.code, message: error.message };
  // -32001 is private to this pipe: only a confirmed authorization failure expires cached evidence.
  for (let cause = error, depth = 0; cause && depth < 5; cause = cause.cause, depth++) {
    const failure = oauthFailure(cause);
    const status = cause.status ?? cause.statusCode;
    if (status === 403 || failure?.reason === 'scope') {
      return { code: -32001, message: '当前生产授权无权执行该查询。' };
    }
    if (status === 401 || failure || cause.code === 'MCP_AUTHORIZATION_REQUIRED') {
      return { code: -32001, message: `生产授权（${credentialKey}）已失效或未找到，请在 DSH 连接器中重新连接或通过 SUFE_CREDENTIAL_KEY 指定条目名。` };
    }
    if (status === 429 || cause.code === 429) return { code: 429, message: '生产 MCP 请求限流，请稍后重试。' };
    if (cause.code === -32602) {
      const detail = sanitizeUpstreamText(cause.message);
      return {
        code: -32602,
        message: detail
          ? `生产 MCP 拒绝了工具参数（${detail}），请按工具目录核对字段。`
          : '生产 MCP 拒绝了工具参数，请按工具目录核对字段。',
      };
    }
  }
  return { code: -32000, message: `生产 MCP 请求失败。请检查网络、DSH_REPO 与 DSH 凭据条目（${credentialKey}）状态。` };
}

async function upstreamFetch(url, init) {
  // The SDK can negotiate a legacy or modern revision. Only ever send the grant to its bound endpoint.
  if (new URL(url).href !== endpoint) throw new BridgeError(-32000, '生产 MCP 地址与已授权资源不匹配。');
  const response = await fetch(url, { ...init, redirect: 'error' });
  if (process.env.SUFE_AUDIT_UPSTREAM === '1' && typeof init?.body === 'string') {
    const request = JSON.parse(init.body);
    const event = { method: request.method, status: response.status };
    if (request.method === 'tools/call' && allowed.has(request.params?.name)) event.name = request.params.name;
    console.error(JSON.stringify(event));
  }
  return response;
}

async function auditSearch(request, started, result) {
  const path = process.env.SUFE_AUDIT_PATH;
  if (!path) return;
  const { name, arguments: args = {} } = request.params;
  let page = result?.structuredContent;
  if (!page && result?.content) {
    for (const block of result.content) {
      if (block.type !== 'text') continue;
      try { page = JSON.parse(block.text); } catch { continue; }
      if (Array.isArray(page?.items)) break;
    }
  }
  const succeeded = result && !result.isError && Array.isArray(page?.items);
  const event = {
    started, ended: new Date().toISOString(), pid: process.pid, requestId: request.id, name,
    arguments: Object.fromEntries(auditFields.filter(key => Object.hasOwn(args, key)).map(key => [key, args[key]])),
    ok: Boolean(succeeded),
  };
  if (succeeded) Object.assign(event, {
    page: page.page, size: page.size, total: page.total, returned: page.items.length,
    ids: page.items.map(item => item?.id).filter(id => typeof id === 'string' || Number.isSafeInteger(id)),
  });
  await appendFile(path, JSON.stringify(event) + '\n', { encoding: 'utf8', mode: 0o600 });
}

let client;
let connecting;
let ctx;
let discovered = new Set();
const lifetime = new AbortController();

async function close() {
  const previous = client;
  client = undefined;
  connecting = undefined;
  discovered.clear();
  try {
    await previous?.close();
  } finally {
    await ctx?.fiber.dispose();
    ctx = undefined;
  }
}

async function ensureConnected() {
  if (client) return;
  if (!connecting) {
    connecting = (async () => {
      const rootPkg = join(checkout, 'package.json');
      const clientPkg = join(checkout, 'packages/mcp/mcp-client/package.json');
      if (!existsSync(rootPkg) || !existsSync(clientPkg)) {
        throw new BridgeError(-32000, '未找到 DSH 依赖路径，请在连接器 env 中配置有效的 DSH_REPO。');
      }
      const root = createRequire(rootPkg);
      const fromClient = createRequire(clientPkg);
      const { Context } = await load(fromClient, '@deepseek-ai/cordis');
      const { LocalCredentialProvider } = await load(fromClient, '@deepseek-ai/dsh-credentials-local');
      const { Client, StreamableHTTPClientTransport } = await load(fromClient, '@modelcontextprotocol/client');
      const { tsImport } = await load(root, 'tsx/esm/api');
      const source = file => tsImport(pathToFileURL(join(checkout, 'packages/mcp/mcp-client/src', file)).href, import.meta.url);
      const { McpOAuthCredentials } = await source('oauth-credentials.ts');
      ({ oauthFailure } = await source('diagnostic.ts'));
      ctx = new Context();
      try {
        await ctx.plugin(LocalCredentialProvider, { dshHome: join(homedir(), '.dsh'), watch: true });
        const auth = new McpOAuthCredentials(ctx, { credentialKey, requestTimeoutMs: 15000 });
        const grant = await auth.read(endpoint, lifetime.signal);
        const passive = auth.transport(grant, lifetime.signal, upstreamFetch);
        const transport = new StreamableHTTPClientTransport(new URL(endpoint), { ...passive, onInsufficientScope: 'throw' });
        client = new Client({ name: 'sufe-live-local-bridge', version: '2.2.0' }, {
          capabilities: {}, versionNegotiation: { mode: 'auto' },
        });
        await client.connect(transport, { signal: lifetime.signal, timeout: 25000 });
      } catch (error) {
        await close();
        throw error;
      }
    })();
  }
  await connecting;
}

async function handle(request) {
  if (!Number.isSafeInteger(request?.id)) throw new BridgeError(-32600, '需要整数请求标识。');
  if (request.method !== 'tools/list' && request.method !== 'tools/call') {
    throw new BridgeError(-32601, '上游桥只支持工具发现和已授权查询。');
  }
  if (request.method === 'tools/call' && !allowed.has(request.params?.name)) {
    throw new BridgeError(-32602, '工具超出情报中心三项只读查询范围。');
  }
  await ensureConnected();
  if (request.method === 'tools/list') {
    const catalog = await client.listTools(undefined, { cacheMode: 'refresh', signal: lifetime.signal, timeout: 25000 });
    const tools = catalog.tools.filter(tool => allowed.has(tool.name));
    discovered = new Set(tools.map(tool => tool.name));
    return { tools };
  }
  if (!discovered.has(request.params.name)) throw new BridgeError(-32602, '该生产工具不在当前授权目录中。');
  const { name, arguments: args = {} } = request.params;
  const started = new Date().toISOString();
  let result;
  try {
    result = await client.callTool({ name, arguments: args }, { signal: lifetime.signal, timeout: 35000 });
  } finally {
    await auditSearch(request, started, result);
  }
  if (result.isError) {
    const rawText = (result.content || [])
      .filter(block => block?.type === 'text' && typeof block.text === 'string')
      .map(block => block.text)
      .join(' ');
    const safe = sanitizeUpstreamText(rawText);
    return {
      isError: true,
      content: [{ type: 'text', text: safe || '生产检索工具报告执行失败，本次没有可用的数据。' }],
    };
  }
  return result;
}

const inflight = new Set();
const lines = createInterface({ input: process.stdin, crlfDelay: Infinity });
try {
  for await (const line of lines) {
    if (!line.trim()) continue;
    const task = (async () => {
      let request;
      let response;
      try {
        request = JSON.parse(line);
        response = { id: request.id, result: await handle(request) };
      } catch (error) {
        response = { id: Number.isSafeInteger(request?.id) ? request.id : null, error: publicError(error) };
      }
      process.stdout.write(JSON.stringify(response) + '\n');
    })();
    inflight.add(task);
    task.finally(() => inflight.delete(task));
  }
  await Promise.allSettled(inflight);
} finally {
  lifetime.abort();
  await close();
}
