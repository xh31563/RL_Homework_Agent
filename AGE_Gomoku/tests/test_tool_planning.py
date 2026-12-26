"""Mechanism checks: perspective, real terminal boundaries and MCP client calls."""
from __future__ import annotations

import asyncio
import copy
import importlib.util
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.common.board_utils import xy
from src.core.engine import GomokuHarnessEngine
from src.core.llm_client import LLMClient
from src.tools.analysis import (AnalysisService, LocalCandidateAnalyzer, RapfiCandidateAnalyzer,
                                history_of, inspect_position, load_position, simulate_line)


HISTORY = ["H8", "I8", "H9", "I9"]
WIN_HISTORY = ["A1", "O15", "B1", "M15", "C1", "K15", "D1", "I15"]


def engine_record(move="A15", score=80, depth=3, nodes=17):
    return {"evaluation_available": True, "best_move": move, "elapsed_ms": 1,
            "lines": [{"eval": score, "depth": depth, "totalnodes": nodes,
                       "bestline": [move]}], "request": "test", "output": []}


class TestStatelessTools(unittest.TestCase):
    def test_coordinate_orientation_turn_and_history(self):
        board = load_position(["a1", "o15"])
        self.assertEqual(board.board[0][0], 1)
        self.assertEqual(board.board[14][14], -1)
        self.assertEqual(board.now_playing, 1)
        self.assertEqual(history_of(board), ["A1", "O15"])
        state = inspect_position(["A1", "O15"])
        self.assertEqual(len(state["legal_moves"]), 223)
        self.assertNotIn("O15", state["legal_moves"])

    def test_duplicates_bad_coords_and_postterminal_history_rejected(self):
        for moves in [["A1", "A1"], ["P1"], WIN_HISTORY + ["E1", "O14"], "H8"]:
            with self.subTest(moves=moves), self.assertRaises(ValueError):
                load_position(moves)

    def test_trial_line_terminal_and_no_state_between_calls(self):
        before = inspect_position(WIN_HISTORY)
        result = simulate_line(WIN_HISTORY, ["E1"])
        self.assertEqual(result["winner"], 1)
        self.assertTrue(result["terminal"])
        self.assertEqual(inspect_position(WIN_HISTORY), before)
        self.assertEqual(inspect_position(WIN_HISTORY + ["E1"])["legal_moves"], [])
        with self.assertRaises(ValueError):
            simulate_line(WIN_HISTORY, ["E1", "O14"])

    def test_freestyle_overline_is_win(self):
        moves = ["A1", "O15", "B1", "M15", "C1", "K15", "E1", "I15", "F1", "G15"]
        self.assertEqual(simulate_line(moves, ["D1"])["winner"], 1)

    def test_illegal_empty_duplicate_and_terminal_candidates(self):
        service = AnalysisService(LocalCandidateAnalyzer(node_budget=0))
        for moves, options in [(HISTORY, []), (HISTORY, ["H8"]), (HISTORY, ["H10", "h10"]),
                               (WIN_HISTORY + ["E1"], ["F1"])]:
            with self.subTest(options=options), self.assertRaises(ValueError):
                service.analyze_candidates(moves, options)

    def test_existing_local_continuation_has_honest_budget(self):
        analyzer = LocalCandidateAnalyzer(node_budget=2, max_plies=6)
        result = AnalysisService(analyzer).analyze_candidates(HISTORY, ["H10"])
        evidence = result["candidates"]["H10"]["local_continuation"]
        self.assertLessEqual(evidence["extra_nodes_used"], 2)
        self.assertTrue(evidence["budget_exhausted"])
        self.assertIsNone(evidence["value"])
        self.assertEqual(evidence["completed_iterations"], [])


class TestRapfiToolContract(unittest.TestCase):
    def setUp(self):
        self.provider = Mock()
        self.provider.analyze.return_value = engine_record()
        self.analyzer = RapfiCandidateAnalyzer(self.provider)
        self.board = load_position(HISTORY)

    def test_each_candidate_searched_on_opponents_turn_score_negated(self):
        snapshot = copy.deepcopy(self.board.__dict__)
        table = self.analyzer(self.board, ["H10", "G8"])
        self.assertEqual(self.board.__dict__, snapshot)
        self.assertEqual(self.provider.analyze.call_count, 2)
        for call, move in zip(self.provider.analyze.call_args_list, ["H10", "G8"]):
            self.assertEqual(call.args[0], HISTORY + [move])
            self.assertEqual(load_position(call.args[0]).now_playing, -1)
            facts = table[move]["external_search"]
            self.assertEqual(facts["root_score"], -80)
            self.assertEqual(facts["principal_variation"], [move, "A15"])
            self.assertFalse(facts["global_forced_win_proof"])

    def test_white_perspective_also_negated(self):
        board = load_position(HISTORY + ["J8"])
        self.assertEqual(board.now_playing, -1)
        result = self.analyzer(board, ["G8"])["G8"]["external_search"]
        self.assertEqual(result["root_score"], -80)
        self.assertEqual(load_position(self.provider.analyze.call_args.args[0]).now_playing, 1)

    def test_immediate_win_skips_external_search(self):
        result = self.analyzer(load_position(WIN_HISTORY), ["E1"])["E1"]
        self.assertTrue(result["immediate_win"])
        self.assertEqual(result["external_search"]["terminal_winner"], 1)
        self.provider.analyze.assert_not_called()

    def test_opponent_one_ply_win_is_verified_instead_of_zero_node_search(self):
        board = load_position(["O15", "H8", "M15", "I8", "K15", "J8", "I15", "K8"])
        result = self.analyzer(board, ["A1"])["A1"]["external_search"]
        self.assertEqual(result["status"], "opponent_win_in_one_verified_locally")
        self.assertEqual(result["terminal_winner"], -1)
        self.assertIsNone(result["root_score"])
        self.provider.analyze.assert_not_called()

    def test_zero_depth_missing_eval_zero_nodes_and_illegal_pv_fail_closed(self):
        records = [engine_record(depth=0), engine_record(nodes=0), engine_record(move="H8"),
                   {**engine_record(), "evaluation_available": False},
                   {**engine_record(), "best_move": "G15"}]
        records.append({**engine_record(), "lines": [{"depth": 3, "totalnodes": 10,
                                                       "bestline": ["A15"]}]})
        for record in records:
            self.provider.analyze.return_value = record
            with self.subTest(record=record), self.assertRaises(RuntimeError):
                self.analyzer(self.board, ["H10"])

    def test_timeout_propagates_without_fabricated_local_fallback(self):
        self.provider.analyze.side_effect = TimeoutError("test timeout")
        with self.assertRaises(TimeoutError):
            self.analyzer(self.board, ["H10"])

    def test_pv_cannot_continue_after_terminal(self):
        record = engine_record(move="A15")
        record["lines"][0]["bestline"] = ["A15", "E1", "B15"]
        self.provider.analyze.return_value = record
        with self.assertRaises(RuntimeError):
            self.analyzer(load_position(WIN_HISTORY), ["F1"])

    def test_engine_injects_evidence_before_final_model_choice(self):
        requests = []
        def reply(system, user, schema, reflect):
            requests.append(user)
            if "candidates" in schema["properties"]:
                return {"candidates": ["H10", "G8", "J8"], "analysis": "test proposal"}
            self.assertIn('"root_score": -80', user)
            self.assertIn("NOT a proof", user)
            self.assertEqual(set(schema["properties"]["final_move"]["enum"]),
                             {"H10", "G8", "J8"})
            return {"final_move": "G8", "rationale": "Selected after tool evidence"}
        engine = GomokuHarnessEngine(LLMClient(mock_mode=True, mock_handler=reply),
                                    enable_memory=False, enable_skills=False,
                                    enable_fast_path=False, enable_safety_gate=False,
                                    candidate_analyzer=self.analyzer)
        self.assertEqual(engine.choose_move(self.board)[0], "G8")
        trace = engine.last_trace
        self.assertEqual(trace.api_calls, 2)
        self.assertEqual(trace.model_proposed_moves, ["H10", "G8", "J8"])
        self.assertEqual(trace.model_selected_move, trace.final_move)
        self.assertEqual(len(trace.tool_records), 3)
        self.assertEqual(len(requests), 2)


@unittest.skipUnless(importlib.util.find_spec("mcp"), "optional MCP SDK not installed")
class TestMCPTransport(unittest.TestCase):
    def test_official_client_initializes_lists_and_calls_real_stdio_server(self):
        async def run():
            from mcp import ClientSession, StdioServerParameters
            from mcp.client.stdio import stdio_client
            from src.config import build_subprocess_env
            params = StdioServerParameters(command=sys.executable,
                                           args=["-m", "src.tools.mcp_server", "--local-nodes", "0"],
                                           cwd=str(ROOT),
                                           env=build_subprocess_env({"PYTHONPATH": str(ROOT)}))
            async with stdio_client(params) as streams:
                async with ClientSession(*streams) as session:
                    await session.initialize()
                    listed = await session.list_tools()
                    self.assertEqual({tool.name for tool in listed.tools},
                                     {"inspect_position", "simulate_line", "analyze_candidates", "plan_candidates"})
                    result = await session.call_tool("inspect_position", {"moves": ["H8"]})
                    self.assertFalse(result.isError)
                    result = await session.call_tool("simulate_line", {"moves": WIN_HISTORY,
                                                                        "line": ["E1"]})
                    self.assertFalse(result.isError)
                    result = await session.call_tool("analyze_candidates", {"moves": HISTORY,
                                                                             "candidates": ["H10"]})
                    self.assertFalse(result.isError)
                    bad = await session.call_tool("inspect_position", {"moves": ["P1"]})
                    self.assertTrue(bad.isError)
        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
