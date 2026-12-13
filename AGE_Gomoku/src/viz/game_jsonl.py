"""One game per JSONL file, with a metadata header and one trace per ply."""
from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Union

from src.common.schemas import GameRecord

__author__ = "Member D (Arena, RSI Evolution & Visualization)"


def _moves_from_traces(traces):
    moves = []
    for ply, trace in enumerate(traces, 1):
        if not isinstance(trace, dict):
            raise ValueError(f"Expected a trace object at ply {ply}.")
        move = trace.get("final_move")
        side = "X" if ply % 2 else "O"
        if (trace.get("turn"), trace.get("side")) != (ply, side):
            raise ValueError(f"Unexpected turn number or side at ply {ply}.")
        if not isinstance(move, str) or not re.fullmatch(r"[A-O](?:[1-9]|1[0-5])", move):
            raise ValueError(f"Invalid move at ply {ply}.")
        moves.append(move)
    if len(set(moves)) != len(moves):
        raise ValueError("The JSONL game contains a repeated move.")
    return moves


def write_game_jsonl(record: GameRecord, path: Union[str, Path]) -> str:
    """Write the header and all turn traces without duplicating the move list."""
    value = record.to_dict()
    traces = value.pop("turns")
    moves = value.pop("moves")
    if len(moves) != record.total_moves or _moves_from_traces(traces) != moves:
        raise ValueError("Game metadata and turn traces disagree.")
    output = Path(path).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    header = {"format": "age-gomoku-game-v1", **value}
    with output.open("w", encoding="utf-8") as stream:
        for row in (header, *traces):
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    return str(output)


def read_game_jsonl(path: Union[str, Path]) -> GameRecord:
    """Read a versioned JSONL game and verify trace order and coordinates."""
    with Path(path).open(encoding="utf-8") as stream:
        rows = [json.loads(line) for line in stream if line.strip()]
    if not rows or not isinstance(rows[0], dict) or rows[0].get("format") != "age-gomoku-game-v1":
        raise ValueError("Expected an age-gomoku-game-v1 JSONL header.")
    header, *traces = rows
    if not isinstance(header.get("game_id"), str) or header.get("winner") not in (-1, 0, 1):
        raise ValueError("The JSONL game ID or winner is missing or invalid.")
    if header.get("total_moves") != len(traces):
        raise ValueError("Game header total_moves differs from the trace count.")
    return GameRecord.from_dict(dict(header, moves=_moves_from_traces(traces), turns=traces))
