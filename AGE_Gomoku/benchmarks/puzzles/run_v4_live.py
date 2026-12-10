"""Run the v4 live comparison with checkpointed answers and explicit API settings."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import threading
from datetime import datetime, timezone
from functools import wraps
from http.client import IncompleteRead
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

import run
from benchmarks.puzzles import puzzle_runner, skill_experiment
from src.core import llm_client

API_SETTINGS = {"thinking": {"type": "disabled"}, "response_format": {"type": "json_object"}, "max_tokens": 1200}


def completion_body(response):
    if response.headers.get_content_type() != "text/event-stream":
        return response.read()
    tokens, usage, done, finish = [], {}, False, False
    for raw in response:
        if not raw.startswith(b"data:"):
            continue
        data = raw[5:].strip()
        if data == b"[DONE]":
            done = True
            break
        event = json.loads(data)
        if event.get("error"):
            raise OSError("Remote completion stream reported an error.")
        usage = event.get("usage") or usage
        for choice in event.get("choices", ()):
            if choice.get("index", 0) != 0:
                continue
            content = choice.get("delta", {}).get("content")
            if isinstance(content, str):
                tokens.append(content)
            finish = finish or bool(choice.get("finish_reason"))
    if not (done or finish):
        raise OSError("Remote completion stream did not finish.")
    return json.dumps({"choices": [{"message": {"content": "".join(tokens)}}], "usage": usage}).encode("utf-8")


def transport(send):
    @wraps(send)
    def open_completion(request, timeout):
        payload = json.loads(request.data)
        payload.update(API_SETTINGS)
        payload["stream"] = False
        for attempt in range(2):
            if attempt:
                payload["stream"] = True
                payload["stream_options"] = {"include_usage": True}
            wire = Request(request.full_url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                           headers=dict(request.headers), method="POST")
            try:
                with send(wire, timeout=timeout) as response:
                    return io.BytesIO(completion_body(response))
            except HTTPError as exc:
                if exc.code == 400:
                    # Let the final report retain the status, without storing provider payloads.
                    message = exc.read(8192).decode("utf-8", errors="replace").lower()
                    markers = [word for word in ("upstream", "timeout", "json", "parameter", "blocked", "quota", "content", "empty", "length", "overload")
                               if word in message]
                    if markers:
                        print(f"HTTP 400 provider diagnostics: {', '.join(markers)}", flush=True)
                raise
            except (OSError, ValueError, EOFError, IncompleteRead):
                if attempt:
                    raise OSError("Completion transport failed in both ordinary and streaming modes.") from None
    return open_completion


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--timeout", type=int, default=42, help="Per-request wait in seconds")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--split", choices=skill_experiment.PUZZLE_SPLITS, default="all")
    parser.add_argument("--skill-mode", choices=skill_experiment.SKILL_MODES)
    parser.add_argument("--puzzle-id", action="append", default=[])
    parser.add_argument("--direct", action="store_true", help="Use a direct connection for uncached requests")
    parser.add_argument("--skill-dir", type=Path, help="Skill library to use for all and dynamic")
    args = parser.parse_args()
    if args.workers < 1 or args.timeout < 1:
        parser.error("--workers and --timeout must be positive")

    args.output_dir.mkdir(parents=True, exist_ok=True)
    checkpoint = args.output_dir / "completed.jsonl"
    card_dir = args.skill_dir or run.ROOT / "src/skills/library_urgent_defense_v2"
    orig_build, orig_eval = run._build_engine, skill_experiment.evaluate_puzzles
    orig_one, orig_open = puzzle_runner._evaluate_single_puzzle, llm_client.urlopen
    lock = threading.Lock()
    scope_hash = hashlib.sha256(skill_experiment.BENCHMARKS["v4"].read_bytes()).hexdigest()
    skill_hash = hashlib.sha256(json.dumps(skill_experiment.SkillLibrary(str(card_dir)).snapshot(),
                                          ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    settings = {"suite": scope_hash, "skill_library": skill_hash, "api": API_SETTINGS}
    cache = {}
    if checkpoint.exists():
        for line in checkpoint.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            entry = json.loads(line)
            if entry["settings"] == settings and not entry["row"]["error"]:
                cache[(entry["mode"], entry["model"], entry["row"]["puzzle_id"])] = entry["row"]

    def build(**kwargs):
        engine, client, library = orig_build(**kwargs)
        client.use_json_schema = False  # JSON Object is assigned by the transport for every arm.
        client.max_retries = 2
        client.timeout = args.timeout
        return engine, client, library

    def evaluate(engine, puzzles):
        mode, model = engine.skill_router.mode, engine.llm_client.model
        completed = 0

        def record(puzzle, choose_fn, allow_last_trace):
            nonlocal completed
            key = (mode, model, puzzle.puzzle_id)
            row = cache.get(key)
            if row is None:
                row = orig_one(puzzle, choose_fn, allow_last_trace)
                entry = {"mode": mode, "model": model, "settings": settings, "row": row}
                with lock, checkpoint.open("a", encoding="utf-8") as log:
                    log.write(json.dumps(entry, ensure_ascii=False) + "\n")
            with lock:
                completed += 1
                if completed % 5 == 0 or row["error"] or completed == len(puzzles):
                    print(f"{mode} {completed}/{len(puzzles)} {puzzle.puzzle_id} {row['outcome']}", flush=True)
            return row

        puzzle_runner._evaluate_single_puzzle = record
        report = orig_eval(engine, puzzles=puzzles, max_workers=args.workers)
        report["live_validation"] = {"settings": API_SETTINGS, "workers": args.workers, "timeout": args.timeout,
                                     "direct_connection_for_new_requests": args.direct,
                                     "started_with_checkpoint": bool(cache),
                                     "reported_at": datetime.now(timezone.utc).isoformat()}
        return report

    opener = build_opener(ProxyHandler({})).open if args.direct else orig_open
    llm_client.urlopen = transport(opener)
    run._build_engine = build
    skill_experiment.evaluate_puzzles = evaluate
    forwarded = ["--benchmark", "v4", "--puzzle-split", args.split,
                 "--skill-dir", str(card_dir), "--output-dir", str(args.output_dir)]
    if args.skill_mode:
        forwarded.extend(["--mode", "puzzle", "--no-memory", "--skill-mode", args.skill_mode])
    else:
        forwarded.extend(["--mode", "skill-compare"])
    for puzzle_id in args.puzzle_id:
        forwarded.extend(["--puzzle-id", puzzle_id])
    return run.main(forwarded)


if __name__ == "__main__":
    raise SystemExit(main())
