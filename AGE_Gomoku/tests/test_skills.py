"""Unit tests for Dynamic Skill Library, Context Router, and 30-Puzzle Benchmark.

Member B 单元测试套件：
1. 验证 6 张战术技能卡的加载、frontmatter 解析、落盘改写与原子快照/回滚；
2. 验证 SkillRouter 在 dynamic / all / none 三种模式及多类局面下的精准路由；
3. 对 30 道 15×15 无禁手五子棋战术谜题执行逐题棋盘回放与严格数学/几何验证；
4. 使用离线 Mock 决策器验证 `evaluate_puzzles` 的串行/并发评测、分类统计与 Token 汇总。
"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Tuple

from benchmarks.puzzles.puzzle_runner import (
    DEFAULT_PUZZLES_PATH,
    board_candidates,
    coord_to_xy,
    evaluate_puzzles,
    find_fork_points,
    load_puzzles,
    replay_board,
    verify_all_puzzles,
    verify_puzzle,
)
from src.common.schemas import BoardContext, PuzzleCase, SkillDoc, ThreatSummary, TurnTrace
from src.skills.loader import SkillLibrary, parse_skill_markdown
from src.skills.router import SkillRouter

__author__ = "Member B (Skills & Tactical Puzzles)"

EXPECTED_SKILL_IDS = {
    "opening_center",
    "urgent_defense",
    "fork_attack",
    "vcf_probe",
    "tempo_control",
    "diagonal_awareness",
}

EXPECTED_CATEGORIES = {
    "diagonal_defense",
    "jump_threat_defense",
    "fork_creation",
    "counter_attack_vs_defense",
    "midgame_tempo",
}


def _make_board_context(
    moves_labels: List[str],
    threats: ThreatSummary,
    side: int = 1,
) -> BoardContext:
    board = replay_board(moves_labels)
    opts = board_candidates(board)
    return BoardContext(
        board_size=15,
        board_matrix=board.board,
        moves=list(board.moves),
        side=side,
        last_move=moves_labels[-1] if moves_labels else None,
        candidates=opts,
        focus_candidates=opts[:10],
        board_ascii="",
        ray_views="",
        threats=threats,
    )


class TestSkillLibrary(unittest.TestCase):
    def test_load_all_six_builtin_skills(self) -> None:
        lib = SkillLibrary()
        skills = lib.load_all()
        self.assertEqual(set(skills.keys()), EXPECTED_SKILL_IDS)
        for skill_id, doc in skills.items():
            self.assertIsInstance(doc, SkillDoc)
            self.assertEqual(doc.skill_id, skill_id)
            self.assertTrue(doc.title)
            self.assertTrue(doc.version)
            self.assertTrue(len(doc.triggers) >= 2)
            self.assertTrue(150 <= len(doc.content) <= 600, f"{skill_id} length={len(doc.content)}")
            self.assertTrue(Path(doc.file_path).exists())
            self.assertEqual(lib.get(skill_id), doc)
        self.assertIsNone(lib.get("nonexistent_skill"))

    def test_parse_multiline_yaml_triggers(self) -> None:
        raw = """---
id: demo_skill
title: "示例技能"
version: '2.1'
triggers:
  - attack
  - vcf
priority: 88
---
正文内容第一行。
"""
        doc = parse_skill_markdown(raw)
        self.assertEqual(doc.skill_id, "demo_skill")
        self.assertEqual(doc.title, "示例技能")
        self.assertEqual(doc.version, "2.1")
        self.assertEqual(doc.triggers, ["attack", "vcf"])
        self.assertEqual(doc.priority, 88)
        self.assertEqual(doc.content, "正文内容第一行。")

    def test_save_snapshot_and_atomic_restore(self) -> None:
        src_lib = SkillLibrary()
        with tempfile.TemporaryDirectory() as tmpdir:
            shutil.copytree(src_lib.library_dir, Path(tmpdir) / "library")
            work_dir = Path(tmpdir) / "library"
            lib = SkillLibrary(str(work_dir))

            snap = lib.snapshot()
            self.assertEqual(len(snap), 6)
            orig_doc = lib.get("urgent_defense")
            assert orig_doc is not None
            orig_content = orig_doc.content
            orig_version = orig_doc.version

            # Simulate RSI mutation + stray file creation
            updated = lib.save_skill_content(
                "urgent_defense",
                "## RSI 更新规则\n新增跳四与双三优先拦截条目。",
                new_version="1.1",
            )
            self.assertEqual(updated.version, "1.1")
            self.assertIn("RSI 更新规则", updated.content)

            reloaded = lib.reload()
            self.assertEqual(reloaded["urgent_defense"].version, "1.1")
            self.assertIn("RSI 更新规则", reloaded["urgent_defense"].content)

            stray_file = work_dir / "temp_extra_skill.md"
            stray_file.write_text("---\nid: temp_extra_skill\ntitle: Extra\n---\nExtra body\n", encoding="utf-8")
            self.assertTrue(stray_file.exists())

            # Unknown skill raises KeyError
            with self.assertRaises(KeyError):
                lib.save_skill_content("unknown_id", "content")

            # Atomic rollback restores exact original state and removes stray file
            lib.restore(snap)
            self.assertFalse(stray_file.exists())
            restored = lib.get("urgent_defense")
            assert restored is not None
            self.assertEqual(restored.version, orig_version)
            self.assertEqual(restored.content, orig_content)
            self.assertEqual(set(lib.load_all().keys()), EXPECTED_SKILL_IDS)


class TestSkillRouter(unittest.TestCase):
    def setUp(self) -> None:
        self.lib = SkillLibrary()

    def test_invalid_router_args(self) -> None:
        with self.assertRaises(ValueError):
            SkillRouter(self.lib, mode="invalid_mode")
        with self.assertRaises(ValueError):
            SkillRouter(self.lib, mode="dynamic", max_skills=-1)

    def test_mode_none_and_all(self) -> None:
        ctx = _make_board_context(["H8", "I9"], ThreatSummary(phase="opening"), side=1)

        none_router = SkillRouter(self.lib, mode="none", max_skills=2)
        inj_none = none_router.route(ctx)
        self.assertEqual(inj_none.selected_ids, [])
        self.assertEqual(inj_none.prompt_text, "")

        all_router = SkillRouter(self.lib, mode="all", max_skills=2)
        inj_all = all_router.route(ctx)
        self.assertEqual(len(inj_all.selected_ids), 6)
        self.assertEqual(set(inj_all.selected_ids), EXPECTED_SKILL_IDS)

        dyn_router = SkillRouter(self.lib, mode="dynamic", max_skills=2)
        inj_dyn = dyn_router.route(ctx)
        self.assertEqual(len(inj_dyn.selected_ids), 2)
        self.assertLess(len(inj_dyn.prompt_text), len(inj_all.prompt_text))

    def test_dynamic_routing_opening(self) -> None:
        router = SkillRouter(self.lib, mode="dynamic", max_skills=2)
        ctx = _make_board_context(["H8", "I9", "G7"], ThreatSummary(phase="opening"), side=-1)
        inj = router.route(ctx)
        self.assertEqual(len(inj.selected_ids), 2)
        self.assertEqual(inj.selected_ids[0], "opening_center")

    def test_dynamic_routing_urgent_diagonal_jump_defense(self) -> None:
        router = SkillRouter(self.lib, mode="dynamic", max_skills=2)
        # Diagonal jump-four position from diag_05
        moves = ["H7", "H8", "G8", "F6", "I7", "I9", "F8", "E5", "J6", "G9"]
        threats = ThreatSummary(
            opp_win_moves=["G7"],
            opp_rush_fours=["G7"],
            phase="urgent_defense",
        )
        ctx = _make_board_context(moves, threats, side=1)
        inj = router.route(ctx)
        self.assertEqual(inj.selected_ids[0], "urgent_defense")
        self.assertIn("diagonal_awareness", inj.selected_ids)

    def test_dynamic_routing_fork_attack(self) -> None:
        router = SkillRouter(self.lib, mode="dynamic", max_skills=2)
        moves = ["G8", "G7", "F8", "I7", "H7", "G9", "H6", "I9"]
        threats = ThreatSummary(
            my_fork_points=["H8"],
            my_open_threes=["H8"],
            phase="attack",
        )
        ctx = _make_board_context(moves, threats, side=1)
        inj = router.route(ctx)
        self.assertIn("fork_attack", inj.selected_ids)

    def test_dynamic_routing_vcf_attack(self) -> None:
        router = SkillRouter(self.lib, mode="dynamic", max_skills=2)
        moves = ["H8", "E8", "G8", "K6", "F8", "K7", "I8", "K8", "K4", "K5"]
        threats = ThreatSummary(
            my_win_moves=["J8"],
            my_rush_fours=["J8"],
            phase="attack",
        )
        ctx = _make_board_context(moves, threats, side=1)
        inj = router.route(ctx)
        self.assertIn("vcf_probe", inj.selected_ids)

    def test_dynamic_routing_balanced_midgame_tempo(self) -> None:
        router = SkillRouter(self.lib, mode="dynamic", max_skills=2)
        moves = ["H9", "H8", "G10", "G8", "F7", "I7", "K10", "I6", "F9", "E11"]
        threats = ThreatSummary(phase="midgame")
        ctx = _make_board_context(moves, threats, side=1)
        inj = router.route(ctx)
        self.assertIn("tempo_control", inj.selected_ids)

    def test_router_sees_live_rsi_edits(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            shutil.copytree(self.lib.library_dir, Path(tmpdir) / "library")
            lib = SkillLibrary(str(Path(tmpdir) / "library"))
            router = SkillRouter(lib, mode="dynamic", max_skills=2)
            snap = lib.snapshot()

            ctx = _make_board_context(["H8", "I9"], ThreatSummary(phase="opening"), side=1)
            lib.save_skill_content("opening_center", "RSI_MARKER_V2", new_version="2.0")
            inj_after = router.route(ctx)
            self.assertIn("RSI_MARKER_V2", inj_after.prompt_text)

            lib.restore(snap)
            inj_restored = router.route(ctx)
            self.assertNotIn("RSI_MARKER_V2", inj_restored.prompt_text)


class TestThirtyTacticalPuzzles(unittest.TestCase):
    def test_suite_structure_and_balance(self) -> None:
        self.assertTrue(DEFAULT_PUZZLES_PATH.exists())
        puzzles = load_puzzles()
        self.assertEqual(len(puzzles), 30)

        ids = [p.puzzle_id for p in puzzles]
        self.assertEqual(len(set(ids)), 30, "Puzzle IDs must be unique")

        counts: Dict[str, int] = {}
        black_count = 0
        white_count = 0
        for p in puzzles:
            self.assertIsInstance(p, PuzzleCase)
            counts[p.category] = counts.get(p.category, 0) + 1
            if p.side_to_move == 1:
                black_count += 1
            elif p.side_to_move == -1:
                white_count += 1
            else:
                self.fail(f"Invalid side_to_move for {p.puzzle_id}: {p.side_to_move}")

        self.assertEqual(set(counts.keys()), EXPECTED_CATEGORIES)
        for cat, cnt in counts.items():
            self.assertEqual(cnt, 6, f"Category {cat} should have exactly 6 puzzles, got {cnt}")
        self.assertEqual(black_count, 15)
        self.assertEqual(white_count, 15)

    def test_all_30_puzzles_mathematically_verified(self) -> None:
        puzzles = load_puzzles()
        summaries = verify_all_puzzles(puzzles)
        self.assertEqual(len(summaries), 30)
        for s in summaries:
            self.assertTrue(s["verified"])

        # Extra strictness check: every midgame_tempo puzzle has a unique opponent fork point matching best_moves
        for p in puzzles:
            if p.category == "midgame_tempo":
                b = replay_board(p.moves)
                opp_forks = find_fork_points(b.board, -p.side_to_move)
                self.assertEqual(opp_forks, p.best_moves, f"{p.puzzle_id} opp_forks={opp_forks}")

    def test_evaluate_puzzles_oracle_serial_and_parallel(self) -> None:
        puzzles = load_puzzles()
        answer_map: Dict[Tuple[Tuple[int, int], ...], str] = {}
        for p in puzzles:
            key = tuple(coord_to_xy(m) for m in p.moves)
            answer_map[key] = p.best_moves[0]

        def oracle_choose(board: Any, options: List[str]) -> Tuple[str, TurnTrace]:
            mv = answer_map[tuple(board.moves)]
            trace = TurnTrace(
                turn=len(board.moves) + 1,
                side="X" if board.now_playing == 1 else "O",
                active_skills=["urgent_defense"],
                final_move=mv,
                rationale="mock oracle",
                api_calls=1,
                prompt_tokens=120,
                completion_tokens=30,
                latency_ms=5,
            )
            return mv, trace

        report_serial = evaluate_puzzles(oracle_choose, puzzles=puzzles, max_workers=1)
        report_parallel = evaluate_puzzles(oracle_choose, puzzles=puzzles, max_workers=4)

        for report in (report_serial, report_parallel):
            self.assertEqual(report["total"], 30)
            self.assertEqual(report["exact_hits"], 30)
            self.assertEqual(report["acceptable_hits"], 30)
            self.assertEqual(report["accuracy"], 1.0)
            self.assertEqual(report["acceptable_accuracy"], 1.0)
            self.assertEqual(report["failed_puzzles"], [])
            self.assertEqual(report["token_usage"]["prompt_tokens"], 3600)
            self.assertEqual(report["token_usage"]["completion_tokens"], 900)
            self.assertEqual(report["token_usage"]["total_tokens"], 4500)
            self.assertEqual(report["token_usage"]["api_calls"], 30)
            self.assertEqual(set(report["by_category"].keys()), EXPECTED_CATEGORIES)
            for cat_stat in report["by_category"].values():
                self.assertEqual(cat_stat["accuracy"], 1.0)

        self.assertEqual(
            [r["puzzle_id"] for r in report_serial["results"]],
            [r["puzzle_id"] for r in report_parallel["results"]],
        )

    def test_evaluate_puzzles_agent_object_and_failures(self) -> None:
        puzzles = load_puzzles()[:5]

        class DummyAgent:
            def __init__(self) -> None:
                self.last_trace = None

            def choose_move(self, board: Any, options: List[str]) -> str:
                mv = options[0]
                self.last_trace = TurnTrace(
                    turn=len(board.moves) + 1,
                    side="X" if board.now_playing == 1 else "O",
                    final_move=mv,
                    prompt_tokens=50,
                    completion_tokens=10,
                    api_calls=1,
                )
                return mv

        agent = DummyAgent()
        report = evaluate_puzzles(agent, puzzles=puzzles, max_workers=1)
        self.assertEqual(report["total"], 5)
        self.assertEqual(report["token_usage"]["total_tokens"], 300)
        self.assertEqual(len(report["failed_puzzles"]), 5 - report["exact_hits"])


if __name__ == "__main__":
    unittest.main()
