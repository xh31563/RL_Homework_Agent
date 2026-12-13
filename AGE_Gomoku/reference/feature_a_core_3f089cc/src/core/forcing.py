"""Bounded winning proofs for 15x15 freestyle Gomoku."""
from functools import lru_cache
from itertools import combinations

BOARD = sum(1 << (16 * y + x) for y in range(15) for x in range(15))
STEPS = (1, 15, 16, 17)
GAPS = {n: tuple(combinations(range(5), n)) for n in (1, 2)}


def point(label):
    return 1 << (16 * (int(label[1:]) - 1) + ord(label[0]) - ord("A"))


def label(bit):
    y, x = divmod(bit.bit_length() - 1, 16)
    return f"{chr(ord('A') + x)}{y + 1}"


def points(mask):
    while mask:
        bit = mask & -mask
        yield bit
        mask ^= bit


@lru_cache(maxsize=65536)
def line_gaps(stones, empty, gap_count):
    """Return all empty intersections on an unblocked five with the specified gaps."""
    result = 0
    for step in STEPS:
        allies = [stones >> (i * step) for i in range(5)]
        holes = [empty >> (i * step) for i in range(5)]
        for gaps in GAPS[gap_count]:
            origins = BOARD
            for i in range(5):
                origins &= holes[i] if i in gaps else allies[i]
                if not origins:
                    break
            for i in gaps:
                result |= origins << (i * step)
    return result


@lru_cache(maxsize=65536)
def forcing_lines(attacker, defender, preparations):
    """Map each first move to a shortest win using successive one-move threats.

    Each nonterminal attacker move must create at least one immediate win. A
    defender with a win ends the proof; otherwise, blocking the only win point
    is forced. Two win points cover all one-stone replies.
    """
    empty = BOARD ^ (attacker | defender)
    wins = line_gaps(attacker, empty, 1)
    if wins:
        return {move: (move,) for move in points(wins)}
    if preparations <= 0:
        return {}
    defender_wins = line_gaps(defender, empty, 1)
    if defender_wins & (defender_wins - 1):
        return {}
    candidates = line_gaps(attacker, empty, 2)
    if defender_wins:
        candidates &= defender_wins
    results = {}
    for move in points(candidates):
        after = attacker | move
        replies = line_gaps(after, empty ^ move, 1)
        if not replies:
            continue
        reply = replies & -replies
        if replies != reply:
            victory = (replies ^ reply) & -(replies ^ reply)
            results[move] = (move, reply, victory)
            continue
        continuation = forcing_lines(after, defender | reply, preparations - 1)
        if continuation:
            results[move] = (move, reply) + min(continuation.values(), key=lambda line: (len(line), line))
    return results


def prove_forcing_moves(moves, candidates, preparations=3):
    """Prove each legal candidate from the move history, without benchmark data."""
    black = sum(point(move) for move in moves[::2])
    white = sum(point(move) for move in moves[1::2])
    own, opponent = (black, white) if len(moves) % 2 == 0 else (white, black)
    allowed = {point(move) for move in candidates}
    lines = forcing_lines(own, opponent, preparations)
    return {label(move): [label(step) for step in line] for move, line in lines.items() if move in allowed}
