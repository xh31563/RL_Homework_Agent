"""Run exactly five live questions, retaining source snapshots and paired results.

Credentials are read at runtime, never copied to artifacts or command arguments.
Every stage is append-only. A regression exits 3 after writing its comparison.
Author: Member C / memory development.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from benchmarks.memory.prepare import EXPERIMENT, ROOT
from benchmarks.puzzles.puzzle_runner import board_candidates, replay_board
from src.common.schemas import PuzzleCase
from src.core.engine import GomokuHarnessEngine
from src.core.llm_client import LLMClient, LLMRequestError, LLMResponseError, extract_json_object
from src.memory.store import EpisodicMemoryStore
from src.skills.loader import SkillLibrary
from src.skills.router import SkillRouter


def dump(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def credential(source):
    if source == "env":
        key = os.environ.get("GOMOKU_API_KEY") or os.environ.get("LLM_CENTER_API_KEY", "")
    else:
        config = json.loads((Path.home() / ".claude/settings.json").read_text(encoding="utf-8"))
        key = config.get("env", {}).get("ANTHROPIC_AUTH_TOKEN", "")
    if not key.strip():
        raise RuntimeError("No credential available from selected source")
    return key.strip()


class LiveClient(LLMClient):
    def __init__(self, key):
        super().__init__(base_url="https://llm-center.modelbest.co/v1", api_key=key,
                         model="deepseek-v4.1-flash-mb", use_json_schema=False,
                         timeout=45, max_retries=2)
        self.calls = []
        self.wire_attempts = 0

    def chat_json(self, system_prompt, user_prompt, schema=None, use_reflect_model=False,
                  temperature=0.0, mock_response=None):
        payload = {
            "model": self.model, "messages": [{"role": "system", "content": system_prompt},
                                               {"role": "user", "content": user_prompt}],
            "temperature": 0, "thinking": {"type": "disabled"},
            "max_tokens": 1200, "response_format": {"type": "json_object"}, "stream": False,
        }
        events = []
        for attempt in range(2):
            self.wire_attempts += 1
            request = Request(self.base_url + "/chat/completions", data=json.dumps(payload).encode(),
                              headers={"Authorization": "Bearer " + self.api_key, "Content-Type": "application/json"})
            try:
                started = time.perf_counter()
                with urlopen(request, timeout=self.timeout) as response:
                    result = json.load(response)
                reported = result.get("model", "")
                if reported != self.model:
                    raise LLMResponseError("Provider reported a different model")
                content = result["choices"][0]["message"]["content"]
                parsed = extract_json_object(content)
                usage = result.get("usage") or {}
                if "prompt_tokens" not in usage or "completion_tokens" not in usage:
                    raise LLMResponseError("Provider did not report real token usage")
                measured = self._record_usage(self.model, usage["prompt_tokens"], usage["completion_tokens"], attempt)
                measured["token_usage_estimated"] = False
                self.calls.append({"system": system_prompt, "user": user_prompt, "schema": schema,
                                   "response_content": content, "reported_model": reported,
                                   "usage": usage, "latency_ms": int((time.perf_counter() - started) * 1000),
                                   "attempts": attempt + 1, "prior_attempts": events})
                return parsed, measured
            except HTTPError as exc:
                # Never log provider error bodies, headers, request objects or credentials.
                events.append({"http_status": exc.code})
                if exc.code not in (429, 500, 502, 503, 504) or attempt:
                    raise LLMRequestError("Provider HTTP " + str(exc.code)) from None
            except (URLError, TimeoutError, OSError) as exc:
                events.append({"error_type": type(exc).__name__})
                if attempt:
                    raise LLMRequestError("Transport failed after two attempts") from None
            except (KeyError, IndexError, ValueError, TypeError):
                raise LLMResponseError("Provider returned an invalid or incomplete JSON decision") from None
            time.sleep(1)
        raise LLMRequestError("Request failed")


def source_snapshot(out):
    files = sorted(p for folder in ("src", "benchmarks/memory", "tests")
                   for p in (ROOT / folder).rglob("*") if p.is_file() and p.suffix in (".py", ".md"))
    hashes = {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    with zipfile.ZipFile(out / "source.zip", "x", compression=zipfile.ZIP_DEFLATED) as archive:
        for p in files:
            archive.write(p, str(p.relative_to(ROOT)))
    dump(out / "source_manifest.json", hashes)
    return hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", required=True)
    parser.add_argument("--previous")
    parser.add_argument("--no-memory", action="store_true")
    parser.add_argument("--memory-file", type=Path, default=EXPERIMENT / "memory_v0.json")
    parser.add_argument("--credential-source", choices=("env", "claude-config"), default="env")
    parser.add_argument("--allow-memory-change", action="store_true",
                        help="Explicitly record an intentional training-memory intervention")
    args = parser.parse_args()
    if not args.stage.replace("_", "").replace("-", "").isalnum():
        parser.error("Stage must be a simple identifier")
    out = EXPERIMENT / "runs" / args.stage
    out.mkdir(parents=True, exist_ok=False)
    protocol = json.loads((EXPERIMENT / "protocol.json").read_text())
    library_dir = ROOT / protocol["skill_directory"]
    source_hash = source_snapshot(out)
    memory_hash = hashlib.sha256(args.memory_file.read_bytes()).hexdigest()
    with (out / "memory_snapshot.json").open("xb") as stream:
        stream.write(args.memory_file.read_bytes())
    puzzles_path = EXPERIMENT / "five_dev_puzzles.json"
    puzzles = [PuzzleCase.from_dict(p) for p in json.loads(puzzles_path.read_text())["puzzles"]]
    assert len(puzzles) == 5 and [p.puzzle_id for p in puzzles] == protocol["puzzle_ids"]
    key = credential(args.credential_source)
    result = {"stage": args.stage, "started_at": datetime.now(timezone.utc).isoformat(),
              "model": protocol["model"], "protocol": protocol,
              "source_hash": source_hash, "memory_sha256": memory_hash,
              "memory_intervention": args.allow_memory_change,
              "puzzles_sha256": hashlib.sha256(puzzles_path.read_bytes()).hexdigest(),
              "memory_enabled": not args.no_memory, "rows": []}
    dump(out / "result.json", result)
    for puzzle in puzzles:
        client = LiveClient(key)
        store = None if args.no_memory else EpisodicMemoryStore(str(args.memory_file))
        engine = GomokuHarnessEngine(client, SkillRouter(SkillLibrary(str(library_dir)), mode="dynamic"),
                                     store, enable_memory=not args.no_memory,
                                     candidate_radius=2, sim_depth=2, enable_forcing_proof=True)
        board = replay_board(puzzle.moves)
        options = board_candidates(board)
        row = {"puzzle_id": puzzle.puzzle_id, "category": puzzle.category}
        started = time.perf_counter()
        try:
            move, trace = engine.choose_move(board, options, objective=puzzle.objective or "")
            row.update({"final_move": move, "exact_hit": move in puzzle.best_moves,
                        "model_raw_hit": trace.model_selected_move in puzzle.best_moves,
                        "best_moves": puzzle.best_moves, "trace": trace.to_dict(),
                        "memory_cases": len(store) if store is not None else 0,
                        "memory_diagnostics": getattr(store, "last_diagnostics", {}), "error": None})
        except (LLMRequestError, LLMResponseError) as exc:
            row.update({"error": str(exc), "exact_hit": None, "model_raw_hit": None})
        row["elapsed_ms"] = int((time.perf_counter() - started) * 1000)
        row["wire_attempts"] = client.wire_attempts
        row["client_usage"] = client.get_usage_stats()
        row["calls"] = client.calls
        result["rows"].append(row)
        dump(out / "result.json", result)
        print(json.dumps({k: row.get(k) for k in ("puzzle_id", "final_move", "exact_hit", "model_raw_hit", "error")}, ensure_ascii=False), flush=True)
    rows = result["rows"]
    result["summary"] = {
        "completed": sum(r["error"] is None for r in rows),
        "correct": sum(r["exact_hit"] is True for r in rows),
        "model_raw_correct": sum(r["model_raw_hit"] is True for r in rows),
        "memory_hit_questions": sum(bool(r.get("trace", {}).get("memory_hits")) for r in rows),
        "prompt_tokens": sum(r["client_usage"]["prompt_tokens"] for r in rows),
        "completion_tokens": sum(r["client_usage"]["completion_tokens"] for r in rows),
        "wire_attempts": sum(r["wire_attempts"] for r in rows),
        "safety_retries": sum(r.get("trace", {}).get("safety_retried", False) for r in rows),
    }
    if args.previous:
        previous = json.loads((EXPERIMENT / "runs" / args.previous / "result.json").read_text())
        if previous["puzzles_sha256"] != result["puzzles_sha256"]:
            raise RuntimeError("Previous run does not use the same frozen data")
        memory_changed = previous["memory_sha256"] != memory_hash
        if memory_changed and not args.allow_memory_change:
            raise RuntimeError("Memory changed without an explicit intervention flag")
        indexed = {r["puzzle_id"]: r for r in previous["rows"]}
        result["comparison"] = {
            "previous": args.previous,
            "training_memory_changed": memory_changed,
            "valid": result["summary"]["completed"] == 5 and previous["summary"]["completed"] == 5,
            "gains": [r["puzzle_id"] for r in rows if r["exact_hit"] is True and indexed[r["puzzle_id"]]["exact_hit"] is False],
            "losses": [r["puzzle_id"] for r in rows if r["exact_hit"] is False and indexed[r["puzzle_id"]]["exact_hit"] is True],
            "delta_correct": result["summary"]["correct"] - previous["summary"]["correct"],
            "delta_prompt_tokens": result["summary"]["prompt_tokens"] - previous["summary"]["prompt_tokens"],
        }
    result["finished_at"] = datetime.now(timezone.utc).isoformat()
    dump(out / "result.json", result)
    print(json.dumps({"stage": args.stage, "summary": result["summary"], "comparison": result.get("comparison")}, ensure_ascii=False), flush=True)
    if result["summary"]["completed"] != 5:
        return 2
    if result.get("comparison", {}).get("losses"):
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
