"""Evaluate candidate Skill edits in isolation and publish verified improvements."""
from __future__ import annotations

from copy import copy, deepcopy
from dataclasses import asdict
from datetime import datetime, timezone
from difflib import unified_diff
from fractions import Fraction
import hashlib
import json
from pathlib import Path
from tempfile import NamedTemporaryFile, mkdtemp
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional, Tuple

from benchmarks.puzzles.puzzle_runner import coord_to_xy, evaluate_puzzles, replay_board
from src.arena.evaluator import run_series
from src.arena.opponents import RuleGreedyOpponent
from src.common.schemas import PuzzleCase
from src.evolution.evolver import SkillEvolver, describe_development_miss
from src.evolution.policy_proposer import PolicyProposer
from src.evolution.proof_policy import ProofPolicy, ProofPolicyEngine
from src.memory.store import EpisodicMemoryStore
from src.skills.loader import SkillLibrary

__author__ = "Member D (Arena, RSI Evolution & Visualization)"


class IncompleteEvaluation(RuntimeError):
    """The available results are insufficient for a promotion decision."""


def _write_json(path: Path, data: Any) -> None:
    """Replace a report only after its full JSON has been written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        pending = Path(stream.name)
        try:
            json.dump(data, stream, ensure_ascii=False, indent=2)
        except Exception:
            stream.close()
            pending.unlink()
            raise
    try:
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def _copy_library(library: SkillLibrary, target: Path) -> SkillLibrary:
    copied = SkillLibrary(library_dir=str(target))
    copied.restore(library.snapshot())
    return copied


def _fingerprint(data: Any) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _puzzle_pairing(parent: Dict[str, Any], candidate: Dict[str, Any], skill_id: str) -> Dict[str, Any]:
    def decision(row: Dict[str, Any]) -> Dict[str, Any]:
        original = row.get("model_selected_move")
        result = {
            "exact_hit": row["exact_hit"],
            "acceptable_hit": row.get("acceptable_hit", row["exact_hit"]),
            "target_skill_loaded": skill_id in (row.get("active_skills") or []),
            "decision_path": row.get("decision_path"),
            "model_selected_move": original,
            "model_exact_hit": original in (row.get("best_moves") or []) if original else None,
            "final_move": row.get("final_move") or row.get("predicted_move"),
            "forcing_guard_move": row.get("forcing_guard_move"),
            "safety_retried": bool(row.get("safety_retried")),
        }
        policy_audit = (row.get("simulation_table") or {}).get(original, {}).get("d_proof_policy")
        if policy_audit:
            result["proof_policy"] = policy_audit
        return result

    before = {row["puzzle_id"]: row for row in parent.get("results", [])}
    after = {row["puzzle_id"]: row for row in candidate.get("results", [])}
    improved = [pid for pid in before if not before[pid]["exact_hit"] and after[pid]["exact_hit"]]
    regressed = [pid for pid in before if before[pid]["exact_hit"] and not after[pid]["exact_hit"]]
    return {
        "improved_ids": improved,
        "regressed_ids": regressed,
        "net_exact_gain": len(improved) - len(regressed),
        "results": [
            {"puzzle_id": pid, "parent": decision(row), "candidate": decision(after[pid])}
            for pid, row in before.items()
        ],
    }


class RSIEvolutionLoop:
    """Propose edits from development data and gate them on separate validation data."""

    def __init__(
        self,
        engine_factory: Callable[[SkillLibrary, Any], Any],
        skill_library: SkillLibrary,
        memory_store: Optional[EpisodicMemoryStore],
        puzzles: List[PuzzleCase],
        evolver: SkillEvolver,
        output_dir: str,
        opponent_factory: Optional[Callable[..., Any]] = None,
        validation_games: int = 0,
        min_improvement: float = 1e-6,
        puzzle_weight: float = 0.7,
        game_weight: float = 0.3,
        puzzle_evaluator: Optional[Callable[..., Dict[str, Any]]] = None,
        *,
        development_puzzles: Optional[List[PuzzleCase]] = None,
        regression_puzzles: Optional[List[PuzzleCase]] = None,
        candidate_radius: int = 2,
        evaluation_config: Optional[Dict[str, Any]] = None,
        min_exact_gain: Optional[int] = None,
        veto_regression: bool = False,
        min_composite_gain: Optional[Fraction] = None,
        policy_proposer: Optional[PolicyProposer] = None,
        initial_policy: Optional[ProofPolicy] = None,
    ) -> None:
        self.engine_factory = engine_factory
        self.skill_library = skill_library
        self.memory_store = memory_store
        self.puzzles = list(puzzles)
        self.development_puzzles = list(development_puzzles or [])
        self.regression_puzzles = list(regression_puzzles or [])
        self.evolver = evolver
        self.policy_proposer = policy_proposer
        self.initial_policy = initial_policy
        if policy_proposer is not None and (min_composite_gain is None or self.development_puzzles):
            raise ValueError("Policy proposals require paired composite validation and only verified development evidence.")
        self.output_dir = Path(output_dir).resolve()
        self.opponent_factory = opponent_factory or (lambda idx: RuleGreedyOpponent(seed=26 + idx // 2))
        if validation_games < 0 or validation_games % 2:
            raise ValueError("RSI validation games must be zero or a positive even number.")
        self.validation_games = validation_games
        self.candidate_radius = candidate_radius
        if not self.puzzles and not self.validation_games:
            raise ValueError("RSI requires validation puzzles or paired validation games.")
        if min_exact_gain is not None and (min_exact_gain < 1 or not self.puzzles):
            raise ValueError("An exact-gain gate requires validation puzzles and a positive hit count.")
        if veto_regression and not self.regression_puzzles:
            raise ValueError("A regression veto requires regression puzzles.")
        self.min_improvement = float(min_improvement)
        self.min_exact_gain = min_exact_gain
        self.veto_regression = veto_regression
        self.puzzle_weight = float(puzzle_weight)
        self.game_weight = float(game_weight)
        self._puzzle_evaluator = puzzle_evaluator or evaluate_puzzles
        self.evaluation_config = dict(evaluation_config or {})
        self.min_composite_gain = min_composite_gain
        self.pair_seeds = tuple(self.evaluation_config.get("pair_seeds", ()))
        if min_composite_gain is not None:
            if not 0 < min_composite_gain <= 1 or min_exact_gain is not None:
                raise ValueError("A composite gain must be in (0, 1] and cannot be combined with exact gain.")
            if (not self.puzzles or not self.regression_puzzles or validation_games != 4
                    or len(self.pair_seeds) != 2 or len(set(self.pair_seeds)) != 2):
                raise ValueError("The paired composite gate requires holdout and regression puzzles,"
                                 " four games per version, and two distinct opponent seeds.")
            self.veto_regression = True
        self.puzzle_ids = {
            "development": [p.puzzle_id for p in self.development_puzzles],
            "holdout": [p.puzzle_id for p in self.puzzles],
            "regression": [p.puzzle_id for p in self.regression_puzzles],
        }
        all_ids = self.puzzle_ids["development"] + self.puzzle_ids["holdout"] + self.puzzle_ids["regression"]
        if len(set(all_ids)) != len(all_ids):
            raise ValueError("RSI development, holdout, and regression puzzle IDs must be distinct.")

    def _eval_puzzles(
        self, engine: Any, puzzles: List[PuzzleCase], report_path: Path
    ) -> Dict[str, Any]:
        result = self._puzzle_evaluator(engine, puzzles=puzzles)
        _write_json(report_path, result)
        rows = result.get("results", [])
        expected_ids = sorted(puzzle.puzzle_id for puzzle in puzzles)
        if result.get("total") != len(puzzles) or sorted(row["puzzle_id"] for row in rows) != expected_ids:
            raise IncompleteEvaluation(f"{report_path.stem}: missing or duplicate puzzle results")
        errors = [row["puzzle_id"] for row in rows if row.get("error") or row.get("outcome") == "error"]
        if errors:
            raise IncompleteEvaluation(f"{report_path.stem}: evaluation error on {', '.join(errors)}")
        return result

    def _evaluate(
        self, library: SkillLibrary, memory: Any, directory: Path,
        *, game_prefix: Optional[str] = None, policy: Optional[ProofPolicy] = None,
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        def make_engine() -> Any:
            engine = self.engine_factory(library, memory)
            return ProofPolicyEngine(engine, policy) if policy is not None else engine

        puzzle_report = {}
        regression_report = {}
        game_summary = None
        if self.puzzles:
            puzzle_report = self._eval_puzzles(make_engine(), self.puzzles, directory / "holdout.json")
        if self.regression_puzzles:
            regression_report = self._eval_puzzles(
                make_engine(), self.regression_puzzles, directory / "regression.json"
            )
        exact_score = None
        if game_prefix is not None:
            game_summary, game_points = self._paired_games(make_engine, directory, game_prefix)
            rows = puzzle_report["results"]
            exact_count = sum(row["exact_hit"] for row in rows)
            acceptable_count = sum(row.get("acceptable_hit", row["exact_hit"]) for row in rows)
            quality = Fraction(3 * exact_count + acceptable_count, 4 * len(rows))
            puzzle_weight = Fraction(str(self.puzzle_weight))
            game_weight = Fraction(str(self.game_weight))
            exact_score = (puzzle_weight * quality + game_weight * game_points) / (puzzle_weight + game_weight)
        elif self.validation_games:
            series = run_series(
                agent_factory=lambda _idx: make_engine(),
                opponent_factory=self.opponent_factory,
                num_games=self.validation_games,
                swap_sides=True,
                candidate_radius=self.candidate_radius,
            )
            game_summary = {key: value for key, value in series.items() if key != "records"}
            _write_json(
                directory / "games.json",
                {"summary": game_summary, "records": [record.to_dict() for record in series["records"]]},
            )
            if len(series["records"]) != self.validation_games:
                raise IncompleteEvaluation("games: missing validation game records")

        exact = puzzle_report.get("accuracy", 0.0)
        acceptable = puzzle_report.get("acceptable_accuracy", exact)
        quality = 0.75 * exact + 0.25 * acceptable
        game_score = game_summary["score_rate"] if game_summary is not None else None
        if exact_score is not None:
            score = float(exact_score)
        elif self.puzzles and game_score is not None:
            weights = self.puzzle_weight + self.game_weight
            score = (self.puzzle_weight * quality + self.game_weight * game_score) / max(weights, 1e-9)
        else:
            score = quality if self.puzzles else game_score

        metrics = {
            "composite_score": round(score, 6),
            "puzzle_accuracy": round(exact, 4),
            "puzzle_acceptable_accuracy": round(acceptable, 4),
            "puzzle_exact_hits": puzzle_report.get("exact_hits", 0),
            "puzzle_total": len(self.puzzles),
            "failed_count": len(puzzle_report.get("failed_puzzles", [])),
            "regression_total": len(self.regression_puzzles),
            "regression_exact_hits": regression_report.get("exact_hits", 0),
            "regression_acceptable_hits": regression_report.get("acceptable_hits", 0),
            "game_score_rate": game_score,
            "game_summary": game_summary,
            "holdout_token_usage": puzzle_report.get("token_usage", {}),
            "regression_token_usage": regression_report.get("token_usage", {}),
        }
        if exact_score is not None:
            metrics.update(composite_score_fraction=str(exact_score),
                           puzzle_exact_hits=exact_count, puzzle_acceptable_hits=acceptable_count,
                           puzzle_accuracy=round(exact_count / len(rows), 4),
                           puzzle_acceptable_accuracy=round(acceptable_count / len(rows), 4))
        return metrics, {"holdout": puzzle_report, "regression": regression_report}

    def _paired_games(self, make_engine: Callable[[], Any], directory: Path,
                      prefix: str) -> Tuple[Dict[str, Any], Fraction]:
        expected = {
            f"{prefix}_g{2 * pair + offset:02d}_{color}": (seed, side)
            for pair, seed in enumerate(self.pair_seeds)
            for offset, color, side in ((1, "B", "X"), (2, "W", "O"))
        }
        summary = {}
        records = []
        errors = []
        try:
            series = run_series(
                agent_factory=make_engine, opponent_factory=self.opponent_factory,
                num_games=self.validation_games, swap_sides=True, candidate_radius=self.candidate_radius,
                game_id_prefix=prefix, on_game=lambda record, _: records.append(record),
            )
            summary = {key: value for key, value in series.items() if key != "records"}
            records = series["records"]
        except Exception as exc:
            errors.append(f"{type(exc).__name__}: {exc}")

        points = {}
        seen = set()
        for record in records:
            game_id = record.game_id
            slot = (record.metadata.get("seed"), record.metadata.get("our_side"))
            if game_id in seen or expected.get(game_id) != slot:
                errors.append(f"duplicate or unexpected game {game_id} for seed/side {slot}")
                continue
            seen.add(game_id)
            try:
                if not record.moves or record.total_moves != len(record.moves):
                    raise ValueError("missing moves or mismatched move count")
                board = replay_board(record.moves[:-1])
                last = coord_to_xy(record.moves[-1])
                if not board.is_legal(last):
                    raise ValueError("illegal last move")
                board.play_stone(last)
                if not board.is_ended() or board.winner != record.winner:
                    raise ValueError("unfinished game or mismatched winner")
            except ValueError as exc:
                errors.append(f"{game_id}: {exc}")
                continue
            points[game_id] = 1 + (record.winner if slot[1] == "X" else -record.winner)

        missing = sorted(expected.keys() - points.keys())
        _write_json(directory / "games.json", {
            "expected_seed_sides": expected, "missing_game_ids": missing, "errors": errors,
            "summary": summary, "records": [record.to_dict() for record in records],
        })
        if missing or errors:
            reasons = errors + ([f"missing valid games: {', '.join(missing)}"] if missing else [])
            raise IncompleteEvaluation("; ".join(reasons))
        return summary, Fraction(sum(points.values()), 2 * len(expected))

    def _gate_reasons(self, delta: float, exact_gain: int, regressions: List[str],
                      precise_delta: Optional[Fraction]) -> List[str]:
        reasons = []
        if self.min_exact_gain is not None:
            if exact_gain < self.min_exact_gain:
                reasons.append(f"Holdout exact gain {exact_gain:+d} is below {self.min_exact_gain}.")
        elif precise_delta is not None:
            if precise_delta < self.min_composite_gain:
                reasons.append(f"Composite gain {precise_delta} is below {self.min_composite_gain}.")
        elif delta <= self.min_improvement:
            reason = "Composite score fell" if delta < 0 else "No measurable gain"
            reasons.append(f"{reason} (delta={delta:+.4f}).")
        if self.veto_regression and regressions:
            reasons.append(f"Previously solved regression puzzles missed: {', '.join(regressions)}.")
        return reasons

    def _promote(self, skill_id: str, active: SkillLibrary, candidate: SkillLibrary) -> None:
        validated_card = candidate.get(skill_id)
        if validated_card is None:
            raise IncompleteEvaluation(f"The candidate Skill library lacks {skill_id!r}.")
        # Hold the lock only for the snapshot check and one atomic Skill file update.
        lock = self.skill_library.library_dir / ".rsi-promotion.lock"
        lock.mkdir()
        try:
            if self.skill_library.snapshot() != active.snapshot():
                raise IncompleteEvaluation("The input Skill library changed since validation started.")
            self.skill_library.reload()
            self.skill_library.save_skill_content(skill_id, validated_card.content, validated_card.version)
        finally:
            lock.rmdir()

    def run(self, num_generations: int = 2) -> Dict[str, Any]:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        run_dir = Path(mkdtemp(prefix="run_", dir=self.output_dir))
        baseline_dir = run_dir / "baseline"
        frozen = deepcopy(self.memory_store)
        if frozen is not None:
            frozen.store_path = None
        memory = SimpleNamespace(retrieve=frozen.retrieve) if frozen is not None else None
        failure_summary = frozen.summarize_frequent_failures(limit=10) if frozen is not None else {}
        memory_snapshot = {
            "patch_size": frozen.patch_size if frozen is not None else None,
            "cases": [case.to_dict() for case in frozen.cases] if frozen is not None else [],
        }
        puzzle_inputs = {
            "development": [puzzle.to_dict() for puzzle in self.development_puzzles],
            "holdout": [puzzle.to_dict() for puzzle in self.puzzles],
            "regression": [puzzle.to_dict() for puzzle in self.regression_puzzles],
        }
        _write_json(run_dir / "puzzle_inputs.json", puzzle_inputs)
        evaluation = {
            **self.evaluation_config,
            "validation_games": self.validation_games,
            "arena_candidate_radius": self.candidate_radius,
            "puzzle_weight": self.puzzle_weight,
            "game_weight": self.game_weight,
            "gate": {
                "metric": "exact_hit_gain" if self.min_exact_gain is not None else "composite_score",
                "min_exact_gain": self.min_exact_gain,
                "min_improvement": self.min_improvement,
                "veto_regression": self.veto_regression,
            },
        }
        paired_gate = self.min_composite_gain is not None
        active_policy = self.initial_policy
        if paired_gate:
            evaluation["gate"].update(min_improvement=float(self.min_composite_gain),
                                      min_composite_gain=str(self.min_composite_gain),
                                      inclusive=True, remeasure_parent=True)
        report = {
            "started_at_utc": datetime.now(timezone.utc).isoformat(),
            "status": "running",
            "run_dir": str(run_dir),
            "baseline_dir": str(baseline_dir),
            "puzzle_ids": self.puzzle_ids,
            "memory": {
                "enabled": memory is not None,
                "cases": len(memory_snapshot["cases"]),
                "sha256": _fingerprint(memory_snapshot),
            },
            "evaluation": evaluation,
            "evaluation_sha256": _fingerprint(evaluation),
            "puzzle_inputs_sha256": _fingerprint(puzzle_inputs),
            "num_generations": 0,
            "min_improvement": evaluation["gate"]["min_improvement"],
            "baseline_score": None,
            "baseline_metrics": None,
            "final_score": None,
            "accepted_count": 0,
            "rejected_count": 0,
            "incomplete_count": 0,
            "skipped_count": 0,
            "generations": [],
            "history_path": str(run_dir / "evolution_history.json"),
        }
        current, current_results = {}, {}
        try:
            active = _copy_library(self.skill_library, baseline_dir / "skills")
            active_sha256 = _fingerprint(active.snapshot())
            report["baseline_skill_sha256"] = active_sha256
            if self.policy_proposer is not None:
                frozen_evidence = self.policy_proposer.evidence
                initial = asdict(active_policy) if active_policy is not None else None
                _write_json(run_dir / "development_evidence.json", frozen_evidence)
                _write_json(baseline_dir / "policy.json", initial)
                report.update(development_evidence_sha256=_fingerprint(frozen_evidence),
                              baseline_version_sha256=_fingerprint([active_sha256, initial]))
            if not paired_gate:
                current, current_results = self._evaluate(active, memory, baseline_dir)
                report.update(baseline_metrics=current, baseline_score=current["composite_score"])
        except Exception as exc:
            report["status"] = "incomplete"
            report["baseline_error"] = f"{type(exc).__name__}: {exc}"
            self._save_history(report)
            return report

        for generation in range(1, num_generations + 1):
            directory = run_dir / f"gen_{generation:02d}"
            parent_dir = directory / "parent" if paired_gate else active.library_dir.parent
            entry = {
                "generation": generation,
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "evidence_dir": str(directory),
                "baseline_evidence_dir": str(parent_dir),
                "parent_skill_sha256": active_sha256,
                "score_before": None if paired_gate else current["composite_score"],
                "metrics_before": None if paired_gate else current,
                "score_after": None,
                "delta": None,
            }
            stage = "copy_candidate"
            candidate_policy = None
            try:
                candidate = _copy_library(active, directory / "skills")
                stage = "development"
                failed = []
                if self.development_puzzles:
                    development = self._eval_puzzles(
                        self.engine_factory(active, memory), self.development_puzzles, directory / "development.json"
                    )
                    failed = [row for row in development["results"] if not row["exact_hit"]]
                    entry["development_token_usage"] = development.get("token_usage", {})
                    _write_json(directory / "development_diagnosis.json", {
                        "misses": [describe_development_miss(row, self.evolver.target_id) for row in failed],
                    })
                stage = "propose"
                if self.policy_proposer is not None:
                    parent_policy = asdict(active_policy) if active_policy is not None else None
                    entry.update(parent_version_sha256=_fingerprint([active_sha256, parent_policy]),
                                 policy_proposal={})
                    candidate_policy = self.policy_proposer.propose(active_policy, generation, entry["policy_proposal"])
                    config = asdict(candidate_policy)
                    difference = unified_diff(json.dumps(parent_policy, indent=2).splitlines(),
                                              json.dumps(config, indent=2).splitlines(),
                                              fromfile="parent_policy", tofile="candidate_policy", lineterm="")
                    proposal = {"mode": "executable_policy", "skill_id": "", "diff_summary": "\n".join(difference)}
                    entry["candidate_version_sha256"] = _fingerprint([active_sha256, config])
                    _write_json(directory / "policy.json", config)
                else:
                    candidate_evolver = copy(self.evolver)
                    candidate_evolver.skill_library = candidate
                    proposal = candidate_evolver.propose_mutation(
                        failure_summary=deepcopy(failure_summary), failed_puzzles=failed, generation=generation
                    )
                entry.update({key: value for key, value in proposal.items() if key != "new_content"})
                if proposal.get("mode") == "no_proposal":
                    entry.update(status="skipped", failure_analysis=proposal["proposal_reason"])
                else:
                    if self.policy_proposer is None:
                        client = candidate_evolver.llm_client
                        if client is not None and not getattr(client, "mock_mode", False) and proposal.get("mode") != "llm_reflect":
                            raise IncompleteEvaluation(proposal.get("proposal_reason", "No valid model-generated patch."))
                        stage = "apply_to_candidate"
                        updated = candidate_evolver.apply_proposal(proposal)
                        entry["candidate_card_version"] = updated.version
                    candidate_sha256 = _fingerprint(candidate.snapshot())
                    entry["candidate_skill_sha256"] = candidate_sha256
                    stage = "validate"
                    precise_delta = None
                    if paired_gate:
                        stage = "validate_pair"
                        assessments = {}
                        errors = {}
                        for role, library, output in (("parent", active, parent_dir), ("candidate", candidate, directory)):
                            try:
                                assessments[role] = self._evaluate(
                                    library, memory, output, game_prefix=f"gen{generation:02d}_{role}",
                                    policy=active_policy if role == "parent" else candidate_policy,
                                )
                            except Exception as exc:
                                errors[role] = f"{type(exc).__name__}: {exc}"
                        if "parent" in assessments:
                            current, current_results = assessments["parent"]
                            entry.update(metrics_before=current, score_before=current["composite_score"])
                            if report["baseline_score"] is None:
                                report.update(baseline_metrics=current, baseline_score=current["composite_score"])
                        if "candidate" in assessments:
                            metrics, candidate_results = assessments["candidate"]
                            entry.update(metrics_after=metrics, score_after=metrics["composite_score"])
                        if errors:
                            entry["evaluation_errors"] = errors
                            raise IncompleteEvaluation(" | ".join(f"{role}: {error}" for role, error in errors.items()))
                        precise_delta = Fraction(metrics["composite_score_fraction"]) - Fraction(current["composite_score_fraction"])
                        entry["delta_fraction"] = str(precise_delta)
                        delta = round(float(precise_delta), 6)
                    else:
                        metrics, candidate_results = self._evaluate(candidate, memory, directory)
                        delta = round(metrics["composite_score"] - current["composite_score"], 6)
                    pairs = {
                        split: _puzzle_pairing(current_results[split], candidate_results[split], proposal["skill_id"])
                        for split in ("holdout", "regression")
                    }
                    _write_json(directory / "paired_puzzles.json", pairs)
                    exact_gain = pairs["holdout"]["net_exact_gain"]
                    regressions = pairs["regression"]["regressed_ids"]
                    reasons = self._gate_reasons(delta, exact_gain, regressions, precise_delta)
                    entry.update(
                        score_after=metrics["composite_score"], delta=delta, metrics_after=metrics,
                        holdout_exact_gain=exact_gain, regression_lost_ids=regressions, gate_reasons=reasons,
                        paired_puzzles_file="paired_puzzles.json",
                    )
                    if reasons:
                        entry.update(status="rejected", failure_analysis=" ".join(reasons))
                    else:
                        stage = "promote"
                        if self.policy_proposer is not None:
                            active_policy = candidate_policy
                        else:
                            self._promote(proposal["skill_id"], active, candidate)
                        active, active_sha256 = candidate, candidate_sha256
                        current, current_results = metrics, candidate_results
                        entry.update(status="accepted", failure_analysis="")
            except Exception as exc:
                entry.update(status="incomplete", failed_stage=stage, failure_analysis=f"{type(exc).__name__}: {exc}")

            status = entry["status"]
            archive = directory / f"{status}.json"
            entry["archive_path"] = str(archive)
            _write_json(archive, entry)
            report["generations"].append(entry)
            report[f"{status}_count"] += 1
            report.update(num_generations=generation, final_score=current.get("composite_score"), final_skill_sha256=active_sha256)
            self._save_history(report)

        report.update(
            status="incomplete" if report["incomplete_count"] else "completed",
            final_score=current.get("composite_score"),
            final_skill_sha256=active_sha256,
        )
        if self.policy_proposer is not None:
            final_policy = asdict(active_policy) if active_policy is not None else None
            _write_json(run_dir / "final_policy.json", final_policy)
            report["final_version_sha256"] = _fingerprint([active_sha256, final_policy])
        self._save_history(report)
        return report

    def _save_history(self, report: Dict[str, Any]) -> None:
        report["updated_at_utc"] = datetime.now(timezone.utc).isoformat()
        _write_json(Path(report["history_path"]), report)
        _write_json(self.output_dir / "evolution_history.json", report)
