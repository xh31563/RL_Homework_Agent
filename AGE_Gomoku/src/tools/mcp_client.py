"""Real stdio MCP planning client, with explicit process and audit paths."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
import time


class MCPPlanner:
    def __init__(self, server_args, audit_dir, cwd=None):
        self.server_args = list(server_args)
        self.audit_dir = Path(audit_dir)
        self.cwd = Path(cwd or Path(__file__).resolve().parents[2]).resolve()

    async def _request(self, arguments, folder):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        from src.config import build_subprocess_env
        params = StdioServerParameters(command=sys.executable, cwd=str(self.cwd),
            args=["-m", "src.tools.mcp_server", *self.server_args,
                  "--audit-dir", str(folder / "server_audit")],
            env=build_subprocess_env({"PYTHONPATH": str(self.cwd)}))
        with (folder / "stderr.log").open("w") as errlog:
            async with stdio_client(params, errlog=errlog) as streams:
                async with ClientSession(*streams) as session:
                    init = await session.initialize()
                    listed = await session.list_tools()
                    names = [tool.name for tool in listed.tools]
                    if "plan_candidates" not in names:
                        raise RuntimeError("MCP server does not expose plan_candidates")
                    result = await asyncio.wait_for(session.call_tool("plan_candidates", arguments), timeout=180)
                    if result.isError:
                        raise RuntimeError("MCP planning failed; no direct-call fallback")
                    packet = json.loads(result.content[0].text)
        return {"arguments": arguments, "result": packet,
                "protocol_version": init.protocolVersion, "listed_tools": names}

    def plan(self, moves, candidates, options, objective):
        arguments = {"moves": moves, "candidates": candidates, "options": options,
                     "objective": objective, "limit": 8, "view": "decision"}
        folder = self.audit_dir / f"plan-{time.time_ns()}"
        folder.mkdir(parents=True, exist_ok=False)
        result = asyncio.run(self._request(arguments, folder))
        with (folder / "response.json").open("x") as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2)
        return result["result"], {"audit_directory": str(folder), "tool": "plan_candidates",
                                 "protocol_version": result["protocol_version"]}
