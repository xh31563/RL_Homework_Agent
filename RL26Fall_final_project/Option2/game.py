"""15×15 无禁手五子棋。坐标 A1 在左上，黑 X 先行，白 O 后行。"""
import random
import re

from ChessBoard import ChessBoard


def label(xy):
    x, y = xy
    return chr(ord("A") + x) + str(y + 1)


def xy(move):
    if not isinstance(move, str) or not re.fullmatch(r"[A-O](?:[1-9]|1[0-5])", move):
        raise ValueError(f"坐标应为 A1 至 O15，收到 {move!r}")
    return ord(move[0]) - ord("A"), int(move[1:]) - 1


def empty_cells(board):
    return [(x, y) for y in range(board.size) for x in range(board.size)
            if board.board[x][y] == 0]


def candidates(board):
    if not board.moves:
        center = board.size // 2
        return [label((center, center))]
    return sorted(label(p) for p in board.adjacent_vacancies())


def board_text(board):
    symbols = {1: "X", -1: "O", 0: "."}
    columns = " ".join(chr(ord("A") + x) for x in range(board.size))
    rows = ["   " + columns]
    for y in range(board.size):
        rows.append(f"{y + 1:2d} " + " ".join(symbols[board.board[x][y]] for x in range(board.size)))
    return "\n".join(rows)


def play_game(choose_move, seed=26):
    """黑方由传入的函数决策，白方使用固定种子，从邻近空位随机落子。"""
    board = ChessBoard()
    rng = random.Random(seed)
    while not board.is_ended():
        options = candidates(board)
        if board.now_playing == 1:
            move = choose_move(board, options)
            color = "黑"
        else:
            move = rng.choice(options)
            color = "白"
        if move not in options or not board.is_legal(xy(move)):
            raise ValueError(f"第 {len(board.moves) + 1} 手收到非法走法 {move!r}")
        board.play_stone(xy(move))
        print(f"第 {len(board.moves)} 手　{color} {move}\n{board_text(board)}\n", flush=True)
    print("终局　" + {1: "黑胜", -1: "白胜", 0: "和棋"}[board.winner])
    return board
