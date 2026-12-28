# Stock agents: how they work together

Nothing here places an order. Every buy or sell is made by the owner in the broker's app.

| Agent | Code | Runs | Limit |
|---|---|---|---|
| Orchestrator | `app/orchestrator.py`, `app/scheduler/agents.py` | always | - |
| News and sentiment | `app/newsdesk`, then `app/signals/service.py` | every 3 min in market hours, 15 min otherwise | 10 min |
| Market discovery | `app/quant/live.py` | looks hourly on weekdays from 08:20; new list every 28 days | 15 min |
| Practice account | `app/signals/practice.py` | every 10 min in market hours; pretend Rs 2,000 with Groww's charges | 3 min |
| Scoring | `SignalService.score_open` | 16:15 | 5 min |
| Source checks | `app/datascout` | hourly | 5 min |
| Portfolio guard | `app/signals/guard.py` | each time Jarvis asks, every 3 min | 60 s |
| Telegram bridge | Jarvis `core/stockAlerts.mjs`, `core/jarvis/phone.mjs` | every 30 s | 20 s |
| Call agent | Jarvis `core/jarvis/calls.mjs` | when something is urgent | rings 45 s |

## Passing state
- Agents never call each other with free text. Each writes rows (`news_items` -> `impact_signals` -> `signal_calls`, `model_picks`) and the next reads them.
- Every alert has a fixed id and is recorded before it is sent, so a restart does not repeat it.
- Jarvis reads the engine over loopback only. An allow-list in `core/stocks.mjs` names the routes it may use.

## Delay
- News to call: up to 3 min of polling plus reading time. Call to phone: up to 3 min 30 s. This suits holding for days, not intraday trading.
- The orchestrator stops a run at its limit and never starts a second copy. Health is at `GET /api/v1/agents`.
- Discovery trains in its own process, so the API stays responsive.
- If the engine gives no answer four times running in market hours, the phone rings.

## What rings the phone
An owned share down 6% in a day, or crossing 12% below cost; NIFTY down 3%; a sell call on an owned share; a buy from a source that has earned it; a silent engine. Jarvis's own limits still apply: 8 calls a day, 30 minutes apart, not in quiet hours.

## Security
- News text is data. It never reaches a spoken line, and symbols are checked against a pattern before use.
- The broker connection is read-only; tools that change anything are refused by name.
- The fallback calling service hears one fixed sentence, never the share or the amount.
- Health records keep the kind of error, not its message, which could hold a key.

## When a source may say BUY
`app/signals/trust.py`: at least 12 separate weeks of finished calls and a 90% chance that the average result, measured against NIFTY and after costs, is above zero, starting from the assumption that it loses the trading cost. Until then its calls say WATCH and are not announced.
The monthly list is measured the same way against NIFTY (`record` in `GET /api/v1/signals/picks`).
