"""Comprehensive offline unit tests for Member A's Core Engine, Perception, and Tools.

Zero external network calls — exercises FastBoard, LLMClient (mock + mocked HTTP retry),
4-direction threat scanning (including diagonal jump-4, jump-3, forks), counterfactual
simulation, safety gate, BoardContext perception, and full mock-mode GomokuHarnessEngine games.
"""
from __future__ import annotations

import concurrent.futures
import io
import json
import random
import sys
import unittest
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError

# Ensure AGE_Gomoku root and Option2 are importable regardless of cwd
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

_OPTION2_DIR = _PROJECT_ROOT.parent / "RL26Fall_final_project" / "Option2"
if _OPTION2_DIR.exists() and str(_OPTION2_DIR) not in sys.path:
    sys.path.insert(0, str(_OPTION2_DIR))

from src.common.board_utils import FastBoard, board_text, candidates, label, xy
from src.common.schemas import MemoryHint, SkillInjection, TurnTrace
from src.core.engine import GomokuHarnessEngine
from src.core.llm_client import LLMClient, extract_json_object
from src.core.perception import build_board_context
from src.core.tools import (
    evaluate_board_score,
    safety_gate_check,
    scan_threats,
    simulate_candidates,
)

__author__ = "Member A (Core Engine & Tools)"


class _DummySkillRouter:
    """Minimal duck-typed skill router matching Member B's `route(ctx) -> SkillInjection`."""

    def route(self, ctx):
        return SkillInjection(
            selected_ids=["skill_defense_01"],
            prompt_text="Always verify diagonal jump-fours before extending attacks.",
            routing_reason=f"phase={ctx.threats.phase}",
        )


class _DummyMemoryStore:
    """Minimal duck-typed memory store matching Member C's `retrieve(ctx) -> MemoryHint`."""

    def retrieve(self, ctx):
        return MemoryHint(
            matched_case_ids=["case_001"],
            mapped_warnings=["Avoid ignoring diagonal open-3 at center."],
            prompt_text="Past blunder warning: block opponent's diagonal open-3 immediately.",
        )


class TestBoardUtils(unittest.TestCase):
    """Tests for coordinate conversions, ASCII rendering, and FastBoard."""

    def test_label_and_xy_roundtrip(self) -> None:
        self.assertEqual(label((0, 0)), "A1")
        self.assertEqual(label((7, 7)), "H8")
        self.assertEqual(label((14, 14)), "O15")
        self.assertEqual(xy("A1"), (0, 0))
        self.assertEqual(xy("h8"), (7, 7))
        self.assertEqual(xy(" O15 "), (14, 14))
        for bad in ("P1", "A0", "A16", "", "H88", 123):
            with self.assertRaises(ValueError):
                xy(bad)  # type: ignore[arg-type]

    def test_fastboard_play_undo_and_clone(self) -> None:
        fb = FastBoard()
        fb.play_stone(xy("H8"))
        fb.play_stone(xy("I8"))
        self.assertEqual(len(fb.moves), 2)
        self.assertEqual(fb.board[7][7], 1)
        self.assertEqual(fb.board[8][7], -1)
        self.assertEqual(fb.now_playing, 1)

        cloned = fb.clone()
        cloned.play_stone(xy("H9"))
        self.assertEqual(len(fb.moves), 2)
        self.assertEqual(len(cloned.moves), 3)

        popped = fb.undo_move()
        self.assertEqual(popped, xy("I8"))
        self.assertEqual(fb.board[8][7], 0)
        self.assertEqual(fb.now_playing, -1)
        self.assertEqual(fb.winner, 0)

        with self.assertRaises(ValueError):
            fb.play_stone(xy("H8"))  # already occupied

    def test_freestyle_win_all_directions_and_overline(self) -> None:
        # 6-in-a-row overline (bridging XXX . XX -> XXXXXX) must win in Freestyle Gomoku
        # Place White filler stones scattered so White does not form a line
        fb = FastBoard.from_move_labels(
            ["E8", "A1", "F8", "C1", "G8", "E1", "I8", "G1", "J8", "I1"]
        )
        self.assertFalse(fb.is_ended())
        fb.play_stone(xy("H8"))  # creates 6 in a row E8..J8
        self.assertTrue(fb.is_ended())
        self.assertEqual(fb.winner, 1)

        # Undoing winning move restores winner to 0
        fb.undo_move()
        self.assertFalse(fb.is_ended())
        self.assertEqual(fb.winner, 0)

        # Anti-diagonal (/) win
        fb_diag = FastBoard.from_move_labels(
            ["E10", "A1", "F9", "C1", "G8", "E1", "H7", "G1", "I6"]
        )
        self.assertTrue(fb_diag.is_ended())
        self.assertEqual(fb_diag.winner, 1)

    def test_board_text_highlight_and_chessboard_interop(self) -> None:
        fb = FastBoard.from_move_labels(["H8", "I8"])
        txt_hi = board_text(fb, highlight_last=True)
        self.assertIn("[O]", txt_hi)
        self.assertIn(" X ", txt_hi)
        txt_plain = board_text(fb, highlight_last=False)
        self.assertNotIn("[O]", txt_plain)
        self.assertIn("X O", txt_plain)

        # Option2 ChessBoard interop
        if _OPTION2_DIR.exists():
            from ChessBoard import ChessBoard

            cb = ChessBoard()
            cb.play_stone(xy("H8"))
            cb.play_stone(xy("I9"))
            converted = FastBoard.from_chessboard(cb)
            self.assertEqual(converted.moves, [(7, 7), (8, 8)])
            self.assertEqual(converted.now_playing, 1)
            self.assertEqual(candidates(cb, radius=1), candidates(converted, radius=1))


class TestLLMClient(unittest.TestCase):
    """Tests for JSON extraction, mock mode, usage tracking, and HTTP retries."""

    def test_extract_json_object_variants(self) -> None:
        self.assertEqual(extract_json_object('{"move": "H8"}'), {"move": "H8"})
        fenced = 'Here is my choice:\n```json\n{"final_move": "G7", "rationale": "block"}\n```'
        self.assertEqual(extract_json_object(fenced)["final_move"], "G7")
        noisy = 'Thinking about {not json} -> actual answer: {"move": "I9", "note": "a{b}c"} done.'
        self.assertEqual(extract_json_object(noisy)["move"], "I9")
        with self.assertRaises(ValueError):
            extract_json_object("no json at all")

    def test_mock_mode_and_thread_safe_usage(self) -> None:
        client = LLMClient(model="test-play", reflect_model="test-reflect", mock_mode=True)
        schema = {
            "type": "object",
            "properties": {
                "candidates": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["H8", "I8", "H9"]},
                    "minItems": 2,
                    "maxItems": 3,
                },
                "analysis": {"type": "string"},
            },
            "required": ["candidates", "analysis"],
        }

        def _worker(i: int):
            return client.chat_json(
                "Static system prompt",
                f"Turn {i} board",
                schema=schema,
                use_reflect_model=(i % 2 == 1),
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(_worker, range(10)))

        self.assertEqual(len(results), 10)
        for data, usage in results:
            self.assertEqual(data["candidates"], ["H8", "I8", "H9"])
            self.assertGreater(usage["total_tokens"], 0)

        stats = client.get_usage_stats()
        self.assertEqual(stats["calls"], 10)
        self.assertIn("test-play", stats["by_model"])
        self.assertIn("test-reflect", stats["by_model"])

    def test_retry_on_http_429_and_json_fallback(self) -> None:
        client = LLMClient(
            base_url="http://localhost:9999/v1",
            api_key="sk-test",
            model="dummy",
            max_retries=3,
            retry_backoff_base=0.0,
            mock_mode=False,
        )

        # First call returns HTTP 429; second returns markdown-fenced JSON
        ok_payload = json.dumps(
            {
                "choices": [{"message": {"content": '```json\n{"final_move": "H8"}\n```'}}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 12},
            }
        ).encode("utf-8")

        class _FakeResp:
            def read(self) -> bytes:
                return ok_payload

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        call_count = {"n": 0}

        def _fake_urlopen(req, timeout=90):
            call_count["n"] += 1
            if call_count["n"] == 1:
                raise HTTPError(req.full_url, 429, "Too Many Requests", {}, io.BytesIO(b""))
            return _FakeResp()

        with mock.patch("src.core.llm_client.urlopen", side_effect=_fake_urlopen):
            parsed, usage = client.chat_json("sys", "usr")

        self.assertEqual(parsed["final_move"], "H8")
        self.assertEqual(usage["prompt_tokens"], 50)
        self.assertEqual(usage["completion_tokens"], 12)
        self.assertEqual(client.get_usage_stats()["retries"], 1)


class TestThreatScannerAndTools(unittest.TestCase):
    """Tests for 4-direction threat detection, simulation, and safety gate."""

    def test_diagonal_jump_four_and_win_detection(self) -> None:
        # Black has diagonal (\) jump-4: E5, F6, G7, [gap H8], I9
        # Scatter White filler stones so White has no winning threat of its own
        fb = FastBoard.from_move_labels(
            ["E5", "A1", "F6", "C1", "G7", "E1", "I9", "G1"]
        )
        # Now Black to move: H8 completes 5-in-a-row!
        t_black = scan_threats(fb, side=1)
        self.assertIn("H8", t_black.my_win_moves)
        self.assertEqual(t_black.phase, "attack")

        # From White's perspective (after Black plays elsewhere, e.g., B1):
        fb.play_stone(xy("B1"))  # Black plays away
        t_white = scan_threats(fb, side=-1)
        self.assertIn("H8", t_white.opp_win_moves)
        self.assertEqual(t_white.phase, "urgent_defense")

        # Also verify XX.XX split jump-4 on anti-diagonal (/)
        fb_split = FastBoard.from_move_labels(
            ["E10", "A1", "F9", "C1", "H7", "E1", "I6", "G1"]
        )
        t_split = scan_threats(fb_split, side=1)
        self.assertIn("G8", t_split.my_win_moves)

    def test_diagonal_open_three_and_jump_three(self) -> None:
        # Anti-diagonal (/) Jump Open Three for Black: F10, G9, [gap H8], I7
        # So H8 creates Open Four (.XXXX.)!
        fb = FastBoard.from_move_labels(["F10", "A1", "G9", "A2", "I7", "A3"])
        t = scan_threats(fb, side=1)
        self.assertIn("H8", t.my_open_fours)
        self.assertIn("E11", t.my_rush_fours)
        self.assertIn("J6", t.my_rush_fours)

        # False open three check: O . X X X . O -> playing either end does NOT make Open Four
        # Row 8: D8=O, E8=., F8=X, G8=X, H8=X, I8=., J8=O
        fb_false = FastBoard.from_move_labels(
            ["F8", "D8", "G8", "J8", "H8", "A1"]
        )
        t_false = scan_threats(fb_false, side=1)
        self.assertNotIn("E8", t_false.my_open_fours)
        self.assertNotIn("I8", t_false.my_open_fours)
        self.assertIn("E8", t_false.my_rush_fours)
        self.assertIn("I8", t_false.my_rush_fours)

    def test_double_three_and_four_three_fork_detection(self) -> None:
        # Black stones: F8, G8 (horizontal pair) and H6, H7 (vertical pair)
        # Playing H8 creates BOTH horizontal open-3 (.F8 G8 H8.) and vertical open-3 (.H6 H7 H8.) -> Fork!
        fb = FastBoard.from_move_labels(["F8", "A1", "G8", "A2", "H6", "A3", "H7", "A4"])
        t = scan_threats(fb, side=1)
        self.assertIn("H8", t.my_open_threes)
        self.assertIn("H8", t.my_fork_points)

        # Add H5 for Black -> now H8 creates vertical Open Four + horizontal Open Three (4-3 fork!)
        fb.play_stone(xy("H5"))
        fb.play_stone(xy("A5"))
        t2 = scan_threats(fb, side=1)
        self.assertIn("H8", t2.my_open_fours)
        self.assertIn("H8", t2.my_fork_points)

    def test_simulate_candidates_objective_evidence_and_no_mutation(self) -> None:
        # White has 4-in-a-row threat along column B (B2, B3, B4, B5) with B1 blocked by X -> B6 wins!
        fb = FastBoard.from_move_labels(
            ["B1", "B2", "H8", "B3", "I8", "B4", "J8", "B5"]
        )
        moves_before = list(fb.moves)
        sim = simulate_candidates(fb, ["B6", "K8"], depth=2)

        # Caller board must NOT be mutated
        self.assertEqual(fb.moves, moves_before)

        # Anti-puppet check: never outputs a dictating key like "recommended_move"
        for ev in sim.values():
            self.assertNotIn("recommended_move", ev)
            self.assertNotIn("best_move", ev)

        # B6 blocks White's 1-ply win; K8 leaves White's immediate win at B6!
        self.assertEqual(sim["B6"]["opp_immediate_wins"], [])
        self.assertIn("B6", sim["K8"]["opp_immediate_wins"])
        self.assertTrue(sim["K8"]["opp_reply_wins"])
        self.assertGreater(sim["B6"]["score_after_opp_reply"], sim["K8"]["score_after_opp_reply"])

        # Depth 3 test: ensure my_best_followup is populated
        sim3 = simulate_candidates(fb, ["B6"], depth=3)
        self.assertTrue(sim3["B6"]["legal"])
        self.assertIsNotNone(sim3["B6"]["my_best_followup"])

    def test_safety_gate_check(self) -> None:
        # 1. Opponent has 1-ply win at B6 (B1=X, B2..B5=O)
        fb = FastBoard.from_move_labels(
            ["B1", "B2", "H8", "B3", "I8", "B4", "J8", "B5"]
        )
        safe_bad, reason_bad = safety_gate_check(fb, "K8")
        self.assertFalse(safe_bad)
        self.assertIn("B6", reason_bad)

        safe_good, _ = safety_gate_check(fb, "B6")
        self.assertTrue(safe_good)

        # Illegal occupied square
        safe_occ, _ = safety_gate_check(fb, "H8")
        self.assertFalse(safe_occ)

        # 2. Opponent has Open Three (.OOO. at F10, G10, H10), Black has no counter-rush-4
        fb_o3 = FastBoard.from_move_labels(
            ["A1", "F10", "A2", "G10", "C1", "H10"]
        )
        # Playing away at M13 leaves opponent open-4 creation at E10/I10 -> Unsafe!
        safe_ignore, reason_ignore = safety_gate_check(fb_o3, "M13")
        self.assertFalse(safe_ignore)
        self.assertIn("open-4", reason_ignore.lower())

        # Blocking at E10 is safe!
        safe_block, _ = safety_gate_check(fb_o3, "E10")
        self.assertTrue(safe_block)

    def test_evaluate_board_score_sign(self) -> None:
        # Black has immediate win at H8
        fb = FastBoard.from_move_labels(
            ["E8", "A1", "F8", "A2", "G8", "A3", "I8", "A4"]
        )
        self.assertGreater(evaluate_board_score(fb, side=1), 10000.0)


class TestPerceptionAndEngine(unittest.TestCase):
    """Tests for BoardContext perception and GomokuHarnessEngine workflows."""

    def test_build_board_context(self) -> None:
        fb = FastBoard.from_move_labels(["H8", "I8", "H9", "I9", "H10", "I10"])
        ctx = build_board_context(fb, radius=2, max_focus=15)
        self.assertEqual(ctx.side, 1)
        self.assertEqual(ctx.last_move, "I10")
        self.assertIn("[O]", ctx.board_ascii)
        self.assertIn("—", ctx.ray_views)
        self.assertIn("\\", ctx.ray_views)
        self.assertIn("/", ctx.ray_views)
        # H7 / H11 create Black open-4 -> must be prioritized at top of focus_candidates
        self.assertTrue(
            "H7" in ctx.focus_candidates[:4] or "H11" in ctx.focus_candidates[:4]
        )
        self.assertTrue(set(ctx.focus_candidates).issubset(set(ctx.candidates)))

    def test_engine_fast_paths_zero_api_calls(self) -> None:
        client = LLMClient(mock_mode=True)
        engine = GomokuHarnessEngine(llm_client=client)

        # 1. Empty board -> H8 with 0 API calls
        fb_empty = FastBoard()
        mv, trace = engine.choose_move(fb_empty)
        self.assertEqual(mv, "H8")
        self.assertEqual(trace.fast_path, "opening_center")
        self.assertEqual(trace.api_calls, 0)

        # 2. Immediate win -> 0 API calls
        fb_win = FastBoard.from_move_labels(
            ["E8", "A1", "F8", "A2", "G8", "A3", "I8", "A4"]
        )
        mv_w, trace_w = engine.choose_move(fb_win)
        self.assertEqual(mv_w, "H8")
        self.assertEqual(trace_w.fast_path, "immediate_win")
        self.assertEqual(trace_w.api_calls, 0)

        # 3. Single forced block -> 0 API calls
        fb_blk = FastBoard.from_move_labels(
            ["B1", "B2", "H8", "B3", "I8", "B4", "J8", "B5"]
        )
        mv_b, trace_b = engine.choose_move(fb_blk)
        self.assertEqual(mv_b, "B6")
        self.assertEqual(trace_b.fast_path, "single_forced_block")
        self.assertEqual(trace_b.api_calls, 0)
        self.assertEqual(client.get_usage_stats()["calls"], 0)

    def test_engine_two_call_loop_with_skills_and_memory(self) -> None:
        client = LLMClient(mock_mode=True)
        engine = GomokuHarnessEngine(
            llm_client=client,
            skill_router=_DummySkillRouter(),
            memory_store=_DummyMemoryStore(),
            enable_fast_path=True,
            enable_tools=True,
            enable_safety_gate=True,
        )
        fb = FastBoard.from_move_labels(["H8", "I8", "G7", "J9"])
        mv, trace = engine.choose_move(fb)
        self.assertIsInstance(trace, TurnTrace)
        self.assertTrue(fb.is_legal(xy(mv)))
        self.assertIsNone(trace.fast_path)
        self.assertEqual(trace.api_calls, 2)
        self.assertEqual(trace.active_skills, ["skill_defense_01"])
        self.assertEqual(trace.memory_hits, ["case_001"])
        self.assertEqual(len(trace.memory_warnings), 1)
        self.assertGreaterEqual(len(trace.proposed_moves), 2)
        self.assertEqual(set(trace.simulation_table.keys()), set(trace.proposed_moves))

    def test_engine_safety_gate_retry_catches_blunder(self) -> None:
        # White has Open Three at F10, G10, H10 -> ignoring it at M13 is unsafe!
        fb = FastBoard.from_move_labels(["A1", "F10", "A2", "G10", "C1", "H10"])
        call_seq = {"n": 0}

        def _blunder_then_fix(sys_p, usr_p, schema, is_reflect):
            call_seq["n"] += 1
            if call_seq["n"] == 1:
                return {"candidates": ["M13", "E10"], "analysis": "Testing M13 vs E10"}
            if call_seq["n"] == 2:
                # Deliberately choose unsafe move M13 on Call 2!
                return {"final_move": "M13", "rationale": "Greedy far move"}
            # On safety retry (call 3), pick the proper block E10!
            return {"final_move": "E10", "rationale": "Blocking White open-3"}

        client = LLMClient(mock_mode=True, mock_handler=_blunder_then_fix)
        engine = GomokuHarnessEngine(
            llm_client=client,
            enable_fast_path=False,
            enable_tools=True,
            enable_safety_gate=True,
        )
        mv, trace = engine.choose_move(fb, options=["M13", "E10", "I10", "B2"])
        self.assertTrue(trace.safety_retried)
        self.assertIsNotNone(trace.safety_reason)
        self.assertEqual(mv, "E10")
        self.assertEqual(trace.api_calls, 3)

    def test_engine_ablation_no_tools_and_chessboard_input(self) -> None:
        client = LLMClient(mock_mode=True)
        engine = GomokuHarnessEngine(
            llm_client=client,
            skill_router=None,
            memory_store=None,
            enable_fast_path=False,
            enable_tools=False,
            enable_safety_gate=True,
        )
        if _OPTION2_DIR.exists():
            from ChessBoard import ChessBoard

            cb = ChessBoard()
            cb.play_stone(xy("H8"))
            cb.play_stone(xy("I8"))
            mv, trace = engine.choose_move(cb, options=candidates(cb, radius=1))
            self.assertTrue(cb.is_legal(xy(mv)))
            self.assertEqual(trace.api_calls, 1)
            self.assertEqual(trace.simulation_table, {})

    def test_engine_full_mock_mode_game_to_completion(self) -> None:
        """Run a full offline game (mock Harness as Black vs random neighbor White)."""
        client = LLMClient(mock_mode=True)
        engine = GomokuHarnessEngine(
            llm_client=client,
            enable_fast_path=True,
            enable_tools=True,
            enable_safety_gate=True,
            candidate_radius=1,
            sim_depth=2,
        )
        cb_callback = engine.make_play_game_callback()
        board = FastBoard()
        rng = random.Random(26)

        while not board.is_ended():
            opts = candidates(board, radius=1)
            if board.now_playing == 1:
                mv = cb_callback(board, opts)
            else:
                mv = rng.choice(opts)
            self.assertIn(mv, opts)
            self.assertTrue(board.is_legal(xy(mv)))
            board.play_stone(xy(mv))

        self.assertTrue(board.is_ended())
        self.assertEqual(board.winner, 1, "Mock Harness with tactical focus should beat random White!")
        self.assertGreater(len(engine.trace_history), 0)
        self.assertIsNotNone(engine.last_trace)


if __name__ == "__main__":
    unittest.main()
