# 方案、实验与工具文档导航

> **2026-12-27 全仓统一与正交评测入口**：四位成员（A、B、C、D）代码整合说明、旧基准校准审计、正交单因子 `O0..O7` 与顺序联调 `M0..M6` 双矩阵定义见[全仓统一架构与评测协议说明](全仓统一架构与评测协议说明-20261226.md)；跨局记忆模块六次演进得分变化、候选池影响与“原本答对加记忆变错”逐案机制解析见[Memory 模块完整演进与机制解析报告](Memory模块完整演进与机制解析报告.md)（完整 16 张原始数据台账见[Memory 模块专项实验整理与深度分析](Memory模块专项实验整理与深度分析-20261227.md)）；按任务类别分表汇总的全部 41 个实验批次标准化结果见[全仓历史实验标准化总表](unified_results/README.md)（机器可读索引：[unified_experiments_index.json](unified_results/unified_experiments_index.json)）。[实验目录](experiment-catalog.json)在原 25 项阶段证据基础上通过兼容扩展字段 `team_experiments` 收录了全组正交消融与各成员共 15 项核心归档证据。
> - 全组正交单因子主证据：[U03 校准困难中盘 24 题与双层平衡开局 64 场对弈](../AGE_Gomoku/outputs/orthogonal_hard24_arena_20261227/README.md) · [U02 盲测战术与静默效率套件](../AGE_Gomoku/outputs/orthogonal_member_a_v2_20261227/README.md) · [U01 七组顺序联调归档](../AGE_Gomoku/outputs/unified_m0_m6_20261226/README.md)
> - 成员 A 报告入口：[成员 A 实验报告](../AGE_Gomoku/docs/member_a/A_EXPERIMENT_REPORT.md) · [交接说明](../AGE_Gomoku/docs/member_a/A_HANDOFF.md)
> - 成员 B 报告入口：[Gomocup 2026 带目标 48 题评测](../AGE_Gomoku/reports/gomocup_2026/README.md) · [扩展 32 题无目标提示盲测](../AGE_Gomoku/reports/gomocup_2026/no_objective_extension/README.md)
> - 成员 D 报告入口：[成员 D 小组交接与实验报告](../AGE_Gomoku/outputs/final_report/member_d/README.md) · [整合六组全局消融](../AGE_Gomoku/outputs/member_d/exp2-global-20261223/README.md) · [实验复核](../AGE_Gomoku/outputs/member_d/实验复核.md)

记忆与工具迭代阶段以[全部实验总结](全部实验总结与结果分析-20261214.md)、[代码结构与版本](代码结构与版本说明-20261214.md)、[核验与待提交清单](核验与待提交清单-20261214.md)为主入口。以下逐轮记录描述当时状态，“尚未测”不表示后续没有完成。

- [修改版A四组各30盘补充实验](修改版A四组各30盘补充实验-20261213.md)：全部120场景已尝试、95真实终局；A／A＋工具／A＋Skill／A＋Memory分别9／23／7／8胜。A沿用已审计基线，其他三组新补跑；[逐手棋谱](results/a-four-revised-30games-replay.html)及[审计JSON](a-four-revised-30games-results-20261213.json)。
- [修改版A单组30盘复测](修改版A单组30盘复测-20261213.md)：9胜18负3未完成，含授权429恢复；旧版6胜17负7未完成，共同20终局2改善3退步。附[逐手棋谱](results/a-revised-30games-replay.html)。
- [Gomocup官方赛制与当前对手对照](Gomocup官方赛制与当前对手对照-20261213.md)：官方多AI对弈、12开局换色、时间／资源限制，与当前depth1诊断的区别和后续评测建议。
- [单工具输棋与建议采纳复核](单工具输棋与建议采纳复核-20261213.md)：323次落子中228次采纳最高建议、85次选较低分、10次未分析落点；4次拒绝明确一步败局警告。[逐手诊断](tool-only-games-adoption-20261213.json)。
- [单Skill零胜与对手强度复核](单Skill零胜与对手强度复核-20261213.md)：depth1真实搜索含义、106次卡片注入、26盘可避免短杀及原始示例；[诊断数据](skill-only-games-diagnostic-20261213.json)。
- [A证据分层软核验修改](A证据分层软核验修改-20261213.md)：可选反驳线、核验保留合法范围；三组50题26／33／36，无新增失败，成本与仍有的错误选择明确列出。[审计](evidence-revision-v2-hard50-results-20261213.json)。
- [八组240个场景离线棋谱](results/eight-groups-30games-replay.html)：原版每组30盘，211真实终局、29未完成；逐步查看落子、理由和中断位置。
- [A证据分层与冲突核验试验](A证据分层与冲突核验试验-20261213.md)：三配置旧提示重跑24／32／31，新版25／36／36；局部分数提示隔离对照、硬约束副作用、调用成本与完整审计。[逐题数据](evidence-revision-hard50-results-20261213.json)。
- [对手强度与八组反向增益复核](对手强度与八组反向增益复核-20261213.md)：说明depth1对手的弱化、合理多强度／多引擎设计；逐题解释A＋工具／Skill／Memory退步及归因边界。
- [Gomocup 难题 50 与八组各 30 盘消融](Gomocup难题50与八组30盘消融-20261213.md)：50题得分9／33／9／10／26／30／24／24；240场景全部结束，211终局、29未完成，A＋工具17胜7负6未完成。保留弱对手与同源引擎限制；[单步审计](gomocup-hard50-eight-results-20261213.json)／[对局审计](gomocup-eight-30games-results-20261213.json)。
- [修复版 A 与目标工具同 30 题实测](修复版A与目标工具同30题实测-20261213.md)：真实 DeepSeek-mb 两轮均 27/30→30/30；150 次新模型请求，说明旧 24 的候选上限及规则约束的归因边界；[精简审计](a-vs-objective-rapfi-live-results-20261213.json)。
- [Rapfi 目标核验与候选范围修复](Rapfi目标核验与候选范围修复-20261213.md)：新增规划 MCP、运行时目标事实／合法候选补充与约束；184 项测试、30 次真实 MCP、95 次搜索通过；其后模型成绩见下一阶段复测；[工具核验数据](rapfi-objective-fix-verification-20261213.json)。
- [Rapfi 降分原因独立复核](Rapfi降分原因独立复核-20261212.md)：固定候选上限 24/30，简洁版 59/60 跟随最高分；区分课程候选域与战术目标，收窄先前因果解释；[离线诊断数据](rapfi-degradation-reaudit-20261212.json)。
- [Rapfi 证据视图修复复测](Rapfi证据视图修复与30题复测-20261212.md)：三组两轮均 24/30、22/30、21/30；统一分数视角没有修好总分，补充课程 options 与目标核验问题；[精简独立审计](rapfi-evidence-repair-results-20261212.json)。
- [A 与 A＋Rapfi/MCP 同 30 题对照](A与A加Rapfi-MCP同30题对照-20261212.md)：五项 A 增强全开，MCP 实际调用；两轮均 24/30→22/30，保留负结果、模型误读与候选覆盖上限。候选域解释见最新复测。
- [feature/a-core 工具实现核查](feature-a-core工具实现核查-20261212.md)：远端提交 `3f089cc` 的工具底座、A 新增推演／复核机制、默认开关、116 项离线实测与接口差异。
- [工具搜集方法与扩展清单](五子棋工具扩展调研-20261212.md)：新增核查其他引擎、VCF／VCT 求解器和 MCP，区分源码核查与实测，并验证 Rapfi 主动推荐 Top-5 的能力。
- [DeepSeek 有／无工具配对实测](DeepSeek工具有无配对实验-20261212.md)：真实 `deepseek-v4.1-flash-mb` 的 30 题两次重复与 4 次整局尝试，单步改善与完整对局问题分开报告。
- [五子棋工具调研与候选推演方案](五子棋工具调研与候选推演方案-20261212.md)：课程要求复核、MCP／引擎源码核查与 Rapfi 工具选型。
- [新工具使用说明](../AGE_Gomoku/src/tools/README.md)：Python／CLI、MCP、完整对局入口及验证边界。
- [首版工具验证记录](tool-planning-verification.json)：此前的同候选引擎诊断、MCP、测试和 mock 整局核验摘要；[后续真实模型精简证据](tool-ab-deepseek-mb-results.json)。
- [方案与实验总览](Memory实验总览.md)：所有主要方案、真实结果、回退与解释边界。
- [Memory机制说明](Memory机制说明.md)：局部案例、分支计划、整局复盘、双层检索与已知问题。
- [提交与复现说明](提交与复现.md)：提交范围、凭据与大文件边界、离线验证及在线运行限制。
- [GitHub提交说明草稿](GitHub提交说明.md)：可复用的commit标题、PR描述和检查结果。
- [精简数据索引](results/README.md)：统计、协议、104盘精简棋谱、记忆快照和同提示差异证据。

## 按日期保留的调研与诊断

以下记录描述当时的方案和阶段状态。文内“尚未运行”“等待判断”等属于历史，不代表当前状态；指向`AGE_Gomoku/reports/`和`127.0.0.1`的链接需要本地完整归档，不随精简提交提供。论文内容是设计参考，不将论文收益当作本项目实测结论。

- [最初Memory调研与方案](memory增强调研与方案-20261210.md)
- [近期论文与逐步实测](memory近期论文与逐步实测-20261210.md)
- [零命中诊断与修复](memory零命中诊断与修复-20261210.md)
- [攻防经验扩容与复盘](memory经验扩容与复盘-20261210.md)
- [初始与最终30题比较](memory初始最终30题对照-20261210.md)
- [题目审计、无Skill与机制说明](题目审计与Memory机制完整说明-20261210.md)
- [轨迹审计与无增益原因](Memory轨迹审计与无增益原因-20261210.md)
- [独立Memory评测方案](独立Memory评测方案-20261210.md)
- [评价差与多步Memory改进](评价差解释与多步Memory改进-20261211.md)
- [2026-12-11时的机制说明](当前Memory结构检索与冲突处理-20261211.md)
- [课程大作业说明](../《深度强化学习》课程26Fall期末大作业说明.pdf)
