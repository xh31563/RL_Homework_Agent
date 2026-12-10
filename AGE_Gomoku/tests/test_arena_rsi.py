"""Unit and integration tests for Member D modules: Arena, Gated RSI Evolution, and HTML Replay Viz.

覆盖范围（全离线零网络调用，纯 Python 3.9 标准库）：
1. PurePythonMCTSOpponent（无 numpy 的 UCB1 MCTS 搜索、一步必胜/必防保护）
2. RandomAdjacentOpponent / RuleGreedyOpponent / BaselineOption3HarnessOpponent / HumanCLIOpponent
3. run_match（含课程棋盘文本日志导出）与 run_series（黑白换边统计）
4. RSIEvolutionLoop 的 Promote（升级生效）与 Rollback（回滚 + 失败归档）双路径验证
5. export_game_html 自包含交互式复盘网页生成与安全性校验
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.arena.evaluator import _create_board, _get_candidates, run_match, run_series
from src.arena.opponents import (
    BaselineOption3HarnessOpponent,
    HumanCLIOpponent,
    PurePythonMCTSOpponent,
    RandomAdjacentOpponent,
    RuleGreedyOpponent,
    label_to_coord,
)
from src.common.schemas import GameRecord, PuzzleCase, SkillDoc, TurnTrace
from src.evolution.evolver import SkillEvolver
from src.evolution.rsi_loop import RSIEvolutionLoop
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


class _SandboxSkillLibrary:
    """Minimal self-contained SkillLibrary mirror for testing RSI even independently of Member B's disk files."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)
        self._docs: Dict[str, SkillDoc] = {}
        self._init_default_skills()

    def _init_default_skills(self) -> None:
        initial = {
            "diagonal_awareness": (
                "1.0",
                80,
                ["diagonal_defense"],
                "Diagonal Threat Awareness",
                "Check diagonal rays for open threes and jump threes.",
            ),
            "urgent_defense": (
                "1.0",
                95,
                ["urgent_defense"],
                "Urgent Defense Protocol",
                "Always block immediate open fours and five-in-a-row threats.",
            ),
        }
        for sid, (ver, prio, trigs, title, body) in initial.items():
            p = self.directory / f"{sid}.md"
            raw = f"---\nskill_id: {sid}\ntitle: {title}\nversion: {ver}\npriority: {prio}\ntriggers: {trigs}\n---\n{body}\n"
            p.write_text(raw, encoding="utf-8")
            self._docs[sid] = SkillDoc(
                skill_id=sid,
                title=title,
                version=ver,
                triggers=list(trigs),
                priority=prio,
                content=body,
                file_path=str(p),
            )

    def list_skills(self) -> List[SkillDoc]:
        return sorted(self._docs.values(), key=lambda s: (-s.priority, s.skill_id))

    def get(self, skill_id: str) -> SkillDoc:
        return self._docs[skill_id]

    def save_skill_content(self, skill_id: str, new_content: str, new_version: str = None) -> SkillDoc:
        doc = self._docs[skill_id]
        ver = new_version or doc.version
        raw = (
            f"---\nskill_id: {doc.skill_id}\ntitle: {doc.title}\nversion: {ver}\n"
            f"priority: {doc.priority}\ntriggers: {doc.triggers}\n---\n{new_content}\n"
        )
        Path(doc.file_path).write_text(raw, encoding="utf-8")
        updated = SkillDoc(
            skill_id=doc.skill_id,
            title=doc.title,
            version=ver,
            triggers=list(doc.triggers),
            priority=doc.priority,
            content=new_content,
            file_path=doc.file_path,
        )
        self._docs[skill_id] = updated
        return updated

    def snapshot(self) -> Dict[str, str]:
        return {p.name: p.read_text(encoding="utf-8") for p in self.directory.glob("*.md")}

    def restore(self, snap: Dict[str, str]) -> None:
        for existing in list(self.directory.glob("*.md")):
            if existing.name not in snap:
                existing.unlink()
        for name, raw in snap.items():
            p = self.directory / name
            p.write_text(raw, encoding="utf-8")
            sid = name[:-3]
            # Parse version and body back cleanly
            parts = raw.split("---\n", 2)
            header = parts[1] if len(parts) >= 3 else ""
            body = parts[2].strip() if len(parts) >= 3 else raw.strip()
            ver = "1.0"
            for line in header.splitlines():
                if line.startswith("version:"):
                    ver = line.split(":", 1)[1].strip()
            old = self._docs[sid]
            self._docs[sid] = SkillDoc(
                skill_id=old.skill_id,
                title=old.title,
                version=ver,
                triggers=list(old.triggers),
                priority=old.priority,
                content=body,
                file_path=str(p),
            )


class _StubMemoryStore:
    def summarize_frequent_failures(self, limit: int = 10) -> Dict[str, Any]:
        return {
            "total_cases": 2,
            "top_threat_tags": [{"tag": "diagonal_open_three", "count": 2}],
            "recent_lessons": [
                {
                    "case_id": "mc_01",
                    "lesson_rule": "Scan diagonal jump-three threats before making quiet developing moves.",
                }
            ],
            "summary_text": "2 recurring diagonal defense misses.",
        }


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


class TestRSIEvolutionPromoteAndRollback(unittest.TestCase):
    """Verify both Promote (accepted) and Rollback (rejected + archived) paths of RSIEvolutionLoop."""

    def _sample_puzzles(self) -> List[PuzzleCase]:
        return [
            PuzzleCase(
                puzzle_id="P01",
                category="diagonal_defense",
                description="Block diagonal open three",
                moves=["H8", "G7", "I9", "F6", "J10"],
                side_to_move=-1,
                best_moves=["K11"],
                acceptable_moves=["G7"],
            ),
            PuzzleCase(
                puzzle_id="P02",
                category="diagonal_defense",
                description="Block second diagonal threat",
                moves=["H8", "H7", "I9", "I7", "J10"],
                side_to_move=-1,
                best_moves=["K11"],
            ),
        ]

    def test_rsi_promote_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            lib = _SandboxSkillLibrary(tmp_path / "skills")
            mem = _StubMemoryStore()
            evolver = SkillEvolver(llm_client=_StubLLMClient(mock_mode=True), skill_library=lib)
            puzzles = self._sample_puzzles()

            # Synthetic evaluator: improves from 0.5 -> 1.0 once diagonal_awareness contains RSI Refinement
            def fake_eval(_engine: Any, puzzles: List[PuzzleCase]) -> Dict[str, Any]:
                doc = lib.get("diagonal_awareness")
                improved = "RSI Refinement" in doc.content
                if improved:
                    return {
                        "total": 2,
                        "exact_hits": 2,
                        "acceptable_hits": 2,
                        "accuracy": 1.0,
                        "acceptable_accuracy": 1.0,
                        "failed_puzzles": [],
                    }
                return {
                    "total": 2,
                    "exact_hits": 1,
                    "acceptable_hits": 1,
                    "accuracy": 0.5,
                    "acceptable_accuracy": 0.5,
                    "failed_puzzles": [
                        {
                            "puzzle_id": "P01",
                            "category": "diagonal_defense",
                            "description": "Block diagonal open three",
                            "predicted_move": "G8",
                            "best_moves": ["K11"],
                        }
                    ],
                }

            loop = RSIEvolutionLoop(
                engine_factory=lambda: object(),
                skill_library=lib,
                memory_store=mem,
                puzzles=puzzles,
                evolver=evolver,
                output_dir=str(tmp_path / "rsi_out"),
                puzzle_evaluator=fake_eval,
            )
            hist = loop.run(num_generations=1)
            self.assertEqual(hist["accepted_count"], 1)
            self.assertEqual(hist["rejected_count"], 0)
            self.assertGreater(hist["final_score"], hist["baseline_score"])
            self.assertEqual(hist["generations"][0]["status"], "accepted")
            self.assertIn("RSI Refinement", lib.get("diagonal_awareness").content)
            self.assertEqual(lib.get("diagonal_awareness").version, "1.1")
            self.assertTrue((tmp_path / "rsi_out" / "evolution_history.json").exists())
            self.assertTrue(Path(hist["generations"][0]["archive_path"]).exists())

    def test_rsi_rollback_and_archive_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            lib = _SandboxSkillLibrary(tmp_path / "skills")
            original_content = lib.get("diagonal_awareness").content
            original_version = lib.get("diagonal_awareness").version
            mem = _StubMemoryStore()
            evolver = SkillEvolver(llm_client=_StubLLMClient(mock_mode=True), skill_library=lib)
            puzzles = self._sample_puzzles()

            # Synthetic evaluator: REGRESSES from 0.5 -> 0.0 when RSI Refinement is added
            def regressing_eval(_engine: Any, puzzles: List[PuzzleCase]) -> Dict[str, Any]:
                doc = lib.get("diagonal_awareness")
                mutated = "RSI Refinement" in doc.content
                acc = 0.0 if mutated else 0.5
                return {
                    "total": 2,
                    "exact_hits": 0 if mutated else 1,
                    "acceptable_hits": 0 if mutated else 1,
                    "accuracy": acc,
                    "acceptable_accuracy": acc,
                    "failed_puzzles": [
                        {
                            "puzzle_id": "P01",
                            "category": "diagonal_defense",
                            "description": "Block diagonal open three",
                            "predicted_move": "G8",
                            "best_moves": ["K11"],
                        }
                    ],
                }

            loop = RSIEvolutionLoop(
                engine_factory=lambda: object(),
                skill_library=lib,
                memory_store=mem,
                puzzles=puzzles,
                evolver=evolver,
                output_dir=str(tmp_path / "rsi_rollback_out"),
                puzzle_evaluator=regressing_eval,
            )
            hist = loop.run(num_generations=1)
            self.assertEqual(hist["accepted_count"], 0)
            self.assertEqual(hist["rejected_count"], 1)
            self.assertEqual(hist["final_score"], hist["baseline_score"])
            gen1 = hist["generations"][0]
            self.assertEqual(gen1["status"], "rejected")
            self.assertLess(gen1["delta"], 0.0)
            self.assertIn("Regression detected", gen1["failure_analysis"])

            # Verify Skill file on disk was cleanly rolled back!
            self.assertEqual(lib.get("diagonal_awareness").content, original_content)
            self.assertEqual(lib.get("diagonal_awareness").version, original_version)
            self.assertTrue(Path(gen1["archive_path"]).exists())
            archived = json.loads(Path(gen1["archive_path"]).read_text(encoding="utf-8"))
            self.assertEqual(archived["status"], "rejected")

    def test_evolver_routes_member_c_blunder_critic_tags(self) -> None:
        from src.skills.loader import SkillLibrary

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


if __name__ == "__main__":
    unittest.main()
