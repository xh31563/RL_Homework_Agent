"""Gated Recursive Self-Improvement (RSI) Evolution Loop for AGE-Gomoku.

实现完整带评测闸门的自演化闭环：
Play/Eval -> Diagnose -> Snapshot Skills -> Mutate Skill -> Gate Validate -> Promote or Rollback + Archive!
每次演化生成 `evolution_history.json`，同时将所有被拒绝（Rollback）的尝试归档保存，
包含修改前/后指标、Unified Diff 与失败原因分析，直接支撑课程报告的失败案例分析。
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from src.arena.evaluator import run_series
from src.arena.opponents import RuleGreedyOpponent
from src.common.schemas import PuzzleCase
from src.evolution.evolver import SkillEvolver

__author__ = "Member D (Arena, RSI Evolution & Visualization)"


class RSIEvolutionLoop:
    """Gated RSI controller that only promotes Skill mutations verified to improve benchmark scores."""

    def __init__(
        self,
        engine_factory: Callable[[], Any],
        skill_library: Any,
        memory_store: Any,
        puzzles: List[PuzzleCase],
        evolver: SkillEvolver,
        output_dir: str,
        opponent_factory: Optional[Callable[..., Any]] = None,
        validation_games: int = 0,
        min_improvement: float = 1e-6,
        puzzle_weight: float = 0.7,
        game_weight: float = 0.3,
        puzzle_evaluator: Optional[Callable[..., Dict[str, Any]]] = None,
    ) -> None:
        self.engine_factory = engine_factory
        self.skill_library = skill_library
        self.memory_store = memory_store
        self.puzzles = list(puzzles)
        self.evolver = evolver
        self.output_dir = Path(output_dir).resolve()
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.opponent_factory = opponent_factory or (lambda idx: RuleGreedyOpponent(seed=26 + idx))
        self.validation_games = max(0, int(validation_games))
        self.min_improvement = float(min_improvement)
        self.puzzle_weight = float(puzzle_weight)
        self.game_weight = float(game_weight)
        self._puzzle_evaluator = puzzle_evaluator

    def _eval_puzzles(self, engine: Any) -> Dict[str, Any]:
        if self._puzzle_evaluator is not None:
            return self._puzzle_evaluator(engine, puzzles=self.puzzles)
        from benchmarks.puzzles.puzzle_runner import evaluate_puzzles

        return evaluate_puzzles(engine, puzzles=self.puzzles)

    def evaluate_current(self) -> Dict[str, Any]:
        """Evaluate current SkillLibrary state on puzzles + optional validation games."""
        engine = self.engine_factory()
        puzzle_res: Dict[str, Any] = {
            "total": 0,
            "exact_hits": 0,
            "acceptable_hits": 0,
            "accuracy": 0.0,
            "acceptable_accuracy": 0.0,
            "failed_puzzles": [],
        }
        if self.puzzles:
            puzzle_res = self._eval_puzzles(engine)

        puzzle_exact = float(puzzle_res.get("accuracy", 0.0))
        puzzle_acc = float(puzzle_res.get("acceptable_accuracy", puzzle_exact))
        # Composite puzzle quality rewards exact hits primarily and acceptable hits secondarily
        puzzle_quality = 0.75 * puzzle_exact + 0.25 * puzzle_acc

        game_summary: Optional[Dict[str, Any]] = None
        game_score_rate = 0.0
        if self.validation_games > 0:
            series = run_series(
                agent_factory=lambda _idx: self.engine_factory(),
                opponent_factory=self.opponent_factory,
                num_games=self.validation_games,
                swap_sides=True,
            )
            game_score_rate = float(series["score_rate"])
            game_summary = {k: v for k, v in series.items() if k != "records"}

            # Feed any lost validation games through BlunderCritic if available
            try:
                from src.memory.blunder_critic import BlunderCritic

                critic = BlunderCritic(llm_client=None)
                for idx, rec in enumerate(series["records"]):
                    our_side = 1 if idx % 2 == 0 else -1
                    if rec.winner == -our_side:
                        cases = critic.reflect_and_extract(rec, losing_side=our_side)
                        if cases and hasattr(self.memory_store, "add_cases"):
                            self.memory_store.add_cases(cases)
            except Exception:
                pass

        if self.puzzles and self.validation_games > 0:
            w_sum = self.puzzle_weight + self.game_weight
            composite = (self.puzzle_weight * puzzle_quality + self.game_weight * game_score_rate) / max(w_sum, 1e-9)
        elif self.puzzles:
            composite = puzzle_quality
        else:
            composite = game_score_rate

        return {
            "composite_score": round(composite, 6),
            "puzzle_accuracy": round(puzzle_exact, 4),
            "puzzle_acceptable_accuracy": round(puzzle_acc, 4),
            "puzzle_exact_hits": int(puzzle_res.get("exact_hits", 0)),
            "puzzle_total": int(puzzle_res.get("total", len(self.puzzles))),
            "failed_puzzles": list(puzzle_res.get("failed_puzzles", [])),
            "game_score_rate": round(game_score_rate, 4) if game_summary is not None else None,
            "game_summary": game_summary,
        }

    def _compact_metrics(self, eval_result: Dict[str, Any]) -> Dict[str, Any]:
        """Strip bulky per-puzzle lists when serializing summary metrics."""
        return {
            "composite_score": eval_result["composite_score"],
            "puzzle_accuracy": eval_result["puzzle_accuracy"],
            "puzzle_acceptable_accuracy": eval_result["puzzle_acceptable_accuracy"],
            "puzzle_exact_hits": eval_result["puzzle_exact_hits"],
            "puzzle_total": eval_result["puzzle_total"],
            "failed_count": len(eval_result.get("failed_puzzles", [])),
            "game_score_rate": eval_result["game_score_rate"],
        }

    def _archive_branch(self, gen: int, status: str, record: Dict[str, Any]) -> str:
        sub = "accepted_attempts" if status == "accepted" else "rejected_attempts"
        arch_dir = self.output_dir / sub
        arch_dir.mkdir(parents=True, exist_ok=True)
        path = arch_dir / f"gen_{gen:02d}_{record['skill_id']}.json"
        path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        return str(path)

    def run(self, num_generations: int = 2) -> Dict[str, Any]:
        """Execute `num_generations` cycles of Gated RSI Evolution and save `evolution_history.json`."""
        started_at = datetime.now(timezone.utc).isoformat()
        baseline = self.evaluate_current()
        current_best = baseline

        generations_log: List[Dict[str, Any]] = []
        rejected_history: List[Dict[str, Any]] = []
        accepted_count = 0
        rejected_count = 0

        for gen in range(1, num_generations + 1):
            # 1. Diagnose
            failure_summary: Dict[str, Any] = {"total_cases": 0, "top_threat_tags": [], "recent_lessons": [], "summary_text": ""}
            if self.memory_store is not None and hasattr(self.memory_store, "summarize_frequent_failures"):
                failure_summary = self.memory_store.summarize_frequent_failures(limit=10)
            failed_puzzles = current_best.get("failed_puzzles", [])

            # 2. Snapshot current skills atomically before mutation
            snapshot = self.skill_library.snapshot()

            # 3. Propose & apply mutation to one Skill .md file
            proposal = self.evolver.propose_mutation(
                failure_summary=failure_summary,
                failed_puzzles=failed_puzzles,
                generation=gen,
                rejected_history=rejected_history,
            )
            self.evolver.apply_proposal(proposal)

            # 4. Gate validate mutated skills
            candidate_eval = self.evaluate_current()
            score_before = current_best["composite_score"]
            score_after = candidate_eval["composite_score"]
            delta = round(score_after - score_before, 6)

            metrics_before = self._compact_metrics(current_best)
            # 5. Promote if strictly improved over threshold; otherwise Rollback + Archive
            if delta > self.min_improvement:
                status = "accepted"
                accepted_count += 1
                failure_analysis = ""
                current_best = candidate_eval
            else:
                status = "rejected"
                rejected_count += 1
                self.skill_library.restore(snapshot)
                if delta < 0:
                    failure_analysis = (
                        f"Regression detected (delta={delta:+.4f}): editing `{proposal['skill_id']}` degraded "
                        f"composite validation score from {score_before:.4f} to {score_after:.4f}. "
                        f"Likely caused by over-constraining prompt guidance or conflicting tactical priority. "
                        f"Rolled back cleanly to pre-mutation snapshot."
                    )
                else:
                    failure_analysis = (
                        f"No measurable gain (delta={delta:+.4f} <= threshold {self.min_improvement:.4f}): "
                        f"editing `{proposal['skill_id']}` failed to solve additional failed puzzles or win more games. "
                        f"Rolled back cleanly to avoid prompt bloat."
                    )

            gen_entry: Dict[str, Any] = {
                "generation": gen,
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "status": status,
                "skill_id": proposal["skill_id"],
                "old_version": proposal.get("old_version", ""),
                "new_version": proposal.get("new_version", ""),
                "mode": proposal.get("mode", ""),
                "hypothesis": proposal["hypothesis"],
                "diff_summary": proposal["diff_summary"],
                "score_before": score_before,
                "score_after": score_after,
                "delta": delta,
                "metrics_before": metrics_before,
                "metrics_after": self._compact_metrics(candidate_eval),
                "failure_analysis": failure_analysis,
            }
            gen_entry["archive_path"] = self._archive_branch(gen, status, gen_entry)
            generations_log.append(gen_entry)
            if status == "rejected":
                rejected_history.append(gen_entry)

            # Save history incrementally after every generation
            history_payload = {
                "started_at_utc": started_at,
                "updated_at_utc": datetime.now(timezone.utc).isoformat(),
                "num_generations": len(generations_log),
                "min_improvement": self.min_improvement,
                "baseline_score": baseline["composite_score"],
                "baseline_metrics": self._compact_metrics(baseline),
                "final_score": current_best["composite_score"],
                "final_metrics": self._compact_metrics(current_best),
                "accepted_count": accepted_count,
                "rejected_count": rejected_count,
                "generations": generations_log,
            }
            history_path = self.output_dir / "evolution_history.json"
            history_path.write_text(json.dumps(history_payload, ensure_ascii=False, indent=2), encoding="utf-8")

        history_path = self.output_dir / "evolution_history.json"
        if not generations_log:
            history_payload = {
                "started_at_utc": started_at,
                "updated_at_utc": datetime.now(timezone.utc).isoformat(),
                "num_generations": 0,
                "min_improvement": self.min_improvement,
                "baseline_score": baseline["composite_score"],
                "baseline_metrics": self._compact_metrics(baseline),
                "final_score": current_best["composite_score"],
                "final_metrics": self._compact_metrics(current_best),
                "accepted_count": 0,
                "rejected_count": 0,
                "generations": [],
            }
            history_path.write_text(json.dumps(history_payload, ensure_ascii=False, indent=2), encoding="utf-8")

        history_payload["history_path"] = str(history_path)
        return history_payload
