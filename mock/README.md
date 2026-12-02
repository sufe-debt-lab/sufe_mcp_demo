# 情报中心 MCP 本地参考实现操作手册（v2.2.0）

本目录提供情报中心 MCP 的本地参考实现。默认模式读取离线虚构样本，添加 `--live` 参数后通过本机 DeepSeek Harness（DSH）已授权的 OAuth 凭据转发真实生产只读查询。向生产服务端迁移的完整规范见 [服务端改造规范与验收清单](../docs/03-server-improvement-spec.md)，实测数据见 [实测与同题对照数据汇总](../docs/04-evaluation-summary.md)。

## 在 DSH 中连接本地参考实现

### 前置条件

- 本机已安装 `uv`。使用 `--live` 模式时，本机还须安装 Node.js、具备 DSH 源码检出目录，并在 DSH 中已通过远程连接器完成生产账号 OAuth 登录。
- 开始演示或评估前，在宿主中只启用一套情报中心业务工具（启用 `sufe-live` 时暂时关闭直连远程条目），避免模型同时看到两套同名工具。

### 步骤一：将 DSH 默认预设设为标准模式

DSH 默认的 `ptc` 预设不支持生产输入 schema 中的 `minimum`、`maximum`、`maxLength` 约束，会将参数退化为 `unknown`。打开 `~/.dsh/profiles/desktop/cordis.patch.yml`，写入以下配置使新建会话默认进入 `standard` 模式。

```yaml
- id: agent-preset-registry
  name: "@deepseek-ai/dsh-agent-preset-registry"
  config:
    default: standard
    selectedDefault: standard
```

### 步骤二：挂载本地命令连接器

在 DSH 依次打开 **连接器** 和 **添加 MCP 服务器**，选择本地命令方式，按所需模式填入启动命令。

- 离线样本模式（`sufe-mock`）：`uv run --script /abs/path/to/sufe_mcp/mock/server.py`
- 真实生产模式（`sufe-live`）：`uv run --script /abs/path/to/sufe_mcp/mock/server.py --live`

`--live` 模式通过 [dsh_upstream.mjs](dsh_upstream.mjs) 复用 `~/.dsh` 中既有 OAuth 授权与自动刷新，请求受众固定为 `https://106.14.197.115/mcp`。跨机配置须注意两点。

- **在连接器条目的 `env` 字段中显式填写 `DSH_REPO`**。DSH 启动 stdio 子进程时会先清除父进程的所有 `DSH_*` 变量，再合并连接器配置的 `env`。仅在终端执行 `export DSH_REPO` 无法传入 Electron 子进程。
- **凭据键名非默认时显式填写 `SUFE_CREDENTIAL_KEY`**。桥接脚本默认读取 `mcp-client/sufe-data`。若远程连接器命名为其他名称（例如 `sufe`），须设为 `mcp-client/sufe`。

以下为 `cordis.patch.yml` 中 `sufe-live` 连接器条目的配置示例。

```yaml
serverName: sufe-live
transport: stdio
command: /absolute/path/to/uv
args: ["run", "--script", "/absolute/path/to/sufe_mcp/mock/server.py", "--live"]
env:
  DSH_REPO: /absolute/path/to/deepseek-harness
  SUFE_CREDENTIAL_KEY: mcp-client/sufe-data
```

## 在 `pi` CLI 与 `dsh headless` 中快速验证

若本机安装了 `pi`，可直接挂载并校验连通性（使用 `--exposure direct` 透传完整工具 schema）。

```sh
pi mcp add sufe-live \
  --exposure direct \
  --env "DSH_REPO=$HOME/Desktop/curiosity/agent-harness/deepseek-harness" \
  -- uv run --script /abs/path/to/sufe_mcp/mock/server.py --live
pi mcp list --json
```

若使用 `deepseek-harness` 的无头 CLI（`apps/cli/lib/bin.js headless --patch <overlay.yml> --json "<提问>"`），须在临时 overlay YAML 中同时将 `@deepseek-ai/dsh-credentials-local` 设为 `disabled: false`、将 `agent-preset-registry` 设为 `standard`，并插入 `@deepseek-ai/dsh-mcp-manager` 与 `mcp-server-sufe-live` 条目，无需修改桌面 profile。

## 目录结构与能力索引

| 文件 | 职责 |
| --- | --- |
| [metadata.py](metadata.py) | 统一文案与元信息层：集中维护 `CORPUS_META`、参数与工具描述、资源元信息、握手 `instructions` 与精简版 `reader_guide` 渲染，便于真实改造与文案调优。 |
| [catalog.py](catalog.py) | 纯数据契约层：`ToolCapability` 边界解析、日期校验、DOI 优先单页跨源去重与歧义键保护、元数据互补、标准分页 `outputSchema` 与返包。 |
| [server.py](server.py) | 极简 MCP stdio 服务入口，只暴露 3 个只读检索工具、握手 `instructions` 与 1 个纯中文《资料使用指南》资源，负责 SEP-1303 错参处理。 |
| [live.py](live.py) | `--live` 模式并发 JSONL 桥与有界并发控制（默认 2 路）、上游错误脱敏透传。 |
| [offline.py](offline.py) | 仅用于离线回归的模拟样本加载与检索（不向生产迁移）。 |
| [dsh_upstream.mjs](dsh_upstream.mjs) | 仅限本机 `dsh-v0.2.3-alpha.3` 验证用的 Node.js 临时桥接器（不向生产迁移）。 |
| [fixtures.json](fixtures.json) | 离线模式使用的虚构样本与来源目录，不含真实原文。 |
| [test_protocol.py](test_protocol.py) · [test_live.py](test_live.py) | 6 项高覆盖离线与替身上游黑盒及单元测试。 |

本参考实现保留生产 3 个只读工具名（`search_news`、`search_papers`、`search_thinktanks`）及既有只读注解（`readOnlyHint: true`、`destructiveHint: false`、`openWorldHint: false`），并仅暴露 1 个纯中文资源 `sufe://catalog/reader-guide`（`text/plain`，按当前授权生成，不含任何接口名或参数键）。

## 运行回归测试

在仓库根目录执行以下命令运行全部 6 项离线与替身上游测试。

```sh
python3 -m unittest discover -s mock -p 'test_*.py' -v
```

全部通过时，终端末尾输出 `Ran 6 tests` 与 `OK`。
