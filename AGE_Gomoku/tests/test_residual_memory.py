"""Unit tests for the 3 Memory bug fixes and ResidualMemoryStore invariants."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.common.board_utils import FastBoard, label, xy
from src.common.schemas import MemoryHint
from src.core.engine import GomokuHarnessEngine
from src.core.perception import build_board_context
from src.memory.plans import PlanMemoryStore
from src.memory.residual_store import (
    ResidualMemoryStore,
    canonical_board_hash,
    canonicalize_candidate_rays,
    canonicalize_candidate_star,
    extract_candidate_rays,
    extract_candidate_star,
    map_board_move_to_canonical,
    map_canonical_move_to_board,
    ray_signature_similarity,
    star_similarity,
)
from src.memory.symmetry_d4 import transform_local_coord


class _RecordingClient:
    def __init__(self, proposals=None, final="H7"):
        self.prompts = []
        self._proposals = proposals or ["H7", "G8", "I9"]
        self._final = final

    def chat_json(self, system_prompt, user_prompt, **kwargs):
        self.prompts.append(user_prompt)
        if len(self.prompts) == 1:
            return {"candidates": list(self._proposals), "analysis": "baseline"}, {}
        return {"final_move": self._final, "rationale": "final"}, {}


class TestMemoryBugFixes(unittest.TestCase):
    def test_context_replay_does_not_duplicate_memory_text_in_call2(self):
        board = FastBoard.from_move_labels(["H8", "I8", "H9", "I9", "G10", "J7"])
        marker = "UNIQUE_MEMORY_BLOCK_ONCE_ONLY"

        class _SingleHintStore:
            def retrieve_verified(self, ctx):
                return MemoryHint(["ep_01"], ["WARN"], marker, [], [])

            def validate_with_simulation(self, hint, table):
                return hint

        client = _RecordingClient(proposals=["H7", "H10", "G8"], final="H7")
        eng = GomokuHarnessEngine(
            client,
            memory_store=_SingleHintStore(),
            enable_skills=False,
            enable_fast_path=False,
            enable_safety_gate=False,
            enable_context_replay=True,
            enable_evidence_bound=True,
            preserve_memory_candidates=True,
        )
        eng.choose_move(board, ["H7", "H10", "G8", "I7", "J8"])
        self.assertEqual(len(client.prompts), 2)
        self.assertEqual(client.prompts[0].count(marker), 0)
        self.assertEqual(client.prompts[1].count(marker), 1)

    def test_rejected_memory_added_candidate_is_removed_from_review_pool(self):
        board = FastBoard.from_move_labels(["H8", "I8", "H9", "I9", "G10", "J7"])

        class _RejectingStore:
            def retrieve_verified(self, ctx):
                return MemoryHint(["bad_plan"], ["CONSIDER F6"], "bad", ["F6"], [{"move": "F6"}])

            def validate_with_simulation(self, hint, table):
                # Reject F6 during simulation validation
                return MemoryHint()

        client = _RecordingClient(proposals=["H7", "H10", "G8"], final="H7")
        eng = GomokuHarnessEngine(
            client,
            memory_store=_RejectingStore(),
            enable_skills=False,
            enable_fast_path=False,
            enable_safety_gate=False,
            preserve_memory_candidates=True,
        )
        _, trace = eng.choose_move(board, ["H7", "H10", "G8", "F6", "I7"])
        self.assertNotIn("F6", trace.proposed_moves)
        self.assertNotIn("F6", trace.simulation_table)
        self.assertEqual(trace.memory_added_candidates, [])
        self.assertEqual(trace.simulation_budget.get("rejected_memory_candidates"), ["F6"])

    def test_plans_store_blocks_counterfactual_hypothesis_from_candidate_supplements(self):
        board = FastBoard.from_move_labels(["H8", "I8", "H9", "I9", "G10", "J7"])
        ctx = build_board_context(board, radius=2)
        from src.memory.symmetry_d4 import canonicalize_patch, extract_patch
        focus = xy("J7")
        canon_key, canon_t = canonicalize_patch(extract_patch(ctx.board_matrix, focus, ctx.side, 9))
        cand_xy = xy("K8")
        local_off = transform_local_coord(cand_xy[0] - focus[0], cand_xy[1] - focus[1], canon_t)

        with tempfile.TemporaryDirectory() as tmp:
            cases_p = Path(tmp) / "empty_cases.json"
            plans_p = Path(tmp) / "plans.json"
            cases_p.write_text(json.dumps({"cases": []}), encoding="utf-8")
            plans_p.write_text(
                json.dumps({
                    "plans": [{
                        "plan_id": "hyp_01",
                        "game_id": "g_loss",
                        "canonical_key": canon_key,
                        "first_local": list(local_off),
                        "tags": [],
                        "source_outcome": "observed_plan_not_causal_win_proof",
                        "evidence_role": "counterfactual_hypothesis",
                        "evidence_type": "sol61",
                        "goal": "defend earlier",
                        "branches": [],
                        "failure_conditions": [],
                    }]
                }),
                encoding="utf-8",
            )
            store = PlanMemoryStore(cases_p, plans_p)
            hint = store.retrieve_verified(ctx)
            self.assertEqual(hint.suggested_moves, [])
            self.assertEqual(len(store.last_diagnostics["historical_counterexamples"]), 1)


class TestResidualMemoryStore(unittest.TestCase):
    def test_opening_d4_board_hash_is_equivariant_across_all_8_symmetries(self):
        base_moves = ["H8", "I7", "G9", "I9", "H10", "K8"]
        target_mv = "J8"
        fb0 = FastBoard.from_move_labels(base_moves)
        h0, t0 = canonical_board_hash(fb0.board, fb0.now_playing)
        canon_target = map_board_move_to_canonical(xy(target_mv), t0)

        store = ResidualMemoryStore(
            opening_entries=[{
                "entry_id": "op_01",
                "board_hash": h0,
                "best_moves_canon": [list(canon_target)],
                "utility": 1.0,
                "opening_family": "fam_test",
            }]
        )

        for sym in range(8):
            transformed_moves = []
            for m in base_moves:
                mx, my = xy(m)
                tx, ty = transform_local_coord(mx - 7, my - 7, sym)
                transformed_moves.append(label((7 + tx, 7 + ty)))
            exp_tx, exp_ty = transform_local_coord(xy(target_mv)[0] - 7, xy(target_mv)[1] - 7, sym)
            expected_label = label((7 + exp_tx, 7 + exp_ty))

            fb = FastBoard.from_move_labels(transformed_moves)
            ctx = build_board_context(fb, radius=2)
            hint = store.retrieve_verified(ctx)
            self.assertIn(expected_label, hint.suggested_moves)
            self.assertEqual(store.last_diagnostics["retrieval_kind"], "opening_exact_d4")

    def test_candidate_centered_star_matches_under_translation_and_d4_rotation(self):
        # Build a tactical shape around E5, then translate & rotate it to K11
        rel_stones = [((-1, 0), 1), ((-2, 0), 1), ((0, 1), 1), ((1, -1), -1), ((2, -2), -1)]
        b_src = [[0] * 15 for _ in range(15)]
        for (dx, dy), col in rel_stones:
            b_src[4 + dx][4 + dy] = col
        src_star = extract_candidate_star(b_src, (4, 4), side=1)
        canon_star, _ = canonicalize_candidate_star(src_star)

        store = ResidualMemoryStore(
            good_patterns=[{
                "pattern_id": "res_pat_01",
                "star_key": canon_star,
                "utility": 0.85,
                "support": 3,
                "helpful": 4,
                "harmful": 0,
            }],
            min_pattern_sim=0.75,
        )

        for sym in range(8):
            fb = FastBoard()
            fb.now_playing = 1
            for (dx, dy), col in rel_stones:
                tx, ty = transform_local_coord(dx, dy, sym)
                fb.board[10 + tx][10 + ty] = col
                fb.moves.append((10 + tx, 10 + ty))
            ctx = build_board_context(fb, radius=2)
            hint = store.retrieve_verified(ctx)
            self.assertIn("K11", hint.suggested_moves)
            self.assertEqual(store.last_diagnostics["retrieval_kind"], "residual_star_pattern")

    def test_wildcard_star_ignores_marked_dont_care_cells(self):
        q = "M" + "." * 39
        s = "M" + "*" * 39
        self.assertAlmostEqual(star_similarity(q, s), 1.0)

    def test_4ray_signature_is_invariant_to_axis_permutation_and_reversal(self):
        # Board 1: horizontal M-M + vertical O around H8
        b1 = [[0] * 15 for _ in range(15)]
        b1[6][7] = 1
        b1[5][7] = 1
        b1[7][8] = -1
        rays1 = extract_candidate_rays(b1, (7, 7), side=1)
        key1 = canonicalize_candidate_rays(rays1)

        # Board 2: swap horizontal->main diagonal (reversed) and vertical->anti-diagonal around G7
        b2 = [[0] * 15 for _ in range(15)]
        b2[7][7] = 1
        b2[8][8] = 1
        b2[5][7] = -1
        rays2 = extract_candidate_rays(b2, (6, 6), side=1)
        key2 = canonicalize_candidate_rays(rays2)

        self.assertEqual(key1, key2)
        self.assertAlmostEqual(ray_signature_similarity(rays1, rays2), 1.0)

    def test_o4v2_preset_builds_and_runs_offline(self):
        from src.config import RuntimeConfig
        from src.unified.agent_factory import build_unified_agent, get_preset_spec

        agent, manifest = build_unified_agent(get_preset_spec("O4v2"), RuntimeConfig(mock_mode=True))
        self.assertEqual(manifest["memory"]["mode"], "residual")
        self.assertEqual(manifest["memory"]["implementation"], "ResidualMemoryStore")
        fb = FastBoard.from_move_labels(["H8", "I8", "H9", "I9"])
        mv, trace = agent.choose_move(fb, ["H7", "H10", "G8", "I7", "J8"])
        self.assertIn(mv, ["H7", "H10", "G8", "I7", "J8"])
        self.assertIsNotNone(trace.final_move)

    def test_mem0_to_mem6_sweep_presets_all_build_cleanly(self):
        from src.config import RuntimeConfig
        from src.unified.agent_factory import build_unified_agent, get_preset_spec

        expected_modes = {
            "Mem0": ("none", True),
            "Mem1": ("legacy-cases", False),
            "Mem2": ("legacy-cases", True),
            "Mem3": ("local-plans", True),
            "Mem4": ("whole-games", True),
            "Mem5": ("combined", True),
            "Mem6": ("residual", True),
        }
        for name, (mode, keep) in expected_modes.items():
            spec = get_preset_spec(name)
            self.assertEqual(spec.preserve_memory_candidates, keep)
            _, manifest = build_unified_agent(spec, RuntimeConfig(mock_mode=True))
            self.assertEqual(manifest["memory"]["mode"], mode)


if __name__ == "__main__":
    unittest.main()
