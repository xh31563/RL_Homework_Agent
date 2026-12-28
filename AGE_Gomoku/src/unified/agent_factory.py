"""Unified, orthogonal Agent Factory for AGE-Gomoku (M0..M6 and custom module ablations)."""
from __future__ import annotations

import asyncio
from contextlib import nullcontext
from dataclasses import asdict, dataclass, replace
import hashlib
from http.client import IncompleteRead, RemoteDisconnected
from io import BytesIO
import json
from pathlib import Path
import socket
import sys
import tempfile
import time
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple
from urllib.error import HTTPError, URLError
from urllib.request import Request

from src.arena.course_ablation import CourseAgent, _course_functions, _with_globals
from src.arena.opponents import BaselineOption3HarnessOpponent
from src.common.board_utils import FastBoard, label
from src.common.schemas import TurnTrace
from src.config import RuntimeConfig, build_subprocess_env
from src.core import llm_client
from src.core.engine import GomokuHarnessEngine
from src.evolution.defense_policy import DefenseEngine, DefensePolicy
from src.evolution.proof_policy import ProofPolicy, ProofPolicyEngine
from src.memory.episodes import CombinedMemoryStore, LocalSummaryStore, WholeGameMemoryStore
from src.memory.residual_store import ResidualMemoryStore
from src.memory.store import EpisodicMemoryStore
from src.skills.loader import SkillLibrary
from src.skills.router import SkillRouter
from src.tools.analysis import LocalCandidateAnalyzer, RapfiCandidateAnalyzer, position_id
from src.tools.evidence import decision_view
from src.tools.game_evidence_policy import preferred as preferred_rapfi_candidate

PROJECT_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = PROJECT_ROOT.parent

SKILL_LIBRARY_DIRS: Dict[str, Path] = {
    "v1": PROJECT_ROOT / "src" / "skills" / "library",
    "v2": PROJECT_ROOT / "src" / "skills" / "library_urgent_defense_v2",
    "v3": PROJECT_ROOT / "src" / "skills" / "library_tactical_v3",
}

DEFAULT_LOCAL_PLANS = REPO_ROOT / "docs" / "results" / "memories" / "training_v015.json"
DEFAULT_WHOLE_GAMES = REPO_ROOT / "docs" / "results" / "memories" / "whole_training15.json"
DEFAULT_LEGACY_CASES = PROJECT_ROOT / "data" / "memory_cases.json"
DEFAULT_RESIDUAL_MEMORY = PROJECT_ROOT / "data" / "residual_memory_v1.json"
DEFAULT_DEFENSE_POLICY = (
    PROJECT_ROOT / "outputs" / "member_d" / "urgent-defense-evolution" / "version_lock.json"
)


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _sha256_json(payload: Any) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _enrich_rapfi_evidence(
    board: FastBoard,
    table: Dict[str, Any],
    base_guidance: str,
) -> Tuple[Dict[str, Any], str]:
    """Attach single-perspective decision_view summary and highest-priority finite-search cue."""
    if not table or not all(isinstance(v, dict) and "external_search" in v for v in table.values()):
        return table, base_guidance
    packet = {
        "position_id": position_id(board),
        "side": board.now_playing,
        "candidates": table,
    }
    dv = decision_view(packet)
    best = preferred_rapfi_candidate(dv)
    enriched: Dict[str, Any] = {}
    for mv, facts in table.items():
        row = dict(facts)
        row["decision_summary"] = dv["candidates"][mv]
        enriched[mv] = row
    guidance = (
        f"{base_guidance} "
        f"Highest-priority supplied Rapfi candidate (verified terminal facts first, then finite-search estimate): {best}. "
        "When no verified forced win or direct rule fact contradicts it, treat the deeper engine estimate as the default over local heuristic impressions."
    )
    return enriched, guidance


class LayeredRapfiCandidateAnalyzer:
    """Wrapper enriching `RapfiCandidateAnalyzer` with single-perspective `decision_view` and priority cue."""

    def __init__(self, inner: RapfiCandidateAnalyzer) -> None:
        self.inner = inner
        self.guidance: str = RapfiCandidateAnalyzer.guidance
        self.last_budget: Dict[str, Any] = {}
        self.last_records: Dict[str, Any] = {}

    def __call__(self, board: FastBoard, candidates: List[str]) -> Dict[str, Any]:
        raw_table = self.inner(board, candidates)
        self.last_budget = dict(self.inner.last_budget)
        self.last_records = dict(self.inner.last_records)
        enriched, self.guidance = _enrich_rapfi_evidence(
            board,
            raw_table,
            RapfiCandidateAnalyzer.guidance,
        )
        return enriched


class UnifiedCourseAgent(CourseAgent):
    """RuntimeConfig-bound Course Option2/Option3 runner preserving unmodified course prompt and 3-strike rules."""

    def __init__(
        self,
        *,
        harness: bool,
        runtime_cfg: RuntimeConfig,
        request_semaphore: Optional[Any] = None,
    ) -> None:
        super().__init__(harness=harness, mock=runtime_cfg.mock_mode)
        self.runtime_cfg = runtime_cfg
        self.request_semaphore = request_semaphore

    def choose_move(self, board: Any, options: List[str]) -> Tuple[str, TurnTrace]:
        original_ask, original_harness = _course_functions()
        trace = TurnTrace(turn=len(board.moves) + 1, side="X" if board.now_playing == 1 else "O")
        self.last_trace = trace
        drafts: List[str] = []
        cfg = self.runtime_cfg

        def send(request: Request, timeout: int) -> BytesIO:
            trace.api_calls += 1
            if self.mock:
                trace.token_usage_estimated = True
                return BytesIO(
                    json.dumps({
                        "choices": [{"message": {"content": json.dumps({"move": options[0]})}}],
                    }).encode("utf-8")
                )

            base_payload = json.loads((request.data or b"{}").decode("utf-8"))
            use_thinking = bool(cfg.disable_thinking)
            use_json_obj = not bool(cfg.use_json_schema)
            max_attempts = max(1, int(cfg.max_retries))
            eff_timeout = max(1, int(cfg.timeout or timeout))
            headers = dict(request.header_items())

            for attempt in range(max_attempts):
                payload = dict(base_payload)
                if cfg.max_tokens:
                    payload["max_tokens"] = int(cfg.max_tokens)
                if use_thinking:
                    payload["thinking"] = {"type": "disabled"}
                if use_json_obj and "response_format" not in payload:
                    payload["response_format"] = {"type": "json_object"}

                out_req = Request(
                    request.full_url,
                    data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                    headers=headers,
                    method="POST",
                )
                slot_ctx = self.request_semaphore if self.request_semaphore is not None else nullcontext()
                try:
                    with slot_ctx:
                        with llm_client.urlopen(out_req, timeout=eff_timeout) as response:
                            raw = response.read()
                    usage = json.loads(raw).get("usage") or {}
                    trace.prompt_tokens += int(usage.get("prompt_tokens", 0))
                    trace.completion_tokens += int(usage.get("completion_tokens", 0))
                    return BytesIO(raw)
                except HTTPError as exc:
                    if exc.code == 400 and use_thinking:
                        use_thinking = False
                        continue
                    if exc.code == 400 and use_json_obj:
                        use_json_obj = False
                        continue
                    if exc.code in (408, 429, 500, 502, 503, 504) and attempt + 1 < max_attempts:
                        time.sleep(min(30.0, 2.0 * (2 ** attempt)))
                        continue
                    raise
                except (
                    URLError,
                    TimeoutError,
                    socket.timeout,
                    OSError,
                    IncompleteRead,
                    RemoteDisconnected,
                ):
                    if attempt + 1 < max_attempts:
                        time.sleep(min(30.0, 2.0 * (2 ** attempt)))
                        continue
                    raise
            raise RuntimeError("CourseAgent transport retries exhausted.")

        if self.mock:
            environ = {
                "GOMOKU_BASE_URL": "https://offline.invalid",
                "GOMOKU_MODEL": "mock",
                "GOMOKU_JSON_SCHEMA": "0",
            }
        else:
            environ = {
                "GOMOKU_BASE_URL": cfg.base_url,
                "GOMOKU_MODEL": cfg.model,
                "GOMOKU_API_KEY": cfg.api_key,
                "GOMOKU_JSON_SCHEMA": "1" if cfg.use_json_schema else "0",
            }
        ask = _with_globals(original_ask, urlopen=send, os=SimpleNamespace(environ=environ))

        def record_ask(position: Any, candidates: List[str], feedback: str = "") -> str:
            choice = ask(position, candidates, feedback)
            drafts.append(choice)
            return choice

        if self.harness:
            simulate = original_harness.__globals__["simulate"]

            def record_simulate(position: Any, move: str) -> Any:
                result = simulate(position, move)
                trace.simulation_table[move] = result
                return result

            choose = _with_globals(
                original_harness,
                ask_model=record_ask,
                simulate=record_simulate,
                print=lambda *args, **kwargs: None,
            )
        else:
            choose = record_ask

        t0 = time.perf_counter()
        trace.final_move = trace.model_selected_move = choose(board, options)
        trace.model_proposed_moves = trace.proposed_moves = drafts[:1]
        trace.latency_ms = int((time.perf_counter() - t0) * 1000)
        return trace.final_move, trace


class MCPCandidateAnalyzer:
    """Adapter bridging `GomokuHarnessEngine(candidate_analyzer=...)` to stdio `src.tools.mcp_server`."""

    def __init__(
        self,
        server_args: Optional[List[str]] = None,
        *,
        cwd: Optional[Path] = None,
        timeout_seconds: int = 120,
    ) -> None:
        self.server_args: List[str] = list(server_args or ["--backend", "local"])
        self.cwd: Path = Path(cwd or PROJECT_ROOT).resolve()
        self.timeout_seconds: int = max(5, int(timeout_seconds))
        self.guidance: str = (
            RapfiCandidateAnalyzer.guidance
            if "rapfi" in self.server_args
            else LocalCandidateAnalyzer.guidance
        )
        self.last_budget: Dict[str, Any] = {}
        self.last_records: Dict[str, Any] = {}

    async def _call_stdio(self, moves: List[str], candidates: List[str]) -> Dict[str, Any]:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        params = StdioServerParameters(
            command=sys.executable,
            cwd=str(self.cwd),
            args=["-m", "src.tools.mcp_server", *self.server_args],
            env=build_subprocess_env({"PYTHONPATH": str(self.cwd)}),
        )
        async with stdio_client(params) as streams:
            async with ClientSession(*streams) as session:
                init = await session.initialize()
                result = await asyncio.wait_for(
                    session.call_tool(
                        "analyze_candidates",
                        {"moves": moves, "candidates": candidates, "view": "full"},
                    ),
                    timeout=self.timeout_seconds,
                )
                if result.isError:
                    raise RuntimeError("MCP analyze_candidates failed; no silent fallback.")
                packet = json.loads(result.content[0].text)
                return {
                    "packet": packet,
                    "protocol_version": init.protocolVersion,
                }

    def __call__(self, board: FastBoard, candidates: List[str]) -> Dict[str, Any]:
        moves = [label(pt) for pt in board.moves]
        resp = asyncio.run(self._call_stdio(moves, list(candidates)))
        packet = resp["packet"]
        base_guidance = str(packet.get("guidance") or self.guidance)
        raw_table = dict(packet["candidates"])
        enriched, self.guidance = _enrich_rapfi_evidence(board, raw_table, base_guidance)
        self.last_budget = {
            **dict(packet.get("budget") or {}),
            "transport": "mcp_stdio",
            "mcp_backend": "rapfi" if "rapfi" in self.server_args else "local",
        }
        self.last_records = {
            "mcp_analyze_candidates": {
                "tool": "analyze_candidates",
                "protocol_version": resp["protocol_version"],
                "position_id": packet.get("position_id"),
                "candidates": list(candidates),
            }
        }
        return enriched


@dataclass(frozen=True)
class AgentSpec:
    """Declarative specification for any AGE-Gomoku or course baseline configuration."""

    preset: Optional[str] = None
    agent_kind: str = "harness"  # "course-option2" | "course-option3" | "option3-adapter" | "harness"

    # Member A: Core & TAAR switches
    enable_fast_path: bool = True
    enable_tools: bool = True
    enable_safety_gate: bool = True
    a_context_replay: bool = True
    a_evidence_bound: bool = True
    a_perception: bool = True
    a_lookahead: bool = True
    a_adaptive: bool = True
    candidate_radius: int = 2
    sim_depth: int = 3
    continuation_node_budget: int = 112
    continuation_max_plies: int = 12

    # Member B: Tactical Skills & Forced-Win Proof
    skill_mode: str = "dynamic"  # "none" | "all" | "dynamic"
    skill_library_version: str = "v3"  # "v1" | "v2" | "v3" or custom directory path
    max_skills: int = 2
    enable_skill_checks: bool = True
    allow_general_skill_checks: bool = True
    enable_forcing_proof: bool = True

    # Member C: Layered Memory & External Candidate Analysis Tool
    memory_mode: str = "none"  # "none" | "combined" | "local-plans" | "whole-games" | "legacy-cases" | "residual"
    local_plans_path: Optional[str] = None
    whole_games_path: Optional[str] = None
    legacy_cases_path: Optional[str] = None
    residual_memory_path: Optional[str] = None
    preserve_memory_candidates: bool = True
    external_tool_mode: str = "none"  # "none" | "local-analyzer" | "rapfi-direct" | "mcp-local" | "mcp-rapfi"
    evidence_policy: str = "default"

    # Member D: Gated RSI Evolved Policy Wrappers
    rsi_policy_kind: str = "none"  # "none" | "defense-policy" | "proof-policy"
    rsi_policy_path: Optional[str] = None

    def with_overrides(self, **changes: Any) -> "AgentSpec":
        return replace(self, **changes)


UNIFIED_ABLATION_PRESETS: Dict[str, AgentSpec] = {
    "M0": AgentSpec(
        preset="M0",
        agent_kind="course-option2",
        enable_fast_path=False,
        enable_tools=False,
        enable_safety_gate=False,
        a_context_replay=False,
        a_evidence_bound=False,
        a_perception=False,
        a_lookahead=False,
        a_adaptive=False,
        skill_mode="none",
        enable_skill_checks=False,
        enable_forcing_proof=False,
        memory_mode="none",
        preserve_memory_candidates=False,
        continuation_node_budget=0,
        external_tool_mode="none",
        rsi_policy_kind="none",
    ),
    "M1": AgentSpec(
        preset="M1",
        agent_kind="course-option3",
        enable_fast_path=False,
        enable_tools=False,
        enable_safety_gate=False,
        a_context_replay=False,
        a_evidence_bound=False,
        a_perception=False,
        a_lookahead=False,
        a_adaptive=False,
        skill_mode="none",
        enable_skill_checks=False,
        enable_forcing_proof=False,
        memory_mode="none",
        preserve_memory_candidates=False,
        continuation_node_budget=0,
        external_tool_mode="none",
        rsi_policy_kind="none",
    ),
    "M2": AgentSpec(
        preset="M2",
        agent_kind="harness",
        a_context_replay=True,
        a_evidence_bound=True,
        a_perception=True,
        a_lookahead=True,
        a_adaptive=True,
        sim_depth=3,
        continuation_node_budget=112,
        continuation_max_plies=12,
        skill_mode="none",
        enable_skill_checks=False,
        enable_forcing_proof=False,
        memory_mode="none",
        preserve_memory_candidates=True,
        external_tool_mode="none",
        rsi_policy_kind="none",
    ),
    "M3": AgentSpec(
        preset="M3",
        agent_kind="harness",
        a_context_replay=True,
        a_evidence_bound=True,
        a_perception=True,
        a_lookahead=True,
        a_adaptive=True,
        sim_depth=3,
        continuation_node_budget=112,
        continuation_max_plies=12,
        skill_mode="dynamic",
        skill_library_version="v3",
        max_skills=2,
        enable_skill_checks=True,
        allow_general_skill_checks=True,
        enable_forcing_proof=True,
        memory_mode="none",
        preserve_memory_candidates=True,
        external_tool_mode="none",
        rsi_policy_kind="none",
    ),
    "M4": AgentSpec(
        preset="M4",
        agent_kind="harness",
        a_context_replay=True,
        a_evidence_bound=True,
        a_perception=True,
        a_lookahead=True,
        a_adaptive=True,
        sim_depth=3,
        continuation_node_budget=112,
        continuation_max_plies=12,
        skill_mode="dynamic",
        skill_library_version="v3",
        max_skills=2,
        enable_skill_checks=True,
        allow_general_skill_checks=True,
        enable_forcing_proof=True,
        memory_mode="combined",
        preserve_memory_candidates=True,
        external_tool_mode="none",
        rsi_policy_kind="none",
    ),
    "M5": AgentSpec(
        preset="M5",
        agent_kind="harness",
        a_context_replay=True,
        a_evidence_bound=True,
        a_perception=True,
        a_lookahead=True,
        a_adaptive=True,
        sim_depth=3,
        continuation_node_budget=112,
        continuation_max_plies=12,
        skill_mode="dynamic",
        skill_library_version="v3",
        max_skills=2,
        enable_skill_checks=True,
        allow_general_skill_checks=True,
        enable_forcing_proof=True,
        memory_mode="combined",
        preserve_memory_candidates=True,
        external_tool_mode="none",
        rsi_policy_kind="defense-policy",
    ),
    "M6": AgentSpec(
        preset="M6",
        agent_kind="harness",
        a_context_replay=True,
        a_evidence_bound=True,
        a_perception=True,
        a_lookahead=True,
        a_adaptive=True,
        sim_depth=3,
        continuation_node_budget=112,
        continuation_max_plies=12,
        skill_mode="dynamic",
        skill_library_version="v3",
        max_skills=2,
        enable_skill_checks=True,
        allow_general_skill_checks=True,
        enable_forcing_proof=True,
        memory_mode="combined",
        preserve_memory_candidates=True,
        external_tool_mode="local-analyzer",
        rsi_policy_kind="defense-policy",
    ),
}

LEGACY_ABLATION_PRESETS: Dict[str, AgentSpec] = {
    "legacy-M0": AgentSpec(
        preset="legacy-M0",
        agent_kind="option3-adapter",
        a_context_replay=False,
        a_evidence_bound=False,
        a_perception=False,
        a_lookahead=False,
        a_adaptive=False,
        skill_mode="none",
        enable_forcing_proof=False,
        memory_mode="none",
        preserve_memory_candidates=False,
        continuation_node_budget=0,
    ),
    "legacy-M1": AgentSpec(
        preset="legacy-M1",
        agent_kind="harness",
        enable_safety_gate=False,
        a_context_replay=False,
        a_evidence_bound=False,
        a_perception=False,
        a_lookahead=False,
        a_adaptive=False,
        sim_depth=2,
        continuation_node_budget=0,
        skill_mode="none",
        enable_forcing_proof=False,
        memory_mode="none",
        preserve_memory_candidates=False,
    ),
    "legacy-M2": AgentSpec(
        preset="legacy-M2",
        agent_kind="harness",
        enable_safety_gate=True,
        a_context_replay=False,
        a_evidence_bound=False,
        a_perception=False,
        a_lookahead=False,
        a_adaptive=False,
        sim_depth=2,
        continuation_node_budget=0,
        skill_mode="none",
        enable_forcing_proof=False,
        memory_mode="none",
        preserve_memory_candidates=False,
    ),
    "legacy-M3": AgentSpec(
        preset="legacy-M3",
        agent_kind="harness",
        enable_safety_gate=True,
        a_context_replay=False,
        a_evidence_bound=False,
        a_perception=False,
        a_lookahead=False,
        a_adaptive=False,
        sim_depth=2,
        continuation_node_budget=0,
        skill_mode="all",
        skill_library_version="v1",
        enable_forcing_proof=False,
        memory_mode="none",
        preserve_memory_candidates=False,
    ),
    "legacy-M4": AgentSpec(
        preset="legacy-M4",
        agent_kind="harness",
        enable_safety_gate=True,
        a_context_replay=False,
        a_evidence_bound=False,
        a_perception=False,
        a_lookahead=False,
        a_adaptive=False,
        sim_depth=2,
        continuation_node_budget=0,
        skill_mode="dynamic",
        skill_library_version="v1",
        enable_forcing_proof=False,
        memory_mode="none",
        preserve_memory_candidates=False,
    ),
    "legacy-M5": AgentSpec(
        preset="legacy-M5",
        agent_kind="harness",
        enable_safety_gate=True,
        a_context_replay=False,
        a_evidence_bound=False,
        a_perception=False,
        a_lookahead=False,
        a_adaptive=False,
        sim_depth=2,
        continuation_node_budget=0,
        skill_mode="dynamic",
        skill_library_version="v1",
        enable_forcing_proof=False,
        memory_mode="legacy-cases",
        preserve_memory_candidates=False,
    ),
}


ORTHOGONAL_ABLATION_PRESETS: Dict[str, AgentSpec] = {
    "O0": AgentSpec(
        preset="O0",
        agent_kind="course-option3",
        enable_fast_path=False,
        enable_tools=False,
        enable_safety_gate=False,
        a_context_replay=False,
        a_evidence_bound=False,
        a_perception=False,
        a_lookahead=False,
        a_adaptive=False,
        skill_mode="none",
        enable_skill_checks=False,
        enable_forcing_proof=False,
        memory_mode="none",
        preserve_memory_candidates=False,
        continuation_node_budget=0,
        external_tool_mode="none",
        rsi_policy_kind="none",
    ),
    "O1": AgentSpec(
        preset="O1",
        agent_kind="harness",
        a_context_replay=True,
        a_evidence_bound=True,
        a_perception=True,
        a_lookahead=True,
        a_adaptive=False,
        sim_depth=3,
        continuation_node_budget=112,
        continuation_max_plies=12,
        skill_mode="none",
        enable_skill_checks=False,
        enable_forcing_proof=False,
        memory_mode="none",
        preserve_memory_candidates=True,
        external_tool_mode="none",
        rsi_policy_kind="none",
    ),
    "O2": AgentSpec(
        preset="O2",
        agent_kind="harness",
        a_context_replay=True,
        a_evidence_bound=True,
        a_perception=True,
        a_lookahead=True,
        a_adaptive=True,
        sim_depth=3,
        continuation_node_budget=112,
        continuation_max_plies=12,
        skill_mode="none",
        enable_skill_checks=False,
        enable_forcing_proof=False,
        memory_mode="none",
        preserve_memory_candidates=True,
        external_tool_mode="none",
        rsi_policy_kind="none",
    ),
    "O3": AgentSpec(
        preset="O3",
        agent_kind="harness",
        a_context_replay=True,
        a_evidence_bound=True,
        a_perception=True,
        a_lookahead=True,
        a_adaptive=True,
        sim_depth=3,
        continuation_node_budget=112,
        continuation_max_plies=12,
        skill_mode="dynamic",
        skill_library_version="v3",
        max_skills=2,
        enable_skill_checks=True,
        allow_general_skill_checks=True,
        enable_forcing_proof=True,
        memory_mode="none",
        preserve_memory_candidates=True,
        external_tool_mode="none",
        rsi_policy_kind="none",
    ),
    "O4": AgentSpec(
        preset="O4",
        agent_kind="harness",
        a_context_replay=True,
        a_evidence_bound=True,
        a_perception=True,
        a_lookahead=True,
        a_adaptive=True,
        sim_depth=3,
        continuation_node_budget=112,
        continuation_max_plies=12,
        skill_mode="none",
        enable_skill_checks=False,
        enable_forcing_proof=False,
        memory_mode="combined",
        preserve_memory_candidates=True,
        external_tool_mode="none",
        rsi_policy_kind="none",
    ),
    "O4v2": AgentSpec(
        preset="O4v2",
        agent_kind="harness",
        a_context_replay=True,
        a_evidence_bound=True,
        a_perception=True,
        a_lookahead=True,
        a_adaptive=True,
        sim_depth=3,
        continuation_node_budget=112,
        continuation_max_plies=12,
        skill_mode="none",
        enable_skill_checks=False,
        enable_forcing_proof=False,
        memory_mode="residual",
        preserve_memory_candidates=True,
        external_tool_mode="none",
        rsi_policy_kind="none",
    ),
    "O5": AgentSpec(
        preset="O5",
        agent_kind="harness",
        a_context_replay=True,
        a_evidence_bound=True,
        a_perception=True,
        a_lookahead=True,
        a_adaptive=True,
        sim_depth=3,
        continuation_node_budget=112,
        continuation_max_plies=12,
        skill_mode="none",
        enable_skill_checks=False,
        enable_forcing_proof=False,
        memory_mode="none",
        preserve_memory_candidates=True,
        external_tool_mode="none",
        rsi_policy_kind="defense-policy",
    ),
    "O6": AgentSpec(
        preset="O6",
        agent_kind="harness",
        a_context_replay=True,
        a_evidence_bound=True,
        a_perception=True,
        a_lookahead=True,
        a_adaptive=True,
        sim_depth=3,
        continuation_node_budget=112,
        continuation_max_plies=12,
        skill_mode="none",
        enable_skill_checks=False,
        enable_forcing_proof=False,
        memory_mode="none",
        preserve_memory_candidates=True,
        external_tool_mode="local-analyzer",
        rsi_policy_kind="none",
    ),
    "O7": AgentSpec(
        preset="O7",
        agent_kind="harness",
        a_context_replay=True,
        a_evidence_bound=True,
        a_perception=True,
        a_lookahead=True,
        a_adaptive=True,
        sim_depth=3,
        continuation_node_budget=112,
        continuation_max_plies=12,
        skill_mode="dynamic",
        skill_library_version="v3",
        max_skills=2,
        enable_skill_checks=True,
        allow_general_skill_checks=True,
        enable_forcing_proof=True,
        memory_mode="combined",
        preserve_memory_candidates=True,
        external_tool_mode="local-analyzer",
        rsi_policy_kind="defense-policy",
    ),
}

# Orthogonal Memory-Settings Sweep (Mem0..Mem6): identical O2 base, varying ONLY memory mode & slot policy
_MEM_BASE = ORTHOGONAL_ABLATION_PRESETS["O2"]
MEMORY_ABLATION_PRESETS: Dict[str, AgentSpec] = {
    "Mem0": _MEM_BASE.with_overrides(preset="Mem0", memory_mode="none", preserve_memory_candidates=True),
    "Mem1": _MEM_BASE.with_overrides(preset="Mem1", memory_mode="legacy-cases", preserve_memory_candidates=False),
    "Mem2": _MEM_BASE.with_overrides(preset="Mem2", memory_mode="legacy-cases", preserve_memory_candidates=True),
    "Mem3": _MEM_BASE.with_overrides(preset="Mem3", memory_mode="local-plans", preserve_memory_candidates=True),
    "Mem4": _MEM_BASE.with_overrides(preset="Mem4", memory_mode="whole-games", preserve_memory_candidates=True),
    "Mem5": _MEM_BASE.with_overrides(preset="Mem5", memory_mode="combined", preserve_memory_candidates=True),
    "Mem6": _MEM_BASE.with_overrides(preset="Mem6", memory_mode="residual", preserve_memory_candidates=True),
}


def get_preset_spec(name: str) -> AgentSpec:
    key = name.strip()
    if key in UNIFIED_ABLATION_PRESETS:
        return UNIFIED_ABLATION_PRESETS[key]
    if key in ORTHOGONAL_ABLATION_PRESETS:
        return ORTHOGONAL_ABLATION_PRESETS[key]
    if key in MEMORY_ABLATION_PRESETS:
        return MEMORY_ABLATION_PRESETS[key]
    if key in LEGACY_ABLATION_PRESETS:
        return LEGACY_ABLATION_PRESETS[key]
    raise ValueError(
        f"Unknown agent preset {name!r}; expected one of "
        f"{sorted([*UNIFIED_ABLATION_PRESETS, *ORTHOGONAL_ABLATION_PRESETS, *MEMORY_ABLATION_PRESETS, *LEGACY_ABLATION_PRESETS])}."
    )


def resolve_skill_library_dir(version_or_path: str) -> Path:
    key = version_or_path.strip()
    if key in SKILL_LIBRARY_DIRS:
        return SKILL_LIBRARY_DIRS[key]
    candidate = Path(key)
    if not candidate.is_absolute():
        candidate = (PROJECT_ROOT / candidate).resolve()
    if not candidate.is_dir():
        raise ValueError(f"Skill library directory does not exist: {version_or_path!r}")
    return candidate


def _empty_legacy_cases_file() -> Path:
    cache_dir = Path(tempfile.gettempdir()) / "age_gomoku_unified_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    empty_file = cache_dir / "empty_legacy_cases.json"
    if not empty_file.is_file():
        empty_file.write_text('{"cases": []}\n', encoding="utf-8")
    return empty_file


def _build_memory_store(spec: AgentSpec) -> Tuple[Optional[Any], Dict[str, Any]]:
    mode = spec.memory_mode.strip().lower()
    if mode in ("none", "", "off", "false"):
        return None, {"mode": "none", "enabled": False}

    local_path = Path(spec.local_plans_path) if spec.local_plans_path else DEFAULT_LOCAL_PLANS
    whole_path = Path(spec.whole_games_path) if spec.whole_games_path else DEFAULT_WHOLE_GAMES
    legacy_path = Path(spec.legacy_cases_path) if spec.legacy_cases_path else DEFAULT_LEGACY_CASES

    if mode == "combined":
        empty_cases = _empty_legacy_cases_file()
        store = CombinedMemoryStore(
            LocalSummaryStore(empty_cases, local_path),
            WholeGameMemoryStore(whole_path),
        )
        return store, {
            "mode": "combined",
            "enabled": True,
            "implementation": "CombinedMemoryStore",
            "local_plans_path": local_path.relative_to(REPO_ROOT).as_posix()
            if local_path.is_relative_to(REPO_ROOT)
            else local_path.name,
            "local_plans_count": len(store.local.plans),
            "local_plans_sha256": _sha256_file(local_path),
            "whole_games_path": whole_path.relative_to(REPO_ROOT).as_posix()
            if whole_path.is_relative_to(REPO_ROOT)
            else whole_path.name,
            "whole_games_count": len(store.whole.episodes),
            "whole_games_sha256": _sha256_file(whole_path),
            "legacy_cases_count": 0,
        }

    if mode == "local-plans":
        empty_cases = _empty_legacy_cases_file()
        store = LocalSummaryStore(empty_cases, local_path)
        return store, {
            "mode": "local-plans",
            "enabled": True,
            "implementation": "LocalSummaryStore",
            "local_plans_count": len(store.plans),
            "local_plans_sha256": _sha256_file(local_path),
        }

    if mode == "whole-games":
        store = WholeGameMemoryStore(whole_path)
        return store, {
            "mode": "whole-games",
            "enabled": True,
            "implementation": "WholeGameMemoryStore",
            "whole_games_count": len(store.episodes),
            "whole_games_sha256": _sha256_file(whole_path),
        }

    if mode == "residual":
        res_path = Path(spec.residual_memory_path) if spec.residual_memory_path else DEFAULT_RESIDUAL_MEMORY
        store = ResidualMemoryStore(res_path)
        return store, {
            "mode": "residual",
            "enabled": True,
            "implementation": "ResidualMemoryStore",
            "residual_memory_path": res_path.relative_to(REPO_ROOT).as_posix()
            if res_path.is_relative_to(REPO_ROOT)
            else res_path.name,
            "residual_memory_sha256": _sha256_file(res_path) if res_path.is_file() else None,
            "opening_entries_count": len(store.opening_index),
            "good_patterns_count": len(store.good_patterns),
            "trap_patterns_count": len(store.trap_patterns),
            "ray_good_patterns_count": len(store.ray_good_patterns),
            "ray_trap_patterns_count": len(store.ray_trap_patterns),
            "min_pattern_sim": store.min_pattern_sim,
            "min_trap_sim": store.min_trap_sim,
            "min_ray_sim": store.min_ray_sim,
            "min_ray_trap_sim": store.min_ray_trap_sim,
        }

    if mode in ("legacy", "legacy-cases"):
        store = EpisodicMemoryStore(store_path=str(legacy_path))
        return store, {
            "mode": "legacy-cases",
            "enabled": True,
            "implementation": "EpisodicMemoryStore",
            "legacy_cases_count": len(store),
            "legacy_cases_sha256": _sha256_file(legacy_path) if legacy_path.is_file() else None,
        }

    raise ValueError(f"Unsupported memory_mode {spec.memory_mode!r}.")


def _build_external_analyzer(
    spec: AgentSpec,
    runtime_cfg: RuntimeConfig,
) -> Tuple[Optional[Any], Dict[str, Any]]:
    mode = spec.external_tool_mode.strip().lower()
    if mode in ("none", "", "off"):
        return None, {"mode": "none", "enabled": False}

    if mode in ("local", "local-analyzer"):
        plies = min(12, max(4, int(runtime_cfg.local_plies)))
        nodes = min(4096, max(0, int(runtime_cfg.local_nodes)))
        analyzer = LocalCandidateAnalyzer(node_budget=nodes, max_plies=plies)
        return analyzer, {
            "mode": "local-analyzer",
            "enabled": True,
            "implementation": "LocalCandidateAnalyzer",
            "node_budget": nodes,
            "max_plies": plies,
        }

    if mode in ("mcp-local",):
        plies = min(12, max(4, int(runtime_cfg.local_plies)))
        nodes = min(4096, max(0, int(runtime_cfg.local_nodes)))
        analyzer = MCPCandidateAnalyzer(
            ["--backend", "local", "--local-nodes", str(nodes), "--local-plies", str(plies)],
            cwd=PROJECT_ROOT,
        )
        return analyzer, {
            "mode": "mcp-local",
            "enabled": True,
            "implementation": "MCPCandidateAnalyzer",
            "transport": "mcp_stdio",
            "node_budget": nodes,
            "max_plies": plies,
        }

    if mode in ("rapfi", "rapfi-direct", "mcp-rapfi"):
        if not runtime_cfg.rapfi_binary or not runtime_cfg.rapfi_config:
            raise ValueError(
                f"External tool mode {mode!r} requires GOMOKU_RAPFI_BINARY and GOMOKU_RAPFI_CONFIG "
                "(or --rapfi-binary and --rapfi-config)."
            )
        bin_path = Path(runtime_cfg.rapfi_binary).resolve()
        cfg_path = Path(runtime_cfg.rapfi_config).resolve()
        if not bin_path.is_file() or not cfg_path.is_file():
            raise ValueError("Configured Rapfi binary or config path does not exist.")
        if mode == "mcp-rapfi":
            analyzer = MCPCandidateAnalyzer(
                [
                    "--backend",
                    "rapfi",
                    "--engine-binary",
                    str(bin_path),
                    "--engine-config",
                    str(cfg_path),
                    "--nodes",
                    str(runtime_cfg.tool_nodes),
                    "--depth",
                    str(runtime_cfg.tool_depth),
                    "--timeout",
                    str(runtime_cfg.tool_timeout),
                ],
                cwd=PROJECT_ROOT,
            )
            return analyzer, {
                "mode": "mcp-rapfi",
                "enabled": True,
                "implementation": "MCPCandidateAnalyzer(rapfi)",
                "transport": "mcp_stdio",
                "binary_sha256": _sha256_file(bin_path),
                "config_sha256": _sha256_file(cfg_path),
                "nodes": runtime_cfg.tool_nodes,
                "depth": runtime_cfg.tool_depth,
            }
        from benchmarks.memory.gomocup_external import Rapfi

        analyzer = LayeredRapfiCandidateAnalyzer(
            RapfiCandidateAnalyzer(
                Rapfi(bin_path, cfg_path),
                nodes=runtime_cfg.tool_nodes,
                depth=runtime_cfg.tool_depth,
                timeout=runtime_cfg.tool_timeout,
            )
        )
        return analyzer, {
            "mode": "rapfi-direct",
            "enabled": True,
            "implementation": "LayeredRapfiCandidateAnalyzer",
            "binary_sha256": _sha256_file(bin_path),
            "config_sha256": _sha256_file(cfg_path),
            "nodes": runtime_cfg.tool_nodes,
            "depth": runtime_cfg.tool_depth,
        }

    raise ValueError(f"Unsupported external_tool_mode {spec.external_tool_mode!r}.")


def build_unified_agent(
    spec: AgentSpec,
    runtime_cfg: RuntimeConfig,
    *,
    mock_handler: Optional[Any] = None,
    request_semaphore: Optional[Any] = None,
) -> Tuple[Any, Dict[str, Any]]:
    """Construct `(agent_instance, effective_manifest)` from an `AgentSpec` and `RuntimeConfig`."""
    kind = spec.agent_kind.strip().lower()
    tag = spec.preset or kind

    if kind in ("course-option2", "course-option3"):
        agent = UnifiedCourseAgent(
            harness=(kind == "course-option3"),
            runtime_cfg=runtime_cfg,
            request_semaphore=request_semaphore,
        )
        manifest = {
            "preset": spec.preset,
            "agent_kind": kind,
            "entry_class": type(agent).__name__,
            "a_enhancements": {
                "context_replay": False,
                "evidence_bound": False,
                "perception": False,
                "lookahead": False,
                "adaptive": False,
            },
            "skills": {"enabled": False, "mode": "none"},
            "forcing_proof": False,
            "memory": {"enabled": False, "mode": "none"},
            "external_tool": {"enabled": False, "mode": "none"},
            "rsi_policy": {"enabled": False, "kind": "none"},
            "spec": asdict(spec),
        }
        return agent, manifest

    client = runtime_cfg.build_llm_client(
        mock_handler=mock_handler,
        request_semaphore=request_semaphore,
    )

    if kind == "option3-adapter":
        agent = BaselineOption3HarnessOpponent(llm_client=client, name=f"{tag}_Option3Adapter")
        manifest = {
            "preset": spec.preset,
            "agent_kind": kind,
            "entry_class": type(agent).__name__,
            "a_enhancements": {
                "context_replay": False,
                "evidence_bound": False,
                "perception": False,
                "lookahead": False,
                "adaptive": False,
            },
            "skills": {"enabled": False, "mode": "none"},
            "forcing_proof": False,
            "memory": {"enabled": False, "mode": "none"},
            "external_tool": {"enabled": False, "mode": "none"},
            "rsi_policy": {"enabled": False, "kind": "none"},
            "spec": asdict(spec),
        }
        return agent, manifest

    if kind != "harness":
        raise ValueError(f"Unsupported agent_kind {spec.agent_kind!r}.")

    skill_enabled = spec.skill_mode != "none"
    skill_router = None
    skill_meta: Dict[str, Any] = {"enabled": False, "mode": "none"}
    if skill_enabled:
        lib_dir = resolve_skill_library_dir(spec.skill_library_version)
        library = SkillLibrary(library_dir=str(lib_dir))
        skill_router = SkillRouter(
            library=library,
            mode=spec.skill_mode,
            max_skills=spec.max_skills,
            allow_general_checks=spec.allow_general_skill_checks,
            enable_candidate_checks=spec.enable_skill_checks,
        )
        skill_meta = {
            "enabled": True,
            "mode": spec.skill_mode,
            "library_version": spec.skill_library_version,
            "library_dir": lib_dir.relative_to(REPO_ROOT).as_posix()
            if lib_dir.is_relative_to(REPO_ROOT)
            else lib_dir.name,
            "card_ids": [s.skill_id for s in library.list_skills()],
            "library_sha256": _sha256_json(library.snapshot()),
            "max_skills": spec.max_skills,
            "enable_skill_checks": spec.enable_skill_checks,
            "allow_general_skill_checks": spec.allow_general_skill_checks,
        }

    memory_store, memory_meta = _build_memory_store(spec)
    analyzer, tool_meta = _build_external_analyzer(spec, runtime_cfg)

    effective_cont_budget = 0 if analyzer is not None else spec.continuation_node_budget

    engine = GomokuHarnessEngine(
        llm_client=client,
        skill_router=skill_router,
        memory_store=memory_store,
        enable_fast_path=spec.enable_fast_path,
        enable_tools=spec.enable_tools,
        enable_safety_gate=spec.enable_safety_gate,
        enable_skills=skill_enabled,
        enable_memory=(memory_store is not None),
        candidate_radius=spec.candidate_radius,
        sim_depth=spec.sim_depth,
        enable_forcing_proof=spec.enable_forcing_proof,
        preserve_memory_candidates=spec.preserve_memory_candidates,
        continuation_node_budget=effective_cont_budget,
        continuation_max_plies=spec.continuation_max_plies,
        candidate_analyzer=analyzer,
        enable_context_replay=spec.a_context_replay,
        enable_evidence_bound=spec.a_evidence_bound,
        enable_adaptive_budget=spec.a_adaptive,
        enhanced_perception=spec.a_perception,
        enhanced_lookahead=spec.a_lookahead,
    )
    engine.name = str(tag)

    rsi_kind = spec.rsi_policy_kind.strip().lower()
    rsi_meta: Dict[str, Any] = {"enabled": False, "kind": "none"}
    wrapped: Any = engine

    if rsi_kind == "defense-policy":
        policy_path = Path(spec.rsi_policy_path) if spec.rsi_policy_path else DEFAULT_DEFENSE_POLICY
        raw_policy = json.loads(policy_path.read_bytes())
        policy_dict = raw_policy["final"]["policy"] if "final" in raw_policy else raw_policy
        policy = DefensePolicy.from_dict(policy_dict)
        wrapped = DefenseEngine(engine, policy)
        wrapped.name = str(tag)
        rsi_meta = {
            "enabled": True,
            "kind": "defense-policy",
            "wrapper_class": "DefenseEngine",
            "policy_path": policy_path.relative_to(REPO_ROOT).as_posix()
            if policy_path.is_relative_to(REPO_ROOT)
            else policy_path.name,
            "policy_sha256": _sha256_file(policy_path),
        }
    elif rsi_kind == "proof-policy":
        if not spec.rsi_policy_path:
            raise ValueError("rsi_policy_kind='proof-policy' requires rsi_policy_path.")
        policy_path = Path(spec.rsi_policy_path)
        raw_policy = json.loads(policy_path.read_bytes())
        policy_dict = raw_policy["final"]["policy"] if isinstance(raw_policy, dict) and "final" in raw_policy else raw_policy
        proof_policy = ProofPolicy.from_dict(policy_dict)
        wrapped = ProofPolicyEngine(engine, proof_policy)
        wrapped.name = str(tag)
        rsi_meta = {
            "enabled": True,
            "kind": "proof-policy",
            "wrapper_class": "ProofPolicyEngine",
            "policy_path": policy_path.relative_to(REPO_ROOT).as_posix()
            if policy_path.is_relative_to(REPO_ROOT)
            else policy_path.name,
            "policy_sha256": _sha256_file(policy_path),
        }
    elif rsi_kind not in ("none", "", "off"):
        raise ValueError(f"Unsupported rsi_policy_kind {spec.rsi_policy_kind!r}.")

    manifest = {
        "preset": spec.preset,
        "agent_kind": kind,
        "entry_class": type(wrapped).__name__,
        "core_class": type(engine).__name__,
        "a_enhancements": {
            "context_replay": engine.enable_context_replay,
            "evidence_bound": engine.enable_evidence_bound,
            "perception": bool(engine.enhanced_perception),
            "lookahead": bool(engine.enhanced_lookahead),
            "adaptive": engine.enable_adaptive_budget,
        },
        "candidate_radius": engine.candidate_radius,
        "sim_depth": engine.sim_depth,
        "continuation_node_budget": engine.continuation_node_budget,
        "continuation_max_plies": engine.continuation_max_plies,
        "preserve_memory_candidates": engine.preserve_memory_candidates,
        "fast_path": engine.enable_fast_path,
        "safety_gate": engine.enable_safety_gate,
        "forcing_proof": engine.enable_forcing_proof,
        "skills": skill_meta,
        "memory": memory_meta,
        "external_tool": tool_meta,
        "rsi_policy": rsi_meta,
        "spec": asdict(spec),
    }
    return wrapped, manifest
