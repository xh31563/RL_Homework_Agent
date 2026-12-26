"""Unified runtime configuration, `.env.local` loader, and safe subprocess environment builder."""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
from typing import Any, Dict, Mapping, Optional
from urllib.parse import urlsplit

from src.core.llm_client import LLMClient

REQUIRED_LIVE_KEYS = ("GOMOKU_BASE_URL", "GOMOKU_MODEL", "GOMOKU_API_KEY")

A_ENHANCEMENT_ENV_KEYS = (
    "GOMOKU_A_CONTEXT_REPLAY",
    "GOMOKU_A_EVIDENCE_BOUND",
    "GOMOKU_A_PERCEPTION",
    "GOMOKU_A_LOOKAHEAD",
    "GOMOKU_A_ADAPTIVE",
)

ALLOWED_ENV_KEYS = frozenset({
    *REQUIRED_LIVE_KEYS,
    "GOMOKU_REFLECT_MODEL",
    "GOMOKU_JSON_SCHEMA",
    "GOMOKU_DISABLE_THINKING",
    "GOMOKU_MAX_TOKENS",
    "GOMOKU_TIMEOUT",
    "GOMOKU_MAX_RETRIES",
    "GOMOKU_MAX_CONCURRENCY",
    "GOMOKU_ALLOW_CUSTOM_PROVIDER",
    "GOMOKU_A_ALL",
    *A_ENHANCEMENT_ENV_KEYS,
    "GOMOKU_SKILL_DIR",
    "GOMOKU_MEMORY_MODE",
    "GOMOKU_TOOL_BACKEND",
    "GOMOKU_RAPFI_BINARY",
    "GOMOKU_RAPFI_CONFIG",
    "GOMOKU_TOOL_NODES",
    "GOMOKU_TOOL_DEPTH",
    "GOMOKU_TOOL_TIMEOUT",
    "GOMOKU_LOCAL_NODES",
    "GOMOKU_LOCAL_PLIES",
})

_SENSITIVE_NAME_FRAGMENTS = (
    "KEY",
    "TOKEN",
    "SECRET",
    "PASSWORD",
    "AUTH",
    "CREDENTIAL",
    "COOKIE",
)


class ConfigError(ValueError):
    """Raised when `.env.local` or runtime configuration is invalid."""


def parse_bool_flag(raw: Any, *, default: bool = False) -> bool:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    text = str(raw).strip().lower()
    if not text:
        return default
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    return default


def _strip_optional_quotes(value: str) -> str:
    val = value.strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in {"'", '"'}:
        return val[1:-1]
    return val


def load_dotenv_local(
    env_file: Optional[Path],
    *,
    override: bool = False,
    strict_keys: bool = True,
) -> Dict[str, str]:
    """Parse `AGE_Gomoku/.env.local` safely and inject non-conflicting keys into `os.environ`."""
    if env_file is None or not Path(env_file).is_file():
        return {}
    path = Path(env_file)
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeError) as exc:
        raise ConfigError("Could not read the UTF-8 .env.local file.") from exc

    parsed: Dict[str, str] = {}
    for number, raw_line in enumerate(lines, 1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        name, separator, value = line.partition("=")
        key = name.strip()
        if not separator or not key or (strict_keys and key not in ALLOWED_ENV_KEYS):
            raise ConfigError(f"Unrecognized setting on .env.local line {number}.")
        clean_val = _strip_optional_quotes(value)
        parsed[key] = clean_val
        if override or key not in os.environ:
            os.environ[key] = clean_val
    return parsed


def validate_base_url(base_url: str) -> str:
    """Validate that `GOMOKU_BASE_URL` is an HTTP(S) base endpoint without `/chat/completions`."""
    cleaned = base_url.strip()
    try:
        url = urlsplit(cleaned)
        valid = (
            url.scheme in ("http", "https")
            and bool(url.hostname)
            and not url.username
            and not url.password
        )
    except ValueError:
        valid = False
    if not valid or url.query or url.fragment or url.path.rstrip("/").endswith("/chat/completions"):
        raise ConfigError("GOMOKU_BASE_URL must be a base HTTP(S) URL, without /chat/completions.")
    return cleaned.rstrip("/")


def is_sensitive_env_name(name: str) -> bool:
    upper = name.upper()
    return any(fragment in upper for fragment in _SENSITIVE_NAME_FRAGMENTS)


def build_subprocess_env(
    extra: Optional[Mapping[str, str]] = None,
    *,
    base_env: Optional[Mapping[str, str]] = None,
) -> Dict[str, str]:
    """Build a child-process environment preserving runtime flags (`PYTHONDONTWRITEBYTECODE`, `PATH`, etc.)
    while stripping all API keys, tokens, and authentication secrets.
    """
    source = os.environ if base_env is None else base_env
    result: Dict[str, str] = {
        k: str(v)
        for k, v in source.items()
        if not is_sensitive_env_name(k)
    }
    if extra:
        for k, v in extra.items():
            if is_sensitive_env_name(k):
                continue
            if k == "PYTHONPATH" and result.get("PYTHONPATH"):
                existing_parts = result["PYTHONPATH"].split(os.pathsep)
                new_parts = [p for p in str(v).split(os.pathsep) if p]
                merged = list(dict.fromkeys([*new_parts, *existing_parts]))
                result["PYTHONPATH"] = os.pathsep.join(merged)
            else:
                result[k] = str(v)
    return result


@dataclass(frozen=True)
class RuntimeConfig:
    """Immutable snapshot of runtime connection, concurrency, TAAR, and tool parameters."""

    base_url: str = ""
    api_key: str = ""
    model: str = ""
    reflect_model: str = ""
    use_json_schema: bool = False
    disable_thinking: bool = True
    max_tokens: int = 1600
    timeout: int = 90
    max_retries: int = 3
    max_concurrency: int = 5
    mock_mode: bool = False
    allow_custom_provider: bool = False
    a_context_replay: bool = False
    a_evidence_bound: bool = False
    a_perception: bool = False
    a_lookahead: bool = False
    a_adaptive: bool = False
    rapfi_binary: Optional[str] = None
    rapfi_config: Optional[str] = None
    tool_backend: str = "none"
    tool_nodes: int = 10000
    tool_depth: int = 4
    tool_timeout: int = 15
    local_nodes: int = 112
    local_plies: int = 12

    @classmethod
    def from_env(
        cls,
        env_file: Optional[Path] = None,
        *,
        mock_mode: bool = False,
        require_live_credentials: bool = False,
        default_json_schema: bool = False,
        overrides: Optional[Mapping[str, Any]] = None,
    ) -> "RuntimeConfig":
        if env_file is not None and not mock_mode:
            load_dotenv_local(env_file, override=False)

        ov = dict(overrides or {})
        env = os.environ

        base_url = str(ov.get("base_url", env.get("GOMOKU_BASE_URL", ""))).strip()
        api_key = str(ov.get("api_key", env.get("GOMOKU_API_KEY", ""))).strip()
        model = str(ov.get("model", env.get("GOMOKU_MODEL", ""))).strip()
        reflect_raw = str(ov.get("reflect_model", env.get("GOMOKU_REFLECT_MODEL", ""))).strip()
        reflect_model = reflect_raw or model

        if require_live_credentials and not mock_mode:
            missing = []
            if not base_url:
                missing.append("GOMOKU_BASE_URL")
            if not model:
                missing.append("GOMOKU_MODEL")
            if not api_key:
                missing.append("GOMOKU_API_KEY")
            if missing:
                raise ConfigError(
                    f"Missing API configuration: {', '.join(missing)}. "
                    "Set the environment variables or fill in .env.local beside run.py. Use --mock for offline runs."
                )
            base_url = validate_base_url(base_url)
        elif base_url:
            base_url = base_url.rstrip("/")

        def _int_opt(key: str, env_key: str, default_val: int, minimum: int = 0) -> int:
            raw = ov.get(key, env.get(env_key, default_val))
            try:
                parsed = int(raw)
            except (TypeError, ValueError) as exc:
                raise ConfigError(f"{env_key} must be an integer, got {raw!r}.") from exc
            if parsed < minimum:
                raise ConfigError(f"{env_key} must be >= {minimum}, got {parsed}.")
            return parsed

        a_all = parse_bool_flag(ov.get("a_all", env.get("GOMOKU_A_ALL")), default=False)

        def _a_flag(field_name: str, env_key: str) -> bool:
            if field_name in ov and ov[field_name] is not None:
                return parse_bool_flag(ov[field_name])
            if env_key in env and env[env_key].strip():
                return parse_bool_flag(env[env_key])
            return a_all

        use_json_schema = parse_bool_flag(
            ov.get("use_json_schema", env.get("GOMOKU_JSON_SCHEMA")),
            default=default_json_schema,
        )
        disable_thinking = parse_bool_flag(
            ov.get("disable_thinking", env.get("GOMOKU_DISABLE_THINKING")),
            default=True,
        )
        allow_custom_provider = parse_bool_flag(
            ov.get("allow_custom_provider", env.get("GOMOKU_ALLOW_CUSTOM_PROVIDER")),
            default=False,
        )

        rapfi_bin = str(ov.get("rapfi_binary", env.get("GOMOKU_RAPFI_BINARY", "")) or "").strip() or None
        rapfi_cfg = str(ov.get("rapfi_config", env.get("GOMOKU_RAPFI_CONFIG", "")) or "").strip() or None
        tool_backend = str(ov.get("tool_backend", env.get("GOMOKU_TOOL_BACKEND", "none")) or "none").strip().lower()

        return cls(
            base_url=base_url,
            api_key=api_key,
            model=model,
            reflect_model=reflect_model,
            use_json_schema=use_json_schema,
            disable_thinking=disable_thinking,
            max_tokens=_int_opt("max_tokens", "GOMOKU_MAX_TOKENS", 1600, minimum=64),
            timeout=_int_opt("timeout", "GOMOKU_TIMEOUT", 90, minimum=1),
            max_retries=_int_opt("max_retries", "GOMOKU_MAX_RETRIES", 3, minimum=1),
            max_concurrency=_int_opt("max_concurrency", "GOMOKU_MAX_CONCURRENCY", 5, minimum=1),
            mock_mode=bool(mock_mode),
            allow_custom_provider=allow_custom_provider,
            a_context_replay=_a_flag("a_context_replay", "GOMOKU_A_CONTEXT_REPLAY"),
            a_evidence_bound=_a_flag("a_evidence_bound", "GOMOKU_A_EVIDENCE_BOUND"),
            a_perception=_a_flag("a_perception", "GOMOKU_A_PERCEPTION"),
            a_lookahead=_a_flag("a_lookahead", "GOMOKU_A_LOOKAHEAD"),
            a_adaptive=_a_flag("a_adaptive", "GOMOKU_A_ADAPTIVE"),
            rapfi_binary=rapfi_bin,
            rapfi_config=rapfi_cfg,
            tool_backend=tool_backend,
            tool_nodes=_int_opt("tool_nodes", "GOMOKU_TOOL_NODES", 10000, minimum=0),
            tool_depth=_int_opt("tool_depth", "GOMOKU_TOOL_DEPTH", 4, minimum=1),
            tool_timeout=_int_opt("tool_timeout", "GOMOKU_TOOL_TIMEOUT", 15, minimum=1),
            local_nodes=_int_opt("local_nodes", "GOMOKU_LOCAL_NODES", 112, minimum=0),
            local_plies=_int_opt("local_plies", "GOMOKU_LOCAL_PLIES", 12, minimum=4),
        )

    def build_llm_client(
        self,
        *,
        mock_handler: Optional[Any] = None,
        request_semaphore: Optional[Any] = None,
    ) -> LLMClient:
        """Instantiate an `LLMClient` bound to this `RuntimeConfig`."""
        return LLMClient(
            base_url=self.base_url or None,
            api_key=self.api_key or None,
            model=self.model or None,
            reflect_model=self.reflect_model or None,
            use_json_schema=self.use_json_schema,
            max_retries=self.max_retries,
            timeout=self.timeout,
            mock_mode=self.mock_mode,
            retry_backoff_base=1.0 if self.mock_mode else 2.0,
            mock_handler=mock_handler,
            max_concurrency=self.max_concurrency,
            disable_thinking=self.disable_thinking,
            max_tokens=self.max_tokens,
            use_json_object_fallback=(not self.use_json_schema),
            request_semaphore=request_semaphore,
        )

    def to_public_dict(self) -> Dict[str, Any]:
        """Serialize safe metadata without exposing `api_key`."""
        return {
            "base_url": self.base_url if not self.mock_mode else "mock://offline",
            "api_key_configured": bool(self.api_key),
            "model": "mock-model" if self.mock_mode else (self.model or "unspecified"),
            "reflect_model": "mock-model" if self.mock_mode else (self.reflect_model or self.model or "unspecified"),
            "use_json_schema": self.use_json_schema,
            "disable_thinking": self.disable_thinking,
            "max_tokens": self.max_tokens,
            "timeout": self.timeout,
            "max_retries": self.max_retries,
            "max_concurrency": self.max_concurrency,
            "mock_mode": self.mock_mode,
            "allow_custom_provider": self.allow_custom_provider,
            "a_enhancements": {
                "GOMOKU_A_CONTEXT_REPLAY": self.a_context_replay,
                "GOMOKU_A_EVIDENCE_BOUND": self.a_evidence_bound,
                "GOMOKU_A_PERCEPTION": self.a_perception,
                "GOMOKU_A_LOOKAHEAD": self.a_lookahead,
                "GOMOKU_A_ADAPTIVE": self.a_adaptive,
            },
            "tool_backend": self.tool_backend,
            "rapfi_configured": bool(self.rapfi_binary and self.rapfi_config),
            "local_nodes": self.local_nodes,
            "local_plies": self.local_plies,
        }
