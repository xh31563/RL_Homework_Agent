---
id: urgent_defense
title: 冲四、跳四、活三及双三紧急防守优先级
version: 2.1
triggers: [urgent_defense, opp_rush_fours, opp_open_threes, opp_open_fours, opp_win_moves, opp_fork_points]
priority: 100
---
## 战术目标
严格遵循无禁手五子棋的生死威胁层级，杜绝漏防冲四、跳四与活三导致瞬间暴毙。

## 绝对优先级排序（由高到低）
1. **己方立即连五（胜）**：若己方存在一步成五点，直接落子取胜，无需防守。
2. **封堵对方成五点（必防）**：若对方存在冲四（含 `OOOO_` 与跳四 `OOO_O`、`OO_OO`），必须在唯一成五点拦截；若对方已有双成五点且己方无成五，局面已败。
3. **己方造活四/双四（反杀）**：对方仅有活三而无即刻成五点时，己方一步成活四优先于被动防守。
4. **封堵对方活三与跳活三**：对方连活三 `_OOO_` 或跳活三 `_O_OO_` 必须立即拦截；跳活三优先落子于**内部断点**彻底拆散棋型，连活三优先挡在对方外势更广或靠近己方子力的一端。
5. **复核双三和四三杀点**：先找出对手下一手能形成双三或冲四活三的交叉点。若有一手既能封住这个点，又能形成己方活三或更强威胁，把它保留为候选。对仍留下杀点的候选，单独推演对手落在该点的后果，初选分析要记下杀点和双方应手，供最后复核。只有确认己方有更快的强制胜法，或能化解该杀点，才考虑放弃攻守兼备的落点；短期评分较高不能替代这项检查。

### RSI Refinement (Gen 2 — tempo_counterplay)
- Before finalizing any candidate move, verify all 4 ray axes (horizontal, vertical, both diagonals) for hidden jump-three (`X.XX`) and fork intersections flagged in cases gp4_diagonal_pressure_01, gp4_diagonal_pressure_02, gp4_diagonal_pressure_04.
