"""Audit actual calibrated games, including every opponent search contract."""
import hashlib
import json
import unittest
from pathlib import Path

from src.common.board_utils import FastBoard,xy

OUT=Path(__file__).resolve().parents[1]/'reports/memory_calibrated_four_way_20261212'


@unittest.skipUnless((OUT/'protocol.json').exists(),'Optional local calibrated experiment')
class TestCalibratedRun(unittest.TestCase):
    def test_frozen_inputs_and_calibration_precede_formal_games(self):
        p=json.loads((OUT/'protocol.json').read_text())
        c=json.loads((OUT.parent/'opponent_calibration_20261212/selection.json').read_text())
        self.assertLess(c['created'],p['created']);self.assertTrue(c['intermediate_difficulty_observed'])
        self.assertEqual(p['opponent']['nodes'],0);self.assertEqual(p['opponent']['max_depth'],1)
        self.assertFalse(p['memory_update']);self.assertEqual(p['local_records'],59)
        for name,h in p['hashes'].items():self.assertEqual(hashlib.sha256((OUT/name).read_bytes()).hexdigest(),h)

    def test_replay_saved_turns_and_validate_each_opponent_search(self):
        for folder in (OUT/'games').glob('*'):
            if not (folder/'start.json').exists():continue
            start=json.loads((folder/'start.json').read_text());b=FastBoard()
            for m in start['scenario']['opening_moves']:b.play_stone(xy(m))
            for path in sorted((folder/'turns').glob('*.json')):
                t=json.loads(path.read_text());self.assertFalse(b.is_ended());self.assertEqual(t['ply'],len(b.moves)+1)
                self.assertEqual(t['side'],b.now_playing)
                if t['actor']=='opponent':
                    ref=t['reference'];contract=ref['search_contract']
                    self.assertTrue(contract['validated']);self.assertFalse(contract['node_cutoff'])
                    self.assertEqual(contract['requested_depth'],start['scenario']['opponent_depth'])
                    if contract['accepted_as']=='completed_fixed_depth':
                        self.assertTrue(any(p.get('depth',0)>=contract['requested_depth'] and 'eval' in p
                                            and p.get('bestline',[None])[0]==t['move'] for p in ref['lines']))
                    else:
                        self.assertEqual(contract['accepted_as'],'independently_verified_immediate_win')
                        check=FastBoard()
                        for m in b.moves:check.play_stone(m)
                        side=check.now_playing;check.play_stone(xy(t['move']))
                        self.assertTrue(check.is_ended());self.assertEqual(check.winner,side)
                else:
                    tr=t['trace'];self.assertFalse(tr['active_skills'])
                    self.assertTrue(set(tr['baseline_candidates'])<=set(tr['proposed_moves']))
                    if start['arm'] in ['none','whole']:self.assertFalse(tr['memory_added_candidates'])
                    if start['arm']=='none':self.assertFalse(tr['memory_hits'])
                    for f in tr['simulation_table'].values():
                        if f.get('extended_continuation'):self.assertLessEqual(f['extended_continuation']['extra_nodes_used'],112)
                b.play_stone(xy(t['move']))
            if (folder/'game.json').exists():
                game=json.loads((folder/'game.json').read_text())
                self.assertTrue(b.is_ended());self.assertEqual(b.winner,game['winner'])


if __name__=='__main__':unittest.main()
