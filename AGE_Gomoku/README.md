# AGE-Gomoku：Memory模块与代理集成

本目录为15×15自由五子棋代理。Memory实验的完整整理请阅读：

- [项目首页](../README.md)与[方案／结果总览](../docs/Memory实验总览.md)
- [局部、分支与整局Memory机制](../docs/Memory机制说明.md)
- [精简证据与离线棋谱](../docs/results/README.md)
- [提交边界与复现条件](../docs/提交与复现.md)

最新有效搜索对手四组复测：无记忆2胜5负、仅局部3胜4负、仅整局2胜5负、结合3胜4负；各7盘、Skill关闭、同8倍本地节点上限。496次对手应手全部完成有效搜索；两次表面改善均存在同提示不同输出证据，尚未证明Memory稳定增益。

## 本地使用与验证

```bash
python3 -m unittest discover -s tests -v
python3 -m benchmarks.memory.export_review --verify
```

新检出仓库可运行离线机制测试和精简证据校验；依赖完整本地归档的测试会跳过。本机完整看板启动方式为`python3 -m benchmarks.memory.serve_dashboard start --open`，需要被忽略的完整`reports/`目录；下载仓库的读者可改用[自包含离线棋谱页](../docs/results/replay.html)。

## Memory接入

旧接口`EpisodicMemoryStore`保持可用，工作副本在[data/](data/README.md)。分支实验需显式构造`PlanMemoryStore(cases_path, plans_path)`并设置`sim_depth=3, preserve_memory_candidates=True`；加深预算用`continuation_node_budget`与`continuation_max_plies`。新四组实验的`LocalSummaryStore`、`WholeGameMemoryStore`、`CombinedMemoryStore`位于[src/memory/episodes.py](src/memory/episodes.py)。

保留无记忆首次提议的全部3候选，最多补至5个；验证复用共同工具表。Memory只提供上下文与候选，不强制执行历史落点。更多字段、冲突处理与尚未修复的问题见机制说明。

下面保留原项目与队友模块的对接约定。它们描述集成接口，不代表本轮额外实现或新增实验收益。

## 对接接口

- C 继续实现 `memory_store.retrieve(ctx: BoardContext) -> MemoryHint`。棋盘是 `board_matrix[x][y]`，落子历史为按时间排序的零起点 `(x, y)`，当前执子方为黑 `1`、白 `-1`。可用 `src.common.board_utils.label` 与 `xy` 在坐标和 `H8` 这类棋盘标记间转换。
- `MemoryHint` 使用 `matched_case_ids`、`mapped_warnings`、`prompt_text`。引擎将记忆提示和战术卡分别加入候选提议。选择记忆案例时以当前棋盘视角重新映射落点。
- `TurnTrace` 中 `memory_hits` 和 `memory_warnings` 来自 C。B 提供 `active_skills`、`skill_candidate_checks`、`skill_checked_candidates` 和 `model_selected_move`，方便联合区分记忆提示、战术检查和最终落子的影响。

## 接入 B 当前分支

- 构建 `SkillRouter` 时传入指向 [当前 Skill 卡目录](src/skills/library_tactical_v3/) 的 `SkillLibrary`。斜线卡提供候选的有效活三轴线，攻守权衡卡列出对方仍可走的交叉点。两种核查都给出候选事实，最终依旧由引擎走正常的模型决策流程。
- B 的独立 [v4 真实模型结果](reports/v4_live_validation/paired_summary.json) 固定关闭记忆。C 做记忆消融时固定同一 Skill 版本和路由，仅切换记忆，按同一盘面配对。独立回归题的账与主评测分开。
- [v4 题库](benchmarks/puzzles/puzzles_v4.json) 每题含棋谱来源和原局编号。需要从开发棋局提炼记忆时用 `split=dev`，其余测试棋局及其对称变换留在评测侧，避免记忆库直接命中原题。


- [Gomocup 2026 B 基线交接](reports/gomocup_2026/README.md) 提供冻结的 48 题、逐题三组结果和复跑入口。C 做同题记忆消融时，固定 B 的 Skill 设置，只切换记忆，按 `puzzle_id` 配对。
