"""The SPY core: a firm's cash that isn't working on a trade sits in SPY instead of doing nothing.

The goal is to beat SPY, and backtests showed idle cash was the biggest reason the firms fell behind. Each firm
keeps a working reserve of settled cash (core_reserve_pct of its equity) for tomorrow's setups; near the close,
anything above that goes into SPY. When the reserve runs low, some SPY is sold, and that cash settles the next
trading day like any other sale. The core is kept apart from the firm's trades, so it never counts toward its
win rate, position cap or trade history."""
import math

import config
import governor
import store

SWEEP_AFTER = "12:30"        # late enough that the day's setups had first call on the cash (covers 1 PM closes)
MIN_ORDER = 20.0


def value(agent, prices=None):
    c = agent.get("core")
    if not c or not c.get("qty"):
        return 0.0
    px = (prices or {}).get("SPY")
    if px:
        c["last"] = px
    return c["qty"] * (c.get("last") or c["entry"])


def rebalance(b, state, aid, prices, equity):
    """At most one order per firm per day. Returns what it did, or None."""
    from run import _available_qty, _fill, cid
    from broker import AlpacaError
    pct = config.AGENTS[aid].get("core_reserve_pct")
    agent, px = state["agents"][aid], prices.get("SPY")
    if not pct or not px or agent["status"] != "active" or agent.get("core_day") == store.today() \
            or store.now_et().strftime("%H:%M") < SWEEP_AFTER:
        return None
    want, avail, due = pct * equity, governor.available(agent), store.unsettled(agent)
    core = agent.get("core") or {"qty": 0.0, "cost": 0.0, "entry": px, "realized": 0.0}
    try:
        if avail > want * 1.25 and avail - want >= MIN_ORDER:
            qty = math.floor((avail - want) * 0.998 / px * 10000) / 10000      # a hair under, so the fill can't overspend
            o = _fill(b, b.submit_stock("SPY", qty, "buy", cid("core" + aid)))
            if not o:
                return None
            q, fill = float(o["filled_qty"]), float(o["filled_avg_price"])
            cost = round(q * fill, 2)
            core.update(qty=round(core["qty"] + q, 6), cost=round(core["cost"] + cost, 2))
            core["entry"], core["last"] = round(core["cost"] / core["qty"], 4), fill
            agent["cash"] = round(agent["cash"] - cost, 2)
            did = {"side": "buy", "qty": q, "price": fill, "dollars": cost,
                   "why": f"Put idle cash into SPY, keeping ${want:,.0f} ready for trades"}
        elif avail + due < want * 0.5 and core["qty"] * px >= MIN_ORDER:
            qty = min(core["qty"], math.ceil((want - avail - due) / px * 10000) / 10000)
            try:
                sub = b.submit_stock("SPY", qty, "sell", cid("core" + aid))
            except AlpacaError as e:
                left = _available_qty(e)
                if not left:
                    raise
                qty = min(qty, left)
                sub = b.submit_stock("SPY", qty, "sell", cid("core" + aid))
            o = _fill(b, sub)
            if not o:
                return None
            q, fill = float(o["filled_qty"]), float(o["filled_avg_price"])
            got, part = round(q * fill, 2), core["cost"] * min(q / core["qty"], 1)
            core.update(qty=round(max(core["qty"] - q, 0), 6), cost=round(core["cost"] - part, 2), last=fill,
                        realized=round(core.get("realized", 0) + got - part, 2))
            agent["cash"] = round(agent["cash"] + got, 2)
            store.add_unsettled(agent, got, "sold SPY core")
            did = {"side": "sell", "qty": q, "price": fill, "dollars": got,
                   "why": "Sold some SPY to refill trading cash (settles next trading day)"}
        else:
            return None
    except AlpacaError as e:
        store.journal({"type": "error", "agent": aid, "symbol": "SPY", "note": f"SPY core: {str(e)[:160]}"})
        return None
    agent["core"], agent["core_day"] = core, store.today()
    store.ledger({"type": "core", "agent": aid, "symbol": "SPY", **did})
    store.journal({"type": "core", "agent": aid, "symbol": "SPY", "note": f"{did['why']}: {did['side']} ${did['dollars']:,.2f}"})
    return did
