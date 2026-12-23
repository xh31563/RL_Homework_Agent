# Exp 2 真实模型全局分层消融（2026-12-23）

2026-12-23 使用 DeepSeek Flash 完成六组单题试跑。本批 B30 落盘 **180/180** 个题次，其中 **180** 个合法且无评测错误。计划对局落盘 **60/60** 个槽位，**37/60** 盘完赛。

全量运行用时 30 分 47 秒，入口退出码为 `1`，汇总状态为 `incomplete`。

[全量冻结协议](full/protocol.json) · [机器核验及失败记录](full-verification.json)

[入口汇总](full/summary.json)

## 单题链路验收

`gc26_ext_diagonal_pressure_11` 的精确答案为 H2、J4、L6，可接受答案集没有额外落点。默认沙箱首跑在 DeepSeek 域名 DNS 解析阶段失败，六个失败记录已保留。直连重试的六条记录属于试跑，主表从新批次独立计数。

| 组别 | 落点 | 合法 | 精确／可接受命中 | 逻辑调用 | 输入 Token | 输出 Token | 用时（秒） |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: |
| M0 | H6 | 是 | 0 / 0 | 2 | 870 | 12 | 1.7 |
| M1 | H6 | 是 | 0 / 0 | 3 | 1,323 | 18 | 1.9 |
| M2 | G8 | 是 | 0 / 0 | 2 | 11,725 | 175 | 3.4 |
| M3 | G8 | 是 | 0 / 0 | 2 | 13,727 | 173 | 3.8 |
| M4 | G8 | 是 | 0 / 0 | 2 | 16,413 | 188 | 3.6 |
| M5 | G8 | 是 | 0 / 0 | 2 | 16,414 | 192 | 3.9 |

M2–M5 开齐 A 的五项增强，并记录到增强推演。M3 路由 `diagonal_awareness` 和 `urgent_defense`，该题无强制胜证明输出。M4/M5 均命中一条局部计划和一条整局复盘。M5 的审计为 `outside_defense`，规则保留原选 G8。

[沙箱首跑失败](pilot/summary.json) · [直连试跑](pilot-retry/summary.json) · [试跑复核](pilot-verification.json)

## 冻结配置

在 `main@835c4f4` 上运行未提交的独立整合工作树，A 基于 `3f089cc`，B 交付为 `5d364ee`，C 为 `83c9fac`，D 为 `35bdfe5`。开跑前后均核对 30 个运行源码和 10 个全量输入的 SHA-256。模型 `deepseek-flash`，温度 0，关闭 thinking，JSON Object，最多输出 1,200 Token。残局半径 1、整盘半径 2。模型接收盘面与候选点。六组均清空题面目标字段，裁判使用冻结答案评分。

M2–M5 共用 A 的上下文复用、证据约束复核、增强感知、威胁感知推演和自适应预算，继续推演节点数 112、最多 12 半手。M3 起动态路由最多两张 B 技能卡，同时启用 B 强制胜证明。M4/M5 均只读 C 的 59 条局部计划和 15 份整局复盘。M4→M5 唯一有效配置差异是急防规则包装，参数为 3 次准备搜索、7 半手和 4 个额外候选。

B30 共 30 道历史题，六组题序一致。五档对手各用种子 26051 执黑和执白各一盘，每组 10 个计划槽位。B30 与 C 的 15 盘记忆来源组成 450 对题目与棋谱，其中 94 对的来源棋谱短于题面。对其余 356 对同手数、同石色盘面检查八种旋转和镜像，重合为 0。

[B30 冻结题单](../gated-proof-search/b30-holdout.json) · [记忆来源查重](memory-overlap.json) · [冻结的急防规则](../urgent-defense-evolution/version_lock.json) · [文件校验值](SHA256SUMS)

### 输入来源与复跑边界

[冻结协议](full/protocol.json)记录 30 个运行源码及 10 个正式输入的 SHA-256。题单与规则位于本仓库成员 D 的既有归档。记忆使用基线中的两份 C 快照，技能使用 `AGE_Gomoku/src/skills/library_tactical_v3/` 中和协议指纹一致的六张卡。[局部计划快照](https://github.com/xh31563/RL_Homework_Agent/blob/835c4f4/docs/results/memories/training_v015.json) · [整局复盘快照](https://github.com/xh31563/RL_Homework_Agent/blob/835c4f4/docs/results/memories/whole_training15.json)

正式运行使用整合工作树中的 `src.arena.course_ablation`。从与协议源码及输入指纹一致的整合工作树内的 `AGE_Gomoku/` 执行：

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m src.arena.course_ablation \
  --puzzles outputs/member_d/gated-proof-search/b30-holdout.json \
  --seeds 26051 \
  --opponents random greedy mcts200 mcts500 option3 \
  --output-dir /tmp/age-gomoku-exp2-repeat
```

真实复跑需要在本地注入服务配置。该入口及对应整合源码以本批指纹锁定，`main@835c4f4` 是整合起点。此目录可复核已保存的成绩与棋谱，重新评分和复跑须使用对应整合源码。文件字节可在本目录用 `shasum -a 256 -c SHA256SUMS` 离线检查。

## 同题回归与对局成绩

精确命中按冻结标准答案计，且包含在可接受命中中。失败指落点非法或评测错误。对局积分率为（胜＋0.5×和）÷计划局，未完赛和缺失槽位计 0 分。执黑、执白均按胜／和／负／未完赛／缺失顺序列出。

| 组别 | 配置 | 精确／30 | 可接受／30 | 合法／失败／缺失题次 | 完赛／计划局 | 胜／和／负 | 计划局积分率 | 执黑 | 执白 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [M0](full/M0_puzzles.json) | 课程 Option2 裸模型 | 1 | 1 | 30 / 0 / 0 | 1/10 | 1/0/0 | 10% | 0/0/0/5/0 | 1/0/0/4/0 |
| [M1](full/M1_puzzles.json) | 课程 Option3 Harness | 1 | 1 | 30 / 0 / 0 | 1/10 | 0/0/1 | 0% | 0/0/0/5/0 | 0/0/1/4/0 |
| [M2](full/M2_puzzles.json) | A 最终核心 | 18 | 18 | 30 / 0 / 0 | 9/10 | 7/1/1 | 75% | 4/1/0/0/0 | 3/0/1/1/0 |
| [M3](full/M3_puzzles.json) | 加 B 动态 Skill 与强制胜证明 | 21 | 21 | 30 / 0 / 0 | 8/10 | 7/0/1 | 70% | 4/0/0/1/0 | 3/0/1/1/0 |
| [M4](full/M4_puzzles.json) | 加 C 双层只读记忆 | 19 | 19 | 30 / 0 / 0 | 9/10 | 8/0/1 | 80% | 5/0/0/0/0 | 3/0/1/1/0 |
| [M5](full/M5_puzzles.json) | 加 D 历史急防规则 | 21 | 21 | 30 / 0 / 0 | 9/10 | 8/0/1 | 80% | 5/0/0/0/0 | 3/0/1/1/0 |

### 调用、Token 与用时

逻辑调用是每个受测方在已保存轨迹里的模型调用计数，课程原版的重新询问计入调用。HTTP 重试或流式回退可能产生额外请求。本地 Token 为轨迹中可见用量。错误前未保存的用量、服务端账单和实际金额均未知。累计决策秒数只统计留存轨迹中的受测方；整批墙钟时间见报告开头。

| 组别 | 残局调用 | 残局输入 Token | 残局输出 Token | 残局累计秒 | 对局调用 | 对局输入 Token | 对局输出 Token | 对局累计秒 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| M0 | 41 | 18,941 | 246 | 24.9 | 13 | 6,780 | 78 | 7.5 |
| M1 | 70 | 33,062 | 420 | 45.5 | 14 | 6,603 | 84 | 9.3 |
| M2 | 60 | 393,033 | 5,620 | 117.8 | 274 | 1,502,840 | 27,078 | 479.8 |
| M3 | 60 | 466,855 | 5,653 | 106.7 | 86 | 566,434 | 12,049 | 177.8 |
| M4 | 60 | 505,446 | 5,957 | 119.9 | 106 | 766,736 | 15,236 | 199.6 |
| M5 | 60 | 513,665 | 5,903 | 110.6 | 90 | 642,113 | 12,881 | 169.0 |
| 合计 | 351 | 1,931,002 | 23,799 | 525.4 | 583 | 3,491,506 | 67,406 | 1,043.1 |

留存对局中，课程 Option3 对手另有 48 次逻辑调用、22,626 输入 Token 和 288 输出 Token。

### 相邻层与旧 RSI 迁移

每一行仅描述本次冻结设置下的配对差值。M1→M2 同时更换底座并开启 A 的五项增强，无法从该比较分离单个开关。M2→M3 同时加入技能路由与证明，M3→M4 同时加入两类记忆。

| 配对 | 精确命中增／减 | 可接受命中增／减 | 每 10 盘积分变化 | 完赛变化 |
| --- | ---: | ---: | ---: | ---: |
| M0→M1 | 0 / 0 | 0 / 0 | -1 | +0 |
| M1→M2 | 17 / 0 | 17 / 0 | +7.5 | +8 |
| M2→M3 | 4 / 1 | 4 / 1 | -0.5 | -1 |
| M3→M4 | 1 / 3 | 1 / 3 | +1 | +1 |
| M4→M5 | 3 / 1 | 3 / 1 | +0 | +0 |

| 组别 | B 路由题／手 | 有 B 证明题／手 | B 证明零调用题／手 | C 记忆命中题／手 |
| --- | ---: | ---: | ---: | ---: |
| M3 | 30 / 50 | 0 / 7 | 0 / 7 | 0 / 0 |
| M4 | 30 / 61 | 0 / 8 | 0 / 8 | 30 / 48 |
| M5 | 30 / 53 | 0 / 8 | 0 / 8 | 30 / 40 |

M5 在可见轨迹中有 30 个题次和 45 手留下 D 的审计。规则额外检查候选 0 个／2 个，改选 0 题／0 手。审计只在父版落点有推演记录时写入。

- `M5_greedy_26051_O` 第 22 手额外检查 D11，实际落点 C11。 [复盘](full/games/M5_greedy_26051_O/M5_greedy_26051_O.html)
- `M5_greedy_26051_O` 第 26 手额外检查 C8，实际落点 D7。 [复盘](full/games/M5_greedy_26051_O/M5_greedy_26051_O.html)

B30 的落点变化已经出现在父版决策中。M5 的急防规则在这些题次保留了该次模型链路给出的落点。

| B30 题号 | M4 → M5 落点 | 精确命中差 |
| --- | --- | ---: |
| `gc26_ext_diagonal_pressure_02` | K10 → L12 | +1 |
| `gc26_ext_diagonal_pressure_03` | D10 → I8 | +1 |
| `gc26_ext_diagonal_pressure_10` | L13 → F12 | +1 |
| `gc26_ext_tempo_counterplay_01` | I8 → K8 | -1 |
| `gc26_ext_tempo_counterplay_03` | F8 → I6 | +0 |

M4/M5 的十个槽位结果一致，各得 8/10 分。两组同时完赛的 9 个配对中，有 5 对落点序列分歧。逐局首处分歧见机器核验文件。

B30 曾参与历史门控，成绩属于同题回归。M4/M5 检验旧底座已晋升的固定防守规则在整合版上的迁移，本批没有重新提案或晋升。候选扩展和改选由审计确认，温度 0 的模型运行仍允许波动，配对成绩差无法单独证明某手由规则造成。独立留出成绩尚未产生，需另行冻结未见题、排除棋局来源与对称重复，并使用新的换边种子。

## 逐局合法性、失败与复盘

验证器逐手重放了 37 盘有棋谱的对局、共 764 手，核对落点、候选半径、黑白轮次、TXT 棋盘、四格式手数、局号和胜方，并独立从最后一手判断连五或满盘和棋。

23 盘因课程原版连续三次没有返回合法候选而中止，分布为随机邻域 3 盘、RuleGreedy 3 盘、课程 MCTS-200 4 盘、课程 MCTS-500 4 盘、课程 Option3 9 盘。涉及课程 Option3 对手的中止局，原版错误记录未必含出错方。

未完赛局的具体错误见各局 `result.json`。中止时未保存完整逐手轨迹及用量。入口以退出码 `1` 报告实验未全数下到终局，60 个计划槽位均有记录。HTML 保存后可在浏览器离线打开。

| 对局 | 对手／执色 | 结果 | 手数 | 复盘 |
| --- | --- | --- | ---: | --- |
| [M0_random_26051_X](full/games/M0_random_26051_X/result.json) | 随机邻域／黑 | 未完赛 | — | — |
| [M0_random_26051_O](full/games/M0_random_26051_O/result.json) | 随机邻域／白 | 胜 | 10 | [TXT](full/games/M0_random_26051_O/M0_random_26051_O.txt) · [JSON](full/games/M0_random_26051_O/M0_random_26051_O.json) · [JSONL](full/games/M0_random_26051_O/M0_random_26051_O.jsonl) · [HTML](full/games/M0_random_26051_O/M0_random_26051_O.html) |
| [M0_greedy_26051_X](full/games/M0_greedy_26051_X/result.json) | RuleGreedy／黑 | 未完赛 | — | — |
| [M0_greedy_26051_O](full/games/M0_greedy_26051_O/result.json) | RuleGreedy／白 | 未完赛 | — | — |
| [M0_mcts200_26051_X](full/games/M0_mcts200_26051_X/result.json) | 课程 MCTS-200／黑 | 未完赛 | — | — |
| [M0_mcts200_26051_O](full/games/M0_mcts200_26051_O/result.json) | 课程 MCTS-200／白 | 未完赛 | — | — |
| [M0_mcts500_26051_X](full/games/M0_mcts500_26051_X/result.json) | 课程 MCTS-500／黑 | 未完赛 | — | — |
| [M0_mcts500_26051_O](full/games/M0_mcts500_26051_O/result.json) | 课程 MCTS-500／白 | 未完赛 | — | — |
| [M0_option3_26051_X](full/games/M0_option3_26051_X/result.json) | 课程 Option3／黑 | 未完赛 | — | — |
| [M0_option3_26051_O](full/games/M0_option3_26051_O/result.json) | 课程 Option3／白 | 未完赛 | — | — |
| [M1_random_26051_X](full/games/M1_random_26051_X/result.json) | 随机邻域／黑 | 未完赛 | — | — |
| [M1_random_26051_O](full/games/M1_random_26051_O/result.json) | 随机邻域／白 | 未完赛 | — | — |
| [M1_greedy_26051_X](full/games/M1_greedy_26051_X/result.json) | RuleGreedy／黑 | 未完赛 | — | — |
| [M1_greedy_26051_O](full/games/M1_greedy_26051_O/result.json) | RuleGreedy／白 | 负 | 9 | [TXT](full/games/M1_greedy_26051_O/M1_greedy_26051_O.txt) · [JSON](full/games/M1_greedy_26051_O/M1_greedy_26051_O.json) · [JSONL](full/games/M1_greedy_26051_O/M1_greedy_26051_O.jsonl) · [HTML](full/games/M1_greedy_26051_O/M1_greedy_26051_O.html) |
| [M1_mcts200_26051_X](full/games/M1_mcts200_26051_X/result.json) | 课程 MCTS-200／黑 | 未完赛 | — | — |
| [M1_mcts200_26051_O](full/games/M1_mcts200_26051_O/result.json) | 课程 MCTS-200／白 | 未完赛 | — | — |
| [M1_mcts500_26051_X](full/games/M1_mcts500_26051_X/result.json) | 课程 MCTS-500／黑 | 未完赛 | — | — |
| [M1_mcts500_26051_O](full/games/M1_mcts500_26051_O/result.json) | 课程 MCTS-500／白 | 未完赛 | — | — |
| [M1_option3_26051_X](full/games/M1_option3_26051_X/result.json) | 课程 Option3／黑 | 未完赛 | — | — |
| [M1_option3_26051_O](full/games/M1_option3_26051_O/result.json) | 课程 Option3／白 | 未完赛 | — | — |
| [M2_random_26051_X](full/games/M2_random_26051_X/result.json) | 随机邻域／黑 | 胜 | 11 | [TXT](full/games/M2_random_26051_X/M2_random_26051_X.txt) · [JSON](full/games/M2_random_26051_X/M2_random_26051_X.json) · [JSONL](full/games/M2_random_26051_X/M2_random_26051_X.jsonl) · [HTML](full/games/M2_random_26051_X/M2_random_26051_X.html) |
| [M2_random_26051_O](full/games/M2_random_26051_O/result.json) | 随机邻域／白 | 胜 | 10 | [TXT](full/games/M2_random_26051_O/M2_random_26051_O.txt) · [JSON](full/games/M2_random_26051_O/M2_random_26051_O.json) · [JSONL](full/games/M2_random_26051_O/M2_random_26051_O.jsonl) · [HTML](full/games/M2_random_26051_O/M2_random_26051_O.html) |
| [M2_greedy_26051_X](full/games/M2_greedy_26051_X/result.json) | RuleGreedy／黑 | 和 | 225 | [TXT](full/games/M2_greedy_26051_X/M2_greedy_26051_X.txt) · [JSON](full/games/M2_greedy_26051_X/M2_greedy_26051_X.json) · [JSONL](full/games/M2_greedy_26051_X/M2_greedy_26051_X.jsonl) · [HTML](full/games/M2_greedy_26051_X/M2_greedy_26051_X.html) |
| [M2_greedy_26051_O](full/games/M2_greedy_26051_O/result.json) | RuleGreedy／白 | 负 | 27 | [TXT](full/games/M2_greedy_26051_O/M2_greedy_26051_O.txt) · [JSON](full/games/M2_greedy_26051_O/M2_greedy_26051_O.json) · [JSONL](full/games/M2_greedy_26051_O/M2_greedy_26051_O.jsonl) · [HTML](full/games/M2_greedy_26051_O/M2_greedy_26051_O.html) |
| [M2_mcts200_26051_X](full/games/M2_mcts200_26051_X/result.json) | 课程 MCTS-200／黑 | 胜 | 11 | [TXT](full/games/M2_mcts200_26051_X/M2_mcts200_26051_X.txt) · [JSON](full/games/M2_mcts200_26051_X/M2_mcts200_26051_X.json) · [JSONL](full/games/M2_mcts200_26051_X/M2_mcts200_26051_X.jsonl) · [HTML](full/games/M2_mcts200_26051_X/M2_mcts200_26051_X.html) |
| [M2_mcts200_26051_O](full/games/M2_mcts200_26051_O/result.json) | 课程 MCTS-200／白 | 胜 | 10 | [TXT](full/games/M2_mcts200_26051_O/M2_mcts200_26051_O.txt) · [JSON](full/games/M2_mcts200_26051_O/M2_mcts200_26051_O.json) · [JSONL](full/games/M2_mcts200_26051_O/M2_mcts200_26051_O.jsonl) · [HTML](full/games/M2_mcts200_26051_O/M2_mcts200_26051_O.html) |
| [M2_mcts500_26051_X](full/games/M2_mcts500_26051_X/result.json) | 课程 MCTS-500／黑 | 胜 | 11 | [TXT](full/games/M2_mcts500_26051_X/M2_mcts500_26051_X.txt) · [JSON](full/games/M2_mcts500_26051_X/M2_mcts500_26051_X.json) · [JSONL](full/games/M2_mcts500_26051_X/M2_mcts500_26051_X.jsonl) · [HTML](full/games/M2_mcts500_26051_X/M2_mcts500_26051_X.html) |
| [M2_mcts500_26051_O](full/games/M2_mcts500_26051_O/result.json) | 课程 MCTS-500／白 | 胜 | 16 | [TXT](full/games/M2_mcts500_26051_O/M2_mcts500_26051_O.txt) · [JSON](full/games/M2_mcts500_26051_O/M2_mcts500_26051_O.json) · [JSONL](full/games/M2_mcts500_26051_O/M2_mcts500_26051_O.jsonl) · [HTML](full/games/M2_mcts500_26051_O/M2_mcts500_26051_O.html) |
| [M2_option3_26051_X](full/games/M2_option3_26051_X/result.json) | 课程 Option3／黑 | 胜 | 9 | [TXT](full/games/M2_option3_26051_X/M2_option3_26051_X.txt) · [JSON](full/games/M2_option3_26051_X/M2_option3_26051_X.json) · [JSONL](full/games/M2_option3_26051_X/M2_option3_26051_X.jsonl) · [HTML](full/games/M2_option3_26051_X/M2_option3_26051_X.html) |
| [M2_option3_26051_O](full/games/M2_option3_26051_O/result.json) | 课程 Option3／白 | 未完赛 | — | — |
| [M3_random_26051_X](full/games/M3_random_26051_X/result.json) | 随机邻域／黑 | 胜 | 11 | [TXT](full/games/M3_random_26051_X/M3_random_26051_X.txt) · [JSON](full/games/M3_random_26051_X/M3_random_26051_X.json) · [JSONL](full/games/M3_random_26051_X/M3_random_26051_X.jsonl) · [HTML](full/games/M3_random_26051_X/M3_random_26051_X.html) |
| [M3_random_26051_O](full/games/M3_random_26051_O/result.json) | 随机邻域／白 | 胜 | 14 | [TXT](full/games/M3_random_26051_O/M3_random_26051_O.txt) · [JSON](full/games/M3_random_26051_O/M3_random_26051_O.json) · [JSONL](full/games/M3_random_26051_O/M3_random_26051_O.jsonl) · [HTML](full/games/M3_random_26051_O/M3_random_26051_O.html) |
| [M3_greedy_26051_X](full/games/M3_greedy_26051_X/result.json) | RuleGreedy／黑 | 胜 | 31 | [TXT](full/games/M3_greedy_26051_X/M3_greedy_26051_X.txt) · [JSON](full/games/M3_greedy_26051_X/M3_greedy_26051_X.json) · [JSONL](full/games/M3_greedy_26051_X/M3_greedy_26051_X.jsonl) · [HTML](full/games/M3_greedy_26051_X/M3_greedy_26051_X.html) |
| [M3_greedy_26051_O](full/games/M3_greedy_26051_O/result.json) | RuleGreedy／白 | 负 | 27 | [TXT](full/games/M3_greedy_26051_O/M3_greedy_26051_O.txt) · [JSON](full/games/M3_greedy_26051_O/M3_greedy_26051_O.json) · [JSONL](full/games/M3_greedy_26051_O/M3_greedy_26051_O.jsonl) · [HTML](full/games/M3_greedy_26051_O/M3_greedy_26051_O.html) |
| [M3_mcts200_26051_X](full/games/M3_mcts200_26051_X/result.json) | 课程 MCTS-200／黑 | 胜 | 11 | [TXT](full/games/M3_mcts200_26051_X/M3_mcts200_26051_X.txt) · [JSON](full/games/M3_mcts200_26051_X/M3_mcts200_26051_X.json) · [JSONL](full/games/M3_mcts200_26051_X/M3_mcts200_26051_X.jsonl) · [HTML](full/games/M3_mcts200_26051_X/M3_mcts200_26051_X.html) |
| [M3_mcts200_26051_O](full/games/M3_mcts200_26051_O/result.json) | 课程 MCTS-200／白 | 胜 | 12 | [TXT](full/games/M3_mcts200_26051_O/M3_mcts200_26051_O.txt) · [JSON](full/games/M3_mcts200_26051_O/M3_mcts200_26051_O.json) · [JSONL](full/games/M3_mcts200_26051_O/M3_mcts200_26051_O.jsonl) · [HTML](full/games/M3_mcts200_26051_O/M3_mcts200_26051_O.html) |
| [M3_mcts500_26051_X](full/games/M3_mcts500_26051_X/result.json) | 课程 MCTS-500／黑 | 胜 | 9 | [TXT](full/games/M3_mcts500_26051_X/M3_mcts500_26051_X.txt) · [JSON](full/games/M3_mcts500_26051_X/M3_mcts500_26051_X.json) · [JSONL](full/games/M3_mcts500_26051_X/M3_mcts500_26051_X.jsonl) · [HTML](full/games/M3_mcts500_26051_X/M3_mcts500_26051_X.html) |
| [M3_mcts500_26051_O](full/games/M3_mcts500_26051_O/result.json) | 课程 MCTS-500／白 | 胜 | 14 | [TXT](full/games/M3_mcts500_26051_O/M3_mcts500_26051_O.txt) · [JSON](full/games/M3_mcts500_26051_O/M3_mcts500_26051_O.json) · [JSONL](full/games/M3_mcts500_26051_O/M3_mcts500_26051_O.jsonl) · [HTML](full/games/M3_mcts500_26051_O/M3_mcts500_26051_O.html) |
| [M3_option3_26051_X](full/games/M3_option3_26051_X/result.json) | 课程 Option3／黑 | 未完赛 | — | — |
| [M3_option3_26051_O](full/games/M3_option3_26051_O/result.json) | 课程 Option3／白 | 未完赛 | — | — |
| [M4_random_26051_X](full/games/M4_random_26051_X/result.json) | 随机邻域／黑 | 胜 | 11 | [TXT](full/games/M4_random_26051_X/M4_random_26051_X.txt) · [JSON](full/games/M4_random_26051_X/M4_random_26051_X.json) · [JSONL](full/games/M4_random_26051_X/M4_random_26051_X.jsonl) · [HTML](full/games/M4_random_26051_X/M4_random_26051_X.html) |
| [M4_random_26051_O](full/games/M4_random_26051_O/result.json) | 随机邻域／白 | 胜 | 14 | [TXT](full/games/M4_random_26051_O/M4_random_26051_O.txt) · [JSON](full/games/M4_random_26051_O/M4_random_26051_O.json) · [JSONL](full/games/M4_random_26051_O/M4_random_26051_O.jsonl) · [HTML](full/games/M4_random_26051_O/M4_random_26051_O.html) |
| [M4_greedy_26051_X](full/games/M4_greedy_26051_X/result.json) | RuleGreedy／黑 | 胜 | 31 | [TXT](full/games/M4_greedy_26051_X/M4_greedy_26051_X.txt) · [JSON](full/games/M4_greedy_26051_X/M4_greedy_26051_X.json) · [JSONL](full/games/M4_greedy_26051_X/M4_greedy_26051_X.jsonl) · [HTML](full/games/M4_greedy_26051_X/M4_greedy_26051_X.html) |
| [M4_greedy_26051_O](full/games/M4_greedy_26051_O/result.json) | RuleGreedy／白 | 负 | 33 | [TXT](full/games/M4_greedy_26051_O/M4_greedy_26051_O.txt) · [JSON](full/games/M4_greedy_26051_O/M4_greedy_26051_O.json) · [JSONL](full/games/M4_greedy_26051_O/M4_greedy_26051_O.jsonl) · [HTML](full/games/M4_greedy_26051_O/M4_greedy_26051_O.html) |
| [M4_mcts200_26051_X](full/games/M4_mcts200_26051_X/result.json) | 课程 MCTS-200／黑 | 胜 | 11 | [TXT](full/games/M4_mcts200_26051_X/M4_mcts200_26051_X.txt) · [JSON](full/games/M4_mcts200_26051_X/M4_mcts200_26051_X.json) · [JSONL](full/games/M4_mcts200_26051_X/M4_mcts200_26051_X.jsonl) · [HTML](full/games/M4_mcts200_26051_X/M4_mcts200_26051_X.html) |
| [M4_mcts200_26051_O](full/games/M4_mcts200_26051_O/result.json) | 课程 MCTS-200／白 | 胜 | 12 | [TXT](full/games/M4_mcts200_26051_O/M4_mcts200_26051_O.txt) · [JSON](full/games/M4_mcts200_26051_O/M4_mcts200_26051_O.json) · [JSONL](full/games/M4_mcts200_26051_O/M4_mcts200_26051_O.jsonl) · [HTML](full/games/M4_mcts200_26051_O/M4_mcts200_26051_O.html) |
| [M4_mcts500_26051_X](full/games/M4_mcts500_26051_X/result.json) | 课程 MCTS-500／黑 | 胜 | 9 | [TXT](full/games/M4_mcts500_26051_X/M4_mcts500_26051_X.txt) · [JSON](full/games/M4_mcts500_26051_X/M4_mcts500_26051_X.json) · [JSONL](full/games/M4_mcts500_26051_X/M4_mcts500_26051_X.jsonl) · [HTML](full/games/M4_mcts500_26051_X/M4_mcts500_26051_X.html) |
| [M4_mcts500_26051_O](full/games/M4_mcts500_26051_O/result.json) | 课程 MCTS-500／白 | 胜 | 16 | [TXT](full/games/M4_mcts500_26051_O/M4_mcts500_26051_O.txt) · [JSON](full/games/M4_mcts500_26051_O/M4_mcts500_26051_O.json) · [JSONL](full/games/M4_mcts500_26051_O/M4_mcts500_26051_O.jsonl) · [HTML](full/games/M4_mcts500_26051_O/M4_mcts500_26051_O.html) |
| [M4_option3_26051_X](full/games/M4_option3_26051_X/result.json) | 课程 Option3／黑 | 胜 | 11 | [TXT](full/games/M4_option3_26051_X/M4_option3_26051_X.txt) · [JSON](full/games/M4_option3_26051_X/M4_option3_26051_X.json) · [JSONL](full/games/M4_option3_26051_X/M4_option3_26051_X.jsonl) · [HTML](full/games/M4_option3_26051_X/M4_option3_26051_X.html) |
| [M4_option3_26051_O](full/games/M4_option3_26051_O/result.json) | 课程 Option3／白 | 未完赛 | — | — |
| [M5_random_26051_X](full/games/M5_random_26051_X/result.json) | 随机邻域／黑 | 胜 | 11 | [TXT](full/games/M5_random_26051_X/M5_random_26051_X.txt) · [JSON](full/games/M5_random_26051_X/M5_random_26051_X.json) · [JSONL](full/games/M5_random_26051_X/M5_random_26051_X.jsonl) · [HTML](full/games/M5_random_26051_X/M5_random_26051_X.html) |
| [M5_random_26051_O](full/games/M5_random_26051_O/result.json) | 随机邻域／白 | 胜 | 10 | [TXT](full/games/M5_random_26051_O/M5_random_26051_O.txt) · [JSON](full/games/M5_random_26051_O/M5_random_26051_O.json) · [JSONL](full/games/M5_random_26051_O/M5_random_26051_O.jsonl) · [HTML](full/games/M5_random_26051_O/M5_random_26051_O.html) |
| [M5_greedy_26051_X](full/games/M5_greedy_26051_X/result.json) | RuleGreedy／黑 | 胜 | 31 | [TXT](full/games/M5_greedy_26051_X/M5_greedy_26051_X.txt) · [JSON](full/games/M5_greedy_26051_X/M5_greedy_26051_X.json) · [JSONL](full/games/M5_greedy_26051_X/M5_greedy_26051_X.jsonl) · [HTML](full/games/M5_greedy_26051_X/M5_greedy_26051_X.html) |
| [M5_greedy_26051_O](full/games/M5_greedy_26051_O/result.json) | RuleGreedy／白 | 负 | 27 | [TXT](full/games/M5_greedy_26051_O/M5_greedy_26051_O.txt) · [JSON](full/games/M5_greedy_26051_O/M5_greedy_26051_O.json) · [JSONL](full/games/M5_greedy_26051_O/M5_greedy_26051_O.jsonl) · [HTML](full/games/M5_greedy_26051_O/M5_greedy_26051_O.html) |
| [M5_mcts200_26051_X](full/games/M5_mcts200_26051_X/result.json) | 课程 MCTS-200／黑 | 胜 | 11 | [TXT](full/games/M5_mcts200_26051_X/M5_mcts200_26051_X.txt) · [JSON](full/games/M5_mcts200_26051_X/M5_mcts200_26051_X.json) · [JSONL](full/games/M5_mcts200_26051_X/M5_mcts200_26051_X.jsonl) · [HTML](full/games/M5_mcts200_26051_X/M5_mcts200_26051_X.html) |
| [M5_mcts200_26051_O](full/games/M5_mcts200_26051_O/result.json) | 课程 MCTS-200／白 | 胜 | 12 | [TXT](full/games/M5_mcts200_26051_O/M5_mcts200_26051_O.txt) · [JSON](full/games/M5_mcts200_26051_O/M5_mcts200_26051_O.json) · [JSONL](full/games/M5_mcts200_26051_O/M5_mcts200_26051_O.jsonl) · [HTML](full/games/M5_mcts200_26051_O/M5_mcts200_26051_O.html) |
| [M5_mcts500_26051_X](full/games/M5_mcts500_26051_X/result.json) | 课程 MCTS-500／黑 | 胜 | 9 | [TXT](full/games/M5_mcts500_26051_X/M5_mcts500_26051_X.txt) · [JSON](full/games/M5_mcts500_26051_X/M5_mcts500_26051_X.json) · [JSONL](full/games/M5_mcts500_26051_X/M5_mcts500_26051_X.jsonl) · [HTML](full/games/M5_mcts500_26051_X/M5_mcts500_26051_X.html) |
| [M5_mcts500_26051_O](full/games/M5_mcts500_26051_O/result.json) | 课程 MCTS-500／白 | 胜 | 14 | [TXT](full/games/M5_mcts500_26051_O/M5_mcts500_26051_O.txt) · [JSON](full/games/M5_mcts500_26051_O/M5_mcts500_26051_O.json) · [JSONL](full/games/M5_mcts500_26051_O/M5_mcts500_26051_O.jsonl) · [HTML](full/games/M5_mcts500_26051_O/M5_mcts500_26051_O.html) |
| [M5_option3_26051_X](full/games/M5_option3_26051_X/result.json) | 课程 Option3／黑 | 胜 | 13 | [TXT](full/games/M5_option3_26051_X/M5_option3_26051_X.txt) · [JSON](full/games/M5_option3_26051_X/M5_option3_26051_X.json) · [JSONL](full/games/M5_option3_26051_X/M5_option3_26051_X.jsonl) · [HTML](full/games/M5_option3_26051_X/M5_option3_26051_X.html) |
| [M5_option3_26051_O](full/games/M5_option3_26051_O/result.json) | 课程 Option3／白 | 未完赛 | — | — |

逐题记录、逐局结果和复盘文件保留运行时内容。归档包含试跑配置与题目、全量冻结协议、逐题逐局结果、机器核验和文件校验值。
