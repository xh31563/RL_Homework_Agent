"""Branch plans from disjoint games, with current three-ply checks.

Historical outcomes are observations, not causal move labels. Adapted branches
are explicitly separated from the recorded continuation and are never proofs.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from src.common.board_utils import label, xy
from src.common.schemas import MemoryHint
from src.memory.lessons import conditional_lessons
from src.memory.store import EpisodicMemoryStore, _collect_focus_points, _infer_query_threat_tags, _tag_jaccard
from src.memory.symmetry_d4 import (apply_transform_patch, extract_patch, flatten_patch,
                                  inverse_transform_local_coord, patch_similarity)


def map_offset(offset, focus, transform):
    if offset is None:
        return None
    dx, dy = inverse_transform_local_coord(*offset, transform)
    x, y = focus[0]+dx, focus[1]+dy
    return label((x,y)) if 0<=x<15 and 0<=y<15 else None


class PlanMemoryStore:
    """Retrieval does no search; all current validation reuses the shared tool table."""
    def __init__(self, cases_path, plans_path):
        self.legacy = EpisodicMemoryStore(str(cases_path))
        self.plans = json.loads(Path(plans_path).read_text())['plans']
        self.last_diagnostics = {}

    def __len__(self):
        return len(self.legacy)

    def retrieve_verified(self, ctx):
        allowed = set(ctx.candidates)
        tags = _infer_query_threat_tags(ctx.threats)
        ranked = []
        for focus in _collect_focus_points(ctx, max_points=5):
            patch = extract_patch(ctx.board_matrix, focus, ctx.side, 9)
            flats = [flatten_patch(apply_transform_patch(patch,t)) for t in range(8)]
            for plan in self.plans:
                similarities = [patch_similarity(flat,plan['canonical_key']) for flat in flats]
                transform = max(range(8), key=lambda t:similarities[t])
                geometry = similarities[transform]
                score = .85*geometry+.15*_tag_jaccard(tags,plan['tags']) if tags and plan['tags'] else geometry
                if geometry<.5 or score<.65:
                    continue
                move = map_offset(plan['first_local'],focus,transform)
                if move not in allowed:
                    continue
                mapped = [{**branch,'opponent_reply':map_offset(branch['opponent_local'],focus,transform),
                           'my_followup':map_offset(branch['followup_local'],focus,transform)} for branch in plan['branches']]
                ranked.append((score,plan['plan_id'],move,plan,mapped))
        ranked.sort(key=lambda r:(-r[0],r[1],r[2]))
        selected=[]; seen=set();counterexamples=[]
        for score,pid,move,plan,branches in ranked:
            is_negative_role = (
                plan.get('source_outcome')=='eventual_source_loss'
                or plan.get('evidence_role') in ('observed_failure','counterfactual_hypothesis')
            )
            if is_negative_role:
                if len(counterexamples)<2:
                    counterexamples.append({'plan_id':pid,'first_move':move,'similarity':round(score,4),
                                            'source_game':plan['game_id'],'source_evidence':plan['evidence_type'],
                                            'evidence_role':plan.get('evidence_role'),
                                            'branches':branches,'note':'observed_loss_or_unverified_hypothesis_not_a_candidate'})
                continue
            if len(selected)>=2:
                continue
            if move in seen:
                continue
            seen.add(move)
            selected.append({'plan_id':pid,'move':move,'similarity':round(score,4),
                             'goal':plan['goal'],'source_game':plan['game_id'],
                             'source_evidence':plan['evidence_type'],'source_outcome':plan['source_outcome'],
                             'historical_branches':branches,'failure_conditions':plan['failure_conditions']})
        # Preserve the legacy geometric search as a fallback, but defer all
        # current safety/continuation checking to the common simulation budget.
        legacy=self.legacy._retrieve(ctx,top_k=2,min_similarity=.65,verify_current=False)
        suggestions=[p['move'] for p in selected]
        for move in re.findall(r'CONSIDER\s+([A-O](?:1[0-5]|[1-9]))\b','\n'.join(legacy.mapped_warnings)):
            if move in allowed and move not in suggestions:
                suggestions.append(move)
        kind='branch_plan' if selected else 'geometric_case' if legacy.matched_case_ids else 'none'
        hint=MemoryHint([p['plan_id'] for p in selected]+legacy.matched_case_ids,
                        legacy.mapped_warnings,legacy.prompt_text,suggestions[:2],selected)
        if not hint.matched_case_ids:
            hint,diagnostic=conditional_lessons(ctx,self.legacy.cases,top_k=2)
            kind=diagnostic.get('retrieval_kind','none')
            # Conditions are reminders, not transferred plans or guaranteed actions.
            hint.suggested_moves=list(dict.fromkeys(m for e in diagnostic.get('evidence',[]) for m in e['current_points']))[:2]
            self.last_diagnostics=diagnostic
        else:
            self.last_diagnostics={}
        self.last_diagnostics.update({'retrieval_kind':kind,'retrieved_plans':selected,
                                     'historical_counterexamples':counterexamples,
                                     'suggested_moves':hint.suggested_moves,
                                     'current_validation':'deferred_to_shared_3ply_table',
                                     'legacy_cases':len(self.legacy),'plan_records':len(self.plans)})
        return hint

    def validate_with_simulation(self, hint, sim_table):
        verified=[];rejected=[]
        for move in hint.suggested_moves:
            f=sim_table.get(move,{})
            branches=f.get('reply_branches',[])
            safe=bool(f.get('legal')) and not f.get('opp_immediate_wins')
            safe=safe and (f.get('immediate_win') or bool(branches))
            safe=safe and not any(b['opponent_wins'] or b['opponent_unstoppable'] or not b['my_best_followup'] for b in branches)
            extension=f.get('extended_continuation',{})
            if extension.get('value') is not None and extension['value']<=-80000:
                safe=False
            if not safe:
                rejected.append({'move':move,'reason':'fails_bounded_reply_or_followup_check'});continue
            history=[p for p in hint.plans if p['move']==move]
            current=[{'if_opponent':b['opponent_reply'],'then_consider':b['my_best_followup'],
                      'score_after_followup':b['score_after_followup']} for b in branches]
            verified.append({'first_move':move,'source_plans':history,'current_adapted_branches':current,
                             'extended_check':extension,
                             'verification':'max4_tactical_replies_and_max3_followups_per_reply_not_full_game_proof',
                             'failure_conditions':['any faster opponent win outside the bounded reply set',
                                                   'changed global threats invalidate this local analogy',
                                                   'proposed followup no longer legal or fails tactical safety']})
        self.last_diagnostics.update({'validated_plan_actions':verified,'rejected_plan_actions':rejected})
        text=''
        if verified:
            text=('Historical plans, adapted and checked on the CURRENT board. Historical winning/losing '
                  'game outcomes do NOT prove the first move was good/bad. Keep every baseline candidate; '
                  'compare these plans with independent alternatives. A forced win outranks branch count. '
                  'The reply set is bounded; do not claim complete safety.\n'+json.dumps(verified,ensure_ascii=False))
            if self.last_diagnostics.get('historical_counterexamples'):
                text+='\nRelated historical failures (cautions, not a current AVOID proof): '+json.dumps(self.last_diagnostics['historical_counterexamples'],ensure_ascii=False)
        elif hint.matched_case_ids and not hint.suggested_moves:
            text=hint.prompt_text
        return MemoryHint(hint.matched_case_ids if text else [],
                          ['PLAN CONSIDER '+p['first_move'] for p in verified] if verified else hint.mapped_warnings if text else [],
                          text,[p['first_move'] for p in verified],verified)
