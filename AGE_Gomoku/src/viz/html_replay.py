"""Self-contained interactive HTML5 replay generator for AGE-Gomoku.

将一局五子棋对弈记录（GameRecord）导出为单个无外部依赖的交互式 HTML 复盘页面：
- 15x15 交互棋盘（支持步进、自动播放、拖动进度条、键盘左右键、候选走法高亮与胜势五连高亮）
- 侧边决策透视面板（局势阶段、评估分、动态挂载 Skill、对称记忆库预警、多步推演对比表、安全闸门拦截记录与 Token/延迟统计）
"""
from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any, Dict

from src.common.schemas import GameRecord

__author__ = "Member D (Arena, RSI Evolution & Visualization)"


def _safe_json_for_script(obj: Any) -> str:
    """Serialize JSON safely for inline <script> embedding."""
    raw = json.dumps(obj, ensure_ascii=False)
    return raw.replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def _compute_summary_stats(record: GameRecord) -> Dict[str, Any]:
    """Aggregate match-level telemetry for the replay header."""
    total_api_calls = sum(t.api_calls for t in record.turns)
    total_prompt_tokens = sum(t.prompt_tokens for t in record.turns)
    total_completion_tokens = sum(t.completion_tokens for t in record.turns)
    latencies = [t.latency_ms for t in record.turns if t.latency_ms > 0]
    avg_latency_ms = round(sum(latencies) / len(latencies), 1) if latencies else 0.0
    safety_retries = sum(1 for t in record.turns if t.safety_retried)
    memory_hits_turns = sum(1 for t in record.turns if t.memory_hits)
    fast_path_turns = sum(1 for t in record.turns if t.fast_path)
    return {
        "total_api_calls": total_api_calls,
        "total_prompt_tokens": total_prompt_tokens,
        "total_completion_tokens": total_completion_tokens,
        "total_tokens": total_prompt_tokens + total_completion_tokens,
        "avg_latency_ms": avg_latency_ms,
        "safety_retries": safety_retries,
        "memory_hits_turns": memory_hits_turns,
        "fast_path_turns": fast_path_turns,
    }


def export_game_html(record: GameRecord, output_html_path: str) -> str:
    """Export a GameRecord into a standalone interactive HTML replay page.

    Args:
        record: Completed (or partial) GameRecord containing moves and TurnTraces.
        output_html_path: Destination file path for the generated .html file.

    Returns:
        Absolute string path of the written HTML file.
    """
    out_path = Path(output_html_path).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    payload = record.to_dict()
    payload["summary_stats"] = _compute_summary_stats(record)
    json_blob = _safe_json_for_script(payload)

    winner_label = {1: "Black (X) Wins", -1: "White (O) Wins", 0: "Draw"}.get(
        record.winner, "Unknown"
    )
    title_text = html.escape(
        f"AGE-Gomoku Replay | {record.game_id} | {record.black_agent} vs {record.white_agent}"
    )
    black_esc = html.escape(record.black_agent)
    white_esc = html.escape(record.white_agent)
    gid_esc = html.escape(record.game_id)

    html_doc = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>{title_text}</title>
<style>
  :root {{
    --bg: #0f172a;
    --panel: #1e293b;
    --panel-alt: #162033;
    --border: #334155;
    --text: #e2e8f0;
    --muted: #94a3b8;
    --accent: #38bdf8;
    --green: #22c55e;
    --amber: #f59e0b;
    --red: #ef4444;
    --purple: #a78bfa;
    --wood-1: #e4b77d;
    --wood-2: #d29c5a;
    --line: #5b3b1e;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
    background: var(--bg);
    color: var(--text);
    line-height: 1.45;
  }}
  header {{
    background: linear-gradient(90deg, #0b1220, #16233b);
    border-bottom: 1px solid var(--border);
    padding: 12px 20px;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
  }}
  .brand {{
    display: flex;
    align-items: center;
    gap: 10px;
  }}
  .brand h1 {{
    margin: 0;
    font-size: 18px;
    letter-spacing: 0.4px;
    color: #f8fafc;
  }}
  .badge {{
    display: inline-flex;
    align-items: center;
    padding: 2px 9px;
    border-radius: 999px;
    font-size: 12px;
    font-weight: 600;
    border: 1px solid transparent;
  }}
  .badge-win-black {{ background: rgba(56,189,248,0.16); color: #7dd3fc; border-color: rgba(56,189,248,0.4); }}
  .badge-win-white {{ background: rgba(167,139,250,0.16); color: #c4b5fd; border-color: rgba(167,139,250,0.4); }}
  .badge-draw {{ background: rgba(148,163,184,0.16); color: #cbd5e1; border-color: rgba(148,163,184,0.4); }}
  .badge-amber {{ background: rgba(245,158,11,0.15); color: #fcd34d; border-color: rgba(245,158,11,0.4); }}
  .badge-red {{ background: rgba(239,68,68,0.18); color: #fca5a5; border-color: rgba(239,68,68,0.45); }}
  .badge-green {{ background: rgba(34,197,94,0.16); color: #86efac; border-color: rgba(34,197,94,0.4); }}
  .badge-skill {{ background: rgba(56,189,248,0.14); color: #bae6fd; border-color: rgba(56,189,248,0.35); margin: 2px 4px 2px 0; }}
  .match-meta {{
    display: flex;
    flex-wrap: wrap;
    gap: 14px;
    font-size: 13px;
    color: var(--muted);
  }}
  .match-meta strong {{ color: #f1f5f9; }}
  .main-grid {{
    display: grid;
    grid-template-columns: minmax(440px, 600px) 1fr;
    gap: 16px;
    padding: 16px 20px 24px;
    max-width: 1480px;
    margin: 0 auto;
  }}
  @media (max-width: 1024px) {{
    .main-grid {{ grid-template-columns: 1fr; }}
  }}
  .card {{
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 14px;
    box-shadow: 0 8px 24px rgba(0,0,0,0.28);
  }}
  .board-wrap {{
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 12px;
  }}
  canvas#board {{
    width: 100%;
    max-width: 560px;
    aspect-ratio: 1 / 1;
    border-radius: 10px;
    box-shadow: 0 10px 26px rgba(0,0,0,0.45);
    background: var(--wood-1);
    cursor: pointer;
  }}
  .controls {{
    width: 100%;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }}
  .btn-row {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: center;
    gap: 8px;
  }}
  button {{
    background: #273549;
    color: var(--text);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 6px 12px;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
    transition: background 0.15s, border-color 0.15s;
  }}
  button:hover {{ background: #334155; border-color: var(--accent); }}
  button.primary {{ background: #0284c7; border-color: #38bdf8; color: #fff; }}
  button.primary:hover {{ background: #0369a1; }}
  .slider-row {{
    display: flex;
    align-items: center;
    gap: 10px;
    font-size: 13px;
    color: var(--muted);
  }}
  input[type=range] {{ flex: 1; accent-color: var(--accent); }}
  .legend {{
    display: flex;
    flex-wrap: wrap;
    gap: 12px;
    justify-content: center;
    font-size: 12px;
    color: var(--muted);
  }}
  .legend span {{ display: inline-flex; align-items: center; gap: 5px; }}
  .dot {{ width: 10px; height: 10px; border-radius: 50%; display: inline-block; }}
  .side-panel {{
    display: flex;
    flex-direction: column;
    gap: 12px;
  }}
  .turn-header {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    border-bottom: 1px solid var(--border);
    padding-bottom: 10px;
  }}
  .turn-title {{
    font-size: 17px;
    font-weight: 700;
    color: #f8fafc;
  }}
  .section-label {{
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: 0.7px;
    color: var(--muted);
    margin-bottom: 5px;
    font-weight: 700;
  }}
  .sub-box {{
    background: var(--panel-alt);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 10px 12px;
  }}
  .kv-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(125px, 1fr));
    gap: 8px;
  }}
  .kv-item {{
    background: #0f172a;
    border: 1px solid #263449;
    border-radius: 8px;
    padding: 8px 10px;
  }}
  .kv-item .k {{ font-size: 11px; color: var(--muted); }}
  .kv-item .v {{ font-size: 15px; font-weight: 700; color: #f8fafc; margin-top: 2px; }}
  .warn-box {{
    background: rgba(245, 158, 11, 0.1);
    border: 1px solid rgba(245, 158, 11, 0.4);
    border-radius: 8px;
    padding: 8px 10px;
    color: #fde68a;
    font-size: 13px;
  }}
  .danger-box {{
    background: rgba(239, 68, 68, 0.12);
    border: 1px solid rgba(239, 68, 68, 0.45);
    border-radius: 8px;
    padding: 8px 10px;
    color: #fecaca;
    font-size: 13px;
  }}
  table {{
    width: 100%;
    border-collapse: collapse;
    font-size: 12.5px;
  }}
  th, td {{
    text-align: left;
    padding: 6px 8px;
    border-bottom: 1px solid #273549;
  }}
  th {{ color: var(--muted); font-weight: 600; background: rgba(15,23,42,0.55); }}
  tr.chosen-row {{ background: rgba(56,189,248,0.12); }}
  .rationale {{
    white-space: pre-wrap;
    font-size: 13px;
    color: #dbeafe;
    max-height: 150px;
    overflow-y: auto;
  }}
  .timeline {{
    display: flex;
    flex-wrap: wrap;
    gap: 5px;
    max-height: 130px;
    overflow-y: auto;
    padding-top: 4px;
  }}
  .move-chip {{
    font-size: 12px;
    padding: 3px 7px;
    border-radius: 6px;
    background: #0f172a;
    border: 1px solid #334155;
    cursor: pointer;
    display: inline-flex;
    align-items: center;
    gap: 4px;
  }}
  .move-chip:hover {{ border-color: var(--accent); }}
  .move-chip.active {{ background: #0284c7; border-color: #7dd3fc; color: #fff; font-weight: 700; }}
  .chip-dot {{ width: 7px; height: 7px; border-radius: 50%; display: inline-block; }}
</style>
</head>
<body>
<header>
  <div class="brand">
    <h1>AGE-Gomoku Interactive Replay</h1>
    <span class="badge {'badge-win-black' if record.winner == 1 else ('badge-win-white' if record.winner == -1 else 'badge-draw')}">{winner_label}</span>
  </div>
  <div class="match-meta">
    <span>Game: <strong>{gid_esc}</strong></span>
    <span>Black (X): <strong>{black_esc}</strong></span>
    <span>White (O): <strong>{white_esc}</strong></span>
    <span>Moves: <strong>{record.total_moves}</strong></span>
    <span id="hdr-telemetry"></span>
  </div>
</header>

<div class="main-grid">
  <div class="card board-wrap">
    <canvas id="board" width="560" height="560"></canvas>
    <div class="controls">
      <div class="slider-row">
        <span>Turn <strong id="step-label">0 / 0</strong></span>
        <input id="step-slider" type="range" min="0" max="0" value="0" />
      </div>
      <div class="btn-row">
        <button id="btn-first" title="First (Home)">|&lt;&lt;</button>
        <button id="btn-prev" title="Previous (Left Arrow)">&lt; Prev</button>
        <button id="btn-play" class="primary" title="Play/Pause (Space)">&#9654; Autoplay</button>
        <button id="btn-next" title="Next (Right Arrow)">Next &gt;</button>
        <button id="btn-last" title="Last (End)">&gt;&gt;|</button>
        <button id="btn-speed">Speed: 1x</button>
        <button id="btn-numbers" aria-pressed="true">Numbers: ON</button>
        <button id="btn-before" aria-pressed="false">Before Move</button>
      </div>
      <div class="legend">
        <span><i class="dot" style="background:#111;border:1px solid #666"></i> Black (X)</span>
        <span><i class="dot" style="background:#f8fafc;border:1px solid #999"></i> White (O)</span>
        <span><i class="dot" style="background:#ef4444"></i> Last Move</span>
        <span><i class="dot" style="background:#38bdf8"></i> Proposed Candidates</span>
        <span><i class="dot" style="background:#22c55e"></i> Winning 5-in-a-row</span>
      </div>
    </div>
  </div>

  <div class="side-panel">
    <div class="card">
      <div class="turn-header">
        <div class="turn-title" id="turn-title">Initial Empty Board</div>
        <div id="turn-badges"></div>
      </div>

      <div style="margin-top:10px" class="kv-grid">
        <div class="kv-item"><div class="k">Phase</div><div class="v" id="kv-phase">-</div></div>
        <div class="kv-item"><div class="k">Heuristic Score</div><div class="v" id="kv-score">-</div></div>
        <div class="kv-item"><div class="k">API Calls / Latency</div><div class="v" id="kv-latency">-</div></div>
        <div class="kv-item"><div class="k">Tokens (In / Out)</div><div class="v" id="kv-tokens">-</div></div>
      </div>

      <div style="margin-top:10px;">
        <div class="section-label">Move Selection and Proof</div>
        <div id="selection-box" class="sub-box"></div>
      </div>

      <div style="margin-top:10px;">
        <div class="section-label">Four Direction Sequences</div>
        <pre id="rays-box" class="sub-box" style="white-space:pre-wrap; margin-bottom:0;"></pre>
      </div>

      <div id="comparison-box" class="sub-box" style="display:none; margin-top:10px;"></div>

      <div id="safety-container" style="margin-top:10px; display:none;"></div>

      <div style="margin-top:10px;">
        <div class="section-label">Active Skills (Dynamic Router)</div>
        <div id="skills-box" class="sub-box" style="font-size:13px; color:var(--muted);">None</div>
      </div>

      <div style="margin-top:10px;">
        <div class="section-label">Symmetry-Aware Memory Warnings</div>
        <div id="memory-box" class="sub-box" style="font-size:13px; color:var(--muted);">No matching historical blunder cases.</div>
      </div>

      <div style="margin-top:10px;">
        <div class="section-label">Proposed Moves &amp; Multi-Ply Simulation Comparison</div>
        <div id="sim-box" class="sub-box" style="overflow-x:auto;"></div>
      </div>

      <div style="margin-top:10px;">
        <div class="section-label">Model Rationale / Decision Notes</div>
        <div id="rationale-box" class="sub-box rationale">-</div>
      </div>
    </div>

    <div class="card">
      <div class="section-label">Clickable Move Timeline (Red dot = Safety Gate Retry | Amber dot = Memory Hit)</div>
      <div id="timeline" class="timeline"></div>
    </div>
  </div>
</div>

<script>
const GAME_DATA = {json_blob};

(function() {{
  const BOARD_SIZE = 15;
  const moves = GAME_DATA.moves || [];
  const turns = GAME_DATA.turns || [];
  const traceByTurn = {{}};
  for (const t of turns) {{
    if (t && typeof t.turn === "number") {{
      traceByTurn[t.turn] = t;
    }}
  }}

  const stats = GAME_DATA.summary_stats || {{}};
  document.getElementById("hdr-telemetry").innerHTML =
    `API Calls: <strong>${{stats.total_api_calls || 0}}</strong> | ` +
    `Tokens: <strong>${{stats.total_tokens || 0}}</strong> | ` +
    `Safety Retries: <strong>${{stats.safety_retries || 0}}</strong>`;

  const canvas = document.getElementById("board");
  const ctx = canvas.getContext("2d");
  const slider = document.getElementById("step-slider");
  const stepLabel = document.getElementById("step-label");
  slider.max = String(moves.length);

  const linkedStep = /^#turn=([0-9]+)$/.exec(location.hash);
  let currentStep = linkedStep ? Math.min(moves.length, Number(linkedStep[1])) : moves.length;
  let showNumbers = true;
  let beforeMove = false;
  let playing = false;
  let timer = null;
  let speedIdx = 1;
  const speeds = [1400, 800, 380];
  const speedLabels = ["0.5x", "1x", "2x"];

  function parseMove(label) {{
    if (!label || typeof label !== "string") return null;
    const s = label.trim().toUpperCase();
    const m = /^([A-O])([1-9]|1[0-5])$/.exec(s);
    if (!m) return null;
    return [m[1].charCodeAt(0) - 65, parseInt(m[2], 10) - 1];
  }}

  function buildBoardAt(step) {{
    const grid = Array.from({{length: BOARD_SIZE}}, () => Array(BOARD_SIZE).fill(0));
    const numGrid = Array.from({{length: BOARD_SIZE}}, () => Array(BOARD_SIZE).fill(0));
    for (let i = 0; i < step && i < moves.length; i++) {{
      const p = parseMove(moves[i]);
      if (!p) continue;
      const color = (i % 2 === 0) ? 1 : -1;
      grid[p[0]][p[1]] = color;
      numGrid[p[0]][p[1]] = i + 1;
    }}
    return {{ grid, numGrid }};
  }}

  function findWinningLine(grid) {{
    const dirs = [[1,0],[0,1],[1,1],[1,-1]];
    for (let x = 0; x < BOARD_SIZE; x++) {{
      for (let y = 0; y < BOARD_SIZE; y++) {{
        const c = grid[x][y];
        if (!c) continue;
        for (const [dx, dy] of dirs) {{
          const line = [[x, y]];
          let nx = x + dx, ny = y + dy;
          while (nx >= 0 && nx < BOARD_SIZE && ny >= 0 && ny < BOARD_SIZE && grid[nx][ny] === c) {{
            line.push([nx, ny]);
            nx += dx; ny += dy;
          }}
          if (line.length >= 5) return line;
        }}
      }}
    }}
    return [];
  }}

  function drawBoard(step) {{
    const W = canvas.width;
    const pad = 34;
    const cell = (W - pad * 2) / (BOARD_SIZE - 1);

    const grad = ctx.createLinearGradient(0, 0, W, W);
    grad.addColorStop(0, "#e7be84");
    grad.addColorStop(1, "#cc9554");
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, W, W);

    // Grid lines
    ctx.strokeStyle = "#5c3b1e";
    ctx.lineWidth = 1.1;
    for (let i = 0; i < BOARD_SIZE; i++) {{
      const pos = pad + i * cell;
      ctx.beginPath(); ctx.moveTo(pad, pos); ctx.lineTo(W - pad, pos); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(pos, pad); ctx.lineTo(pos, W - pad); ctx.stroke();
    }}

    // Coordinates
    ctx.fillStyle = "#3f2610";
    ctx.font = "bold 11px sans-serif";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    for (let i = 0; i < BOARD_SIZE; i++) {{
      const ch = String.fromCharCode(65 + i);
      const pos = pad + i * cell;
      ctx.fillText(ch, pos, 14);
      ctx.fillText(ch, pos, W - 14);
      ctx.fillText(String(i + 1), 14, pos);
      ctx.fillText(String(i + 1), W - 14, pos);
    }}

    // Star points
    const stars = [[3,3],[3,11],[11,3],[11,11],[7,7]];
    ctx.fillStyle = "#3f2610";
    for (const [sx, sy] of stars) {{
      ctx.beginPath();
      ctx.arc(pad + sx * cell, pad + sy * cell, 3.6, 0, Math.PI * 2);
      ctx.fill();
    }}

    const boardStep = beforeMove ? Math.max(0, step - 1) : step;
    const {{ grid, numGrid }} = buildBoardAt(boardStep);
    const trace = step > 0 ? traceByTurn[step] : null;

    // Proposed moves overlay (for current turn)
    if (trace && Array.isArray(trace.proposed_moves)) {{
      trace.proposed_moves.forEach((mv, idx) => {{
        const p = parseMove(mv);
        if (!p) return;
        const cx = pad + p[0] * cell;
        const cy = pad + p[1] * cell;
        ctx.save();
        ctx.strokeStyle = "#0284c7";
        ctx.fillStyle = "rgba(56, 189, 248, 0.28)";
        ctx.lineWidth = 2;
        ctx.setLineDash([4, 3]);
        ctx.beginPath();
        ctx.arc(cx, cy, cell * 0.44, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.fillStyle = "#0c4a6e";
        ctx.font = "bold 10px sans-serif";
        ctx.fillText("P" + (idx + 1), cx, cy - cell * 0.48);
        ctx.restore();
      }});
    }}

    // Draw stones
    const r = cell * 0.42;
    for (let x = 0; x < BOARD_SIZE; x++) {{
      for (let y = 0; y < BOARD_SIZE; y++) {{
        const c = grid[x][y];
        if (!c) continue;
        const cx = pad + x * cell;
        const cy = pad + y * cell;

        ctx.save();
        ctx.shadowColor = "rgba(0,0,0,0.4)";
        ctx.shadowBlur = 4;
        ctx.shadowOffsetX = 1.5;
        ctx.shadowOffsetY = 2;
        const sg = ctx.createRadialGradient(cx - r * 0.3, cy - r * 0.3, r * 0.1, cx, cy, r);
        if (c === 1) {{
          sg.addColorStop(0, "#4b5563");
          sg.addColorStop(0.5, "#111827");
          sg.addColorStop(1, "#000000");
        }} else {{
          sg.addColorStop(0, "#ffffff");
          sg.addColorStop(0.7, "#e2e8f0");
          sg.addColorStop(1, "#cbd5e1");
        }}
        ctx.fillStyle = sg;
        ctx.beginPath();
        ctx.arc(cx, cy, r, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();

        if (showNumbers) {{
          ctx.fillStyle = c === 1 ? "#f1f5f9" : "#1e293b";
          ctx.font = "bold 10px sans-serif";
          ctx.textAlign = "center";
          ctx.textBaseline = "middle";
          ctx.fillText(String(numGrid[x][y]), cx, cy);
        }}
      }}
    }}

    // Last move highlight
    if (boardStep > 0 && moves[boardStep - 1]) {{
      const lp = parseMove(moves[boardStep - 1]);
      if (lp) {{
        const cx = pad + lp[0] * cell;
        const cy = pad + lp[1] * cell;
        ctx.strokeStyle = "#ef4444";
        ctx.lineWidth = 2.6;
        ctx.beginPath();
        ctx.arc(cx, cy, r + 2.5, 0, Math.PI * 2);
        ctx.stroke();
      }}
    }}

    // Winning line highlight
    const winLine = findWinningLine(grid);
    if (winLine.length >= 5) {{
      ctx.save();
      ctx.strokeStyle = "#22c55e";
      ctx.lineWidth = 4;
      ctx.beginPath();
      const first = winLine[0];
      const last = winLine[winLine.length - 1];
      ctx.moveTo(pad + first[0] * cell, pad + first[1] * cell);
      ctx.lineTo(pad + last[0] * cell, pad + last[1] * cell);
      ctx.stroke();
      ctx.restore();
    }}
  }}

  function escapeHtml(s) {{
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }}

  function renderSimulationTable(trace) {{
    const box = document.getElementById("sim-box");
    const sim = trace ? trace.simulation_table : null;
    const proposed = (trace && Array.isArray(trace.proposed_moves)) ? trace.proposed_moves : [];
    const finalMove = trace ? trace.final_move : "";

    if (!sim || (typeof sim === "object" && Object.keys(sim).length === 0)) {{
      if (proposed.length > 0) {{
        box.innerHTML = `Proposed: <strong>${{proposed.map(escapeHtml).join(", ")}}</strong> (No detailed simulation table recorded.)`;
      }} else {{
        box.innerHTML = `<span style="color:var(--muted)">No multi-ply simulation data for this turn.</span>`;
      }}
      return;
    }}

    let rows = [];
    if (Array.isArray(sim)) {{
      rows = sim;
    }} else if (typeof sim === "object") {{
      for (const [mv, info] of Object.entries(sim)) {{
        if (info && typeof info === "object") {{
          rows.push(Object.assign({{ move: mv }}, info));
        }} else {{
          rows.push({{ move: mv, summary: String(info) }});
        }}
      }}
    }}

    if (!rows.length) {{
      box.innerHTML = `<span style="color:var(--muted)">Empty simulation table.</span>`;
      return;
    }}

    // Collect column keys cleanly, prioritizing Member A's simulate_candidates fields + Option 3 + MCTS
    const hasIllegal = rows.some(r => r.legal === false);
    const priorityCols = [
      "move",
      "immediate_win",
      "opp_immediate_wins",
      "opp_best_reply",
      "opp_reply_wins",
      "score_after_opp_reply",
      "score_delta",
      "notes",
      "opp_open_four_threats",
      "creates_unstoppable_open_four",
      "creates_fork",
      "my_best_followup",
      "score_after_followup",
      "opp_win_replies",
      "verdict",
      "visits",
      "win_rate",
      "opp_open_fours",
      "opp_open_threes",
      "my_open_fours",
      "my_open_threes",
      "score_after_2ply",
      "score",
      "summary"
    ];
    const seen = new Set();
    const cols = [];
    for (const k of priorityCols) {{
      if (rows.some(r => k in r) && cols.length < 9) {{ cols.push(k); seen.add(k); }}
    }}
    for (const r of rows) {{
      for (const k of Object.keys(r)) {{
        if (k === "legal" && !hasIllegal) continue;
        if (!seen.has(k) && cols.length < 9) {{ cols.push(k); seen.add(k); }}
      }}
    }}

    let htmlStr = "<table><thead><tr>" + cols.map(c => `<th>${{escapeHtml(c)}}</th>`).join("") + "</tr></thead><tbody>";
    for (const r of rows) {{
      const isChosen = finalMove && String(r.move || "").toUpperCase() === finalMove.toUpperCase();
      htmlStr += `<tr class="${{isChosen ? 'chosen-row' : ''}}">`;
      for (const c of cols) {{
        let val = r[c];
        if (Array.isArray(val)) val = val.join(", ") || "-";
        else if (typeof val === "boolean") val = val ? "YES" : "no";
        else if (val == null) val = "-";
        else if (typeof val === "object") val = JSON.stringify(val);
        htmlStr += `<td>${{isChosen && c === "move" ? "<strong>" + escapeHtml(val) + " &#10003;</strong>" : escapeHtml(val)}}</td>`;
      }}
      htmlStr += "</tr>";
    }}
    htmlStr += "</tbody></table>";
    box.innerHTML = htmlStr;
  }}

  function renderDecisionEvidence(trace, step) {{
    const selection = document.getElementById("selection-box");
    const rays = document.getElementById("rays-box");
    const comparison = document.getElementById("comparison-box");
    rays.textContent = trace?.ray_views || "No direction sequence recorded.";
    selection.textContent = "";
    comparison.style.display = "none";

    function line(parent, label, value) {{
      const row = document.createElement("div");
      row.textContent = `${{label}}: ${{value}}`;
      parent.appendChild(row);
    }}

    if (step && moves[step - 1]) {{
      line(selection, "Final move", moves[step - 1]);
    }}
    if (trace?.model_proposed_moves?.length) {{
      line(selection, "Model candidates", trace.model_proposed_moves.join(", "));
    }}
    if (trace?.model_selected_move) {{
      line(selection, "Model choice before guards", trace.model_selected_move);
    }}
    if (trace?.forcing_guard_move) {{
      line(selection, "Core forcing guard", trace.forcing_guard_move);
    }}
    for (const [move, proof] of Object.entries(trace?.forcing_proofs || {{}})) {{
      line(selection, `Core proof for ${{move}}`, proof.join(" → "));
    }}
    const policy = Object.values(trace?.simulation_table || {{}})
      .find(row => row && row.d_proof_policy)?.d_proof_policy;
    if (policy) {{
      line(selection, "D proof policy", policy.status);
      if (policy.parent_move !== policy.final_move) {{
        line(selection, "Policy change", `${{policy.parent_move}} → ${{policy.final_move}}`);
      }}
      for (const [move, proof] of Object.entries(policy.proofs || {{}})) {{
        line(selection, `Policy proof for ${{move}}`, proof.join(" → "));
      }}
      if (policy.safety_veto) line(selection, "Policy safety veto", policy.safety_veto);
    }}
    if (!selection.childElementCount) selection.textContent = "No move selected.";

    const samePosition = GAME_DATA.metadata?.key_turn_comparison;
    if (step && step === samePosition?.turn) {{
      comparison.textContent = "";
      comparison.style.display = "block";
      for (const row of samePosition.rows) {{
        line(comparison, row.arm, row.decision);
      }}
    }}
  }}

  function renderSidePanel(step) {{
    stepLabel.textContent = `${{step}} / ${{moves.length}}`;
    slider.value = String(step);

    const titleEl = document.getElementById("turn-title");
    const badgesEl = document.getElementById("turn-badges");
    const safetyEl = document.getElementById("safety-container");
    const skillsEl = document.getElementById("skills-box");
    const memEl = document.getElementById("memory-box");
    const ratEl = document.getElementById("rationale-box");

    const trace = step ? traceByTurn[step] : null;
    renderDecisionEvidence(trace, step);

    if (step === 0) {{
      titleEl.textContent = "Start of Game (Empty 15×15 Board)";
      badgesEl.innerHTML = "";
      document.getElementById("kv-phase").textContent = "opening";
      document.getElementById("kv-score").textContent = "0.0";
      document.getElementById("kv-latency").textContent = "-";
      document.getElementById("kv-tokens").textContent = "-";
      safetyEl.style.display = "none";
      skillsEl.textContent = "Waiting for Turn 1...";
      memEl.textContent = "No turns played yet.";
      renderSimulationTable(null);
      ratEl.textContent = "Use Next / Autoplay or click any move in the timeline below.";
      return;
    }}

    const mv = moves[step - 1] || "?";
    const sideStr = (step % 2 === 1) ? "Black (X)" : "White (O)";
    const agentName = (step % 2 === 1) ? GAME_DATA.black_agent : GAME_DATA.white_agent;
    titleEl.textContent = beforeMove
      ? `Before turn ${{step}} — ${{sideStr}} to move (${{agentName}})`
      : `Turn ${{step}} — ${{sideStr}} plays ${{mv}} (${{agentName}})`;

    let bHtml = "";
    if (trace && trace.fast_path) {{
      bHtml += `<span class="badge badge-green">Fast-Path: ${{escapeHtml(trace.fast_path)}}</span> `;
    }}
    if (trace && trace.safety_retried) {{
      bHtml += `<span class="badge badge-red">Safety Gate Retried</span> `;
    }}
    if (trace && trace.memory_hits && trace.memory_hits.length > 0) {{
      bHtml += `<span class="badge badge-amber">Memory Hit (${{trace.memory_hits.length}})</span>`;
    }}
    if (trace && trace.forcing_guard_move) {{
      bHtml += '<span class="badge badge-green">Forcing Guard</span> ';
    }}
    badgesEl.innerHTML = bHtml;

    document.getElementById("kv-phase").textContent = trace ? (trace.phase || "midgame") : "opponent";
    document.getElementById("kv-score").textContent = trace ? Number(trace.heuristic_score || 0).toFixed(1) : "-";
    document.getElementById("kv-latency").textContent = trace ? `${{trace.api_calls || 0}} calls / ${{trace.latency_ms || 0}} ms` : "-";
    document.getElementById("kv-tokens").textContent = trace ? `${{trace.prompt_tokens || 0}} / ${{trace.completion_tokens || 0}}` : "-";

    if (trace && trace.safety_retried) {{
      safetyEl.style.display = "block";
      safetyEl.innerHTML = `<div class="danger-box"><strong>Safety Gate Intervened:</strong> ${{escapeHtml(trace.safety_reason || "Blocked unsafe move and forced verified correction.")}}</div>`;
    }} else {{
      safetyEl.style.display = "none";
      safetyEl.innerHTML = "";
    }}

    if (trace && trace.active_skills && trace.active_skills.length > 0) {{
      skillsEl.innerHTML = trace.active_skills.map(s => `<span class="badge badge-skill">${{escapeHtml(s)}}</span>`).join("");
      if (trace.skill_routing_reason) {{
        const why = document.createElement("div");
        why.textContent = trace.skill_routing_reason;
        skillsEl.appendChild(why);
      }}
    }} else {{
      skillsEl.innerHTML = `<span style="color:var(--muted)">None</span>`;
    }}

    if (trace && ((trace.memory_warnings && trace.memory_warnings.length > 0) || (trace.memory_hits && trace.memory_hits.length > 0))) {{
      const warns = (trace.memory_warnings && trace.memory_warnings.length > 0) ? trace.memory_warnings : trace.memory_hits;
      memEl.innerHTML = warns.map(w => `<div class="warn-box" style="margin-bottom:5px">${{escapeHtml(w)}}</div>`).join("");
    }} else {{
      memEl.innerHTML = `<span style="color:var(--muted)">No matching historical blunder cases.</span>`;
    }}

    renderSimulationTable(trace);
    ratEl.textContent = (trace && trace.rationale) ? trace.rationale : "(No textual rationale recorded for this move.)";
  }}

  function buildTimeline() {{
    const tl = document.getElementById("timeline");
    tl.innerHTML = "";
    moves.forEach((mv, idx) => {{
      const step = idx + 1;
      const trace = traceByTurn[step];
      const chip = document.createElement("div");
      chip.className = "move-chip" + (step === currentStep ? " active" : "");
      chip.dataset.step = String(step);
      const sideMark = (step % 2 === 1) ? "X" : "O";
      let dots = "";
      if (trace && trace.safety_retried) dots += `<i class="chip-dot" style="background:#ef4444" title="Safety Gate Retried"></i>`;
      if (trace && trace.memory_hits && trace.memory_hits.length) dots += `<i class="chip-dot" style="background:#f59e0b" title="Memory Hit"></i>`;
      chip.innerHTML = `<span>${{step}}.${{sideMark}} ${{escapeHtml(mv)}}</span>${{dots}}`;
      chip.addEventListener("click", () => {{ stopPlay(); setStep(step); }});
      tl.appendChild(chip);
    }});
  }}

  function highlightTimeline(step) {{
    const chips = document.querySelectorAll(".move-chip");
    chips.forEach(c => {{
      c.classList.toggle("active", Number(c.dataset.step) === step);
    }});
  }}

  function setStep(step) {{
    currentStep = Math.max(0, Math.min(moves.length, step));
    drawBoard(currentStep);
    renderSidePanel(currentStep);
    highlightTimeline(currentStep);
  }}

  function stopPlay() {{
    playing = false;
    if (timer) {{ clearInterval(timer); timer = null; }}
    document.getElementById("btn-play").innerHTML = "&#9654; Autoplay";
  }}

  function togglePlay() {{
    if (playing) {{
      stopPlay();
      return;
    }}
    if (currentStep >= moves.length) setStep(0);
    playing = true;
    document.getElementById("btn-play").innerHTML = "&#10074;&#10074; Pause";
    timer = setInterval(() => {{
      if (currentStep >= moves.length) {{
        stopPlay();
      }} else {{
        setStep(currentStep + 1);
      }}
    }}, speeds[speedIdx]);
  }}

  document.getElementById("btn-first").addEventListener("click", () => {{ stopPlay(); setStep(0); }});
  document.getElementById("btn-prev").addEventListener("click", () => {{ stopPlay(); setStep(currentStep - 1); }});
  document.getElementById("btn-next").addEventListener("click", () => {{ stopPlay(); setStep(currentStep + 1); }});
  document.getElementById("btn-last").addEventListener("click", () => {{ stopPlay(); setStep(moves.length); }});
  document.getElementById("btn-play").addEventListener("click", togglePlay);
  document.getElementById("btn-speed").addEventListener("click", (e) => {{
    speedIdx = (speedIdx + 1) % speeds.length;
    e.target.textContent = "Speed: " + speedLabels[speedIdx];
    if (playing) {{ stopPlay(); togglePlay(); }}
  }});
  document.getElementById("btn-numbers").addEventListener("click", (e) => {{
    showNumbers = !showNumbers;
    e.currentTarget.textContent = "Numbers: " + (showNumbers ? "ON" : "OFF");
    e.currentTarget.setAttribute("aria-pressed", String(showNumbers));
    drawBoard(currentStep);
  }});
  document.getElementById("btn-before").addEventListener("click", (e) => {{
    stopPlay();
    beforeMove = !beforeMove;
    e.currentTarget.setAttribute("aria-pressed", String(beforeMove));
    setStep(currentStep);
  }});
  slider.addEventListener("input", (e) => {{ stopPlay(); setStep(Number(e.target.value)); }});

  document.addEventListener("keydown", (e) => {{
    if (e.key === "ArrowLeft") {{ stopPlay(); setStep(currentStep - 1); }}
    else if (e.key === "ArrowRight") {{ stopPlay(); setStep(currentStep + 1); }}
    else if (e.key === "Home") {{ stopPlay(); setStep(0); }}
    else if (e.key === "End") {{ stopPlay(); setStep(moves.length); }}
    else if (e.key === " ") {{ e.preventDefault(); togglePlay(); }}
  }});

  buildTimeline();
  setStep(currentStep);
}})();
</script>
</body>
</html>
"""

    out_path.write_text(html_doc, encoding="utf-8")
    return str(out_path)
