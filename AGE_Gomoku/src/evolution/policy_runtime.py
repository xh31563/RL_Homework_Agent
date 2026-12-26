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
def policy_runtime(mock, *, enable_a_enhancements=False, allow_custom_provider=None):
    """Use the historical chess request settings and a separate one-shot proposal transport."""
    from benchmarks.puzzles.run_v4_live import API_SETTINGS, transport
    from src.config import parse_bool_flag, validate_base_url

    custom_allowed = (
        parse_bool_flag(os.environ.get("GOMOKU_ALLOW_CUSTOM_PROVIDER"), default=False)
        if allow_custom_provider is None
        else bool(allow_custom_provider)
    )
    active_provider = PROVIDER
    active_model = PROFILE_ENV["GOMOKU_MODEL"]
    active_reflect_model = PROFILE_ENV["GOMOKU_REFLECT_MODEL"]

    if not mock:
        raw_base = os.environ.get("GOMOKU_BASE_URL", "").rstrip("/")
        api_key = os.environ.get("GOMOKU_API_KEY", "").strip()
        if custom_allowed:
            if not raw_base or not api_key:
                raise ValueError("Custom policy run requires GOMOKU_BASE_URL and GOMOKU_API_KEY.")
            active_provider = validate_base_url(raw_base)
            active_model = os.environ.get("GOMOKU_MODEL", "").strip() or active_model
            active_reflect_model = os.environ.get("GOMOKU_REFLECT_MODEL", "").strip() or active_model
        elif raw_base != PROVIDER or not api_key:
            raise ValueError("The formal policy run requires the locked DeepSeek base URL and a local API key.")

    environment = {
        **PROFILE_ENV,
        "GOMOKU_MODEL": active_model,
        "GOMOKU_REFLECT_MODEL": active_reflect_model,
        **dict.fromkeys(A_ENHANCEMENT_FLAGS, "1" if enable_a_enhancements else "0"),
    }
    prior = {key: os.environ.get(key) for key in environment}
    old_open = llm_client.urlopen
    profile = {
        "provider": active_provider,
        "locked_official_provider": (active_provider == PROVIDER and active_model == PROFILE_ENV["GOMOKU_MODEL"]),
        "settings": API_SETTINGS,
        "environment": environment,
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
                    **API_SETTINGS, "model": active_reflect_model,
                    "temperature": 0.2, "stream": False,
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                }
                request = Request(active_provider + "/chat/completions", method="POST",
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
