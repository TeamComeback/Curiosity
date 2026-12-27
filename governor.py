"""The rulebook: plain code, never AI. Agents decide everything else.
Rules: cash only (no margin), simple options only (long calls/puts, defined-risk spreads),
anti-overtrading caps, and the fail / elimination rules of the race."""
from datetime import date

import config, store

R = config.RULES


def available(agent):
    """Settled cash the firm can spend now: cash minus spread collateral minus proceeds still settling.
    Spending only settled cash is how a cash account avoids good-faith violations."""
    return round(agent["cash"] - agent["reserved"] - store.unsettled(agent), 2)


def entries_today(state, aid):
    if state["entries"]["date"] != store.today():
        state["entries"] = {"date": store.today(), "counts": {}}
    return state["entries"]["counts"].get(aid, 0)


def can_trade_today(state, aid):
    agent = state["agents"][aid]
    if state["race"]["status"] != "running":
        return False, "race finished"
    if agent["status"] != "active":
        return False, f"agent {agent['status']}"
    if R.get("max_new_trades_per_day") and entries_today(state, aid) >= R["max_new_trades_per_day"] and aid != "baseline":
        return False, "daily trade limit reached"
    if entries_today(state, aid) >= R.get("malfunction_guard_trades_per_day", 30) and aid != "baseline":
        why = "malfunction guard: unusually many orders today, paused until tomorrow"
        if not agent.get("guard_logged") == store.today():
            agent["guard_logged"] = store.today()
            record(aid, {"symbol": "(all orders)"}, "-", 0, False, why)
        return False, why
    if R.get("max_open_positions") and len(agent["positions"]) >= R["max_open_positions"]:
        return False, "max open positions"
    cap = config.AGENTS.get(aid, {}).get("max_open_positions")
    if cap and len(agent["positions"]) >= cap:
        return False, f"at its {cap}-position cap: waiting for exits to free cash"
    return True, "ok"


def size_entry(agent, aid, dollars):
    """Per-firm sizing rules from config.AGENTS: a cap on any one entry as a share of the firm
    (so cash is left for the next setup) and a half-size rule while the win rate is poor.
    Returns (dollars, note)."""
    cfg = config.AGENTS.get(aid, {})
    notes = []
    firm = agent["cash"] + float((agent.get("core") or {}).get("cost") or 0) + sum(float(p.get("cost") or 0) for p in agent["positions"].values())
    pct = cfg.get("max_entry_pct")
    if pct and firm > 0 and dollars > firm * pct:
        dollars = firm * pct
        notes.append(f"capped at {pct:.0%} of the firm")
    low = firm * pct * cfg.get("min_entry_share", 0) if pct else 0
    if firm > 0 and dollars < low:
        dollars = low
        notes.append(f"raised to {cfg['min_entry_share']:.0%} of a full position")
    cut = cfg.get("risk_cut")
    closed = agent.get("closed") or 0
    if cut and closed >= cut.get("min_closed", 10) and (agent.get("wins") or 0) / closed < cut["below_win_rate"]:
        dollars *= cut["mult"]
        notes.append(f"half size while win rate {agent.get('wins', 0)}/{closed} is under {cut['below_win_rate']:.0%}")
    return round(dollars, 2), "; ".join(notes)


def check_order(state, aid, cand, instrument, cost):
    """Validate one agent order and record the decision in the compliance log."""
    ok, why = _check_order(state, aid, cand, instrument, cost)
    record(aid, cand, instrument, cost, ok, why, governor_available=available(state["agents"][aid]))
    return ok, why


# ---------------- the compliance officer's daily log ----------------
def record(aid, cand, instrument, cost, ok, why, governor_available=None):
    log = store.load("compliance.json", {})
    day = log.setdefault(store.today(), {"approved": [], "denied": []})
    entry = {"time": store.now_et().isoformat(timespec="seconds"), "agent": aid, "symbol": cand.get("symbol"),
             "instrument": instrument, "side": "buy", "amount": round(float(cost or 0), 2),
             "settled_cash": governor_available, "reason": why}
    if ok:
        entry["outcome"] = "pending"
    day["approved" if ok else "denied"].append(entry)
    for old in sorted(log)[:-30]:              # keep 30 trading days
        log.pop(old, None)
    store.save("compliance.json", log)


def outcome(aid, symbol, result):
    """After an approved order: filled, not filled, or not placed (e.g. no contract fit the budget)."""
    log = store.load("compliance.json", {})
    for e in reversed(log.get(store.today(), {}).get("approved", [])):
        if e["agent"] == aid and e["symbol"] == symbol and e.get("outcome") == "pending":
            e["outcome"] = result
            store.save("compliance.json", log)
            return


def _check_order(state, aid, cand, instrument, cost):
    """Validate one agent order. cost = cash the trade consumes (premium, shares, or spread collateral)."""
    agent = state["agents"][aid]
    cap = config.AGENTS[aid].get("max_open_positions")
    if cap and len(agent["positions"]) >= cap:
        return False, f"at its {cap}-position cap"
    if instrument not in config.AGENTS[aid]["instruments"]:
        return False, f"{instrument} is outside this agent's specialty"
    if instrument in ("call", "put", "spread", "debit_spread") and instrument not in R["options_allowed"]:
        return False, "option type not allowed"
    if instrument in ("put", "debit_spread") and cand.get("direction") != "short":
        return False, "puts only on breakdown setups"
    if aid == "blackswan" and instrument == "stock" and cand["symbol"] not in (
            list(config.INVERSE_ETFS.values()) + list(config.LEVERAGED_INVERSE.values()) + config.SAFE_HAVENS):
        return False, "Black Swan only buys inverse ETFs and safe havens as shares"
    if instrument in ("stock", "call") and cand.get("direction") == "short":
        return False, "no shorting stock (no margin); use puts"
    if cost <= 0:
        return False, "nothing to buy"
    if R["no_margin"] and cost > available(agent) + 1e-6:
        pend = store.unsettled(agent)
        return False, (f"needs ${cost:.2f}, only ${available(agent):.2f} settled cash available"
                       + (f" (${pend:.2f} more settles next trading day)" if pend else " (no margin)"))
    if instrument == "stock" and cost < R["min_stock_trade"]:
        return False, "below minimum trade size"
    if aid != "baseline" and any(p.get("underlying", p["symbol"]) == cand["symbol"] for p in agent["positions"].values()):
        return False, f"already holding {cand['symbol']}"
    cool, out = config.AGENTS[aid].get("stop_cooldown_days"), (agent.get("stopped_out") or {}).get(cand["symbol"])
    if cool and out and (store.now_et().date() - date.fromisoformat(out)).days < cool:
        return False, f"stopped out of {cand['symbol']} on {out}: waiting {cool} days before trying again"
    last = agent["last_exits"].get(cand["symbol"])
    if last and R.get("reentry_cooldown_days") and (store.now_et().date() - date.fromisoformat(last)).days < R["reentry_cooldown_days"]:
        return False, "re-entry cooldown"
    if instrument == "stock" and aid not in ("baseline", "scalper", "hyper"):   # the scalper sells exactly what it buys, same day
        for other, a in state["agents"].items():
            if other != aid and any(p["kind"] == "stock" and p["symbol"] == cand["symbol"] for p in a["positions"].values()):
                return False, f"{cand['symbol']} shares already held by {other} (shared account)"
    return True, "ok"


def update_status(state, aid, equity, min_trade_cost):
    """Apply the race's fail rules. Returns a new status string if it changed."""
    agent = state["agents"][aid]
    if agent["status"] != "active" or not (config.AGENTS[aid]["competing"] or config.AGENTS[aid].get("exhibition")):
        return None
    if equity < config.RACE["eliminate_below"]:
        agent.update(status="eliminated", status_reason=f"equity ${equity:.2f} fell below ${config.RACE['eliminate_below']:.0f}",
                     status_at=store.now_et().isoformat(timespec="seconds"))
        return "eliminated"
    total = round(agent["cash"] - agent["reserved"], 2)          # settling cash still counts: it's coming
    if not agent["positions"] and min_trade_cost is not None and total < min_trade_cost:
        agent.update(status="failed", status_reason=f"${total:.2f} left, cheapest possible trade costs ${min_trade_cost:.2f}",
                     status_at=store.now_et().isoformat(timespec="seconds"))
        return "failed"
    return None
