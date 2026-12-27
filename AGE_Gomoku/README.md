# AGE Gomoku：核心工程与统一命令行入口

全仓架构与跨成员评测口径见[全仓统一架构与评测协议说明](../docs/全仓统一架构与评测协议说明-20261226.md)，四位成员全部历史实验的标准化对照见[全仓历史实验标准化总表](../docs/unified_results/README.md)。

## 当前代码集成状态

当前主分支已在 `src/core/` 中完整合入成员 A 的五项推理增强与并发限流实现（含上下文重放、复核候选证据约束、增强射线锚点感知、三半步威胁推演与自适应调用预算）。为保护早期批次回归测试，直接实例化底层引擎时环境变量 `GOMOKU_A_*` 默认保持关闭；通过统一评测模式 `--mode unified-eval`（或 `--ablation-suite course`、`--a-enhancements all`）调用时，引擎通过构造参数显式开启五项增强，无需改写全局环境变量。原始分支快照仍只读保留在[reference/feature_a_core_3f089cc/](reference/feature_a_core_3f089cc/README.md)供哈希比对。

- 成员 A 独立基准与报告：[benchmarks/member_a/](benchmarks/member_a/README.md) · [docs/member_a/A_EXPERIMENT_REPORT.md](docs/member_a/A_EXPERIMENT_REPORT.md)
- 成员 B 战术提示卡与评测：[src/skills/library_tactical_v3/](src/skills/library_tactical_v3/) · [Gomocup 48 题带目标评测](reports/gomocup_2026/README.md) · [扩展 32 题无目标提示盲测](reports/gomocup_2026/no_objective_extension/README.md)
- 成员 C 双层记忆与工具链：[Memory 专项深度分析](../docs/Memory模块专项实验整理与深度分析-20261227.md) · [Memory 机制说明](../docs/Memory机制说明.md) · [精简证据包](../docs/results/README.md) · [工具 Python/CLI/MCP 接口](src/tools/README.md) · [工具实验入口](benchmarks/tool_planning/README.md)
- 全组正交单因子主证据与联调归档：[outputs/orthogonal_hard24_arena_20261227/README.md](outputs/orthogonal_hard24_arena_20261227/README.md)（`U03` 校准困难中盘 24 题与双层对弈 `O0..O7`） · [outputs/orthogonal_member_a_v2_20261227/README.md](outputs/orthogonal_member_a_v2_20261227/README.md)（`U02` 战术盲测与效率 `O0..O7`） · [outputs/unified_m0_m6_20261226/README.md](outputs/unified_m0_m6_20261226/README.md)（`U01` 顺序联调 `M0..M6`）
- 成员 D 竞技场、自演化与棋谱：[成员 D 最终交接报告](outputs/final_report/member_d/README.md) · [整合六组全局消融](outputs/member_d/exp2-global-20261223/README.md) · [170 盘离线棋谱索引](outputs/member_d/replays/对局索引.md)

---

## 本地环境配置（`.env.local`）

将目录下的 [.env.example](.env.example) 复制为 `.env.local`（已被 `.gitignore` 排除，切勿提交真实密钥）：

```bash
cp .env.example .env.local
```

`src/config.py` 在所有非 `--mock` 模式下统一解析 `.env.local` 与 `GOMOKU_*` 环境变量，支持通用 OpenAI 兼容网关、主模型与反思模型分离、HTTP 并发限流上限、成员 A 五项增强开关以及外部 Rapfi 引擎路径。

---

## `run.py` 统一命令行速查

在 `AGE_Gomoku/` 目录中执行：

```bash
# 1. 全离线零成本完整功能演示（对弈 + 文本棋谱 + HTML 复盘 + 败局反思 + 1 代门控演化）
PYTHONDONTWRITEBYTECODE=1 python3 run.py --mode demo-offline --output-dir /tmp/age_demo

# 2. 推荐统一评测入口：运行 O0..O7 八组正交单因子消融（或 M0..M6 七组联调）并导出 Result Schema v2
PYTHONDONTWRITEBYTECODE=1 python3 run.py --mode unified-eval --mock \
  --configs O0,O1,O2,O3,O4,O5,O6,O7 --benchmark gomocup-hard24 --max-puzzles 3 \
  --no-puzzle-objective --puzzle-radius 1 \
  --opponents greedy --num-games 2 --seed 26051 --opening-mode balanced_prefixes \
  --external-tool local --output-dir /tmp/age_orthogonal_o0_o7

# 3. 战术题库无题面目标盲测三组对照（复现成员 B 无提示评测协议）
PYTHONDONTWRITEBYTECODE=1 python3 run.py --mode skill-compare --mock \
  --benchmark gomocup --puzzle-split holdout --max-puzzles 3 \
  --no-puzzle-objective --puzzle-radius 1 --skill-library v3 \
  --output-dir /tmp/age_b_no_objective

# 4. 单场对弈（支持对手 random / greedy / mcts-pure / course-mcts / mcts200 / mcts500 / option3-strict / option3-adapter / rapfi）
PYTHONDONTWRITEBYTECODE=1 python3 run.py --mode live --mock \
  --opponent course-mcts --mcts-searches 200 --side white \
  --skill-library v3 --memory-mode combined --a-enhancements all --rsi-defense-policy \
  --output-dir /tmp/age_live_integrated

# 5. 验证课程原始接口 Option2/game.py:play_game 100% 兼容
PYTHONDONTWRITEBYTECODE=1 python3 run.py --compat-option2 --mock --seed 26
```

### 关键参数说明
- `--benchmark`：支持校准自然中盘 `gomocup-hard24`（24 题逐候选续局估值）与 `gomocup-calibrated`（30 题校准集）、`member-a-v1`（64 题）、`member-a-v2`（32 题）、`gomocup`（48 题）、`b30`（30 题旧子集）以及 `v1..v4`；搭配 `--no-puzzles` 可仅运行整盘对弈。
- `--configs`：支持八组正交单因子预设 `O0..O7`（以 `O2` 完整 A 底座为公共星型锚点）、七组顺序联调预设 `M0..M6` 以及兼容旧预设 `legacy-M0..M5`。
- `--no-puzzle-objective` 与 `--puzzle-radius`：控制残局评测是否向模型传递题面战术目标文本，以及残局候选邻域半径（默认 `1`，独立于整盘对弈的 `--candidate-radius` 默认 `2`）。
- `--skill-library {v1,v2,v3}` 与 `--memory-mode {default,legacy,combined,local-plans,whole-games,none}`：支持一键切换第三版战术提示卡库与成员 C 双层只读记忆库 `CombinedMemoryStore`。
- `--ablation-suite {legacy,course}`：`--mode ablation` 默认保留 `legacy` 以兼容早期竞技场回归测试，指定 `course` 时运行整合版 `M0..M6` 统一评测。

---

## 离线测试与证据完整性验证

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
PYTHONDONTWRITEBYTECODE=1 python3 -m benchmarks.tool_planning.catalog verify
PYTHONDONTWRITEBYTECODE=1 python3 -m benchmarks.memory.export_review --verify
PYTHONDONTWRITEBYTECODE=1 python3 -m src.unified.history_indexer --verify
PYTHONDONTWRITEBYTECODE=1 python3 -m benchmarks.member_a.evaluate --mode audit --output /tmp/age_a_v1_audit
PYTHONDONTWRITEBYTECODE=1 python3 -m benchmarks.member_a.evaluate_v2 --mode audit --output /tmp/age_a_v2_audit
```

模块对接接口说明：
- **跨局记忆接口**：存储类实现 `retrieve(ctx: BoardContext) -> MemoryHint`（或 `retrieve_verified`）。推荐在无污染评测中使用 `src/memory/episodes.py` 中的 `CombinedMemoryStore` 加载 `docs/results/memories/training_v015.json` 与 `whole_training15.json`，并开启 `preserve_memory_candidates=True` 保留无记忆初选的全部候选。
- **动态战术卡接口**：`SkillRouter` 加载 `src/skills/library_tactical_v3/`，除生成提示卡文本外，还在满足几何触发条件时输出 `check_diagonal_lines` 与 `check_counterplay` 候选核查事实。
- **局内候选分析工具接口**：`GomokuHarnessEngine` 通过 `candidate_analyzer` 参数接入本地续算分析器、直连 Rapfi 分析器或通过标准输入输出通信的 `MCPCandidateAnalyzer`。
