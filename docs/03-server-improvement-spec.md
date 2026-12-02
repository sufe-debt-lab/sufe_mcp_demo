# 情报中心 MCP 服务端改造规范与验收清单

本文给出上海财经大学智能情报中心 MCP 的分阶段改造规范、可核验的验收标准以及本地参考实现映射。生产现状与实测依据分别见 [生产现状与问题诊断](02-server-current-state.md) 和 [验收基准与多模型实测](04-evaluation-summary.md)。

## 总体策略与职责边界

服务端改造分两个阶段推进：

- **第一阶段（零数据库改动）**：保持现有 3 个只读检索工具不变（`search_news`、`search_papers`、`search_thinktanks`），只升级协议元信息、传统分页返包、单页去重、能力说明与错误格式。本地参考实现按单一职责拆为两层：[mock/metadata.py](../mock/metadata.py) 集中维护工具/字段/资源文案与 `instructions`/`reader_guide`，[mock/catalog.py](../mock/catalog.py) 负责能力解析、日期校验、单页去重与标准分页返包（离线假数据隔离在 [mock/offline.py](../mock/offline.py)）。
- **第二阶段（网关与后端配合）**：先解除 OAuth 通用接入阻塞，再补齐新闻主题词、后端全局去重与证据边界字段，最后按需求扩展 3 类只读新接口。

架构边界须保持清晰：

- **底层 MCP 服务端只提供结构化分页数据与客观能力说明**。不要在检索返包中注入自然语言 `notes`、样板 `provenance` 或针对特定提问的答题模板，不要硬编码正则地名判断或代写段落工具，也不要暴露无收益的 Prompts、观察型来源缓存与机器目录 JSON。
- **宿主可见通道决定了元信息写法**。跨宿主稳定送达模型的只有 `tools/list` 的工具 `description` 与 `inputSchema`；部分宿主（如 DSH）仅将 `outputSchema` 用于本地输出校验而不发送给模型，部分宿主（如 `pi direct`）不注入握手 `instructions`。因此，核心筛选限制与单页去重计数口径必须写入工具 `description`。
- **成稿格式、方法严谨度复核、引链渲染校验与研究工具收口属于上层宿主或工作流职责**，不在底层数据接口层做提示词兜底。

## 第一阶段：沿用三个现有接口的分批改造清单

结合多轮实测与跨宿主验证，第一阶段分为两批上线。详细验收标准与实测矩阵见 [验收基准与多模型实测](04-evaluation-summary.md)。

### 第一批：已有明确实测收益，优先上线

1. **工具元信息、输入描述与 `outputSchema`**。
   - **改动内容**：在启动边界将上游工具定义一次性解析为能力模型，保留原 3 个工具名、全部输入约束（`minimum`、`maximum`、`maxLength`、`additionalProperties: false`）及生产既有只读注解（`readOnlyHint: true`、`destructiveHint: false`、`openWorldHint: false`）。补齐 `idempotentHint: true`、中文 `title`、按实际输入字段动态生成的 `description`（含单页去重与原始总数的计数口径及《资料使用指南》指针）、每个参数的中文说明，以及字段说明完整的 `outputSchema`（含 `total`、`page`、`size`、`hasMore`、`duplicatesMerged`、`items`）。
   - **参考实现**：[mock/metadata.py](../mock/metadata.py)（`CORPUS_META`、`FIELD_DESCRIPTIONS`、`TOOL_GUIDE_POINTER`、`tool_description`）、[mock/catalog.py](../mock/catalog.py)（`ToolCapability`、`parse_capabilities`、`enrich_input_schema`、`build_output_schema`）、[mock/server.py](../mock/server.py)。
   - **验收条件**：`tools/list` 返回的 3 个工具与 [生产输入快照](evidence/sufe-tools-list-input-schema.json) 相比无约束缺失；`openWorldHint` 保持 `false`；每个工具 `description` 明确单页去重口径；所有成功返回体的 `structuredContent` 通过 `Draft202012Validator(outputSchema)` 校验。

2. **按当前权限动态生成的纯中文握手 `instructions`**。
   - **改动内容**：在 `initialize.result.instructions` 中按当前授权可见工具与真实输入字段动态生成通用、客观的纯中文说明，不含工具名、参数键或针对特定场景的答题模板。说明覆盖开放资料范围、筛选口径（明确新闻支持发表时间、国家或地区与已知来源，暂不支持主题词）、网页端专属模块与“仅返回题录与摘要、不臆测未披露信息”的通用原则。
   - **参考实现**：[mock/metadata.py](../mock/metadata.py)（`capability_summary`、`instructions`）。
   - **验收条件**：仅授论文权限、新闻加论文权限、全量权限三种账号握手返回的 `instructions` 均不包含无权工具名称、英文参数键或特定课题过拟合话术。

3. **传统标准分页返包与 `hasMore` 布尔字段**。
   - **改动内容**：查询接口按传统结构化 API 方式返回，不夹带自然语言 `notes`、样板 `provenance` 或语义拼装。在兼容原 `items`、`total`、`page`、`size` 的基础上，新增 `appliedFilters`、`hasMore` 与 `duplicatesMerged`，同时写入 `structuredContent` 和 `content` 文本 JSON，保持上游单条记录字段不被强行注入冗余属性。本地代理层仅能复写入参并确认上游返回的 `page` 与 `size`；生产服务端落地时须由查询层回显真实生效筛选条件。
   - **参考实现**：[mock/catalog.py](../mock/catalog.py)（`build_result_envelope`、`build_applied_filters`）。
   - **验收条件**：成功返包严格只含 `appliedFilters`、`total`、`page`、`size`、`hasMore`、`duplicatesMerged`、`items` 七个顶层字段且通过 `outputSchema` 校验；`hasMore` 在 `page > 0` 且 `size > 0` 时严格等于 `(page - 1) * size + len(raw_items) < total`。

4. **DOI 优先的单页跨源去重与元数据互补**。
   - **改动内容**：返回当前页前，先预扫描统计每个 `(title, venue)` 下出现的不同非空 DOI，若出现 2 个及以上不同 DOI 则将该键标记为歧义键，确保任意输入顺序下都不把无 DOI 记录误并进冲突组。随后按规范化 `doi` 合并重复记录，缺少 DOI 时仅在标题与期刊、机构或来源均非空且非歧义的情况下保守合并；缺来源的通用标题不强并。保留信息最完整的一条为主记录，补齐次记录中主记录缺失的非冲突字段，其余有效原链写入 `alternateUrls`。
   - **参考实现**：[mock/catalog.py](../mock/catalog.py)（`deduplicate_items`、`_merge_duplicate`）。
   - **验收条件**：单元测试覆盖同 DOI 合并、冲突 DOI 与歧义键全部 6 种排列顺序无关、缺来源通用标题不合并、主次互补字段不丢失四类用例并全部通过。

5. **SEP-1303 可修正错参**。
   - **改动内容**：已知工具的参数校验失败（非法日期、起止倒置、`size` 越界、新闻未开放 `keyword` 时误传 `keyword`）统一返回 `CallToolResult(isError=true)`，列出错误字段、允许参数清单与合法示例；未知工具调用按协议返回 JSON-RPC `-32602`。
   - **参考实现**：[mock/catalog.py](../mock/catalog.py)（`validate_datetime_range`）、[mock/server.py](../mock/server.py)（`call_tool`）。
   - **验收条件**：向已知工具传入非法参数时返回 `isError: true` 且响应不含 `structuredContent`；错误信息明确指出错参字段与合法格式。

### 第二批：灰度辅助能力，按宿主特性逐步启用

6. **纯中文《资料使用指南》精简资源与空模板列表（`sufe://catalog/reader-guide`）**。
   - **改动内容**：仅暴露 1 个按当前授权动态生成的 `text/plain` 资源，客观说明开放资料范围、各库字段与数据边界、未接入的网页模块及通用检索说明，不含接口名、参数键或针对特定课题的搭配脚本；同时实现 `resources/templates/list` 返回空集合 `[]`，消除客户端并行探测资源模板时的 `-32601 Method not found` 报错。
   - **参考实现**：[mock/metadata.py](../mock/metadata.py)（`READER_GUIDE_RESOURCE`、`reader_guide`）、[mock/server.py](../mock/server.py)（`list_resources`、`list_resource_templates`、`read_resource`）。
   - **验收条件**：`resources/list` 仅返回 `sufe://catalog/reader-guide`；`resources/templates/list` 返回 `{"resourceTemplates": []}`；无 `search_thinktanks` 权限时指南不提及智库；响应全文不含英文参数名。

> 接入方式说明。普通研究员与其他 MCP 宿主应按 [MCP 接入指南](guides/MCP接入指南.md) 直接连接生产远程地址，无需安装 DeepSeek Harness。本地 [mock/dsh_upstream.mjs](../mock/dsh_upstream.mjs) 仅为本机研发验证临时桥，不向生产迁移。

---

## 第二阶段：通用接入、后端数据质量与只读新接口

### P0：OAuth 通用接入升级

1. **启用正式 HTTPS 域名**。替代裸 IP `https://106.14.197.115/mcp`，保证证书、受保护资源元数据 `resource`、授权服务器 `issuer` 与令牌受众保持一致映射，消除托管平台对裸 IP 的兼容问题。迁移时不能把旧 URL 的令牌直接当作新资源的令牌。
2. **支持原生客户端 loopback 临时端口与标准注册**。对原生桌面和 CLI 客户端按 RFC 8252 §7.3 允许 `127.0.0.1` 与 `[::1]` 临时端口（仍严格校验 scheme、主机和路径），Web HTTPS 回调保持精确匹配。优先评估支持 CIMD（做好 SSRF 防护与 `client_id` 校验），同时兼容已有预注册和受控 DCR。
3. **验收条件**：至少一个使用临时 loopback 端口的桌面或 CLI 客户端与一个使用 HTTPS 回调的 Web 客户端，均从同一 MCP URL 完成发现、注册或复用 ID、浏览器授权、列出工具、查询、刷新与撤销，且未登记的公网回调被拒绝。

### P1：现有三个接口的后端数据质量升级（按实测影响排序）

| 优先级 | 改造项 | 解决的根因 | 验收条件 |
| --- | --- | --- | --- |
| 1 | `search_news` 增加可选 `keyword` | 单日 597 条新闻无主题索引，迫使模型连翻 12–30 页，拉长上下文并诱发 32 位原文链接转写漂移 | 传入 `keyword` 可按标题或正文召回相关报道；`tools/list` 暴露该字段后，能力说明自动切换为支持主题词。 |
| 2 | 检索与入库层全局跨源去重 | 学术论文 30%–50% 跨平台重复导致第一阶段单页去重存在“原始 `total` vs 当页去重 `items`”两套计数口径，挤占分页且易被误读 | 同一论文返回稳定作品标识并聚合 `alternateUrls`；`total` 为去重后真实篇数；跨非空页翻页不重复返回同一作品。 |
| 3 | 补齐证据边界字段与摘要扩容 | 智库 200 字截断无法支撑定量引用，且券商研报与评级观点混排缺少机构类型 | 每条记录返回结构化摘要状态（完整、截断、缺失或未知）；智库与评级报告返回发布者与机构类型，允许未知。 |
| 4 | 返回真实 `sourceId` 与权威来源目录 | 已有 `sourceId` 入参但缺少合法编号查询入口 | 检索结果携带真实 `sourceId`；后端提供按权限生成的来源目录，任选来源编号均可检索到对应记录。 |
| 5 | 查询层回显生效筛选与排序切换 | 代理层复写入参与后端实际执行口径可能脱节 | `appliedFilters` 由查询层回显真实生效的时间、来源地区与排序；支持 `sort: "relevance" \| "publishTime"`，并区分媒体地区与事件发生地。 |

### P2：金融债务研究只读新接口

在第一阶段与 P0、P1 稳定后，按需将网页端已有数据模块开放为以下 3 类只读接口。

| 候选接口 | 研究场景 | 设计要点与验收条件 |
| --- | --- | --- |
| `get_record` 或持久化 `sufe://records/{kind}/{id}` | 查看智库报告完整正文、论文完整元信息，突破列表摘要截断 | 复用现有 `news:read`、`papers:read`、`thinktanks:read` 权限；支持跨会话稳定读取；明确区分无权限、记录不存在与正文为空。 |
| `search_intl_orgs` | 检索 IMF、World Bank、BIS、OECD 主权债与全球财政报告 | 参数风格与 `search_papers` 保持一致，返回机构名、发表日期、摘要与原文链接。 |
| `query_macro_indicators` | 核对 CPI、财政收支、政府债务率等官方宏观时间序列 | 结构化返回指标名、时间序列、单位、频率（月、季或年）与基期，不将统计表混入新闻文本。 |
