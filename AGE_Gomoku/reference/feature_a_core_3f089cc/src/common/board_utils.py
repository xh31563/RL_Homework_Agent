"""Board coordinate helpers and fast undoable Freestyle Gomoku board.

Provides coordinate conversions (`label`, `xy`), ASCII board rendering with
last-move highlighting (`board_text`), and `FastBoard` supporting O(1)
`play_stone`/`undo_move`, exact 5-or-more freestyle win detection, and seamless
conversion from `Option2/ChessBoard`.
"""
from __future__ import annotations

import re
from typing import Iterable, List, Optional, Sequence, Set, Tuple

__author__ = "Member A (Core Engine & Tools)"

_MOVE_RE = re.compile(r"^[A-O](?:[1-9]|1[0-5])$")
_DIRECTIONS: Tuple[Tuple[int, int], ...] = ((1, 0), (0, 1), (1, 1), (1, -1))


def label(pt: Tuple[int, int]) -> str:
    """Convert 0-indexed (x, y) coordinate to board label like 'H8'.

    坐标转换：(x, y) -> 'A1'..'O15'（x 为列 A-O，y 为行 1-15）。
    """
    x, y = pt
    if not (0 <= x < 26 and y >= 0):
        raise ValueError(f"Coordinate out of range: {pt!r}")
    return f"{chr(ord('A') + x)}{y + 1}"


def xy(move: str) -> Tuple[int, int]:
    """Convert board label like 'H8' to 0-indexed (x, y) coordinate.

    将棋盘坐标字符串（如 'H8'）解析为 0 起始的 (x, y) 元组。
    """
    if not isinstance(move, str):
        raise ValueError(f"Move must be a string in A1..O15, got {move!r}")
    cleaned = move.strip().upper()
    if not _MOVE_RE.fullmatch(cleaned):
        raise ValueError(f"Invalid Gomoku coordinate {move!r}; expected A1..O15")
    return ord(cleaned[0]) - ord("A"), int(cleaned[1:]) - 1


def candidates(board: object, radius: int = 1) -> List[str]:
    """Return sorted legal candidate labels around existing stones (center if empty).

    返回已有棋子邻域（默认 radius=1）内的合法空位坐标列表；空盘返回中心点（如 ['H8']）。
    兼容 FastBoard 与 Option2/ChessBoard。
    """
    moves = getattr(board, "moves", [])
    size = int(getattr(board, "size", 15))
    if not moves:
        center = size // 2
        return [label((center, center))]
    if isinstance(board, FastBoard):
        return sorted(label(p) for p in board.adjacent_vacancies(radius=radius))
    if radius == 1 and hasattr(board, "adjacent_vacancies"):
        return sorted(label(p) for p in board.adjacent_vacancies())
    fb = FastBoard.from_chessboard(board)
    return sorted(label(p) for p in fb.adjacent_vacancies(radius=radius))


def board_text(board: object, highlight_last: bool = True) -> str:
    """Render a 15x15 Gomoku board (FastBoard or ChessBoard) to aligned ASCII.

    渲染棋盘为对齐的 ASCII 文本；当 highlight_last=True 时用 [X]/[O] 高亮最后一手。
    """
    size: int = getattr(board, "size")
    grid: Sequence[Sequence[int]] = getattr(board, "board")
    moves: Sequence[Tuple[int, int]] = getattr(board, "moves", [])
    last_pt: Optional[Tuple[int, int]] = tuple(moves[-1]) if moves else None

    if not highlight_last:
        symbols = {1: "X", -1: "O", 0: "."}
        columns = " ".join(chr(ord("A") + x) for x in range(size))
        rows = ["   " + columns]
        for y in range(size):
            row_cells = " ".join(symbols[grid[x][y]] for x in range(size))
            rows.append(f"{y + 1:2d} {row_cells}")
        return "\n".join(rows)

    header = "   " + "".join(f" {chr(ord('A') + x)} " for x in range(size))
    rows = [header]
    for y in range(size):
        cells: List[str] = []
        for x in range(size):
            val = grid[x][y]
            if last_pt is not None and (x, y) == last_pt and val != 0:
                cells.append("[X]" if val > 0 else "[O]")
            elif val > 0:
                cells.append(" X ")
            elif val < 0:
                cells.append(" O ")
            else:
                cells.append(" . ")
        rows.append(f"{y + 1:2d} " + "".join(cells))
    return "\n".join(rows)


class FastBoard:
    """High-speed Freestyle Gomoku board with O(1) undo and exact win checks.

    高速无禁手五子棋盘：支持 O(1) 落子/悔棋、精确五连及以上判胜、邻域空位生成，
    并与课程提供的 Option2/ChessBoard 完全兼容。
    """

    def __init__(self, size: int = 15, win_len: int = 5) -> None:
        if size <= 0 or size > 15:
            raise ValueError(f"Board size must be in 1..15, got {size}")
        if win_len <= 0 or win_len > size:
            raise ValueError(f"win_len must be in 1..{size}, got {win_len}")
        self.size: int = size
        self.win_len: int = win_len
        self.board: List[List[int]] = [[0] * size for _ in range(size)]
        self.moves: List[Tuple[int, int]] = []
        self.now_playing: int = 1  # 1 = Black (X), -1 = White (O)
        self.winner: int = 0
        self._winner_history: List[int] = []

    def is_legal(self, pt: Tuple[int, int]) -> bool:
        """Check whether (x, y) is inside bounds and currently empty."""
        x, y = pt
        return 0 <= x < self.size and 0 <= y < self.size and self.board[x][y] == 0

    def _check_win_at(self, x: int, y: int, color: int) -> bool:
        """Check if stone `color` at (x, y) forms `win_len` or more in a row.

        检查 (x, y) 处的棋子是否在任意方向形成五连或长连（无禁手规则）。
        """
        size = self.size
        grid = self.board
        win_len = self.win_len
        for dx, dy in _DIRECTIONS:
            count = 1
            nx, ny = x + dx, y + dy
            while 0 <= nx < size and 0 <= ny < size and grid[nx][ny] == color:
                count += 1
                nx += dx
                ny += dy
            nx, ny = x - dx, y - dy
            while 0 <= nx < size and 0 <= ny < size and grid[nx][ny] == color:
                count += 1
                nx -= dx
                ny -= dy
            if count >= win_len:
                return True
        return False

    def play_stone(self, pt: Tuple[int, int]) -> None:
        """Place the current player's stone at (x, y) and update winner state.

        在 (x, y) 落子并即时更新胜负与行棋方；若落点非法则抛出 ValueError。
        """
        if not self.is_legal(pt):
            raise ValueError(f"Illegal move at {pt!r}")
        x, y = pt
        color = self.now_playing
        self._winner_history.append(self.winner)
        self.board[x][y] = color
        self.moves.append((x, y))
        self.now_playing = -color
        if self.winner == 0 and self._check_win_at(x, y, color):
            self.winner = color

    def undo_move(self) -> Tuple[int, int]:
        """Revert the most recent move in O(1) time.

        撤销最后一手棋，恢复棋盘矩阵、行棋方与胜负状态。
        """
        if not self.moves:
            raise IndexError("Cannot undo_move on an empty board")
        x, y = self.moves.pop()
        self.board[x][y] = 0
        self.now_playing = -self.now_playing
        if self._winner_history:
            self.winner = self._winner_history.pop()
        else:
            self.winner = 0
        return (x, y)

    def is_ended(self) -> bool:
        """Return True if a player has won (5+ in a row) or the board is full."""
        if self.winner != 0:
            return True
        if self.moves:
            lx, ly = self.moves[-1]
            last_color = self.board[lx][ly]
            if last_color != 0 and self._check_win_at(lx, ly, last_color):
                self.winner = last_color
                return True
        return len(self.moves) >= self.size * self.size

    def clone(self) -> "FastBoard":
        """Create an independent copy without using slow `copy.deepcopy`."""
        fb = FastBoard(size=self.size, win_len=self.win_len)
        fb.board = [col[:] for col in self.board]
        fb.moves = list(self.moves)
        fb.now_playing = self.now_playing
        fb.winner = self.winner
        fb._winner_history = list(self._winner_history)
        return fb

    def get_state(self) -> List[List[int]]:
        """Compatibility accessor matching Option2/ChessBoard.get_state()."""
        return self.board

    def empty_cells(self) -> List[Tuple[int, int]]:
        """Return all empty (x, y) cells in row-major order."""
        size = self.size
        grid = self.board
        return [
            (x, y)
            for y in range(size)
            for x in range(size)
            if grid[x][y] == 0
        ]

    def adjacent_vacancies(self, radius: int = 1) -> Set[Tuple[int, int]]:
        """Return all empty cells within Chebyshev distance <= `radius` of stones.

        返回与已有棋子切比雪夫距离不超过 radius 的所有空位集合（空盘返回空集）。
        """
        if not self.moves:
            return set()
        if radius < 1:
            raise ValueError(f"radius must be >= 1, got {radius}")
        size = self.size
        grid = self.board
        vacancies: Set[Tuple[int, int]] = set()
        for mx, my in self.moves:
            x0 = 0 if mx - radius < 0 else mx - radius
            x1 = size - 1 if mx + radius >= size else mx + radius
            y0 = 0 if my - radius < 0 else my - radius
            y1 = size - 1 if my + radius >= size else my + radius
            for x in range(x0, x1 + 1):
                col = grid[x]
                for y in range(y0, y1 + 1):
                    if col[y] == 0:
                        vacancies.add((x, y))
        return vacancies

    def legal_candidates(self, radius: int = 1) -> List[str]:
        """Return sorted candidate move labels (center on empty board)."""
        if not self.moves:
            center = self.size // 2
            return [label((center, center))]
        return sorted(label(p) for p in self.adjacent_vacancies(radius=radius))

    def to_ascii(self, highlight_last: bool = True) -> str:
        """Render the board to ASCII text."""
        return board_text(self, highlight_last=highlight_last)

    @classmethod
    def from_chessboard(cls, cb: object) -> "FastBoard":
        """Convert an Option2/ChessBoard (or FastBoard) into a fresh FastBoard.

        将课程提供的 Option2/ChessBoard 或已有 FastBoard 转换为独立的 FastBoard 副本。
        """
        if isinstance(cb, cls):
            return cb.clone()
        size = int(getattr(cb, "size", 15))
        win_len = int(getattr(cb, "win_len", 5))
        fb = cls(size=size, win_len=win_len)
        raw_grid = getattr(cb, "board")
        fb.board = [list(col) for col in raw_grid]
        fb.moves = [tuple(m) for m in getattr(cb, "moves", [])]
        fb.now_playing = int(getattr(cb, "now_playing", 1 if len(fb.moves) % 2 == 0 else -1))
        fb.winner = int(getattr(cb, "winner", 0))
        fb._winner_history = [0] * len(fb.moves)
        # Ensure winner is accurately populated if the last move won
        if fb.winner == 0 and fb.moves:
            lx, ly = fb.moves[-1]
            last_color = fb.board[lx][ly]
            if last_color != 0 and fb._check_win_at(lx, ly, last_color):
                fb.winner = last_color
        return fb

    @classmethod
    def from_move_labels(
        cls,
        moves: Iterable[str],
        size: int = 15,
        win_len: int = 5,
    ) -> "FastBoard":
        """Construct a FastBoard by replaying a sequence of move labels like ['H8', 'I8'].

        按给定着法序列（如 ['H8', 'I8', 'H9']）重演生成 FastBoard。
        """
        fb = cls(size=size, win_len=win_len)
        for m in moves:
            fb.play_stone(xy(m))
        return fb
