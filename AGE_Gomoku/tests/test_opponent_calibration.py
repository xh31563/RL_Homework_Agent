"""Reject unsearched defaults; depth contracts and source isolation are explicit."""
import json
import unittest
from unittest.mock import patch

from benchmarks.memory.opponent_calibration import searched_reply,CAL


class TestCalibratedOpponent(unittest.TestCase):
    def test_completed_depth_and_scored_matching_pv_accepted(self):
        ref={'best_move':'H9','lines':[{'depth':2,'eval':-11,'bestline':['H9','I9']}],'output':[]}
        with patch('benchmarks.memory.opponent_calibration.Rapfi') as cls:
            cls.return_value.analyze.return_value=ref
            result=searched_reply(['H8','G8'],2)
            args=cls.return_value.analyze.call_args.kwargs
        self.assertEqual(args['nodes'],0);self.assertEqual(args['max_depth'],2);self.assertEqual(args['start_depth'],1)
        self.assertEqual(result['search_contract']['accepted_as'],'completed_fixed_depth')

    def test_depth_zero_or_wrong_pv_is_never_accepted_as_a_valid_move(self):
        for lines in [[],[{'depth':0,'eval':3,'bestline':['A1']}],
                      [{'depth':1,'eval':3,'bestline':['H9']}]]:
            with patch('benchmarks.memory.opponent_calibration.Rapfi') as cls:
                cls.return_value.analyze.return_value={'best_move':'A1','lines':lines,'output':[]}
                with self.assertRaisesRegex(RuntimeError,'did not complete'):
                    searched_reply(['H8','G8'],1)

    def test_actual_immediate_mate_can_bypass_pv_but_is_verified(self):
        moves=['H8','A1','I8','A2','J8','B1','K8','B2']
        with patch('benchmarks.memory.opponent_calibration.Rapfi') as cls:
            cls.return_value.analyze.return_value={'best_move':'L8','lines':[],'output':[]}
            result=searched_reply(moves,3)
        self.assertEqual(result['search_contract']['accepted_as'],'independently_verified_immediate_win')

    @unittest.skipUnless((CAL/'quality_results.json').exists(),'Optional calibration output')
    def test_all_quality_calls_fully_valid(self):
        q=json.loads((CAL/'quality_results.json').read_text())
        self.assertEqual(q['calls'],90)
        for row in q['by_depth'].values():self.assertEqual(row['calls'],row['valid'])


if __name__=='__main__':unittest.main()
