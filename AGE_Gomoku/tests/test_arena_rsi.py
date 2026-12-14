"""Unit and integration tests for Member D modules: Arena, Gated RSI Evolution, and HTML Replay Viz.

覆盖范围（全离线零网络调用，纯 Python 3.9 标准库）：
1. PurePythonMCTSOpponent（无 numpy 的 UCB1 MCTS 搜索、一步必胜/必防保护）
2. RandomAdjacentOpponent / RuleGreedyOpponent / BaselineOption3HarnessOpponent / HumanCLIOpponent
3. run_match（含课程棋盘文本日志导出）与 run_series（黑白换边统计）
4. RSIEvolutionLoop 的 Promote（升级生效）与 Rollback（回滚 + 失败归档）双路径验证
5. export_game_html 自包含交互式复盘网页生成与安全性校验
6. 统一 CLI 向评测和对局转发题库及卡库配置
"""
from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from fractions import Fraction
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from typing import Any, Dict, List, Tuple
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run
from src.arena.evaluator import _create_board, _get_candidates, run_match, run_series
from src.arena.opponents import (
    BaselineOption3HarnessOpponent,
    HumanCLIOpponent,
    PurePythonMCTSOpponent,
    RandomAdjacentOpponent,
    RuleGreedyOpponent,
    label_to_coord,
)
from src.common.schemas import GameRecord, MemoryCase, PuzzleCase, TurnTrace
from src.evolution.evolver import SkillEvolver
from src.evolution.rsi_loop import RSIEvolutionLoop
from src.memory.store import EpisodicMemoryStore
from src.skills.loader import SkillLibrary
from src.viz.html_replay import export_game_html

__author__ = "Member D (Arena, RSI Evolution & Visualization)"


class _StubLLMClient:
    """Offline stub LLMClient matching Member A's chat_json signature."""

    def __init__(self, mock_mode: bool = True) -> None:
        self.mock_mode = mock_mode
        self.calls = 0

    def chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: Any = None,
        use_reflect_model: bool = False,
        temperature: float = 0.0,
        mock_response: Any = None,
    ) -> Tuple[Dict[str, Any], Dict[str, int]]:
        self.calls += 1
        if isinstance(mock_response, dict):
            data = dict(mock_response)
        elif schema and isinstance(schema, dict):
            enum_opts = schema.get("properties", {}).get("move", {}).get("enum")
            data = {"move": enum_opts[0] if enum_opts else "H8"}
        else:
            data = {"move": "H8"}
        return data, {"prompt_tokens": 40, "completion_tokens": 12, "total_tokens": 52}


class TestOpponentsAndArena(unittest.TestCase):
    """Tests for Tier-0/1/2/3 opponents, Human CLI, run_match, and run_series."""

    def test_pure_python_mcts_no_numpy_and_tactics(self) -> None:
        # Verify numpy is not required
        mcts = PurePythonMCTSOpponent(max_searches=40, seed=26, tactical_guard=True)
        board = _create_board()

        # Opening move
        mv1 = mcts.choose_move(board, ["H8"])
        self.assertEqual(mv1, "H8")

        # Set up immediate win-in-1 for Black (X) at L8: H8, I8, J8, K8 vs White at H7, I7, J7, H6
        setup = ["H8", "H7", "I8", "I7", "J8", "J7", "K8", "H6"]
        for m in setup:
            board.play_stone(label_to_coord(m))
        opts = _get_candidates(board, radius=1)
        win_mv = mcts.choose_move(board, opts)
        self.assertIn(win_mv, ("G8", "L8"))

        # Test pure UCB1 MCTS with tactical_guard=False on a midgame position
        mcts_raw = PurePythonMCTSOpponent(max_searches=35, seed=7, tactical_guard=False, rollout_limit=20)
        raw_mv = mcts_raw.choose_move(board, opts)
        self.assertIn(raw_mv, opts)
        self.assertIsNotNone(mcts_raw.last_trace)
        self.assertTrue(len(mcts_raw.last_trace.simulation_table) > 0)

    def test_rule_greedy_blocks_immediate_threat(self) -> None:
        board = _create_board()
        # Black has 4 in a row on column H (H5, H6, H7, H8) with H4 blocked by White; White MUST block H9!
        seq = ["H5", "H4", "H6", "I4", "H7", "J4", "H8"]
        for m in seq:
            board.play_stone(label_to_coord(m))
        opts = _get_candidates(board, radius=2)
        greedy = RuleGreedyOpponent(seed=26)
        mv = greedy.choose_move(board, opts)
        self.assertEqual(mv, "H9")

    def test_baseline_option3_opponent_with_stub_llm(self) -> None:
        client = _StubLLMClient(mock_mode=True)
        opt3 = BaselineOption3HarnessOpponent(client)
        board = _create_board()
        board.play_stone(label_to_coord("H8"))
        opts = _get_candidates(board, radius=1)
        mv = opt3.choose_move(board, opts)
        self.assertIn(mv, opts)
        self.assertEqual(client.calls, 2)  # 1 draft + 1 revision
        self.assertIsNotNone(opt3.last_trace)
        self.assertEqual(opt3.last_trace.api_calls, 2)

    def test_human_cli_opponent_validation(self) -> None:
        inputs = iter(["INVALID", "Z99", "h8"])
        human = HumanCLIOpponent(input_fn=lambda _prompt: next(inputs), show_board=False)
        board = _create_board()
        mv = human.choose_move(board, ["H8"])
        self.assertEqual(mv, "H8")

    def test_run_match_and_course_log_export(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "match_log.txt"
            rec = run_match(
                black_agent=RuleGreedyOpponent(seed=26),
                white_agent=RandomAdjacentOpponent(seed=26),
                game_id="test_match_001",
                candidate_radius=2,
                log_path=str(log_path),
            )
            self.assertEqual(rec.game_id, "test_match_001")
            self.assertIn(rec.winner, (1, -1, 0))
            self.assertEqual(rec.total_moves, len(rec.moves))
            self.assertEqual(rec.total_moves, len(rec.turns))
            self.assertGreaterEqual(rec.total_moves, 9)
            self.assertTrue(log_path.exists())
            log_text = log_path.read_text(encoding="utf-8")
            self.assertIn("第 1 手", log_text)
            self.assertIn("终局", log_text)
            self.assertIn("AGE-Gomoku 完整对局日志", log_text)

    def test_run_series_swaps_sides(self) -> None:
        summary = run_series(
            agent_factory=lambda idx: RuleGreedyOpponent(seed=10 + idx),
            opponent_factory=lambda idx: RandomAdjacentOpponent(seed=20 + idx),
            num_games=2,
            swap_sides=True,
            candidate_radius=1,
        )
        self.assertEqual(summary["total_games"], 2)
        self.assertEqual(summary["as_black"]["games"], 1)
        self.assertEqual(summary["as_white"]["games"], 1)
        self.assertEqual(summary["wins"] + summary["losses"] + summary["draws"], 2)


class TestRSIEvolutionIsolation(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        skill_dir = self.root / "skills"
        skill_dir.mkdir()
        self.card = skill_dir / "diagonal_awareness.md"
        self.card.write_bytes(b"---\r\nversion: 1.0\r\n---\r\nCheck all diagonals.\r\n")
        self.original_card = self.card.read_bytes()
        self.library = SkillLibrary(str(skill_dir))
        self.memory_path = self.root / "memory.json"
        self.memory = EpisodicMemoryStore(str(self.memory_path))
        self.memory.add_cases([
            MemoryCase("history", "other_game", 4, "." * 81, 9, threat_tags=["diagonal_defense"])
        ])
        self.original_memory = self.memory_path.read_bytes()
        self.evolver = SkillEvolver(_StubLLMClient(), self.library)

    @staticmethod
    def _puzzle(puzzle_id: str) -> PuzzleCase:
        return PuzzleCase(puzzle_id, "diagonal_defense", "Block diagonal open three", ["H8"], -1, ["G7"])

    @staticmethod
    def _result(puzzles: List[PuzzleCase], correct: bool, error: str = "") -> Dict[str, Any]:
        rows = [
            {"puzzle_id": p.puzzle_id, "category": p.category, "exact_hit": correct, "error": error}
            for p in puzzles
        ]
        return {
            "total": len(rows), "accuracy": float(correct), "exact_hits": len(rows) if correct else 0,
            "failed_puzzles": [] if correct else rows, "results": rows,
        }

    def _loop(self, evaluator, validation_games=0, validation_id="holdout", extra_holdout=(), **gate):
        def engine_factory(library, memory):
            self.assertNotEqual(library.library_dir, self.library.library_dir)
            self.assertTrue(callable(memory.retrieve))
            self.assertFalse(hasattr(memory, "add_cases"))
            self.assertFalse(hasattr(memory, "save"))
            return library

        return RSIEvolutionLoop(
            engine_factory=engine_factory,
            skill_library=self.library,
            memory_store=self.memory,
            puzzles=[self._puzzle(pid) for pid in (validation_id, *extra_holdout)],
            development_puzzles=[self._puzzle("dev")],
            regression_puzzles=[self._puzzle("regression")],
            evolver=self.evolver,
            output_dir=str(self.root / "output"),
            puzzle_evaluator=evaluator,
            validation_games=validation_games,
            candidate_radius=1,
            **gate,
        )

    def test_promotes_the_bytes_evaluated_in_the_sandbox(self) -> None:
        def evaluate(library, puzzles):
            self.assertEqual(self.card.read_bytes(), self.original_card)
            correct = "RSI Refinement" in library.get("diagonal_awareness").content
            return self._result(puzzles, correct)

        report = self._loop(evaluate).run(1)
        attempt, = report["generations"]
        self.assertEqual(attempt["status"], "accepted")
        self.assertEqual((report["baseline_score"], report["final_score"]), (0.0, 1.0))
        validated = Path(attempt["evidence_dir"]) / "skills" / self.card.name
        self.assertEqual(self.card.read_bytes(), validated.read_bytes())
        self.assertEqual(self.library.get("diagonal_awareness").version, "1.1")
        self.assertEqual(self.memory_path.read_bytes(), self.original_memory)

    def test_rejects_regression_without_feeding_holdout_into_later_proposals(self) -> None:
        def evaluate(library, puzzles):
            is_baseline = "RSI Refinement" not in library.get("diagonal_awareness").content
            return self._result(puzzles, is_baseline and puzzles[0].puzzle_id == "holdout")

        captured = []
        original_propose = SkillEvolver.propose_mutation

        def capture(evolver, **kwargs):
            captured.append(kwargs)
            return original_propose(evolver, **kwargs)

        with patch.object(SkillEvolver, "propose_mutation", capture):
            report = self._loop(evaluate).run(2)
        self.assertEqual(report["rejected_count"], 2)
        for details, attempt in zip(captured, report["generations"]):
            self.assertEqual([p["puzzle_id"] for p in details["failed_puzzles"]], ["dev"])
            self.assertNotIn("rejected_history", details)
            archived = json.loads(Path(attempt["archive_path"]).read_text(encoding="utf-8"))
            self.assertEqual(archived["status"], "rejected")
            self.assertLess(archived["delta"], 0.0)
            self.assertTrue((Path(attempt["evidence_dir"]) / "regression.json").is_file())
        self.assertEqual(len(captured), 2)
        self.assertEqual(self.card.read_bytes(), self.original_card)
        self.assertEqual(self.memory_path.read_bytes(), self.original_memory)

    def test_evaluation_faults_leave_the_candidate_unpublished(self) -> None:
        for fault in ("reported_error", "exception"):
            with self.subTest(fault=fault):
                def evaluate(library, puzzles):
                    candidate = "RSI Refinement" in library.get("diagonal_awareness").content
                    if not candidate:
                        return self._result(puzzles, False)
                    if fault == "exception":
                        raise TimeoutError("injected timeout")
                    return self._result(puzzles, True, error="injected API error")

                report = self._loop(evaluate).run(1)
                attempt, = report["generations"]
                self.assertEqual(attempt["status"], "incomplete")
                self.assertEqual(attempt["failed_stage"], "validate")
                self.assertEqual(report["status"], "incomplete")
                self.assertEqual(report["accepted_count"], 0)
                self.assertTrue(Path(attempt["archive_path"]).is_file())
                if fault == "reported_error":
                    rows = json.loads((Path(attempt["evidence_dir"]) / "holdout.json").read_text())
                    self.assertEqual(rows["results"][0]["error"], "injected API error")
                self.assertEqual(self.card.read_bytes(), self.original_card)
                self.assertEqual(self.memory_path.read_bytes(), self.original_memory)

    def test_incomplete_baseline_blocks_evolution(self) -> None:
        def evaluate(_library, puzzles):
            return self._result(puzzles, False, error="injected baseline error")

        report = self._loop(evaluate).run(1)
        self.assertEqual(report["status"], "incomplete")
        self.assertIsNone(report["baseline_score"])
        self.assertEqual(report["generations"], [])
        self.assertTrue(Path(report["history_path"]).is_file())
        self.assertEqual(self.card.read_bytes(), self.original_card)

    def _development_trace(self, puzzles, *, loaded=True):
        report = self._result(puzzles, False)
        for row in report["results"]:
            row.update(
                active_skills=["diagonal_awareness"] if loaded else [],
                model_proposed_moves=["G7", "H7"], model_selected_move="H7", final_move="H7",
                best_moves=["G7"], simulation_table={"G7": {"notes": "Blocks the diagonal"}},
            )
        return report

    def test_general_rule_loaded_miss_can_promote_a_single_line_patch(self):
        seed = SkillLibrary(str(ROOT / "src/evolution/general_rule"))
        self.library.restore(seed.snapshot())
        target = "general_decision"
        self.evolver.target_id = target
        self.evolver.llm_client.mock_mode = False
        original = seed.get(target).content
        payload = {
            "skill_id": target, "evidence_ids": ["dev"], "hypothesis": "Compare opponent replies",
            "old_fragment": original, "new_fragment": "Compare the strongest reply to each legal candidate.",
        }

        def evaluate(library, puzzles):
            if puzzles[0].puzzle_id == "dev":
                result = self._development_trace(puzzles)
                result["results"][0]["active_skills"] = [target]
                return result
            return self._result(puzzles, library.get(target).content == payload["new_fragment"])

        with patch.object(self.evolver.llm_client, "chat_json", return_value=(payload, {})):
            report = self._loop(evaluate, min_exact_gain=1, veto_regression=True).run(1)
        self.assertEqual(report["accepted_count"], 1)
        self.assertEqual(self.library.get(target).content, payload["new_fragment"])
        self.assertEqual(seed.get(target).content, original)

    def test_structured_patch_is_validated_before_evaluation(self) -> None:
        self.evolver.llm_client.mock_mode = False
        patch_payload = {
            "skill_id": "diagonal_awareness", "evidence_ids": ["dev"], "hypothesis": "Verify diagonal gaps",
            "old_fragment": "Check all diagonals.", "new_fragment": "Verify gaps on both diagonals.",
        }
        for change, error in (
            ({"extra": "unused"}, "missing=[], unexpected=['extra']"),
            ({"skill_id": "other"}, "different Skill"),
            ({"evidence_ids": ["holdout"]}, "unknown evidence"),
            ({"old_fragment": "l"}, "exactly once"),
            ({"new_fragment": "Check all diagonals."}, "no effective change"),
            ({"new_fragment": "Check both diagonals.\nCheck verticals too."}, "one Markdown line"),
        ):
            with self.subTest(change=change):
                evaluated = []

                def evaluate(library, puzzles):
                    evaluated.append((library.library_dir.parent.name, puzzles[0].puzzle_id))
                    return self._development_trace(puzzles)

                with patch.object(self.evolver.llm_client, "chat_json", return_value=(
                    {**patch_payload, **change}, {"total_tokens": 52},
                )) as reflect:
                    report = self._loop(evaluate).run(1)
                attempt, = report["generations"]
                prompt = reflect.call_args.kwargs["user_prompt"]
                self.assertIn("Blocks the diagonal", prompt)
                self.assertIn('"model_selected_move": "H7"', prompt)
                self.assertNotIn("holdout", prompt)
                self.assertNotIn("regression", prompt)
                self.assertEqual(attempt["failed_stage"], "propose")
                self.assertIn(error, attempt["failure_analysis"])
                self.assertEqual(attempt["proposal_token_usage"]["total_tokens"], 52)
                self.assertEqual(evaluated, [("baseline", "holdout"), ("baseline", "regression"), ("baseline", "dev")])
                self.assertEqual(self.card.read_bytes(), self.original_card)

    def test_unloaded_cards_are_diagnosed_without_a_reflection_call(self) -> None:
        self.evolver.llm_client.mock_mode = False

        def evaluate(_library, puzzles):
            return self._development_trace(puzzles, loaded=False)

        with patch.object(self.evolver.llm_client, "chat_json") as reflect:
            report = self._loop(evaluate).run(1)
        reflect.assert_not_called()
        attempt, = report["generations"]
        self.assertEqual(report["skipped_count"], 1)
        self.assertEqual(attempt["status"], "skipped")
        file = Path(attempt["evidence_dir"]) / "development_diagnosis.json"
        self.assertEqual(json.loads(file.read_text())["misses"][0]["diagnosis"], "relevant_skill_not_loaded")
        self.assertEqual(self.card.read_bytes(), self.original_card)

    def test_regression_veto_blocks_a_real_patch_with_positive_holdout_gain(self) -> None:
        self.evolver.llm_client.mock_mode = False

        def evaluate(library, puzzles):
            pid = puzzles[0].puzzle_id
            if pid == "dev":
                return self._development_trace(puzzles)
            candidate = library.get("diagonal_awareness").version == "1.1"
            return self._result(puzzles, candidate if pid == "holdout" else not candidate)

        payload = {
            "skill_id": "diagonal_awareness", "evidence_ids": ["dev"], "hypothesis": "Verify diagonal gaps",
            "old_fragment": "Check all diagonals.", "new_fragment": "Verify gaps on both diagonals.",
        }
        with patch.object(self.evolver.llm_client, "chat_json", return_value=(payload, {})):
            report = self._loop(evaluate, min_exact_gain=1, veto_regression=True).run(2)
        first, second = report["generations"]
        self.assertEqual(first["status"], "rejected")
        self.assertEqual(first["holdout_exact_gain"], 1)
        self.assertEqual(first["regression_lost_ids"], ["regression"])
        self.assertEqual(second["parent_skill_sha256"], first["parent_skill_sha256"])
        pairs = json.loads((Path(first["evidence_dir"]) / first["paired_puzzles_file"]).read_text())
        self.assertEqual(pairs["holdout"]["improved_ids"], ["holdout"])
        self.assertEqual(pairs["regression"]["regressed_ids"], ["regression"])
        self.assertEqual(self.card.read_bytes(), self.original_card)

    def test_second_real_patch_starts_from_the_validated_first_patch(self) -> None:
        self.evolver.llm_client.mock_mode = False

        def evaluate(library, puzzles):
            if puzzles[0].puzzle_id == "dev":
                return self._development_trace(puzzles)
            version = library.get("diagonal_awareness").version
            report = self._result(puzzles, False)
            for row in report["results"]:
                pid = row["puzzle_id"]
                row["exact_hit"] = pid == "regression" or (pid == "holdout" and version != "1.0") or version == "1.2"
            hits = sum(row["exact_hit"] for row in report["results"])
            report.update(exact_hits=hits, accuracy=hits / len(puzzles))
            return report

        first_text = "Verify gaps on both diagonals."
        patches = [
            ({"skill_id": "diagonal_awareness", "evidence_ids": ["dev"], "hypothesis": "Verify gaps",
              "old_fragment": old, "new_fragment": new}, {})
            for old, new in (("Check all diagonals.", first_text), (first_text, "Check diagonal gaps before attacking."))
        ]
        with patch.object(self.evolver.llm_client, "chat_json", side_effect=patches) as reflect:
            report = self._loop(evaluate, extra_holdout=("second_holdout",), min_exact_gain=1, veto_regression=True).run(2)
        first, second = report["generations"]
        self.assertEqual(report["accepted_count"], 2)
        self.assertEqual(first["candidate_skill_sha256"], second["parent_skill_sha256"])
        self.assertEqual((first["candidate_card_version"], second["candidate_card_version"]), ("1.1", "1.2"))
        self.assertIn(first_text, reflect.call_args_list[1].kwargs["user_prompt"])
        self.assertEqual(self.card.read_bytes(), (Path(second["evidence_dir"]) / "skills" / self.card.name).read_bytes())

    def test_validation_games_use_frozen_memory_and_archive_losses(self) -> None:
        def evaluate(_library, puzzles):
            return self._result(puzzles, correct=True)

        def losing_series(**kwargs):
            self.assertEqual(kwargs["num_games"], 2)
            self.assertTrue(kwargs["swap_sides"])
            self.assertEqual(kwargs["candidate_radius"], 1)
            kwargs["agent_factory"](0)
            records = [GameRecord(f"game_{i}", "black", "white", winner, 5)
                       for i, winner in enumerate((-1, 1))]
            return {"score_rate": 0.0, "records": records}

        with patch("src.evolution.rsi_loop.run_series", side_effect=losing_series):
            report = self._loop(evaluate, validation_games=2).run(1)
        self.assertEqual(report["baseline_score"], 0.7)
        self.assertEqual(report["rejected_count"], 1)
        baseline = Path(report["baseline_dir"])
        evidence = json.loads((baseline / "games.json").read_text())
        self.assertEqual(len(evidence["records"]), 2)
        self.assertEqual(len(self.memory.cases), 1)
        self.assertEqual(self.memory_path.read_bytes(), self.original_memory)

    def test_paired_gate_keeps_parent_and_archives_missing_or_duplicate_games(self) -> None:
        black_win = ["H8", "H9", "I8", "I9", "J8", "J9", "K8", "K9", "L8"]

        def evaluate(library, puzzles):
            mutated = "RSI Refinement" in library.get("diagonal_awareness").content
            return self._result(puzzles, mutated or puzzles[0].puzzle_id == "regression")

        for fault, role in (("timeout", "parent"), ("duplicate", "candidate"), ("unfinished", "candidate")):
            with self.subTest(fault=fault, role=role):
                calls = []

                def match(black, white, *, game_id, **_):
                    calls.append(game_id)
                    replay = black_win
                    if game_id == f"gen01_{role}_g02_W":
                        if fault == "timeout":
                            raise TimeoutError("fixture timeout")
                        if fault == "duplicate":
                            game_id = f"gen01_{role}_g01_B"
                        else:
                            replay = black_win[:-1]
                    return GameRecord(game_id, "black", "white", 1, len(replay), moves=replay)

                with patch("src.arena.evaluator.run_match", side_effect=match):
                    report = self._loop(
                        evaluate, validation_games=4, min_composite_gain=Fraction(1, 100),
                        evaluation_config={"pair_seeds": [26, 27]},
                    ).run(2)
                first, second = report["generations"]
                self.assertEqual(first["status"], "incomplete")
                self.assertEqual(first["failed_stage"], "validate_pair")
                self.assertIn(role, first["evaluation_errors"])
                self.assertEqual(second["parent_skill_sha256"], first["parent_skill_sha256"])
                self.assertEqual(second["status"], "accepted")
                directory = first["baseline_evidence_dir" if role == "parent" else "evidence_dir"]
                evidence = json.loads((Path(directory) / "games.json").read_text())
                self.assertIn(f"gen01_{role}_g02_W", evidence["missing_game_ids"])
                self.assertEqual(len(set(calls)), len(calls))
                self.assertEqual(len(calls), 14 if fault == "timeout" else 16)
                self.library.restore({"diagonal_awareness.md": self.original_card.decode()})

    def test_split_overlap_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "puzzle IDs must be distinct"):
            self._loop(self._result, validation_id="dev")

    def test_evolver_routes_member_c_blunder_critic_tags(self) -> None:
        lib = SkillLibrary()
        evolver = SkillEvolver(llm_client=_StubLLMClient(mock_mode=True), skill_library=lib)

        cases = [
            ("missed_fork", "fork_attack"),
            ("missed_block_open_three", "urgent_defense"),
            ("missed_block_fork", "urgent_defense"),
            ("missed_open_four", "vcf_probe"),
            ("heuristic_drop", "tempo_control"),
        ]
        for tag, expected_skill in cases:
            summary = {"total_cases": 3, "top_threat_tags": [{"tag": tag, "count": 3}]}
            chosen = evolver._select_target_skill(summary, failed_puzzles=[])
            self.assertEqual(
                chosen.skill_id,
                expected_skill,
                f"Expected Member C tag {tag!r} to select {expected_skill!r}, got {chosen.skill_id!r}",
            )


class TestHTMLReplayViz(unittest.TestCase):
    """Verify standalone self-contained interactive HTML replay generation."""

    def test_export_game_html_contains_telemetry_and_no_cdn(self) -> None:
        turns = [
            TurnTrace(
                turn=1,
                side="X",
                phase="opening",
                heuristic_score=10.0,
                active_skills=["opening_center"],
                proposed_moves=["H8"],
                final_move="H8",
                rationale="Standard center opening.",
                api_calls=0,
                latency_ms=2,
            ),
            TurnTrace(
                turn=2,
                side="O",
                phase="urgent_defense",
                heuristic_score=-45.5,
                active_skills=["urgent_defense", "diagonal_awareness"],
                memory_hits=["case_001"],
                memory_warnings=["D4 Warning: Avoid passive corner move; block diagonal I9!"],
                proposed_moves=["G7", "I9", "H7"],
                simulation_table={
                    "G7": {"immediate_win": False, "opp_open_fours": ["I9"], "score_after_2ply": -800},
                    "I9": {"immediate_win": False, "opp_open_fours": [], "score_after_2ply": 120},
                },
                safety_retried=True,
                safety_reason="Draft G7 allowed opponent open four at I9; </script> escaped safely.",
                final_move="I9",
                rationale="Switched from G7 to I9 after Safety Gate & D4 Memory warning.",
                api_calls=2,
                prompt_tokens=620,
                completion_tokens=95,
                latency_ms=410,
            ),
        ]
        record = GameRecord(
            game_id="viz_test_01",
            black_agent="AGE-Gomoku",
            white_agent="RuleGreedy",
            winner=1,
            total_moves=2,
            moves=["H8", "I9"],
            turns=turns,
        )

        with tempfile.TemporaryDirectory() as tmp:
            out_html = Path(tmp) / "replay.html"
            written = export_game_html(record, str(out_html))
            self.assertTrue(Path(written).exists())
            content = Path(written).read_text(encoding="utf-8")

            self.assertIn("<!DOCTYPE html>", content)
            self.assertIn('<canvas id="board"', content)
            self.assertIn("GAME_DATA", content)
            self.assertIn("viz_test_01", content)
            self.assertIn("Safety Gate Intervened", content)
            # Ensure Member A's simulate_candidates evidence columns are prioritized
            for col in ("opp_immediate_wins", "opp_best_reply", "opp_reply_wins", "score_after_opp_reply", "score_delta", "notes"):
                self.assertIn(f'"{col}"', content)
            # Ensure </script> inside rationale/safety_reason was escaped so script block cannot break
            self.assertIn("<\\/script>", content)
            # Zero external CDN dependencies
            self.assertNotIn("https://cdn", content)
            self.assertNotIn("http://cdn", content)


class TestMemberDCLI(unittest.TestCase):
    skill_dir = ROOT / "src" / "skills" / "library_tactical_v3"

    def test_help_exits_successfully(self):
        with redirect_stdout(io.StringIO()) as output, self.assertRaises(SystemExit) as result:
            run.main(["--help"])
        self.assertEqual(result.exception.code, 0)
        self.assertIn("--puzzle-split", output.getvalue())

    def test_ablation_and_rsi_forward_the_selected_puzzles_and_cards(self):
        rsi_report = {
            "num_generations": 0,
            "baseline_score": 0.0,
            "final_score": 0.0,
            "accepted_count": 0,
            "rejected_count": 0,
            "history_path": "unused.json",
        }
        with tempfile.TemporaryDirectory() as directory, redirect_stdout(io.StringIO()):
            args = [
                "--mock", "--benchmark", "v4", "--puzzle-split", "holdout",
                "--skill-dir", str(self.skill_dir), "--output-dir", directory,
                "--memory-path", str(Path(directory) / "memory.json"),
            ]
            with patch.object(run, "run_ablation_matrix", return_value={"markdown_table": ""}) as ablation:
                self.assertEqual(run.main(["--mode", "ablation", *args]), 0)
            with patch.object(run, "RSIEvolutionLoop") as rsi:
                rsi.return_value.run.return_value = rsi_report
                gate = ["--rsi-min-exact-gain", "1", "--rsi-veto-regression"]
                self.assertEqual(run.main(["--mode", "rsi", *args, *gate]), 0)

                for config in (ablation.call_args.kwargs, rsi.call_args.kwargs):
                    self.assertEqual(len(config["puzzles"]), 28)
                    self.assertTrue(all(puzzle.split == "holdout" for puzzle in config["puzzles"]))
                    self.assertEqual(config["skill_library"].get("urgent_defense").version, "2.0")

                self.assertEqual(len(rsi.call_args.kwargs["development_puzzles"]), 16)
                self.assertEqual(len(rsi.call_args.kwargs["regression_puzzles"]), 6)
                self.assertEqual(rsi.call_args.kwargs["min_exact_gain"], 1)
                self.assertTrue(rsi.call_args.kwargs["veto_regression"])
                chosen = ablation.call_args.kwargs["puzzles"][-1].puzzle_id
                selection = ["--puzzle-id", chosen, "--max-puzzles", "1"]
                self.assertEqual(run.main(["--mode", "rsi", *args, *selection]), 0)
                self.assertEqual([p.puzzle_id for p in rsi.call_args.kwargs["puzzles"]], [chosen])

    def test_live_and_human_build_the_engine_with_the_selected_cards(self):
        record = GameRecord(game_id="test", black_agent="black", white_agent="white", winner=0, total_moves=0)
        with tempfile.TemporaryDirectory() as directory, redirect_stdout(io.StringIO()):
            args = [
                "--mock", "--skill-dir", str(self.skill_dir), "--output-dir", directory,
                "--memory-path", str(Path(directory) / "memory.json"),
            ]
            for mode in ("live", "human"):
                with self.subTest(mode=mode), patch.object(run, "run_match", return_value=record) as match:
                    self.assertEqual(run.main(["--mode", mode, *args]), 0)
                    library = match.call_args.kwargs["black_agent"].skill_router.library
                    self.assertEqual(library.library_dir, self.skill_dir)
                    self.assertEqual(library.get("urgent_defense").version, "2.0")

    def test_ablation_archives_paired_games_and_selected_gomocup_cases(self):
        with tempfile.TemporaryDirectory() as directory, redirect_stdout(io.StringIO()):
            args = [
                "--mode", "ablation", "--mock", "--benchmark", "gomocup", "--max-puzzles", "1",
                "--configs", "M0,M4", "--num-games", "2", "--seed", "37", "--forcing-proof",
                "--skill-dir", str(self.skill_dir), "--output-dir", directory,
            ]
            with patch.object(run, "_build_opponent", wraps=run._build_opponent) as build_opponent:
                self.assertEqual(run.main(args), 0)
            self.assertEqual([call.kwargs["seed"] for call in build_opponent.call_args_list], [37] * 4)
            report = json.loads((Path(directory) / "ablation_report.json").read_text())
            root = Path(report["run_dir"])
            self.assertEqual(report["evaluation"]["benchmark"], "gomocup")
            planned_ids = report["evaluation"]["puzzle_ids"]
            self.assertEqual(len(planned_ids), 1)
            self.assertFalse(report["results"]["M0"]["settings"]["forcing_proof"])
            self.assertTrue(report["results"]["M4"]["settings"]["forcing_proof"])
            for entry in report["results"].values():
                puzzles = json.loads((root / entry["puzzles"]["file"]).read_text())
                self.assertEqual([row["puzzle_id"] for row in puzzles["results"]], planned_ids)
                games = entry["arena"]["game_summaries"]
                self.assertEqual([(game["seed"], game["our_side"]) for game in games], [(37, "X"), (37, "O")])
                for game in games:
                    files = game["files"]
                    record = json.loads((root / files["json"]).read_text())
                    self.assertEqual(record["total_moves"], len(record["turns"]))
                    self.assertEqual(record["metadata"]["seed"], 37)
                    self.assertIn("第 1 手", (root / files["txt"]).read_text())
                    self.assertIn("const GAME_DATA = ", (root / files["html"]).read_text())

    def test_ablation_keeps_completed_evidence_when_a_game_or_puzzle_fails(self):
        from src.core.engine import GomokuHarnessEngine
        from src.core.llm_client import LLMRequestError

        choose = GomokuHarnessEngine.choose_move_for_objective

        def fail_second_puzzle(engine, *args, **kwargs):
            if puzzle_runner.call_count == 2:
                raise LLMRequestError("injected puzzle timeout")
            return choose(engine, *args, **kwargs)

        def fail_second_game(*args, **kwargs):
            if game_runner.call_count == 2:
                raise LLMRequestError("injected game timeout")
            return run_match(*args, **kwargs)

        with tempfile.TemporaryDirectory() as directory, redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            args = [
                "--mode", "ablation", "--mock", "--benchmark", "v4", "--puzzle-split", "holdout", "--max-puzzles", "2",
                "--configs", "M4", "--num-games", "2", "--output-dir", directory,
            ]
            with patch.object(GomokuHarnessEngine, "choose_move_for_objective", autospec=True,
                              side_effect=fail_second_puzzle) as puzzle_runner:
                with patch("src.arena.evaluator.run_match", side_effect=fail_second_game) as game_runner:
                    self.assertEqual(run.main(args), 1)

            report = json.loads((Path(directory) / "ablation_report.json").read_text())
            root = Path(report["run_dir"])
            entry = report["results"]["M4"]
            self.assertEqual(report["status"], "incomplete")
            self.assertEqual(entry["puzzles"]["api_errors"], 1)
            self.assertEqual(entry["puzzles"]["completed"], 1)
            self.assertEqual(entry["arena"]["total_games"], 1)
            game, = entry["arena"]["game_summaries"]
            self.assertTrue(all((root / filename).is_file() for filename in game["files"].values()))
            self.assertEqual([failure["stage"] for failure in entry["errors"]], ["puzzles", "arena"])

    def test_invalid_inputs_exit_before_creating_output(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "results"
            args = ["--mode", "ablation", "--mock", "--output-dir", str(output)]
            for invalid_args, message in (
                (["--skill-dir", str(output)], "is not a directory"),
                (["--skill-dir", directory], "contains no Markdown cards"),
                (["--benchmark", "v4", "--puzzle-split", "holdout", "--puzzle-id", "diag_01"], "outside the selected split"),
            ):
                with self.subTest(invalid_args=invalid_args), redirect_stderr(io.StringIO()) as errors:
                    self.assertEqual(run.main([*args, *invalid_args]), 2)
                    self.assertIn(message, errors.getvalue())
                    self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
