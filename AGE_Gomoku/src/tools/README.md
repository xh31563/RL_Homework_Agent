# 局内候选推演工具

当前接口分为通用候选分析、指定目标规划、自然走法建议和冲突核验。完整架构见[代码说明](../../../docs/代码结构与版本说明-20261214.md)，每轮效果见[总报告](../../../docs/全部实验总结与结果分析-20261214.md)。

| 用途 | 模块 | 当前语义 |
| --- | --- | --- |
| 检查棋盘/模拟/候选分析/目标规划 | `mcp_server` | 四个通用工具，目标规划仅支持列明的谓词 |
| 自然走法建议 | `gomocup_server` | `advise_position`，根Top5与候选合并≤8 |
| 严格历史核验 | `conflict_server` | `verify_override`，要求反驳线及加深支持 |
| 当前软核验 | `soft_conflict_server` | `verify_override`，加深比较供参考，不硬性代选 |

当前分层策略为 `evidence_policy.py`；最新整局用 `game_evidence_policy.py`处理一步胜负和空分数。严格旧版完整保留。软版同50题A/工具/A＋工具26/33/36；最新整局A＋工具23胜3负4未完成，条件不同，不跨任务解释分数。

`analysis.py`的local后端复用既有本地推演，Rapfi后端逐候选搜索并统一己方视角。MCP是调用协议，棋力来自搜索、规则核验、候选和最终选择的组合。主程序显式传入分析器才启用工具；实验MCP入口确实使用子进程握手/调用，没有把Python直调记作MCP。

四个工具均接收按时间排序的坐标列表：`A1` 是左上角，`O15` 是右下角，黑先、白后；规则固定为 15×15 无禁手、五连或长连胜。

| 工具 | 输入 | 返回 |
| --- | --- | --- |
| `inspect_position` | `moves` | 棋盘、执子方、合法空位、双方威胁、终局 |
| `simulate_line` | `moves, line` | 在副本上试走指定分支；逐步威胁和终局 |
| `analyze_candidates` | `moves, candidates, view?` | 每个候选的证据；最多 8 候选。MCP 默认 `full`，Rapfi 可选 `decision` |
| `plan_candidates` | `moves, candidates, objective, options?, limit?, view?` | 检查整个允许列表的目标事实、补候选、再调用配置的分析后端；最多分析 8 点 |

工具不修改正式棋盘，也不读跨局 Memory。非法历史、重复／非法候选、终局后续走、无效搜索和超时均报错，不静默换后端。一步成五／对手一步成五在本地验证，标为 `*_verified_locally`，不计入搜索次数。`searched` 结果要求深度与实际节点数均大于零，并逐手检查主变是否合法。

`root_score` 越高越有利于原执子方；它等于候选落下后、对方视角引擎评分的相反数。它不是胜率，与局部启发式分数也不是同一量纲。有限搜索或一条终局主变不能证明对所有应手必胜。深度可能包含引擎延伸，不能用主变长度替代完成深度；节点配置和实际节点也分别记录。

## Python / CLI

在 `AGE_Gomoku/` 下运行，普通 Python/CLI 只需 Python 3.9 标准库：

```bash
python3 -m src.tools.cli inspect --moves H8 I8 H9 I9
python3 -m src.tools.cli line --moves H8 I8 --line H9 I9 H10
python3 -m src.tools.cli analyze --moves H8 I8 H9 I9 --candidates H10 G8 J8 \
  --backend local --local-nodes 48 --local-plies 6
```

本机历史实验中已有 Rapfi 可执行文件、配置与权重，下面命令可直接使用；它们不随精简仓库发布。在其他机器上换成实际路径、匹配的配置和模型，不依赖这个历史目录自动猜测：

```bash
python3 -m src.tools.cli analyze --moves H8 I8 H9 I9 --candidates H10 G8 J8 \
  --backend rapfi \
  --engine-binary reports/gomocup_memory_30_20261210/judge/pbrain-rapfi \
  --engine-config reports/gomocup_memory_30_20261210/judge/config.toml \
  --nodes 10000 --depth 3
```

引擎进程复用原项目 `benchmarks.memory.gomocup_external.Rapfi` 适配器，显式传入路径；没有复制一套新协议解析器。二进制、配置及同目录 `.bin`／`.nnue` 模型会记录 SHA256。若配置引用其他目录或其他格式权重，正式实验还需将那些资产单独冻结。引擎源码和许可见 [Rapfi](https://github.com/dotb1ue/rapfi)。

## MCP stdio

MCP 传输层使用官方 Python SDK，需 Python 3.10+；本机已在 `.venv` 安装 Python 3.12 与固定的 MCP 1.28.1。模型不需要再通过网络转调它：Harness 默认直接调用同一 Python 工具，MCP 是提供给外部客户端的接口。

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-mcp.txt
.venv/bin/python -m src.tools.mcp_server --backend local --local-nodes 48
```

使用 Rapfi 时，在 MCP server 命令后附上与 CLI 相同的 `--backend rapfi --engine-binary ... --engine-config ... --nodes ... --depth ...`。正常运行时 stdout 专用于 MCP，服务日志写 stderr。

MCP 客户端可传 `{"moves":["H8","I8"],"candidates":["H9","G8"],"view":"decision"}` 取得简洁视图。该 `analyze_candidates` 视图不会排序、补候选或替模型落子；局部后端不支持该视图并会明确报错。简洁格式只消除部分解释歧义，不保证满足题目目标，也不把有限搜索结果变成必胜证明。原有三个诊断工具不做完整目标核验；新增 `plan_candidates` 提供列明的方向／叉点／有限连续四目标事实。

客户端配置示意（把 `/ABS/AGE_Gomoku` 换成实际绝对路径）：

```json
{
  "mcpServers": {
    "gomoku-analysis": {
      "command": "/ABS/AGE_Gomoku/.venv/bin/python",
      "args": ["-m", "src.tools.mcp_server", "--backend", "local"],
      "env": {"PYTHONPATH": "/ABS/AGE_Gomoku"}
    }
  }
}
```

未自动修改任何客户端的 MCP 配置。新规划工具的 `options` 应传课程实际列表；省略时使用课程一格邻域。已支持的目标通过运行时方向识别／有限连续四求解器核验，不读取题库答案；不支持的文本标未知。受约束的决策集成及新原始 A 入口见[修复说明](../../../docs/Rapfi目标核验与候选范围修复-20261213.md)，与旧 `candidate_analyzer` 替换模拟模式分开。

## 接入 Harness 与完整对局

```python
from src.core.engine import GomokuHarnessEngine
from src.core.llm_client import LLMClient
from src.tools.analysis import RapfiCandidateAnalyzer
from benchmarks.memory.gomocup_external import Rapfi

tool = RapfiCandidateAnalyzer(Rapfi(binary="/ABS/pbrain-rapfi", config="/ABS/config.toml"),
                              nodes=10000, depth=3)
engine = GomokuHarnessEngine(LLMClient(), candidate_analyzer=tool,
                            enable_memory=False, enable_skills=False,
                            enable_fast_path=False, enable_safety_gate=False)
move, trace = engine.choose_move(board)
```

模型先提出 2–3 候选，再读取工具证据选择。本轮外部工具模式把最终 schema 限制在已分析候选内；工具不按分数自动落子。记录保留初选、工具事实、原始引擎请求／输出、模型最终选择和真实落子。已有代码不传 `candidate_analyzer` 时继续走原流程。

完整流程检查（默认 mock 模型，对手是确定性的战术程序）：

```bash
python3 -m benchmarks.tool_planning.play --backend rapfi \
  --engine-binary reports/gomocup_memory_30_20261210/judge/pbrain-rapfi \
  --engine-config reports/gomocup_memory_30_20261210/judge/config.toml \
  --depth 3 --output reports/tool_planning_my_new_smoke
```

输出目录必须不存在，避免覆盖历史。包含 `protocol.json`（配置、源码／引擎哈希、空盘输入）、`turns.jsonl`（每步模型请求和工具记录）、`boards.txt`（每步棋盘直至终局）、`status.json` 和 `summary.json`。失败时保留错误阶段与已取得的模型／工具记录，不算胜负。

真实模型运行：先在当前 shell 配好 `GOMOKU_BASE_URL`、`GOMOKU_MODEL`、需要时的 `GOMOKU_API_KEY`，在上面命令中加 `--live` 并换新输出目录。源码和报告不会保存 API key。未配置时明确失败，不会以 mock 冒充真实实验。可用 `--agent-side white` 交换颜色。

`play.py` 是通用对局入口。后续新增的 `benchmarks/tool_planning/compare_live.py` 提供已冻结的有／无工具配对实验：两组共享初选、相同次数复核、仅证据不同；另有 `audit_live.py` 只读审计。它复用此前本机网关的凭据来源，需完整本地 30 题材料与 Rapfi 归档，不是一份精简检出后即可直接跑的跨机器服务配置。课程单候选示例组尚未额外运行，不能用 mock 胜负或不同分数尺度宣称提升。

## 首版验证（此前阶段）

2026-12-12：157 项完整测试通过（Python 3.12，包含新增 15 项）；官方 MCP 客户端完成 stdio 握手、三个工具发现与调用，并另实测 MCP→Rapfi 的三候选分析。规则验证涵盖黑白视角、长连、终局、非法／重复落点、主变、0 深度、0 节点、超时和原棋盘不变。

完成一盘 53 手 mock 流程：54 次 mock 模型决策、73 次真实引擎搜索均完成深度 3、6 次本地胜点／终局核验，0 次真实模型调用。初版曾因“一步胜返回 0 节点”停止，修复后用独立目录重跑；这是 1 个棋局输入的 2 次流程尝试（1 次失败、1 次完成），不是 2 盘独立实验。mock 最终选择均为第一候选，不能用它证明模型会有效使用工具。

本地原始证据：`reports/tool_planning_research_20261212/`、`reports/tool_planning_mock_20261212_v1/`（失败保留）、`reports/tool_planning_mock_20261212_v2/`（完成）。精简结果见[验证记录](../../../docs/tool-planning-verification.json)。

```bash
python3 -m unittest discover -s tests -p test_tool_planning.py -v
.venv/bin/python -m unittest discover -s tests -v
python3 -m benchmarks.memory.export_review --verify
```

普通 Python 没有可选 MCP 依赖时，MCP 传输测试会明确跳过；完整 157 项通过指的是安装依赖后的 `.venv` 执行。
