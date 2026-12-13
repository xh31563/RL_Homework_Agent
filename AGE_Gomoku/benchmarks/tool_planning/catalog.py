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


def verify(data):
    ids, checked = set(), 0
    for row in data["experiments"]:
        if row["id"] in ids:
            raise ValueError(f"Duplicate ID: {row['id']}")
        ids.add(row["id"])
        local_file(row["report"])
        if set(row["evidence"]) != set(row["evidence_sha256"]):
            raise ValueError(f"Incomplete hash coverage: {row['id']}")
        for name, expected in row["evidence_sha256"].items():
            if hashlib.sha256(local_file(name).read_bytes()).hexdigest() != expected:
                raise ValueError(f"Evidence changed: {name}")
            checked += 1
    reference = local_file(data["reference_manifest"])
    frozen = json.loads(reference.read_text(encoding="utf-8"))
    for name, expected in frozen["files"].items():
        path = (reference.parent / name).resolve()
        if not path.is_relative_to(reference.parent) or not path.is_file():
            raise ValueError(f"Invalid reference path: {name}")
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f"Reference changed: {name}")
    return {"experiments": len(ids), "evidence_references_checked": checked,
            "original_a_files_checked": len(frozen["files"]),
            "scope": "File integrity only; does not independently validate experiment claims."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["list", "show", "verify"])
    parser.add_argument("experiment", nargs="?")
    args = parser.parse_args()
    data = json.loads(CATALOG.read_text(encoding="utf-8"))
    if args.action == "verify":
        print(json.dumps(verify(data), ensure_ascii=False, indent=2))
    elif args.action == "list":
        for row in data["experiments"]:
            print(f"{row['id']:4} {row['title']} | {row['summary']}")
    else:
        matches = [row for row in data["experiments"] if row["id"] == args.experiment]
        if not matches:
            parser.error("show requires an existing experiment ID, e.g. G90")
        print(json.dumps(matches[0], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
