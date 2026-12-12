"""Full-game online protocol and causality checks without provider calls."""
import json
import unittest
from pathlib import Path
from src.common.board_utils import FastBoard,xy

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'reports/memory_sol61_8x_20261212'


@unittest.skipUnless((OUT/'protocol.json').exists(),'Local45game experiment optional')
class TestOnlineSol(unittest.TestCase):
    def test_schedule_is_15_training_and15_paired_test_scenarios(self):
        schedule=json.loads((OUT/'schedule.json').read_text());p=json.loads((OUT/'protocol.json').read_text())
        self.assertEqual(len(schedule['train']),15);self.assertEqual(len(schedule['test']),15)
        self.assertEqual(p['test_games_total'],30)
        self.assertFalse(set(p['train_opening_ids'])&set(p['test_opening_ids']))
        self.assertEqual(p['tool_budget']['shared3ply_nodes_max']+p['tool_budget']['extra_nodes_per_candidate'],128)
        self.assertEqual(p['thinking'],'enabled');self.assertFalse(p['skill'])
        for phase,scenarios in schedule.items():
            for s in scenarios:
                b=FastBoard()
                for m in s['opening_moves']:
                    self.assertFalse(b.is_ended());b.play_stone(xy(m))
                self.assertFalse(b.is_ended())

    def test_every_available_completed_game_replays_and_uses_only_prior_memory(self):
        for path in (OUT/'games').glob('*/game.json'):
            game=json.loads(path.read_text());b=FastBoard()
            for move in game['moves']:
                self.assertFalse(b.is_ended());b.play_stone(xy(move))
            self.assertTrue(b.is_ended());self.assertEqual(b.winner,game['winner'])
            if game['arm']=='memory':
                state=json.loads((OUT/'memory_versions'/f"v{game['memory_version']:03d}.json").read_text())
                self.assertNotIn(game['game_id'],state['source_games'])
                self.assertFalse(any(g.endswith('_no_memory') for g in state['source_games']))
            for row in game['turns']:
                if row['actor']=='agent':
                    self.assertFalse(row['trace']['active_skills'])
                    self.assertTrue(set(row['trace']['baseline_candidates'])<=set(row['trace']['proposed_moves']))
                    for c in row['calls']:
                        self.assertEqual(c['reported_model'],'deepseek-v4.1-flash-mb')
                        effective=json.loads((OUT/'thinking_budget_settings.json').read_text())
                        self.assertEqual(c['thinking'],effective['thinking'])

    def test_memory_versions_preserve_parent_chain_and_sol_provenance(self):
        import hashlib
        files=sorted((OUT/'memory_versions').glob('v*.json'))
        for previous,current in zip(files,files[1:]):
            before=json.loads(previous.read_text());after=json.loads(current.read_text())
            self.assertEqual(after['version'],before['version']+1)
            self.assertEqual(after['parent_sha256'],hashlib.sha256(previous.read_bytes()).hexdigest())
            self.assertEqual(after['source_games'][:-1],before['source_games'])
            self.assertEqual(after['summaries'][-1]['summarizer_model'],'gpt-6.1-sol')

    def test_all_cached_reflections_are_real_sol_and_reference_observed_decisions(self):
        from src.core.llm_client import extract_json_object
        for path in (OUT/'games').glob('*/sol61_summary_response.json'):
            raw=json.loads(path.read_text());self.assertEqual(raw['model'],'gpt-6.1-sol')
            self.assertIn('input_tokens',raw['usage']);self.assertIn('output_tokens',raw['usage'])
            game=json.loads((path.parent/'game.json').read_text())
            decisions={t['ply']:t for t in game['turns'] if t['actor']=='agent' and not t['trace'].get('fast_path')}
            text=''.join(c.get('text','') for o in raw['output'] if o.get('type')=='message' for c in o.get('content',[]) if c.get('type')=='output_text')
            reflection=extract_json_object(text)
            self.assertTrue(reflection['game_summary'])
            for lesson in reflection['lessons']:
                self.assertIn(lesson['turn'],decisions)
                row=decisions[lesson['turn']]
                self.assertIn(lesson['first_move'],row['trace']['proposed_moves']+[row['move']])

    def test_every_saved_partial_turn_is_legal_and_replayable(self):
        for folder in (OUT/'games').glob('*'):
            if not (folder/'start.json').exists():continue
            start=json.loads((folder/'start.json').read_text());b=FastBoard()
            for move in start['scenario']['opening_moves']:b.play_stone(xy(move))
            for p in sorted((folder/'turns').glob('*.json')):
                row=json.loads(p.read_text());self.assertFalse(b.is_ended())
                self.assertEqual(row['ply'],len(b.moves)+1)
                self.assertEqual(row['side'],b.now_playing)
                self.assertTrue(b.is_legal(xy(row['move'])));b.play_stone(xy(row['move']))


if __name__=='__main__':unittest.main()
