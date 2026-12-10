"""Build the Skill benchmark from verified Gomoku Party Freestyle game records."""
from __future__ import annotations

import gzip
import hashlib
import json
import re
from pathlib import Path

from benchmarks.puzzles.puzzle_runner import board_candidates, replay_board
from src.core.forcing import BOARD, forcing_lines, label, line_gaps, point

ROOT = Path(__file__).resolve().parent
SOURCE = "https://gomokuparty.com"
ARCHIVES = {
    "2026-09-ff1b4e5256799065": "ff1b4e52567990651530fbe43aabf092b7149cf8da34b2e078a2042bbb44e61d",
    "2026-10-25580455a306a6d7": "25580455a306a6d77e185bf3392a0a8c67b3a4027fc010a0cc789017b2a8dd5e",
    "2026-11-cb0ebc1b662df463": "cb0ebc1b662df463652bf499fe63a284cc434afa2c4fad1b27b9af457d82aca3",
}
MOVE_NODE = re.compile(r";([BW])\[([a-o])([a-o])\]")


def archives():
    for key, expected_hash in ARCHIVES.items():
        name = f"gomokuparty-games-{key}.sgf.gz"
        raw = (ROOT / "sources" / name).read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected_hash:
            raise ValueError(f"Source archive checksum mismatch: {name}")
        for index, record in enumerate(gzip.decompress(raw).decode("utf-8").splitlines(), 1):
            if "XR[FREESTYLE]" not in record or "XGP[gomoku-party-sgf-2]" not in record:
                continue
            if not all(tag in record for tag in ("SZ[15]", "CP[CC0-1.0]", "XER[FIVE_IN_ROW]")):
                continue
            game_id = re.search(r"GN\[([0-9a-f-]+)\]", record).group(1)
            moves = MOVE_NODE.findall(record)
            declared_count = int(re.search(r"XMC\[(\d+)\]", record).group(1))
            if len(moves) != declared_count or any(color != "BW"[i % 2] for i, (color, _, _) in enumerate(moves)):
                raise ValueError(f"Invalid move sequence in source game {game_id}")
            yield moves, {
                "archive": name,
                "archive_sha256": expected_hash,
                "archive_url": f"{SOURCE}/api/v1/database/archives/{name}",
                "record_line": index,
                "game_id": game_id,
            }


def canonical_position(moves):
    coordinates = [(ord(x) - ord("a"), ord(y) - ord("a"), i % 2) for i, (_, x, y) in enumerate(moves)]
    variants = []
    for swap in (False, True):
        for reflect_x in (False, True):
            for reflect_y in (False, True):
                transformed = []
                for x, y, color in coordinates:
                    if swap:
                        x, y = y, x
                    transformed.append((14 - x if reflect_x else x, 14 - y if reflect_y else y, color))
                variants.append(tuple(sorted(transformed)))
    return min(variants)


def source_positions():
    for moves, source in archives():
        stones = [0, 0]
        labels = [f"{x.upper()}{ord(y) - ord('a') + 1}" for _, x, y in moves]
        try:
            final_board = replay_board(labels[:-1])
        except ValueError:
            # Historical archive rules can differ from this engine's terminal check.
            continue
        final_board.play_stone((ord(labels[-1][0]) - ord("A"), int(labels[-1][1:]) - 1))
        if not final_board.is_ended() or not final_board.winner:
            continue
        # Only sample before moves that were actually played in the source game.
        for ply, move_label in enumerate(labels):
            color = ply % 2
            move = point(move_label)
            own, opponent = stones[color], stones[1 - color]
            empty = BOARD ^ (own | opponent)
            if not empty & move:
                raise ValueError(f"Repeated point in source game {source['game_id']}")
            if line_gaps(own, empty, 1) & move:
                if ply != len(labels) - 1:
                    raise ValueError(f"Move after terminal position in {source['game_id']}")
                break
            stones[color] |= move
            if ply < max(8, len(labels) - 22):
                continue
            if line_gaps(own, empty, 1) or line_gaps(opponent, empty, 1):
                continue
            yield moves, labels, source, ply, own, opponent, move


def candidate_positions():
    for moves, labels, source, ply, own, opponent, move in source_positions():
        color = ply % 2
        move_label = labels[ply]
        lines = forcing_lines(own, opponent, 3)
        if move not in lines:
            continue
        shortest = min(map(len, lines.values()))
        if len(lines[move]) != shortest:
            continue
        best = sorted(label(m) for m, line in lines.items() if len(line) == shortest)
        prefix = labels[:ply]
        legal = set(board_candidates(replay_board(prefix)))
        if not set(best) <= legal:
            continue
        yield {
            "difficulty": {3: "easy", 5: "medium", 7: "hard"}[shortest],
            "category": "forcing_four",
            "description": "在当前自由规则实战局面，为执子方选择能尽快走通连续四威胁的第一手。",
            "moves": prefix,
            "side_to_move": 1 if color == 0 else -1,
            "best_moves": best,
            "acceptable_moves": sorted(label(m) for m, line in lines.items() if len(line) > shortest and label(m) in legal),
            "explanation": f"枚举连续四威胁，最短证明为 {shortest} 手（双方合计）。",
            "proof_plies": shortest,
            "proofs": {label(m): [label(square) for square in line] for m, line in sorted(lines.items()) if label(m) in legal},
            "source": {**source, "played_ply": ply + 1, "played_move": move_label},
        }, canonical_position(moves[:ply])


def build():
    candidates = list(candidate_positions())
    selected = []
    seen_games, seen_positions = set(), set()
    # Reserve the hardest cases first. Hash order makes selection independent
    # of archive chronology and reproducible.
    candidates.sort(key=lambda item: hashlib.sha256(
        f"{item[0]['source']['game_id']}:{item[0]['source']['played_ply']}".encode("ascii")
    ).hexdigest())
    for difficulty in ("hard", "medium", "easy"):
        for side in (1, -1):
            count = 0
            for case, position in candidates:
                game_id = case["source"]["game_id"]
                if case["difficulty"] != difficulty or case["side_to_move"] != side:
                    continue
                if game_id in seen_games or position in seen_positions:
                    continue
                seen_games.add(game_id)
                seen_positions.add(position)
                count += 1
                case["split"] = "dev" if count <= 2 else "holdout"
                case["puzzle_id"] = f"gp_{difficulty}_{'b' if side == 1 else 'w'}{count:02d}"
                selected.append(case)
                if count == 7:
                    break
            if count < 7:
                raise ValueError(f"Only {count} distinct positions for {difficulty}, side {side}")
    selected.sort(key=lambda x: (x["proof_plies"], x["puzzle_id"]))
    return {
        "version": "2.0",
        "benchmark_id": "gomoku-party-freestyle-v2",
        "source_url": f"{SOURCE}/database/",
        "source_license": "CC0-1.0",
        "puzzles": selected,
    }


if __name__ == "__main__":
    suite = build()
    target = ROOT / "puzzles_v2.json"
    target.write_text(json.dumps(suite, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Saved {len(suite['puzzles'])} verified source positions to {target}")
