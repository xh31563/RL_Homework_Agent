# RL Homework Agent：AGE-Gomoku 五子棋智能体工程

《深度强化学习》课程项目。围绕十五路自由规则五子棋，构建集棋盘感知与自适应推演预算、动态战术提示卡与强制胜证明、双层跨局只读记忆与外部搜索工具、多档对手竞技场与门控自演化于一体的智能体系统，并提供完整的离线哈希校验与单页交互复盘证据。

## 核心文档与结果导航

| 阅读入口 | 主要内容 |
| --- | --- |
| [全仓统一架构与评测协议说明](docs/全仓统一架构与评测协议说明-20261226.md) | 四成员模块整合架构、七组统一消融定义、五类评测口径边界与复现命令 |
| [全仓历史实验标准化总表](docs/unified_results/README.md) | 按任务口径分表汇总全组整合及四位成员全部 39 个真实实验批次与源证据哈希校验 |
| [全组整合 M0..M6 七组全局消融](AGE_Gomoku/outputs/unified_m0_m6_20261226/README.md) | 同模型、同 30 题盲测与五档对手换边 10 局下 `M0..M6`（含真实 `Rapfi-MCP`）端到端实测归档 |
| [实验目录与证据清单](docs/experiment-catalog.json) | 25 项迭代阶段加 13 项团队核心实验的报告路径与文件哈希 |
| [成员 A 实验与交接报告](AGE_Gomoku/docs/member_a/A_EXPERIMENT_REPORT.md) | 威胁感知、三步推演、证据约束、自适应调用预算及独立开发基准审计 |
| [成员 B 战术卡与盲测交接](AGE_Gomoku/reports/gomocup_2026/README.md) | 冻结 48 题带目标评测与[扩展 32 题无目标提示盲测](AGE_Gomoku/reports/gomocup_2026/no_objective_extension/README.md) |
| [成员 C 记忆与工具实验总结](docs/全部实验总结与结果分析-20261214.md) | 双层记忆演化、外部引擎与模型上下文协议工具集成、分层软核验及正负结果归因 |
| [成员 D 竞技场与自演化报告](AGE_Gomoku/outputs/final_report/member_d/README.md) | 单步归因、[整合工作树六组全局消融](AGE_Gomoku/outputs/member_d/exp2-global-20261223/README.md)、三类门控自演化与 207 盘完整棋谱复盘 |
| [代码运行说明](AGE_Gomoku/README.md) / [工具接口说明](AGE_Gomoku/src/tools/README.md) | 统一命令行参数、`.env.local` 配置模板、工具调用与历史文档索引 |

---

## 代表性实测结果摘要

不同评测任务的候选范围、目标提示与对手强度不同，各表独立统计，不跨表混算。完整分项与未完赛归因见[标准化结果总表](docs/unified_results/README.md)。

### 1. 整合工作树 M0..M6 七组同基准全局消融（30 道无提示盲测残局 + 70 个计划对局槽位）

通过统一评测器在单模型 `deepseek-v4.1-flash-mb`、冻结 30 道盲测残局与五档对手（`random`、`greedy`、`mcts200`、`mcts500`、`option3-strict`，同种子执黑执白换边各一局）上完整对齐四位成员全部模块，其中 `M6` 挂载真实 `Rapfi` 模型上下文协议候选搜索工具（详见[归档报告](AGE_Gomoku/outputs/unified_m0_m6_20261226/README.md)；成员 D 在官方 `deepseek-flash` 端点上的 `M0..M5` 对照批次见[六组全局消融](AGE_Gomoku/outputs/member_d/exp2-global-20261223/README.md)）：

| 组别 | 模块组成 | 盲测残局命中 | 完赛 / 计划局数 | 胜 / 和 / 负 | 完赛得分率 | 计划积分 | 总词元消耗 |
| :---: | --- | ---: | ---: | :---: | ---: | ---: | ---: |
| `M0` | 课程原版裸模型接口 | 2/30 | 0/10 | 0/0/0 | — | 0.0/10 | 78,166 |
| `M1` | 课程原版单步试走基线 | 1/30 | 1/10 | 0/0/1 | 0.0% | 0.0/10 | 177,049 |
| `M2` | 成员 A 五项核心增强与续算 | 17/30 | 8/10 | 6/1/1 | 81.2% | 6.5/10 | 3,890,814 |
| `M3` | `M2` 加成员 B 第三版动态战术卡与强制胜证明 | 21/30 | 8/10 | 7/0/1 | 87.5% | 7.0/10 | 2,563,402 |
| `M4` | `M3` 加成员 C 双层只读记忆 | 21/30 | 8/10 | 8/0/0 | 100.0% | 8.0/10 | 3,164,890 |
| `M5` | `M4` 加成员 D 门控演化急防规则 | 20/30 | 8/10 | 7/0/1 | 87.5% | 7.0/10 | 3,064,817 |
| `M6` | `M5` 加成员 C 真实 Rapfi 协议搜索工具 | 20/30 | 8/10 | 8/0/0 | 100.0% | 8.0/10 | 2,507,283 |

团队引擎五组（`M2..M6`）共 50 局受测方自身非法中止为 0 局，仅在与 `option3-strict` 对弈的各 2 局中由对手侧触发三次非法输出中止；面对其余四档对手共 8 局，`M4` 与 `M6` 均达成 8 胜 0 负全胜，且 `M6` 比 `M5` 节省 18.2% 总词元。

### 2. 外部搜索工具与软核验四组整盘对照（每组 30 个均衡开局换边场景）

对手为独立校准后的定深外部搜索，模型为 `deepseek-v4.1-flash-mb`：

| 配置 | 完赛 / 计划 | 胜 | 和 | 负 | 完赛得分率 | 计划得分率 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 修改版 A 基线 | 27/30 | 9 | 0 | 18 | 33.3% | 30.0% |
| A 加外部搜索工具与软核验 | 26/30 | 23 | 0 | 3 | 88.5% | 76.7% |
| A 加动态战术卡 | 21/30 | 7 | 0 | 14 | 33.3% | 23.3% |
| A 加双层只读记忆 | 21/30 | 8 | 1 | 12 | 40.5% | 28.3% |

### 3. 战术提示卡在有无题目目标下的配对对照

- **冻结 48 题带目标评测**：无卡 34/48、全量六卡 42/48、动态双卡 43/48，动态组比全量组节省 23.2% 输入词元。
- **扩展 32 题无目标盲测**：无卡 17/32、全量六卡 22/32、动态双卡 19/32，动态组比全量组节省 24.3% 输入词元。

离线交互式棋谱页（下载到本地后使用浏览器直接打开）：[工具与记忆四组 120 场景](docs/results/a-four-revised-30games-replay.html) · [八组 240 场景](docs/results/eight-groups-30games-replay.html) · [早期记忆对局](docs/results/replay.html) · [成员 D 170 盘对局索引](AGE_Gomoku/outputs/member_d/replays/对局索引.md)。

---

## 仓库目录结构

```text
AGE_Gomoku/
  .env.example                      统一本地环境变量配置模板（零密钥）
  run.py                            统一命令行主入口（离线演示、实战、题库、消融、自演化、统一评测）
  src/
    config.py                       统一环境解析与安全子进程环境构造中心
    core/                           棋盘感知、反事实推演、强制胜证明、自适应预算与并发限流客户端
    skills/                         三版战术提示卡库、动态打分路由器与程序化几何核查
    memory/                         局部案例、多步分支计划与整局复盘双层只读记忆
    tools/                          局内候选分析服务、命令行、模型上下文协议服务端与软核验策略
    arena/                          多档基准对手、课程原版树搜索适配与分层消融执行器
    evolution/                      带回归否决门控的提示卡改写与可执行策略演化循环
    viz/                            逐手记录导出与零外部依赖单页交互复盘生成器
    unified/                        统一组装工厂、对手注册表、标准结果结构与只读历史索引器
  benchmarks/                       战术题库、成员 A 独立基准、记忆与工具规划实验审计器
  reference/                        冻结原始 A 分支源码快照与哈希清单（只读对照基准）
  outputs/ & reports/               已提交的成员评测归档证据与完整棋谱（本地大体积原始日志已忽略）
  tests/                            全仓离线单元测试套件
docs/                               跨成员统一协议说明、逐阶段实验报告、精简证据包与标准化总表
RL26Fall_final_project/             课程原始基准代码（Option1 树搜索、Option2 裸模型、Option3 单步试走）
```

---

## 快速离线验证与统一评测入口

进入 `AGE_Gomoku/` 目录，无需配置任何在线模型密钥即可完成全仓完整性核验与离线试跑：

```bash
cd AGE_Gomoku

# 1. 核验实验目录（25 项阶段 + 13 项团队实验 = 38 项）与 43 个参考源码 SHA-256
PYTHONDONTWRITEBYTECODE=1 python3 -m benchmarks.tool_planning.catalog verify

# 2. 核验精简证据包 42 个文件哈希与 104 盘棋谱逐手回放
PYTHONDONTWRITEBYTECODE=1 python3 -m benchmarks.memory.export_review --verify

# 3. 核验全组整合及四位成员全部 39 个历史批次的 Result Schema v2 标准化索引
PYTHONDONTWRITEBYTECODE=1 python3 -m src.unified.history_indexer --verify

# 4. 运行全量单元测试套件
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v

# 5. 运行 M0..M6 七组统一评测离线闭环
PYTHONDONTWRITEBYTECODE=1 python3 run.py --mode unified-eval --mock \
  --configs M0,M1,M2,M3,M4,M5,M6 --benchmark b30 --max-puzzles 2 \
  --opponent greedy --num-games 2 --external-tool local \
  --output-dir /tmp/age_unified_verify
```

完整模型上下文协议子进程测试需 Python 3.10 及以上环境并安装 `AGE_Gomoku/requirements-mcp.txt`；课程原版蒙特卡洛树搜索需安装 `numpy`。在线重跑实验前请将 `AGE_Gomoku/.env.example` 复制为 `AGE_Gomoku/.env.local` 并填入本地服务凭据。
