"""Guard independent referee coordinate, color and evaluation parsing."""
import json
import unittest
from benchmarks.memory.gomocup_external import OUT, canon, evaluation_value, parse_psq
from src.common.board_utils import FastBoard, xy


class TestGomocupExternal(unittest.TestCase):
    def test_psq_coordinates_and_metadata(self):
        moves,meta=parse_psq(b'Piskvorky 15x15, 11:11, 0\n1,15,0\n15,1,250\nRAPFI.zip\nOTHER.zip\n-1\n1,Freestyle15_1\n')
        self.assertEqual(moves,['A15','O1']);self.assertEqual(meta[:2],['RAPFI.zip','OTHER.zip'])
        with self.assertRaises(ValueError):parse_psq(b'Piskvorky 20x20, 0\n')
        with self.assertRaises(ValueError):parse_psq(b'Piskvorky 15x15, 0\n1,1,0\n1,1,0\nA\nB\n')

    def test_mate_scores_preserve_sign_and_distance(self):
        self.assertEqual(evaluation_value('+M7'),29993)
        self.assertEqual(evaluation_value('-M8'),-29992)
        self.assertEqual(evaluation_value('-143'),-143)

    def test_d4_preserves_color_and_equivalence(self):
        self.assertEqual(canon(['A1','B2','C1']),canon(['O1','N2','M1']))
        self.assertNotEqual(canon(['A1','B2','C1']),canon(['B2','A1','C1']))

    @unittest.skipUnless((OUT/'questions.json').exists(),'Local external dataset is optional')
    def test_frozen_questions_are_legal_distinct_and_stratified(self):
        questions=json.loads((OUT/'questions.json').read_text())['questions']
        self.assertEqual(len(questions),30)
        self.assertEqual(len({canon(q['moves']) for q in questions}),30)
        self.assertEqual(len({q['source']['archive_member'] for q in questions}),30)
        from collections import Counter
        self.assertEqual(Counter(q['stratum'] for q in questions),{'clear_choice':10,'contested':10,'balanced':10})
        for q in questions:
            b=FastBoard()
            for move in q['moves']:
                self.assertFalse(b.is_ended());b.play_stone(xy(move))
            self.assertFalse(b.is_ended())

    @unittest.skipUnless((OUT/'summary_deep.json').exists(),'Local live experiment is optional')
    def test_every_real_decision_has_no_skill_and_shared_scores(self):
        protocol=json.loads((OUT/'protocol.json').read_text())
        from benchmarks.memory.gomocup_external import sha
        self.assertEqual(sha(OUT/'questions.json'),protocol['questions_sha256'])
        self.assertEqual(sha(OUT/'memory_frozen.json'),protocol['memory_sha256'])
        questions=json.loads((OUT/'questions.json').read_text())['questions']
        calls=0
        for q in questions:
            pid=q['puzzle_id']
            for arm in protocol['arms']:
                r=json.loads((OUT/'results'/arm/(pid+'.json')).read_text())
                self.assertIsNone(r['error'])
                self.assertFalse(r['trace']['active_skills'])
                self.assertFalse(r['trace']['skill_candidate_checks'])
                self.assertFalse(r['trace']['skill_checked_candidates'])
                self.assertEqual(len(r['calls']),2)
                self.assertTrue(all(c['reported_model']==protocol['model'] for c in r['calls']))
                calls+=len(r['calls'])
                if arm=='no_memory':self.assertFalse(r['trace']['memory_hits'])
            for dirname in ['scores','scores_deep']:
                s=json.loads((OUT/dirname/(pid+'.json')).read_text())
                for answer in s['answers'].values():
                    self.assertEqual(answer['value'],s['candidate_values'][answer['move']])
                    self.assertEqual(answer['near_optimal'],answer['regret']<=100)
                if s['same_move']:self.assertEqual(s['answers']['no_memory']['regret'],s['answers']['memory']['regret'])
        self.assertEqual(calls,120)

    @unittest.skipUnless((OUT/'judge/protocol_smoke_test.json').exists(),'Local referee is optional')
    def test_independent_referee_color_sign_smoke_result(self):
        r=json.loads((OUT/'judge/protocol_smoke_test.json').read_text())
        self.assertGreater(r['black_immediate_win']['lines'][0]['eval'],29000)
        self.assertLess(r['white_facing_two_win_points']['lines'][0]['eval'],-29000)


if __name__=='__main__':unittest.main()
