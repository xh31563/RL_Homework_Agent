"""Independent invariants for whole-game retrieval and the two-layer adapter."""
import json
from pathlib import Path
import tempfile
import unittest

from src.common.board_utils import FastBoard,xy
from src.common.schemas import MemoryHint
from src.core.perception import build_board_context
from src.memory.episodes import (CombinedMemoryStore, WholeGameMemoryStore,
                                clean_prose, episode_score, state_features)


class TestEpisodeMemory(unittest.TestCase):
    def test_phase_alone_does_not_match(self):
        q={'phase':'opening','move_count':5,'tactics':[]}
        self.assertEqual(episode_score(q,[],{'state':q,'previous_tactics':[]}),0)

    def test_same_tactical_stage_scores_high_and_unrelated_stage_abstains(self):
        q={'phase':'attack','move_count':20,'tactics':['my_open_threes']}
        self.assertGreaterEqual(episode_score(q,[],{'state':q,'previous_tactics':[]}),.89)
        s={**q,'tactics':['opp_open_threes']}
        self.assertEqual(episode_score(q,[],{'state':s,'previous_tactics':[]}),0)

    def test_whole_memory_changes_no_coordinates_and_preserves_board(self):
        b=FastBoard()
        for m in ['H8','G7','H9','G8','H10']:b.play_stone(xy(m))
        ctx=build_board_context(b)
        features=state_features(ctx.threats,len(ctx.moves))
        self.assertTrue(features['tactics'])
        episode={'episode_id':'episode_train_01','outcome':'loss','summary':'观察复盘',
                 'milestones':[{'goal':'保留后续','failure_conditions':['对手反击']}],
                 'stages':[{'state':features,'previous_tactics':[]}]}
        before=[c[:] for c in b.board]
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'whole.json';p.write_text(json.dumps({'episodes':[episode]}))
            store=WholeGameMemoryStore(p);hint=store.retrieve_verified(ctx)
        self.assertEqual(hint.matched_case_ids,['episode_train_01'])
        self.assertEqual(hint.suggested_moves,[]);self.assertEqual(hint.plans,[])
        self.assertEqual(before,b.board);self.assertIn('观察复盘',hint.prompt_text)

    def test_zero_length_local_store_still_called_and_rejection_keeps_whole(self):
        class Local:
            last_diagnostics={}
            def __len__(self):return 0
            def retrieve_verified(self,ctx):return MemoryHint(['local_id'],suggested_moves=['F4'])
            def validate_with_simulation(self,hint,table):return MemoryHint()
        class Whole:
            last_diagnostics={}
            def retrieve_verified(self,ctx):return MemoryHint(['episode_id'],prompt_text='整局经验')
        store=CombinedMemoryStore(Local(),Whole())
        raw=store.retrieve_verified(None)
        self.assertEqual(raw.matched_case_ids,['local_id','episode_id'])
        self.assertEqual(raw.suggested_moves,['F4'])
        checked=store.validate_with_simulation(raw,{})
        self.assertEqual(checked.matched_case_ids,['episode_id'])
        self.assertEqual(checked.suggested_moves,[]);self.assertEqual(checked.prompt_text,'整局经验')

    def test_combined_cannot_add_whole_game_coordinates_to_local_hints(self):
        local=MemoryHint(['local'],prompt_text='局部',suggested_moves=['G7'],plans=[{'move':'G7'}])
        whole=MemoryHint(['episode'],prompt_text='整局')
        result=CombinedMemoryStore.merge(local,whole)
        self.assertEqual(result.suggested_moves,['G7'])
        self.assertEqual(result.plans,local.plans)
        self.assertEqual(result.prompt_text,'局部\n\n整局')

    def test_source_coordinates_removed_from_prose(self):
        self.assertNotIn('F4',clean_prose('不要照搬 F4 或 B9'))
        self.assertEqual(clean_prose('保留两条攻势'),'保留两条攻势')


if __name__=='__main__':unittest.main()
