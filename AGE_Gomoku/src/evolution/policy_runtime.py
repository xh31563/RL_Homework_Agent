"""Frozen local request profile for the decision-policy experiment."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import ssl
from urllib.error import HTTPError
from urllib.request import HTTPSHandler, HTTPRedirectHandler, ProxyHandler, Request, build_opener

from src.core import llm_client

__author__ = "Member D (Arena, RSI Evolution & Visualization)"

PROVIDER = "https://api.deepseek.com"
A_ENHANCEMENT_FLAGS = (
    "GOMOKU_A_CONTEXT_REPLAY", "GOMOKU_A_EVIDENCE_BOUND",
    "GOMOKU_A_PERCEPTION", "GOMOKU_A_LOOKAHEAD", "GOMOKU_A_ADAPTIVE",
)
PROFILE_ENV = {
    "GOMOKU_MODEL": "deepseek-flash",
    "GOMOKU_REFLECT_MODEL": "deepseek-flash",
    "GOMOKU_JSON_SCHEMA": "0",
    "GOMOKU_MAX_CONCURRENCY": "1",
    **dict.fromkeys(A_ENHANCEMENT_FLAGS, "0"),
}


class _RejectRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise HTTPError(req.full_url, code, "Unexpected completion redirect", headers, fp)


@contextmanager
def policy_runtime(mock, *, enable_a_enhancements=False):
    """Use the historical chess request settings and a separate one-shot proposal transport."""
    from benchmarks.puzzles.run_v4_live import API_SETTINGS, transport

    if not mock:
        if os.environ.get("GOMOKU_BASE_URL", "").rstrip("/") != PROVIDER or not os.environ.get("GOMOKU_API_KEY", "").strip():
            raise ValueError("The formal policy run requires the locked DeepSeek base URL and a local API key.")
    environment = {**PROFILE_ENV, **dict.fromkeys(A_ENHANCEMENT_FLAGS, "1" if enable_a_enhancements else "0")}
    prior = {key: os.environ.get(key) for key in environment}
    old_open = llm_client.urlopen
    profile = {
        "provider": PROVIDER, "settings": API_SETTINGS, "environment": environment,
        "chess": {"temperature": 0.0, "client_attempts": 3, "timeout_seconds": 90,
                  "transport_stream_fallback": True},
        "proposal_and_repair": {"temperature": 0.2, "wire_attempts_per_call": 1,
                                "timeout_seconds": 90, "stream": False},
    }
    try:
        os.environ.update(environment)
        request_raw = None
        if not mock:
            bundle = Path("/etc/ssl/cert.pem")
            context = ssl.create_default_context(cafile=str(bundle) if bundle.is_file() else None)
            opener = build_opener(ProxyHandler({}), HTTPSHandler(context=context), _RejectRedirect())
            llm_client.urlopen = transport(opener.open)

            def request_raw(system, prompt):
                payload = {
                    **API_SETTINGS, "model": PROFILE_ENV["GOMOKU_REFLECT_MODEL"],
                    "temperature": 0.2, "stream": False,
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                }
                request = Request(PROVIDER + "/chat/completions", method="POST",
                                  data=json.dumps(payload, ensure_ascii=False).encode(),
                                  headers={"Authorization": "Bearer " + os.environ["GOMOKU_API_KEY"].strip(),
                                           "Content-Type": "application/json"})
                with opener.open(request, timeout=90) as response:
                    body = json.load(response)
                raw = body["choices"][0]["message"]["content"]
                if not isinstance(raw, str):
                    raise ValueError("Expected a text proposal in the completion response.")
                return raw, body.get("usage") or {}

        yield profile, request_raw
    finally:
        llm_client.urlopen = old_open
        for key, value in prior.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
