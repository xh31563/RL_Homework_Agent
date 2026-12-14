"""Verified developer evidence and one-shot, semantics-preserving policy proposals."""
from __future__ import annotations

from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import re

from benchmarks.puzzles.puzzle_runner import board_candidates, replay_board
from src.core.forcing import prove_forcing_moves
from src.evolution.proof_policy import ProofPolicy

__author__ = "Member D (Arena, RSI Evolution & Visualization)"

ACTIONS = {
    "action": "select_unique_shortest_proof",
    "priority": "after_existing_guards",
    "fallback": "keep_parent_move",
}
FIELDS = set(ACTIONS) | {"evidence_id", "when"}
JSON_FENCE = re.compile(r"\s*```(?:json)?[ \t]*\r?\n(.*?)\r?\n```\s*", re.DOTALL)


def load_development_evidence(path: Path, project: Path):
    """Rebuild the evidence from a verified archived game, returning a projection for the proposer."""
    data = json.loads(path.read_bytes())
    item = data["verified_development_evidence"]
    source = (project.parent / data["source"]).resolve()
    source.relative_to((project / "outputs/member_d/arena").resolve())
    source_bytes = source.read_bytes()
    if sha256(source_bytes).hexdigest() != data["source_sha256"]:
        raise ValueError("The archived development game fingerprint differs.")
    game = json.loads(source_bytes)
    turn = item["turn"]
    if type(turn) is not int or not 1 <= turn <= len(game["moves"]):
        raise ValueError("Invalid archived turn.")
    prefix = game["moves"][:turn - 1]
    trace = game["turns"][turn - 1]
    played = game["moves"][turn - 1]
    shortlist = trace["model_proposed_moves"]
    board = replay_board(prefix)
    state = {"coordinates": "board[x][y], zero-indexed; 1 black, -1 white",
             "side_to_move": board.now_playing, "board": board.board}
    digest = sha256(json.dumps(state, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    evidence_id = f"{game['game_id']}:{turn}:{digest[:16]}"
    if (item["id"] != evidence_id or item["board_sha256"] != digest or item["prefix"] != prefix
            or item["actual"] != played or item["candidate_set"] != shortlist
            or played not in shortlist or set(shortlist) - set(board_candidates(board))):
        raise ValueError("The supplied development facts do not match the archived pre-move position.")
    proofs = {str(budget): prove_forcing_moves(prefix, shortlist, preparations=budget) for budget in (3, 5)}
    if (not proofs["5"] or played in proofs["5"]
            or proofs["3"] != item["default_preparations_three_proofs_for_candidates"]
            or any(item["proofs_with_five_preparations"][p]["line"] != line for p, line in proofs["5"].items())):
        raise ValueError("The proposed developer evidence fails proof replay.")
    return {"id": evidence_id, "source_sha256": data["source_sha256"], "turn": turn,
            "board_sha256": digest, "side": board.now_playing, "moves_before_turn": prefix,
            "played": played, "shortlist": shortlist, "replayed_proofs": proofs}


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate key {key}.")
        result[key] = value
    return result


def _parse_proposal(raw, evidence_id, *, allow_fence=False):
    fence = JSON_FENCE.fullmatch(raw) if allow_fence else None
    data = json.loads(fence.group(1) if fence else raw, object_pairs_hook=_unique_keys)
    if (not isinstance(data, dict) or set(data) != FIELDS or data["evidence_id"] != evidence_id
            or any(data[key] != value for key, value in ACTIONS.items())):
        raise ValueError("Expected exact fields, verified evidence ID, and fixed action, priority and fallback.")
    return ProofPolicy.from_dict(data["when"])


class PolicyProposer:
    """The proposer receives a single verified case and the current decision condition."""

    def __init__(self, evidence, request_raw=None):
        self.evidence = evidence
        self.request_raw = request_raw

    def propose(self, parent, generation, audit):
        example = {**ACTIONS, "evidence_id": self.evidence["id"],
                   "when": {"preparations": 5, "max_plies": 11, "min_candidates": 2}}
        if parent is not None:
            example["when"]["min_candidates"] = 3 if parent.min_candidates == 2 else 2
        prompt = {
            "development_evidence": self.evidence,
            "parent_when": asdict(parent) if parent is not None else None,
        }
        system = (
            "Propose one executable shortlist policy. Use only this development evidence and parent policy. "
            "Return plain JSON matching this example. Use preparations 3 or 5, max_plies 3, 5, 7, 9, 11 or 13, "
            "min_candidates 2 or 3. Change only allowed when values from the template. "
            + json.dumps(example, ensure_ascii=False)
        )
        mock_raw = json.dumps(example)
        if generation == 1:
            mock_raw = f"```json\n{mock_raw}\n```"
        audit["evidence_ids"] = [self.evidence["id"]]
        audit["proposal_input"] = prompt
        raw = self._request("proposal", system, prompt, mock_raw, audit)
        try:
            policy = _parse_proposal(raw, self.evidence["id"])
        except ValueError as exc:
            audit["format_error"] = str(exc)
            try:
                before = _parse_proposal(raw, self.evidence["id"], allow_fence=True)
            except ValueError as cause:
                raise ValueError("The original condition cannot be independently recovered for a format-only repair.") from cause
            repaired = self._request(
                "repair", "Remove only invalid formatting. Return the same JSON, with all fields and values identical.",
                {"original_output": raw, "format_error": str(exc)}, json.dumps(example), audit,
            )
            policy = _parse_proposal(repaired, self.evidence["id"])
            audit["repair_mapping"] = {
                key: {"before": old, "after": new}
                for key, old, new in (
                    ("evidence_id", self.evidence["id"], self.evidence["id"]),
                    ("when", asdict(before), asdict(policy)),
                    *((key, value, value) for key, value in ACTIONS.items()),
                )
            }
            audit["repair_semantics_equal"] = before == policy
            if before != policy:
                raise ValueError("Repair altered the executable trigger.")
        if policy == parent:
            raise ValueError("The proposed condition equals the parent.")
        return policy

    def _request(self, stage, system, values, mock_output, audit):
        entry = {"stage": stage}
        audit.setdefault("calls", []).append(entry)
        prompt = json.dumps(values, ensure_ascii=False)
        if self.request_raw is not None:
            raw, usage = self.request_raw(system, prompt)
        else:
            raw, usage = mock_output, {"prompt_tokens": 0, "completion_tokens": 0, "mock": True}
        entry.update(raw_output=raw, usage=usage)
        return raw
