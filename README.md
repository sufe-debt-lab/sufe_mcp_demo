# 情报中心 MCP

本仓库包含上海财经大学智能情报中心 MCP 的研究资料与演示说明、生产现状诊断、本地参考实现（[mock/](mock/)，v2.2.0）、服务端改造规范以及客户端接入指南。

## 文档导航

| 主题 | 文档 | 内容说明 |
| --- | --- | --- |
| 研究资料与效果演示 | [研究资料说明与效果演示](docs/01-research-guide-and-demo.md) | 可用资料范围、五类研究痛点、五道现场演示提问和引用核对边界。 |
| 生产现状与问题诊断 | [生产现状与问题诊断](docs/02-server-current-state.md) | 生产 `intelligence-center 1.0.0` 契约、OAuth 回调白名单、宿主 PTC 退化原因与五类数据短板。 |
| 服务端改造规范 | [服务端改造规范与验收清单](docs/03-server-improvement-spec.md) | 沿用现有 3 接口的第一阶段分批落地清单、源码映射、可核验验收条件及第二阶段规划。 |
| 验收基准与实测结果 | [验收基准与多模型实测](docs/04-evaluation-summary.md) | 端到端验收标准、当前版本双宿主多模型实测矩阵、硬边界归因与离线回归测试命令。 |
| 本地参考实现 | [本地参考实现操作手册](mock/README.md) | DSH 与 `pi` 挂载 `sufe-live` 的步骤、跨机环境变量配置、目录索引与测试命令。 |
| 客户端接入与排障 | [MCP 接入指南](docs/guides/MCP接入指南.md) · [curl 手工联调附录](docs/guides/MCP手工联调.md) | 各宿主配置步骤、OAuth 流程、回调申请方式与手工排障脚本。 |
| 生产输入约束快照 | [生产工具输入快照](docs/evidence/sufe-tools-list-input-schema.json) | 生产 `intelligence-center 1.0.0` 三个只读工具的原始 `tools/list` 定义。 |

## 快速运行

在仓库根目录执行以下命令启动本地参考服务或运行回归测试。

```sh
# 1. 启动离线模拟样本（stdio）
uv run --script mock/server.py

# 2. 复用本机 DSH 授权转发真实生产查询
uv run --script mock/server.py --live

# 3. 运行离线与替身上游回归测试
python3 -m unittest discover -s mock -p 'test_*.py' -v
```
