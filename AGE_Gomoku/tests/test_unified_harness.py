"""Comprehensive unit tests for unified configuration, M0..M6 factory, CLI extensions, Schema v2, and history indexer."""
from __future__ import annotations

import copy
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run
from benchmarks.puzzles.puzzle_runner import evaluate_puzzles, load_puzzles
from benchmarks.tool_planning import catalog
from src.common.board_utils import FastBoard
from src.config import (
    ConfigError,
    RuntimeConfig,
    build_subprocess_env,
    load_dotenv_local,
    validate_base_url,
)
from src.core.engine import GomokuHarnessEngine
from src.core.llm_client import LLMClient
from src.core.perception import build_board_context
from src.evolution.policy_runtime import policy_runtime
from src.skills.loader import SkillLibrary
from src.skills.router import SkillRouter
from src.unified import (
    ORTHOGONAL_ABLATION_PRESETS,
    RESULT_SCHEMA_VERSION,
    UNIFIED_ABLATION_PRESETS,
    AgentSpec,
    MCPCandidateAnalyzer,
    build_unified_agent,
    build_unified_opponent,
    compute_mcnemar_exact_p,
    resolve_opponent_id,
    validate_result_v2,
    verify_historical_index,
)


class TestUnifiedConfigAndSubprocessEnv(unittest.TestCase):
    def test_dotenv_local_supports_extended_keys_and_rejects_unknown_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            env_path = Path(tmpdir) / ".env.local"
            env_path.write_text(
                "\n".join([
                    "# Comment line",
                    "GOMOKU_BASE_URL='https://api.example.invalid/v1'",
                    'export GOMOKU_MODEL="deepseek-chat"',
                    "GOMOKU_REFLECT_MODEL=deepseek-reasoner",
                    "GOMOKU_API_KEY=local-placeholder-not-real",
                    "GOMOKU_MAX_CONCURRENCY=3",
                    "GOMOKU_A_ALL=1",
                    "GOMOKU_A_ADAPTIVE=0",
                ]),
                encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=True):
                cfg = RuntimeConfig.from_env(
                    env_path,
                    mock_mode=False,
                    require_live_credentials=True,
                )
                self.assertEqual(cfg.base_url, "https://api.example.invalid/v1")
                self.assertEqual(cfg.model, "deepseek-chat")
                self.assertEqual(cfg.reflect_model, "deepseek-reasoner")
                self.assertEqual(cfg.max_concurrency, 3)
                self.assertTrue(cfg.a_context_replay)
                self.assertTrue(cfg.a_perception)
                self.assertFalse(cfg.a_adaptive)
                pub = cfg.to_public_dict()
                self.assertTrue(pub["api_key_configured"])
                self.assertNotIn("local-placeholder-not-real", json.dumps(pub))

            bad_env = Path(tmpdir) / "bad.env.local"
            bad_env.write_text("UNEXPECTED_RANDOM_VAR=1\n", encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_dotenv_local(bad_env)

    def test_validate_base_url_rejects_chat_completions_suffix(self) -> None:
        self.assertEqual(validate_base_url("https://api.deepseek.com/v1/"), "https://api.deepseek.com/v1")
        for bad in (
            "https://api.deepseek.com/v1/chat/completions",
            "ftp://api.deepseek.com/v1",
            "https://user:pass@api.deepseek.com/v1",
        ):
            with self.subTest(bad=bad), self.assertRaises(ConfigError):
                validate_base_url(bad)

    def test_build_subprocess_env_preserves_bytecode_flag_and_strips_secrets(self) -> None:
        fake_parent = {
            "PATH": "/usr/bin:/bin",
            "HOME": "/tmp/clean_home",
            "PYTHONDONTWRITEBYTECODE": "1",
            "GOMOKU_API_KEY": "must-not-leak",
            "ANTHROPIC_AUTH_TOKEN": "must-not-leak-2",
            "OPENAI_SECRET_VALUE": "must-not-leak-3",
        }
        child_env = build_subprocess_env(
            {"PYTHONPATH": str(ROOT), "EXTRA_TOKEN": "dropped"},
            base_env=fake_parent,
        )
        self.assertEqual(child_env["PYTHONDONTWRITEBYTECODE"], "1")
        self.assertEqual(child_env["PATH"], "/usr/bin:/bin")
        self.assertIn(str(ROOT), child_env["PYTHONPATH"])
        for forbidden in ("GOMOKU_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_SECRET_VALUE", "EXTRA_TOKEN"):
            self.assertNotIn(forbidden, child_env)

    def test_policy_runtime_keeps_locked_default_and_allows_opt_in_custom_provider(self) -> None:
        custom_env = {
            "GOMOKU_BASE_URL": "https://gateway.example.invalid/v1",
            "GOMOKU_API_KEY": "placeholder",
            "GOMOKU_MODEL": "custom-flash",
        }
        with patch.dict(os.environ, custom_env, clear=True):
            with self.assertRaises(ValueError):
                with policy_runtime(mock=False):
                    pass
            with policy_runtime(mock=False, allow_custom_provider=True) as (profile, _):
                self.assertEqual(profile["provider"], "https://gateway.example.invalid/v1")
                self.assertFalse(profile["locked_official_provider"])
                self.assertEqual(os.environ["GOMOKU_MODEL"], "custom-flash")


class TestCoreAndSkillNonIntrusiveExtensions(unittest.TestCase):
    def test_engine_explicit_perception_and_lookahead_override_global_env(self) -> None:
        board = FastBoard.from_move_labels(["H8", "I8", "H9", "I9", "G7", "J10"])
        with patch.dict(os.environ, {"GOMOKU_A_PERCEPTION": "0", "GOMOKU_A_LOOKAHEAD": "0"}, clear=False):
            eng_on = GomokuHarnessEngine(
                LLMClient(mock_mode=True),
                enable_skills=False,
                enable_memory=False,
                enable_fast_path=False,
                sim_depth=3,
                enhanced_perception=True,
                enhanced_lookahead=True,
            )
            _, tr_on = eng_on.choose_move(board)
            self.assertTrue(any("a_lookahead" in row for row in tr_on.simulation_table.values()))

        with patch.dict(os.environ, {"GOMOKU_A_PERCEPTION": "1", "GOMOKU_A_LOOKAHEAD": "1"}, clear=False):
            eng_off = GomokuHarnessEngine(
                LLMClient(mock_mode=True),
                enable_skills=False,
                enable_memory=False,
                enable_fast_path=False,
                sim_depth=2,
                enhanced_perception=False,
                enhanced_lookahead=False,
            )
            _, tr_off = eng_off.choose_move(board)
            self.assertFalse(any("a_lookahead" in row for row in tr_off.simulation_table.values()))

    def test_skill_router_allow_general_checks_and_disable_checks(self) -> None:
        v3_lib = SkillLibrary(str(ROOT / "src" / "skills" / "library_tactical_v3"))
        v4_cases = load_puzzles(str(ROOT / "benchmarks" / "puzzles" / "puzzles_v4.json"))
        diag_case = next(p for p in v4_cases if p.puzzle_id == "gp4_diagonal_pressure_01")
        board = FastBoard.from_move_labels(diag_case.moves)
        ctx = build_board_context(board, radius=1)
        self.assertTrue(bool(ctx.threats.my_open_threes))
        generic_obj = "Choose the strongest legal move for winning."

        default_router = SkillRouter(v3_lib, mode="all")
        self.assertEqual(default_router.route(ctx, objective=generic_obj).candidate_checks, [])

        general_router = SkillRouter(v3_lib, mode="all", allow_general_checks=True)
        self.assertIn("check_diagonal_lines", general_router.route(ctx, objective=generic_obj).candidate_checks)

        text_only_router = SkillRouter(
            v3_lib,
            mode="all",
            allow_general_checks=True,
            enable_candidate_checks=False,
        )
        self.assertEqual(text_only_router.route(ctx, objective="").candidate_checks, [])


class TestUnifiedFactoryOpponentsAndCLI(unittest.TestCase):
    def test_all_m0_to_m6_presets_build_and_decide_cleanly(self) -> None:
        cfg = RuntimeConfig(mock_mode=True)
        board = FastBoard.from_move_labels(["H8", "I8", "H9", "I9"])
        options = ["G7", "G8", "H10", "J8"]

        manifests = {}
        for tag in ("M0", "M1", "M2", "M3", "M4", "M5", "M6"):
            agent, manifest = build_unified_agent(UNIFIED_ABLATION_PRESETS[tag], cfg)
            manifests[tag] = manifest
            res = agent.choose_move(board, options)
            move = res[0] if isinstance(res, tuple) else res
            self.assertIn(move, options)

        self.assertEqual(manifests["M0"]["agent_kind"], "course-option2")
        self.assertEqual(manifests["M1"]["agent_kind"], "course-option3")
        self.assertTrue(all(manifests["M2"]["a_enhancements"].values()))
        self.assertFalse(manifests["M2"]["skills"]["enabled"])
        self.assertEqual(manifests["M3"]["skills"]["library_version"], "v3")
        self.assertTrue(manifests["M3"]["forcing_proof"])
        self.assertEqual(manifests["M4"]["memory"]["local_plans_count"], 59)
        self.assertEqual(manifests["M4"]["memory"]["whole_games_count"], 15)
        self.assertEqual(manifests["M5"]["rsi_policy"]["wrapper_class"], "DefenseEngine")
        self.assertEqual(manifests["M6"]["external_tool"]["implementation"], "LocalCandidateAnalyzer")

        # Verify orthogonal star presets O0..O7 isolate each module cleanly on top of O2 (A-Base)
        o_manifests = {
            tag: build_unified_agent(ORTHOGONAL_ABLATION_PRESETS[tag], cfg)[1]
            for tag in ("O0", "O1", "O2", "O3", "O4", "O5", "O6", "O7")
        }
        self.assertFalse(o_manifests["O1"]["a_enhancements"]["adaptive"])
        self.assertTrue(o_manifests["O2"]["a_enhancements"]["adaptive"])
        self.assertTrue(o_manifests["O3"]["skills"]["enabled"])
        self.assertFalse(o_manifests["O3"]["memory"]["enabled"])
        self.assertTrue(o_manifests["O4"]["memory"]["enabled"])
        self.assertFalse(o_manifests["O4"]["skills"]["enabled"])
        self.assertTrue(o_manifests["O5"]["rsi_policy"]["enabled"])
        self.assertFalse(o_manifests["O5"]["skills"]["enabled"])
        self.assertTrue(o_manifests["O6"]["external_tool"]["enabled"])
        self.assertFalse(o_manifests["O6"]["skills"]["enabled"])
        self.assertTrue(o_manifests["O7"]["skills"]["enabled"])
        self.assertTrue(o_manifests["O7"]["memory"]["enabled"])
        self.assertTrue(o_manifests["O7"]["rsi_policy"]["enabled"])
        self.assertTrue(o_manifests["O7"]["external_tool"]["enabled"])

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "optional MCP SDK not installed")
    def test_mcp_candidate_analyzer_runs_over_stdio_and_integrates_into_call2(self) -> None:
        analyzer = MCPCandidateAnalyzer(["--backend", "local", "--local-nodes", "8", "--local-plies", "4"])
        self.assertTrue(bool(analyzer.guidance))
        board = FastBoard.from_move_labels(["H8", "I8", "H9", "I9", "H10", "G7"])
        table = analyzer(board, ["H7", "G8"])
        self.assertIn("H7", table)
        self.assertEqual(analyzer.last_budget["transport"], "mcp_stdio")
        self.assertIn("mcp_analyze_candidates", analyzer.last_records)

        # Ensure full 2-call GomokuHarnessEngine review invokes analyzer.guidance without AttributeError
        cfg = RuntimeConfig(mock_mode=True, local_nodes=8, local_plies=4)
        spec_m6_mcp = UNIFIED_ABLATION_PRESETS["M6"].with_overrides(
            external_tool_mode="mcp-local",
            enable_fast_path=False,
            enable_forcing_proof=False,
        )
        non_forcing_board = FastBoard.from_move_labels(["H8", "I8", "G9", "J10"])
        agent, manifest = build_unified_agent(spec_m6_mcp, cfg)
        self.assertEqual(manifest["external_tool"]["mode"], "mcp-local")
        move, tr = agent.choose_move(non_forcing_board, ["H7", "H9", "G8", "I9"])
        self.assertIn(move, ["H7", "H9", "G8", "I9"])
        self.assertEqual(tr.api_calls, 2)
        self.assertIn("mcp_analyze_candidates", tr.tool_records)

    def test_opponent_registry_disambiguates_mcts_and_option3_variants(self) -> None:
        cfg = RuntimeConfig(mock_mode=True)
        self.assertEqual(resolve_opponent_id("mcts"), "mcts-pure")
        self.assertEqual(resolve_opponent_id("baseline"), "option3-adapter")
        self.assertEqual(resolve_opponent_id("option3"), "option3-strict")

        _, m_pure = build_unified_opponent("mcts", seed=26, runtime_cfg=cfg)
        _, m_course = build_unified_opponent("mcts200", seed=26, runtime_cfg=cfg)
        self.assertFalse(m_pure["tree_reuse"])
        self.assertTrue(m_course["tree_reuse"])
        self.assertEqual(m_course["search_budget"], 200)

    def test_no_puzzle_objective_and_puzzle_radius_take_effect(self) -> None:
        puzzles = load_puzzles(str(ROOT / "benchmarks" / "puzzles" / "puzzles_gomocup_2026.json"))[:1]
        self.assertTrue(bool(puzzles[0].objective))

        seen_prompts = []

        def mock_handler(system, user, schema, reflect):
            seen_prompts.append(user)
            if schema and "candidates" in schema.get("properties", {}):
                enum_vals = schema["properties"]["candidates"]["items"]["enum"]
                return {"candidates": enum_vals[:2], "analysis": "mock"}
            enum_vals = schema["properties"]["final_move"]["enum"]
            return {"final_move": enum_vals[0], "rationale": "mock"}

        eng_with = GomokuHarnessEngine(
            LLMClient(mock_mode=True, mock_handler=mock_handler),
            enable_fast_path=False,
            enable_skills=False,
            enable_memory=False,
        )
        rep_with = evaluate_puzzles(eng_with, puzzles=puzzles, use_objective=True, candidate_radius=1)
        self.assertTrue(any("Puzzle objective:" in p for p in seen_prompts))
        self.assertEqual(rep_with["effective_candidate_radius"], 1)

        seen_prompts.clear()
        rep_blind_r2 = evaluate_puzzles(eng_with, puzzles=puzzles, use_objective=False, candidate_radius=2)
        self.assertFalse(any("Puzzle objective:" in p for p in seen_prompts))
        self.assertEqual(rep_blind_r2["effective_candidate_radius"], 2)
        self.assertFalse(rep_blind_r2["use_puzzle_objective"])

    def test_cli_gomocup_no_objective_and_unified_eval_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, redirect_stdout(io.StringIO()):
            b_out = Path(tmpdir) / "b_no_obj"
            rc_b = run.main([
                "--mode", "skill-compare", "--mock",
                "--benchmark", "gomocup", "--puzzle-split", "holdout", "--max-puzzles", "2",
                "--no-puzzle-objective", "--puzzle-radius", "1",
                "--skill-library", "v3",
                "--output-dir", str(b_out),
            ])
            self.assertEqual(rc_b, 0)
            run_folder, = b_out.iterdir()
            rep_dyn = json.loads((run_folder / "puzzle_report_dynamic.json").read_text(encoding="utf-8"))
            self.assertEqual(rep_dyn["experiment"]["benchmark"], "gomocup")
            self.assertFalse(rep_dyn["experiment"]["use_puzzle_objective"])
            self.assertEqual(rep_dyn["experiment"]["puzzle_candidate_radius"], 1)

            u_out = Path(tmpdir) / "unified_m0_m6"
            with patch.dict(os.environ, {"GOMOKU_LOCAL_NODES": "16", "GOMOKU_LOCAL_PLIES": "5"}, clear=False):
                rc_u = run.main([
                    "--mode", "unified-eval", "--mock",
                    "--configs", "M0,M2,M4,M5,M6",
                    "--benchmark", "b30", "--max-puzzles", "1",
                    "--opponent", "greedy", "--num-games", "2", "--seed", "26051",
                    "--opening-mode", "empty",
                    "--external-tool", "local",
                    "--output-dir", str(u_out),
                ])
            self.assertEqual(rc_u, 0)
            summary_v2 = json.loads((u_out / "unified_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary_v2["schema_version"], RESULT_SCHEMA_VERSION)
            validate_result_v2(summary_v2)
            self.assertEqual(set(summary_v2["arms"]), {"M0", "M2", "M4", "M5", "M6"})
            for arm in summary_v2["arms"].values():
                self.assertEqual(arm["puzzles"]["completed"], 1)
                self.assertEqual(arm["arena"]["completed_games"], 2)
                self.assertIsNotNone(arm["arena"]["score_rate_completed"])
                self.assertIsNotNone(arm["arena"]["score_rate_planned"])
                self.assertEqual(arm["arena"]["as_black"]["completed"], 1)
                self.assertEqual(arm["arena"]["as_white"]["completed"], 1)


    def test_calibrated_benchmarks_and_orthogonal_star_eval_end_to_end(self) -> None:
        hard24_path = ROOT / "benchmarks" / "puzzles" / "puzzles_calibrated_hard24.json"
        cal30_path = ROOT / "benchmarks" / "puzzles" / "puzzles_calibrated_gomocup30.json"
        self.assertTrue(hard24_path.is_file())
        self.assertTrue(cal30_path.is_file())
        hard24_raw = json.loads(hard24_path.read_text(encoding="utf-8"))
        self.assertEqual(len(hard24_raw["puzzles"]), 24)
        self.assertTrue(all(isinstance(p.get("candidate_evals"), dict) and p["candidate_evals"] for p in hard24_raw["puzzles"]))

        with tempfile.TemporaryDirectory() as tmpdir, redirect_stdout(io.StringIO()):
            o_out = Path(tmpdir) / "orthogonal_o0_o7"
            with patch.dict(os.environ, {"GOMOKU_LOCAL_NODES": "8", "GOMOKU_LOCAL_PLIES": "4"}, clear=False):
                rc_o = run.main([
                    "--mode", "unified-eval", "--mock",
                    "--configs", "O0,O2,O3,O4,O5,O6,O7",
                    "--benchmark", "gomocup-hard24", "--max-puzzles", "2",
                    "--no-puzzle-objective", "--puzzle-radius", "1",
                    "--opponent", "greedy", "--num-games", "2", "--seed", "26051",
                    "--opening-mode", "balanced_prefixes",
                    "--external-tool", "local",
                    "--output-dir", str(o_out),
                ])
            self.assertEqual(rc_o, 0)
            summary_o = json.loads((o_out / "unified_summary.json").read_text(encoding="utf-8"))
            validate_result_v2(summary_o)
            self.assertIn("natural_regret_puzzles", summary_o["protocol"]["task_types"])
            self.assertIsNotNone(summary_o["arms"]["O2"]["puzzles"]["near_optimal_100"])
            pair_keys = [(p["left_arm"], p["right_arm"]) for p in summary_o["paired_comparisons"]]
            self.assertIn(("O2", "O3"), pair_keys)
            self.assertIn(("O2", "O4"), pair_keys)
            self.assertIn(("O6", "O7"), pair_keys)


class TestCatalogSchemaV2AndHistoryIndexer(unittest.TestCase):
    def test_experiment_catalog_preserves_25_core_and_verifies_team_extensions(self) -> None:
        cat_data = json.loads((ROOT.parent / "docs" / "experiment-catalog.json").read_text(encoding="utf-8"))
        summary = catalog.verify(cat_data)
        self.assertEqual(summary["experiments"], 25)
        self.assertEqual(summary["evidence_references_checked"], 27)
        self.assertEqual(summary["original_a_files_checked"], 43)
        self.assertEqual(summary["team_experiments"], 16)
        self.assertEqual(summary["total_experiments"], 41)

    def test_historical_index_verifies_all_four_members_and_sha256(self) -> None:
        verified = verify_historical_index()
        self.assertEqual(verified["status"], "verified")
        self.assertTrue({"A", "B", "C", "D"}.issubset(set(verified["members_covered"])))
        self.assertGreaterEqual(verified["experiments_verified"], 42)

    def test_schema_v2_rejects_secrets_and_machine_paths_and_mcnemar_math(self) -> None:
        self.assertEqual(compute_mcnemar_exact_p(0, 0), 1.0)
        self.assertAlmostEqual(compute_mcnemar_exact_p(1, 3), 0.625, places=5)

        idx = json.loads(
            (ROOT.parent / "docs" / "unified_results" / "unified_experiments_index.json").read_text(encoding="utf-8")
        )
        sample = copy.deepcopy(idx["experiments"][0])
        validate_result_v2(sample)

        leaked_path = copy.deepcopy(sample)
        leaked_path["protocol"]["leak"] = "/" + "Users" + "/someone/secret_dir/file.json"
        with self.assertRaises(ValueError):
            validate_result_v2(leaked_path)

        leaked_key = copy.deepcopy(sample)
        leaked_key["protocol"]["leak"] = "sk-" + ("x" * 24)
        with self.assertRaises(ValueError):
            validate_result_v2(leaked_key)


if __name__ == "__main__":
    unittest.main()
