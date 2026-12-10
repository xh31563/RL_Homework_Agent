"""运行一盘本地五子棋并逐手打印。"""
import argparse
import random
from game import play_game
from llm_agent import ask_model


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="黑方使用配置的真实模型")
    args = parser.parse_args()
    if args.live:
        print("黑方调用真实模型，白方为程序对手。", flush=True)
        play_game(ask_model)
    else:
        print("本地棋盘演示：黑白双方均使用固定种子的程序棋手。")
        rng = random.Random(67)
        play_game(lambda board, options: rng.choice(options))


if __name__ == "__main__":
    main()
