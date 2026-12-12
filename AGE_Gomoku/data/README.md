# 当前对局记忆库

- `memory_cases.json`：当前运行副本，初始为 100 盘来源提取的 519 条攻防经验，逐字节复制自固定实验快照。
- `memory_cases.provenance.json`：初始案例的来源与提取证据。
- `memory_cases.seed_manifest.json`：初始快照哈希、数据隔离边界和来源位置。

`run.py` 的 live/human/兼容模式默认会查找此路径。对局学习可能继续增加运行副本，因此重复科学实验应使用不可变的 `reports/memory_iteration_20261210/experience_scaling/games_100/memory.json`，不要以此运行副本代替固定快照。

现有攻防机制与先前回退记录全部保留；该副本的设置不代表已经证明它在独立留出棋局上最优。评测时保持记忆只读，不将留出题反馈加入运行副本。初始来源中的两盘与旧 v2/v3 留出划分重叠，不将那些旧划分当作独立测试；v4 的当前隔离边界无交叉。

查看 [经验扩容与阶段复盘](../../docs/memory经验扩容与复盘-20261210.md) 和 [逐轮调用记录](../reports/memory_iteration_20261210/ITERATIONS.md)。
