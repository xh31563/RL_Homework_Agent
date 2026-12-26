# Member A Benchmark V2

Place the four Python/JSON files and this README in AGE_Gomoku/benchmarks/member_a/
alongside existing V1 files (reference_solver.py and cases_v1.json required).
Requires A-05 engine and A-03/A-04 modules.

Commands from AGE_Gomoku:
    python3 -u benchmarks/member_a/evaluate_v2.py --mode audit
    python3 -u benchmarks/member_a/evaluate_v2.py --mode mock --limit 2 --groups Baseline A-Perception A-Lookahead A-Decision A-Fixed TAAR-Full
    python3 -u benchmarks/member_a/evaluate_v2.py --mode live --limit 2 --no-forcing-proof

The final command requires configured API and spends tokens. Start only after
offline tests. Default groups: Baseline, A-Fixed, TAAR-Full. Limit is per category.
Default fast path and B forcing proof enabled for ALL groups. --no-forcing-proof
isolates A's decision behavior without B's final proof guard, and disables
A's proof-reuse route. Do not compare runs with different proof settings as
if they differed only in A. Skill and Memory disabled for all groups.
All five A switches explicitly set per group; inherited shell flags overridden.
Default depth 2, adaptive mode may deepen to 3. No objective is given to model.
Results in outputs/a_benchmark_v2/ (JSONL and summary JSON).
Use --dataset v1 to compare on the original development suite.

32 synthetic challenge development cases, fixed seed 2602.
force5 (12): continuous-four certificate within 5 plies, no <=3-ply
certificate at initial state. This is a restricted forcing objective,
not all possible wins in five plies.
defense3 (12): all legal moves that avoid an opponent continuous-four
certificate within three plies after the move; not globally safe.
quiet (8): no initial immediate wins or selected short forcing certificates;
may still have tactical threats; no optimal move label.
Reference enumerates five-cell masks independent of Harness.
Audit checks basic matrix/history/win points and sampled immediate/double-win
facts, not all five-ply proof correctness of the Harness.
A successful audit does not certify playing strength.
accuracy_all_attempted counts failed scored attempts as incorrect;
accuracy only completed scored attempts. Quiet excluded from both.
Token and call totals omit failed decisions; mock tokens are estimates.
Route counts include existing Fast-Path and adaptive paths. Review can
include safety correction. One-call exit not guaranteed on these cases.
Synthetic data used in development is not an independent generalization set.
