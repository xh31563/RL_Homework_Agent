"""Rigorous unit tests for Member C's D4-Symmetric Episodic Memory & Blunder Critic.

Tests covered (100% offline, Python 3.9 stdlib only):
1. Mathematical D4 group identity & patch cell equivalence across 100 random boards
   and all 8 symmetries (including edge/corner boundaries '#' and perspective flips).
2. Patch similarity properties (no empty-cell inflation, color-inversion penalty,
   tolerance to distant noise stones).
3. End-to-end D4 rotation & reflection transfer test: store a blunder learned in
   the top-left diagonal, rotate/mirror it to the bottom-right anti-diagonal (and all
   8 symmetries), verify EpisodicMemoryStore.retrieve() hits and maps exact global
   warning & recommendation coordinates.
4. Retrograde blunder localization (pinpointing root open-three blunder t* instead of
   already-dead endgame turn, plus missed_win and missed_block_four).
5. Mock LLM reflection (`use_reflect_model=True`), fallback resilience, JSON
   persistence round-trip, deduplication, and `summarize_frequent_failures()`.
"""
from __future__ import annotations

import os
import random
import sys
import tempfile
import unittest
from typing import Any, Dict, List, Tuple

# Ensure AGE_Gomoku root is on sys.path for direct unittest discovery
_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from src.common.schemas import BoardContext, GameRecord, MemoryCase, ThreatSummary
from src.memory.blunder_critic import BlunderCritic, coord_to_xy, xy_to_coord
from src.memory.store import EpisodicMemoryStore
from src.memory.symmetry_d4 import (
    INVERSE_TRANSFORM_ID,
    apply_transform_patch,
    canonicalize_patch,
    extract_patch,
    flatten_patch,
    inverse_transform_local_coord,
    patch_similarity,
    transform_local_coord,
)

__author__ = "Member C (D4 Memory & Blunder Critic)"


def _make_empty_board(size: int = 15) -> List[List[int]]:
    return [[0 for _ in range(size)] for _ in range(size)]


def _make_board_context(
    board_matrix: List[List[int]],
    side: int,
    last_move: str,
    threats: ThreatSummary = None,
) -> BoardContext:
    size = len(board_matrix)
    moves: List[Tuple[int, int]] = []
    for x in range(size):
        for y in range(size):
            if board_matrix[x][y] != 0:
                moves.append((x, y))
    return BoardContext(
        board_size=size,
        board_matrix=board_matrix,
        moves=moves,
        side=side,
        last_move=last_move,
        candidates=[],
        focus_candidates=[],
        board_ascii="",
        ray_views="",
        threats=threats if threats is not None else ThreatSummary(),
    )


class MockCoreLLMClient:
    """Offline stub matching Member A's exact LLMClient.chat_json signature."""

    def __init__(self) -> None:
        self.calls: List[Dict[str, Any]] = []

    def chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: Dict[str, Any] = None,
        use_reflect_model: bool = False,
        temperature: float = 0.0,
    ) -> Tuple[Dict[str, Any], Dict[str, int]]:
        self.calls.append(
            {
                "system_prompt": system_prompt,
                "user_prompt": user_prompt,
                "schema": schema,
                "use_reflect_model": use_reflect_model,
            }
        )
        return (
            {
                "failure_reason": "Allowed opponent to form an unstoppable open four.",
                "lesson_rule": "Intercept open-three endpoints immediately before playing away.",
                "threat_tags": ["open_three_defense"],
            },
            {"prompt_tokens": 120, "completion_tokens": 35, "total_tokens": 155},
        )


class MockReflectLLMClient:
    """Offline stub LLM client verifying use_reflect_model=True without network calls."""

    def __init__(self, should_fail: bool = False) -> None:
        self.should_fail = should_fail
        self.calls: List[Dict[str, Any]] = []

    def chat_json(
        self,
        messages: List[Dict[str, str]],
        use_reflect_model: bool = False,
    ) -> Dict[str, Any]:
        self.calls.append(
            {"messages": messages, "use_reflect_model": use_reflect_model}
        )
        if self.should_fail:
            raise RuntimeError("Simulated offline LLM failure")
        return {
            "failure_reason": "Ignored opponent live-three diagonal extension.",
            "lesson_rule": "Always block an open three on the diagonal before attacking elsewhere.",
            "threat_tags": ["diagonal_open_three", "urgent_defense"],
        }


class TestSymmetryD4(unittest.TestCase):
    """Mathematical group identities and similarity tests for symmetry_d4.py."""

    def test_d4_group_identity_100_random_boards(self) -> None:
        rng = random.Random(20261205)
        patch_size = 9
        radius = patch_size // 2
        board_size = 15

        for trial in range(100):
            board = _make_empty_board(board_size)
            num_stones = rng.randint(5, 40)
            for _ in range(num_stones):
                x = rng.randrange(board_size)
                y = rng.randrange(board_size)
                board[x][y] = rng.choice((-1, 1))

            # Include both interior and corner/edge focus centers
            if trial % 5 == 0:
                cx = rng.choice((0, 1, 13, 14))
                cy = rng.choice((0, 1, 13, 14))
            else:
                cx = rng.randrange(board_size)
                cy = rng.randrange(board_size)
            side = rng.choice((-1, 1))

            patch = extract_patch(board, (cx, cy), side, patch_size=patch_size)
            base_key, base_t = canonicalize_patch(patch)

            for t in range(8):
                transformed = apply_transform_patch(patch, t)

                # 1. Every local offset satisfies exact forward/inverse identity & cell match
                for dx in range(-radius, radius + 1):
                    for dy in range(-radius, radius + 1):
                        tdx, tdy = transform_local_coord(dx, dy, t)
                        self.assertEqual(
                            inverse_transform_local_coord(tdx, tdy, t),
                            (dx, dy),
                            f"Inverse failed for trial={trial}, t={t}, (dx,dy)=({dx},{dy})",
                        )
                        self.assertEqual(
                            transform_local_coord(
                                *inverse_transform_local_coord(dx, dy, t), t
                            ),
                            (dx, dy),
                        )
                        self.assertEqual(
                            transformed[tdx + radius][tdy + radius],
                            patch[dx + radius][dy + radius],
                            f"Stone mismatch at transformed coord for trial={trial}, t={t}",
                        )

                # 2. Applying inverse patch transform recovers the original patch identically
                recovered = apply_transform_patch(transformed, INVERSE_TRANSFORM_ID[t])
                self.assertEqual(recovered, patch)

                # 3. Every D4 transform of `patch` has the exact same canonical_key
                t_key, _ = canonicalize_patch(transformed)
                self.assertEqual(
                    t_key,
                    base_key,
                    f"Canonical key not D4-invariant for trial={trial}, t={t}",
                )

            # 4. Canonical transform actually produces base_key
            self.assertEqual(
                flatten_patch(apply_transform_patch(patch, base_t)), base_key
            )

    def test_extract_patch_indexing_perspective_and_borders(self) -> None:
        board = _make_empty_board(15)
        # Column A (x=0), Row 1 (y=0) is Black; Column C (x=2), Row 2 (y=1) is White
        board[0][0] = 1
        board[2][1] = -1

        patch_black = extract_patch(board, (1, 1), side=1, patch_size=5)
        r = 2
        # (dx=-1, dy=-1) -> (0, 0) is Black ('M' for Black)
        self.assertEqual(patch_black[r - 1][r - 1], "M")
        # (dx=+1, dy=0) -> (2, 1) is White ('O' for Black)
        self.assertEqual(patch_black[r + 1][r], "O")
        # (dx=-2, dy=0) -> (-1, 1) is out-of-board ('#')
        self.assertEqual(patch_black[r - 2][r], "#")
        # (dx=0, dy=0) -> (1, 1) is empty ('.')
        self.assertEqual(patch_black[r][r], ".")

        # Flipping perspective to White swaps 'M' and 'O'
        patch_white = extract_patch(board, (1, 1), side=-1, patch_size=5)
        self.assertEqual(patch_white[r - 1][r - 1], "O")
        self.assertEqual(patch_white[r + 1][r], "M")
        self.assertEqual(patch_white[r - 2][r], "#")

    def test_patch_similarity_no_empty_inflation_and_noise_tolerance(self) -> None:
        b1 = _make_empty_board(15)
        b2 = _make_empty_board(15)

        # Two completely disjoint 4-stone patterns inside 9x9 around (7, 7)
        for pt in ((6, 7), (7, 7), (8, 7), (7, 8)):
            b1[pt[0]][pt[1]] = 1
        for pt in ((5, 5), (5, 6), (9, 9), (9, 8)):
            b2[pt[0]][pt[1]] = 1

        k1 = flatten_patch(extract_patch(b1, (7, 7), side=1, patch_size=9))
        k2 = flatten_patch(extract_patch(b2, (7, 7), side=1, patch_size=9))
        self.assertEqual(patch_similarity(k1, k1), 1.0)
        self.assertEqual(patch_similarity(k1, k2), 0.0)

        # Adding 1 distant noise stone at (11, 11) -> still high similarity (> 0.85)
        b1_noisy = [list(col) for col in b1]
        b1_noisy[11][11] = -1
        k1_noisy = flatten_patch(extract_patch(b1_noisy, (7, 7), side=1, patch_size=9))
        sim_noisy = patch_similarity(k1, k1_noisy)
        self.assertGreater(sim_noisy, 0.85)
        self.assertLess(sim_noisy, 1.0)

        # Inverting the center stone color ('M' -> 'O') strongly penalizes similarity
        b1_flipped = [list(col) for col in b1]
        b1_flipped[7][7] = -1
        k1_flipped = flatten_patch(extract_patch(b1_flipped, (7, 7), side=1, patch_size=9))
        self.assertLess(patch_similarity(k1, k1_flipped), 0.65)


class TestD4TransferRetrieval(unittest.TestCase):
    """End-to-end rotation/reflection transfer & coordinate mapping tests."""

    def test_end_to_end_top_left_diagonal_to_bottom_right_anti_diagonal(self) -> None:
        # Build an asymmetric blunder pattern in the TOP-LEFT diagonal region (center = (4, 4) / E5)
        # Perspective: White (-1) to move after Black (1) builds a diagonal open three.
        board_tl = _make_empty_board(15)
        center_tl = (4, 4)  # E5
        # Local offsets relative to center_tl:
        # Black ('O' from White's perspective): (-1, -1), (0, 0), (1, 1) -> diagonal open three
        # White ('M' from White's perspective): (-1, 1), (0, -2) -> asymmetric stones breaking symmetry
        local_stones = [
            ((-1, -1), 1),
            ((0, 0), 1),
            ((1, 1), 1),
            ((-1, 1), -1),
            ((0, -2), -1),
        ]
        for (dx, dy), color in local_stones:
            board_tl[center_tl[0] + dx][center_tl[1] + dy] = color

        # Bad move was playing passively at local offset (2, -1) -> (6, 3) = G4
        # Better move was blocking the diagonal open three at local offset (2, 2) -> (6, 6) = G7
        bad_local_orig = (2, -1)
        better_local_orig = (2, 2)

        patch_tl = extract_patch(board_tl, center_tl, side=-1, patch_size=9)
        canon_key, t_store = canonicalize_patch(patch_tl)

        case = MemoryCase(
            case_id="case_diag_001",
            game_id="game_diag",
            turn=6,
            canonical_key=canon_key,
            patch_size=9,
            threat_tags=["missed_block_open_three", "urgent_defense"],
            bad_move_local=transform_local_coord(
                bad_local_orig[0], bad_local_orig[1], t_store
            ),
            better_move_local=transform_local_coord(
                better_local_orig[0], better_local_orig[1], t_store
            ),
            failure_reason="Failed to block opponent's diagonal open three.",
            lesson_rule="Block opponent diagonal open threes immediately.",
            created_at="2026-12-05T08:00:00Z",
        )

        store = EpisodicMemoryStore(store_path=None, patch_size=9)
        self.assertEqual(store.add_cases([case]), 1)

        # Now place the pattern in the BOTTOM-RIGHT region (center = (10, 10) / K11)
        # under ALL 8 D4 symmetries (including t=1 rot90 & t=4 flip-x which turn main
        # diagonal (-1,-1)-(0,0)-(1,1) into anti-diagonal (-1,1)-(0,0)-(1,-1)!).
        center_br = (10, 10)  # K11
        for sym_t in range(8):
            board_br = _make_empty_board(15)
            for (dx, dy), color in local_stones:
                rdx, rdy = transform_local_coord(dx, dy, sym_t)
                board_br[center_br[0] + rdx][center_br[1] + rdy] = color

            expected_bad_dx, expected_bad_dy = transform_local_coord(
                bad_local_orig[0], bad_local_orig[1], sym_t
            )
            expected_better_dx, expected_better_dy = transform_local_coord(
                better_local_orig[0], better_local_orig[1], sym_t
            )
            expected_bad_coord = xy_to_coord(
                center_br[0] + expected_bad_dx, center_br[1] + expected_bad_dy
            )
            expected_better_coord = xy_to_coord(
                center_br[0] + expected_better_dx, center_br[1] + expected_better_dy
            )

            ctx = _make_board_context(
                board_matrix=board_br,
                side=-1,
                last_move=xy_to_coord(center_br[0], center_br[1]),
                threats=ThreatSummary(
                    opp_open_fours=[expected_better_coord],
                    phase="urgent_defense",
                ),
            )
            hint = store.retrieve(ctx, top_k=2, min_similarity=0.65)
            self.assertIn(
                "case_diag_001",
                hint.matched_case_ids,
                f"Failed to retrieve stored diagonal blunder under D4 sym_t={sym_t}",
            )
            self.assertTrue(hint.mapped_warnings)
            combined_warning = " | ".join(hint.mapped_warnings)
            self.assertIn(
                f"AVOID {expected_bad_coord}",
                combined_warning,
                f"sym_t={sym_t}: expected AVOID {expected_bad_coord} in {combined_warning}",
            )
            self.assertIn(
                f"CONSIDER {expected_better_coord}",
                combined_warning,
                f"sym_t={sym_t}: expected CONSIDER {expected_better_coord} in {combined_warning}",
            )
            self.assertIn(expected_bad_coord, hint.prompt_text)
            self.assertIn(expected_better_coord, hint.prompt_text)

    def test_approximate_transfer_with_distant_noise_and_corner_bounds(self) -> None:
        # Store asymmetric pattern centered at (7, 7)
        board = _make_empty_board(15)
        center = (7, 7)
        stones = [((-1, 0), 1), ((0, 0), 1), ((1, 0), 1), ((0, 1), -1), ((-1, -2), -1)]
        for (dx, dy), color in stones:
            board[center[0] + dx][center[1] + dy] = color

        patch = extract_patch(board, center, side=-1, patch_size=9)
        canon_key, t_store = canonicalize_patch(patch)
        case = MemoryCase(
            case_id="case_approx_002",
            game_id="game_approx",
            turn=8,
            canonical_key=canon_key,
            patch_size=9,
            threat_tags=["missed_block_open_three"],
            bad_move_local=transform_local_coord(3, -3, t_store),
            better_move_local=transform_local_coord(2, 0, t_store),
            failure_reason="Missed blocking horizontal open three.",
            lesson_rule="Block live threes promptly.",
        )

        store = EpisodicMemoryStore(patch_size=9)
        store.add_cases([case])

        # Rotate 90 deg (t=1), move to (9, 6), and add a distant noise stone at local (-4, 4)
        board_q = _make_empty_board(15)
        c_q = (9, 6)
        for (dx, dy), color in stones:
            rdx, rdy = transform_local_coord(dx, dy, 1)
            board_q[c_q[0] + rdx][c_q[1] + rdy] = color
        board_q[c_q[0] - 4][c_q[1] + 4] = 1  # unrelated distant noise stone

        exp_better = xy_to_coord(c_q[0] + 0, c_q[1] + 2)  # (2, 0) rot90 -> (0, 2)
        ctx = _make_board_context(
            board_matrix=board_q,
            side=-1,
            last_move=xy_to_coord(c_q[0], c_q[1]),
        )
        hint = store.retrieve(ctx, top_k=2, min_similarity=0.65)
        self.assertIn("case_approx_002", hint.matched_case_ids)
        self.assertIn(f"CONSIDER {exp_better}", hint.mapped_warnings[0])

        # Verify out-of-bounds bad_move_local never crashes and skips off-board coord safely
        case_oob = MemoryCase(
            case_id="case_oob_003",
            game_id="game_oob",
            turn=4,
            canonical_key=canon_key,
            patch_size=9,
            threat_tags=["missed_block_open_three"],
            bad_move_local=transform_local_coord(-12, -12, t_store),  # maps off-board
            better_move_local=transform_local_coord(2, 0, t_store),
            failure_reason="Played irrelevant distant move.",
            lesson_rule="Stay local to active threats.",
        )
        store_oob = EpisodicMemoryStore(patch_size=9)
        store_oob.add_cases([case_oob])
        hint_oob = store_oob.retrieve(ctx, top_k=1, min_similarity=0.65)
        self.assertIn("case_oob_003", hint_oob.matched_case_ids)
        self.assertIn(f"CONSIDER {exp_better}", hint_oob.mapped_warnings[0])
        self.assertNotIn("AVOID", hint_oob.mapped_warnings[0])


class TestBlunderCriticAndPersistence(unittest.TestCase):
    """Retrograde blunder localization, mock LLM reflection, and store persistence tests."""

    def test_locate_retrograde_root_blunder_open_three(self) -> None:
        # Turn 1 (B): H8
        # Turn 2 (W): H7
        # Turn 3 (B): I8
        # Turn 4 (W): I7
        # Turn 5 (B): J8   <- Black creates open three H8-I8-J8 (G8/K8 make open four)
        # Turn 6 (W): B2   <- ROOT BLUNDER t*=6! White plays passively far away
        # Turn 7 (B): K8   <- Black makes unstoppable open four H8-I8-J8-K8
        # Turn 8 (W): G8   <- Already forced loss (Black wins at L8 regardless)
        # Turn 9 (B): L8   <- Black wins 5-in-a-row!
        record = GameRecord(
            game_id="g_open3_01",
            black_agent="baseline",
            white_agent="agent_v0",
            winner=1,
            total_moves=9,
            moves=["H8", "H7", "I8", "I7", "J8", "B2", "K8", "G8", "L8"],
        )

        critic = BlunderCritic(llm_client=None, patch_size=9)
        blunders = critic.locate_blunder_turns(record, top_k=2)
        self.assertGreaterEqual(len(blunders), 1)

        top_blunder = blunders[0]
        self.assertEqual(top_blunder["turn"], 6)
        self.assertEqual(top_blunder["side"], -1)
        self.assertEqual(top_blunder["played_move"], "B2")
        self.assertIn(top_blunder["recommended_move"], ("G8", "K8"))
        self.assertIn("missed_block_open_three", top_blunder["threat_tags"])

        # Extract MemoryCase offline and verify end-to-end retrieval on a rotated position
        cases = critic.reflect_and_extract(record, top_k=1)
        self.assertEqual(len(cases), 1)
        mc = cases[0]
        self.assertEqual(mc.game_id, "g_open3_01")
        self.assertEqual(mc.turn, 6)
        self.assertIsNotNone(mc.better_move_local)
        self.assertIn("missed_block_open_three", mc.threat_tags)
        self.assertTrue(mc.failure_reason)
        self.assertTrue(mc.lesson_rule)

    def test_locate_missed_win_and_missed_block_four(self) -> None:
        # Scenario A: White misses an immediate 5-in-a-row win at L7 on Turn 8
        record_win = GameRecord(
            game_id="g_miss_win",
            black_agent="b",
            white_agent="w",
            winner=1,
            total_moves=9,
            moves=["H8", "H7", "I8", "I7", "J8", "J7", "K8", "K7", "L8"],
        )
        # Wait: on Turn 8 White played K7 (making 4-in-a-row) instead of blocking L8/G8!
        # Let's construct a clean missed_win where White already had 4-in-a-row before Turn 10:
        record_missed_win = GameRecord(
            game_id="g_miss_win2",
            black_agent="b",
            white_agent="w",
            winner=1,
            total_moves=11,
            moves=[
                "H8", "H6",
                "I8", "I6",
                "J8", "J6",
                "A1", "K6",   # Turn 8 (W): White completes open four H6-I6-J6-K6
                "K8", "B2",   # Turn 9 (B): Black makes 4-in-a-row; Turn 10 (W): White misses G6/L6 win!
                "L8",         # Turn 11 (B): Black wins!
            ],
        )
        critic = BlunderCritic()
        b_win = critic.locate_blunder_turns(record_missed_win, top_k=1)
        self.assertEqual(len(b_win), 1)
        self.assertEqual(b_win[0]["turn"], 10)
        self.assertIn("missed_win", b_win[0]["threat_tags"])
        self.assertIn(b_win[0]["recommended_move"], ("G6", "L6"))

        # Scenario B: White misses blocking a single-spot blocked four (rush four) on Turn 8
        record_block4 = GameRecord(
            game_id="g_miss_blk4",
            black_agent="b",
            white_agent="w",
            winner=1,
            total_moves=9,
            moves=[
                "H8", "G8",   # White blocks left end G8
                "I8", "H6",
                "J8", "I6",
                "K8", "B2",   # Turn 7 (B): Black makes blocked four G8(W)-H8-I8-J8-K8-L8(.); Turn 8 (W) fails to block L8!
                "L8",         # Turn 9 (B): Black wins at L8!
            ],
        )
        b_blk4 = critic.locate_blunder_turns(record_block4, top_k=1)
        self.assertEqual(len(b_blk4), 1)
        self.assertEqual(b_blk4[0]["turn"], 8)
        self.assertEqual(b_blk4[0]["recommended_move"], "L8")
        self.assertIn("missed_block_four", b_blk4[0]["threat_tags"])

    def test_reflect_with_mock_llm_and_failure_fallback(self) -> None:
        record = GameRecord(
            game_id="g_llm_test",
            black_agent="b",
            white_agent="w",
            winner=1,
            total_moves=9,
            moves=["H8", "H7", "I8", "I7", "J8", "B2", "K8", "G8", "L8"],
        )

        # 1. Working mock LLM must be called with use_reflect_model=True
        mock_llm = MockReflectLLMClient(should_fail=False)
        critic = BlunderCritic(llm_client=mock_llm, patch_size=9)
        cases = critic.reflect_and_extract(record, top_k=1)
        self.assertEqual(len(cases), 1)
        self.assertEqual(len(mock_llm.calls), 1)
        self.assertTrue(mock_llm.calls[0]["use_reflect_model"])
        self.assertEqual(
            cases[0].failure_reason, "Ignored opponent live-three diagonal extension."
        )
        self.assertIn("diagonal_open_three", cases[0].threat_tags)

        # 2. Member A's exact LLMClient.chat_json(system_prompt, user_prompt, schema, use_reflect_model=True) -> (dict, usage)
        core_llm = MockCoreLLMClient()
        critic_core = BlunderCritic(llm_client=core_llm, patch_size=9)
        cases_core = critic_core.reflect_and_extract(record, top_k=1)
        self.assertEqual(len(cases_core), 1)
        self.assertEqual(len(core_llm.calls), 1)
        self.assertTrue(core_llm.calls[0]["use_reflect_model"])
        self.assertIsNotNone(core_llm.calls[0]["schema"])
        self.assertEqual(
            cases_core[0].failure_reason,
            "Allowed opponent to form an unstoppable open four.",
        )
        self.assertIn("open_three_defense", cases_core[0].threat_tags)

        # 3. Failing mock LLM gracefully falls back to deterministic synthesis
        failing_llm = MockReflectLLMClient(should_fail=True)
        critic_fb = BlunderCritic(llm_client=failing_llm, patch_size=9)
        cases_fb = critic_fb.reflect_and_extract(record, top_k=1)
        self.assertEqual(len(cases_fb), 1)
        self.assertTrue(cases_fb[0].failure_reason)
        self.assertTrue(cases_fb[0].lesson_rule)

    def test_store_persistence_dedup_clear_and_summary(self) -> None:
        record = GameRecord(
            game_id="g_persist",
            black_agent="b",
            white_agent="w",
            winner=1,
            total_moves=9,
            moves=["H8", "H7", "I8", "I7", "J8", "B2", "K8", "G8", "L8"],
        )
        critic = BlunderCritic(patch_size=9)
        extracted = critic.reflect_and_extract(record, top_k=2)
        self.assertGreaterEqual(len(extracted), 1)

        with tempfile.TemporaryDirectory() as tmpdir:
            store_file = os.path.join(tmpdir, "nested", "episodic_memory.json")
            store1 = EpisodicMemoryStore(store_path=store_file, patch_size=9)
            added_first = store1.add_cases(extracted)
            self.assertEqual(added_first, len(extracted))
            self.assertTrue(os.path.exists(store_file))

            # Deduplication: re-adding identical cases adds 0
            added_dup = store1.add_cases(extracted)
            self.assertEqual(added_dup, 0)
            self.assertEqual(len(store1), len(extracted))

            # Reload from disk into a fresh store instance
            store2 = EpisodicMemoryStore(store_path=store_file, patch_size=9)
            self.assertEqual(len(store2), len(extracted))
            for orig, loaded in zip(extracted, store2.cases):
                self.assertEqual(orig.case_id, loaded.case_id)
                self.assertEqual(orig.canonical_key, loaded.canonical_key)
                self.assertEqual(orig.bad_move_local, loaded.bad_move_local)
                self.assertEqual(orig.better_move_local, loaded.better_move_local)
                self.assertEqual(orig.threat_tags, loaded.threat_tags)
                self.assertEqual(orig.lesson_rule, loaded.lesson_rule)

            # Frequent failure summary for Member D's RSI evolver
            summary = store2.summarize_frequent_failures(limit=5)
            self.assertEqual(summary["total_cases"], len(extracted))
            self.assertTrue(summary["top_threat_tags"])
            self.assertTrue(summary["common_patterns"])
            self.assertTrue(summary["recent_lessons"])
            self.assertIn("Total episodic memory cases:", summary["summary_text"])

            # Clear empties memory and persists empty store
            store2.clear()
            self.assertEqual(len(store2), 0)
            store3 = EpisodicMemoryStore(store_path=store_file, patch_size=9)
            self.assertEqual(len(store3), 0)


if __name__ == "__main__":
    unittest.main()
