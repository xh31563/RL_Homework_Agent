"""Read-only index/integrity checks; no API, engine, or experiment imports."""
import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CATALOG = ROOT / "docs/experiment-catalog.json"


def local_file(name):
    target = (ROOT / name).resolve()
    if not target.is_relative_to(ROOT) or not target.is_file():
        raise ValueError(f"Missing or out-of-repository evidence: {name}")
    return target


def _verify_rows(rows, seen_ids):
    section_ids = set()
    checked = 0
    for row in rows:
        row_id = row["id"]
        if row_id in seen_ids:
            raise ValueError(f"Duplicate ID: {row_id}")
        seen_ids.add(row_id)
        section_ids.add(row_id)
        local_file(row["report"])
        if set(row["evidence"]) != set(row["evidence_sha256"]):
            raise ValueError(f"Incomplete hash coverage: {row_id}")
        for name, expected in row["evidence_sha256"].items():
            if hashlib.sha256(local_file(name).read_bytes()).hexdigest() != expected:
                raise ValueError(f"Evidence changed: {name}")
            checked += 1
    return section_ids, checked


def verify(data):
    seen_ids = set()
    core_ids, core_checked = _verify_rows(data["experiments"], seen_ids)
    team_rows = data.get("team_experiments", [])
    team_ids, team_checked = _verify_rows(team_rows, seen_ids)

    reference = local_file(data["reference_manifest"])
    frozen = json.loads(reference.read_text(encoding="utf-8"))
    for name, expected in frozen["files"].items():
        path = (reference.parent / name).resolve()
        if not path.is_relative_to(reference.parent) or not path.is_file():
            raise ValueError(f"Invalid reference path: {name}")
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f"Reference changed: {name}")

    summary = {
        "experiments": len(core_ids),
        "evidence_references_checked": core_checked,
        "original_a_files_checked": len(frozen["files"]),
        "scope": "File integrity only; does not independently validate experiment claims.",
    }
    if team_rows:
        summary.update(
            team_experiments=len(team_ids),
            team_evidence_references_checked=team_checked,
            total_experiments=len(core_ids) + len(team_ids),
            total_evidence_references_checked=core_checked + team_checked,
        )
    return summary


def _all_rows(data, section="all"):
    if section == "core25":
        return list(data["experiments"])
    if section == "team":
        return list(data.get("team_experiments", []))
    return [*data["experiments"], *data.get("team_experiments", [])]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["list", "show", "verify"])
    parser.add_argument("experiment", nargs="?")
    parser.add_argument(
        "--section",
        choices=["all", "core25", "team"],
        default="all",
        help="Filter catalog section for 'list' (default: all)",
    )
    args = parser.parse_args(argv)
    data = json.loads(CATALOG.read_text(encoding="utf-8"))
    if args.action == "verify":
        print(json.dumps(verify(data), ensure_ascii=False, indent=2))
    elif args.action == "list":
        for row in _all_rows(data, args.section):
            print(f"{row['id']:4} {row['title']} | {row['summary']}")
    else:
        matches = [row for row in _all_rows(data, "all") if row["id"] == args.experiment]
        if not matches:
            parser.error("show requires an existing experiment ID, e.g. G90 or D16")
        print(json.dumps(matches[0], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
