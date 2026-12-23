# AGE-Gomoku 成员 D 小组交接与实验报告

负责对手接入、实验评测、递归自我改进（RSI）和棋谱复盘。正文成绩使用 DeepSeek Flash 实测。标有 Mock 的记录来自离线模拟，用于检查程序流程。

| 实验 | 结果 |
| --- | --- |
| Exp 1 单手决策 | 在同一盘面比较课程 Option2、Option3 和完整系统，复现了白方第 42 手由 H3 改走 F7 的过程。 |
| Exp 2 模块对照 | [2026-12-23 同批全局分层消融](../../member_d/exp2-global-20261223/README.md)覆盖六组、180 个合法题次和 60 个计划对局槽位，37 盘完赛。 |
| Exp 5 递归自我改进 | 分别测试了改写技能提示、修改选点规则。两轮选点规则实验评估了 8 次提议，采用 1 次。采用的规则在另选四个随机种子测试时，积分由 5/8 降到 3.5/8。 |
| 棋谱与复盘 | 早期归档有 170 盘完整实测对局、8,527 手。全局分层批次另有 37 盘、764 手，每盘提供 TXT、JSON、JSONL 和可离线打开的 HTML。 |


1. 汇总课程报告或制作展示时，先看下方三个实验的成绩与限制。Exp 1 可直接打开白方第 42 手的 HTML，Exp 2 可查看逐题、逐局结果，Exp 5 有一次无效技能修改和一盘真实失利。
2. 核对同一次实验的结果时，从报告打开对应的配置、逐题或逐局记录。棋谱可按实验、种子和执色查找。GitHub 上可下载 HTML 保存到本地，再用浏览器离线打开。[对局索引](../../member_d/replays/对局索引.md) · [实验复核](../../member_d/实验复核.md)
3. 接入已有代码时，从 `AGE_Gomoku/run.py` 调用对局与评测，规则修改位于 `src/evolution/`，复盘入口位于 `src/viz/`。先按本页末尾的离线命令检查。联合测试 M5 时，用与 M4 相同的基础引擎，将已选规则的 `final.policy` 通过 `DefensePolicy.from_dict` 载入，再用 `DefenseEngine(engine, policy)` 包装。对照配置沿用 B 的 `library_tactical_v3` 和 C 的 519 条只读记忆 `AGE_Gomoku/data/memory_cases.json`。[M5 规则代码](../../../src/evolution/defense_policy.py) · [实际使用的规则](../../member_d/urgent-defense-evolution/version_lock.json) · [M4/M5 的配置](../../member_d/skill-memory-rsi/protocol.json)

## Exp 1 白方第 42 手

取一盘白胜实战的前 41 手，让各版本在相同盘面和 85 个相同候选点中选白方下一手。课程 Option2、Option3 都选 E5。原版 Option3 的试走只检查能否立即连成五子，以及对手能否下一手取胜。

使用 A 的分析工具和 B 的技能提示时，模型给出 H3、D8、E7 三个选项并选择 H3。加入 C 的记忆后，模型也选择 H3。两次测试中，强制胜检查都将落点改为 F7。检查得到的走法是 **F7 → F8 → E6 → D5 → H3 → I2 → D7**。历史实战按这七次落子走到白胜。[第 42 手复盘](../../member_d/replays/rulegreedy-seed-26/series_g02_W/index.html#turn=42) · [完整棋谱 TXT](../../member_d/replays/rulegreedy-seed-26/series_g02_W/game.txt) · [各版本的选点记录](../../member_d/course-ablation/exp1-white42.json)

## Exp 2 逐项增加模块的对照实验

### 2026-12-23 同批全局分层消融

DeepSeek Flash 在同一整合工作树上运行六组。课程 Option2、课程 Option3、A 最新核心与五项增强、再加 B 动态技能与强制胜证明、再加 C 双层只读记忆、再加 D 历史急防规则，精确命中依次为 **1、1、18、21、19、21/30**。180 个题次均合法。60 个计划对局槽位均有记录，37 盘完赛，23 盘因课程原版连续三次未给出合法候选而中止。各组按 10 盘计划计分，依次为 **1、0、7.5、7、8、8 分**。[新版实验说明和成绩](../../member_d/exp2-global-20261223/README.md) · [冻结协议](../../member_d/exp2-global-20261223/full/protocol.json) · [逐局核验](../../member_d/exp2-global-20261223/full-verification.json)

历史 B30 曾参与门控，本批按同题回归解释。记忆组与加入旧急防规则后的组在十个配对槽位上的结果一致。规则在留存对局中另查两个候选，改选为零。独立留出需要另行冻结未见题和新换边种子。

### 早期课程基线批次

M0 和 M1 分别运行课程 Option2 与 Option3。M2 使用 A 的棋盘分析和安全检查，M3 加入 B 的技能提示，M4 加入 C 的只读记忆，M5 在 M4 上加用 Exp 5 采用的防守规则。

| 配置 | 答对残局 / 30 | 完赛 / 计划对局 | 胜／和／负 | 完赛平均用时（秒） | 残局 / 完赛 Token |
| --- | ---: | ---: | --- | ---: | ---: |
| M0 课程 Option2 | 1 | 0/10 | — | — | 17,209 / — |
| M1 课程 Option3 | 0 | 0/10 | — | — | 31,077 / — |
| M2 加棋盘分析和安全检查 | 15 | 8/10 | 7／0／1 | 27.14 | 99,759 / 265,081 |
| M3 再加技能提示 | 18 | 8/10 | 7／0／1 | 18.10 | 131,977 / 253,220 |
| M4 再加跨局记忆 | 17 | 8/10 | 7／0／1 | 18.86 | 136,611 / 262,485 |

对手为随机邻域选点、RuleGreedy、课程 MCTS（每手分别搜索 200 次和 500 次）与课程 Option3。每个配置对每个对手用种子 26051 分别执黑、执白各一盘。M2–M4 对两档课程 MCTS 共完成 12 盘，全部获胜。表中胜和负只统计有终局的对局。M0 和 M1 各有两道残局没有给出合法落点，仍按 30 题计算。这批所有组的逐题记录中，题面目标字段均为空。完赛 Token 只计受测方。[首批测试配置](../../member_d/course-ablation/protocol.json) · [逐题结果](../../member_d/course-ablation/exp2-puzzles.json) · [逐局结果](../../member_d/course-ablation/arena-results.json) · [对局中止原因](../../member_d/skill-memory-rsi/historical_audit.json)

### 早期 Skill＋Memory＋RSI 同批对照

为比较 RSI 的影响，M4 和 M5 用同一批 30 道题和相同的对局设置重测，两组都使用同一份 519 条记忆。M5 的新增防守规则会在原候选都被查出有明确败法时，检查少量额外落点，看看能否找到可用的防守着法。

| 配置 | 答对残局 / 30 | 完赛 / 计划对局 | 执黑胜／和／负 | 执白胜／和／负 | 受测方残局 / 对局 Token |
| --- | ---: | ---: | --- | --- | ---: |
| M4 技能提示＋跨局记忆 | 18 | 8/10 | 3／0／1 | 3／0／1 | 136,579 / 231,456 |
| M5 技能提示＋跨局记忆＋RSI 生成的防守规则 | 18 | 8/10 | 3／0／1 | 4／0／0 | 136,559 / 270,543 |

两组在 30 道题上的最终选点全部相同，各有两盘对课程 Option3 的对局中止。两组残局总用时分别为 69.8 和 71.9 秒，对局总用时分别为 207.1 和 228.4 秒，包括有耗时记录的中止对局。[测试配置](../../member_d/skill-memory-rsi/protocol.json) · [逐题结果](../../member_d/skill-memory-rsi/per_puzzle.json) · [逐局结果](../../member_d/skill-memory-rsi/per_game.json) · [用量统计](../../member_d/skill-memory-rsi/summary.json)

#### 一盘失利说明防守规则的局限

种子 26051 下，M5 对 RuleGreedy 执黑。第 27 手，规则检查了模型给出的 E7、G6 和 H4，都找到了白方的取胜走法。它随后多查了 C9、E3，也找到白方的取胜走法，因此保留了模型原选 E7。实战接着走出 **E7 → G6 → E6 → J6**，白方第 30 手连成五子。相同设置下，M4 执黑的 30 手与 M5 完全相同。这个例子说明，规则可以发现已有候选都会输，但检查范围有限，找到败法本身还不能提供可用的替代走法。[M5 第 27 手复盘](../../member_d/replays/skill-memory-rsi/exp2_M5_greedy_26051_X/index.html#turn=27) · [M5 搜索记录](../../member_d/replays/skill-memory-rsi/exp2_M5_greedy_26051_X/game.json) · [M4 同种子棋谱](../../member_d/replays/skill-memory-rsi/exp2_M4_greedy_26051_X/game.json)

M5 比 M4 多赢的一盘来自同一种子下对 RuleGreedy 执白。第 12 手是两盘第一次走出不同的落点，M4 的模型选 F12，M5 的模型选 G11。M5 的记录显示当时不满足防守规则的使用条件，G11 直接来自模型。新增规则在这组实测中改动落点 **0 次**，所以多出的一胜无法归因于它。[M4 第 12 手](../../member_d/replays/skill-memory-rsi/exp2_M4_greedy_26051_O/index.html#turn=12) · [M5 第 12 手](../../member_d/replays/skill-memory-rsi/exp2_M5_greedy_26051_O/index.html#turn=12)

## Exp 5 递归自我改进

### 用 RSI 改写 Skill

实验让模型根据开发题的错例提出一处修改，再用另一批 28 道题比较修改前后的正确数，并检查已答对的 6 道关键题。以 B 原版技能库开始的三次提议中，两次可以评分，正确数均为 26/28，第三次提议格式无效。另试一次仍是 26/28，因此继续使用原版。用 D 的通用规则开始时，三次测试的 28 道题正确数由 24 提高到 26，但在之后另外选取的 30 道题上由 23 降到 22。该组用三个种子各执黑白一次，对局积分由 1/6 升到 4/6。关闭 Skill 的基线为 24/30、4/6。[规则修改与逐题结果](../../member_d/实验复核.md#技能提示改写) · [新题和新种子的测试结果](../../member_d/rsi-start-comparison/summary.json)

#### 一次无效的技能修改

第一次改写给攻防权衡规则 `tempo_control` 增加了检查，要求在决定进攻前确认对手是否仍有一步能同时制造两条威胁的落点。改写前后都答对 26/28。只有两题的对错发生变化，一道由错变对，一道由对变错，而两题在修改前后都没有加载这张技能卡。动态选择技能卡决定了模型会看到哪些提示。仅凭正确数的变化，无法把这两题的变化归因于改写。[改写内容和评分](../../member_d/skill-revision/b-skill/gen_01/rejected.json) · [两版本逐题对照](../../member_d/skill-revision/b-skill/gen_01/paired_puzzles.json)

### 保持技能卡不变，用 RSI 提出新的选点规则

两轮实验用真实败局中落子前的棋盘、候选点和试走结果作为修改依据。每次把新规则与原规则放在同一批残局和对局设置下比较。综合分为 70% 残局分加 30% 对局积分率。残局分由精确命中率（75%）和可接受答案命中率（25%）组成，对局胜、和、负分别计 1、0.5、0 分。新规则必须比原规则高至少 0.01，且保住原本答对的每一道关键题。

| 改动 | 参加比较的样本 | 是否采用 | 用四个新种子对弈，修改前 → 选定版本 |
| --- | --- | --- | --- |
| 搜索更多步，验证候选点能否强制取胜 | 5 次提议、360 题次、40 盘 | 5 次均未采用 | 5/8 → 6.5/8，两次运行使用同一规则 |
| 候选防守着法均有明确败法时，多查几个点 | 3 次提议、216 题次、24 盘 | 第一次综合分高 0.089167 且保住 6 道关键题，采用。第二、三次分别低 0.126667 和 0.098333，未采用 | 5/8 → 3.5/8，采用的规则更改落点 0 次 |

![搜索更多步的五次提议及原规则的残局成绩、对局积分和综合分](exp5-proof-search-gate.png)

两轮在上述比较和之后的新种子对局中都关闭了跨局记忆。每轮用四个此前未用于规则选择的种子，每个版本分别执黑、执白，共 16 盘。第一轮两次运行的规则完全相同，积分仍然不同。第二轮在采用规则的新种子对局中没有观察到收益。第一轮曾有两次替换模型落点，可在对应手数查看。[搜索更多步的实验](../../member_d/实验复核.md#强制胜搜索) · [扩大防守候选范围的实验](../../member_d/实验复核.md#扩大防守候选范围) · [第 75 手 E11 改走 I12](../../member_d/replays/gated-proof-search/gen02_candidate_g03_B/index.html#turn=75) · [第 99 手 L1 改走 K2](../../member_d/replays/gated-proof-search/gen03_candidate_g03_B/index.html#turn=99)

## 查看复盘与验证程序

保存 HTML 后可在浏览器离线打开，查看落子前的棋盘、四个方向的棋子排列、模型候选点、试走结果和安全检查。每盘另有 TXT、JSON 和逐手 JSONL。以下命令在仓库的 `AGE_Gomoku/` 目录中执行。课程原版 MCTS 需要 NumPy。D 分支全量单测通过 83 项，先前整合版本通过 186 项、跳过 17 项。[复盘索引](../../member_d/replays/对局索引.md) · [分次成绩和实验设置](../../member_d/实验复核.md)

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests
python3 -m src.viz outputs/member_d/replays/rulegreedy-seed-26/series_g02_W/game.jsonl /tmp/gomoku-replay.html
python3 run.py --mode live --mock --opponent course-mcts --mcts-searches 200 --side white \
  --memory-path /tmp/gomoku-mock-memory.json --output-dir /tmp/gomoku-mcts-offline
```

组内仍需决定是否用兼容处理重测中止对局，还未分别验证两种 RSI 设置在有无记忆时的表现，也未单测 C 的反馈对模型提出修改的影响。C 提供的独立 Gomocup 评分表缺少原始棋谱，尚无法核对是否和其他题目重复。课堂 PPT 和录屏待组内汇总。[对局中止记录](../../member_d/skill-memory-rsi/historical_audit.json) · [题库来源核对](../../member_d/course-ablation/c-source-audit.json)

## 12 月 11 日以来提交给小组的内容

下表路径相对于 `AGE_Gomoku/`。表内实验目录对应本次确认的实验配置，12 月 11 日已经发布的试跑、无记忆基线和早期复盘仍可按原路径查阅。

| 更新 | 文件 |
| --- | --- |
| 对局与评测入口、课程 MCTS 适配 | `run.py`、`src/arena/evaluator.py`、`src/arena/course_mcts.py` |
| 技能规则改写、规则评测和应用 | `src/evolution/evolver.py`、`rsi_loop.py`、`policy_proposer.py`、`policy_runtime.py`、`proof_policy.py`、`defense_policy.py`、`general_rule/general_decision.md`，均位于 `src/evolution/` |
| 复盘与测试 | `src/viz/__main__.py`、`game_jsonl.py`、`html_replay.py`，以及 `tests/test_arena_rsi.py`、`tests/test_proof_policy.py` |
| 组员交接与图表 | `outputs/final_report/member_d/README.md`（本页）、`exp5-proof-search-gate.png`。旧成果首页 `outputs/member_d/README.md` 链接到本页。 |
| 逐题、逐局及配置 | `outputs/member_d/` 中的 `course-ablation/`、`gated-proof-search/`、`rsi-start-comparison/`、`skill-memory-rsi/`、`skill-revision/`、`urgent-defense-evolution/`，以及 `实验复核.md`、`metrics-recalculated.json` |
| 完整对局 | `outputs/member_d/replays/`，含 170 盘的 `game.txt`、`game.json`、`game.jsonl`、`index.html`，另有 Markdown／CSV 索引及文件校验值 |
