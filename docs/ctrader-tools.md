# cTrader MCP tools reference

Source: local cTrader MCP server at `http://127.0.0.1:9876/mcp/` (see `.mcp.json`).
Discovered 2026-12-06. 81 tools. All names are prefixed `mcp__ctrader__`.

## Key field names and units (read this first)

| Concept | Field | Unit / notes |
|---|---|---|
| Symbol | `symbolName` | e.g. `EURUSD` |
| Side | `side` | `"buy"` or `"sell"` |
| Volume | `volume` + `volumeType` | `volumeType` is **required** and is `"lots"` or `"units"`. Units = lots × `lotSize` (from `get_symbol_details`). |
| Stop loss (new/pending orders) | `stopLossPips` | **Distance in pips**, optional on every place_* tool |
| Take profit (new/pending orders) | `takeProfitPips` | **Distance in pips**, optional |
| Stop loss / TP on an open position | `stopLoss`, `takeProfit` (`amend_position`) | **Absolute prices**, not pips. `null` clears. |
| Pending entry | `limitPrice`, `stopPrice`, `entryPrice` (amend) | Absolute price |
| IDs | `positionId`, `orderId` | integer |

Consequences for the risk guard:
- R:R **is computable** for every `place_*` order: `takeProfitPips / stopLossPips`.
- `amend_order` uses pips, so the guard can check SL/TP presence and R:R there as well.
- `amend_position` uses absolute prices and has no entry price or side, so the guard can't compute R:R offline. It can still block clearing the SL (`stopLoss: null`).
- `amend_order` and `amend_position` accept `null` to clear SL/TP, so the guard must block that.

### Symbol specs for the allowed symbols (from `get_symbol_details`)

| Symbol | digits | pipSize | lotSize | minVolume (units) | maxVolume (units) | volumeStep | 0.1 lot in units |
|---|---|---|---|---|---|---|---|
| EURUSD | 5 | 0.0001 | 100000 | 1000 | 10000000 | 1000 | 10000 |
| GBPUSD | 5 | 0.0001 | 100000 | 1000 | 10000000 | 1000 | 10000 |
| USDJPY | 3 | 0.01 | 100000 | 1000 | 10000000 | 1000 | 10000 |
| XAUUSD | 2 | 0.01 | **100** | 1 | 10000 | 1 | **10** |

XAUUSD has a different lot size, so a cap expressed only in units would be wrong for gold. The guard should cap in lots and convert `units` with a per-symbol lot-size table.

---

## ORDER-CREATING (guarded: PreToolUse risk_guard, permission = ask)

| Tool | Required | Optional |
|---|---|---|
| `mcp__ctrader__place_market_order` | `symbolName`, `side`, `volume`, `volumeType` | `stopLossPips`, `takeProfitPips`, `label`, `comment` |
| `mcp__ctrader__place_limit_order` | `symbolName`, `side`, `volume`, `volumeType`, `limitPrice` | `stopLossPips`, `takeProfitPips`, `expiresAt`, `label`, `comment` |
| `mcp__ctrader__place_stop_order` | `symbolName`, `side`, `volume`, `volumeType`, `stopPrice` | `stopLossPips`, `takeProfitPips`, `triggerMethod` (`trade`/`opposite`), `expiresAt`, `label`, `comment` |
| `mcp__ctrader__place_stop_limit_order` | `symbolName`, `side`, `volume`, `volumeType`, `stopPrice`, `limitPrice` | `stopLossPips`, `takeProfitPips`, `triggerMethod`, `expiresAt`, `label`, `comment` |

## ORDER-MODIFYING (guarded: PreToolUse risk_guard, permission = ask)

| Tool | Required | Optional |
|---|---|---|
| `mcp__ctrader__amend_order` | `orderId` | `entryPrice`, `volume` + `volumeType`, `stopLossPips`, `takeProfitPips` (pips; `null` clears), `expiration` |
| `mcp__ctrader__amend_position` | `positionId` | `stopLoss`, `takeProfit` (absolute prices; `null` clears) |

Note: `amend_order` and `amend_position` don't include `symbolName`, so the guard can't check the symbol whitelist on them.

## POSITION-CLOSING and cancelling (risk-reducing: always allowed by the guard, even when HALTED; permission = ask)

| Tool | Required | Optional |
|---|---|---|
| `mcp__ctrader__close_position` | `positionId` | |
| `mcp__ctrader__close_position_partial` | `positionId`, `volume`, `volumeType` | |
| `mcp__ctrader__close_all_positions` | | `symbolName` (filter) |
| `mcp__ctrader__cancel_order` | `orderId` | |
| `mcp__ctrader__cancel_all_pending_orders` | | |

## AUTOMATION: high risk, can trade outside the hook

| Tool | Required |
|---|---|
| `mcp__ctrader__listPlugins` (read-only) | |
| `mcp__ctrader__startPlugin` | `pluginId` |
| `mcp__ctrader__stopPlugin` | `pluginId` |

A cBot started with `startPlugin` places orders inside cTrader directly. Those orders never go through Claude Code, so **no hook can see or block them**. Recommendation: **deny** `startPlugin` in settings.json and allow `stopPlugin` because it's risk-reducing.

---

## READ-ONLY (permission = allow)

| Tool | Required | Optional |
|---|---|---|
| `get_accounts_list` | | | 
| `get_balance` | | |
| `get_account_statistics` | | |
| `get_positions` | | |
| `get_pending_orders` | | |
| `get_order_history` | | |
| `get_deals` | | `count` (≤200), `symbolName` |
| `get_spot_prices` | `symbolName` | |
| `get_symbol_details` | `symbolName` | |
| `get_symbol_sessions` | `symbolName` | |
| `get_symbols` | | `filter` |
| `get_trendbars` | `symbolName`, `timeframe`, `from`, `to` (ISO 8601 UTC) | `limit` (≤1000) |
| `calculate_margin` | `symbolName`, `volume`, `volumeType` | |
| `get_news` | | `feed` (`general`/`crypto`), `limit` |
| `get_server_time` | | |
| `get_price_alerts` | | |
| `get_watchlists` | | |
| `listAvailableIndicators` | | |
| `listChartIndicators` | | |
| `getIndicatorValues` | `indicatorId` | `outputIndex`, `count` (≤1000) |
| `list_charts` | | |
| `get_active_chart` | | |
| `get_chart_objects` | | |
| `get_chart_viewport` | | |
| `list_chart_templates` | | |
| `list_workspaces` | | |
| `get_current_app` | | |
| `get_layout_mode` | | |
| `get_asp_tab` | | |
| `get_trade_watch_tab` | | |
| `get_market_watch_panel` | | |
| `listPlugins` | | |

Timeframes everywhere: `m1, m5, m15, m30, h1, h4, d1, w1, month1`.

## CHART / UI (no trading effect, permission = allow)

| Tool | Required | Optional |
|---|---|---|
| `open_chart` | `symbolName` | `timeframe` |
| `close_chart` | `chartId` | |
| `focus_chart` | `chartId` | |
| `change_chart_symbol` | `symbolName` | |
| `change_chart_timeframe` | `timeframe` | |
| `zoom_chart` | `visibleBars` | |
| `scroll_chart` | | `startIndex`, `offsetBars` |
| `addChartIndicator` | `typeName` (e.g. `"Exponential Moving Average"`, `"RSI"`) | |
| `removeChartIndicator` | `indicatorId` | |
| `update_indicator_parameters` | `indicatorId`, `parameters` (object) | |
| `add_chart_object` | `object_type` | `price1..3`, `time1..3` (ISO UTC), `side`, `text`, `color`, `extend`, `fill` |
| `update_chart_object` | `objectName` | `price1/2`, `time1/2`, `color`, `fill`, `lineStyle`, `lineThickness`, `text` |
| `delete_chart_object` | `objectId` | |
| `clear_chart_objects` | | |
| `apply_chart_template` | `templateId` | |
| `save_chart_template` | `name` | |
| `load_workspace` | `name` | |
| `save_workspace` | `name` | |
| `set_layout_mode` | `mode` (`all`/`asp`/`trade_watch`/`chart_only`) | |
| `set_asp_tab` | `tab` (`symbol`/`dom`/`calendar`/`news`/`autochartist`) | |
| `set_trade_watch_tab` | `tabName` | |
| `set_market_watch_panel` | `panel` | |
| `switch_app` | `app` | |
| `show_notification` | `caption`, `description` | `type` |
| `create_watchlist` | `name` | |
| `add_symbol_to_watchlist` | `watchlistName`, `symbolName` | |
| `remove_symbol_from_watchlist` | `watchlistName`, `symbolName` | |
| `rename_watchlist` | `name`, `newName` | |
| `create_price_alert` | `symbolName`, `price`, `condition` (`above`/`below`) | `quoteType`, `message` |
| `delete_price_alert` | `alertId` | |

### Destructive UI tools (no trading effect, but they delete saved user data, so permission = ask)

`delete_chart_template` (`templateId`), `delete_workspace` (`name`), `delete_watchlist` (`name`).

`add_chart_object` with `object_type: "risk_reward"` takes `side`, `price1`=entry, `price2`=SL, `price3`=TP, `time1`. It's useful for drawing the planned trade on the chart in `/plan-trade`.
