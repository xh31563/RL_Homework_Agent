# 选项二 · 基于 LLM 的对弈

在解压后的参考代码根目录运行。默认使用 15×15 棋盘，黑方先手，每一步都会打印棋盘，直到胜负或满盘和棋。

```bash
# 检查对局环境，黑白双方均为程序棋手，无需密钥
python3 Option2/offline_game.py
```

配置一个支持 chat/completions 的本地或在线服务。GOMOKU_BASE_URL 填服务提供的基础地址（例如本地服务的 http://127.0.0.1:8000/v1），GOMOKU_MODEL 填服务实际提供的模型名。在线服务若要求认证，在环境中设置 GOMOKU_API_KEY。示例地址和名称需要换成自己的配置。

```bash
export GOMOKU_BASE_URL='http://127.0.0.1:8000/v1'
export GOMOKU_MODEL='你的模型名'
python3 Option2/offline_game.py --live > 对局记录.txt
```

默认用 JSON Schema 引导模型输出合法坐标。若服务不支持该参数，可设置 GOMOKU_JSON_SCHEMA=0，程序仍检查模型的回复。A1 在左上角，O15 在右下角，示例从天元 H8 开局。X、O 分别代表黑棋、白棋。示例中黑方使用模型，白方在棋子周围随机选点。

- ChessBoard.py 提供棋盘、合法性与终局判断。
- game.py 提供坐标、候选落点、棋盘显示和对局循环。
- llm_agent.py 的 ask_model 接收棋盘、候选和可选反馈。可自行设计局面表示、提示或策略。
