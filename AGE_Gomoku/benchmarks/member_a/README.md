# Member A Benchmark V1 (development)

独立于 B 的 Skill 题库。仅使用 Python 标准库及现有项目代码；不修改 src 或共享 schemas。
安装：将 member_a 整个目录放入 AGE_Gomoku/benchmarks/。

## 运行（在 AGE_Gomoku 目录）
```bash
python3 benchmarks/member_a/evaluate.py --mode audit
python3 benchmarks/member_a/evaluate.py --mode mock --limit 1
```
真实模型小规模试运行（需已配置 GOMOKU_BASE_URL、GOMOKU_MODEL、GOMOKU_API_KEY）：
```bash
export GOMOKU_JSON_SCHEMA=0
python3 -u benchmarks/member_a/evaluate.py --mode live --limit 1
```
完整四组实验去掉 --limit 1。--groups A0 A3 可只运行指定组。
--limit 是每个类别的上限。默认关闭 Fast-Path 以实际测试双阶段调用；
--fast-path 可用于另外一套端到端效率实验，不应混入同一对照。
B Skill、C Memory、B forcing proof 在四组中均关闭，搜索深度默认 2。
显式构造参数覆盖 shell 中 A 的增强环境变量。

## 数据和评分
固定随机种子生成 64 个合法非终局开发局面：
12 个一步胜（perception）、16 个唯一必防（threat）、
16 个三半步双胜点战术（lookahead）、12 个同一战术目标的决策测试（decision）、
8 个普通局面（routine）。
类别是开发测试用途标签，并不意味着独立测量五种能力。
独立规则验证器枚举五格窗口；三半步目标定义为落子后己方至少两个不同的
一步胜点且对方没有一步胜点，而不是完整 VCF/VCT 搜索。
普通局面没有标准最佳动作，不计入准确率分母。
题库不传标准答案或目标标签给模型。
audit 检查矩阵、末手/执子方、双方一步胜点、答案候选覆盖、
以及每局抽样候选的立即胜、对手一步胜点、双胜点事实。
尚未检查射线文本、所有棋型和完整多步最优性。
题目是合成且相似度较高的开发集，不能作为独立泛化证明。
生成方式与标签见 generate_cases.py、reference_solver.py。

## 消融与输出
A0 原版，A1 仅上下文重放，A2 仅证据约束，A3 两者开启。
outputs/a_benchmark/ 下每次运行生成 JSONL（逐题结果和 TurnTrace）及 summary.json。
accuracy 以成功完成的有答案题目计；需同时报告 scored_attempted、scored 和 errors，
避免忽略失败请求。unreviewed 统计模型第二阶段选择（非最终执行），分母 review_eligible。
api_calls 为成功局面的逻辑模型调用数，非实际 HTTP 请求数；失败请求成本未计入。
Mock token 数是估计值；Mock 准确率不能代表真实模型棋力。
完整 64×4 实验有 256 次局面决策，常规双调用约 512 次逻辑模型调用，
还可能有安全重试和传输重试。先运行小样本，不要直接启动全量。
