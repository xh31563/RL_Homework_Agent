"""五子棋 Agent Harness 起步示例：初选、推演、复核、落子。"""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "Option2"))
from game import empty_cells, label, play_game, xy
from llm_agent import ask_model


def simulate(board, move):
    """在棋盘副本上试走，检查对方下一手有哪些立即取胜的落点。"""
    pos = deepcopy(board)
    if pos.is_ended() or not pos.is_legal(xy(move)):
        raise ValueError(f"无法推演 {move}")
    pos.play_stone(xy(move))
    if pos.is_ended():
        return {"直接获胜": bool(pos.winner), "对手一步胜点": []}
    winning_replies = []
    for reply in empty_cells(pos):
        trial = deepcopy(pos)
        trial.play_stone(reply)
        if trial.is_ended() and trial.winner:
            winning_replies.append(label(reply))
    return {"直接获胜": False, "对手一步胜点": winning_replies}


def choose_move(board, options):
    """可替换的决策环节。这个示例让程序调用工具，模型读取结果后复核。"""
    draft = ask_model(board, options)
    evidence = simulate(board, draft)
    feedback = f"初选 {draft} 的推演结果：{json.dumps(evidence, ensure_ascii=False)}。请确认或改选。"
    final = ask_model(board, options, feedback)
    print(f"模型初选 {draft}　工具返回 {evidence}　模型复核 {final}", flush=True)
    return final


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="调用模型，从空盘下完一局")
    if parser.parse_args().live:
        print("黑方运行 Harness，白方为程序对手。", flush=True)
        play_game(choose_move)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
