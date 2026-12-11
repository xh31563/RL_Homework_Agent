# AGE-Gomoku｜B → C 接入说明

## 对接接口

- C 继续实现 `memory_store.retrieve(ctx: BoardContext) -> MemoryHint`。棋盘是 `board_matrix[x][y]`，落子历史为按时间排序的零起点 `(x, y)`，当前执子方为黑 `1`、白 `-1`。可用 `src.common.board_utils.label` 与 `xy` 在坐标和 `H8` 这类棋盘标记间转换。
- `MemoryHint` 使用 `matched_case_ids`、`mapped_warnings`、`prompt_text`。引擎将记忆提示和战术卡分别加入候选提议。选择记忆案例时以当前棋盘视角重新映射落点。
- `TurnTrace` 中 `memory_hits` 和 `memory_warnings` 来自 C。B 提供 `active_skills`、`skill_candidate_checks`、`skill_checked_candidates` 和 `model_selected_move`，方便联合区分记忆提示、战术检查和最终落子的影响。

## 接入 B 当前分支

- 构建 `SkillRouter` 时传入指向 [当前 Skill 卡目录](src/skills/library_tactical_v3/) 的 `SkillLibrary`。斜线卡提供候选的有效活三轴线，攻守权衡卡列出对方仍可走的交叉点。两种核查都给出候选事实，最终依旧由引擎走正常的模型决策流程。
- B 的独立 [v4 真实模型结果](reports/v4_live_validation/paired_summary.json) 固定关闭记忆。C 做记忆消融时固定同一 Skill 版本和路由，仅切换记忆，按同一盘面配对。独立回归题的账与主评测分开。
- [v4 题库](benchmarks/puzzles/puzzles_v4.json) 每题含棋谱来源和原局编号。需要从开发棋局提炼记忆时用 `split=dev`，其余测试棋局及其对称变换留在评测侧，避免记忆库直接命中原题。


- [Gomocup 2026 B 基线交接](reports/gomocup_2026/README.md) 提供冻结的 48 题、逐题三组结果和复跑入口。C 做同题记忆消融时，固定 B 的 Skill 设置，只切换记忆，按 `puzzle_id` 配对。
