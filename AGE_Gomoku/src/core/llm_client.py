"""OpenAI-compatible JSON LLM client using Python 3.9 standard library only.

Supports prefix-cache-friendly system/user prompts, structured JSON schema output
with automatic fence/brace extraction fallback, exponential backoff retry on
HTTP 429/5xx/timeouts, thread-safe token usage tracking, and deterministic
offline `mock_mode=True` for zero-cost testing.
"""
from __future__ import annotations

import json
import os
import re
import socket
import threading
import time
import sys
from http.client import IncompleteRead, RemoteDisconnected
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

__author__ = "Member A (Core Engine & Tools)"

_RETRYABLE_HTTP_CODES = {429, 500, 502, 503, 504}
_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)
_MOVE_LABEL_RE = re.compile(r"\b([A-O](?:1[0-5]|[1-9]))\b")


class LLMRequestError(RuntimeError):
    """Provider or transport failure while requesting a model decision."""


class LLMResponseError(ValueError):
    """Provider response could not be used as a model decision."""


def extract_json_object(text: str) -> Dict[str, Any]:
    """Parse a JSON object from raw model text with markdown/brace fallbacks.

    从模型原始回复中稳健提取 JSON 对象：依次尝试直接解析、去除 ```json 代码块、
    以及平衡花括号扫描提取最外层 JSON 对象。
    """
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Empty LLM response; expected a JSON object.")

    stripped = text.strip()
    # 1. Direct JSON parse
    try:
        obj = json.loads(stripped)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass

    # 2. Strip markdown code fences (```json ... ``` or ``` ... ```)
    for match in _FENCE_RE.finditer(stripped):
        candidate = match.group(1).strip()
        try:
            obj = json.loads(candidate)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue

    # 3. Balanced brace scan for the first valid top-level JSON object
    n = len(stripped)
    start = stripped.find("{")
    while start != -1 and start < n:
        depth = 0
        in_str = False
        escape = False
        for idx in range(start, n):
            ch = stripped[idx]
            if in_str:
                if escape:
                    escape = False
                elif ch == "\\":
                    escape = True
                elif ch == '"':
                    in_str = False
            else:
                if ch == '"':
                    in_str = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        snippet = stripped[start : idx + 1]
                        try:
                            obj = json.loads(snippet)
                            if isinstance(obj, dict):
                                return obj
                        except json.JSONDecodeError:
                            break
                        break
        start = stripped.find("{", start + 1)

    raise ValueError(f"Failed to extract JSON object from model output: {stripped[:200]!r}")


def _env_bool(name: str, default: bool = True) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off", ""}


def _estimate_tokens(text: str) -> int:
    """Rough deterministic token count estimator for mock mode or missing usage."""
    if not text:
        return 0
    return max(1, len(text) // 4)


def _synthesize_mock_json(
    schema: Optional[Dict[str, Any]],
    user_prompt: str,
) -> Dict[str, Any]:
    """Generate a deterministic, schema-compliant mock JSON payload offline.

    在 mock_mode=True 且未提供显式 mock_response 时，根据 schema 和 prompt
    确定性地构造合法 JSON，确保离线测试零网络开销且行为可复现。
    """
    prompt_moves = _MOVE_LABEL_RE.findall(user_prompt)
    fallback_move = prompt_moves[0] if prompt_moves else "H8"

    if not schema or not isinstance(schema, dict):
        return {
            "final_move": fallback_move,
            "move": fallback_move,
            "candidates": prompt_moves[:3] if prompt_moves else [fallback_move],
            "rationale": "Mock deterministic selection.",
            "analysis": "Mock deterministic candidate analysis.",
        }

    props = schema.get("properties", {})
    result: Dict[str, Any] = {}
    for key, spec in props.items():
        if not isinstance(spec, dict):
            continue
        ptype = spec.get("type")
        enum_vals = spec.get("enum")

        if enum_vals and isinstance(enum_vals, list):
            result[key] = enum_vals[0]
        elif ptype == "array":
            item_spec = spec.get("items", {})
            item_enum = item_spec.get("enum") if isinstance(item_spec, dict) else None
            min_items = int(spec.get("minItems", 1))
            max_items = int(spec.get("maxItems", 3))
            count = max(min_items, min(3, max_items))
            if item_enum and isinstance(item_enum, list):
                result[key] = list(item_enum[:count])
            elif key in {"candidates", "moves", "proposed_moves"}:
                unique_moves: List[str] = []
                for mv in prompt_moves:
                    if mv not in unique_moves:
                        unique_moves.append(mv)
                    if len(unique_moves) >= count:
                        break
                result[key] = unique_moves or [fallback_move]
            else:
                result[key] = []
        elif ptype == "string":
            if key in {"final_move", "move", "recommended_move"}:
                result[key] = fallback_move
            elif key in {"rationale", "analysis", "reasoning"}:
                result[key] = f"Deterministic mock analysis selecting {fallback_move}."
            elif key in {"lesson_rule", "failure_reason", "summary"}:
                result[key] = "Check four-direction threats and open-three blocks before attacking."
            else:
                result[key] = "mock"
        elif ptype == "integer":
            result[key] = 0
        elif ptype == "number":
            result[key] = 0.0
        elif ptype == "boolean":
            result[key] = True
        elif ptype == "object":
            result[key] = {}
        else:
            result[key] = fallback_move if "move" in key else "mock"

    return result


class LLMClient:
    """Thread-safe OpenAI-compatible JSON chat client with mock mode & retries.

    兼容 `/chat/completions` 接口的线程安全 LLM 客户端：
    - 读取 GOMOKU_BASE_URL / GOMOKU_API_KEY / GOMOKU_MODEL / GOMOKU_REFLECT_MODEL / GOMOKU_JSON_SCHEMA
    - System 前置以最大化 Prompt Prefix Cache 命中率
    - 支持 429/5xx/超时指数退避重试与 JSON 自动修复提取
    - GOMOKU_MAX_CONCURRENCY（默认5）限制单客户端同时进行的HTTP请求
    - 支持 mock_mode=True 离线零成本测试
    """

    def __init__(
        self,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        reflect_model: Optional[str] = None,
        use_json_schema: Optional[bool] = None,
        max_retries: int = 3,
        timeout: int = 90,
        mock_mode: bool = False,
        retry_backoff_base: float = 1.0,
        mock_handler: Optional[
            Callable[[str, str, Optional[Dict[str, Any]], bool], Dict[str, Any]]
        ] = None,
        max_concurrency: Optional[int] = None,
        disable_thinking: Optional[bool] = None,
        max_tokens: Optional[int] = None,
        use_json_object_fallback: bool = False,
        request_semaphore: Optional[threading.BoundedSemaphore] = None,
    ) -> None:
        raw_base = base_url if base_url is not None else os.environ.get("GOMOKU_BASE_URL", "")
        self.base_url: str = raw_base.strip().rstrip("/")
        self.api_key: str = (
            api_key if api_key is not None else os.environ.get("GOMOKU_API_KEY", "")
        ).strip()
        self.model: str = (
            model if model is not None else os.environ.get("GOMOKU_MODEL", "")
        ).strip()
        env_reflect = os.environ.get("GOMOKU_REFLECT_MODEL", "").strip()
        self.reflect_model: str = (
            reflect_model.strip()
            if reflect_model is not None and reflect_model.strip()
            else (env_reflect or self.model)
        )
        self.use_json_schema: bool = (
            bool(use_json_schema)
            if use_json_schema is not None
            else _env_bool("GOMOKU_JSON_SCHEMA", default=True)
        )
        self.max_retries: int = max(1, int(max_retries))
        self.timeout: int = max(1, int(timeout))
        self.mock_mode: bool = bool(mock_mode)
        self.retry_backoff_base: float = max(0.0, float(retry_backoff_base))
        self.mock_handler = mock_handler

        # A final acceptance: bound in-flight HTTP attempts per shared client.
        # The permit covers opening, reading and closing the response, not backoff.
        raw_limit = (max_concurrency if max_concurrency is not None
                     else os.environ.get("GOMOKU_MAX_CONCURRENCY", "5"))
        try:
            self.max_concurrency = int(raw_limit)
        except (TypeError, ValueError) as exc:
            raise ValueError("GOMOKU_MAX_CONCURRENCY must be a positive integer") from exc
        if self.max_concurrency < 1:
            raise ValueError("GOMOKU_MAX_CONCURRENCY must be a positive integer")
        self.disable_thinking: Optional[bool] = (
            bool(disable_thinking) if disable_thinking is not None else None
        )
        self.max_tokens: Optional[int] = (
            max(64, int(max_tokens)) if max_tokens is not None else None
        )
        self.use_json_object_fallback: bool = bool(use_json_object_fallback)
        self._request_slots = (
            request_semaphore
            if request_semaphore is not None
            else threading.BoundedSemaphore(self.max_concurrency)
        )
        self._lock = threading.Lock()
        self._stats: Dict[str, Any] = {
            "calls": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "retries": 0,
            "errors": 0,
            "by_model": {},
        }

    def _record_usage(
        self,
        model_name: str,
        prompt_tokens: int,
        completion_tokens: int,
        retries: int = 0,
    ) -> Dict[str, int]:
        total = prompt_tokens + completion_tokens
        with self._lock:
            self._stats["calls"] += 1
            self._stats["prompt_tokens"] += prompt_tokens
            self._stats["completion_tokens"] += completion_tokens
            self._stats["total_tokens"] += total
            self._stats["retries"] += retries
            bucket = self._stats["by_model"].setdefault(
                model_name,
                {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            )
            bucket["calls"] += 1
            bucket["prompt_tokens"] += prompt_tokens
            bucket["completion_tokens"] += completion_tokens
            bucket["total_tokens"] += total
        return {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total,
        }

    def _record_error(self) -> None:
        with self._lock:
            self._stats["errors"] += 1

    def get_usage_stats(self) -> Dict[str, Any]:
        """Return a thread-safe snapshot of cumulative LLM usage statistics."""
        with self._lock:
            return {
                "calls": self._stats["calls"],
                "prompt_tokens": self._stats["prompt_tokens"],
                "completion_tokens": self._stats["completion_tokens"],
                "total_tokens": self._stats["total_tokens"],
                "retries": self._stats["retries"],
                "errors": self._stats["errors"],
                "by_model": {k: dict(v) for k, v in self._stats["by_model"].items()},
            }

    def reset_usage_stats(self) -> None:
        """Reset all tracked usage counters to zero."""
        with self._lock:
            self._stats = {
                "calls": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "retries": 0,
                "errors": 0,
                "by_model": {},
            }

    def _active_model(self, use_reflect_model: bool) -> str:
        if use_reflect_model and self.reflect_model:
            return self.reflect_model
        return self.model or ("mock-reflect" if use_reflect_model else "mock-model")

    def chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: Optional[dict] = None,
        use_reflect_model: bool = False,
        temperature: float = 0.0,
        mock_response: Optional[dict] = None,
    ) -> Tuple[Dict[str, Any], Dict[str, int]]:
        """Send a JSON-oriented chat request and return `(parsed_dict, usage_dict)`.

        发送静态 system_prompt + 动态 user_prompt 请求，解析并返回 `(JSON字典, token用量)`。
        """
        active_model = self._active_model(use_reflect_model)

        # Offline mock path: zero network calls
        if self.mock_mode or mock_response is not None:
            if mock_response is not None:
                parsed = dict(mock_response)
            elif self.mock_handler is not None:
                parsed = dict(
                    self.mock_handler(system_prompt, user_prompt, schema, use_reflect_model)
                )
            else:
                parsed = _synthesize_mock_json(schema, user_prompt)
            p_tok = _estimate_tokens(system_prompt) + _estimate_tokens(user_prompt)
            c_tok = _estimate_tokens(json.dumps(parsed, ensure_ascii=False))
            usage = self._record_usage(active_model, p_tok, c_tok, retries=0)
            usage["token_usage_estimated"] = True
            return parsed, usage

        if not self.base_url or not active_model:
            raise ValueError(
                "GOMOKU_BASE_URL and GOMOKU_MODEL must be set when mock_mode=False."
            )

        # Prefix-cache-friendly message ordering: static system message first
        messages: List[Dict[str, str]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        endpoint = self.base_url + "/chat/completions"
        use_schema_this_call = bool(schema is not None and self.use_json_schema)
        use_thinking_this_call = bool(self.disable_thinking)
        use_json_obj_this_call = bool(
            not use_schema_this_call and self.use_json_object_fallback
        )
        retries_used = 0
        last_error: Optional[Exception] = None

        for attempt in range(self.max_retries):
            payload: Dict[str, Any] = {
                "model": active_model,
                "messages": messages,
                "temperature": temperature,
            }
            if self.max_tokens is not None:
                payload["max_tokens"] = self.max_tokens
            if use_thinking_this_call:
                payload["thinking"] = {"type": "disabled"}
            if use_schema_this_call and schema is not None:
                payload["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "gomoku_response",
                        "schema": schema,
                    },
                }
            elif use_json_obj_this_call:
                payload["response_format"] = {"type": "json_object"}

            req = Request(
                endpoint,
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers=headers,
                method="POST",
            )

            try:
                with self._request_slots:
                    with urlopen(req, timeout=self.timeout) as resp:
                        raw_body = resp.read().decode("utf-8")
                body = json.loads(raw_body)
                content = body["choices"][0]["message"]["content"]
                if not isinstance(content, str):
                    raise ValueError("Expected message content to be a string")
                raw_usage = body.get("usage") or {}
                p_tok = int(
                    raw_usage.get(
                        "prompt_tokens",
                        _estimate_tokens(system_prompt) + _estimate_tokens(user_prompt),
                    )
                )
                c_tok = int(
                    raw_usage.get("completion_tokens", _estimate_tokens(str(content)))
                )
            except HTTPError as exc:
                last_error = exc
                # Some compatible backends reject json_schema / thinking / json_object with HTTP 400 -> strip & retry
                if exc.code == 400 and use_schema_this_call:
                    use_schema_this_call = False
                    retries_used += 1
                    continue
                if exc.code == 400 and use_thinking_this_call:
                    use_thinking_this_call = False
                    retries_used += 1
                    continue
                if exc.code == 400 and use_json_obj_this_call:
                    use_json_obj_this_call = False
                    retries_used += 1
                    continue
                if exc.code in _RETRYABLE_HTTP_CODES and attempt + 1 < self.max_retries:
                    retries_used += 1
                    delay = self.retry_backoff_base * (2 ** attempt)
                    if delay > 0:
                        time.sleep(delay)
                    continue
                self._record_error()
                raise LLMRequestError(f"LLM API returned HTTP {exc.code}") from exc
            except (
                URLError, TimeoutError, socket.timeout, OSError,
                IncompleteRead, RemoteDisconnected,
            ) as exc:
                # A-01: HTTP response truncation is a retryable transport error.
                # Never parse a partial response or log request credentials.
                last_error = exc
                if attempt + 1 < self.max_retries:
                    retries_used += 1
                    delay = self.retry_backoff_base * (2 ** attempt)
                    print(
                        f"[LLM Retry] {type(exc).__name__}: "
                        f"attempt {attempt + 1}/{self.max_retries}, "
                        f"retrying in {delay:.1f}s",
                        file=sys.stderr,
                        flush=True,
                    )
                    if delay > 0:
                        time.sleep(delay)
                    continue
                self._record_error()
                raise LLMRequestError(
                    f"LLM API network or timeout failure after "
                    f"{attempt + 1} attempts ({type(exc).__name__})"
                ) from exc
            except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
                self._record_error()
                raise LLMResponseError("Invalid chat-completions response envelope") from exc

            try:
                parsed = extract_json_object(content)
                usage = self._record_usage(active_model, p_tok, c_tok, retries=retries_used)
                usage["token_usage_estimated"] = (
                    "prompt_tokens" not in raw_usage or "completion_tokens" not in raw_usage
                )
                return parsed, usage
            except ValueError as exc:
                last_error = exc
                if attempt + 1 < self.max_retries:
                    retries_used += 1
                    messages.append({"role": "assistant", "content": str(content)})
                    messages.append(
                        {
                            "role": "user",
                            "content": "Output strictly a single valid JSON object matching the required fields, with no extra prose.",
                        }
                    )
                    continue
                self._record_error()
                raise LLMResponseError(
                    f"Model failed to return valid JSON after {self.max_retries} attempts"
                ) from exc

        self._record_error()
        raise LLMRequestError("LLM request failed after retries") from last_error
