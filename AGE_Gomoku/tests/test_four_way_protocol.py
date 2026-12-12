"""Audit source separation and real saved decisions in the optional local run."""
import hashlib
import json
from pathlib import Path
import unittest

from src.common.board_utils import FastBoard,xy

OUT=Path(__file__).resolve().parents[1]/'reports/memory_four_way_20261212'


@unittest.skipUnless((OUT/'protocol.json').exists(),'Local four-arm experiment optional')
class TestFourWayProtocol(unittest.TestCase):
    def test_training_only_and_no_memory_snapshot_mutation(self):
        protocol=json.loads((OUT/'protocol.json').read_text())
        self.assertEqual(protocol['total_games'],28)
        self.assertFalse(protocol['memory_update']);self.assertFalse(protocol['skill'])
        local=json.loads((OUT/'local_frozen.json').read_text())
        whole=json.loads((OUT/'whole_frozen.json').read_text())
        self.assertEqual(len(local['plans']),59);self.assertEqual(len(whole['episodes']),15)
        self.assertTrue(all(g.startswith('train_') for g in local['source_games']))
        self.assertEqual({e['game_id'] for e in whole['episodes']},set(local['source_games']))
        for name,expected in protocol['hashes'].items():
            self.assertEqual(hashlib.sha256((OUT/name).read_bytes()).hexdigest(),expected)

    def test_saved_turns_replay_and_arm_switches_remain_separate(self):
        for folder in (OUT/'games').glob('*'):
            if not (folder/'start.json').exists():continue
            start=json.loads((folder/'start.json').read_text());arm=start['arm'];b=FastBoard()
            for m in start['scenario']['opening_moves']:b.play_stone(xy(m))
            for path in sorted((folder/'turns').glob('*.json')):
                t=json.loads(path.read_text());self.assertFalse(b.is_ended())
                self.assertEqual(t['ply'],len(b.moves)+1);self.assertEqual(t['side'],b.now_playing)
                if t['actor']=='agent':
                    tr=t['trace'];self.assertFalse(tr['active_skills'])
                    self.assertTrue(set(tr['baseline_candidates'])<=set(tr['proposed_moves']))
                    self.assertLessEqual(len(tr['proposed_moves']),5)
                    if arm in ['none','whole']:self.assertFalse(tr['memory_added_candidates'])
                    if arm=='none':self.assertFalse(tr['memory_hits'])
                    if arm=='local':self.assertFalse(any(x.startswith('episode_') for x in tr['memory_hits']))
                    if arm=='whole':self.assertTrue(all(x.startswith('episode_') for x in tr['memory_hits']))
                    for facts in tr['simulation_table'].values():
                        ext=facts.get('extended_continuation')
                        if ext:self.assertLessEqual(ext['extra_nodes_used'],112)
                    for c in t['calls']:
                        self.assertEqual(c['reported_model'],'deepseek-v4.1-flash-mb')
                        self.assertEqual(c['thinking'],'disabled')
                        if 'Task (Step 1 - Candidate Proposal)' in c['user']:
                            self.assertNotIn('Whole-game strategic memory.',c['user'])
                            self.assertNotIn('Historical plans, adapted',c['user'])
                b.play_stone(xy(t['move']))
            if (folder/'game.json').exists():
                game=json.loads((folder/'game.json').read_text())
                self.assertTrue(b.is_ended());self.assertEqual(b.winner,game['winner'])

    def test_shared_proposals_hash_and_content_match_saved_cache(self):
        for folder in (OUT/'games').glob('*'):
            for path in sorted((folder/'turns').glob('*.json')):
                t=json.loads(path.read_text())
                for call in t.get('calls',[]):
                    if 'source_proposal_sha256' not in call:continue
                    key=hashlib.sha256(json.dumps([call['system'],call['user'],call['schema']],sort_keys=True).encode()).hexdigest()
                    cache=OUT/'shared_proposals'/f'{key}.json';source=json.loads(cache.read_text())
                    self.assertEqual(call['source_proposal_sha256'],hashlib.sha256(cache.read_bytes()).hexdigest())
                    self.assertEqual(call['response_content'],source['response_content'])


if __name__=='__main__':unittest.main()
