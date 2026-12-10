"""使用兼容 /chat/completions 的模型服务。仅依赖 Python 标准库。"""
import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from game import board_text


def ask_model(board, options, feedback=""):
    base = os.environ.get("GOMOKU_BASE_URL", "").rstrip("/")
    model = os.environ.get("GOMOKU_MODEL", "")
    if not base or not model:
        raise ValueError("请先设置 GOMOKU_BASE_URL 和 GOMOKU_MODEL，见 README.md。")
    side = "X" if board.now_playing == 1 else "O"
    prompt = f"当前棋盘：\n{board_text(board)}\n你执 {side}。合法候选：{', '.join(options)}。"
    if feedback:
        prompt += "\n" + feedback
    messages = [
        {"role": "system", "content": '你是五子棋手，先连成五子或以上获胜。请选择一个合法候选，只输出 JSON，如 {"move":"E5"}。'},
        {"role": "user", "content": prompt},
    ]
    payload = {"model": model, "messages": messages, "temperature": 0}
    if os.environ.get("GOMOKU_JSON_SCHEMA", "1") != "0":
        schema = {"type": "object", "properties": {"move": {"type": "string", "enum": options}},
                  "required": ["move"], "additionalProperties": False}
        payload["response_format"] = {"type": "json_schema", "json_schema": {"name": "move", "schema": schema}}
    headers = {"Content-Type": "application/json"}
    token = os.environ.get("GOMOKU_API_KEY")
    if token:
        headers["Authorization"] = "Bearer " + token
    for attempt in range(3):
        request = Request(base + "/chat/completions", data=json.dumps(payload).encode(), headers=headers)
        try:
            with urlopen(request, timeout=90) as response:
                answer = json.load(response)["choices"][0]["message"]["content"]
        except HTTPError as exc:
            raise RuntimeError(f"模型服务返回 HTTP {exc.code}，请核对地址、认证和结构化输出设置。") from exc
        except URLError as exc:
            raise RuntimeError("无法连接模型服务，请核对地址和服务状态。") from exc
        try:
            move = json.loads(answer)["move"].strip().upper()
            if move in options:
                return move
        except (TypeError, ValueError, KeyError, AttributeError):
            pass
        messages.append({"role": "assistant", "content": str(answer)})
        messages.append({"role": "user", "content": '请从候选中选择一项，按 {"move":"坐标"} 回复。'})
    raise ValueError("模型连续三次没有给出合法候选。")
