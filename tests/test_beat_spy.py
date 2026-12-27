"""Dec 2026 rebuild: approved amount is a real ceiling, whole-history reviews, SPY core, stop cooldown, rule-only exits."""
import os, sys
from datetime import datetime
from zoneinfo import ZoneInfo
import pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import common, config, core, governor, meanrev, review, run, store

ET = ZoneInfo("America/New_York")


class Fake:
    """Fills every order at its limit (options) or at `px` (stock)."""
    def __init__(self, px=600.0, chain=None):
        self.px, self.chain, self.o, self.limits = px, chain or {}, {}, []

    def _add(self, qty, price):
        i = str(len(self.o)); self.o[i] = {"id": i, "status": "filled", "filled_qty": str(qty), "filled_avg_price": str(price)}
        return self.o[i]

    def submit_stock(self, s, q, side, cid): return self._add(q, self.px)
    def submit_mleg(self, legs, q, limit, cid): self.limits.append((q, limit)); return self._add(q, limit)
    def wait_fill(self, i, seconds=20): return self.o[i]
    def option_chain(self, *a, **k): return self.chain
    def option_quotes(self, syms): return {s: self.chain[s]["latestQuote"] for s in syms if s in self.chain}


@pytest.fixture
def books(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(store, "now_et", lambda: datetime(2026, 12, 28, 15, 5, tzinfo=ET))
    monkeypatch.setattr(common, "now_et", store.now_et)
    return store.init_state()


def chain(half):
    """A put spread worth $0.27 at the midpoint whose legs each have a `half`-wide side."""
    q = lambda m: {"bp": max(m - half, 0), "ap": m + half}
    return {"ALNY270219P00120000": {"latestQuote": q(4.27), "greeks": {"delta": -0.40}},
            "ALNY270219P00115000": {"latestQuote": q(4.00), "greeks": {"delta": -0.33}}}


CAND = {"symbol": "ALNY", "price": 150.0, "direction": "short", "stop": 175.0, "atr": 10}


def test_wide_market_is_refused_and_cash_never_goes_negative(books):
    b = Fake(chain=chain(2.0))                                   # the real ALNY case: $54 at the midpoint, about $850 to buy
    books["agents"]["blackswan"]["cash"] = 266.56
    run.open_trade(b, books, "blackswan", CAND, {"instrument": "debit_spread", "dollars": 61.91}, {"params": store.load_params()})
    assert not b.limits and books["agents"]["blackswan"]["cash"] == 266.56


def test_spread_never_costs_more_than_approved(books):
    b = Fake(chain=chain(0.01))
    a = books["agents"]["blackswan"]
    run.open_trade(b, books, "blackswan", CAND, {"instrument": "debit_spread", "dollars": 61.91}, {"params": store.load_params()})
    (n, limit), = b.limits
    ok = list(store.load("compliance.json", {}).values())[0]["approved"][0]["amount"]
    assert n * limit * 100 <= ok + 1e-6 <= 61.91 + 1e-6
    assert a["cash"] == pytest.approx(1000 - n * limit * 100)    # and no spread charge on top of a fill that already paid it


def test_core_sweeps_idle_cash_once_a_day_then_refills(books):
    b, a = Fake(), books["agents"]["meanrev"]
    eq = lambda: run.agent_equity(a, {"SPY": 600.0})
    core.rebalance(b, books, "meanrev", {"SPY": 600.0}, eq())
    assert 195 <= a["cash"] <= 205 and eq() == pytest.approx(1000, abs=0.1)
    assert core.rebalance(b, books, "meanrev", {"SPY": 600.0}, eq()) is None
    a["core_day"], a["cash"] = None, 20.0                        # the cash went into trades
    before = eq()
    core.rebalance(b, books, "meanrev", {"SPY": 600.0}, before)
    assert eq() == pytest.approx(before, abs=0.1)
    assert governor.available(a) == 20.0 and store.unsettled(a) > 100    # the sale can't be spent until tomorrow


def test_paused_and_benchmark_firms_have_no_core(books):
    assert core.rebalance(Fake(), books, "volsell", {"SPY": 600.0}, 1000) is None
    assert core.rebalance(Fake(), books, "baseline", {"SPY": 600.0}, 1000) is None


def test_reviews_see_every_trade(books):
    store.save("ledger.json", [{"type": "trade_closed", "agent": "meanrev", "time": "2026-11-01T10:00:00-05:00", "symbol": "X", "pnl": 1.0}] * 43)
    store.save("journal.json", [])
    assert review.agent_stats("meanrev", books["agents"]["meanrev"], [])["closed_trades"] == 43


def test_no_rebuy_right_after_a_stop(books):
    books["agents"]["meanrev"]["stopped_out"] = {"DT": "2026-12-23"}
    c = {"symbol": "DT", "direction": "long"}
    assert not governor._check_order(books, "meanrev", c, "stock", 50)[0]
    books["agents"]["meanrev"]["stopped_out"] = {"DT": "2026-12-10"}
    assert governor._check_order(books, "meanrev", c, "stock", 50)[0]


def test_snapback_waits_while_spy_is_under_its_200_day(books):
    assert meanrev.entries({"params": store.load_params(), "regime": {"spy_vs_sma200_pct": -1}, "candidates": ["X"], "bars": {}, "prices": {}}) == []


def test_stuck_spread_settles_at_expiry(books):
    import pandas as pd
    a = books["agents"]["blackswan"]
    a["cash"] = -411.0
    a["positions"]["p"] = {"kind": "debit_spread", "symbol": "ALNY", "underlying": "ALNY", "qty": 2, "entry": 4.15, "cost": 850.0, "width": 5.0,
                           "long_strike": 120.0, "short_strike": 115.0, "expiry": "2026-12-18", "mark": 0.0, "opened": "2026-11-09T09:38:36-05:00",
                           "legs": [{"symbol": "a"}, {"symbol": "b"}]}
    b = Fake()
    b.daily_bars = lambda s, days=30: {"ALNY": pd.DataFrame({"close": [117.0, 90.0]}, index=pd.to_datetime(["2026-12-18", "2026-12-21"]))}
    run.close_trade(b, books, "blackswan", "p", "time exit (-10 DTE)")
    assert not a["positions"] and a["cash"] == pytest.approx(-411 + 600)
