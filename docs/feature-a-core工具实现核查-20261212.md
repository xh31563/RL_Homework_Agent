# feature/a-core：工具实现核查（2026-12-12）

**有工具相关内容，且已有从感知、候选推演、证据复核到安全校验的完整调用链。** 本轮实际 fetch 了远端分支，核查代码与相对共同基线的差分，并在独立快照跑完 116 项离线测试。没有将说明文档里的历史真实模型成绩当成本次重跑结果。

## 核查版本与范围

- 仓库：[xh31563/RL_Homework_Agent](https://github.com/xh31563/RL_Homework_Agent)。
- 分支：[feature/a-core](https://github.com/xh31563/RL_Homework_Agent/tree/feature/a-core)。
- 本次 fetch 后提交：`3f089cc3391585af769d6daee954a7bb18c32a28`，提交说明 `docs(core): finalize member A delivery and integration verification`。
- 与 `origin/main` 的共同祖先：`57c094569f1fa2f977011cd439586671b1a5702a`。通过共同祖先到 A 分支的差分，区分团队既有底座与 A 的新增内容。
- 使用 `git show`、`git diff`、`git grep` 阅读源码，并导出隔离快照到本地 `AGE_Gomoku/reports/feature_a_core_review_20261212_3f089cc/checkout/`。工作分支仍是原来的 main，未合并或覆盖当前开发文件。

## 分支中已有的工具底座

| 实现 | 实际作用 | 固定版本源码 |
| --- | --- | --- |
| `scan_threats` | 扫描双方四方向的一步胜点、活四／冲四、活三和交叉威胁 | [tools.py:383](https://github.com/xh31563/RL_Homework_Agent/blob/3f089cc3391585af769d6daee954a7bb18c32a28/AGE_Gomoku/src/core/tools.py#L383) |
| `evaluate_board_score` | 从指定执子方视角给出考虑先后手的启发式分数 | [tools.py:415](https://github.com/xh31563/RL_Homework_Agent/blob/3f089cc3391585af769d6daee954a7bb18c32a28/AGE_Gomoku/src/core/tools.py#L415) |
| `simulate_candidates` | 在棋盘副本上逐一试下候选，再抽样对手应手与己方后续；深度限制 1–3 个半步 | [tools.py:499](https://github.com/xh31563/RL_Homework_Agent/blob/3f089cc3391585af769d6daee954a7bb18c32a28/AGE_Gomoku/src/core/tools.py#L499) |
| `safety_gate_check` | 校验坐标、占用、可避免的一步被杀和对手活四风险；失败时引擎可要求模型纠正或使用合法后备点 | [tools.py:774](https://github.com/xh31563/RL_Homework_Agent/blob/3f089cc3391585af769d6daee954a7bb18c32a28/AGE_Gomoku/src/core/tools.py#L774) |
| `_prioritize_candidates` | 按立即胜／必防／四／交叉威胁／三及局部位置排序 focus 候选 | [perception.py:203](https://github.com/xh31563/RL_Homework_Agent/blob/3f089cc3391585af769d6daee954a7bb18c32a28/AGE_Gomoku/src/core/perception.py#L203) |

这些名字和基础能力有相当部分属于团队底座，也已存在于本地 main，不能全部归为 A 分支这轮新增。

## A 分支在工具链上的新增

| 新增机制 | 代码核查结果 |
| --- | --- |
| 威胁感知的应手池 | `_a_reply_pool` 不截断立即胜／必防应手；其他战术回复按威胁扩宽，最多 12 个。见 [tools.py:483](https://github.com/xh31563/RL_Homework_Agent/blob/3f089cc3391585af769d6daee954a7bb18c32a28/AGE_Gomoku/src/core/tools.py#L483)。 |
| 逐分支证据 | `a_lookahead` 记录应手数量、后续节点、各条反击、双方下一步胜点、抽样评分与后续落点、危险应手、特定双胜点短程证书；源码明确 `bounded tactical sample; not exhaustive`。见 [tools.py:722](https://github.com/xh31563/RL_Homework_Agent/blob/3f089cc3391585af769d6daee954a7bb18c32a28/AGE_Gomoku/src/core/tools.py#L722)。 |
| 证据约束复核 | 第二次模型选择限定在实际评审候选内，并在本地再检查成员关系；若模型越界，保存原模型选择，另外记录实际后备落子。见 [engine.py:526](https://github.com/xh31563/RL_Homework_Agent/blob/3f089cc3391585af769d6daee954a7bb18c32a28/AGE_Gomoku/src/core/engine.py#L526)。 |
| 防守候选补充 | 证据约束开启时，可加入已有证明落点；安全门开启且全部初选不安全时，从排序后的合法池中寻找可通过安全门的替代点。不是不受条件的 Top-k 引擎推荐。 |
| 上下文复用 | 第二次调用可以重新加入有效棋盘、四向棋形、Skill／Memory 上下文；不重复第一次候选任务。见 [engine.py:585](https://github.com/xh31563/RL_Homework_Agent/blob/3f089cc3391585af769d6daee954a7bb18c32a28/AGE_Gomoku/src/core/engine.py#L585)。 |
| 感知增强 | 最近三手编码、最多六个威胁锚点及四方向紧凑序列。见 [perception.py:116](https://github.com/xh31563/RL_Homework_Agent/blob/3f089cc3391585af769d6daee954a7bb18c32a28/AGE_Gomoku/src/core/perception.py#L116)。 |
| 自适应预算 | 已有 B 证明可用且满足快速路径条件时可 0 调用；低风险局面中模型第一候选与深度 2／3 的抽样排名一致、通过安全门时可 1 调用；复杂局面保留复核。0 调用复用的是 B 的证明，不是 A 新写一个证明求解器。见 [engine.py:460](https://github.com/xh31563/RL_Homework_Agent/blob/3f089cc3391585af769d6daee954a7bb18c32a28/AGE_Gomoku/src/core/engine.py#L460) 和 [engine.py:547](https://github.com/xh31563/RL_Homework_Agent/blob/3f089cc3391585af769d6daee954a7bb18c32a28/AGE_Gomoku/src/core/engine.py#L547)。 |

另有 API 传输异常重试、单客户端 HTTP 并发限流及专门测试，属于工程保障，不应计作新增棋类求解工具。

## 是否真接进模型流程

已经接入，并非只定义函数：`choose_move` 构建局面和合法池 → 模型提候选 → 过滤非法候选、按需要补足 → 调用 `simulate_candidates` → 把模拟表写入第二次提示 → 模型复核 → 证明／安全门检查 → 记录落子和轨迹。

其中原候选坐标的过滤和不足时补齐见 [engine.py:503](https://github.com/xh31563/RL_Homework_Agent/blob/3f089cc3391585af769d6daee954a7bb18c32a28/AGE_Gomoku/src/core/engine.py#L503)。这与此前严格消融 runner 对任何非法候选直接中断的策略不同；A 分支已有程序过滤／补齐，但不等同于“向模型解释错误并重新提议”的恢复循环。

## 默认开关

`enable_tools=True`、`enable_safety_gate=True` 为基础默认值。A 的五项增量默认关闭：

```text
GOMOKU_A_CONTEXT_REPLAY=0
GOMOKU_A_EVIDENCE_BOUND=0
GOMOKU_A_PERCEPTION=0
GOMOKU_A_LOOKAHEAD=0
GOMOKU_A_ADAPTIVE=0
```

仅拉下分支直接运行，不代表五项增强都已启用。`ADAPTIVE` 满足条件时会主动用深度 3 的增强推演，即使独立 `LOOKAHEAD` 开关为 0；这五个开关并不完全正交。0／1／2 是核心模型调用路由，安全纠错和传输重试可能增加实际请求数。

## 与前面 Rapfi／MCP 工作的关系

- A 分支核心是**本地 Python 战术工具与 Harness 策略**；未在其 `src/` 和 A 评测代码中发现 Rapfi、MultiPV 或 MCP server 的接入。模型通过结构化 JSON 提候选／复核，Python 流程负责调用工具。
- 我们前面做的 Rapfi 候选条件化分析、MCP 适配和主动推荐 Top-5 能力核验属于另外一层。当前 8/30→15/30 的严格消融没有使用 A 分支五项增强，也不代表 A 的成绩。
- 现在能确认一部分问题已有现成实现可复用：棋盘／威胁表示、非法候选过滤、条件防守补充、分支证据和安全复核。后续应以这些能力为基础，再评估 Rapfi 主动候选、外部搜索和可恢复提议的增量。
- 合并需要保留两边接口：A 的 `simulate_candidates(..., enhanced_lookahead=None)` 与当前 main 的 `include_branches` 参数不同；两边的分支证据键也不同。A 的引擎构造器没有当前 Memory 扩展参数和本轮新增的 `candidate_analyzer`。不宜整文件替换后直接宣称兼容。

## 本次验证与历史成绩边界

已在该远端提交的隔离快照执行：

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
```

**116 项通过，2.820 秒，无真实模型请求。** 日志位于本地 `AGE_Gomoku/reports/feature_a_core_review_20261212_3f089cc/offline-tests.log`；快照和提交元数据在同目录。测试包括扫描棋型、逐应手推演、原棋盘不变、候选证据约束、非法／未评审结果处理、自适应路由及 API 并发。

分支另有 V1／V2 合成题、审计脚本和 A 的实验报告。报告自述 TAAR 与 Baseline 的 8 盘合计各 2 胜 2 负，主要观察为成本减少而非胜率提升；报告也明确标注 B 证明、开发集、模型设置和失败成本的限制。本次没有重跑这些真实实验或独立审计未随提交提供的完整原始 ZIP／JSONL。固定版本阅读入口：[A_HANDOFF](https://github.com/xh31563/RL_Homework_Agent/blob/3f089cc3391585af769d6daee954a7bb18c32a28/AGE_Gomoku/docs/member_a/A_HANDOFF.md)、[A_EXPERIMENT_REPORT](https://github.com/xh31563/RL_Homework_Agent/blob/3f089cc3391585af769d6daee954a7bb18c32a28/AGE_Gomoku/docs/member_a/A_EXPERIMENT_REPORT.md)。
