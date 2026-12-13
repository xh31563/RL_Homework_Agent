"""Semantic checks for the opt-in evidence/conflict policy."""
import unittest
from benchmarks.tool_planning.evidence_revision import sentence_only, EMPHASIS, NO_SCORE_EMPHASIS
from src.tools.conflict_server import validate_counterline, support_decision

class EvidenceRevisionTests(unittest.TestCase):
    def test_sentence_control_keeps_score_table_and_every_other_byte(self):
        original = 'header\n{"score_delta": 123}\n' + EMPHASIS + "tail"
        changed = sentence_only(original)
        self.assertEqual(changed, 'header\n{"score_delta": 123}\n' + NO_SCORE_EMPHASIS + "tail")
        self.assertIn('"score_delta": 123', changed)

    def test_illegal_or_unanchored_counterlines_are_not_proofs(self):
        self.assertFalse(validate_counterline(["H8"], "H9", ["I8", "I9"])["legal"])
        self.assertFalse(validate_counterline(["H8"], "H9", ["H9", "H8"])["legal"])
        self.assertFalse(validate_counterline(["H8"], "H9", ["H9", "A1"])["legal"])
        self.assertTrue(validate_counterline(["H8"], "H9", ["H9", "I9"])["legal"])

    def test_cooperative_line_does_not_support_override(self):
        legal = {"legal": True}
        self.assertFalse(support_decision(legal, 100, 200, 999))
        self.assertFalse(support_decision(legal, 100, 90, 100))
        self.assertFalse(support_decision({"legal": False}, 100, 200, 100))
        self.assertTrue(support_decision(legal, 100, 200, 120))
        self.assertFalse(support_decision(legal, 100, 200, None))

if __name__ == "__main__":
    unittest.main()
