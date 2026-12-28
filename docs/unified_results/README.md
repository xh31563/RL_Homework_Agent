# 全仓历史实验无损标准化索引总表（Result Schema v2）

本目录由 `python -m src.unified.history_indexer build` 纯只读扫描全仓四位成员（A、B、C、D）已提交的真实实验证据自动生成，并可通过 `python -m src.unified.history_indexer --verify` 离线核验全部源证据文件的 SHA-256 与 Schema v2 结构完整性。

为防止不同评测协议跨口径混算，下表严格按**任务类型、是否提供题面战术目标、开局协议与对手档位**分表呈现；原始冻结文件未做任何字节修改。

- **收录实验总批次**：**43** 项（全组整合：5 项，成员 A：1 项，成员 B：4 项，成员 C：25 项，成员 D：8 项）
- **校验源证据引用数**：**65** 处（全部通过 SHA-256 完整性核对）

---

## 表一：无题面目标盲测残局评测（`blind_tactical_puzzles`，`use_puzzle_objective=False`）

模型仅接收棋盘状态与合法候选点，不传入题面指定战术名称，裁判按冻结正解集合评分。

| 实验 ID | 成员 | 题库 | 模型 | 组别 | 完成/计划 | 精确命中 | 完成准确率 | 逻辑调用 | 总 Token |
| --- | :---: | --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| `U01_unified_m0_m6_global_20261226` | TEAM | `b30` | `deepseek-v4.1-flash-mb` | `M0` | 30/30 | 2/30 | 6.7% | 62 | 78,166 |
| `U01_unified_m0_m6_global_20261226` | TEAM | `b30` | `deepseek-v4.1-flash-mb` | `M1` | 30/30 | 1/30 | 3.3% | 137 | 177,049 |
| `U01_unified_m0_m6_global_20261226` | TEAM | `b30` | `deepseek-v4.1-flash-mb` | `M2` | 30/30 | 17/30 | 56.7% | 320 | 3,890,814 |
| `U01_unified_m0_m6_global_20261226` | TEAM | `b30` | `deepseek-v4.1-flash-mb` | `M3` | 30/30 | 21/30 | 70.0% | 174 | 2,563,402 |
| `U01_unified_m0_m6_global_20261226` | TEAM | `b30` | `deepseek-v4.1-flash-mb` | `M4` | 30/30 | 21/30 | 70.0% | 194 | 3,164,890 |
| `U01_unified_m0_m6_global_20261226` | TEAM | `b30` | `deepseek-v4.1-flash-mb` | `M5` | 30/30 | 20/30 | 66.7% | 189 | 3,064,817 |
| `U01_unified_m0_m6_global_20261226` | TEAM | `b30` | `deepseek-v4.1-flash-mb` | `M6` | 30/30 | 20/30 | 66.7% | 254 | 2,507,283 |
| `U02_orthogonal_tactical_taar_v2_20261227` | TEAM | `member-a-v2` | `deepseek-v4.1-flash-mb` | `O0` | 26/32 | 4/20 | 20.0% | 63 | 94,117 |
| `U02_orthogonal_tactical_taar_v2_20261227` | TEAM | `member-a-v2` | `deepseek-v4.1-flash-mb` | `O1` | 32/32 | 24/24 | 100.0% | 64 | 889,893 |
| `U02_orthogonal_tactical_taar_v2_20261227` | TEAM | `member-a-v2` | `deepseek-v4.1-flash-mb` | `O2` | 32/32 | 24/24 | 100.0% | 64 | 889,565 |
| `U02_orthogonal_tactical_taar_v2_20261227` | TEAM | `member-a-v2` | `deepseek-v4.1-flash-mb` | `O3` | 32/32 | 24/24 | 100.0% | 40 | 649,283 |
| `U02_orthogonal_tactical_taar_v2_20261227` | TEAM | `member-a-v2` | `deepseek-v4.1-flash-mb` | `O4` | 32/32 | 24/24 | 100.0% | 64 | 988,304 |
| `U02_orthogonal_tactical_taar_v2_20261227` | TEAM | `member-a-v2` | `deepseek-v4.1-flash-mb` | `O5` | 32/32 | 24/24 | 100.0% | 64 | 889,415 |
| `U02_orthogonal_tactical_taar_v2_20261227` | TEAM | `member-a-v2` | `deepseek-v4.1-flash-mb` | `O6` | 32/32 | 24/24 | 100.0% | 64 | 434,113 |
| `U02_orthogonal_tactical_taar_v2_20261227` | TEAM | `member-a-v2` | `deepseek-v4.1-flash-mb` | `O7` | 32/32 | 24/24 | 100.0% | 40 | 399,525 |
| `U03_orthogonal_hard24_calibrated_arena_20261227` | TEAM | `gomocup-hard24` | `deepseek-v4.1-flash-mb` | `O0` | 24/24 | 5/24 | 20.8% | 65 | 88,745 |
| `U03_orthogonal_hard24_calibrated_arena_20261227` | TEAM | `gomocup-hard24` | `deepseek-v4.1-flash-mb` | `O1` | 24/24 | 11/24 | 45.8% | 538 | 6,736,081 |
| `U03_orthogonal_hard24_calibrated_arena_20261227` | TEAM | `gomocup-hard24` | `deepseek-v4.1-flash-mb` | `O2` | 24/24 | 11/24 | 45.8% | 578 | 6,966,904 |
| `U03_orthogonal_hard24_calibrated_arena_20261227` | TEAM | `gomocup-hard24` | `deepseek-v4.1-flash-mb` | `O3` | 24/24 | 11/24 | 45.8% | 425 | 6,081,148 |
| `U03_orthogonal_hard24_calibrated_arena_20261227` | TEAM | `gomocup-hard24` | `deepseek-v4.1-flash-mb` | `O4` | 24/24 | 10/24 | 41.7% | 264 | 3,868,930 |
| `U03_orthogonal_hard24_calibrated_arena_20261227` | TEAM | `gomocup-hard24` | `deepseek-v4.1-flash-mb` | `O5` | 24/24 | 12/24 | 50.0% | 381 | 4,931,945 |
| `U03_orthogonal_hard24_calibrated_arena_20261227` | TEAM | `gomocup-hard24` | `deepseek-v4.1-flash-mb` | `O6` | 24/24 | 11/24 | 45.8% | 430 | 3,261,516 |
| `U03_orthogonal_hard24_calibrated_arena_20261227` | TEAM | `gomocup-hard24` | `deepseek-v4.1-flash-mb` | `O7` | 24/24 | 11/24 | 45.8% | 360 | 3,805,208 |
| `U04_memory_v2_ablation_20261228` | TEAM | `gomocup-hard24` | `deepseek-v4.1-flash-mb` | `O2` | 24/24 | 12/24 | 50.0% | 778 | 9,630,929 |
| `U04_memory_v2_ablation_20261228` | TEAM | `gomocup-hard24` | `deepseek-v4.1-flash-mb` | `O4` | 24/24 | 11/24 | 45.8% | 708 | 9,343,611 |
| `U04_memory_v2_ablation_20261228` | TEAM | `gomocup-hard24` | `deepseek-v4.1-flash-mb` | `O4v2` | 24/24 | 11/24 | 45.8% | 840 | 10,332,619 |
| `U05_memory_settings_sweep_20261228` | TEAM | `gomocup-hard24` | `deepseek-v4.1-flash-mb` | `Mem0` | 24/24 | 11/24 | 45.8% | 418 | 5,124,600 |
| `U05_memory_settings_sweep_20261228` | TEAM | `gomocup-hard24` | `deepseek-v4.1-flash-mb` | `Mem1` | 24/24 | 10/24 | 41.7% | 320 | 2,048,551 |
| `U05_memory_settings_sweep_20261228` | TEAM | `gomocup-hard24` | `deepseek-v4.1-flash-mb` | `Mem2` | 24/24 | 10/24 | 41.7% | 400 | 5,164,712 |
| `U05_memory_settings_sweep_20261228` | TEAM | `gomocup-hard24` | `deepseek-v4.1-flash-mb` | `Mem3` | 24/24 | 11/24 | 45.8% | 294 | 3,852,770 |
| `U05_memory_settings_sweep_20261228` | TEAM | `gomocup-hard24` | `deepseek-v4.1-flash-mb` | `Mem4` | 24/24 | 11/24 | 45.8% | 436 | 5,784,978 |
| `U05_memory_settings_sweep_20261228` | TEAM | `gomocup-hard24` | `deepseek-v4.1-flash-mb` | `Mem5` | 24/24 | 11/24 | 45.8% | 602 | 7,858,468 |
| `U05_memory_settings_sweep_20261228` | TEAM | `gomocup-hard24` | `deepseek-v4.1-flash-mb` | `Mem6` | 24/24 | 10/24 | 41.7% | 528 | 6,525,689 |
| `B03_gomocup_2026_no_objective_32` | B | `gomocup` | `deepseek-v4-flash` | `none` | 32/32 | 17/32 | 53.1% | 64 | 99,041 |
| `B03_gomocup_2026_no_objective_32` | B | `gomocup` | `deepseek-v4-flash` | `all` | 32/32 | 22/32 | 68.8% | 64 | 174,984 |
| `B03_gomocup_2026_no_objective_32` | B | `gomocup` | `deepseek-v4-flash` | `dynamic` | 32/32 | 19/32 | 59.4% | 64 | 132,428 |
| `D10_exp1_white_turn42` | D | `series_g02_W_turn42` | `deepseek-flash` | `M0` | 1/1 | 0/1 | 0.0% | — | — |
| `D10_exp1_white_turn42` | D | `series_g02_W_turn42` | `deepseek-flash` | `M1` | 1/1 | 0/1 | 0.0% | — | — |
| `D10_exp1_white_turn42` | D | `series_g02_W_turn42` | `deepseek-flash` | `M3` | 1/1 | 1/1 | 100.0% | — | — |
| `D10_exp1_white_turn42` | D | `series_g02_W_turn42` | `deepseek-flash` | `M4` | 1/1 | 1/1 | 100.0% | — | — |
| `D12_early_course_ablation_m0_m4` | D | `b30` | `deepseek-flash` | `M0` | 28/30 | 1/28 | 3.6% | 37 | 17,209 |
| `D12_early_course_ablation_m0_m4` | D | `b30` | `deepseek-flash` | `M1` | 28/30 | 0/28 | 0.0% | 65 | 31,077 |
| `D12_early_course_ablation_m0_m4` | D | `b30` | `deepseek-flash` | `M2` | 30/30 | 15/30 | 50.0% | 60 | 99,759 |
| `D12_early_course_ablation_m0_m4` | D | `b30` | `deepseek-flash` | `M3` | 30/30 | 18/30 | 60.0% | 60 | 131,977 |
| `D12_early_course_ablation_m0_m4` | D | `b30` | `deepseek-flash` | `M4` | 30/30 | 17/30 | 56.7% | 60 | 136,611 |
| `D12b_skill_memory_rsi_519cases` | D | `b30` | `deepseek-flash` | `M4` | 30/30 | 18/30 | 60.0% | 166 | 368,035 |
| `D12b_skill_memory_rsi_519cases` | D | `b30` | `deepseek-flash` | `M5` | 30/30 | 18/30 | 60.0% | 182 | 407,102 |
| `D13_exp5_rsi_skill_revision` | D | `b30` | `deepseek-flash` | `d_start` | 30/30 | 23/30 | 76.7% | 270 | 480,312 |
| `D13_exp5_rsi_skill_revision` | D | `b30` | `deepseek-flash` | `d_final` | 30/30 | 22/30 | 73.3% | 576 | 1,008,384 |
| `D13_exp5_rsi_skill_revision` | D | `b30` | `deepseek-flash` | `b_shared` | 30/30 | 23/30 | 76.7% | 362 | 803,059 |
| `D13_exp5_rsi_skill_revision` | D | `b30` | `deepseek-flash` | `no_skill` | 30/30 | 24/30 | 80.0% | 289 | 502,200 |
| `D16_exp2_global_20261223_m0_m5` | D | `b30` | `deepseek-flash` | `M0` | 30/30 | 1/30 | 3.3% | 54 | 26,045 |
| `D16_exp2_global_20261223_m0_m5` | D | `b30` | `deepseek-flash` | `M1` | 30/30 | 1/30 | 3.3% | 84 | 40,169 |
| `D16_exp2_global_20261223_m0_m5` | D | `b30` | `deepseek-flash` | `M2` | 30/30 | 18/30 | 60.0% | 334 | 1,928,571 |
| `D16_exp2_global_20261223_m0_m5` | D | `b30` | `deepseek-flash` | `M3` | 30/30 | 21/30 | 70.0% | 146 | 1,050,991 |
| `D16_exp2_global_20261223_m0_m5` | D | `b30` | `deepseek-flash` | `M4` | 30/30 | 19/30 | 63.3% | 166 | 1,293,375 |
| `D16_exp2_global_20261223_m0_m5` | D | `b30` | `deepseek-flash` | `M5` | 30/30 | 21/30 | 70.0% | 150 | 1,174,562 |

---

## 表二：带题面目标提示残局评测（`objective_puzzles`，`use_puzzle_objective=True`）

模型除盘面与候选点外接收题面战术目标描述（如制造双活三或封堵冲四活三），不可与表一盲测准确率直接混算。

| 实验 ID | 成员 | 题库 | 模型 | 组别 | 完成/计划 | 精确命中 | 完成准确率 | 总/输入 Token |
| --- | :---: | --- | --- | --- | ---: | ---: | ---: | ---: |
| `B00_v4_tactical_v3_paired` | B | `v4` | `deepseek-v4-flash` | `none` | 44/44 | 30/44 | 68.2% | 132,220 |
| `B00_v4_tactical_v3_paired` | B | `v4` | `deepseek-v4-flash` | `all` | 42/44 | 39/42 | 92.9% | 226,221 |
| `B00_v4_tactical_v3_paired` | B | `v4` | `deepseek-v4-flash` | `dynamic` | 44/44 | 38/44 | 86.4% | 173,630 |
| `B01_v4_live_validation` | B | `v4` | `deepseek-v4-flash` | `none` | 44/44 | 32/44 | 72.7% | 138,369 |
| `B01_v4_live_validation` | B | `v4` | `deepseek-v4-flash` | `all` | 44/44 | 35/44 | 79.5% | 221,772 |
| `B01_v4_live_validation` | B | `v4` | `deepseek-v4-flash` | `dynamic` | 44/44 | 34/44 | 77.3% | 170,521 |
| `B02_gomocup_2026_with_objective` | B | `gomocup` | `deepseek-v4-flash` | `none` | 48/48 | 34/48 | 70.8% | 150,196 |
| `B02_gomocup_2026_with_objective` | B | `gomocup` | `deepseek-v4-flash` | `all` | 48/48 | 42/48 | 87.5% | 261,714 |
| `B02_gomocup_2026_with_objective` | B | `gomocup` | `deepseek-v4-flash` | `dynamic` | 48/48 | 43/48 | 89.6% | 200,892 |
| `C_M02` | C | `v1-30` | `deepseek-v4.1-flash-mb` | `all_initial` | 30/30 | 29/30 | 96.7% | 378,963 |
| `C_M02` | C | `v1-30` | `deepseek-v4.1-flash-mb` | `all_final` | 30/30 | 28/30 | 93.3% | 355,791 |
| `C_M02` | C | `v1-30` | `deepseek-v4.1-flash-mb` | `holdout_initial` | 28/28 | 27/28 | 96.4% | 358,764 |
| `C_M02` | C | `v1-30` | `deepseek-v4.1-flash-mb` | `holdout_final` | 28/28 | 26/28 | 92.9% | 334,418 |
| `C_M02` | C | `v1-30` | `deepseek-v4.1-flash-mb` | `regression_initial` | 2/2 | 2/2 | 100.0% | 20,199 |
| `C_M02` | C | `v1-30` | `deepseek-v4.1-flash-mb` | `regression_final` | 2/2 | 2/2 | 100.0% | 21,373 |
| `C_M03` | C | `v1-30` | `deepseek-v4.1-flash-mb` | `all_no_memory` | 30/30 | 25/30 | 83.3% | 241,032 |
| `C_M03` | C | `v1-30` | `deepseek-v4.1-flash-mb` | `all_initial_memory` | 30/30 | 25/30 | 83.3% | 257,279 |
| `C_M03` | C | `v1-30` | `deepseek-v4.1-flash-mb` | `all_final_memory` | 30/30 | 25/30 | 83.3% | 263,450 |
| `C_M03` | C | `v1-30` | `deepseek-v4.1-flash-mb` | `holdout_no_memory` | 28/28 | 23/28 | 82.1% | 224,764 |
| `C_M03` | C | `v1-30` | `deepseek-v4.1-flash-mb` | `holdout_initial_memory` | 28/28 | 23/28 | 82.1% | 241,162 |
| `C_M03` | C | `v1-30` | `deepseek-v4.1-flash-mb` | `holdout_final_memory` | 28/28 | 23/28 | 82.1% | 245,926 |
| `C_M03` | C | `v1-30` | `deepseek-v4.1-flash-mb` | `regression_no_memory` | 2/2 | 2/2 | 100.0% | 16,268 |
| `C_M03` | C | `v1-30` | `deepseek-v4.1-flash-mb` | `regression_initial_memory` | 2/2 | 2/2 | 100.0% | 16,117 |
| `C_M03` | C | `v1-30` | `deepseek-v4.1-flash-mb` | `regression_final_memory` | 2/2 | 2/2 | 100.0% | 17,524 |
| `C_T01` | C | `v1-30` | `deepseek-v4.1-flash-mb` | `no_tools` | 60/60 | 16/60 | 26.7% | — |
| `C_T01` | C | `v1-30` | `deepseek-v4.1-flash-mb` | `rapfi_tools` | 60/60 | 30/60 | 50.0% | — |
| `C_A01` | C | `v1-30` | `deepseek-v4.1-flash-mb` | `a_only` | 60/60 | 48/60 | 80.0% | — |
| `C_A01` | C | `v1-30` | `deepseek-v4.1-flash-mb` | `a_rapfi_mcp` | 60/60 | 44/60 | 73.3% | — |
| `C_A02` | C | `v1-30` | `deepseek-v4.1-flash-mb` | `a_only` | 60/60 | 48/60 | 80.0% | — |
| `C_A02` | C | `v1-30` | `deepseek-v4.1-flash-mb` | `a_full_mcp` | 60/60 | 44/60 | 73.3% | — |
| `C_A02` | C | `v1-30` | `deepseek-v4.1-flash-mb` | `a_decision_mcp` | 60/60 | 42/60 | 70.0% | — |
| `C_A05` | C | `v1-30` | `deepseek-v4.1-flash-mb` | `a_course` | 60/60 | 54/60 | 90.0% | — |
| `C_A05` | C | `v1-30` | `deepseek-v4.1-flash-mb` | `a_objective_rapfi_mcp` | 60/60 | 60/60 | 100.0% | — |
| `D11_v4_holdout_ablation` | D | `v4` | `deepseek-flash` | `M0` | 28/28 | 5/28 | 17.9% | 26,024 |
| `D11_v4_holdout_ablation` | D | `v4` | `deepseek-flash` | `M1` | 28/28 | 24/28 | 85.7% | 92,842 |
| `D11_v4_holdout_ablation` | D | `v4` | `deepseek-flash` | `M2` | 28/28 | 25/28 | 89.3% | 92,719 |
| `D11_v4_holdout_ablation` | D | `v4` | `deepseek-flash` | `M3` | 28/28 | 26/28 | 92.9% | 156,592 |
| `D11_v4_holdout_ablation` | D | `v4` | `deepseek-flash` | `M4` | 28/28 | 26/28 | 92.9% | 120,919 |

---

## 表三：自然对局局面 Regret 评测（`natural_regret_puzzles`，外部引擎共同候选评分差）

无预设唯一战术标签，以深层 Rapfi 在共同候选集上的最优估值计算 `regret`，报告 `regret <= 100`（近优数）与中位 `regret`。

| 实验 ID | 成员 | 模型 | 组别 | 完成/计划 | 近优 (`<=100`) | `<=50` | `<=200` | 中位 Regret |
| --- | :---: | --- | --- | ---: | ---: | ---: | ---: | ---: |
| `U03_orthogonal_hard24_calibrated_arena_20261227` | TEAM | `deepseek-v4.1-flash-mb` | `O0` | 24/24 | 6/24 | 5 | 8 | 341.0 |
| `U03_orthogonal_hard24_calibrated_arena_20261227` | TEAM | `deepseek-v4.1-flash-mb` | `O1` | 24/24 | 16/24 | 12 | 20 | 39.5 |
| `U03_orthogonal_hard24_calibrated_arena_20261227` | TEAM | `deepseek-v4.1-flash-mb` | `O2` | 24/24 | 16/24 | 12 | 20 | 39.5 |
| `U03_orthogonal_hard24_calibrated_arena_20261227` | TEAM | `deepseek-v4.1-flash-mb` | `O3` | 24/24 | 16/24 | 12 | 20 | 38.5 |
| `U03_orthogonal_hard24_calibrated_arena_20261227` | TEAM | `deepseek-v4.1-flash-mb` | `O4` | 24/24 | 15/24 | 11 | 19 | 52.0 |
| `U03_orthogonal_hard24_calibrated_arena_20261227` | TEAM | `deepseek-v4.1-flash-mb` | `O5` | 24/24 | 16/24 | 13 | 20 | 20.0 |
| `U03_orthogonal_hard24_calibrated_arena_20261227` | TEAM | `deepseek-v4.1-flash-mb` | `O6` | 24/24 | 16/24 | 13 | 19 | 32.0 |
| `U03_orthogonal_hard24_calibrated_arena_20261227` | TEAM | `deepseek-v4.1-flash-mb` | `O7` | 24/24 | 16/24 | 13 | 19 | 32.0 |
| `U04_memory_v2_ablation_20261228` | TEAM | `deepseek-v4.1-flash-mb` | `O2` | 24/24 | 17/24 | 13 | 21 | 20.0 |
| `U04_memory_v2_ablation_20261228` | TEAM | `deepseek-v4.1-flash-mb` | `O4` | 24/24 | 16/24 | 12 | 20 | 38.5 |
| `U04_memory_v2_ablation_20261228` | TEAM | `deepseek-v4.1-flash-mb` | `O4v2` | 24/24 | 16/24 | 12 | 20 | 38.5 |
| `U05_memory_settings_sweep_20261228` | TEAM | `deepseek-v4.1-flash-mb` | `Mem0` | 24/24 | 17/24 | 12 | 21 | 38.5 |
| `U05_memory_settings_sweep_20261228` | TEAM | `deepseek-v4.1-flash-mb` | `Mem1` | 24/24 | 16/24 | 12 | 19 | 45.5 |
| `U05_memory_settings_sweep_20261228` | TEAM | `deepseek-v4.1-flash-mb` | `Mem2` | 24/24 | 16/24 | 11 | 20 | 52.0 |
| `U05_memory_settings_sweep_20261228` | TEAM | `deepseek-v4.1-flash-mb` | `Mem3` | 24/24 | 17/24 | 12 | 21 | 38.5 |
| `U05_memory_settings_sweep_20261228` | TEAM | `deepseek-v4.1-flash-mb` | `Mem4` | 24/24 | 17/24 | 12 | 21 | 38.5 |
| `U05_memory_settings_sweep_20261228` | TEAM | `deepseek-v4.1-flash-mb` | `Mem5` | 24/24 | 16/24 | 12 | 20 | 38.5 |
| `U05_memory_settings_sweep_20261228` | TEAM | `deepseek-v4.1-flash-mb` | `Mem6` | 24/24 | 16/24 | 11 | 20 | 53.5 |
| `C_M04` | C | `deepseek-v4.1-flash-mb` | `no_memory` | 30/30 | 22/30 | 21 | 23 | 6.0 |
| `C_M04` | C | `deepseek-v4.1-flash-mb` | `memory` | 30/30 | 23/30 | 23 | 24 | 0.0 |
| `C_M05` | C | `deepseek-v4.1-flash-mb` | `standard_no_memory` | 30/30 | 20/30 | — | — | — |
| `C_M05` | C | `deepseek-v4.1-flash-mb` | `standard_memory` | 30/30 | 20/30 | — | — | — |
| `C_M05` | C | `deepseek-v4.1-flash-mb` | `budget4x_no_memory` | 30/30 | 21/30 | — | — | — |
| `C_M05` | C | `deepseek-v4.1-flash-mb` | `budget4x_memory` | 30/30 | 21/30 | — | — | — |
| `C_M05` | C | `deepseek-v4.1-flash-mb` | `horizon12_no_memory` | 30/30 | 20/30 | — | — | — |
| `C_M05` | C | `deepseek-v4.1-flash-mb` | `horizon12_memory` | 30/30 | 20/30 | — | — | — |
| `C_H50` | C | `deepseek-v4.1-flash-mb` | `no_a` | 49/50 | 9/49 | 9 | 11 | 29675.0 |
| `C_H50` | C | `deepseek-v4.1-flash-mb` | `tool_only` | 49/50 | 33/49 | 30 | 34 | 4.0 |
| `C_H50` | C | `deepseek-v4.1-flash-mb` | `skill_only` | 49/50 | 9/49 | 9 | 9 | 29731.0 |
| `C_H50` | C | `deepseek-v4.1-flash-mb` | `memory_only` | 49/50 | 10/49 | 9 | 10 | 29731.0 |
| `C_H50` | C | `deepseek-v4.1-flash-mb` | `a` | 47/50 | 26/47 | 19 | 30 | 73.0 |
| `C_H50` | C | `deepseek-v4.1-flash-mb` | `a_tool` | 46/50 | 30/46 | 25 | 34 | 14.0 |
| `C_H50` | C | `deepseek-v4.1-flash-mb` | `a_skill` | 47/50 | 24/47 | 18 | 28 | 98.0 |
| `C_H50` | C | `deepseek-v4.1-flash-mb` | `a_memory` | 47/50 | 24/47 | 18 | 28 | 98.0 |
| `C_E1` | C | `deepseek-v4.1-flash-mb` | `a_old` | 47/50 | 24/47 | 18 | 29 | 98.0 |
| `C_E1` | C | `deepseek-v4.1-flash-mb` | `a_sentence` | 47/50 | 24/47 | 19 | 29 | 98.0 |
| `C_E1` | C | `deepseek-v4.1-flash-mb` | `a_new` | 47/50 | 25/47 | 21 | 29 | 68.0 |
| `C_E1` | C | `deepseek-v4.1-flash-mb` | `tool_old` | 49/50 | 32/49 | 30 | 33 | 4.0 |
| `C_E1` | C | `deepseek-v4.1-flash-mb` | `tool_new` | 48/50 | 36/48 | 32 | 37 | 2.0 |
| `C_E1` | C | `deepseek-v4.1-flash-mb` | `a_tool_old` | 47/50 | 31/47 | 27 | 35 | 10.0 |
| `C_E1` | C | `deepseek-v4.1-flash-mb` | `a_tool_sentence` | 47/50 | 33/47 | 29 | 37 | 6.0 |
| `C_E1` | C | `deepseek-v4.1-flash-mb` | `a_tool_new` | 47/50 | 36/47 | 32 | 38 | 0.0 |
| `C_E2` | C | `deepseek-v4.1-flash-mb` | `a_old` | 47/50 | 25/47 | 20 | 30 | 86.0 |
| `C_E2` | C | `deepseek-v4.1-flash-mb` | `a_new` | 47/50 | 26/47 | 20 | 30 | 71.0 |
| `C_E2` | C | `deepseek-v4.1-flash-mb` | `tool_old` | 49/50 | 32/49 | 30 | 33 | 4.0 |
| `C_E2` | C | `deepseek-v4.1-flash-mb` | `tool_new` | 49/50 | 33/49 | 30 | 34 | 5.0 |
| `C_E2` | C | `deepseek-v4.1-flash-mb` | `a_tool_old` | 47/50 | 32/47 | 28 | 36 | 10.0 |
| `C_E2` | C | `deepseek-v4.1-flash-mb` | `a_tool_new` | 47/50 | 36/47 | 32 | 38 | 0.0 |

---

## 表四：空盘换边整盘对弈评测（`full_games`，`opening_mode=empty`）

从空盘起手，按固定随机种子黑白换边成对运行；同时报告**有效完赛得分率**（`points / completed`）与**计划槽位得分率**（`points / planned`，未完赛计 0 分）。

| 实验 ID | 成员 | 对手组合 | 组别 | 完赛/计划 | 胜/和/负 | 积分 | 得分率 (完赛) | 得分率 (计划) | 总 Token |
| --- | :---: | --- | --- | ---: | :---: | ---: | ---: | ---: | ---: |
| `U01_unified_m0_m6_global_20261226` | TEAM | `random,greedy,mcts200,mcts500,option3-strict` | `M0` | 0/10 | 0/0/0 | 0.0 | — | 0.0% | 78,166 |
| `U01_unified_m0_m6_global_20261226` | TEAM | `random,greedy,mcts200,mcts500,option3-strict` | `M1` | 1/10 | 0/0/1 | 0.0 | 0.0% | 0.0% | 177,049 |
| `U01_unified_m0_m6_global_20261226` | TEAM | `random,greedy,mcts200,mcts500,option3-strict` | `M2` | 8/10 | 6/1/1 | 6.5 | 81.2% | 65.0% | 3,890,814 |
| `U01_unified_m0_m6_global_20261226` | TEAM | `random,greedy,mcts200,mcts500,option3-strict` | `M3` | 8/10 | 7/0/1 | 7.0 | 87.5% | 70.0% | 2,563,402 |
| `U01_unified_m0_m6_global_20261226` | TEAM | `random,greedy,mcts200,mcts500,option3-strict` | `M4` | 8/10 | 8/0/0 | 8.0 | 100.0% | 80.0% | 3,164,890 |
| `U01_unified_m0_m6_global_20261226` | TEAM | `random,greedy,mcts200,mcts500,option3-strict` | `M5` | 8/10 | 7/0/1 | 7.0 | 87.5% | 70.0% | 3,064,817 |
| `U01_unified_m0_m6_global_20261226` | TEAM | `random,greedy,mcts200,mcts500,option3-strict` | `M6` | 8/10 | 8/0/0 | 8.0 | 100.0% | 80.0% | 2,507,283 |
| `A06_taar_arena_and_benchmarks` | A | `greedy` | `Baseline` | 4/4 | 2/0/2 | 2.0 | 50.0% | 50.0% | 1,939,768 |
| `A06_taar_arena_and_benchmarks` | A | `greedy` | `TAAR` | 4/4 | 2/0/2 | 2.0 | 50.0% | 50.0% | 1,319,206 |
| `D12_early_course_ablation_m0_m4` | D | `random,greedy,mcts200,mcts500,option3-strict` | `M0` | 0/10 | 0/0/0 | 0.0 | — | 0.0% | 17,209 |
| `D12_early_course_ablation_m0_m4` | D | `random,greedy,mcts200,mcts500,option3-strict` | `M1` | 0/10 | 0/0/0 | 0.0 | — | 0.0% | 31,077 |
| `D12_early_course_ablation_m0_m4` | D | `random,greedy,mcts200,mcts500,option3-strict` | `M2` | 0/10 | 0/0/0 | 0.0 | — | 0.0% | 99,759 |
| `D12_early_course_ablation_m0_m4` | D | `random,greedy,mcts200,mcts500,option3-strict` | `M3` | 0/10 | 0/0/0 | 0.0 | — | 0.0% | 131,977 |
| `D12_early_course_ablation_m0_m4` | D | `random,greedy,mcts200,mcts500,option3-strict` | `M4` | 0/10 | 0/0/0 | 0.0 | — | 0.0% | 136,611 |
| `D12b_skill_memory_rsi_519cases` | D | `random,greedy,mcts200,mcts500,option3-strict` | `M4` | 8/10 | 6/0/2 | 6.0 | 75.0% | 60.0% | 368,035 |
| `D12b_skill_memory_rsi_519cases` | D | `random,greedy,mcts200,mcts500,option3-strict` | `M5` | 8/10 | 7/0/1 | 7.0 | 87.5% | 70.0% | 407,102 |
| `D13_exp5_rsi_skill_revision` | D | `greedy` | `d_start` | 6/6 | 1/0/5 | 1.0 | 16.7% | 16.7% | 480,312 |
| `D13_exp5_rsi_skill_revision` | D | `greedy` | `d_final` | 6/6 | 3/2/1 | 4.0 | 66.7% | 66.7% | 1,008,384 |
| `D13_exp5_rsi_skill_revision` | D | `greedy` | `b_shared` | 6/6 | 2/0/4 | 2.0 | 33.3% | 33.3% | 803,059 |
| `D13_exp5_rsi_skill_revision` | D | `greedy` | `no_skill` | 6/6 | 4/0/2 | 4.0 | 66.7% | 66.7% | 502,200 |
| `D16_exp2_global_20261223_m0_m5` | D | `random,greedy,mcts200,mcts500,option3-strict` | `M0` | 1/10 | 1/0/0 | 1.0 | 100.0% | 10.0% | 26,045 |
| `D16_exp2_global_20261223_m0_m5` | D | `random,greedy,mcts200,mcts500,option3-strict` | `M1` | 1/10 | 0/0/1 | 0.0 | 0.0% | 0.0% | 40,169 |
| `D16_exp2_global_20261223_m0_m5` | D | `random,greedy,mcts200,mcts500,option3-strict` | `M2` | 9/10 | 7/1/1 | 7.5 | 83.3% | 75.0% | 1,928,571 |
| `D16_exp2_global_20261223_m0_m5` | D | `random,greedy,mcts200,mcts500,option3-strict` | `M3` | 8/10 | 7/0/1 | 7.0 | 87.5% | 70.0% | 1,050,991 |
| `D16_exp2_global_20261223_m0_m5` | D | `random,greedy,mcts200,mcts500,option3-strict` | `M4` | 9/10 | 8/0/1 | 8.0 | 88.9% | 80.0% | 1,293,375 |
| `D16_exp2_global_20261223_m0_m5` | D | `random,greedy,mcts200,mcts500,option3-strict` | `M5` | 9/10 | 8/0/1 | 8.0 | 88.9% | 80.0% | 1,174,562 |

---

## 表五：均衡开局前缀换边整盘对弈评测（`full_games`，`opening_mode=balanced_prefixes`）

从 Gomocup 均衡中盘前缀起手并交换黑白，对手包含校准后的 `depth=1` Rapfi 搜索与规则贪心基线；同时列出完赛得分率与计划槽位得分率。

| 实验 ID | 成员 | 对手组合 | 候选半径 | 组别 | 完赛/计划 | 胜/和/负 | 积分 | 得分率 (完赛) | 得分率 (计划) |
| --- | :---: | --- | :---: | --- | ---: | :---: | ---: | ---: | ---: |
| `U03_orthogonal_hard24_calibrated_arena_20261227` | TEAM | `greedy,rapfi` | `2` | `O0` | 0/8 | 0/0/0 | 0.0 | — | 0.0% |
| `U03_orthogonal_hard24_calibrated_arena_20261227` | TEAM | `greedy,rapfi` | `2` | `O1` | 8/8 | 5/1/2 | 5.5 | 68.8% | 68.8% |
| `U03_orthogonal_hard24_calibrated_arena_20261227` | TEAM | `greedy,rapfi` | `2` | `O2` | 8/8 | 4/2/2 | 5.0 | 62.5% | 62.5% |
| `U03_orthogonal_hard24_calibrated_arena_20261227` | TEAM | `greedy,rapfi` | `2` | `O3` | 8/8 | 6/1/1 | 6.5 | 81.2% | 81.2% |
| `U03_orthogonal_hard24_calibrated_arena_20261227` | TEAM | `greedy,rapfi` | `2` | `O4` | 8/8 | 6/0/2 | 6.0 | 75.0% | 75.0% |
| `U03_orthogonal_hard24_calibrated_arena_20261227` | TEAM | `greedy,rapfi` | `2` | `O5` | 8/8 | 5/0/3 | 5.0 | 62.5% | 62.5% |
| `U03_orthogonal_hard24_calibrated_arena_20261227` | TEAM | `greedy,rapfi` | `2` | `O6` | 8/8 | 4/1/3 | 4.5 | 56.2% | 56.2% |
| `U03_orthogonal_hard24_calibrated_arena_20261227` | TEAM | `greedy,rapfi` | `2` | `O7` | 8/8 | 5/1/2 | 5.5 | 68.8% | 68.8% |
| `U04_memory_v2_ablation_20261228` | TEAM | `greedy,rapfi` | `2` | `O2` | 16/16 | 9/1/6 | 9.5 | 59.4% | 59.4% |
| `U04_memory_v2_ablation_20261228` | TEAM | `greedy,rapfi` | `2` | `O4` | 16/16 | 9/1/6 | 9.5 | 59.4% | 59.4% |
| `U04_memory_v2_ablation_20261228` | TEAM | `greedy,rapfi` | `2` | `O4v2` | 16/16 | 9/2/5 | 10.0 | 62.5% | 62.5% |
| `U05_memory_settings_sweep_20261228` | TEAM | `greedy,rapfi` | `2` | `Mem0` | 8/8 | 5/1/2 | 5.5 | 68.8% | 68.8% |
| `U05_memory_settings_sweep_20261228` | TEAM | `greedy,rapfi` | `2` | `Mem1` | 8/8 | 4/0/4 | 4.0 | 50.0% | 50.0% |
| `U05_memory_settings_sweep_20261228` | TEAM | `greedy,rapfi` | `2` | `Mem2` | 8/8 | 5/0/3 | 5.0 | 62.5% | 62.5% |
| `U05_memory_settings_sweep_20261228` | TEAM | `greedy,rapfi` | `2` | `Mem3` | 8/8 | 5/0/3 | 5.0 | 62.5% | 62.5% |
| `U05_memory_settings_sweep_20261228` | TEAM | `greedy,rapfi` | `2` | `Mem4` | 8/8 | 4/1/3 | 4.5 | 56.2% | 56.2% |
| `U05_memory_settings_sweep_20261228` | TEAM | `greedy,rapfi` | `2` | `Mem5` | 8/8 | 3/2/3 | 4.0 | 50.0% | 50.0% |
| `U05_memory_settings_sweep_20261228` | TEAM | `greedy,rapfi` | `2` | `Mem6` | 8/8 | 5/1/2 | 5.5 | 68.8% | 68.8% |
| `C_M06` | C | `rapfi` | `2` | `train` | 15/15 | 3/0/12 | 3.0 | 20.0% | 20.0% |
| `C_M06` | C | `rapfi` | `2` | `no_memory` | 15/15 | 1/0/14 | 1.0 | 6.7% | 6.7% |
| `C_M06` | C | `rapfi` | `2` | `memory` | 15/15 | 0/0/15 | 0.0 | 0.0% | 0.0% |
| `C_M07` | C | `rapfi` | `14` | `none` | 7/7 | 7/0/0 | 7.0 | 100.0% | 100.0% |
| `C_M07` | C | `rapfi` | `14` | `local` | 7/7 | 7/0/0 | 7.0 | 100.0% | 100.0% |
| `C_M07` | C | `rapfi` | `14` | `whole` | 7/7 | 6/0/1 | 6.0 | 85.7% | 85.7% |
| `C_M07` | C | `rapfi` | `14` | `both` | 7/7 | 6/0/1 | 6.0 | 85.7% | 85.7% |
| `C_M08` | C | `rapfi` | `14` | `none` | 7/7 | 2/0/5 | 2.0 | 28.6% | 28.6% |
| `C_M08` | C | `rapfi` | `14` | `local` | 7/7 | 3/0/4 | 3.0 | 42.9% | 42.9% |
| `C_M08` | C | `rapfi` | `14` | `whole` | 7/7 | 2/0/5 | 2.0 | 28.6% | 28.6% |
| `C_M08` | C | `rapfi` | `14` | `both` | 7/7 | 3/0/4 | 3.0 | 42.9% | 42.9% |
| `C_G240` | C | `rapfi` | `1` | `no_a` | 30/30 | 0/0/30 | 0.0 | 0.0% | 0.0% |
| `C_G240` | C | `rapfi` | `1` | `tool_only` | 28/30 | 8/0/20 | 8.0 | 28.6% | 26.7% |
| `C_G240` | C | `rapfi` | `1` | `skill_only` | 30/30 | 0/0/30 | 0.0 | 0.0% | 0.0% |
| `C_G240` | C | `rapfi` | `1` | `memory_only` | 30/30 | 0/0/30 | 0.0 | 0.0% | 0.0% |
| `C_G240` | C | `rapfi` | `1` | `a` | 23/30 | 6/0/17 | 6.0 | 26.1% | 20.0% |
| `C_G240` | C | `rapfi` | `1` | `a_tool` | 24/30 | 17/0/7 | 17.0 | 70.8% | 56.7% |
| `C_G240` | C | `rapfi` | `1` | `a_skill` | 23/30 | 8/0/15 | 8.0 | 34.8% | 26.7% |
| `C_G240` | C | `rapfi` | `1` | `a_memory` | 23/30 | 7/1/15 | 7.5 | 32.6% | 25.0% |
| `C_G30` | C | `rapfi` | `1` | `a_revised` | 27/30 | 9/0/18 | 9.0 | 33.3% | 30.0% |
| `C_G90` | C | `rapfi` | `1` | `a_tool` | 26/30 | 23/0/3 | 23.0 | 88.5% | 76.7% |
| `C_G90` | C | `rapfi` | `1` | `a_skill` | 21/30 | 7/0/14 | 7.0 | 33.3% | 23.3% |
| `C_G90` | C | `rapfi` | `1` | `a_memory` | 21/30 | 8/1/12 | 8.5 | 40.5% | 28.3% |
| `C_G90` | C | `rapfi` | `1` | `a` | 27/30 | 9/0/18 | 9.0 | 33.3% | 30.0% |

---

## 表六：全部收录批次摘要与原始证据溯源目录

| 实验 ID | 成员 | 任务类型 | 核心实测结论摘要 | 原始证据文件数 |
| --- | :---: | --- | --- | ---: |
| `U01_unified_m0_m6_global_20261226` | TEAM | `blind_tactical_puzzles, full_games` | 同模型 deepseek-v4.1-flash-mb、同 B30 无提示盲测与五档对手换边 10 局：M0..M6 盲测命中依次 2、1、17、21、21、20、20/30；计划对局积分依次 0、0、6.5、7、8、7、8/10，验证全工作树端到端联调零受测方崩溃，单模块独立贡献由 U02/U03 正交消融给出。 | 3 |
| `U02_orthogonal_tactical_taar_v2_20261227` | TEAM | `blind_tactical_puzzles` | 以 O2（A-Base）为公共锚点在 100% Rapfi 战术一致的 member-a-v2 套件上正交对比：O0 仅 4/20（计划 4/24），O1..O7 全部 24/24 满分；O3（+B）省 37.5% 模型调用，O6（+C_Tool）省 51.2% Token，O7（全模块）省 55.1% Token，O4（+C_Mem）与 O5（+D_RSI）零退步兼容。 | 3 |
| `U03_orthogonal_hard24_calibrated_arena_20261227` | TEAM | `natural_regret_puzzles, blind_tactical_puzzles, full_games` | 消除 b30 去目标失真与弱 MCTS 天花板，在 gomocup-hard24 与 RuleGreedy+Rapfi(depth=1) 平衡前缀换边 8 局上以 O2 为锚点正交实测：O0 6/24 近优、对局 0.0/8；O2 近优 16/24（中位损失 39.5）、对局 5.0/8；O3（+B）对局最高 6.5/8；O4（+C_Mem）对局 6.0/8 且破除两盘 225 手满盘僵局；O5（+D_RSI）近优 16/24（最优 12/24，0 次改判验证在线温度零方差边界）；O6（+C_Tool）中位损失降至 32.0、对 RuleGreedy 3.5/4；O7（全模块）中位损失 32.0、对局恢复至 5.5/8 且省 45.4% Token。 | 3 |
| `U04_memory_v2_ablation_20261228` | TEAM | `natural_regret_puzzles, blind_tactical_puzzles, full_games` | 第一拍严格四分法零泄露离线门控（Train=650/Dev_Curate=115/Dev_Select=115）自动关闭中盘近似补入（盲测误补败着降至 0），保留 320 条精确 D4 开局与 11 条高精度陷阱警示；第二拍同批次 72 题次 + 48 局零传输错误：修复重复注入后 O4 在 hard24 记忆额外输入词元省 48.2% 且 gc26_hard_21 恢复最优着法 M10；O4v2 在 hard24 零退步、16 局平衡开局实战 10.0/16（62.5%，高于同批次 O2/O4 的 9.5/16）且局内仅 5 次高精度触发。 | 3 |
| `U05_memory_settings_sweep_20261228` | TEAM | `natural_regret_puzzles, blind_tactical_puzzles, full_games` | 同一模型 deepseek-v4.1-flash-mb、同一 O2 底座与 gomocup-hard24 + 8 盘平衡开局零失败横评：Mem0 无记忆 17/24、5.5/8；Mem1 519条不保初选跌至 4.0/8（平均误差 3768）；Mem2 保原初选回升至 5.0/8；Mem3 仅局部计划 17/24、5.0/8；Mem4 仅整局复盘 17/24、4.5/8；Mem5 双层结合 16/24、4.0/8（190回合触发、786万词元）；Mem6 门控残差记忆 5.5/8 追平上限、局内仅 3 次精准触发。 | 3 |
| `A06_taar_arena_and_benchmarks` | A | `full_games` | Baseline 与 TAAR 各 4 盘均 2 胜 2 负；TAAR 逻辑调用下降 39.3%（206→125），总 Token 下降 32.0%（1,939,768→1,319,206）。 | 4 |
| `B00_v4_tactical_v3_paired` | B | `objective_puzzles` | 44 道主评测题（共同完成 42 题）：none 30/44、all 39/42（缺 2 题）、dynamic 38/44。 | 1 |
| `B01_v4_live_validation` | B | `objective_puzzles` | 44 道主评测题零缺漏：none 32/44、all 35/44、dynamic 35/44（另 6 道回归题三组均 6/6）。 | 1 |
| `B02_gomocup_2026_with_objective` | B | `objective_puzzles` | 48 题全部完成：none 34/48（70.8%）、all 42/48（87.5%）、dynamic 43/48（89.6%，输入 Token 比 all 省 23.2%）。 | 2 |
| `B03_gomocup_2026_no_objective_32` | B | `blind_tactical_puzzles` | 无题目目标提示下 96 题次零失败：none 17/32（53.1%）、all 22/32（68.8%）、dynamic 19/32（59.4%，省 24.3% 输入 Token）。 | 2 |
| `C_M01` | C | `diagnostic_audit` | 22条零命中；条件原则5/5；45条4/5；100局519条5/5、重复4/5。开发集反复使用。 | 1 |
| `C_M02` | C | `objective_puzzles` | 初始29/30、最终28/30；框架同时变化，不能归因于Memory。 | 1 |
| `C_M03` | C | `objective_puzzles` | 最终无记忆、旧22条、最终519条、补测初始无记忆均25/30。 | 2 |
| `C_M04` | C | `natural_regret_puzzles` | 原裁判21/30对21/30；4倍裁判22/30对23/30，新增合格点未命中Memory。 | 2 |
| `C_M05` | C | `natural_regret_puzzles` | 三档无/有记忆20/20、21/21、20/20（分母30），每档均同落点。 | 1 |
| `C_M06` | C | `full_games` | 训练3胜12负；无记忆1胜14负，在线记忆0胜15负；59→118条计划。 | 1 |
| `C_M07` | C | `full_games` | 每组7盘，7/7/6/6胜；206/449应手深度0，不能据此评棋力。 | 1 |
| `C_M08` | C | `full_games` | 每组7盘，2/3/2/3胜；496次有效搜索；两例增益含同提示不同输出。 | 1 |
| `C_T00` | C | `diagnostic_audit` | 157项前置测试；真实MCP握手/调用与mock整局，不是模型成绩；后续T01阶段扩展为162项。 | 1 |
| `C_T01` | C | `objective_puzzles` | 两轮均8/30→15/30；另4盘尝试3真实终局全负、1中断。 | 1 |
| `C_A00` | C | `diagnostic_audit` | 冻结3f089cc，116项测试；没有新增真实模型实验。 | 1 |
| `C_A01` | C | `objective_puzzles` | 两轮均A24/30、A+工具22/30；固定候选覆盖24/30。 | 1 |
| `C_A02` | C | `objective_puzzles` | 两轮均24/22/21（分母30）；抄分正确仍未提高总分。 | 1 |
| `C_A03` | C | `diagnostic_audit` | 三候选上限、课程域、目标不匹配；不新增模型请求。 | 1 |
| `C_A04` | C | `diagnostic_audit` | 最终30次MCP/95搜索/0模型；四次开发共62次MCP/196搜索。 | 1 |
| `C_A05` | C | `objective_puzzles` | 两轮均27/30→30/30；运行时谓词约束合格集合，不是纯Rapfi或LLM推理收益。 | 1 |
| `C_H50` | C | `natural_regret_puzzles` | 无A/工具/Skill/Memory/A/A+工具/A+Skill/A+Memory=9/33/9/10/26/30/24/24。 | 1 |
| `C_G240` | C | `full_games` | 240场景211终局29未完成；八组胜0/8/0/0/6/17/8/7，最后一组1和。 | 1 |
| `C_D01` | C | `diagnostic_audit` | 工具信息融合、Skill/Memory过度防守与小样本；不新增模型请求。 | 1 |
| `C_D02` | C | `diagnostic_audit` | 106次卡注入；26/30盘找到可避免短杀，不能等价为26盘可胜。 | 1 |
| `C_D03` | C | `diagnostic_audit` | 323次落子228采纳最高建议、85较低分、10未分析；4次拒绝一步败局警告。 | 1 |
| `C_E1` | C | `natural_regret_puzzles` | 本轮旧24/32/31，新25/36/36；去分数强调A24、A+工具33。保留初选。 | 1 |
| `C_E2` | C | `natural_regret_puzzles` | 本轮旧25/32/32，新26/33/36；反驳线可选、最终合法域不变。 | 1 |
| `C_G30` | C | `full_games` | 首次7胜16负7中断；6次429恢复后9胜18负3中断；共同20终局2改善3退步。 | 1 |
| `C_G90` | C | `full_games` | 新增90场景68终局22中断；A+工具23/0/3/4，A+Skill7/0/14/9，A+Memory8/1/12/9；引用G30组成120。 | 1 |
| `D10_exp1_white_turn42` | D | `blind_tactical_puzzles` | 同一实战前 41 手盘面与 85 候选：课程 Option2/Option3 选 E5；M3/M4 初选 H3 后经强制胜证明改走七步必胜首着 F7。 | 1 |
| `D11_v4_holdout_ablation` | D | `objective_puzzles` | v4 holdout 28 题（M1..M4 带目标提示与证明，M0 不带）：命中依次 5、24、25、26、26/28；M4 动态卡比 M3 全量卡省 22.8% Token。 | 1 |
| `D12_early_course_ablation_m0_m4` | D | `blind_tactical_puzzles, full_games` | B30 无题面目标：M0..M4 答对 1、0、15、18、17/30；整局 M0/M1 均 0/10 完赛，M2/M3/M4 均 8/10 完赛且 7 胜 1 负（对两档课程 MCTS 12 盘全胜）。 | 2 |
| `D12b_skill_memory_rsi_519cases` | D | `blind_tactical_puzzles, full_games` | 沿用 519 条旧记忆库：M4 与 M5 残局均 18/30 且选点全同；对局分别 6/10 与 7/10 分，新增防守规则实际改选 0 次，多一胜来自模型自身采样差异。 | 1 |
| `D13_exp5_rsi_skill_revision` | D | `rsi_evolution, blind_tactical_puzzles, full_games` | B 原版卡库 3 次改写未过门控保持原版（新题 24/30，对局 4/6）；D 通用规则起点门控后新题 23→22/30，对局积分 1/6→4/6；无卡基线 24/30、4/6。 | 1 |
| `D14_exp5_rsi_proof_policy` | D | `rsi_evolution` | 5 代提议（360 题次 + 40 盘门控）均未过综合分 +0.01 门控而保持原规则；新种子外部 16 盘同规则重复运行得分为 5/8 与 6.5/8，体现在线采样波动。 | 2 |
| `D15_exp5_rsi_defense_policy` | D | `rsi_evolution` | 3 代提议（216 题次 + 24 盘门控）第 1 代综合分 +0.089167 且保住 6 道回归题获准晋升；4 个新种子外部对局积分 5/8→3.5/8，实际改选 0 次。 | 2 |
| `D16_exp2_global_20261223_m0_m5` | D | `blind_tactical_puzzles, full_games` | 整合 A 五项核心 + B v3 动态卡与证明 + C 双层记忆(v015+whole15) + D 急防规则：B30 盲测命中依次 1、1、18、21、19、21/30；60 计划局中 37 局完赛（23 局因课程原版三次非法输出中止），计划积分依次 1、0、7.5、7、8、8/10。 | 3 |
