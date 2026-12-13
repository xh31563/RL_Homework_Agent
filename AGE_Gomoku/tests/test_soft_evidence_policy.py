import unittest
from unittest.mock import patch
from src.tools.evidence_policy import conflict_arguments, followup_prompt, review_schema
from src.tools.soft_conflict_server import compare

class SoftEvidencePolicyTests(unittest.TestCase):
    def test_missing_line_still_triggers_comparison(self):
        a = conflict_arguments(["H8"], ["H9", "I9"], "H9", {"final_move": "I9"})
        self.assertEqual(a["alternative"], "I9")
        self.assertEqual(a["counterline"], [])

    def test_unused_or_malformed_line_does_not_reject_recommendation(self):
        for line in (None, ["I10"], "invalid"):
            self.assertIsNone(conflict_arguments(["H8"], ["H9"], "H9",
                {"final_move": "H9", "counterline": line}))

    def test_original_choices_are_preserved_and_optional_field_not_required(self):
        old = {"type": "object", "properties": {"final_move": {"enum": ["H9", "I9"]},
               "rationale": {"type": "string"}}, "required": ["final_move", "rationale"]}
        new = review_schema(old, True)
        self.assertEqual(new["properties"]["final_move"], old["properties"]["final_move"])
        self.assertEqual(new["required"], old["required"])
        self.assertNotIn("counterline", old["properties"])

    def test_better_move_with_missing_line_is_advice_not_veto(self):
        result = {"override_supported": False, "criterion": "strict old rule",
                  "deeper_comparison": {"candidates": {
                      "H9": {"score_for_current_player": -29991},
                      "I9": {"score_for_current_player": -628}}},
                  "line_check": {"legal": False}}
        with patch("src.tools.soft_conflict_server.verify", return_value=(result, {"audit": 1})):
            response, _ = compare(None, recommended="H9", alternative="I9")
        self.assertEqual(response["comparison"], "alternative_higher")
        self.assertNotIn("override_supported", response)
        self.assertIn("SAME original allowed final choices", followup_prompt("", {}, response))

if __name__ == "__main__":
    unittest.main()
