"""Run the frozen Gomocup 2026 benchmark through the existing live harness."""

from benchmarks.puzzles import run_v4_live, skill_experiment


def main():
    original = skill_experiment.BENCHMARKS["v4"]
    skill_experiment.BENCHMARKS["v4"] = original.with_name("puzzles_gomocup_2026.json")
    try:
        return run_v4_live.main()
    finally:
        skill_experiment.BENCHMARKS["v4"] = original


if __name__ == "__main__":
    raise SystemExit(main())
