"""Behavioral checks for preserved proposals and bounded reply plans."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.common.board_utils import FastBoard,xy
from src.common.schemas import MemoryHint
from src.core.engine import GomokuHarnessEngine
from src.core.tools import simulate_candidates
from src.memory.plans import PlanMemoryStore,map_offset
from src.memory.symmetry_d4 import transform_local_coord


class Client:
    def __init__(self):self.prompts=[]
    def chat_json(self,system_prompt,user_prompt,**kwargs):
        self.prompts.append(user_prompt)
        return ({'candidates':['E9','D10','G8'],'analysis':'independent baseline'} if len(self.prompts)==1
                else {'final_move':'E9','rationale':'compare branches'}),{}


class Store:
    def retrieve_verified(self,ctx):
        return MemoryHint(['source'],['CONSIDER F9'],'memory_marker',['F9'],[])
    def validate_with_simulation(self,hint,table):
        assert 'F9' in table
        return hint


def sample_board():
    b=FastBoard()
    for m in ['H8','I7','K8','J9','G10','G7','H7','H6','J8','I8','I6','F8','I5']:b.play_stone(xy(m))
    return b


class TestPlanMemory(unittest.TestCase):
    def test_memory_cannot_evict_baseline_and_first_prompt_is_memory_free(self):
        client=Client();engine=GomokuHarnessEngine(client,memory_store=Store(),enable_skills=False,
                          sim_depth=3,preserve_memory_candidates=True,enable_safety_gate=False)
        _,trace=engine.choose_move(sample_board(),['E9','D10','G8','F9','H5'])
        self.assertEqual(trace.baseline_candidates,['E9','D10','G8'])
        self.assertEqual(trace.proposed_moves,['E9','D10','G8','F9','H5'])
        self.assertEqual(trace.memory_added_candidates,['F9'])
        self.assertNotIn('memory_marker',client.prompts[0])
        self.assertIn('memory_marker',client.prompts[1])
        self.assertEqual(trace.simulation_budget['depth'],3)

    def test_same_tool_budget_and_first_prompt_without_memory(self):
        a=Client();b=Client()
        engines=[GomokuHarnessEngine(a,memory_store=Store(),enable_skills=False,sim_depth=3,
                    preserve_memory_candidates=True,enable_safety_gate=False),
                 GomokuHarnessEngine(b,enable_memory=False,enable_skills=False,sim_depth=3,
                    preserve_memory_candidates=True,enable_safety_gate=False)]
        traces=[e.choose_move(sample_board(),['E9','D10','G8','F9','H5'])[1] for e in engines]
        self.assertEqual(a.prompts[0],b.prompts[0])
        self.assertEqual(traces[0].simulation_budget,traces[1].simulation_budget)
        self.assertEqual(traces[0].baseline_candidates,traces[1].baseline_candidates)

    def test_depth3_returns_real_reply_then_followup_and_preserves_board(self):
        b=sample_board();original=b.to_ascii();moves=list(b.moves)
        table=simulate_candidates(b,['E9'],depth=3,include_branches=True)
        branches=table['E9']['reply_branches'];self.assertTrue(branches)
        self.assertLessEqual(len(branches),4)
        for branch in branches:
            self.assertLessEqual(len(branch['checked_followups']),3)
            c=b.clone();c.play_stone(xy('E9'));self.assertTrue(c.is_legal(xy(branch['opponent_reply'])))
            c.play_stone(xy(branch['opponent_reply']))
            if branch['my_best_followup']:self.assertTrue(c.is_legal(xy(branch['my_best_followup'])))
        self.assertEqual(b.to_ascii(),original);self.assertEqual(b.moves,moves)

    def test_all_plan_offsets_use_same_inverse_d4(self):
        for transform in range(8):
            for p in [(1,2),(-3,1),(0,-4)]:
                canonical=transform_local_coord(*p,transform)
                expected=chr(65+7+p[0])+str(8+p[1])
                self.assertEqual(map_offset(canonical,(7,7),transform),expected)

    def test_unsafe_reply_or_missing_followup_rejects_plan(self):
        store=PlanMemoryStore.__new__(PlanMemoryStore);store.last_diagnostics={}
        hint=MemoryHint(['source'],[],'',['E9'],[])
        bad={'E9':{'legal':True,'reply_branches':[{'opponent_wins':False,'opponent_unstoppable':False,'my_best_followup':None}]}}
        validated=store.validate_with_simulation(hint,bad)
        self.assertFalse(validated.matched_case_ids)
        self.assertTrue(store.last_diagnostics['rejected_plan_actions'])

    def test_validated_plan_has_goal_reply_followup_and_failure_scope(self):
        store=PlanMemoryStore.__new__(PlanMemoryStore);store.last_diagnostics={}
        hint=MemoryHint(['source'],[],'',['E9'],[{'move':'E9','goal':'retain initiative','source_outcome':'eventual_source_win'}])
        table=simulate_candidates(sample_board(),['E9'],depth=3,include_branches=True)
        validated=store.validate_with_simulation(hint,table)
        self.assertTrue(validated.plans)
        p=validated.plans[0]
        self.assertEqual(p['source_plans'][0]['goal'],'retain initiative')
        self.assertTrue(p['current_adapted_branches'][0]['then_consider'])
        self.assertIn('not_full_game_proof',p['verification'])

    def test_extended_search_obeys_cap_preserves_board_and_reports_completion(self):
        from src.core.continuations import extend_candidates
        b=sample_board();original=b.to_ascii()
        result=extend_candidates(b,['E9'],node_budget=48,max_total_plies=7)['E9']
        self.assertLessEqual(result['extra_nodes_used'],48)
        self.assertLessEqual(result['completed_total_plies'],7)
        self.assertEqual(b.to_ascii(),original)
        self.assertIn('not_all_legal',result['scope'])
        # A tiny budget must not claim to have completed a12-ply horizon.
        tiny=extend_candidates(b,['E9'],node_budget=1,max_total_plies=12)['E9']
        self.assertEqual(tiny['completed_total_plies'],3)
        self.assertTrue(tiny['budget_exhausted'])

    def test_deeper_detected_loss_rejects_a_shallow_safe_plan(self):
        store=PlanMemoryStore.__new__(PlanMemoryStore);store.last_diagnostics={}
        hint=MemoryHint(['source'],[],'',['E9'],[])
        table=simulate_candidates(sample_board(),['E9'],depth=3,include_branches=True)
        table['E9']['extended_continuation']={'value':-100000}
        self.assertFalse(store.validate_with_simulation(hint,table).plans)

    @unittest.skipUnless((Path(__file__).resolve().parents[1]/'reports/gomocup_plan_memory_30_20261211/comparison.json').exists(),'Local experiment optional')
    def test_180_decisions_preserve_shared_proposals_and_matching_tool_caps(self):
        base=Path(__file__).resolve().parents[1]/'reports/gomocup_plan_memory_30_20261211'
        protocol=json.loads((base/'protocol.json').read_text());real_calls=0
        for p in (base/'proposals').glob('*.json'):
            real_calls+=json.loads(p.read_text())['usage']['calls']
        for variant in ['standard','budget4x','horizon12']:
            for pid in protocol['question_ids']:
                pair={a:json.loads((base/variant/'results'/a/(pid+'.json')).read_text()) for a in ['no_memory','memory']}
                left,right=pair['no_memory'],pair['memory']
                self.assertEqual(left['source_proposal_sha256'],right['source_proposal_sha256'])
                self.assertEqual(left['trace']['baseline_candidates'],right['trace']['baseline_candidates'])
                self.assertEqual(left['trace']['simulation_budget'],right['trace']['simulation_budget'])
                for arm,row in pair.items():
                    self.assertIsNone(row['error'])
                    self.assertFalse(row['trace']['active_skills'])
                    self.assertTrue(set(row['trace']['baseline_candidates'])<=set(row['trace']['proposed_moves']))
                    self.assertEqual(len(row['trace']['proposed_moves']),5)
                    self.assertTrue(row['calls'][0]['replayed_shared_proposal'])
                    self.assertEqual(row['calls'][0]['usage']['prompt_tokens'],0)
                    real_calls+=row['usage']['calls']
                    for f in row['trace']['simulation_table'].values():
                        extra=f.get('extended_continuation')
                        if extra:
                            self.assertLessEqual(extra['extra_nodes_used'],48 if variant=='budget4x' else 240)
                            self.assertLessEqual(extra['completed_total_plies'],7 if variant=='budget4x' else 12)
                if not right['trace']['memory_hits']:
                    self.assertEqual(left['calls'][-1]['user'],right['calls'][-1]['user'])
        self.assertEqual(real_calls,210)

    @unittest.skipUnless((Path(__file__).resolve().parents[1]/'reports/gomocup_plan_memory_30_20261211/plans_frozen.json').exists(),'Local plans optional')
    def test_plan_observed_branches_reconstruct_exact_training_game(self):
        from src.memory.symmetry_d4 import canonicalize_patch,extract_patch
        root=Path(__file__).resolve().parents[1]
        games={g['game_id']:g for g in json.loads((root/'reports/memory_iteration_20261210/experience_scaling/games_100/training_games.json').read_text())['records']}
        plans=json.loads((root/'reports/gomocup_plan_memory_30_20261211/plans_frozen.json').read_text())['plans']
        self.assertEqual(len(plans),373)
        for plan in plans:
            game=games[plan['game_id']];index=plan['turn']-1;b=FastBoard()
            for m in game['moves'][:index]:b.play_stone(xy(m))
            focus=b.moves[-1];key,transform=canonicalize_patch(extract_patch(b.board,focus,b.now_playing,9))
            self.assertEqual(key,plan['canonical_key'])
            self.assertEqual(map_offset(plan['first_local'],focus,transform),game['moves'][index])
            observed=plan['branches'][0]
            self.assertEqual(map_offset(observed['opponent_local'],focus,transform),game['moves'][index+1])
            self.assertEqual(map_offset(observed['followup_local'],focus,transform),game['moves'][index+2])
            self.assertEqual(plan['source_actual_line'],game['moves'][index:index+5])
            self.assertIn('not_a_move_quality_label',plan['causal_status'])


if __name__=='__main__':unittest.main()
