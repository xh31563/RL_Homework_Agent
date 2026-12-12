"""Protect evidence fidelity: displayed diffs must reconstruct the saved calls."""
import hashlib
import html
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from benchmarks.memory.trace_dashboard import OUT, ROOT, render_dashboard, word_diff


def unmark(value):
    return html.unescape(re.sub(r'</?mark\b[^>]*>', '', value))


class TestTraceDashboard(unittest.TestCase):
    def test_diff_preserves_unicode_and_escapes_markup(self):
        left = 'éα🙂 F9 双三 <script>alert(1)</script>\n'
        right = 'éβ🙂 D6 冲四 <img src=x onerror=alert(1)>\n'
        diff = word_diff(left, right)
        self.assertEqual(unmark(diff['left']), left)
        self.assertEqual(unmark(diff['right']), right)
        self.assertNotIn('<script>', diff['left'])
        self.assertNotIn('<img', diff['right'])

    def test_packed_data_cannot_close_script_element(self):
        value = {'text': '</script><script>alert(1)</script>'}
        with tempfile.TemporaryDirectory() as tmp:
            render_dashboard(value, Path(tmp))
            page = (Path(tmp) / 'Memory轨迹对照看板.html').read_text()
        payload = re.search(r'<script id="dataset" type="application/json">(.*?)</script>', page, re.S)[1]
        self.assertEqual(json.loads(payload), value)
        self.assertNotIn('</script>', payload)

    @unittest.skipUnless((OUT / 'trace_data.json').exists(), 'Local trace archive is optional')
    def test_all_120_pairs_reconstruct_source_calls_and_record_hashes(self):
        data = json.loads((OUT / 'trace_data.json').read_text())
        self.assertEqual(len(data['questions']), 30)
        checked = set()
        for question in data['questions']:
            self.assertEqual(set(question['pairs']), set(data['comparisons']))
            for mode, pair in question['pairs'].items():
                with self.subTest(question=question['id'], mode=mode):
                    for side in ('left', 'right'):
                        run = pair[side]
                        path = ROOT / run['record_path']
                        if path not in checked:
                            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), run['record_sha256'])
                            checked.add(path)
                        self.assertEqual(run['correct'], run['answer'] in question['answers'])
                        for stage, call in zip(pair['stages'], run['calls']):
                            for key, field in [('analysis', 'analysis'), ('rationale', 'rationale'), ('raw', 'raw'), ('prompt', 'user_prompt')]:
                                self.assertEqual(unmark(stage[key][side]), call[field])
                    self.assertTrue(pair['analysis']['summary'])
        stats = data['aggregate']['no_skill']
        self.assertEqual((stats['left_correct'], stats['right_correct'], stats['memory_hit'], stats['hit_same_answer']), (25, 25, 20, 20))


if __name__ == '__main__':
    unittest.main()
