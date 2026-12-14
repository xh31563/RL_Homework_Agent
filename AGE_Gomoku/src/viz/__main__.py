"""Export an existing JSON or JSONL game as an offline interactive replay."""
import argparse
import json
from pathlib import Path

from src.common.schemas import GameRecord
from src.viz.game_jsonl import read_game_jsonl, write_game_jsonl
from src.viz.html_replay import export_game_html

__author__ = "Member D (Arena, RSI Evolution & Visualization)"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("game", type=Path, help="GameRecord JSON or single-game JSONL")
    parser.add_argument("output", type=Path, help="Standalone HTML output")
    parser.add_argument("--save-jsonl", type=Path, help="Also save the per-turn JSONL")
    args = parser.parse_args()
    if args.game.suffix.lower() == ".jsonl":
        record = read_game_jsonl(args.game)
    else:
        record = GameRecord.from_dict(json.loads(args.game.read_text(encoding="utf-8")))
    if args.save_jsonl is not None:
        write_game_jsonl(record, args.save_jsonl)
    export_game_html(record, args.output)


if __name__ == "__main__":
    main()
