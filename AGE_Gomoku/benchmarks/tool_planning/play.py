"""Play a complete game, log every board and the model/tool decision boundary.

Default: deterministic mock model versus a tactical program, a wiring test ONLY.
Use --live with GOMOKU_BASE_URL / GOMOKU_MODEL / GOMOKU_API_KEY for a real LLM.
Author: tool-planning iteration, 2026-12-12 (AI-assisted implementation).
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

from src.common.board_utils import FastBoard, board_text, xy, candidates as course_options
from src.core.engine import GomokuHarnessEngine
from src.core.llm_client import LLMClient
from src.core.tools import _top_tactical_moves, scan_threats
from src.tools.analysis import history_of
from src.tools.runtime import add_backend_arguments, make_analyzer


class RecordingClient(LLMClient):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.requests = []

    def chat_json(self, **kwargs):
        response, usage = super().chat_json(**kwargs)
        self.requests.append({"request": kwargs, "response": response, "usage": usage})
        return response, usage


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--agent-side", choices=("black", "white"), default="black")
    parser.add_argument("--output", type=Path, required=True, help="new directory; never overwrite")
    add_backend_arguments(parser)
    args = parser.parse_args()
    analyzer = make_analyzer(args)
    client = RecordingClient(mock_mode=not args.live)
    if args.live and (not client.base_url or not client.model):
        parser.error("--live requires GOMOKU_BASE_URL and GOMOKU_MODEL")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    mode = "live_llm" if args.live else "mock_wiring_only_not_a_strength_result"
    settings = {k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()}
    source_root = Path(__file__).resolve().parents[2]
    source_hashes = {
        str(path.relative_to(source_root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for folder in (source_root / "src", Path(__file__).parent)
        for path in sorted(folder.rglob("*.py"))
    }
    protocol = {"mode": mode, "created_utc": datetime.now(timezone.utc).isoformat(),
                "settings": settings, "model": client.model if args.live else "mock",
                "memory": False, "skills": False, "fast_path": False, "safety_gate": False,
                "opponent": "deterministic_one_ply_tactical_program_not_independent_judge",
                "engine_provenance": getattr(analyzer, "runtime_provenance", {}),
                "source_sha256": source_hashes,
                "input": {"opening": [], "rules": "freestyle_15x15_five_or_more"}}
    (output / "protocol.json").write_text(json.dumps(protocol, indent=2) + "\n")
    engine = GomokuHarnessEngine(client, enable_memory=False, enable_skills=False,
                                enable_fast_path=False, enable_safety_gate=False,
                                enable_forcing_proof=False, candidate_analyzer=analyzer)
    board = FastBoard()
    agent_side = 1 if args.agent_side == "black" else -1
    turns = []
    (output / "status.json").write_text(json.dumps({"stage": "running", "plies": 0}))
    try:
        with (output / "boards.txt").open("x") as log, (output / "turns.jsonl").open("x") as records:
            log.write(f"MODE: {mode}\n\n{board_text(board)}\n")
            while not board.is_ended():
                side = board.now_playing
                if side == agent_side:
                    request_start = len(client.requests)
                    options = course_options(board, radius=1)
                    move, turn_trace = engine.choose_move(board, options)
                    if move not in options:
                        raise RuntimeError("Agent returned a move outside the course options")
                    trace = turn_trace.to_dict()
                    turn = {"actor": "agent", "trace": trace,
                            "model_requests": client.requests[request_start:]}
                else:
                    ranked = _top_tactical_moves(board, scan_threats(board), limit=225)
                    options = course_options(board, radius=1)
                    move = next((m for m in ranked if m in options), options[0])
                    turn = {"actor": "tactical_program"}
                board.play_stone(xy(move))
                turn.update({"ply": len(board.moves), "side": side, "move": move})
                turns.append(turn)
                records.write(json.dumps(turn, ensure_ascii=False) + "\n")
                records.flush()
                log.write(f"\nPLY {len(board.moves)} | side {side} | {move}\n")
                if turn["actor"] == "agent":
                    log.write(json.dumps({"proposed": trace["model_proposed_moves"],
                                          "model_selected": trace["model_selected_move"],
                                          "final": trace["final_move"],
                                          "rationale": trace["rationale"],
                                          "budget": trace["simulation_budget"]},
                                         ensure_ascii=False) + "\n")
                log.write(board_text(board) + "\n")
                log.flush()
                progress = {"stage": "running", "plies": len(board.moves),
                            "agent_turns": len(engine.trace_history),
                            "latest_move": move, "model_mode": mode}
                (output / "status.json").write_text(json.dumps(progress) + "\n")
                print(json.dumps(progress), flush=True)
            log.write(f"\nTERMINAL winner={board.winner} total_moves={len(board.moves)}\n")
        summary = {"stage": "complete", "mode": mode, "winner": board.winner,
                   "total_moves": len(board.moves), "moves": history_of(board),
                   "agent_turns": len(engine.trace_history), "model_decisions": len(client.requests),
                   "independent_games": 1, "game_retries": 0,
                   "provider_stats": client.get_usage_stats(),
                   "changed_from_first_proposal": [t["ply"] for t in turns if t["actor"] == "agent"
                       and t["trace"]["model_proposed_moves"]
                       and t["move"] != t["trace"]["model_proposed_moves"][0]]}
        (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
        (output / "status.json").write_text(json.dumps(summary) + "\n")
        print(json.dumps(summary), flush=True)
    except Exception as exc:
        (output / "failed_tool_records.json").write_text(
            json.dumps(analyzer.last_records, ensure_ascii=False, indent=2) + "\n")
        (output / "failed_model_requests.json").write_text(
            json.dumps(client.requests, ensure_ascii=False, indent=2) + "\n")
        (output / "status.json").write_text(json.dumps({"stage": "failed", "plies": len(board.moves),
                                                       "error_type": type(exc).__name__}) + "\n")
        raise


if __name__ == "__main__":
    main()
