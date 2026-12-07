#!/usr/bin/env python3
"""PostToolUse audit log for ctrader-ai-desk.

Appends one timestamped JSON line per cTrader trading-tool call to logs/audit.jsonl:
  {"ts", "event": "executed", "tool", "input", "result"}
Never blocks: always exits 0 (an audit failure must not interfere with closing a position).
"""
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

MAX_RESULT_CHARS = 600


def project_root() -> Path:
    env = os.environ.get("CLAUDE_PROJECT_DIR")
    return Path(env) if env else Path(__file__).resolve().parents[2]


def summarise(resp):
    """Keep the useful bits of the tool response, trimmed for a one-line log."""
    if resp is None:
        return None
    # MCP responses often arrive as [{"type":"text","text":"{...json...}"}]
    if isinstance(resp, list) and resp and isinstance(resp[0], dict) and "text" in resp[0]:
        resp = "".join(str(p.get("text", "")) for p in resp if isinstance(p, dict))
    if isinstance(resp, str):
        try:
            resp = json.loads(resp)
        except Exception:
            return resp[:MAX_RESULT_CHARS]
    s = json.dumps(resp, default=str)
    if len(s) <= MAX_RESULT_CHARS:
        return resp
    return s[:MAX_RESULT_CHARS] + "...(truncated)"


def main():
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
        rec = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "event": "executed",
            "tool": data.get("tool_name"),
            "input": data.get("tool_input"),
            "result": summarise(data.get("tool_response")),
        }
        logs = project_root() / "logs"
        logs.mkdir(exist_ok=True)
        with open(logs / "audit.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, default=str) + "\n")
    except Exception as e:
        print(f"audit_log: could not write audit line ({type(e).__name__})", file=sys.stderr)
    sys.exit(0)


if __name__ == "__main__":
    main()
