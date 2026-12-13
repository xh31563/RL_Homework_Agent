# 工具与 A 实验入口索引

完整条件、结果和原因见[总报告](../../../docs/全部实验总结与结果分析-20261214.md)；架构和版本见[代码说明](../../../docs/代码结构与版本说明-20261214.md)。从 `AGE_Gomoku/` 运行 `python -m benchmarks.tool_planning.<模块>`。

## 优先使用的只读入口

```bash
python -m benchmarks.tool_planning.catalog list
python -m benchmarks.tool_planning.catalog show G90
python -m benchmarks.tool_planning.catalog verify
```

校验25项阶段证据和43份原始A源码的SHA256；它检查文件完整性，不代替实验语义审计。无网络、无模型、无输出文件。具体批次审计器需要本地完整 `reports/`；缺失时不要调用线上运行器补齐。

## 各阶段运行器与审计器

| 阶段 | 运行/构建模块 | 审计/结果模块 |
| --- | --- | --- |
| T00/T01，首版工具 | `play`、`compare_live` | `audit_live` |
| A01，原A＋真实MCP | `compare_a_mcp` | `audit_a_mcp` |
| A02/A03，简洁证据/复核 | `repair_evidence` | `audit_repair_evidence`、`diagnose_a_rapfi` |
| A04/A05，目标核验 | `fixed_a_mcp` | `audit_objective_fix`、`audit_fixed_live` |
| H50，自然走法八组 | `hard50_select`、`hard50_run`、`hard50_score` | `hard50_audit` |
| G240，原八组对局 | `eight_games` | `eight_progress`、`eight_audit` |
| D02/D03，负局诊断 | 无新模型运行 | `audit_skill_games`、`audit_tool_games` |
| E1，严格版 | `evidence_revision` | `evidence_revision_audit` |
| E2，软版 | `evidence_revision_v2` | `evidence_revision_v2_audit` |
| G30，修改A | `a_revised_games` | `a_revised_games_audit`、`a_revised_games_report` |
| G90，补三组 | `a_four_revised_games` | `a_four_revised_games_audit`、`a_four_revised_games_report` |
| 旧对局离线浏览 | 无模型运行 | `export_three_games`（支持全部八组） |

`report`/`score`/`export`可能生成文件；`audit`在首次无审计结果时也可能写入审计文件，不会改原始落子。`run`会产生付费模型请求。`prepare`只是冻结输入，不能算模型实验完成。在线命令先看 `--help` 与对应阶段文档，不用旧默认路径直接启动新批次。

## 当前策略与历史策略

- 原版最终复核：冻结A和旧运行器保留。
- 严格版：`evidence_revision`＋`src.tools.conflict_server`，有反驳线及加深结果硬门槛。
- 软版：`evidence_revision_v2`＋`src.tools.evidence_policy`＋`src.tools.soft_conflict_server`，保留比较，取消硬否决。
- 最新整局：`a_four_revised_games`使用 `src.tools.game_evidence_policy`，增加一步胜负的终局排序。A基线引用G30，未再新跑A。
- 目标题：`fixed_a_mcp`会约束目标合格集，与自然走法/整局不可混用成绩。

这些运行器存在明确历史依赖和相互导入，因此整理时保留名称和目录，不移动“旧代码”。每批 `source_manifest.json`、`protocol.json`、`schedule/questions.json`决定该批精确输入。reference目录是原始A源码备份，不代替各批冻结的运行器与工具版本。
