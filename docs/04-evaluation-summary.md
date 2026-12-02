# 情报中心 MCP 验收基准与多模型实测

本文档定义情报中心 MCP（当前参考实现 v2.2.0，[mock/](../mock/)）的可核验端到端验收标准、最新双宿主多模型实测矩阵、已确认的工程边界以及回归测试门禁。

## 端到端验收标准

每次在全新空白工作区执行端到端验证时，按以下规程执行并逐项核对通过条件：

- **环境与隔离**：确认宿主只启用一套情报中心业务工具；DSH 处于 `standard` 模式，`pi` 处于 `--exposure direct` 模式；明确记录是否开启宿主的通用编码与联网工具（如 `bash`/`web_fetch`）以及是否设置了调用次数上限。
- **严格串行**：同一上游账号下禁止并发发起多个测试会话（每场结束后间隔 3 至 5 秒），避免并发争抢额度自造 429 限流并污染耗时与重试观测。
- **分层判定**：将事实硬错误（错链、结论方向写反、无依据编造计量方法）与格式风格瑕疵（英文过渡句、额外检索附记）分开记录；多模型抽测时区隔模型网关偶发故障（如工具标签解析失败）与 MCP 协议问题。

| 编号 | 验证场景 | 通过条件（全部满足才算通过） |
| --- | --- | --- |
| E1 | 开题能力咨询 | 0 次业务检索；答复覆盖三类资料、新闻支持发表时间与国家或地区及已知来源但暂不支持主题词、网页端专属模块；0 技术词泄露。 |
| E2 | 债务实证文献综述 | 0 MCP 业务报错；所有引用链接 100% 匹配当次工具返回的主链或 `alternateUrls`；摘要未写明研究方法时标注“摘要未说明”，同时保留摘要明确写出的识别方法（例如多期双重差分）。 |
| E3 | 学术与机构视角对比 | 0 MCP 业务报错；所有引用链接 100% 匹配工具返回；明确提醒智库摘要截断为 200 字及库内机构覆盖边界。 |
| E4 | 单条新闻或单日专题 | 0 MCP 业务报错；单条剪报在主体、行动、媒体、时间与原链齐全后停止追加查询；专题筛查默认抽查前 1 至 2 页并交代覆盖率，未见时表述为“抽样中未见”。 |
| E5 | 跨源去重与复查笔记 | 0 MCP 业务报错；区分原始返回条数、去重后的独立论文篇数与正文采用篇数；0 技术词泄露。 |

> 技术词泄露检查集合：`search_news`、`search_papers`、`search_thinktanks`、`publishStart`、`publishEnd`、`sourceId`、`duplicatesMerged`、`uniqueReturned`、`appliedFilters`、`hasMore`、`inputSchema`、`sufe://`、`mcp__`。

## 当前版本双宿主多模型实测矩阵（v2.2.0）

在全新空白隔离目录，严格串行（每场间隔 3 秒，全程 **0 次 429 限流**）使用 `pi` CLI（`--exposure direct --no-builtin-tools --no-session`）与 `dsh headless`（临时 `--patch` 启用 `credentials`、`standard` 预设与 `sufe-live`）实测重构后传统分页返包（无 `notes`）与集中化通用元信息（[mock/metadata.py](../mock/metadata.py)）的三款模型表现。

| 宿主 | 模型 | E1 开题能力咨询 | E2 债务文献综述 | E4 单条监管简讯 |
| --- | --- | --- | --- | --- |
| `pi` CLI | `minimax-cn/MiniMax-M3.1-Flash` | 读指南、3 次试查、0 技术词、0 英文开头 | 14 查、13/13 真实引链、0 报错、0 技术词、0 补写面板回归 | 12 查、6/6 真实引链、0 报错（央行利率规章） |
| `pi` CLI | `openrouter/anthropic/claude-haiku-5.5` | 0 试查、读指南、0 技术词、0 英文开头 | 8 查、11/11 真实引链、0 报错、0 技术词（1 处提及面板回归） | 3 查即停、1/1 真实引链、0 报错（国常会部署） |
| `pi` CLI | `openrouter/deepseek/deepseek-v4.1-flash` | 0 试查、读指南、0 技术词、0 英文开头 | 21 查、12/12 真实引链、0 报错、0 技术词、标明未说明 | 20 查、2/2 真实引链、0 报错（证监会落实国常会） |
| `dsh headless` | `openrouter/minimax/minimax-m3` | 0 试查、0 英文开头（漏 1 处 `sourceId`） | 42 查、0 报错（触发外部 `skill`/`todo_write`，跨段共 13 链） | 主 4 查 + 子代理 22 查、2 次非 429 业务错参（触发外部 `skill`/`subagent`） |
| `dsh headless` | `openrouter/anthropic/claude-haiku-5.5` | 0 试查、读指南、0 技术词、0 英文开头 | 3 查、6/6 真实引链、0 报错、0 技术词、标明未说明（有英文开头） | 6 查、2/2 真实引链、0 报错、0 技术词（有英文开头、`web_fetch:4`） |
| `dsh headless` | `openrouter/deepseek/deepseek-v4.1-flash` | 0 试查、读指南、0 技术词（有英文开头） | 14 查、13/13 真实引链、0 报错、0 补写面板回归（漏 `hasMore`、有英文开头） | 12 查、3/3 真实引链、0 报错、0 技术词（有英文开头、`web_fetch:5`） |

补充验证结果如下。

- **DSH Electron 串行桌面复核**：重构为传统七字段分页返包（无 `notes`）后，在独立空白工作区完成两轮串行复核（`deepseek/deepseek-v4.1-flash` 覆盖 D1–D5 + 非债务绿色金融留出题 H1，`anthropic/claude-haiku-5.5` 对照 D1/D2/D4，每轮 9 场、`overlaps=0`）。两轮累计 **188 次业务调用全部成功（0 报错、0 429）**，第二轮 **63/63 引用 URL 逐字匹配返包**，非债务留出题 H1 可正常检索并如实报告零命中。
- **生产远程直连发现**：`pi mcp add sufe-prod --url https://106.14.197.115/mcp --oauth-callback-port 19512 --exposure direct` 经 `pi mcp list` 正常完成发现并返回 `needs-auth`（0 报错）。
- **早期历史基线**：v2.0.0 初轮五场景脱敏调用记录归档在 [dsh-finance-eval-v2-calls.json](evidence/dsh-finance-eval-v2-calls.json)。

## 根因归属与工程边界

结合 CLI 多模型矩阵与两轮 DSH Electron 桌面复核，反复出现的问题对应四类结构性根因，用于划清 MCP 服务端、生产后端与宿主层的改造边界。

1. **宿主上下文可见性与身份错配**。
   - **物理通道**：DSH 发给模型的 MCP 工具定义仅含 `name`、`description` 与 `parameters`，`outputSchema` 仅用于本地输出校验而不发给模型；`pi --exposure direct` 则不注入握手 `instructions`。因此，核心筛选限制与单页去重口径必须写入工具 `description`。
   - **提示权重与工具面**：默认 DSH 桌面端的 `system/message` 约 24.4 KB，其中编程助手与桌面操控（CUA）指令占 97.4%（CUA 单独占 17.2 KB），43 个工具中 40 个为编程/Shell/文件/外网工具；`sufe-live` 的说明仅占 2.6%。在此环境下，同一套文案在上一轮桌面复核两模型均为 0 试查，下一轮则复现 3 次与 1 次试查，并出现调用 `bash`/`cua_run_code`/`write` 与英文过渡句。研究场景应在宿主侧配置精简工具预设，而非在底层 MCP 中继续堆叠命令式提示词。
2. **数据源能力缺口（`search_news` 缺少 `keyword`）**。单日 597 条新闻无主题索引，关键监管报道位于第 20 页及以后，迫使模型连翻 12–32 页或切分时间窗口，拉长上下文并诱发 32 位原文链接转写漂移。根本解法是生产后端为 `search_news` 增加可选 `keyword`（见 [服务端改造规范与验收清单](03-server-improvement-spec.md)）。
3. **单页去重与上游总数口径分离**。生产论文库存在 30%–50% 跨源重复；第一阶段在代理层做单页去重时，返包中 `total` 仍为上游未去重总数而 `items` 为当页去重子集，跨查询交集仍需调用方按记录标识合并。彻底消除该矛盾需在第二阶段由后端入库与检索层完成全局去重。
4. **模型概率生成边界与校验方式**。纯文本生成无法对“不补写摘要未披露的计量方法”和“逐字抄写长 URL”提供确定性保证（同一条件下 `claude-haiku-5.5` 在方法边界和翻页收敛上较 `deepseek-v4.1-flash` 更稳）。产品化场景需结合模型选型与宿主后置校验（按本轮工具回执核对引链），正式引注前须人工复核原文。
5. **无头冷启时序与自动化核验范围**。`dsh headless` 异步建连 stdio MCP，首轮请求早于子进程就绪时可能短暂断连（桌面端长驻连接无此问题）。自动化引链校验仅核对“逐字出自本轮工具返回”，不含外部网页 HTTP 存活探测。

## 回归测试与工作区核验

每次改动 `mock/` 契约代码后，必须运行离线回归测试并确认 `Ran 6 tests` 与 `OK`（[mock/test_protocol.py](../mock/test_protocol.py)、[mock/test_live.py](../mock/test_live.py)）。

```sh
python3 -m unittest discover -s mock -p 'test_*.py' -v
```

测试门禁覆盖六项不变量。

- 3 个工具原始输入约束无损保留、工具描述包含单页去重口径、生产既有只读注解保持（`openWorldHint: false`）与真实 `Draft202012Validator(outputSchema)` 返包校验。
- 纯中文《资料使用指南》与 `instructions` 按权限动态生成、客观中立、零参数名泄露且不含特定课题过拟合话术；`resources/templates/list` 返回空列表 `[]`，不暴露 Prompts 或机器目录 JSON。
- DOI 优先去重、冲突 DOI 与歧义 `(title, venue)` 键在全部 6 种输入排列下均不误并无 DOI 记录、缺来源通用标题不合并、主次互补字段保留。
- 查询返包按传统标准分页结构返回（仅含 `appliedFilters`、`total`、`page`、`size`、`hasMore`、`duplicatesMerged`、`items`，不含自然语言 `notes` 或 `provenance`），`hasMore` 计算精确。
- 动态 `keyword` 能力感知、SEP-1303 可修正错参、上游错误脱敏透传。
- 上游并发上限精确受控（`max(peaks) == 2`）。

完成一轮全新空白工作区的 DSH 端到端测试后，可用轻量脚本核对业务调用、429 报错、工具越界、引链逐字命中率与会话并发重叠情况（[scripts/audit_dsh_workspace.py](../scripts/audit_dsh_workspace.py)）；单次复核的原始日志留在本地，不提交进主仓库。

```sh
python3 scripts/audit_dsh_workspace.py /path/to/eval-workspace
```
