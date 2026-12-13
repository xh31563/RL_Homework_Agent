# 成员 D 实验产物

本目录按分工文档的 `outputs/` 约定归档。D 的竞技场与门控实现位于 [src/arena](../../src/arena) 和 [src/evolution](../../src/evolution)，复盘导出器位于 [src/viz](../../src/viz)，统一入口为 [run.py](../../run.py)。代码继续沿用现有模块的作者归属。

| 目录 | 内容 | 核对结果 |
| --- | --- | --- |
| [live_pilot](live_pilot/ablation_report.json) | M0–M4 的真实 API 小样本，包含请求设置、题目输入与逐题结果 | 3 道 v4 holdout 题 × 5 组，共 15 个有效题次 |
| [v4_holdout](v4_holdout/ablation_report.json) | v4 holdout 无记忆消融的实验配置、题目输入、逐题结果和 [配对统计](v4_holdout/paired_summary.json) | 140 个有效题次，280 次模型调用，评测错误 0 |
| [arena](arena/arena_report.json) | M4 对 RuleGreedy 的换边对局，含 TXT、JSON、HTML 和 [逐手核验](arena/arena_verification.json) | 种子 26，执黑 66 手负、执白 48 手胜，共核对 114 手 |
| [rsi_mock](rsi_mock/evolution_history.json) | 重新运行的两代离线 RSI 验证，含分题结果、候选卡和拒绝记录 | 两代均以 0.549980 持平被拒绝，记忆关闭 |
| [d4-20261213](d4-20261213/README.md) | D1 开发证据、D2 Mock 验收、D3 真实固定对照、D4 真实门控与定稿外评 | 逐代版本指纹、逐题判分、逐局终局、请求预算和外评配对均见归档 |

## 真实实验口径

使用 `deepseek-flash`、JSON Object、关闭 thinking，单次输出上限 `1200` Token。卡库为 [library_tactical_v3](../../src/skills/library_tactical_v3)，正式数据与代码提交 `98efffa` 的相对基线代码差分一致。两次正式实验的协议文件保留了 `57c0945` 基线、代码差分 SHA-256 和卡库指纹。

- v4 holdout 的 M0–M4 精确命中依次为 **5、24、25、26、26**。M3 和 M4 答对同一批 26 题，M4 输入 Token 低 **23.53%**。M0 沿用 Option3，残局目标提示和 M1–M4 有差异。
- 两盘真实对局可分别打开 [执黑复盘](arena/M4/games/series_g01_B.html) 和 [执白复盘](arena/M4/games/series_g02_W.html)。将 HTML 保存到本地即可逐手查看。白方第 42 手的强制胜改选 `H3 → F7` 已核验，供 A 与 D 做同盘面对照。
- M4/M5 的正式记忆对照等待 C 的冻结快照。表中 `rsi_mock` 保留历史离线流程验收，真实策略演化与独立外评见 D4 归档。
