# A 成员最终验收补丁（A-Final-01 / A-Final-02）

适用基线：feature/a-core，e649221（使用此前上传的对应源码重建验证，未直接检出远程分支）。
压缩包内路径相对于 AGE_Gomoku 根目录。仅替换 src/core/llm_client.py，
新增 tests/test_a_concurrency.py 与 tests/test_a_threat_scanner.py。
不改 engine.py、tools.py、perception.py、共享 schemas 或 D 的模块。

## 并发限流
- LLMClient 新增末尾可选参数 max_concurrency，优先于环境变量 GOMOKU_MAX_CONCURRENCY，默认 5。
- 每个客户端独立使用 BoundedSemaphore，限制同时在途的 HTTP 请求；覆盖打开、读取、关闭。
- 退避睡眠在许可释放后进行，异常退出也自动释放。Mock 不访问 HTTP。
- 非全局/跨进程限流，不是 RPM/TPM 限额，不能保证消除供应商 429。
- 保留原有 JSON 回退、重试、Token 统计和双模型接口；未改变决策策略。
- 原有 Token 统计口径仍不包括所有失败请求可能产生的计费。

## 测试
新增 6 项并发测试和 20 项扫描器专项测试。8 个模拟请求的峰值在途数为 2，
包括 play/reflect 共用同一客户端。棋型测试使用合法交替落子，并检查视角反转及状态保持。
全仓 116 项测试在重建环境中通过；无真实 API 请求。尚未包含 D 最新合并版本。
运行：
    python3 -m unittest discover -s tests -p 'test_a_concurrency.py' -v
    python3 -m unittest discover -s tests -p 'test_a_threat_scanner.py' -v
    python3 -m unittest discover -s tests

建议提交：
    git add src/core/llm_client.py tests/test_a_concurrency.py tests/test_a_threat_scanner.py
    git commit -m "fix(core): bound API concurrency and add dedicated threat tests"
    git push origin feature/a-core

此补丁不要求重跑之前的真实对局。既有实验仍对应补丁前版本。
