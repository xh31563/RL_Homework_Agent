"""Core AGE-Gomoku Agent Harness Engine.

Implements the full decision loop:
1. Perception (`build_board_context`) -> 2D highlighted ASCII + 1D rays + threats.
2. Fast-Path (0 API calls) -> empty-board center H8, immediate win, single forced block.
3. Dynamic Skill Injection (Member B `skill_router`) & Episodic Memory Hints (Member C `memory_store`).
4. 2-Call Counterfactual Reasoning Loop:
   - Call 1: Propose 2-3 candidate moves with tactical analysis.
   - Local Tool: `simulate_candidates` computes objective 2-3 ply counterfactual evidence.
   - Call 2: Select `final_move` with concise rationale from the evidence.
5. Safety Gate (`safety_gate_check`): Detects illegal moves or 1-ply / open-4 blunders and triggers
   up to 1 corrective LLM retry call.
"""
from __future__ import annotations

import json
import os
import time
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from src.common.board_utils import FastBoard, label
from src.common.schemas import BoardContext, MemoryHint, SkillInjection, TurnTrace
from src.core.forcing import prove_forcing_moves
from src.core.llm_client import LLMClient
from src.core.perception import build_board_context
from src.core.tools import check_skill_candidates, safety_gate_check, simulate_candidates

__author__ = "Member A (Core Engine & Tools)"

# Static prefix-cache-friendly system prompt (kept invariant across turns)
_SYSTEM_PROMPT = (
    "You are a master-level 15x15 Freestyle Gomoku player.\n"
    "Rules: Black (X) moves first, White (O) moves second. First player to form 5 or more "
    "stones in a row horizontally, vertically, or diagonally wins (no forbidden moves).\n"
    "Coordinates: Columns A-O (left to right), Rows 1-15 (top to bottom). A1 is top-left, H8 is center.\n"
    "Tactical priority hierarchy:\n"
    "1. Immediate 5-in-a-row win.\n"
    "2. Block opponent's immediate 5-in-a-row threat.\n"
    "3. Create an unstoppable Open Four (活四) or Double-Threat Fork (四三/双三) when safe.\n"
    "4. Block opponent's Open Three / Jump Three (to prevent opponent Open Four) or Fork points, "
    "unless you have a forcing Rush Four counter-attack.\n"
    "5. Seize initiative with Rush Fours, Open Threes, and central connected shapes.\n"
    "Always inspect all 4 directions (horizontal, vertical, main diagonal, anti-diagonal), "
    "including jump patterns (XXX.X, XX.XX, .XX.X.), and strictly follow the requested JSON format."
)


def _format_threat_brief(ctx: BoardContext) -> str:
    """Format compact objective threat coordinates for the LLM prompt."""
    t = ctx.threats
    lines = [
        f"Phase: {t.phase} | Heuristic Score (side={'X' if ctx.side == 1 else 'O'}): {t.heuristic_score}",
        f"- My immediate win moves: {t.my_win_moves or 'None'}",
        f"- Opponent immediate win moves: {t.opp_win_moves or 'None'}",
        f"- My open-4 creation points: {t.my_open_fours or 'None'}",
        f"- Opponent open-4 creation points (from opp open-3): {t.opp_open_fours or 'None'}",
        f"- My fork points (4-3 / 3-3 / 4-4): {t.my_fork_points or 'None'}",
        f"- Opponent fork points: {t.opp_fork_points or 'None'}",
        f"- My rush/jump-4 moves: {t.my_rush_fours[:8] or 'None'}",
        f"- Opponent rush/jump-4 moves: {t.opp_rush_fours[:8] or 'None'}",
        f"- My open/jump-3 moves: {t.my_open_threes[:8] or 'None'}",
        f"- Opponent open/jump-3 moves: {t.opp_open_threes[:8] or 'None'}",
    ]
    return "\n".join(lines)


def _build_call1_schema(ordered_candidates: List[str], propose_multiple: bool) -> Dict[str, Any]:
    """Construct JSON schema for Call 1 (proposal mode or direct single-call mode)."""
    if propose_multiple:
        max_k = min(3, max(1, len(ordered_candidates)))
        min_k = min(2, max_k)
        return {
            "type": "object",
            "properties": {
                "candidates": {
                    "type": "array",
                    "items": {"type": "string", "enum": ordered_candidates},
                    "minItems": min_k,
                    "maxItems": max_k,
                },
                "analysis": {"type": "string"},
            },
            "required": ["candidates", "analysis"],
            "additionalProperties": False,
        }
    return {
        "type": "object",
        "properties": {
            "final_move": {"type": "string", "enum": ordered_candidates},
            "rationale": {"type": "string"},
        },
        "required": ["final_move", "rationale"],
        "additionalProperties": False,
    }


def _build_final_schema(ordered_candidates: List[str]) -> Dict[str, Any]:
    """Construct JSON schema for Call 2 / Safety Retry."""
    return {
        "type": "object",
        "properties": {
            "final_move": {"type": "string", "enum": ordered_candidates},
            "rationale": {"type": "string"},
        },
        "required": ["final_move", "rationale"],
        "additionalProperties": False,
    }


class GomokuHarnessEngine:
    """API-first AGE-Gomoku Agent Harness coordinating perception, skills, memory, tools, and safety.

    核心 Agent Harness 引擎：
    - 兼容 FastBoard 与课程 Option2/ChessBoard
    - 支持消融开关：enable_fast_path / enable_tools / enable_safety_gate / enable_skills / enable_memory
    - 当 skill_router=None 或 memory_store=None 时平滑退化运行
    - 提供 `.make_play_game_callback()` 直接接入 Option2/game.py:play_game
    """

    def __init__(
        self,
        llm_client: LLMClient,
        skill_router: Optional[Any] = None,
        memory_store: Optional[Any] = None,
        enable_fast_path: bool = True,
        enable_tools: bool = True,
        enable_safety_gate: bool = True,
        enable_skills: bool = True,
        enable_memory: bool = True,
        candidate_radius: int = 2,
        sim_depth: int = 2,
        enable_forcing_proof: bool = False,
        enable_memory_validation: bool = True,
        enable_memory_final_context: bool = True,
        preserve_memory_candidates: bool = False,
        continuation_node_budget: int = 0,
        continuation_max_plies: int = 7,
        candidate_analyzer: Optional[Any] = None,
        enable_context_replay: Optional[bool] = None,
        enable_evidence_bound: Optional[bool] = None,
        enable_adaptive_budget: Optional[bool] = None,
        enhanced_perception: Optional[bool] = None,
        enhanced_lookahead: Optional[bool] = None,
    ) -> None:
        self.llm_client: LLMClient = llm_client
        self.skill_router: Optional[Any] = skill_router
        self.memory_store: Optional[Any] = memory_store
        self.enable_fast_path: bool = bool(enable_fast_path)
        self.enable_tools: bool = bool(enable_tools)
        self.enable_safety_gate: bool = bool(enable_safety_gate)
        self.enable_skills: bool = bool(enable_skills)
        self.enable_memory: bool = bool(enable_memory)
        self.candidate_radius: int = max(1, int(candidate_radius))
        self.sim_depth: int = max(1, min(3, int(sim_depth)))
        self.enable_forcing_proof = enable_forcing_proof
        self.enable_memory_validation = enable_memory_validation
        self.enable_memory_final_context = enable_memory_final_context
        self.preserve_memory_candidates = bool(preserve_memory_candidates)
        self.continuation_node_budget = max(0,int(continuation_node_budget))
        self.continuation_max_plies = max(3,int(continuation_max_plies))
        self.candidate_analyzer = candidate_analyzer
        # A: opt-in ablation switches; preserve the shared baseline by default.
        self.enable_context_replay = (
            os.getenv("GOMOKU_A_CONTEXT_REPLAY", "0").strip().lower()
            in {"1", "true", "yes", "on"}
            if enable_context_replay is None else bool(enable_context_replay)
        )
        self.enable_evidence_bound = (
            os.getenv("GOMOKU_A_EVIDENCE_BOUND", "0").strip().lower()
            in {"1", "true", "yes", "on"}
            if enable_evidence_bound is None else bool(enable_evidence_bound)
        )

        self.enable_adaptive_budget = (
            os.getenv("GOMOKU_A_ADAPTIVE", "0").strip().lower()
            in {"1", "true", "yes", "on"}
            if enable_adaptive_budget is None else bool(enable_adaptive_budget)
        )
        self.enhanced_perception: Optional[bool] = (
            None if enhanced_perception is None else bool(enhanced_perception)
        )
        self.enhanced_lookahead: Optional[bool] = (
            None if enhanced_lookahead is None else bool(enhanced_lookahead)
        )

        self.last_trace: Optional[TurnTrace] = None
        self.trace_history: List[TurnTrace] = []

    def reset_traces(self) -> None:
        """Clear accumulated turn traces between games."""
        self.last_trace = None
        self.trace_history = []

    def _query_skills(self, ctx: BoardContext, objective: str = "") -> Optional[SkillInjection]:
        """Safely invoke Member B's `skill_router` if enabled and attached."""
        if not self.enable_skills or self.skill_router is None:
            return None
        router = self.skill_router
        if objective and hasattr(router, "route_for_objective"):
            res = router.route_for_objective(ctx, objective)
        elif hasattr(router, "route"):
            res = router.route(ctx)
        elif hasattr(router, "select_skills"):
            res = router.select_skills(ctx)
        elif callable(router):
            res = router(ctx)
        else:
            return None
        if isinstance(res, SkillInjection):
            return res
        return None

    def _query_memory(self, ctx: BoardContext) -> Optional[MemoryHint]:
        """Safely invoke Member C's `memory_store` if enabled and attached."""
        if not self.enable_memory or self.memory_store is None:
            return None
        store = self.memory_store
        if self.enable_memory_validation and hasattr(store, "retrieve_verified"):
            res = store.retrieve_verified(ctx)
        elif hasattr(store, "retrieve"):
            res = store.retrieve(ctx)
        elif hasattr(store, "query"):
            res = store.query(ctx)
        elif callable(store):
            res = store(ctx)
        else:
            return None
        if isinstance(res, MemoryHint):
            return res
        return None

    def _try_fast_path(
        self,
        fb: FastBoard,
        ctx: BoardContext,
    ) -> Optional[Tuple[str, str, str]]:
        """Check 0-API-call deterministic fast-path situations.

        快速通道判定（0 API 调用）：
        1. 空盘开局 -> 中心天元 H8；
        2. 仅存在唯一合法候选 -> 直接落子；
        3. 存在己方一步成五胜点 -> 立即取胜；
        4. 存在唯一对手一步成五威胁点 -> 立即必堵。
        """
        cand_set = set(ctx.candidates)

        # 1. Empty board opening
        if not fb.moves:
            center_label = label((fb.size // 2, fb.size // 2))
            move = center_label if center_label in cand_set else ctx.candidates[0]
            return move, "opening_center", f"Fast-path opening at board center {move}."

        # 2. Single legal candidate
        if len(ctx.candidates) == 1:
            move = ctx.candidates[0]
            return move, "single_legal_option", f"Fast-path: only one legal option {move}."

        # 3. Immediate 5-in-a-row win
        my_wins = [m for m in ctx.threats.my_win_moves if m in cand_set]
        if my_wins:
            move = my_wins[0]
            return move, "immediate_win", f"Fast-path: immediate 5-in-a-row win at {move}."

        # 4. Single forced block against opponent 1-ply win
        opp_wins = [m for m in ctx.threats.opp_win_moves if m in cand_set]
        if len(opp_wins) == 1:
            move = opp_wins[0]
            return move, "single_forced_block", f"Fast-path: single forced block at {move}."

        return None

    def _build_call1_prompt(
        self,
        ctx: BoardContext,
        turn_num: int,
        skill_inj: Optional[SkillInjection],
        memory_hint: Optional[MemoryHint],
        propose_multiple: bool,
        objective: str = "",
        skill_hint: str = "",
        context_only: bool = False,
    ) -> str:
        """Assemble Call 1 user prompt with 2D board, 1D rays, threats, skills, and memory."""
        side_str = "X (Black)" if ctx.side == 1 else "O (White)"
        sections: List[str] = [
            f"Turn {turn_num} | Side to move: {side_str} | Last move: {ctx.last_move or 'None'}",
            f"Board (2D ASCII, [X]/[O] highlights last move):\n{ctx.board_ascii}",
            f"4-Direction 1D Ray Views:\n{ctx.ray_views}",
            f"Objective Threat Summary:\n{_format_threat_brief(ctx)}",
        ]
        if skill_inj and skill_inj.prompt_text.strip():
            sections.append(f"Relevant Tactical Skills ({', '.join(skill_inj.selected_ids)}):\n{skill_inj.prompt_text.strip()}")
        if memory_hint and memory_hint.prompt_text.strip():
            sections.append(f"Episodic Memory Warnings ({', '.join(memory_hint.matched_case_ids)}):\n{memory_hint.prompt_text.strip()}")

        sections.append(f"Prioritized Focus Candidates: {', '.join(ctx.focus_candidates)}")
        sections.append(f"All Legal Candidates: {', '.join(ctx.candidates)}")
        if objective:
            sections.append(f"Puzzle objective: {objective}")
        if skill_hint:
            sections.append(skill_hint)

        if context_only:
            return "\n\n".join(sections)

        if propose_multiple:
            sections.append(
                'Task (Step 1 - Candidate Proposal): Propose 2 to 3 distinct legal candidate moves '
                'to test with our local counterfactual simulator. Output JSON strictly as '
                '{"candidates": ["M1", "M2", ...], "analysis": "brief tactical reasoning"}.'
            )
        else:
            sections.append(
                'Task: Choose the strongest legal move now. Output JSON strictly as '
                '{"final_move": "M1", "rationale": "brief tactical reasoning"}.'
            )
        return "\n\n".join(sections)

    def _build_call2_prompt(
        self,
        ctx: BoardContext,
        turn_num: int,
        proposed_moves: List[str],
        analysis: str,
        sim_table: Dict[str, Dict[str, Any]],
        forcing_proofs: Optional[Dict[str, List[str]]] = None,
        objective: str = "",
        skill_hint: str = "",
        memory_hint: Optional[MemoryHint] = None,
        review_only: bool = False,
        effective_depth: Optional[int] = None,
    ) -> str:
        """Assemble Call 2 user prompt with objective counterfactual simulation evidence."""
        side_str = "X (Black)" if ctx.side == 1 else "O (White)"
        sim_json = json.dumps(sim_table, ensure_ascii=False, indent=2)
        objective_text = f"Puzzle objective: {objective}\n\n" if objective else ""
        skill_text = f"{skill_hint}\n\n" if skill_hint else ""
        memory_text = ""
        if memory_hint and memory_hint.matched_case_ids and memory_hint.prompt_text.strip():
            memory_text = (
                "Transferred memory for the final decision (bounded evidence, not a forced move):\n"
                + memory_hint.prompt_text.strip() + "\n\n"
            )
        proof_text = ""
        plan_instruction = (
            "Compare preserved baseline candidates with added memory alternatives. "
            "Inspect reply_branches and my_best_followup after meaningful opponent blocks/counterattacks. "
            "More branches or a historical analogy alone does not establish a better move. "
            "A verified forcing win outranks a merely flexible-looking position. "
        ) if self.preserve_memory_candidates else ""
        if forcing_proofs:
            proof_text = (
                "Verified forced wins (alternating line, shortest first): "
                + json.dumps(forcing_proofs, ensure_ascii=False)
                + ". Prefer a shortest verified win over a heuristic score.\n\n"
            )
        analyzer_guidance = (
            "Analysis tool interpretation: " + self.candidate_analyzer.guidance + "\n\n"
            if self.candidate_analyzer is not None else ""
        )
        evidence_label = (
            "Candidate Analysis Evidence (depth and budget are recorded per candidate)"
            if self.candidate_analyzer is not None
            else f"Objective Counterfactual Simulation Evidence (depth={effective_depth if effective_depth is not None else self.sim_depth})"
        )
        candidate_text = (
            f"Reviewed candidates (only permitted final choices): {', '.join(proposed_moves)}\n\n"
            if review_only else
            f"Prioritized Focus Candidates: {', '.join(ctx.focus_candidates)}\n"
            f"All Legal Candidates: {', '.join(ctx.candidates)}\n\n"
        )
        choice_instruction = (
            "Choose only a reviewed candidate from the simulation table. "
            if review_only else
            "Choose one of the analyzed candidates; explain if all appear losing. "
            if self.candidate_analyzer is not None else
            "You may pick from your proposed candidates or another legal candidate if all proposed moves proved unsafe. "
        )
        return (
            f"Turn {turn_num} | Side to move: {side_str} | Last move: {ctx.last_move or 'None'} | Phase: {ctx.threats.phase}\n\n"
            f"Your Step-1 proposed candidates: {proposed_moves}\n"
            f"Your Step-1 analysis: {analysis}\n\n"
            f"{proof_text}"
            f"{objective_text}"
            f"{skill_text}"
            f"{memory_text}"
            f"{analyzer_guidance}"
            f"{evidence_label}:\n{sim_json}\n\n"
            f"{candidate_text}"
            "Task (Step 2 - Final Decision): Weigh the objective simulation evidence above "
            f"{plan_instruction}"
            "(paying close attention to opp_immediate_wins, opp_reply_wins, opp_reply_creates_unstoppable, "
            "creates_unstoppable_open_four, creates_fork, and score_delta). "
            f"{choice_instruction}"
            'Output JSON strictly as {"final_move": "M1", "rationale": "concise justification"}.'
        )

    def _build_safety_retry_prompt(
        self,
        ctx: BoardContext,
        rejected_move: str,
        safety_reason: str,
        fallback_sim: Optional[Dict[str, Dict[str, Any]]],
        objective: str = "",
    ) -> str:
        """Assemble corrective prompt when the local safety gate rejects the proposed final move."""
        side_str = "X (Black)" if ctx.side == 1 else "O (White)"
        parts = [
            f"SAFETY GATE REJECTION | Side: {side_str} | Rejected move: {rejected_move}",
            f"Reason: {safety_reason}",
            f"Objective Threat Summary:\n{_format_threat_brief(ctx)}",
            f"Prioritized Focus Candidates: {', '.join(ctx.focus_candidates)}",
        ]
        if fallback_sim:
            parts.append(
                "Counterfactual Evidence for Top Defensive/Tactical Candidates:\n"
                + json.dumps(fallback_sim, ensure_ascii=False, indent=2)
            )
        if objective:
            parts.append(f"Puzzle objective: {objective}")
        parts.append(
            "Task (Safety Correction): Choose a SAFE legal move that resolves the tactical danger above. "
            'Output JSON strictly as {"final_move": "M1", "rationale": "safety-verified justification"}.'
        )
        return "\n\n".join(parts)

    def _normalize_move(self, raw: Any, valid_set: Set[str]) -> Optional[str]:
        if not isinstance(raw, str):
            return None
        mv = raw.strip().upper()
        return mv if mv in valid_set else None

    def choose_move(
        self,
        board: object,
        options: Optional[List[str]] = None,
        *,
        objective: str = "",
    ) -> Tuple[str, TurnTrace]:
        """Select a legal move and return `(move_label, TurnTrace)`.

        完整单步决策入口：接收 FastBoard 或 Option2/ChessBoard，返回 `(坐标字符串, TurnTrace)`。
        """
        t0 = time.perf_counter()
        fb = board if isinstance(board, FastBoard) else FastBoard.from_chessboard(board)
        ctx = build_board_context(
            fb,
            allowed_options=options,
            radius=self.candidate_radius,
            enhanced_perception=self.enhanced_perception,
        )

        if not ctx.candidates:
            raise ValueError("No legal moves available on the board.")

        turn_num = len(fb.moves) + 1
        side_char = "X" if fb.now_playing == 1 else "O"

        trace = TurnTrace(
            turn=turn_num,
            side=side_char,
            board_ascii=ctx.board_ascii,
            last_opponent_move=ctx.last_move,
            phase=ctx.threats.phase,
            heuristic_score=ctx.threats.heuristic_score,
            threats_summary=ctx.threats.to_dict(),
            ray_views=ctx.ray_views,
        )

        # 1. Deterministic 0-API-call Fast-Path
        if self.enable_fast_path:
            fp = self._try_fast_path(fb, ctx)
            if fp is not None:
                move, fp_tag, fp_rationale = fp
                trace.fast_path = fp_tag
                trace.final_move = move
                trace.rationale = fp_rationale
                trace.latency_ms = int((time.perf_counter() - t0) * 1000)
                self.last_trace = trace
                self.trace_history.append(trace)
                return move, trace

        # 2. Dynamic Skill Routing & Episodic Memory Retrieval
        skill_inj = self._query_skills(ctx, objective)
        if skill_inj is not None:
            trace.active_skills = list(skill_inj.selected_ids)
            trace.skill_routing_reason = skill_inj.routing_reason

        memory_hint = self._query_memory(ctx)
        if memory_hint is not None:
            trace.memory_hits = list(memory_hint.matched_case_ids)
            trace.memory_warnings = list(memory_hint.mapped_warnings)

        # Order legal candidates so focus_candidates appear first
        focus_set = set(ctx.focus_candidates)
        ordered_legal = list(ctx.focus_candidates) + [
            m for m in ctx.candidates if m not in focus_set
        ]
        cand_set = set(ordered_legal)
        skill_facts, shortlist, skill_hint = {}, [], ""
        if skill_inj and skill_inj.candidate_checks and self.enable_tools:
            trace.skill_candidate_checks = list(skill_inj.candidate_checks)
            skill_facts, shortlist = check_skill_candidates(fb, ordered_legal, trace.skill_candidate_checks)
            trace.skill_checked_candidates = shortlist[:4]
            examples = {m: skill_facts[m] for m in trace.skill_checked_candidates}
            if examples:
                skill_hint = ("Skill checks found the following legal alternatives. Compare their verified axes, "
                              "fork points and forcing replies before comparing heuristic scores: "
                              + json.dumps(examples, ensure_ascii=False))
                if objective:
                    skill_hint += (" Reject a candidate that fails the stated objective. "
                                   "Use the heuristic score to break ties between qualifying moves.")

        # 3. Call 1 (Candidate proposal if tools enabled, else direct move choice)
        if self.enable_forcing_proof and self.enable_tools:
            trace.forcing_proofs = prove_forcing_moves(
                [label(position) for position in fb.moves], ordered_legal,
            )
        if (self.enable_adaptive_budget and self.enable_fast_path
                and not objective and trace.forcing_proofs):
            verified = [m for m in trace.forcing_proofs if m in cand_set
                        and trace.forcing_proofs[m]]
            if verified:
                move = min(verified, key=lambda m: (len(trace.forcing_proofs[m]), m))
                trace.fast_path = "adaptive_verified_forcing"
                trace.final_move = move
                trace.rationale = "Adaptive 0-call: reuse verified forcing proof: " + " ".join(trace.forcing_proofs[move])
                trace.latency_ms = int((time.perf_counter() - t0) * 1000)
                self.last_trace = trace
                self.trace_history.append(trace)
                return move, trace
        call1_prompt = self._build_call1_prompt(
            ctx=ctx,
            turn_num=turn_num,
            skill_inj=skill_inj,
            memory_hint=None if self.preserve_memory_candidates else memory_hint,
            propose_multiple=self.enable_tools,
            objective=objective,
            skill_hint=skill_hint,
        )
        call1_schema = _build_call1_schema(ordered_legal, propose_multiple=self.enable_tools)
        call1_resp, u1 = self.llm_client.chat_json(
            system_prompt=_SYSTEM_PROMPT,
            user_prompt=call1_prompt,
            schema=call1_schema,
            use_reflect_model=False,
            temperature=0.0,
        )
        trace.api_calls += 1
        trace.prompt_tokens += u1.get("prompt_tokens", 0)
        trace.completion_tokens += u1.get("completion_tokens", 0)
        trace.token_usage_estimated = bool(u1.get("token_usage_estimated"))

        final_move: Optional[str] = None
        rationale: str = ""

        if self.enable_tools:
            raw_cands = call1_resp.get("candidates", [])
            if isinstance(raw_cands, str):
                raw_cands = [raw_cands]
            proposed: List[str] = []
            if isinstance(raw_cands, list):
                for item in raw_cands:
                    norm = self._normalize_move(item, cand_set)
                    if norm and norm not in proposed:
                        proposed.append(norm)
                    if len(proposed) >= 3:
                        break
            trace.model_proposed_moves = list(proposed)
            if objective and shortlist and not any(move in shortlist for move in proposed):
                proposed = proposed[:2] + shortlist[:1]
            # Fill out the alternative candidates available for local simulation.
            min_sim_count = min(3, len(ordered_legal))
            for fallback_m in ordered_legal:
                if len(proposed) >= min_sim_count:
                    break
                if fallback_m not in proposed:
                    proposed.append(fallback_m)

            # Evidence-bound review: preserve the model's proposals, then add
            # a verified tactical alternative if every proposal fails the gate.
            # The gate is a bounded heuristic verifier, not a general win solver.
            if self.enable_evidence_bound:
                if trace.forcing_proofs:
                    proof_move = min(
                        trace.forcing_proofs,
                        key=lambda m: (len(trace.forcing_proofs[m]), m),
                    )
                    if proof_move not in proposed:
                        proposed.append(proof_move)
                if self.enable_safety_gate and not any(
                    safety_gate_check(fb, m)[0] for m in proposed
                ):
                    safe_alternative = self._find_safe_fallback(fb, ordered_legal)
                    if safe_alternative is not None and safe_alternative not in proposed:
                        proposed.append(safe_alternative)

            trace.proposed_moves = list(proposed)
            trace.baseline_candidates = list(proposed)
            if self.preserve_memory_candidates:
                # First request is memory-free in both arms; never evict its candidates.
                supplements = memory_hint.suggested_moves if memory_hint else []
                for candidate in supplements:
                    if candidate in cand_set and candidate not in proposed:
                        proposed.append(candidate)
                        trace.memory_added_candidates.append(candidate)
                    if len(proposed)>=5:
                        break
                for candidate in ordered_legal:
                    if len(proposed)>=min(5,len(ordered_legal)):
                        break
                    if candidate not in proposed:
                        proposed.append(candidate)
                trace.proposed_moves = list(proposed)
            proposed = self._prepare_review_candidates(fb, proposed, ordered_legal, objective)
            trace.proposed_moves = list(proposed)
            step1_analysis = str(call1_resp.get("analysis", "")).strip()

            # 4. Local Counterfactual Simulation (Anti-Puppet objective evidence)
            adaptive = (self.enable_adaptive_budget and not objective
                        and self.enable_safety_gate)
            quiet = self._adaptive_quiet(ctx)
            effective_depth = 3 if adaptive else self.sim_depth
            if self.candidate_analyzer is not None:
                sim_table = self.candidate_analyzer(fb, proposed)
                trace.simulation_budget = dict(self.candidate_analyzer.last_budget)
                trace.tool_records = dict(self.candidate_analyzer.last_records)
            else:
                sim_kwargs = {"include_branches": True} if self.preserve_memory_candidates else {}
                if adaptive:
                    sim_kwargs["enhanced_lookahead"] = True
                elif self.enhanced_lookahead is not None:
                    sim_kwargs["enhanced_lookahead"] = self.enhanced_lookahead
                sim_table = simulate_candidates(fb, proposed, depth=effective_depth, **sim_kwargs)
            if self.preserve_memory_candidates:
                if self.continuation_node_budget:
                    from src.core.continuations import extend_candidates
                    extension=extend_candidates(fb,proposed,node_budget=self.continuation_node_budget,
                                                max_total_plies=self.continuation_max_plies)
                    for candidate,facts in extension.items():
                        sim_table[candidate]['extended_continuation']=facts
                trace.simulation_budget.update({'candidate_limit':5,'depth':effective_depth,
                                           'opponent_reply_limit':4,'my_followup_limit':3,
                                           'actual_candidates':len(proposed)})
                if self.continuation_node_budget:
                    trace.simulation_budget.update({'extra_node_cap_per_candidate':self.continuation_node_budget,
                                                     'requested_total_plies':self.continuation_max_plies})
                if memory_hint and hasattr(self.memory_store,'validate_with_simulation'):
                    memory_hint = self.memory_store.validate_with_simulation(memory_hint,sim_table)
                    trace.memory_plan_evidence = memory_hint.plans
                    trace.memory_warnings = list(memory_hint.mapped_warnings)
                    trace.memory_hits = list(memory_hint.matched_case_ids)
                    accepted_mem_moves = set(memory_hint.suggested_moves or [])
                    baseline_set = set(trace.baseline_candidates)
                    rejected_added = [
                        m for m in trace.memory_added_candidates
                        if m not in accepted_mem_moves and m not in baseline_set
                    ]
                    if rejected_added:
                        rejected_set = set(rejected_added)
                        proposed = [m for m in proposed if m not in rejected_set]
                        for m in rejected_added:
                            sim_table.pop(m, None)
                        trace.memory_added_candidates = [
                            m for m in trace.memory_added_candidates if m not in rejected_set
                        ]
                        trace.proposed_moves = list(proposed)
                        trace.simulation_budget["rejected_memory_candidates"] = list(rejected_added)
                        trace.simulation_budget["actual_candidates"] = len(proposed)
            for move in proposed:
                if move in skill_facts:
                    sim_table[move]["skill_checks"] = skill_facts[move]
            trace.simulation_table = sim_table

            # A: stop after one model call only when bounded evidence agrees
            # with its first proposal. This is a heuristic, not a win proof.
            pending_memory_review = (self.preserve_memory_candidates and self.enable_memory_final_context
                                     and memory_hint is not None and bool(memory_hint.prompt_text.strip()))
            if (adaptive and quiet and not trace.forcing_proofs
                    and not trace.memory_warnings and not trace.skill_candidate_checks
                    and not pending_memory_review):
                accepted = self._adaptive_accept(fb, trace.model_proposed_moves, proposed, sim_table)
                if accepted is not None:
                    trace.model_selected_move = accepted
                    trace.final_move = accepted
                    trace.rationale = "Adaptive 1-call: first proposal agrees with safe depth-2/3 sampled ranking."
                    trace.latency_ms = int((time.perf_counter() - t0) * 1000)
                    self.last_trace = trace
                    self.trace_history.append(trace)
                    return accepted, trace

            # 5. Call 2: Final Move Selection from Simulation Evidence
            call2_prompt = self._build_call2_prompt(
                ctx=ctx,
                turn_num=turn_num,
                proposed_moves=proposed,
                analysis=step1_analysis,
                sim_table=sim_table,
                forcing_proofs=trace.forcing_proofs,
                objective=objective,
                skill_hint=skill_hint,
                memory_hint=memory_hint if self.enable_memory_final_context else None,
                review_only=self.enable_evidence_bound,
                effective_depth=effective_depth,
            )
            if self.enable_context_replay and (not adaptive or not quiet or skill_inj is not None or memory_hint is not None):
                # Replay state and plugin knowledge, not the old proposal task.
                # Avoid duplicating memory_hint.prompt_text here because _build_call2_prompt
                # already injects the validated final-decision memory block once.
                shared_context = self._build_call1_prompt(
                    ctx=ctx, turn_num=turn_num,
                    skill_inj=skill_inj, memory_hint=None,
                    propose_multiple=True, objective=objective,
                    skill_hint="", context_only=True,
                )
                call2_prompt = "Shared decision context:\n" + shared_context + "\n\n" + call2_prompt

            review_options = self._review_options(proposed, ordered_legal)
            if self.enable_evidence_bound:
                permitted = set(review_options)
                review_options = [move for move in proposed if move in permitted]
            call2_schema = _build_final_schema(review_options)
            call2_resp, u2 = self.llm_client.chat_json(
                system_prompt=_SYSTEM_PROMPT,
                user_prompt=call2_prompt,
                schema=call2_schema,
                use_reflect_model=False,
                temperature=0.0,
            )
            trace.api_calls += 1
            trace.prompt_tokens += u2.get("prompt_tokens", 0)
            trace.completion_tokens += u2.get("completion_tokens", 0)
            trace.token_usage_estimated |= bool(u2.get("token_usage_estimated"))

            raw_final = call2_resp.get("final_move") or call2_resp.get("move")
            trace.model_selected_move = self._normalize_move(raw_final, cand_set)
            final_move = self._normalize_move(raw_final, set(review_options))
            rationale = str(call2_resp.get("rationale", "")).strip()
            if final_move is None:
                if self.enable_evidence_bound:
                    # Enforce review membership locally even without JSON schema.
                    # Keep the model's original legal choice in the trace.
                    fallback = (
                        self._find_safe_fallback(fb, review_options)
                        if self.enable_safety_gate else None
                    )
                    final_move = fallback or proposed[0]
                    rationale = (
                        f"Evidence-bound fallback to {final_move}: "
                        f"model choice {raw_final!r} was not a reviewed legal candidate."
                    )
                else:
                    final_move = proposed[0]
                    rationale = rationale or f"Fallback to first legal proposed candidate {final_move}."
        else:
            final_move = self._normalize_move(
                call1_resp.get("final_move") or call1_resp.get("move"),
                cand_set,
            )
            trace.model_selected_move = final_move
            rationale = str(call1_resp.get("rationale") or call1_resp.get("analysis") or "").strip()
            if final_move is None:
                final_move = ordered_legal[0]
                rationale = rationale or f"Fallback to top focus candidate {final_move}."

        # 6. Local Safety Gate Verification (up to 1 corrective LLM retry)
        if trace.forcing_proofs:
            proven_move = min(trace.forcing_proofs, key=lambda move: (len(trace.forcing_proofs[move]), move))
            proof_length = len(trace.forcing_proofs[proven_move])
            if len(trace.forcing_proofs.get(final_move, ())) != proof_length:
                trace.forcing_guard_move = proven_move
                final_move = proven_move
                rationale = f"Verified a forced win in {proof_length} plies: " + " ".join(trace.forcing_proofs[proven_move])
        elif self.enable_safety_gate:
            is_safe, reason = safety_gate_check(fb, final_move)
            if not is_safe:
                trace.safety_retried = True
                trace.safety_reason = reason

                # Build targeted simulation evidence for top defensive focus candidates
                retry_sim: Optional[Dict[str, Dict[str, Any]]] = None
                if self.enable_tools:
                    defensive_probe = [m for m in ordered_legal[:4] if m != final_move][:3]
                    if defensive_probe:
                        retry_kwargs = (
                            {"enhanced_lookahead": self.enhanced_lookahead}
                            if self.enhanced_lookahead is not None
                            else {}
                        )
                        retry_sim = simulate_candidates(
                            fb, defensive_probe, depth=self.sim_depth, **retry_kwargs
                        )

                retry_prompt = self._build_safety_retry_prompt(
                    ctx=ctx,
                    rejected_move=final_move,
                    safety_reason=reason,
                    fallback_sim=retry_sim,
                    objective=objective,
                )
                retry_schema = _build_final_schema(ordered_legal)
                retry_resp, u3 = self.llm_client.chat_json(
                    system_prompt=_SYSTEM_PROMPT,
                    user_prompt=retry_prompt,
                    schema=retry_schema,
                    use_reflect_model=False,
                    temperature=0.0,
                )
                trace.api_calls += 1
                trace.prompt_tokens += u3.get("prompt_tokens", 0)
                trace.completion_tokens += u3.get("completion_tokens", 0)
                trace.token_usage_estimated |= bool(u3.get("token_usage_estimated"))

                retry_move = self._normalize_move(
                    retry_resp.get("final_move") or retry_resp.get("move"),
                    cand_set,
                )
                retry_rationale = str(retry_resp.get("rationale", "")).strip()

                if retry_move is not None:
                    retry_safe, _ = safety_gate_check(fb, retry_move)
                    if retry_safe:
                        final_move = retry_move
                        rationale = retry_rationale or f"Safety-corrected move {final_move}."
                    else:
                        # Last-resort safety shield if retry ALSO failed the safety gate
                        shield_move = self._find_safe_fallback(fb, ordered_legal)
                        if shield_move is not None:
                            final_move = shield_move
                            rationale = (
                                f"Safety-gate fallback to {shield_move} after retry ({retry_move}) "
                                f"remained unsafe ({reason})."
                            )
                        else:
                            final_move = retry_move
                            rationale = retry_rationale or rationale
                else:
                    shield_move = self._find_safe_fallback(fb, ordered_legal)
                    if shield_move is not None:
                        final_move = shield_move
                        rationale = f"Safety-gate fallback to {shield_move} ({reason})."

        trace.final_move = final_move
        trace.rationale = rationale
        trace.latency_ms = int((time.perf_counter() - t0) * 1000)
        self.last_trace = trace
        self.trace_history.append(trace)
        return final_move, trace

    def _prepare_review_candidates(self, board, proposed, options, objective):
        """Integration hook; the unwrapped engine preserves its existing policy."""
        return list(proposed)

    def _review_options(self, proposed, ordered_legal):
        return proposed if self.candidate_analyzer is not None else ordered_legal

    def choose_move_for_objective(self, board, options, objective):
        return self.choose_move(board, options, objective=objective)

    @staticmethod
    def _adaptive_quiet(ctx: BoardContext) -> bool:
        t = ctx.threats
        return not any((t.my_win_moves, t.opp_win_moves, t.my_open_fours,
                        t.opp_open_fours, t.my_fork_points, t.opp_fork_points,
                        t.my_rush_fours, t.opp_rush_fours,
                        t.my_open_threes, t.opp_open_threes))

    def _adaptive_accept(self, fb, original, proposed, deep):
        """Conservative early exit; a sampled score is not a calibrated confidence."""
        if len(original) < 2 or len(proposed) < 2:
            return None
        first = original[0]
        def safe_row(row):
            return (row.get("legal") and not row.get("opp_immediate_wins")
                    and not row.get("opp_open_four_threats")
                    and not row.get("opp_reply_wins")
                    and not row.get("opp_reply_creates_unstoppable")
                    and not row.get("opp_reply_creates_fork")
                    and not row.get("a_lookahead", {}).get("dangerous_replies"))
        shallow = simulate_candidates(fb, proposed, depth=2, enhanced_lookahead=True)
        for table in (shallow, deep):
            if not all(table.get(m, {}).get("legal") for m in proposed):
                return None
            if any(table[m].get("immediate_win") or table[m].get("creates_unstoppable_open_four")
                   for m in proposed if m != first):
                return None
            if not safe_row(table[first]):
                return None
            # Depth-three evidence must expose all *sampled* branches.
            if table is deep and not table[first].get("a_lookahead", {}).get("reply_nodes"):
                return None
            others = [table[m]["score_delta"] for m in proposed if m != first]
            if table[first]["score_delta"] - max(others) < 500:
                return None
        return first if safety_gate_check(fb, first)[0] else None

    def _find_safe_fallback(
        self,
        fb: FastBoard,
        ordered_legal: List[str],
    ) -> Optional[str]:
        """Find the first legal candidate passing `safety_gate_check`."""
        for mv in ordered_legal:
            ok, _ = safety_gate_check(fb, mv)
            if ok:
                return mv
        return None

    def make_play_game_callback(self) -> Callable[[object, Optional[List[str]]], str]:
        """Return a `(board, options) -> str` callback compatible with `Option2/game.py:play_game`.

        返回一个可直接传入 `Option2/game.py:play_game(choose_move)` 的回调函数。
        """

        def _choose_move_callback(
            board: object,
            options: Optional[List[str]] = None,
        ) -> str:
            move, _ = self.choose_move(board, options)
            return move

        return _choose_move_callback
