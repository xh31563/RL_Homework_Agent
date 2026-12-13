"""Protocol boundaries for the A/MCP comparison, with zero model requests."""
import asyncio
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from benchmarks.tool_planning.compare_a_mcp import MODEL, MCPBridge, SharedTransport, attach_evidence


class TestAMCPAblation(unittest.TestCase):
    def test_extra_evidence_preserves_a_prompt_and_does_not_mutate_packet(self):
        packet = {"candidates": {"H10": {"root_score": -70}}}
        result = attach_evidence("original A prompt", packet)
        self.assertTrue(result.startswith("original A prompt\n\n"))
        self.assertIn('"root_score": -70', result)
        self.assertEqual(packet, {"candidates": {"H10": {"root_score": -70}}})
        self.assertIn("not comparable", result)
        self.assertIn("SAME allowed final choices", result)

    def test_same_mcp_arguments_reuse_real_record_not_a_silent_backend_fallback(self):
        with tempfile.TemporaryDirectory() as folder:
            bridge = MCPBridge(Path(folder), {})
            requests = []
            async def request(arguments, target):
                requests.append(arguments)
                return {"arguments": arguments, "result": {"from": "actual_mcp_record"}}
            bridge._request = request
            first, a = bridge.analyze(["H8"], ["G8"])
            second, b = bridge.analyze(["H8"], ["G8"])
            self.assertEqual(first, second)
            self.assertEqual(len(requests), 1)
            self.assertFalse(a["reused"])
            self.assertTrue(b["reused"])

    def test_mcp_failure_propagates(self):
        with tempfile.TemporaryDirectory() as folder:
            bridge = MCPBridge(Path(folder), {})
            async def request(arguments, target):
                raise RuntimeError("MCP rejected")
            bridge._request = request
            with self.assertRaisesRegex(RuntimeError, "MCP rejected"):
                bridge.analyze(["H8"], ["G8"])
            self.assertEqual(list(Path(folder).glob("*/response.json")), [])

    def test_live_transport_uses_given_a_system_and_does_not_log_auth(self):
        raw = {"model": MODEL, "usage": {"prompt_tokens": 3, "completion_tokens": 4},
               "choices": [{"message": {"content": '{"final_move":"G8"}'}, "finish_reason": "stop"}]}
        with tempfile.TemporaryDirectory() as folder:
            with patch("benchmarks.memory.online_sol.key", return_value="unit-placeholder"), \
                 patch("benchmarks.tool_planning.compare_a_mcp.urlopen",
                       return_value=io.BytesIO(json.dumps(raw).encode())):
                record = SharedTransport(Path(folder)).request("A original system", "A original user", {}, "unit")
            self.assertEqual(record["request"]["messages"][0]["content"], "A original system")
            text = (Path(folder) / "calls/unit.json").read_text()
            self.assertNotIn("unit-placeholder", text)
            self.assertNotIn("Authorization", text)
            self.assertEqual(record["reported_model"], MODEL)


if __name__ == "__main__":
    unittest.main()
