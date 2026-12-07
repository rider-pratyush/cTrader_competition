#!/usr/bin/env python3
"""PreToolUse guard for Bash / PowerShell: no direct access to the cTrader MCP server.

The cTrader local MCP server accepts plain HTTP JSON-RPC from any local process. A shell command
(curl, Invoke-WebRequest, python -c ...) could therefore call place_market_order directly and skip
risk_guard.py and the audit log. This hook blocks shell commands that look like they address the server:
  - anything containing the port 9876
  - anything containing "/mcp"
  - localhost / 127.0.0.1 / [::1] / 0.0.0.0 together with "tools/call" or "mcp-session-id"

Limits: a determined script written to a file first and run indirectly can still evade a text match.
The rulebook (CLAUDE.md) forbids it, and cTrader's own "Require confirmation for trading operations"
setting is the second layer.

exit 0 = allow, exit 2 + stderr = block. Fail closed on unreadable input.
"""
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

HOSTS = re.compile(r"(localhost|127\.0\.0\.1|\[::1\]|0\.0\.0\.0|::1)", re.I)
RPC = re.compile(r"(tools/call|mcp-session-id)", re.I)


def reason_for(cmd: str):
    c = cmd.lower()
    if "9876" in c:
        return "port 9876 is the cTrader MCP server"
    if "/mcp" in c:
        return "'/mcp' addresses the cTrader MCP server"
    if HOSTS.search(c) and RPC.search(c):
        return "raw MCP tools/call to a local server"
    return None


def audit(tool, cmd, msg):
    try:
        root = Path(os.environ.get("CLAUDE_PROJECT_DIR") or Path(__file__).resolve().parents[2])
        (root / "logs").mkdir(exist_ok=True)
        with open(root / "logs" / "audit.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                "event": "blocked", "tool": tool, "input": {"command": cmd[:300]},
                                "reason": msg}) + "\n")
    except Exception:
        pass


def deny(msg):
    """JSON deny + exit 0 (clean display); fall back to stderr + exit 2. Never fails open."""
    try:
        sys.stdout.write(json.dumps({
            "decision": "block", "reason": msg,
            "hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": msg}}, ensure_ascii=True))
        sys.stdout.flush()
    except Exception:
        try:
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
            print(msg, file=sys.stderr)
        finally:
            os._exit(2)
    os._exit(0)


def main():
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
        tool = data.get("tool_name", "?")
        cmd = (data.get("tool_input") or {}).get("command")
        if not isinstance(cmd, str):
            cmd = json.dumps(data.get("tool_input"))
    except Exception:
        deny("RISK GUARD BLOCKED: shell guard couldn't read the command (fail closed).")
    why = reason_for(cmd)
    if why:
        msg = f"RISK GUARD BLOCKED: direct cTrader MCP access ({why}). Use the mcp__ctrader__ tools."
        audit(tool, cmd, msg)
        deny(msg)
    sys.exit(0)


if __name__ == "__main__":
    main()
