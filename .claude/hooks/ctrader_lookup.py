"""Minimal read-only client for the cTrader local MCP server, used by risk_guard.py.

The guard needs live facts it can't get from the tool call itself: spot prices (to price risk in EUR),
and the real position / pending order behind an amend. It calls ONLY these read-only tools:
get_spot_prices, get_positions, get_pending_orders.

The server URL comes from the project's .mcp.json (mcpServers.ctrader.url), so there is one source of truth.
Any failure raises LookupFailed. The guard treats that as "block" (fail closed).
"""
import json
import urllib.error
import urllib.request
from pathlib import Path

READ_ONLY = {"get_spot_prices", "get_positions", "get_pending_orders"}


class LookupFailed(Exception):
    pass


def server_url(root: Path) -> str:
    try:
        cfg = json.loads((root / ".mcp.json").read_text(encoding="utf-8-sig"))
        return cfg["mcpServers"]["ctrader"]["url"]
    except Exception:
        raise LookupFailed("no ctrader server in .mcp.json")


def _parse(body: str):
    body = body.strip()
    if not body:
        return None
    if body.startswith("{"):
        return json.loads(body)
    # Server-sent events: take the last "data:" payload that is a JSON-RPC message
    msg = None
    for line in body.splitlines():
        if line.startswith("data:"):
            try:
                msg = json.loads(line[5:].strip())
            except Exception:
                pass
    return msg


class Client:
    def __init__(self, url: str, timeout: float = 5.0):
        self.url, self.timeout, self.sid, self._id = url, timeout, None, 0

    def _post(self, payload):
        req = urllib.request.Request(self.url, data=json.dumps(payload).encode(), method="POST", headers={
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            **({"Mcp-Session-Id": self.sid} if self.sid else {}),
        })
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                self.sid = r.headers.get("Mcp-Session-Id") or self.sid
                return _parse(r.read().decode("utf-8", "replace"))
        except LookupFailed:
            raise
        except urllib.error.HTTPError as e:
            err = LookupFailed(f"cTrader MCP returned HTTP {e.code}")
            err.status = e.code
            raise err
        except Exception as e:
            raise LookupFailed(f"cTrader MCP unreachable ({type(e).__name__})")

    def close(self):
        """End the MCP session (spec: HTTP DELETE with the session id) so hook runs don't leak sessions."""
        if not self.sid:
            return
        try:
            req = urllib.request.Request(self.url, method="DELETE", headers={"Mcp-Session-Id": self.sid})
            urllib.request.urlopen(req, timeout=2).close()
        except Exception:
            pass  # best effort; the guard's decision is already made
        self.sid = None

    def _rpc(self, method, params, _retried=False):
        self._id += 1
        try:
            msg = self._post({"jsonrpc": "2.0", "id": self._id, "method": method, "params": params})
        except LookupFailed as e:
            # MCP spec: HTTP 404 on a request with a session id means the session is gone.
            # Start one fresh session and retry once; anything else fails closed.
            if getattr(e, "status", None) == 404 and self.sid and method != "initialize" and not _retried:
                self.sid = None
                self.connect()
                return self._rpc(method, params, _retried=True)
            step = params.get("name", method) if isinstance(params, dict) else method
            raise LookupFailed(f"{e} on {step}")
        if not isinstance(msg, dict) or "error" in msg or "result" not in msg:
            raise LookupFailed(f"bad MCP reply to {method}")
        return msg["result"]

    def connect(self):
        self._rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                 "clientInfo": {"name": "ai-desk-risk-guard", "version": "1"}})
        try:
            self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        except LookupFailed:
            pass
        return self

    def call(self, tool: str, args=None):
        if tool not in READ_ONLY:
            raise LookupFailed(f"{tool} is not a read-only lookup")
        res = self._rpc("tools/call", {"name": tool, "arguments": args or {}})
        if res.get("isError"):
            raise LookupFailed(f"{tool} failed")
        text = "".join(p.get("text", "") for p in res.get("content", []) if isinstance(p, dict))
        try:
            return json.loads(text)
        except Exception:
            raise LookupFailed(f"{tool} returned non-JSON")


class Market:
    """Lazy, per-invocation cache of the lookups the guard needs."""

    def __init__(self, root: Path):
        self.root, self._c, self._px = root, None, {}

    def _client(self):
        if self._c is None:
            self._c = Client(server_url(self.root))
            self._c.connect()
        return self._c

    def close(self):
        if self._c is not None:
            self._c.close()

    def mid(self, symbol: str):
        if symbol not in self._px:
            q = self._client().call("get_spot_prices", {"symbolName": symbol})
            bid, ask = q.get("bid"), q.get("ask")
            if not isinstance(bid, (int, float)) or not isinstance(ask, (int, float)) or bid <= 0 or ask <= 0:
                raise LookupFailed(f"no live price for {symbol}")
            self._px[symbol] = (bid + ask) / 2
        return self._px[symbol]

    def eur_per_quote(self, ccy: str):
        """EUR value of 1 unit of the quote currency."""
        ccy = (ccy or "").upper()
        if ccy == "EUR":
            return 1.0
        if ccy == "USD":
            return 1.0 / self.mid("EURUSD")
        if ccy == "JPY":
            return 1.0 / (self.mid("EURUSD") * self.mid("USDJPY"))
        raise LookupFailed(f"no EUR conversion for {ccy}")

    def positions(self):
        if not hasattr(self, "_pos"):
            pos = self._client().call("get_positions").get("positions")
            if not isinstance(pos, list):
                raise LookupFailed("get_positions returned no list")
            self._pos = pos
        return self._pos

    def orders(self):
        if not hasattr(self, "_ord"):
            ords = self._client().call("get_pending_orders").get("orders")
            if not isinstance(ords, list):
                raise LookupFailed("get_pending_orders returned no list")
            self._ord = ords
        return self._ord

    def position(self, pid):
        for p in self.positions():
            if str(p.get("id", p.get("positionId"))) == str(pid):
                return p
        return None

    def order(self, oid):
        for o in self.orders():
            if str(o.get("id", o.get("orderId"))) == str(oid):
                return o
        return None
