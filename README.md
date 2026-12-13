# RL Homework Agent：五子棋 Agent Harness

《深度强化学习》26Fall课程项目，包含棋盘感知、局部推演、Skill、跨局Memory与Rapfi/MCP工具实验。本轮代码、实验结果与分析已由用户核验通过，纳入本次发布。

| 阅读入口 | 内容 |
| --- | --- |
| [全部实验总结与分析](docs/全部实验总结与结果分析-20261214.md) | Memory至最新四组整局；条件、结果、逐轮修改、原因与限制 |
| [代码结构与版本](docs/代码结构与版本说明-20261214.md) | main、原始A、严格/软核验、运行器及复现边界 |
| [核验与待提交清单](docs/核验与待提交清单-20261214.md) | 本地检查结果、计划上传内容、保留问题 |
| [实验目录](docs/experiment-catalog.json) | 25项阶段的证据、哈希和文档 |
| [全部历史文档](docs/README.md) | 逐轮记录及诊断 |
| [工具接口](AGE_Gomoku/src/tools/README.md) / [实验入口](AGE_Gomoku/benchmarks/tool_planning/README.md) | Python、CLI、MCP及审计入口 |

最新四组共用30个开局/执子场景，A引用前批，另三组新补跑：

| 配置 | 胜 | 和 | 负 | 未完成 |
| --- | ---: | ---: | ---: | ---: |
| 修改A | 9 | 0 | 18 | 3 |
| A＋工具 | 23 | 0 | 3 | 4 |
| A＋Skill | 7 | 0 | 14 | 9 |
| A＋Memory | 8 | 1 | 12 | 9 |

95真实终局、25未完成。固定depth1 Rapfi诊断对手，不代表官方Gomocup比赛强度。工具表现改善明显；Skill/Memory尚无稳定收益证据。完整条件及配对分析见总报告。

离线棋谱：[最新四组120场景](docs/results/a-four-revised-30games-replay.html)、[旧八组240场景](docs/results/eight-groups-30games-replay.html)、[早期Memory对局](docs/results/replay.html)。下载后用浏览器打开；GitHub文件页显示源码。

## 目录

```text
AGE_Gomoku/src/                     核心、Memory、Skill和工具
AGE_Gomoku/reference/               原始A参考源码与SHA256
AGE_Gomoku/benchmarks/              构建、运行、审计和导出
AGE_Gomoku/tests/                   离线检查
AGE_Gomoku/reports/                 完整本地归档，不提交
docs/                              分析、精简证据和棋谱
RL26Fall_final_project/             原课程材料
agent-trajectories/                 本地脱敏研发轨迹，不提交
```

## 离线检查

从 `AGE_Gomoku/` 运行，不需要模型凭据：

```bash
python3 -m benchmarks.tool_planning.catalog verify
python3 -m unittest discover -s tests -v
python3 -m benchmarks.memory.export_review --verify
```

完整MCP测试使用Python3.10+，依赖见 `AGE_Gomoku/requirements-mcp.txt`。本机 `.venv` 为Python3.12、MCP1.28.1。无完整原始归档或可选依赖时，相关测试会明确跳过。在线实验另需模型服务、Rapfi资产及每批冻结输入；不能承诺新检出后一条命令逐字复现模型输出。
