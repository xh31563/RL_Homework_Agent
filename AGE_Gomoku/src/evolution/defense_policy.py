"""Local candidate family for a bounded response to a refuted shortlist."""
from dataclasses import asdict, dataclass
import json
from time import perf_counter_ns

from src.common.board_utils import FastBoard, label
from src.core.forcing import forcing_lines, point, label as bit_label
from src.core.perception import build_board_context
from src.core.tools import safety_gate_check
from src.evolution.policy_proposer import JSON_FENCE, PolicyProposer, _unique_keys

__author__ = "Member D (Arena, RSI Evolution & Visualization)"

ACTIONS = {"action": "first_ranked_unrefuted_defense", "priority": "after_existing_guards",
           "fallback": "keep_parent_move"}
PARAMETERS = {"reply_preparations": (2, 3, 4), "max_refutation_plies": (5, 7, 9), "focus_limit": (4, 5, 6)}

@dataclass(frozen=True)
class DefensePolicy:
    reply_preparations: int
    max_refutation_plies: int
    focus_limit: int

    @classmethod
    def from_dict(cls, values):
        if not isinstance(values, dict) or set(values) != PARAMETERS.keys():
            raise ValueError("Unexpected defensive trigger fields.")
        if any(type(values[k]) is not int or values[k] not in permitted for k, permitted in PARAMETERS.items()):
            raise ValueError("Defensive trigger outside allowed bounds.")
        return cls(**values)

def threat_lines(prefix, move, preparations, max_plies):
    """After a trial move, search all opponent forcing starts with the shared solver."""
    next_moves = [*prefix, move]
    black = sum(point(m) for m in next_moves[::2])
    white = sum(point(m) for m in next_moves[1::2])
    attacker, defender = (black,white) if len(next_moves)%2 == 0 else (white,black)
    return {bit_label(line[0]): [bit_label(m) for m in line]
            for line in forcing_lines(attacker, defender, preparations).values() if len(line) <= max_plies}

def resolve(policy, board, options, move, trace):
    audit = {"parent_move": move, "refutations": {}, "expanded": [], "policy": asdict(policy)}
    if (trace.fast_path or trace.safety_retried or trace.safety_reason or trace.forcing_guard_move
            or trace.forcing_proofs):
        return move, "existing_guard", audit
    if trace.phase != "urgent_defense":
        return move, "outside_defense", audit
    shortlist = list(dict.fromkeys(trace.model_proposed_moves))
    if (options is None or len(shortlist) < 2 or move != trace.model_selected_move or move not in shortlist
            or not set(shortlist) <= set(options)
            or not all(isinstance(trace.simulation_table.get(m), dict) for m in shortlist)):
        return move, "missing_shortlist_evidence", audit
    fb = board if isinstance(board, FastBoard) else FastBoard.from_chessboard(board)
    prefix = [label(p) for p in fb.moves]

    def inspect(choice):
        lines = threat_lines(prefix, choice, policy.reply_preparations, policy.max_refutation_plies)
        audit["refutations"][choice] = lines
        return bool(lines)

    # Only expand if every already evaluated proposal has an actual bounded refutation.
    if not all(inspect(choice) for choice in (move, *(m for m in shortlist if m != move))):
        return move, "unrefuted_shortlist", audit
    ctx = build_board_context(board, allowed_options=options, radius=2)
    for alternate in ctx.focus_candidates[:policy.focus_limit]:
        if alternate in shortlist:
            continue
        audit["expanded"].append(alternate)
        if not inspect(alternate) and safety_gate_check(fb, alternate)[0]:
            return alternate, "selected_ranked_defense", audit
    return move, "no_unrefuted_expansion", audit

class DefenseEngine:
    def __init__(self, engine, policy):
        self.engine, self.policy, self.name = engine, policy, engine.name

    def choose_move(self, board, options=None, *, objective=""):
        move, trace = self.engine.choose_move(board, options, objective=objective)
        started = perf_counter_ns()
        choice, status, audit = resolve(self.policy, board, options, move, trace)
        audit.update(status=status, final_move=choice, elapsed_ns=perf_counter_ns()-started)
        if isinstance(trace.simulation_table.get(move), dict):
            trace.simulation_table[move]["d_defense_policy"] = audit
        if choice != move:
            trace.final_move = choice
            trace.rationale = f"D defense policy: {choice} was first in expanded focus order to pass safety and bounded reply search."
        trace.latency_ms += audit["elapsed_ns"] // 1_000_000
        return trace.final_move, trace

    def choose_move_for_objective(self, board, options, objective):
        return self.choose_move(board, options, objective=objective)

    def reset_traces(self):
        self.engine.reset_traces()

def parse(raw, evidence_id, fence=False):
    fenced = JSON_FENCE.fullmatch(raw) if fence else None
    v = json.loads(fenced.group(1) if fenced else raw, object_pairs_hook=_unique_keys)
    if (not isinstance(v, dict) or set(v) != set(ACTIONS) | {"evidence_id","when"}
            or v["evidence_id"] != evidence_id or any(v[k] != val for k,val in ACTIONS.items())):
        raise ValueError("Expected the frozen action, fallback, priority and evidence ID.")
    return DefensePolicy.from_dict(v["when"])

class DefenseProposer(PolicyProposer):
    def propose(self, parent, generation, audit):
        example = {**ACTIONS,"evidence_id":self.evidence["id"],
                   "when":{"reply_preparations":3,"max_refutation_plies":7,
                           "focus_limit": (4,5,6)[generation-1]}}
        if parent is not None and asdict(parent)==example["when"]:
            example["when"]["focus_limit"] = 5 if parent.focus_limit == 4 else 4
        values = {"development_evidence":self.evidence,
                  "parent_when":asdict(parent) if parent else None}
        audit.update(evidence_ids=[self.evidence["id"]],proposal_input=values)
        raw_example=json.dumps(example)
        system = ("Propose one defensive condition based only on the archived pre-move evidence and parent. "
                  "The action runs only in urgent defense after all existing guards, only if every model shortlist "
                  "move permits a bounded opponent consecutive-four win. It inspects at most the first focus_limit "
                  "moves in the existing rank order, taking the first expanded unrefuted move that passes safety. "
                  "An unrefuted move has no proof found within the bound. It need not hold globally. "
                  "Change only reply_preparations (2,3,4), max_refutation_plies (5,7,9), focus_limit (4,5,6). "
                  "Use plain JSON with this shape: " + raw_example)
        raw=self._request("proposal",system,values,
                          f"```json\n{raw_example}\n```" if generation == 1 else raw_example,audit)
        try:
            policy=parse(raw,self.evidence["id"])
        except ValueError as exc:
            audit["format_error"]=str(exc)
            before=parse(raw,self.evidence["id"],fence=True)
            repaired=self._request("repair","Remove only invalid formatting. Return identical JSON fields and values.",
                                   {"original_output":raw,"format_error":str(exc)},raw_example,audit)
            policy=parse(repaired,self.evidence["id"])
            audit["repair_mapping"]={**{k:{"before":v,"after":v} for k,v in ACTIONS.items()},
                                      "evidence_id":{"before":self.evidence["id"],"after":self.evidence["id"]},
                                      "when":{"before":asdict(before),"after":asdict(policy)}}
            audit["repair_semantics_equal"]=before==policy
            if before!=policy:
                raise ValueError("Format repair altered the condition.")
        if policy==parent:
            raise ValueError("The proposed condition equals the parent.")
        return policy
