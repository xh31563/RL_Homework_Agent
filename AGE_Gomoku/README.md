# AGE Gomoku：运行代码

整体结论见[全部实验总结](../docs/全部实验总结与结果分析-20261214.md)；先读[版本与代码说明](../docs/代码结构与版本说明-20261214.md)，再选[实验入口](benchmarks/tool_planning/README.md)。

当前main提供原底座及可插拔工具接口；最新软核验和修改A实验通过独立入口调用，不等于默认核心已合并原始A。原始A位于[reference](reference/feature_a_core_3f089cc/README.md)，每批真实运行版本以本地冻结清单为准。

最新A／A＋工具／A＋Skill／A＋Memory各30场景：9胜18负3未完成／23胜3负4未完成／7胜14负9未完成／8胜1和12负9未完成。共95终局，完整对局仍有初选和对手接口中断。自然题50分、指定战术30分和整局胜负分别统计，不能混为一个分数。

- [工具Python/CLI/MCP](src/tools/README.md)
- [Memory机制](../docs/Memory机制说明.md)
- [证据包及旧Memory棋谱](../docs/results/README.md)
- [待提交清单](../docs/核验与待提交清单-20261214.md)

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
