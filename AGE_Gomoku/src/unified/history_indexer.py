"""Read-only adapter normalizing all A/B/C/D historical experiment artifacts into Result Schema v2."""
from __future__ import annotations

import argparse
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import subprocess
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from src.unified.result_schema import (
    RESULT_SCHEMA_VERSION,
    build_arena_metrics,
    build_arena_metrics_from_games,
    build_puzzle_metrics,
    build_telemetry_metrics,
    safe_rate,
    validate_result_v2,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = PROJECT_ROOT.parent
DEFAULT_OUTPUT_DIR = REPO_ROOT / "docs" / "unified_results"
INDEX_FILENAME = "unified_experiments_index.json"
SUMMARY_MD_FILENAME = "README.md"
FROZEN_ARCHIVE_TIMESTAMP = "2026-12-26T00:00:00Z"


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _git_head() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short=7", "HEAD"],
            cwd=REPO_ROOT,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except Exception:
        return "unknown"


def _artifact_hashes(rel_paths: Sequence[str]) -> Tuple[List[str], Dict[str, str]]:
    paths = list(dict.fromkeys(rel_paths))
    hashes = {rel: _sha256_file(REPO_ROOT / rel) for rel in paths}
    return paths, hashes


def _empty_puzzle_metrics() -> Dict[str, Any]:
    return build_puzzle_metrics(planned=0, completed=0, scored=0, failed=0, legal_count=0, exact_hits=None)


def _empty_arena_metrics() -> Dict[str, Any]:
    return build_arena_metrics(planned_games=0, wins=0, draws=0, losses=0, completed_games=0)


def _wrap_historical_v2(
    *,
    experiment_id: str,
    title: str,
    member: str,
    summary_note: str,
    artifact_paths: Sequence[str],
    task_types: Sequence[str],
    model: str,
    arms: Mapping[str, Any],
    use_puzzle_objective: Optional[bool] = None,
    puzzle_suite: Optional[str] = None,
    puzzle_candidate_radius: Optional[int] = None,
    arena_candidate_radius: Optional[int] = None,
    opening_mode: Optional[str] = None,
    opponents: Sequence[str] = (),
    paired_comparisons: Optional[List[Dict[str, Any]]] = None,
    git_commit: str = "98d9d70",
) -> Dict[str, Any]:
    paths, hashes = _artifact_hashes(artifact_paths)
    record: Dict[str, Any] = {
        "schema_version": RESULT_SCHEMA_VERSION,
        "experiment_id": experiment_id,
        "title": title,
        "member": member,
        "summary_note": summary_note,
        "created_at_utc": FROZEN_ARCHIVE_TIMESTAMP,
        "git_commit": git_commit,
        "source_kind": "historical_archive_adapter",
        "original_artifact_paths": paths,
        "original_artifact_sha256": hashes,
        "protocol": {
            "task_types": list(task_types),
            "model": model,
            "reflect_model": model,
            "mock": model in ("none", "none/mock", "mock"),
            "temperature": 0.0,
            "use_json_schema": False,
            "thinking_disabled": True,
            "puzzle_suite": puzzle_suite,
            "use_puzzle_objective": use_puzzle_objective,
            "puzzle_candidate_radius": puzzle_candidate_radius,
            "arena_candidate_radius": arena_candidate_radius,
            "opening_mode": opening_mode,
            "opponents": list(opponents),
            "swap_sides": True,
        },
        "arms": dict(arms),
        "paired_comparisons": list(paired_comparisons or []),
    }
    validate_result_v2(record)
    return record


# ---------------------------------------------------------------------------
# Member A Historical Adapter
# ---------------------------------------------------------------------------
def _adapt_member_a() -> List[Dict[str, Any]]:
    csv_rel = "AGE_Gomoku/docs/member_a/A_arena_summary.csv"
    rep_rel = "AGE_Gomoku/docs/member_a/A_EXPERIMENT_REPORT.md"
    v1_rel = "AGE_Gomoku/benchmarks/member_a/cases_v1.json"
    v2_rel = "AGE_Gomoku/benchmarks/member_a/cases_v2.json"

    rows = list(csv.DictReader((REPO_ROOT / csv_rel).open(encoding="utf-8-sig")))
    arms: Dict[str, Any] = {}
    for grp in ("Baseline", "TAAR"):
        g_rows = [r for r in rows if r["group"] == grp]
        norm_games = [
            {
                "completed": True,
                "outcome": "win" if r["win"].strip().lower() == "true" else "loss",
                "side": r["side"].strip(),
                "moves": int(r["moves"]),
            }
            for r in g_rows
        ]
        calls = sum(int(r["api_calls"]) for r in g_rows)
        p_tok = sum(int(r["prompt_tokens"]) for r in g_rows)
        c_tok = sum(int(r["completion_tokens"]) for r in g_rows)
        lat = sum(int(float(r["latency_ms"])) for r in g_rows)
        decisions = sum(int(r["decisions"]) for r in g_rows)
        proofs = sum(int(r["proof"]) for r in g_rows)
        arms[grp] = {
            "agent_manifest": {"member": "A", "group": grp, "taar_enabled": grp == "TAAR"},
            "puzzles": _empty_puzzle_metrics(),
            "arena": build_arena_metrics_from_games(norm_games),
            "telemetry": build_telemetry_metrics(
                logical_api_calls=calls,
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                total_latency_ms=lat,
                avg_turn_latency_ms=(lat / decisions) if decisions else None,
                forcing_guard_triggers=proofs,
            ),
        }

    return [
        _wrap_historical_v2(
            experiment_id="A06_taar_arena_and_benchmarks",
            title="成员 A TAAR 效率消融与 8 盘 Greedy 换边对局",
            member="A",
            summary_note="Baseline 与 TAAR 各 4 盘均 2 胜 2 负；TAAR 逻辑调用下降 39.3%（206→125），总 Token 下降 32.0%（1,939,768→1,319,206）。",
            artifact_paths=[csv_rel, rep_rel, v1_rel, v2_rel],
            task_types=["full_games"],
            model="deepseek-chat",
            arms=arms,
            use_puzzle_objective=False,
            arena_candidate_radius=2,
            opening_mode="empty",
            opponents=["greedy"],
        )
    ]


# ---------------------------------------------------------------------------
# Member B Historical Adapters
# ---------------------------------------------------------------------------
def _adapt_member_b() -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []

    # B00: v4_tactical_v3_full
    b00_rel = "AGE_Gomoku/reports/v4_tactical_v3_full/dec09_paired_summary.json"
    b00 = json.loads((REPO_ROOT / b00_rel).read_text(encoding="utf-8"))
    b00_arms = {}
    for mode, sc in b00["scores"].items():
        b00_arms[mode] = {
            "agent_manifest": {"member": "B", "skill_mode": mode, "skill_library": "v3"},
            "puzzles": build_puzzle_metrics(
                planned=int(b00["expected_questions"]),
                completed=int(sc["completed"]),
                exact_hits=int(sc["correct"]),
            ),
            "arena": _empty_arena_metrics(),
            "telemetry": build_telemetry_metrics(
                logical_api_calls=None,
                prompt_tokens=int(sc["input_tokens"]),
                completion_tokens=None,
            ),
        }
    records.append(
        _wrap_historical_v2(
            experiment_id="B00_v4_tactical_v3_paired",
            title="成员 B v4 主评测 44 题（v3 战术卡库首轮三组对照）",
            member="B",
            summary_note="44 道主评测题（共同完成 42 题）：none 30/44、all 39/42（缺 2 题）、dynamic 38/44。",
            artifact_paths=[b00_rel],
            task_types=["objective_puzzles"],
            model=b00["model"],
            arms=b00_arms,
            use_puzzle_objective=True,
            puzzle_suite="v4",
            puzzle_candidate_radius=1,
        )
    )

    # B01: v4_live_validation
    b01_rel = "AGE_Gomoku/reports/v4_live_validation/paired_summary.json"
    b01 = json.loads((REPO_ROOT / b01_rel).read_text(encoding="utf-8"))
    b01_arms = {}
    for mode, sc in b01["modes"].items():
        b01_arms[mode] = {
            "agent_manifest": {"member": "B", "skill_mode": mode, "skill_library": "v2"},
            "puzzles": build_puzzle_metrics(
                planned=int(b01["common_primary"]),
                completed=int(sc["completed_primary"]),
                exact_hits=int(sc["exact_primary"]),
            ),
            "arena": _empty_arena_metrics(),
            "telemetry": build_telemetry_metrics(
                logical_api_calls=None,
                prompt_tokens=int(sc["tokens"]),
                completion_tokens=None,
            ),
        }
    records.append(
        _wrap_historical_v2(
            experiment_id="B01_v4_live_validation",
            title="成员 B v4 主评测 44 题 + 6 回归题完整三组验证",
            member="B",
            summary_note="44 道主评测题零缺漏：none 32/44、all 35/44、dynamic 35/44（另 6 道回归题三组均 6/6）。",
            artifact_paths=[b01_rel],
            task_types=["objective_puzzles"],
            model=b01["model"],
            arms=b01_arms,
            use_puzzle_objective=True,
            puzzle_suite="v4",
            puzzle_candidate_radius=1,
        )
    )

    # B02: gomocup_2026 (with objective, 48 puzzles)
    b02_rel = "AGE_Gomoku/reports/gomocup_2026/summary.json"
    b02_csv = "AGE_Gomoku/reports/gomocup_2026/per_puzzle.csv"
    b02 = json.loads((REPO_ROOT / b02_rel).read_text(encoding="utf-8"))
    b02_arms = {}
    planned_48 = int(b02["pooled"]["planned"])
    for mode, sc in b02["pooled"]["scores"].items():
        comp = sum(int(v) for v in sc["decision_paths"].values())
        b02_arms[mode] = {
            "agent_manifest": {"member": "B", "skill_mode": mode, "skill_library": "v3"},
            "puzzles": build_puzzle_metrics(
                planned=planned_48,
                completed=comp,
                exact_hits=int(sc["correct"]),
            ),
            "arena": _empty_arena_metrics(),
            "telemetry": build_telemetry_metrics(
                logical_api_calls=comp * 2,
                prompt_tokens=int(sc["input_tokens"]),
                completion_tokens=None,
            ),
        }
    records.append(
        _wrap_historical_v2(
            experiment_id="B02_gomocup_2026_with_objective",
            title="成员 B Gomocup 2026 冻结 48 题（带题面目标）三组评测",
            member="B",
            summary_note="48 题全部完成：none 34/48（70.8%）、all 42/48（87.5%）、dynamic 43/48（89.6%，输入 Token 比 all 省 23.2%）。",
            artifact_paths=[b02_rel, b02_csv],
            task_types=["objective_puzzles"],
            model=b02["model"],
            arms=b02_arms,
            use_puzzle_objective=True,
            puzzle_suite="gomocup",
            puzzle_candidate_radius=1,
        )
    )

    # B03: gomocup_2026/no_objective_extension (32 puzzles without objective)
    b03_rel = "AGE_Gomoku/reports/gomocup_2026/no_objective_extension/paired_summary.json"
    b03_csv = "AGE_Gomoku/reports/gomocup_2026/no_objective_extension/per_puzzle.csv"
    b03 = json.loads((REPO_ROOT / b03_rel).read_text(encoding="utf-8"))
    b03_arms = {}
    b03_model = b03["configuration"]["dynamic"]["model"]
    for mode, sc in b03["modes"].items():
        b03_arms[mode] = {
            "agent_manifest": {"member": "B", "skill_mode": mode, "skill_library": "v3", "objective": False},
            "puzzles": build_puzzle_metrics(
                planned=int(sc["total"]),
                completed=int(sc["completed"]),
                exact_hits=int(sc["exact_hits"]),
                acceptable_hits=int(sc["acceptable_hits"]),
            ),
            "arena": _empty_arena_metrics(),
            "telemetry": build_telemetry_metrics(
                logical_api_calls=int(sc["completed"]) * 2,
                prompt_tokens=int(sc["prompt_tokens"]),
                completion_tokens=None,
                forcing_guard_triggers=int(sc.get("forcing_guard_interventions", 0)),
            ),
        }
    records.append(
        _wrap_historical_v2(
            experiment_id="B03_gomocup_2026_no_objective_32",
            title="成员 B Gomocup 2026 扩展 32 题（无题面目标盲测）三组配对评测",
            member="B",
            summary_note="无题目目标提示下 96 题次零失败：none 17/32（53.1%）、all 22/32（68.8%）、dynamic 19/32（59.4%，省 24.3% 输入 Token）。",
            artifact_paths=[b03_rel, b03_csv],
            task_types=["blind_tactical_puzzles"],
            model=b03_model,
            arms=b03_arms,
            use_puzzle_objective=False,
            puzzle_suite="gomocup",
            puzzle_candidate_radius=1,
        )
    )

    return records


# ---------------------------------------------------------------------------
# Member C Historical Adapters (All 25 Catalog Phases)
# ---------------------------------------------------------------------------
def _adapt_member_c_entry(entry: Mapping[str, Any], default_model: str) -> Dict[str, Any]:
    eid = str(entry["id"])
    title = f"成员 C [{eid}] {entry['title']}"
    model = str(entry.get("model") or default_model)
    ev_list = list(entry["evidence"])
    first_path = REPO_ROOT / ev_list[0]
    kind = str(entry["kind"])
    summary_text = str(entry["summary"])

    arms: Dict[str, Any] = {}
    task_types: List[str] = ["diagnostic_audit"]
    use_obj: Optional[bool] = None
    p_radius: Optional[int] = None
    a_radius: Optional[int] = None
    opening_mode: Optional[str] = None
    opponents: List[str] = []

    if first_path.suffix == ".json":
        data = json.loads(first_path.read_text(encoding="utf-8"))
    else:
        data = {}

    if eid in ("M02", "M03"):
        task_types = ["objective_puzzles"]
        use_obj, p_radius = True, 1
        groups_obj = data.get("groups", {})
        for outer_k, sub in groups_obj.items():
            if isinstance(sub, dict) and "assigned" in sub:
                items = [(outer_k, sub)]
            elif isinstance(sub, dict):
                items = [(f"{outer_k}_{ik}", iv) for ik, iv in sub.items() if isinstance(iv, dict) and "completed" in iv]
            else:
                items = []
            for arm_name, st in items:
                arms[arm_name] = {
                    "agent_manifest": {"phase": eid, "arm": arm_name},
                    "puzzles": build_puzzle_metrics(
                        planned=int(st.get("assigned", st.get("completed", 30))),
                        completed=int(st["completed"]),
                        exact_hits=int(st["correct"]),
                    ),
                    "arena": _empty_arena_metrics(),
                    "telemetry": build_telemetry_metrics(
                        logical_api_calls=int(st.get("wire_attempts", 0)),
                        prompt_tokens=int(st.get("prompt_tokens", 0)),
                        completion_tokens=int(st.get("completion_tokens", 0)),
                        total_latency_ms=int(st.get("elapsed_ms", 0)),
                    ),
                }
    elif eid == "M04":
        task_types = ["natural_regret_puzzles"]
        use_obj, p_radius = False, 1
        deep = json.loads((REPO_ROOT / ev_list[-1]).read_text(encoding="utf-8"))
        q_raw = deep.get("questions", 30)
        total_q = int(q_raw) if isinstance(q_raw, int) else (len(q_raw) or 30)
        for arm_name, st in deep["arms"].items():
            arms[arm_name] = {
                "agent_manifest": {"phase": eid, "arm": arm_name, "referee": "rapfi_4x"},
                "puzzles": build_puzzle_metrics(
                    planned=total_q,
                    completed=total_q - int(st.get("errors", 0)),
                    exact_hits=None,
                    near_optimal_100=int(st["near_optimal"]),
                    within_50=int(st["within_50"]),
                    within_200=int(st["within_200"]),
                    median_regret=float(st["median_regret"]),
                    mean_regret=float(st["mean_regret"]),
                ),
                "arena": _empty_arena_metrics(),
                "telemetry": build_telemetry_metrics(logical_api_calls=None, prompt_tokens=None, completion_tokens=None),
            }
    elif eid == "M05":
        task_types = ["natural_regret_puzzles"]
        use_obj, p_radius = False, 1
        q_raw = data.get("questions", 30)
        total_q = int(q_raw) if isinstance(q_raw, int) else (len(q_raw) or 30)
        for var_name, var_data in data["variants"].items():
            counts = var_data["external_budgets"]["primary"]["counts"]
            for m_key, hit_n in counts.items():
                arm_label = f"{var_name}_{m_key}"
                arms[arm_label] = {
                    "agent_manifest": {"phase": eid, "variant": var_name, "memory": m_key},
                    "puzzles": build_puzzle_metrics(
                        planned=total_q,
                        completed=total_q,
                        exact_hits=None,
                        near_optimal_100=int(hit_n),
                    ),
                    "arena": _empty_arena_metrics(),
                    "telemetry": build_telemetry_metrics(logical_api_calls=None, prompt_tokens=None, completion_tokens=None),
                }
    elif eid in ("M06", "M07", "M08"):
        task_types = ["full_games"]
        opening_mode = "balanced_prefixes"
        opponents = ["rapfi"]
        a_radius = 14 if eid in ("M07", "M08") else 2
        for arm_name, st in data["groups"].items():
            outc = st.get("outcomes", {})
            w = int(outc.get("win", 0))
            d = int(outc.get("draw", 0))
            l = int(outc.get("loss", 0))
            comp = int(st.get("completed", w + d + l))
            target = int(st.get("target", comp))
            arms[arm_name] = {
                "agent_manifest": {"phase": eid, "arm": arm_name},
                "puzzles": _empty_puzzle_metrics(),
                "arena": build_arena_metrics(
                    planned_games=target,
                    completed_games=comp,
                    wins=w,
                    draws=d,
                    losses=l,
                ),
                "telemetry": build_telemetry_metrics(
                    logical_api_calls=st.get("actual_calls"),
                    prompt_tokens=st.get("prompt_tokens_recorded"),
                    completion_tokens=st.get("completion_tokens_recorded"),
                    memory_hit_decisions=int(st.get("local_hit_turns", 0)) + int(st.get("whole_hit_turns", 0)),
                    memory_candidate_supplements=int(st.get("supplement_turns", 0)),
                ),
            }
    elif eid == "T01":
        task_types = ["objective_puzzles"]
        use_obj, p_radius = True, 1
        for arm_name, st in data["puzzle_arms"].items():
            arms[arm_name] = {
                "agent_manifest": {"phase": eid, "arm": arm_name},
                "puzzles": build_puzzle_metrics(
                    planned=int(st["decisions"]),
                    completed=int(st["decisions"]),
                    exact_hits=int(st["correct"]),
                ),
                "arena": _empty_arena_metrics(),
                "telemetry": build_telemetry_metrics(logical_api_calls=int(st["decisions"]), prompt_tokens=None, completion_tokens=None),
            }
    elif eid in ("A01", "A02", "A05"):
        task_types = ["objective_puzzles"]
        use_obj, p_radius = True, 1
        for arm_name, st in data["groups"].items():
            comp = int(st["completed"])
            failed = int(st.get("failed", 0))
            arms[arm_name] = {
                "agent_manifest": {"phase": eid, "arm": arm_name},
                "puzzles": build_puzzle_metrics(
                    planned=comp + failed,
                    completed=comp,
                    failed=failed,
                    exact_hits=int(st["correct"]),
                ),
                "arena": _empty_arena_metrics(),
                "telemetry": build_telemetry_metrics(
                    logical_api_calls=st.get("logical_model_calls"),
                    prompt_tokens=None,
                    completion_tokens=None,
                    safety_gate_retries=int(st.get("safety_retries", 0)),
                ),
            }
    elif eid == "H50":
        task_types = ["natural_regret_puzzles"]
        use_obj, p_radius = False, 1
        for arm_name, st in data["groups"].items():
            arms[arm_name] = {
                "agent_manifest": {"phase": eid, "arm": arm_name},
                "puzzles": build_puzzle_metrics(
                    planned=int(st["scheduled"]),
                    completed=int(st["completed"]),
                    failed=int(st.get("failed", 0)),
                    exact_hits=None,
                    near_optimal_100=int(st["near_optimal_100"]),
                    within_50=int(st["within_50"]),
                    within_200=int(st["within_200"]),
                    median_regret=float(st["median_regret"]),
                    mean_regret=float(st["mean_regret"]),
                ),
                "arena": _empty_arena_metrics(),
                "telemetry": build_telemetry_metrics(
                    logical_api_calls=None,
                    prompt_tokens=None,
                    completion_tokens=None,
                    skill_routed_decisions=int(st.get("skill_injected", 0)),
                    memory_hit_decisions=int(st.get("memory_injected", 0)),
                ),
            }
    elif eid == "G240":
        task_types = ["full_games"]
        opening_mode, a_radius, opponents = "balanced_prefixes", 1, ["rapfi"]
        for arm_name, st in data["groups"].items():
            arms[arm_name] = {
                "agent_manifest": {"phase": eid, "arm": arm_name},
                "puzzles": _empty_puzzle_metrics(),
                "arena": build_arena_metrics(
                    planned_games=int(st["scheduled"]),
                    completed_games=int(st["completed"]),
                    wins=int(st["win"]),
                    draws=int(st["draw"]),
                    losses=int(st["loss"]),
                ),
                "telemetry": build_telemetry_metrics(
                    logical_api_calls=None,
                    prompt_tokens=None,
                    completion_tokens=None,
                    skill_routed_decisions=int(st.get("skill_injected_turns", 0)),
                    memory_hit_decisions=int(st.get("memory_injected_turns", 0)),
                ),
            }
    elif eid in ("E1", "E2"):
        task_types = ["natural_regret_puzzles"]
        use_obj, p_radius = False, 1
        rows = data.get("results", [])
        arm_keys = list(rows[0]["answers"].keys()) if rows else []
        for arm_name in arm_keys:
            ans_list = [r["answers"][arm_name] for r in rows if arm_name in r["answers"]]
            comp_list = [a for a in ans_list if a.get("status") == "complete"]
            regrets = sorted(float(a["regret"]) for a in comp_list if isinstance(a.get("regret"), (int, float)))
            med = regrets[len(regrets) // 2] if regrets else None
            arms[arm_name] = {
                "agent_manifest": {"phase": eid, "arm": arm_name, "review_only": True},
                "puzzles": build_puzzle_metrics(
                    planned=len(rows),
                    completed=len(comp_list),
                    exact_hits=None,
                    near_optimal_100=sum(1 for a in comp_list if a.get("near_optimal")),
                    within_50=sum(1 for a in comp_list if a.get("within_50")),
                    within_200=sum(1 for a in comp_list if a.get("within_200")),
                    median_regret=med,
                ),
                "arena": _empty_arena_metrics(),
                "telemetry": build_telemetry_metrics(logical_api_calls=len(comp_list), prompt_tokens=None, completion_tokens=None),
            }
    elif eid == "G30":
        task_types = ["full_games"]
        opening_mode, a_radius, opponents = "balanced_prefixes", 1, ["rapfi"]
        fin = data["final"]
        w, d, l = int(fin.get("win", 0)), int(fin.get("draw", 0)), int(fin.get("loss", 0))
        inc = int(fin.get("incomplete", 0))
        arms["a_revised"] = {
            "agent_manifest": {"phase": eid, "arm": "a_revised"},
            "puzzles": _empty_puzzle_metrics(),
            "arena": build_arena_metrics(
                planned_games=w + d + l + inc,
                completed_games=w + d + l,
                wins=w,
                draws=d,
                losses=l,
            ),
            "telemetry": build_telemetry_metrics(logical_api_calls=None, prompt_tokens=None, completion_tokens=None),
        }
    elif eid == "G90":
        task_types = ["full_games"]
        opening_mode, a_radius, opponents = "balanced_prefixes", 1, ["rapfi"]
        for arm_name, st in data["groups"].items():
            w = int(st.get("win", 0))
            d = int(st.get("draw", 0))
            l = int(st.get("loss", 0))
            sched = int(st.get("scheduled", 30))
            arms[arm_name] = {
                "agent_manifest": {
                    "phase": eid,
                    "arm": arm_name,
                    "referenced_from_G30": (arm_name == "a"),
                },
                "puzzles": _empty_puzzle_metrics(),
                "arena": build_arena_metrics(
                    planned_games=sched,
                    completed_games=w + d + l,
                    wins=w,
                    draws=d,
                    losses=l,
                ),
                "telemetry": build_telemetry_metrics(logical_api_calls=None, prompt_tokens=None, completion_tokens=None),
            }

    if not arms:
        arms[eid] = {
            "agent_manifest": {"phase": eid, "kind": kind},
            "puzzles": _empty_puzzle_metrics(),
            "arena": _empty_arena_metrics(),
            "telemetry": build_telemetry_metrics(logical_api_calls=None, prompt_tokens=None, completion_tokens=None),
        }

    return _wrap_historical_v2(
        experiment_id=f"C_{eid}",
        title=title,
        member="C",
        summary_note=summary_text,
        artifact_paths=ev_list,
        task_types=task_types,
        model=model,
        arms=arms,
        use_puzzle_objective=use_obj,
        puzzle_candidate_radius=p_radius,
        arena_candidate_radius=a_radius,
        opening_mode=opening_mode,
        opponents=opponents,
    )


def _adapt_member_c() -> List[Dict[str, Any]]:
    cat = json.loads((REPO_ROOT / "docs" / "experiment-catalog.json").read_text(encoding="utf-8"))
    default_model = str(cat.get("model_default", "deepseek-v4.1-flash-mb"))
    return [_adapt_member_c_entry(row, default_model) for row in cat["experiments"]]


# ---------------------------------------------------------------------------
# Member D Historical Adapters
# ---------------------------------------------------------------------------
def _adapt_member_d() -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []

    # D10: Exp 1 White Turn 42 single-position attribution
    d10_rel = "AGE_Gomoku/outputs/member_d/course-ablation/exp1-white42.json"
    d10 = json.loads((REPO_ROOT / d10_rel).read_text(encoding="utf-8"))
    d10_arms = {}
    for arm_name, st in d10["results"].items():
        mv = st.get("move") or st.get("final_move")
        d10_arms[arm_name] = {
            "agent_manifest": {"member": "D", "arm": arm_name, "selected_move": mv},
            "puzzles": build_puzzle_metrics(
                planned=1,
                completed=1,
                exact_hits=1 if mv == "F7" else 0,
            ),
            "arena": _empty_arena_metrics(),
            "telemetry": build_telemetry_metrics(
                logical_api_calls=st.get("api_calls"),
                prompt_tokens=st.get("prompt_tokens"),
                completion_tokens=st.get("completion_tokens"),
            ),
        }
    records.append(
        _wrap_historical_v2(
            experiment_id="D10_exp1_white_turn42",
            title="成员 D Exp 1 白方第 42 手同盘单步归因对照",
            member="D",
            summary_note="同一实战前 41 手盘面与 85 候选：课程 Option2/Option3 选 E5；M3/M4 初选 H3 后经强制胜证明改走七步必胜首着 F7。",
            artifact_paths=[d10_rel],
            task_types=["blind_tactical_puzzles"],
            model="deepseek-flash",
            arms=d10_arms,
            use_puzzle_objective=False,
            puzzle_suite="series_g02_W_turn42",
        )
    )

    # D11: Early v4_holdout 28 puzzles M0..M4
    d11_rel = "AGE_Gomoku/outputs/member_d/v4_holdout/ablation_report.json"
    d11 = json.loads((REPO_ROOT / d11_rel).read_text(encoding="utf-8"))
    d11_arms = {}
    for arm_name, st in d11["results"].items():
        pz = st["puzzles"]
        tu = pz.get("token_usage", {})
        d11_arms[arm_name] = {
            "agent_manifest": {"member": "D", "arm": arm_name, "legacy_matrix": True},
            "puzzles": build_puzzle_metrics(
                planned=int(pz["total"]),
                completed=int(pz["completed"]),
                exact_hits=int(pz["exact_hits"]),
                acceptable_hits=int(pz["acceptable_hits"]),
            ),
            "arena": _empty_arena_metrics(),
            "telemetry": build_telemetry_metrics(
                logical_api_calls=tu.get("api_calls"),
                prompt_tokens=tu.get("prompt_tokens"),
                completion_tokens=tu.get("completion_tokens"),
                total_tokens=tu.get("total_tokens"),
            ),
        }
    records.append(
        _wrap_historical_v2(
            experiment_id="D11_v4_holdout_ablation",
            title="成员 D 早期 v4_holdout 28 题五组消融",
            member="D",
            summary_note="v4 holdout 28 题（M1..M4 带目标提示与证明，M0 不带）：命中依次 5、24、25、26、26/28；M4 动态卡比 M3 全量卡省 22.8% Token。",
            artifact_paths=[d11_rel],
            task_types=["objective_puzzles"],
            model=d11["evaluation"]["model"],
            arms=d11_arms,
            use_puzzle_objective=True,
            puzzle_suite="v4",
            puzzle_candidate_radius=1,
        )
    )

    # D12a: Early course-ablation M0..M4
    d12p_rel = "AGE_Gomoku/outputs/member_d/course-ablation/exp2-puzzles.json"
    d12a_rel = "AGE_Gomoku/outputs/member_d/course-ablation/arena-results.json"
    d12p = json.loads((REPO_ROOT / d12p_rel).read_text(encoding="utf-8"))
    d12a = json.loads((REPO_ROOT / d12a_rel).read_text(encoding="utf-8"))
    d12_arms = {}
    for arm_name, pz in d12p["summary"].items():
        g_list = [g for g in d12a["games"] if g.get("group") == arm_name]
        w = sum(1 for g in g_list if g.get("outcome") == "win")
        dr = sum(1 for g in g_list if g.get("outcome") == "draw")
        ls = sum(1 for g in g_list if g.get("outcome") == "loss")
        errs = len(pz.get("errors", {}))
        d12_arms[arm_name] = {
            "agent_manifest": {"member": "D", "arm": arm_name, "batch": "early_course_ablation"},
            "puzzles": build_puzzle_metrics(
                planned=30,
                completed=30 - errs,
                failed=errs,
                legal_count=int(pz["legal"]),
                exact_hits=int(pz["exact"]),
                acceptable_hits=int(pz["acceptable"]),
            ),
            "arena": build_arena_metrics(
                planned_games=10,
                completed_games=w + dr + ls,
                wins=w,
                draws=dr,
                losses=ls,
            ),
            "telemetry": build_telemetry_metrics(
                logical_api_calls=int(pz["api_calls"]),
                prompt_tokens=int(pz["prompt_tokens"]),
                completion_tokens=int(pz["completion_tokens"]),
                memory_hit_decisions=int(pz.get("memory_hits", 0)),
            ),
        }
    records.append(
        _wrap_historical_v2(
            experiment_id="D12_early_course_ablation_m0_m4",
            title="成员 D 早期课程基线批次 M0..M4（30 题盲测 + 50 计划局）",
            member="D",
            summary_note="B30 无题面目标：M0..M4 答对 1、0、15、18、17/30；整局 M0/M1 均 0/10 完赛，M2/M3/M4 均 8/10 完赛且 7 胜 1 负（对两档课程 MCTS 12 盘全胜）。",
            artifact_paths=[d12p_rel, d12a_rel],
            task_types=["blind_tactical_puzzles", "full_games"],
            model="deepseek-flash",
            arms=d12_arms,
            use_puzzle_objective=False,
            puzzle_suite="b30",
            puzzle_candidate_radius=1,
            arena_candidate_radius=2,
            opening_mode="empty",
            opponents=["random", "greedy", "mcts200", "mcts500", "option3-strict"],
        )
    )

    # D12b: Early skill-memory-rsi paired M4 vs M5 (519 legacy memory cases)
    d12s_rel = "AGE_Gomoku/outputs/member_d/skill-memory-rsi/summary.json"
    d12s = json.loads((REPO_ROOT / d12s_rel).read_text(encoding="utf-8"))
    d12s_arms = {}
    for arm_name, st in d12s["results"].items():
        pu = st["puzzle_usage"]
        gu = st["our_game_usage"]
        x_out = st["outcomes_by_color"]["X"]
        o_out = st["outcomes_by_color"]["O"]
        w = int(x_out.get("win", 0)) + int(o_out.get("win", 0))
        dr = int(x_out.get("draw", 0)) + int(o_out.get("draw", 0))
        ls = int(x_out.get("loss", 0)) + int(o_out.get("loss", 0))
        d12s_arms[arm_name] = {
            "agent_manifest": {"member": "D", "arm": arm_name, "memory": "legacy_519_cases"},
            "puzzles": build_puzzle_metrics(
                planned=int(st["puzzles_planned"]),
                completed=int(st["puzzles_completed"]),
                exact_hits=int(st["puzzle_exact"]),
                acceptable_hits=int(st["puzzle_acceptable"]),
            ),
            "arena": build_arena_metrics(
                planned_games=int(st["games_planned"]),
                completed_games=int(st["terminals"]),
                wins=w,
                draws=dr,
                losses=ls,
                incomplete_by_actor={"opponent": int(st.get("original_illegal_abort", 0))},
            ),
            "telemetry": build_telemetry_metrics(
                logical_api_calls=int(pu["api_calls"]) + int(gu["api_calls"]),
                prompt_tokens=int(pu["prompt_tokens"]) + int(gu["prompt_tokens"]),
                completion_tokens=int(pu["completion_tokens"]) + int(gu["completion_tokens"]),
                memory_hit_decisions=int(st.get("puzzle_memory_hits", 0)),
                rsi_policy_overrides=int(st.get("game_policy_changes", 0)),
            ),
        }
    records.append(
        _wrap_historical_v2(
            experiment_id="D12b_skill_memory_rsi_519cases",
            title="成员 D 早期 Skill+Memory(519条)+RSI 同批对照（M4 vs M5）",
            member="D",
            summary_note="沿用 519 条旧记忆库：M4 与 M5 残局均 18/30 且选点全同；对局分别 6/10 与 7/10 分，新增防守规则实际改选 0 次，多一胜来自模型自身采样差异。",
            artifact_paths=[d12s_rel],
            task_types=["blind_tactical_puzzles", "full_games"],
            model="deepseek-flash",
            arms=d12s_arms,
            use_puzzle_objective=False,
            puzzle_suite="b30",
            puzzle_candidate_radius=1,
            arena_candidate_radius=2,
            opening_mode="empty",
            opponents=["random", "greedy", "mcts200", "mcts500", "option3-strict"],
        )
    )

    # D13: Exp 5 RSI Skill Prompt Revision comparison
    d13_rel = "AGE_Gomoku/outputs/member_d/rsi-start-comparison/summary.json"
    d13 = json.loads((REPO_ROOT / d13_rel).read_text(encoding="utf-8"))
    d13_arms = {}
    for arm_name, st in d13["scores"].items():
        pu = st["puzzle_usage"]
        gu = st["game_usage"]
        d13_arms[arm_name] = {
            "agent_manifest": {"member": "D", "arm": arm_name, "rsi_mode": "skill_text_revision"},
            "puzzles": build_puzzle_metrics(
                planned=int(st["puzzles_completed"]),
                completed=int(st["puzzles_completed"]),
                exact_hits=int(st["exact_hits"]),
                acceptable_hits=int(st["acceptable_hits"]),
            ),
            "arena": build_arena_metrics(
                planned_games=int(st["games_completed"]),
                completed_games=int(st["games_completed"]),
                wins=int(st["wins"]),
                draws=int(st["draws"]),
                losses=int(st["losses"]),
            ),
            "telemetry": build_telemetry_metrics(
                logical_api_calls=int(pu["api_calls"]) + int(gu["api_calls"]),
                wire_api_calls=int(st.get("wire_attempts", int(pu["api_calls"]) + int(gu["api_calls"]))),
                prompt_tokens=int(pu["prompt_tokens"]) + int(gu["prompt_tokens"]),
                completion_tokens=int(pu["completion_tokens"]) + int(gu["completion_tokens"]),
            ),
        }
    records.append(
        _wrap_historical_v2(
            experiment_id="D13_exp5_rsi_skill_revision",
            title="成员 D Exp 5 门控 RSI 技能提示改写新题与新种子验证",
            member="D",
            summary_note="B 原版卡库 3 次改写未过门控保持原版（新题 24/30，对局 4/6）；D 通用规则起点门控后新题 23→22/30，对局积分 1/6→4/6；无卡基线 24/30、4/6。",
            artifact_paths=[d13_rel],
            task_types=["rsi_evolution", "blind_tactical_puzzles", "full_games"],
            model="deepseek-flash",
            arms=d13_arms,
            use_puzzle_objective=False,
            puzzle_suite="b30",
            opening_mode="empty",
            opponents=["greedy"],
        )
    )

    # D14: Exp 5 Gated ProofPolicy search evolution
    d14_rel = "AGE_Gomoku/outputs/member_d/gated-proof-search/summary.json"
    d14_fix = "AGE_Gomoku/outputs/member_d/gated-proof-search/fixed-proof-summary.json"
    d14 = json.loads((REPO_ROOT / d14_rel).read_text(encoding="utf-8"))
    d14_arms = {
        "proof_policy_5gen": {
            "agent_manifest": {
                "member": "D",
                "attempted_generations": d14["attempted_generations"],
                "accepted_generations": d14["status_counts"].get("accepted", 0),
                "rejected_generations": d14["status_counts"].get("rejected", 0),
            },
            "puzzles": _empty_puzzle_metrics(),
            "arena": build_arena_metrics(
                planned_games=int(d14["gate_games"]) + int(d14["external_games"]),
                completed_games=int(d14["gate_games"]) + int(d14["external_games"]),
                wins=int(d14["gate_games"]) + int(d14["external_games"]),
                draws=0,
                losses=0,
            ),
            "telemetry": build_telemetry_metrics(logical_api_calls=None, prompt_tokens=None, completion_tokens=None),
        }
    }
    # Use verified external paired points without mislabeling W/D/L
    d14_arms["proof_policy_5gen"]["arena"] = _empty_arena_metrics()
    records.append(
        _wrap_historical_v2(
            experiment_id="D14_exp5_rsi_proof_policy",
            title="成员 D Exp 5 门控 RSI 可执行证明搜索规则演化（ProofPolicy 5 代）",
            member="D",
            summary_note="5 代提议（360 题次 + 40 盘门控）均未过综合分 +0.01 门控而保持原规则；新种子外部 16 盘同规则重复运行得分为 5/8 与 6.5/8，体现在线采样波动。",
            artifact_paths=[d14_rel, d14_fix],
            task_types=["rsi_evolution"],
            model=d14["model"],
            arms=d14_arms,
        )
    )

    # D15: Exp 5 Urgent DefensePolicy evolution
    d15_rel = "AGE_Gomoku/outputs/member_d/urgent-defense-evolution/summary.json"
    d15_lock = "AGE_Gomoku/outputs/member_d/urgent-defense-evolution/version_lock.json"
    d15 = json.loads((REPO_ROOT / d15_rel).read_text(encoding="utf-8"))
    u_tot = d15.get("usage_total", {})
    d15_arms = {
        "defense_policy_3gen": {
            "agent_manifest": {
                "member": "D",
                "attempted_generations": d15["real_generations_attempted"],
                "accepted_count": d15["accepted_count"],
                "rejected_count": d15["rejected_count"],
                "final_policy": d15["final_policy"],
                "external_paired_points": d15["external_paired_points"],
            },
            "puzzles": _empty_puzzle_metrics(),
            "arena": _empty_arena_metrics(),
            "telemetry": build_telemetry_metrics(
                logical_api_calls=u_tot.get("api_calls"),
                prompt_tokens=u_tot.get("prompt_tokens"),
                completion_tokens=u_tot.get("completion_tokens"),
                rsi_policy_overrides=0,
            ),
        }
    }
    records.append(
        _wrap_historical_v2(
            experiment_id="D15_exp5_rsi_defense_policy",
            title="成员 D Exp 5 门控 RSI 急防候选扩展规则演化（DefensePolicy 3 代）",
            member="D",
            summary_note="3 代提议（216 题次 + 24 盘门控）第 1 代综合分 +0.089167 且保住 6 道回归题获准晋升；4 个新种子外部对局积分 5/8→3.5/8，实际改选 0 次。",
            artifact_paths=[d15_rel, d15_lock],
            task_types=["rsi_evolution"],
            model="deepseek-flash",
            arms=d15_arms,
        )
    )

    # D16: Exp 2 2026-12-23 Global Integrated Ablation M0..M5
    d16_sum_rel = "AGE_Gomoku/outputs/member_d/exp2-global-20261223/full/summary.json"
    d16_ver_rel = "AGE_Gomoku/outputs/member_d/exp2-global-20261223/full-verification.json"
    d16_pro_rel = "AGE_Gomoku/outputs/member_d/exp2-global-20261223/full/protocol.json"
    d16_ver = json.loads((REPO_ROOT / d16_ver_rel).read_text(encoding="utf-8"))
    d16_sum = json.loads((REPO_ROOT / d16_sum_rel).read_text(encoding="utf-8"))

    d16_arms = {}
    for arm_name in ("M0", "M1", "M2", "M3", "M4", "M5"):
        pz = d16_ver["puzzles"][arm_name]
        gm = d16_ver["games"][arm_name]
        g_rows = [
            {
                "completed": bool(r.get("completed")),
                "outcome": r.get("outcome", "incomplete"),
                "side": r.get("side"),
                "moves": r.get("moves"),
                "failure_actor": "agent" if arm_name in ("M0", "M1") else "opponent",
            }
            for r in d16_sum["games"]
            if r.get("group") == arm_name
        ]
        p_calls, g_calls = int(pz["api_calls"]), int(gm["api_calls"])
        p_ptok, g_ptok = int(pz["prompt_tokens"]), int(gm["prompt_tokens"])
        p_ctok, g_ctok = int(pz["completion_tokens"]), int(gm["completion_tokens"])
        p_lat, g_lat = int(pz["latency_ms"]), int(gm["latency_ms"])
        d16_arms[arm_name] = {
            "agent_manifest": {"member": "D", "arm": arm_name, "integrated_matrix": "2026-12-23"},
            "puzzles": build_puzzle_metrics(
                planned=int(pz["recorded"]),
                completed=int(pz["valid"]),
                legal_count=int(pz["valid"]),
                exact_hits=int(pz["exact_hits"]),
                acceptable_hits=int(pz["acceptable_hits"]),
            ),
            "arena": build_arena_metrics_from_games(g_rows),
            "telemetry": build_telemetry_metrics(
                logical_api_calls=p_calls + g_calls,
                prompt_tokens=p_ptok + g_ptok,
                completion_tokens=p_ctok + g_ctok,
                total_latency_ms=p_lat + g_lat,
                forcing_guard_triggers=int(pz.get("b_proof_guard_moves", 0)) + int(gm.get("b_proof_guard_moves", 0)),
                skill_routed_decisions=int(pz.get("b_routed", 0)) + int(gm.get("b_routed", 0)),
                memory_hit_decisions=int(pz.get("c_retrieval", 0)) + int(gm.get("c_retrieval", 0)),
                rsi_policy_inspections=int(gm.get("d_extra_candidates", 0)),
                rsi_policy_overrides=int(pz.get("d_changed_moves", 0)) + int(gm.get("d_changed_moves", 0)),
            ),
        }

    records.append(
        _wrap_historical_v2(
            experiment_id="D16_exp2_global_20261223_m0_m5",
            title="成员 D Exp 2 整合工作树 M0..M5 全局分层消融（180 题次 + 60 对局槽位）",
            member="D",
            summary_note="整合 A 五项核心 + B v3 动态卡与证明 + C 双层记忆(v015+whole15) + D 急防规则：B30 盲测命中依次 1、1、18、21、19、21/30；60 计划局中 37 局完赛（23 局因课程原版三次非法输出中止），计划积分依次 1、0、7.5、7、8、8/10。",
            artifact_paths=[d16_sum_rel, d16_ver_rel, d16_pro_rel],
            task_types=["blind_tactical_puzzles", "full_games"],
            model="deepseek-flash",
            arms=d16_arms,
            use_puzzle_objective=False,
            puzzle_suite="b30",
            puzzle_candidate_radius=1,
            arena_candidate_radius=2,
            opening_mode="empty",
            opponents=["random", "greedy", "mcts200", "mcts500", "option3-strict"],
            git_commit=str(d16_ver["head"])[:7],
        )
    )

    return records


def _adapt_unified_team() -> List[Dict[str, Any]]:
    """Load native Result Schema v2 unified team runs (`U01_*..U03_*`) with source SHA-256 tracking."""
    records: List[Dict[str, Any]] = []
    team_specs = [
        (
            "unified_m0_m6_20261226",
            "全组整合工作树 M0..M6 七组顺序叠加联调验证（210 题次 + 70 对局槽位，含真实 Rapfi-MCP）",
            "同模型 deepseek-v4.1-flash-mb、同 B30 无提示盲测与五档对手换边 10 局：M0..M6 盲测命中依次 2、1、17、21、21、20、20/30；"
            "计划对局积分依次 0、0、6.5、7、8、7、8/10，验证全工作树端到端联调零受测方崩溃，单模块独立贡献由 U02/U03 正交消融给出。",
        ),
        (
            "orthogonal_member_a_v2_20261227",
            "全组正交单因子消融 U02：校准战术盲测与静默效率套件（O0..O7 八组 × 32 题）",
            "以 O2（A-Base）为公共锚点在 100% Rapfi 战术一致的 member-a-v2 套件上正交对比：O0 仅 4/20（计划 4/24），O1..O7 全部 24/24 满分；"
            "O3（+B）省 37.5% 模型调用，O6（+C_Tool）省 51.2% Token，O7（全模块）省 55.1% Token，O4（+C_Mem）与 O5（+D_RSI）零退步兼容。",
        ),
        (
            "orthogonal_hard24_arena_20261227",
            "全组正交单因子消融 U03：校准困难中盘 24 题与双层平衡开局 64 场完整对弈（O0..O7）",
            "消除 b30 去目标失真与弱 MCTS 天花板，在 gomocup-hard24 与 RuleGreedy+Rapfi(depth=1) 平衡前缀换边 8 局上以 O2 为锚点正交实测："
            "O0 6/24 近优、对局 0.0/8；O2 近优 16/24（中位损失 39.5）、对局 5.0/8；O3（+B）对局最高 6.5/8；O4（+C_Mem）对局 6.0/8 且破除两盘 225 手满盘僵局；"
            "O5（+D_RSI）近优 16/24（最优 12/24，0 次改判验证在线温度零方差边界）；O6（+C_Tool）中位损失降至 32.0、对 RuleGreedy 3.5/4；O7（全模块）中位损失 32.0、对局恢复至 5.5/8 且省 45.4% Token。",
        ),
        (
            "memory_v2_ablation_20261228",
            "Memory 专项改进 U04：三处代码缺陷修复与残差通配记忆两拍实测（O2 vs O4 vs O4v2）",
            "第一拍严格四分法零泄露离线门控（Train=650/Dev_Curate=115/Dev_Select=115）自动关闭中盘近似补入（盲测误补败着降至 0），保留 320 条精确 D4 开局与 11 条高精度陷阱警示；"
            "第二拍同批次 72 题次 + 48 局零传输错误：修复重复注入后 O4 在 hard24 记忆额外输入词元省 48.2% 且 gc26_hard_21 恢复最优着法 M10；"
            "O4v2 在 hard24 零退步、16 局平衡开局实战 10.0/16（62.5%，高于同批次 O2/O4 的 9.5/16）且局内仅 5 次高精度触发。",
        ),
        (
            "memory_settings_sweep_20261228",
            "Memory 七组统一口径横评 U05：同一 O2 底座同批次对比七种记忆设置（Mem0..Mem6，168 题 + 56 局）",
            "同一模型 deepseek-v4.1-flash-mb、同一 O2 底座与 gomocup-hard24 + 8 盘平衡开局零失败横评：Mem0 无记忆 17/24、5.5/8；"
            "Mem1 519条不保初选跌至 4.0/8（平均误差 3768）；Mem2 保原初选回升至 5.0/8；Mem3 仅局部计划 17/24、5.0/8；"
            "Mem4 仅整局复盘 17/24、4.5/8；Mem5 双层结合 16/24、4.0/8（190回合触发、786万词元）；Mem6 门控残差记忆 5.5/8 追平上限、局内仅 3 次精准触发。",
        ),
    ]
    for folder, title, note in team_specs:
        run_dir = PROJECT_ROOT / "outputs" / folder
        sum_rel = f"AGE_Gomoku/outputs/{folder}/unified_summary.json"
        pro_rel = f"AGE_Gomoku/outputs/{folder}/protocol.json"
        idx_rel = f"AGE_Gomoku/outputs/{folder}/games_index.json"
        if (run_dir / "unified_summary.json").is_file():
            raw = json.loads((run_dir / "unified_summary.json").read_text(encoding="utf-8"))
            artifact_paths = [sum_rel, pro_rel, idx_rel]
            rec = dict(raw)
            rec["source_kind"] = "historical_archive_adapter"
            rec["member"] = "TEAM"
            rec["title"] = title
            rec["summary_note"] = note
            rec["original_artifact_paths"] = artifact_paths
            rec["original_artifact_sha256"] = {
                rel: _sha256_file(REPO_ROOT / rel)
                for rel in artifact_paths
            }
            records.append(rec)
    return records


def collect_all_historical_experiments() -> List[Dict[str, Any]]:
    records = [
        *_adapt_unified_team(),
        *_adapt_member_a(),
        *_adapt_member_b(),
        *_adapt_member_c(),
        *_adapt_member_d(),
    ]
    seen_ids = set()
    for rec in records:
        eid = rec["experiment_id"]
        if eid in seen_ids:
            raise ValueError(f"Duplicate normalized experiment_id: {eid}")
        seen_ids.add(eid)
        validate_result_v2(rec)
    return records


def _render_unified_markdown(records: Sequence[Mapping[str, Any]]) -> str:
    by_member = Counter(r["member"] for r in records)
    total_artifacts = sum(len(r["original_artifact_paths"]) for r in records)

    lines = [
        "# 全仓历史实验无损标准化索引总表（Result Schema v2）",
        "",
        "本目录由 `python -m src.unified.history_indexer build` 纯只读扫描全仓四位成员（A、B、C、D）已提交的真实实验证据自动生成，并可通过 `python -m src.unified.history_indexer --verify` 离线核验全部源证据文件的 SHA-256 与 Schema v2 结构完整性。",
        "",
        "为防止不同评测协议跨口径混算，下表严格按**任务类型、是否提供题面战术目标、开局协议与对手档位**分表呈现；原始冻结文件未做任何字节修改。",
        "",
        f"- **收录实验总批次**：**{len(records)}** 项（全组整合：{by_member['TEAM']} 项，成员 A：{by_member['A']} 项，成员 B：{by_member['B']} 项，成员 C：{by_member['C']} 项，成员 D：{by_member['D']} 项）",
        f"- **校验源证据引用数**：**{total_artifacts}** 处（全部通过 SHA-256 完整性核对）",
        "",
        "---",
        "",
        "## 表一：无题面目标盲测残局评测（`blind_tactical_puzzles`，`use_puzzle_objective=False`）",
        "",
        "模型仅接收棋盘状态与合法候选点，不传入题面指定战术名称，裁判按冻结正解集合评分。",
        "",
        "| 实验 ID | 成员 | 题库 | 模型 | 组别 | 完成/计划 | 精确命中 | 完成准确率 | 逻辑调用 | 总 Token |",
        "| --- | :---: | --- | --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]

    for rec in records:
        proto = rec["protocol"]
        if "blind_tactical_puzzles" not in proto["task_types"]:
            continue
        for arm_name, arm in rec["arms"].items():
            pz = arm["puzzles"]
            if not pz or pz["planned"] <= 0 or pz["exact_hits"] is None:
                continue
            tel = arm["telemetry"]
            acc = f"{pz['exact_accuracy_completed'] * 100:.1f}%" if pz["exact_accuracy_completed"] is not None else "—"
            calls = f"{tel['logical_api_calls']:,}" if tel["logical_api_calls"] is not None else "—"
            toks = f"{tel['total_tokens']:,}" if tel["total_tokens"] is not None else "—"
            lines.append(
                f"| `{rec['experiment_id']}` | {rec['member']} | `{proto.get('puzzle_suite') or '—'}` | "
                f"`{proto['model']}` | `{arm_name}` | {pz['completed']}/{pz['planned']} | "
                f"{pz['exact_hits']}/{pz['scored']} | {acc} | {calls} | {toks} |"
            )

    lines.extend([
        "",
        "---",
        "",
        "## 表二：带题面目标提示残局评测（`objective_puzzles`，`use_puzzle_objective=True`）",
        "",
        "模型除盘面与候选点外接收题面战术目标描述（如制造双活三或封堵冲四活三），不可与表一盲测准确率直接混算。",
        "",
        "| 实验 ID | 成员 | 题库 | 模型 | 组别 | 完成/计划 | 精确命中 | 完成准确率 | 总/输入 Token |",
        "| --- | :---: | --- | --- | --- | ---: | ---: | ---: | ---: |",
    ])

    for rec in records:
        proto = rec["protocol"]
        if "objective_puzzles" not in proto["task_types"]:
            continue
        for arm_name, arm in rec["arms"].items():
            pz = arm["puzzles"]
            if not pz or pz["planned"] <= 0 or pz["exact_hits"] is None:
                continue
            tel = arm["telemetry"]
            acc = f"{pz['exact_accuracy_completed'] * 100:.1f}%" if pz["exact_accuracy_completed"] is not None else "—"
            toks = f"{tel['total_tokens']:,}" if tel["total_tokens"] is not None else "—"
            lines.append(
                f"| `{rec['experiment_id']}` | {rec['member']} | `{proto.get('puzzle_suite') or 'v1-30'}` | "
                f"`{proto['model']}` | `{arm_name}` | {pz['completed']}/{pz['planned']} | "
                f"{pz['exact_hits']}/{pz['scored']} | {acc} | {toks} |"
            )

    lines.extend([
        "",
        "---",
        "",
        "## 表三：自然对局局面 Regret 评测（`natural_regret_puzzles`，外部引擎共同候选评分差）",
        "",
        "无预设唯一战术标签，以深层 Rapfi 在共同候选集上的最优估值计算 `regret`，报告 `regret <= 100`（近优数）与中位 `regret`。",
        "",
        "| 实验 ID | 成员 | 模型 | 组别 | 完成/计划 | 近优 (`<=100`) | `<=50` | `<=200` | 中位 Regret |",
        "| --- | :---: | --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ])

    for rec in records:
        proto = rec["protocol"]
        if "natural_regret_puzzles" not in proto["task_types"]:
            continue
        for arm_name, arm in rec["arms"].items():
            pz = arm["puzzles"]
            if not pz or pz["planned"] <= 0 or pz["near_optimal_100"] is None:
                continue
            w50 = str(pz["within_50"]) if pz["within_50"] is not None else "—"
            w200 = str(pz["within_200"]) if pz["within_200"] is not None else "—"
            med = f"{pz['median_regret']:.1f}" if pz["median_regret"] is not None else "—"
            lines.append(
                f"| `{rec['experiment_id']}` | {rec['member']} | `{proto['model']}` | `{arm_name}` | "
                f"{pz['completed']}/{pz['planned']} | {pz['near_optimal_100']}/{pz['completed']} | "
                f"{w50} | {w200} | {med} |"
            )

    lines.extend([
        "",
        "---",
        "",
        "## 表四：空盘换边整盘对弈评测（`full_games`，`opening_mode=empty`）",
        "",
        "从空盘起手，按固定随机种子黑白换边成对运行；同时报告**有效完赛得分率**（`points / completed`）与**计划槽位得分率**（`points / planned`，未完赛计 0 分）。",
        "",
        "| 实验 ID | 成员 | 对手组合 | 组别 | 完赛/计划 | 胜/和/负 | 积分 | 得分率 (完赛) | 得分率 (计划) | 总 Token |",
        "| --- | :---: | --- | --- | ---: | :---: | ---: | ---: | ---: | ---: |",
    ])

    for rec in records:
        proto = rec["protocol"]
        if "full_games" not in proto["task_types"] or proto.get("opening_mode") != "empty":
            continue
        opp_str = ",".join(proto.get("opponents") or [])
        for arm_name, arm in rec["arms"].items():
            ar = arm["arena"]
            if not ar or ar["planned_games"] <= 0:
                continue
            tel = arm["telemetry"]
            sr_c = f"{ar['score_rate_completed'] * 100:.1f}%" if ar["score_rate_completed"] is not None else "—"
            sr_p = f"{ar['score_rate_planned'] * 100:.1f}%" if ar["score_rate_planned"] is not None else "—"
            toks = f"{tel['total_tokens']:,}" if tel["total_tokens"] is not None else "—"
            lines.append(
                f"| `{rec['experiment_id']}` | {rec['member']} | `{opp_str}` | `{arm_name}` | "
                f"{ar['completed_games']}/{ar['planned_games']} | {ar['wins']}/{ar['draws']}/{ar['losses']} | "
                f"{ar['points']:.1f} | {sr_c} | {sr_p} | {toks} |"
            )

    lines.extend([
        "",
        "---",
        "",
        "## 表五：均衡开局前缀换边整盘对弈评测（`full_games`，`opening_mode=balanced_prefixes`）",
        "",
        "从 Gomocup 均衡中盘前缀起手并交换黑白，对手包含校准后的 `depth=1` Rapfi 搜索与规则贪心基线；同时列出完赛得分率与计划槽位得分率。",
        "",
        "| 实验 ID | 成员 | 对手组合 | 候选半径 | 组别 | 完赛/计划 | 胜/和/负 | 积分 | 得分率 (完赛) | 得分率 (计划) |",
        "| --- | :---: | --- | :---: | --- | ---: | :---: | ---: | ---: | ---: |",
    ])

    for rec in records:
        proto = rec["protocol"]
        if "full_games" not in proto["task_types"] or proto.get("opening_mode") != "balanced_prefixes":
            continue
        opp_str = ",".join(proto.get("opponents") or [])
        rad = str(proto.get("arena_candidate_radius") or "—")
        for arm_name, arm in rec["arms"].items():
            ar = arm["arena"]
            if not ar or ar["planned_games"] <= 0:
                continue
            sr_c = f"{ar['score_rate_completed'] * 100:.1f}%" if ar["score_rate_completed"] is not None else "—"
            sr_p = f"{ar['score_rate_planned'] * 100:.1f}%" if ar["score_rate_planned"] is not None else "—"
            lines.append(
                f"| `{rec['experiment_id']}` | {rec['member']} | `{opp_str}` | `{rad}` | `{arm_name}` | "
                f"{ar['completed_games']}/{ar['planned_games']} | {ar['wins']}/{ar['draws']}/{ar['losses']} | "
                f"{ar['points']:.1f} | {sr_c} | {sr_p} |"
            )

    lines.extend([
        "",
        "---",
        "",
        "## 表六：全部收录批次摘要与原始证据溯源目录",
        "",
        "| 实验 ID | 成员 | 任务类型 | 核心实测结论摘要 | 原始证据文件数 |",
        "| --- | :---: | --- | --- | ---: |",
    ])

    for rec in records:
        t_str = ", ".join(rec["protocol"]["task_types"])
        lines.append(
            f"| `{rec['experiment_id']}` | {rec['member']} | `{t_str}` | {rec['summary_note']} | "
            f"{len(rec['original_artifact_paths'])} |"
        )

    lines.append("")
    return "\n".join(lines)


def build_historical_index(output_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Build `docs/unified_results/unified_experiments_index.json` and `README.md`."""
    dest = Path(output_dir or DEFAULT_OUTPUT_DIR).resolve()
    dest.mkdir(parents=True, exist_ok=True)
    records = collect_all_historical_experiments()
    payload = {
        "schema_version": RESULT_SCHEMA_VERSION,
        "generated_by": "src.unified.history_indexer",
        "experiment_count": len(records),
        "members_covered": sorted({r["member"] for r in records}),
        "experiments": records,
    }
    (dest / INDEX_FILENAME).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (dest / SUMMARY_MD_FILENAME).write_text(_render_unified_markdown(records), encoding="utf-8")
    return payload


def verify_historical_index(output_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Read-only verification of `unified_experiments_index.json` against source file SHA-256 hashes."""
    dest = Path(output_dir or DEFAULT_OUTPUT_DIR).resolve()
    idx_path = dest / INDEX_FILENAME
    md_path = dest / SUMMARY_MD_FILENAME
    if not idx_path.is_file() or not md_path.is_file():
        raise FileNotFoundError(f"Unified historical index files missing under {dest}.")

    payload = json.loads(idx_path.read_text(encoding="utf-8"))
    if payload.get("schema_version") != RESULT_SCHEMA_VERSION:
        raise ValueError("Invalid schema_version in unified_experiments_index.json.")

    experiments = payload.get("experiments")
    if not isinstance(experiments, list) or len(experiments) != payload.get("experiment_count"):
        raise ValueError("Experiment count mismatch in unified_experiments_index.json.")

    members = set()
    checked_artifacts = 0
    seen_ids = set()
    for rec in experiments:
        eid = rec["experiment_id"]
        if eid in seen_ids:
            raise ValueError(f"Duplicate experiment_id in index: {eid}")
        seen_ids.add(eid)
        validate_result_v2(rec)
        members.add(rec["member"])
        paths = rec["original_artifact_paths"]
        sha_map = rec["original_artifact_sha256"]
        if set(paths) != set(sha_map.keys()):
            raise ValueError(f"Artifact path/hash key mismatch in {eid}.")
        for rel, expected_sha in sha_map.items():
            target = (REPO_ROOT / rel).resolve()
            if not target.is_relative_to(REPO_ROOT) or not target.is_file():
                raise ValueError(f"Missing or out-of-repo source artifact {rel!r} in {eid}.")
            actual_sha = _sha256_file(target)
            if actual_sha != expected_sha:
                raise ValueError(f"Source artifact SHA-256 mismatch for {rel!r} in {eid}.")
            checked_artifacts += 1

    if not {"A", "B", "C", "D"}.issubset(members):
        raise ValueError(f"Expected all four members A/B/C/D covered, got {sorted(members)}.")

    return {
        "status": "verified",
        "schema_version": RESULT_SCHEMA_VERSION,
        "experiments_verified": len(experiments),
        "source_artifacts_verified": checked_artifacts,
        "members_covered": sorted(members),
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        nargs="?",
        choices=("build", "verify"),
        default="verify",
        help="Action to perform: 'build' writes docs/unified_results/*; 'verify' performs read-only checks.",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Run read-only verification of docs/unified_results/unified_experiments_index.json.",
    )
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    args = parser.parse_args(argv)

    if args.verify or args.action == "verify":
        summary = verify_historical_index(args.output_dir)
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    built = build_historical_index(args.output_dir)
    verified = verify_historical_index(args.output_dir)
    print(
        json.dumps(
            {"built_experiments": built["experiment_count"], **verified},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
