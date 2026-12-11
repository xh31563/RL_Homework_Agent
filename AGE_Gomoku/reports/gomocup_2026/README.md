# Gomocup 2026 | B 模块评测交接

这份交接提供 48 个实战局面、144 条有效模型结果和同一套 Harness 的复跑入口。B 基线统一关闭跨局记忆，供 C 接入后做同题的记忆开关对照。

## 文件

| 文件 | 用途 |
| --- | --- |
| [冻结题库](../../benchmarks/puzzles/puzzles_gomocup_2026.json) | 48 题的棋步前缀、合格落点、战术目标、来源棋谱路径及 SHA-256 |
| [逐题结果](per_puzzle.csv) | 同题三组的模型初选、最终落点、正误、输入 Token 和技能卡 |
| [配对统计](summary.json) | 运行设置、题库与卡库哈希、按题型统计、错转对和对转错的题号、精确 McNemar 检验 |
| [复跑入口](../../benchmarks/puzzles/run_gomocup_live.py) | 通过原有 Harness 进行无卡、全量、动态三组评测 |

## 题库与运行设置

- 题目来自 Gomocup 2026 的 15×15 自由规则棋谱，按棋板旋转和镜像去重。原 16 题标为 `pilot`，新增 32 题标为 `extension`。新增题覆盖两个组别，各 16 题。裁判枚举符合战术目标的合格落点。 [Gomocup 官方棋谱](https://gomocup.org/results/gomocup-result-2026/)
- 三组使用同一模型 `deepseek-v4-flash`、同一候选搜索和安全检查。无 Skill、全量 Skill、动态 Skill 每题分别加载 0、6、2 张卡。所有题次由模型作答，接口超时的题已补跑。输入 Token 统计有效结果的接口用量。 [战术卡版本](../../src/skills/library_tactical_v3/)

## 结果

| 模式 | 新增 32 题 | 累计 48 题 | 累计输入 Token |
| --- | ---: | ---: | ---: |
| 无 Skill | 22/32（68.8%） | 34/48（70.8%） | 150,196 |
| 全量 Skill | 27/32（84.4%） | 42/48（87.5%） | 261,714 |
| 动态 Skill | 28/32（87.5%） | 43/48（89.6%） | 200,892 |

累计题中，斜线三组为 14/20、20/20、20/20，攻守权衡为 16/20、18/20、19/20，双活三均为 4/8。动态组比全量组少用 23.2% 的输入 Token。新增题上，动态相对无 Skill 的双侧配对检验校正后 p = 0.0625。累计 48 题包含先导样本，全量和动态相对无 Skill 的校正后 p 值分别为 0.0430 和 0.0078。

## 复跑与 C 对接

在 `AGE_Gomoku` 目录运行以下命令。模型配置使用本机环境变量或同目录的 `.env.local`，字段为 `GOMOKU_BASE_URL`、`GOMOKU_MODEL`、`GOMOKU_API_KEY`。

```powershell
python -m benchmarks.puzzles.run_gomocup_live --split holdout --skill-dir src/skills/library_tactical_v3 --output-dir outputs/gomocup_2026
```

同一输出目录可从成功的题次续跑。运行器沿用 v4 的 Harness 配置，运行日志里的 `benchmark: v4` 是配置标签，题库身份由 `puzzle_sha256` 确认。合并后的题库文件有独立哈希，历史两批运行的哈希也在配对统计中保留。

C 做记忆消融时，固定 Skill 版本和路由，按 `puzzle_id` 对齐关闭和开启记忆后的结果。冻结的 Gomocup 对局及其对称局面留在评测侧，避免进入用于建立记忆的对局。需要定位差异时，对照 `TurnTrace` 的记忆命中、`active_skills`、`model_selected_move` 和最终落点。 [B → C 接口](../../README.md)
