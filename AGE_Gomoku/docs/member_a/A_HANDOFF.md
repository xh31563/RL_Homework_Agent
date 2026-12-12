# 成员 A 代码交接说明

## 1. 交付版本与边界
- 分支：`feature/a-core`，已推送 `origin/feature/a-core`；交付时 HEAD `f5790fb`。
- 仓库：https://github.com/xh31563/RL_Homework_Agent/tree/feature/a-core
- 本次只交付 A 核心增强及其评测，不自行合并 main，不接管 B 的技能与证明搜索、C 的记忆与反思、D 的 Arena/RSI/回放。
- 十次提交基于 `57c0945`。原有代码来自团队底座，不将整个框架归为 A 的新增成果。

| 提交 | 增量 |
|---|---|
| 05a90e2 | HTTP 不完整响应等传输异常重试 |
| cc75161 | 上下文复用与证据约束复核 |
| 728db24 | A 独立评测 V1 |
| 806e339 | 最近三手与威胁感知 |
| 9835496 | 威胁驱动自适应候选推演 |
| 2d054d1 | 0/1/2-call 自适应预算 |
| bc53d75 | V2 战术题与消融脚本 |
| e649221 | argparse 帮助文本百分号修复（共享入口） |
| 31d2b09 | 单客户端 HTTP 并发限流与棋型专项测试 |
| f5790fb | 最终验收补丁说明 |

## 2. 代码与接口
| 文件 | 职责 |
|---|---|
| src/common/board_utils.py | 既有棋盘与坐标底座；本轮未声明新增改动 |
| src/core/llm_client.py | 统一 API 客户端；新增传输异常重试与并发限流 |
| src/core/perception.py | `build_board_context`，最近三手编码、关键威胁锚点与四向序列 |
| src/core/tools.py | `scan_threats`、`simulate_candidates`、`safety_gate_check` |
| src/core/engine.py | `GomokuHarnessEngine`，提议、推演、复核、安全校验、自适应预算 |
| benchmarks/member_a/ | V1/V2 独立参考规则、题库、审计与评测入口 |
| tests/ | A 新增 review、perception、lookahead、adaptive、concurrency、threat_scanner 测试 |

沿用 `src/common/schemas.py` 中的 BoardContext、ThreatSummary、SkillInjection、MemoryHint、TurnTrace 等接口。增强证据放在已有 simulation_table 中，路由通过 fast_path、rationale、api_calls 等字段记录，不新增强制共享字段。B 的 forcing_proofs 是 B 搜索产生的证明，A 只负责在满足条件时直接采用；C 的记忆警告参与预算判断。

## 3. 环境开关
五项均默认关闭（0），置 1 启用。
| 环境变量 | 功能 |
|---|---|
| GOMOKU_A_CONTEXT_REPLAY | 第二次模型调用复用第一阶段有效上下文 |
| GOMOKU_A_EVIDENCE_BOUND | 复核绑定已有评审候选及合法证据 |
| GOMOKU_A_PERCEPTION | 最近三手及最多六个威胁锚点的紧凑感知 |
| GOMOKU_A_LOOKAHEAD | 威胁感知回复池及逐应手证据 |
| GOMOKU_A_ADAPTIVE | 证明直接落子、低风险单调用、复杂局面双调用 |

自适应开启时部分局面会主动采用增强三半步推演，即使单独的 LOOKAHEAD 开关关闭；因此不要把五项开关理解成完全正交。普通路径两次核心调用，安全纠错及传输重试可能增加实际请求数。零调用证明路径要求 Fast-Path 和 B 的证明可用；原有开局、直接胜、唯一必防快速通道不属于 A-05 新增成果。

独立工程配置 `GOMOKU_MAX_CONCURRENCY` 默认 5，可由 `LLMClient(max_concurrency=...)` 覆盖。限制单客户端在途 HTTP 请求（含响应读取和关闭），异常及退避前释放许可；不是跨进程限流或 RPM/TPM 限额。

## 4. 本地验收（无需 API）
从仓库根目录执行：
```bash
git fetch origin
git switch -c feature/a-core --track origin/feature/a-core
cd AGE_Gomoku
python3 -m unittest discover -s tests
python3 benchmarks/member_a/evaluate.py --mode audit
python3 benchmarks/member_a/evaluate_v2.py --mode audit
python3 benchmarks/member_a/evaluate_v2.py --mode mock --limit 2
python3 run.py --help
```
如果本地已经有该分支，改用 `git switch feature/a-core`，无需重新创建。A 最终版本 Mac 本地全仓 116 项单测通过（含新增6项并发测试、20项直接棋型扫描测试）；V1 64 局面/192 探针、V2 32 局面/105 探针无审计不一致。这些为已执行的历史验收记录。完全关闭 B 技能/证明及 C 记忆的独立 Mock 对局9手黑胜、6次模拟调用、无非法落子；不等同真实 API 预算验收。

## 5. 集成事项
- 保留五项开关默认关闭，先确认既有 B/C/D 功能兼容，再按团队决定启用。
- B/C/D 负责人处理自身模块的合并与端到端回归；共享 engine/run.py 冲突需人工审查。
- 不提交 API Key、IDE 文件、缓存或整目录 outputs。实验原始日志另行归档。
- 真实 API 配置历史为 DeepSeek、deepseek-flash、GOMOKU_JSON_SCHEMA=0；不必重新调用。
- 内部分工文档禁止工具代替模型选唯一最优动作，同时允许原有快速通道；A-05 将零调用扩展到 B 的已验证证明，是额外设计选择，需团队确认课程与分工解释是否接受。
- 原分工要求不接 B/C 的完整对局及 <=45 调用；本次 Arena 消融仍开启 B 证明，C 使用每局新记忆路径且败局可能触发反思，不能当作该严格验收已完成。现有真实对局部分超过45次调用。无需 A 独自追加付费实验，交由团队确认验收范围。

## 6. A/D 集成验收记录
- A 冻结版本 `f5790fb`，D 合并后的远程 main `ba95539`。
- 本地临时分支 `integration/a-d-check` 执行 `git merge --no-commit --no-ff origin/main`，唯一报告冲突为 `AGE_Gomoku/run.py`。
- A 在共享入口只有百分号修复（含一处非必要文档字符串修改）；D 已独立修复 argparse，同时扩展实验入口。临时合并保留 D 的整个 run.py（在上述版本组合中适用，未来版本须重新检查差异）。
- `python3 run.py --help` 正常；`python3 -m unittest discover -s tests`：126项，3.744秒，OK。
- 测试后执行 `git merge --abort` 并返回 `feature/a-core`，工作区干净且与远程 A 同步；没有提交或推送临时合并。
- 该记录仅证明上述版本组合在现有离线测试覆盖范围内兼容。团队最终合并时仍需处理共享入口冲突，并重新执行回归；不声称已完成最终 A/B/C/D 联调。
- D 的 v4 holdout M0–M4 对照可作为团队层面证据，见实验报告。请勿将 D 的结果归为 A 最新 TAAR 增量效果。
