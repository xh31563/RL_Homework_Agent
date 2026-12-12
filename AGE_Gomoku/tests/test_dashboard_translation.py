"""Check faithful caching, action preservation and translated highlighting."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from benchmarks.memory import dashboard_translation as t


class TestDashboardTranslation(unittest.TestCase):
    def test_json_translates_only_public_explanations(self):
        original={'candidates':['F9','D6'],'analysis':'F9 creates a fork.','final_move':'D6','rationale':'D6 is safer.'}
        real=t.translate
        def translate(value):
            if value=='F9 creates a fork.':return 'F9形成双重威胁。'
            if value=='D6 is safer.':return 'D6更安全。'
            return real(value)
        with patch.object(t,'translate',side_effect=translate):
            result=json.loads(real(json.dumps(original)))
        self.assertEqual(result['candidates'],original['candidates'])
        self.assertEqual(result['final_move'],'D6')
        self.assertEqual(result['analysis'],'F9形成双重威胁。')

    def test_translated_diff_is_escaped_and_reversible(self):
        with patch.object(t,'translate',side_effect=['F9活三 <script>','D6冲四 <script>']):
            result=t.translate_pair('left','right')
        self.assertIn('class="removed"',result['left'])
        self.assertIn('class="added"',result['right'])
        self.assertNotIn('<script>',result['left'])
        self.assertIn('&lt;script&gt;',result['left'])

    def test_coordinate_and_signed_number_check(self):
        self.assertEqual(t.protected_tokens('F9 score_delta=-127, D6=+2.5'),t.protected_tokens('D6评分为+2.5，F9评分变化=-127'))
        self.assertNotEqual(t.protected_tokens('F9 -127'),t.protected_tokens('F8 127'))

    def test_chinese_highlights_whole_board_coordinates(self):
        with patch.object(t,'translate',side_effect=['F9形成活三','F8形成活三']):
            result=t.translate_pair('left','right')
        self.assertIn('<mark class="removed">F9</mark>',result['left'])
        self.assertIn('<mark class="added">F8</mark>',result['right'])

    def test_masking_restores_coordinates_numbers_and_duplicate_occurrences(self):
        text='F9 blocks F9; score_delta=-127 and D6 scores +2.5.'
        masked,mapping=t.mask_tokens(text)
        self.assertEqual(len(mapping),5)
        self.assertNotIn('F9',masked)
        for token,value in mapping.items():masked=masked.replace(token,value)
        self.assertEqual(masked,text)

    def test_cache_reuse_needs_no_model_call(self):
        import hashlib
        source='F9 creates an open three.'
        key=hashlib.sha256((t.MODEL+t.SYSTEM+source).encode()).hexdigest()
        with tempfile.TemporaryDirectory() as folder:
            Path(folder,key+'.json').write_text(json.dumps({'translation':'F9形成活三。'}))
            with patch.object(t,'CACHE',Path(folder)),patch.object(t,'urlopen',side_effect=AssertionError('network called')):
                self.assertEqual(t.translate(source),'F9形成活三。')


if __name__=='__main__':unittest.main()
