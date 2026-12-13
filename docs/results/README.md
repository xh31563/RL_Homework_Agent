# 精简实验数据

此目录适合随Git提交，不依赖本机完整`reports/`。全部阶段主结论见[总报告](../全部实验总结与结果分析-20261214.md)和[实验目录](../experiment-catalog.json)。

## 后期工具/A对局浏览

| 数据 | 内容 |
| --- | --- |
| [最新四组120场景](a-four-revised-30games-replay.html) | 95真终局、25未完成；A引用前批，三组新补跑 |
| [原八组240场景](eight-groups-30games-replay.html) | 211真终局、29未完成 |
| [修改A与旧A对照](a-revised-30games-replay.html) | 30场景，修改A含授权429恢复 |
| [原三组子集](three-groups-30games-replay.html) | 历史浏览页保留；完整八组见上方 |

这些HTML内嵌棋谱，不依赖服务器。后期JSON摘要位于上一级docs目录，逐项出处和哈希见实验目录。下方104盘是早期Memory证据包的范围，不是全部对局总数。

## 早期Memory精简证据

该部分机制和归因分析见[Memory实验总览](../Memory实验总览.md)。

| 数据 | 路径 |
| --- | --- |
| 索引与总数 | [index.json](index.json) |
| 五题开发各轮 | [development5.json](development5.json) |
| 带Skill原30题 | [skill30](skill30/summary.json) |
| 无Skill原30题 | [no_skill30](no_skill30/summary.json) |
| 初始核心无Memory补测 | [initial_without_memory30](initial_without_memory30/summary.json) |
| Gomocup30题两种外部预算 | [主评分](gomocup30/summary.json)、[4倍复核](gomocup30/summary_deep.json) |
| 计划记忆三种决策预算 | [plan_search30](plan_search30/comparison.json) |
| 15训练＋30在线对局 | [online45](online45/final_results.json) |
| 首轮低节点四组 | [four_way_low_nodes](four_way_low_nodes/final_results.json) |
| 有效搜索校准后四组 | [four_way_calibrated](four_way_calibrated/final_results.json) |
| 对手搜索质量与校准 | [90次有效性检查](calibration/quality_results.json)、[3盘校准与选择](calibration/selection.json) |
| 相同最终提示产生不同答案 | [第1对](four_way_calibrated/same_prompt_case01.json)、[第7对](four_way_calibrated/same_prompt_case07.json) |
| 记忆快照 | [59条训练计划](memories/training_v015.json)、[118条在线最终库](memories/online_v030.json)、[373条旧计划](memories/legacy_plans373.json)、[15份整局复盘](memories/whole_training15.json) |
| 104盘精简棋谱 | 各完整对局目录下`games_compact.json`，额外校准在[此处](calibration/pilot_games_compact.json) |
| 下载后离线看棋谱 | [replay.html](replay.html)；浏览器打开，不触发模型或网络请求 |
| 哈希清单与原始来源 | [manifest.json](manifest.json)、[source_games.json](source_games.json) |

每份导出保留对应原始来源哈希，发布副本另有导出哈希；机器绝对路径已在副本中替换。完整API请求、内部思考、研发对话、下载的引擎及模型、临时日志不在本包。`games_compact.json`中的公开理由保留原文，不代表已被棋理验证。

协议是历史文件，早期配置变更需结合相同目录的补充设置与总览解释。特别是在线45盘实验正式关闭内部thinking；“8倍”指代理本地每候选节点上限，不是内部推理时间或保证完成的深度。

离线验证：

```bash
cd AGE_Gomoku
python3 -m benchmarks.memory.export_review --verify
```

完整原始归档不随本包提供，因此这里能验证导出一致性、棋谱合法终局与统计，不能重新审计未取得的所有原始请求。详见[提交与复现](../提交与复现.md)。
