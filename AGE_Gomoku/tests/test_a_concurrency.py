"""Member A final acceptance: offline HTTP concurrency tests."""
import concurrent.futures
import io
import json
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from src.core.llm_client import LLMClient, LLMRequestError

__author__ = "Member A (Core Engine & Tools)"

PAYLOAD = json.dumps({"choices":[{"message":{"content":'{"move":"H8"}'}}],
                      "usage":{"prompt_tokens":10,"completion_tokens":2}}).encode()

class Response(io.BytesIO):
    def __init__(self):
        super().__init__(PAYLOAD)

class TestAConcurrency(unittest.TestCase):
    def client(self, **kwargs):
        return LLMClient(base_url="https://example.invalid/v1", api_key="test",
                         model="play", reflect_model="reflect",
                         retry_backoff_base=0, **kwargs)

    def test_default_and_env(self):
        with patch.dict("os.environ", {"GOMOKU_MAX_CONCURRENCY":"3"}):
            self.assertEqual(self.client().max_concurrency, 3)
            self.assertEqual(self.client(max_concurrency=2).max_concurrency, 2)
        with patch.dict("os.environ", {}, clear=True):
            self.assertEqual(self.client().max_concurrency, 5)

    def test_invalid_limit(self):
        for value in (0, -1, "bad"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.client(max_concurrency=value)

    def test_concurrent_requests_include_response_read(self):
        client = self.client(max_concurrency=2)
        lock = threading.Lock()
        start = threading.Barrier(8, timeout=5)
        first_pair = threading.Event()
        counts = {"active":0,"peak":0,"opened":0}
        class SlowResponse(Response):
            def read(self, *args):
                if not first_pair.wait(5):
                    raise AssertionError("two concurrent reads never reached")
                time.sleep(.015)
                return super().read(*args)
            def __exit__(self, *args):
                with lock:
                    counts["active"] -= 1
                return super().__exit__(*args)
        def open_fake(*args, **kwargs):
            with lock:
                counts["active"] += 1
                counts["opened"] += 1
                counts["peak"] = max(counts["peak"],counts["active"])
                if counts["active"] >= 2:
                    first_pair.set()
            return SlowResponse()
        def work(i):
            start.wait()
            return client.chat_json("system","user",use_reflect_model=bool(i%2))
        with patch("src.core.llm_client.urlopen",side_effect=open_fake):
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                results = list(pool.map(work,range(8)))
        self.assertEqual(counts, {"active":0,"peak":2,"opened":8})
        self.assertTrue(all(v[0]["move"]=="H8" for v in results))
        stats=client.get_usage_stats()
        self.assertEqual(stats["calls"],8)
        self.assertEqual(stats["total_tokens"],96)
        self.assertEqual(stats["by_model"]["reflect"]["calls"],4)

    def test_retry_releases_permit_before_backoff(self):
        client=self.client(max_concurrency=1)
        errors=HTTPError("https://example.invalid",429,"rate limit",{},None)
        # Test the transport slot itself during backoff; no second request needed.
        client.retry_backoff_base=1
        def sleep_fake(seconds):
            acquired=client._request_slots.acquire(blocking=False)
            self.assertTrue(acquired)
            if acquired: client._request_slots.release()
        with patch("src.core.llm_client.urlopen",side_effect=[errors,Response()]), \
             patch("src.core.llm_client.time.sleep",side_effect=sleep_fake):
            self.assertEqual(client.chat_json("s","u")[0]["move"],"H8")
        self.assertEqual(client.get_usage_stats()["retries"],1)

    def test_failure_releases_permit(self):
        client=self.client(max_concurrency=1,max_retries=1)
        with patch("src.core.llm_client.urlopen",side_effect=TimeoutError):
            with self.assertRaises(LLMRequestError):
                client.chat_json("s","u")
        self.assertTrue(client._request_slots.acquire(blocking=False))
        client._request_slots.release()
        with patch("src.core.llm_client.urlopen",return_value=Response()):
            self.assertEqual(client.chat_json("s","u")[0]["move"],"H8")

    def test_mock_never_opens_http(self):
        client=self.client(max_concurrency=1,mock_mode=True)
        with patch("src.core.llm_client.urlopen") as fake:
            client.chat_json("s","H8")
            fake.assert_not_called()
