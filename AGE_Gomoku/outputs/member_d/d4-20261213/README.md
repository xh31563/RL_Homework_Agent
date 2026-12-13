# D0–D4 决策策略门控与独立外评

D4 使用 DeepSeek Flash，B 动态卡库、无赛时记忆、A 基础护栏和强制胜校验。发给提案器的开发证据仅为已经根据棋谱重建和重证的 D1 第 59 手及当前父策略。每代独立配对读取冻结的 B 30 题、v4 六道关键回归题，并使用 RuleGreedy 换边。正式结果来自本次真实 API 运行。D2 受控晋升和修复拦截文件为 Mock 验收。

## 真实 D4

- 有效受评 **5/5** 代，门控 **40/40** 盘，定稿独立外评 **16/16** 盘。
- 综合分为 70% 残局分和 30% 对局得分率。候选精确分差达到 1/100 且父版已正确的关键题零丢失时晋升。
- 起始策略关闭附加规则。完整父子指纹、实际条件和差分见结果文件。

| 代 | 父版精确 | 候选精确 | 精确综合分差 | 决定 |
| --- | --- | --- | --- | --- |
| 1 | 19/30 | 17/30 | -7/150 | rejected |
| 2 | 17/30 | 17/30 | 0 | rejected |
| 3 | 17/30 | 17/30 | -3/80 | rejected |
| 4 | 17/30 | 17/30 | -3/40 | rejected |
| 5 | 18/30 | 16/30 | -59/300 | rejected |

门控种子使用 26001、26002。独立外评每个种子每版执黑白各一盘。下表按胜 1、和 0.5、负 0，比较同种子合计。

| 种子 | 起始版 | 定稿版 | 配对分差 |
| --- | --- | --- | --- |
| 26011 | 1 | 2 | 1 |
| 26012 | 2 | 2 | 0 |
| 26013 | 1 | 1 | 0 |
| 26014 | 1 | 1.5 | 0.5 |

完整种子的配对分差合计为 **+1.5**。每个种子的走法重复和缺项见汇总。两版指纹相同的结果用于描述重复测量的变化。

## 可复核材料

- [冻结计划与请求上限](protocol.json) · [D4 汇总、指纹与 Token](summary.json) · [逐题决策](verified-puzzles.json) · [逐局终局与走法](verified-games.json) · [实际改着与重放核验](verified-policy-proofs.json) · [定稿和起始策略](external-policy-lock.json)
- [冻结 B 30 道门控题](b30-holdout.json) · [可重建 D1 开发输入](d1-evidence.json) · [D2 固定策略](d2-fixed-policy.json) · [D2 受控晋升](d2-policy-promotion.json) · [D2 修复越界拦截](d2-changed-repair.json) · [D3 真实固定对照](d3-summary.json) · [D3 冻结题集](d3-puzzles.json) · [D3 逐题](d3-puzzle-pairs.json) · [D3 逐局](d3-game-pairs.json)
- [C 公共分支文件树核查](c-github.json)。[下载核验](c-download-verification.json)确认两份已发布评分表各含 30 条，原始棋局字段仍待取得。D4 沿用既定 B 30 题，C 结果与 D3 结果未进入提案。

原始请求和响应、凭据、原始详细轨迹及本地日志保存在 Git 外。真实运行使用整合提交与 D 已验收的文件覆盖，版本和文件 SHA-256 见汇总。归档保留对局坐标、终局、逐题判分和策略证据。

在包含同一 A/B/C 整合版本的检出中，从 `AGE_Gomoku/` 可用以下命令离线验收策略与数据入口。真实收数使用独立计数器、并行调度和逐场归档，均按同一请求设置与评分规则。

```sh
PYTHONDONTWRITEBYTECODE=1 python3 run.py --mode rsi --mock --no-memory --benchmark v4 \
  --rsi-holdout-file outputs/member_d/d4-20261213/b30-holdout.json \
  --rsi-development-evidence outputs/member_d/d4-20261213/d1-evidence.json \
  --rsi-min-composite-gain 0.01 --forcing-proof --opponent greedy --seed 26001 \
  --validation-games 4 --generations 1 --skill-dir src/skills/library_tactical_v3 \
  --output-dir /tmp/age-gomoku-d4-mock
```
