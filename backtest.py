"""Backtests for the firms' rules, against SPY held over the same dates. Read-only: places no orders.

Signals use the day's close and trade at the NEXT day's open, with a cost on every side, so nothing
peeks ahead. Results are split into an earlier and a later half: a rule has to hold up in both.
Stocks are today's large caps, so stock results are flattered by survivorship (losers that dropped out of
the list are missing); use them to compare variants, not as a forecast. ETF results don't have that problem.
Usage: python backtest.py [daily|final|fair|intraday|all]   ->  prints tables, saves data/backtest.json"""
import json
import sys
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

import config
import store

START = "2016-01-04"
SPLIT = "2021-07-01"
COST = 0.0005                       # per side: 5 bps for spread and slippage
SECTORS = ["XLK", "XLF", "XLE", "XLV", "XLY", "XLP", "XLI", "XLB", "XLU"]
BROAD = ["SPY", "QQQ", "IWM", "MDY", "DIA", "EFA", "EEM"]
OTHER = ["SMH", "TLT", "IEF", "GLD", "SHY"]
STOCKS = ("AAPL MSFT NVDA AMZN META GOOGL TSLA AVGO AMD NFLX CRM ADBE ORCL INTC QCOM MU TXN CSCO IBM JPM BAC GS MS WFC C V MA "
          "AXP BLK SPGI XOM CVX COP SLB LLY UNH JNJ PFE MRK ABBV ABT TMO DHR AMGN GILD COST WMT HD LOW NKE MCD SBUX TGT DIS "
          "CMCSA T VZ KO PEP PG PM MO CL BA CAT GE HON UPS UNP DE LMT RTX MMM NEE DUK SO LIN APD FCX NEM PLD AMT SPG F GM "
          "BKNG MAR ADP INTU NOW ISRG MDT SYK CVS CI").split()

# The S&P 100 roughly as it stood in early 2016 (from memory; renamed or taken-over companies may lack data). It includes
# the decade's losers, so it is a much fairer test of the stock rules than today's winners.
OEX_2016 = ("AAPL ABBV ABT ACN AGN AIG ALL AMGN AMZN AXP BA BAC BIIB BK BLK BMY C CAT CELG CL CMCSA COF COP COST CSCO CVS CVX DD "
            "DHR DIS DOW DUK EMR EXC F FDX FOXA GD GE GILD GM GOOGL GS HAL HD HON IBM INTC JNJ JPM KHC KMI KO LLY LMT LOW MA MCD "
            "MDLZ MDT MET MMM MO MON MRK MS MSFT NKE ORCL OXY PEP PFE PG PM PYPL QCOM RTN SBUX SLB SO SPG T TGT TWX TXN UNH UNP "
            "UPS USB UTX V VZ WBA WFC WMT XOM NVDA").split()


def fetch(b, symbols, timeframe, start, end=None):
    """Consolidated-tape history (free for data older than 15 minutes), adjusted for splits and dividends."""
    out, token = {}, None
    while True:
        q = {"symbols": ",".join(symbols), "timeframe": timeframe, "start": start, "feed": "sip", "limit": 10000,
             "adjustment": "all", "end": end or (datetime.now(timezone.utc) - timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")}
        if token:
            q["page_token"] = token
        js = b._d("/v2/stocks/bars", params=q)
        for s, bars in (js.get("bars") or {}).items():
            out.setdefault(s, []).extend((x["t"], x["o"], x["h"], x["l"], x["c"], x["v"]) for x in bars)
        token = js.get("next_page_token")
        if not token:
            break
    fr = {}
    for s, rows in out.items():
        d = pd.DataFrame(rows, columns=["t", "open", "high", "low", "close", "volume"])
        d["t"] = pd.to_datetime(d["t"], utc=True).dt.tz_convert("America/New_York")
        fr[s] = d.set_index("t")
    return fr


def rsi2(c):
    d = c.diff()
    up, dn = d.clip(lower=0), -d.clip(upper=0)
    a, z = up.ewm(alpha=0.5, adjust=False).mean(), dn.ewm(alpha=0.5, adjust=False).mean()
    return 100 - 100 / (1 + a / z.replace(0, np.nan)).fillna(1e9)


def stats(eq, spy):
    def one(e, s):
        yrs = max((e.index[-1] - e.index[0]).days / 365.25, 0.1)
        r = e.pct_change().dropna()
        cagr, sc = (e.iloc[-1] / e.iloc[0]) ** (1 / yrs) - 1, (s.iloc[-1] / s.iloc[0]) ** (1 / yrs) - 1
        return {"cagr": round(cagr * 100, 1), "spy": round(sc * 100, 1), "edge": round((cagr - sc) * 100, 1),
                "max_dd": round((1 - e / e.cummax()).max() * 100, 1),
                "sharpe": round(float(r.mean() / r.std() * 252 ** .5), 2) if r.std() else 0}
    s = spy.reindex(eq.index)
    yr = {}
    for y, g in eq.groupby(eq.index.year):
        if len(g) > 20:
            yr[str(y)] = round(float((g.iloc[-1] / g.iloc[0]) - s[g.index].iloc[-1] / s[g.index].iloc[0]) * 100, 1)
    return {"all": one(eq, s), "early": one(eq[:SPLIT], s[:SPLIT]), "late": one(eq[SPLIT:], s[SPLIT:]), "vs_spy_by_year": yr}


class Panel:
    def __init__(self, fr, cal):
        f = lambda k: pd.DataFrame({s: d[k].groupby(d.index.date).last() for s, d in fr.items()}).reindex(cal)
        self.o, self.h, self.l, self.c, self.v = (f(k) for k in ("open", "high", "low", "close", "volume"))
        for x in (self.o, self.h, self.l, self.c, self.v):
            x.index = pd.to_datetime(x.index)
        c = self.c
        self.sma5, self.sma50, self.sma200 = c.rolling(5).mean(), c.rolling(50).mean(), c.rolling(200).mean()
        tr = pd.concat([(self.h - self.l).stack(), (self.h - c.shift()).abs().stack(), (self.l - c.shift()).abs().stack()], axis=1).max(axis=1).unstack()
        self.atr = tr.reindex(columns=c.columns).rolling(20).mean()
        self.rsi = c.apply(rsi2)
        self.relv = self.v / self.v.rolling(20).mean().shift()


def simulate(P, spy, entry, exit_, size, slots, park=False, start_i=260):
    """Generic long-only book. entry(i) -> ranked symbols at close i; exit_(pos, i) -> reason or None (at close i),
    traded at the next open. park=True keeps unused cash in SPY instead of idle."""
    dates = P.c.index
    O, C = P.o.values, P.c.values
    col = {s: k for k, s in enumerate(P.c.columns)}
    so, sc = spy.o["SPY"].values, spy.c["SPY"].values
    cash, spy_sh, pos, eq, trades = 1.0, 0.0, {}, [], []
    todo_x, todo_e = [], []
    for i in range(start_i, len(dates)):
        for s in todo_x:                                         # exits at today's open
            p = pos.pop(s)
            px = O[i, col[s]]
            px = C[i - 1, col[s]] if np.isnan(px) else px
            cash += p["q"] * px * (1 - COST)
            trades.append((px * (1 - COST)) / (p["e"] * (1 + COST)) - 1)
        total = cash + spy_sh * so[i] + sum(p["q"] * C[i - 1, col[s]] for s, p in pos.items())
        for s in todo_e:
            if len(pos) >= slots or s in pos or np.isnan(O[i, col[s]]):
                continue
            want = total * size
            if park and cash < want and spy_sh > 0:
                sell = min(spy_sh, (want - cash) / (so[i] * (1 - COST)))
                cash += sell * so[i] * (1 - COST); spy_sh -= sell
            d = min(want, cash)
            if d < total * size * 0.3:
                continue
            q = d / (O[i, col[s]] * (1 + COST))
            cash -= d
            pos[s] = {"q": q, "e": O[i, col[s]], "i": i, "hi": O[i, col[s]], "atr": P.atr.values[i - 1, col[s]],
                      "lvl": P.h.values[max(i - 41, 0):i - 1, col[s]].max()}
        if park and cash > 0.02 * total:
            spy_sh += cash * (1 - COST) / so[i]; cash = 0.0
        eq.append(cash + spy_sh * sc[i] + sum(p["q"] * (C[i, col[s]] if not np.isnan(C[i, col[s]]) else p["e"]) for s, p in pos.items()))
        todo_x = [s for s, p in pos.items() if exit_(s, p, i)]
        todo_e = entry(i)
    t = np.array(trades) if trades else np.array([0.0])
    e = pd.Series(eq, index=dates[start_i:])
    r = stats(e, spy.c["SPY"])
    r["trades"] = {"n": len(trades), "win": round(float((t > 0).mean() * 100)), "avg_pct": round(float(t.mean() * 100), 2)}
    return r


def meanrev(P, spy, stop=1.5, hold=5, entry=10, gate=True, size=0.2, slots=5, park=False, names=None):
    names = names or list(P.c.columns)
    col = {s: k for k, s in enumerate(P.c.columns)}
    R, C, S5, S2, A = P.rsi.values, P.c.values, P.sma5.values, P.sma200.values, P.atr.values
    ok = (spy.c["SPY"] > spy.sma200["SPY"]).values
    idx = [col[s] for s in names if s in col]
    cols = P.c.columns

    def ent(i):
        if gate and not ok[i]:
            return []
        c = [k for k in idx if C[i, k] > S2[i, k] and R[i, k] < entry]
        return [cols[k] for k in sorted(c, key=lambda k: R[i, k])][:slots]

    def ex(s, p, i):
        k = col[s]
        return (R[i, k] > 70 or C[i, k] > S5[i, k] or (stop and C[i, k] <= p["e"] - stop * p["atr"]) or i - p["i"] >= hold)
    return simulate(P, spy, ent, ex, size, slots, park)


def breakout(P, spy, look=40, relv=3.0, fail_exit=True, trail=3.0, size=0.1, slots=6, park=False):
    hi = P.h.rolling(look).max().shift().values
    col = {s: k for k, s in enumerate(P.c.columns)}
    C, S5, S2, V = P.c.values, P.sma50.values, P.sma200.values, P.relv.values
    roc = P.c.pct_change(20).values
    cols = P.c.columns

    def ent(i):
        c = [k for k in range(len(cols)) if C[i, k] > hi[i, k] and S5[i, k] > S2[i, k] and V[i, k] >= relv]
        return [cols[k] for k in sorted(c, key=lambda k: -roc[i, k])][:slots]

    def ex(s, p, i):
        k = col[s]
        p["hi"] = max(p["hi"], C[i, k])
        return C[i, k] <= p["hi"] - trail * p["atr"] or (fail_exit and i - p["i"] <= 3 and C[i, k] < p["lvl"])
    return simulate(P, spy, ent, ex, size, slots, park)


def rotation(P, spy, pool, top=3, looks=(63, 126, 252), refuge="SPY", every=21, abs_filter=True, start_i=260, offset=0):
    """Relative strength: each month hold the `top` strongest funds, equal weight. A pick must be above its
    200-day average; an empty slot goes to `refuge` (None = cash)."""
    pool = [s for s in pool if s in P.c.columns]
    mom = sum(P.c[pool] / P.c[pool].shift(n) - 1 for n in looks) / len(looks)
    above = P.c[pool] > P.sma200[pool]
    dates = P.c.index
    w, eq, cash, val, turn = {}, [], 1.0, 1.0, 0
    hold = {}
    pend = None
    for i in range(start_i, len(dates)):
        if pend is not None:
            tot = cash + sum(q * P.o[s].iat[i] for s, q in hold.items())
            tgt = {s: tot * x for s, x in pend.items()}
            for s in set(hold) | set(tgt):
                cur, want = hold.get(s, 0) * P.o[s].iat[i], tgt.get(s, 0)
                if abs(want - cur) < tot * 0.02 and want > 0:
                    continue
                cash -= (want - cur) + abs(want - cur) * COST
                turn += abs(want - cur) / tot
                hold[s] = want / P.o[s].iat[i]
                if want == 0:
                    hold.pop(s)
            pend = None
        eq.append(cash + sum(q * P.c[s].iat[i] for s, q in hold.items()))
        if (i - start_i - offset) % every == 0:
            m = mom.iloc[i].dropna().sort_values(ascending=False)
            pick = [s for s in m.index if (above[s].iat[i] or not abs_filter)][:top]
            pend = {s: 1 / top for s in pick}
            if len(pick) < top and refuge:
                pend[refuge] = pend.get(refuge, 0) + (top - len(pick)) / top
    r = stats(pd.Series(eq, index=dates[start_i:]), spy.c["SPY"])
    r["turnover_per_year"] = round(turn / (len(eq) / 252), 1)
    return r


def line(name, r):
    a, e, l = r["all"], r["early"], r["late"]
    t = r.get("trades")
    print(f"{name:<46} CAGR {a['cagr']:>5} (SPY {a['spy']}) edge {a['edge']:>5} | early {e['edge']:>5} late {l['edge']:>5} | "
          f"DD {a['max_dd']:>4} Sh {a['sharpe']:>4}" + (f" | n={t['n']} win {t['win']}% avg {t['avg_pct']}%" if t else ""))
    print("   vs SPY by year:", r["vs_spy_by_year"])


def daily(b):
    fr = {}
    syms = BROAD + SECTORS + OTHER + STOCKS
    for i in range(0, len(syms), 20):
        fr.update(fetch(b, syms[i:i + 20], "1Day", START))
    cal = sorted(set(fr["SPY"].index.date))
    print("days", len(cal), cal[0], cal[-1], "symbols", len(fr))
    E = Panel({s: fr[s] for s in BROAD + SECTORS + OTHER if s in fr}, cal)
    S = Panel({s: fr[s] for s in STOCKS if s in fr}, cal)
    out = {}

    def go(name, r):
        out[name] = r
        line(name, r)
    h = E.c["SPY"].iloc[260:] / E.c["SPY"].iloc[260]
    go("SPY held", stats(h, E.c["SPY"]))
    print("\n-- Trend Co. (stocks) --")
    go("breakout: today's rules", breakout(S, E))
    go("breakout: no early 'failed' exit", breakout(S, E, fail_exit=False))
    go("breakout: volume 1.2x, no early exit", breakout(S, E, relv=1.2, fail_exit=False))
    go("breakout: volume 1.2x, no early, 16% x6", breakout(S, E, relv=1.2, fail_exit=False, size=0.166))
    go("breakout: same + idle cash in SPY", breakout(S, E, relv=1.2, fail_exit=False, size=0.166, park=True))
    go("breakout: today's + idle cash in SPY", breakout(S, E, park=True))
    print("\n-- Rotation (ETFs, no survivorship bias) --")
    P1, P2 = BROAD + SECTORS + ["SMH", "GLD", "TLT"], ["QQQ"] + SECTORS
    for nm, pool in (("wide", P1), ("sectors+QQQ", P2), ("sectors", SECTORS)):
        for top in (1, 2, 3, 4):
            go(f"rotation {nm} top{top}, refuge SPY", rotation(E, E, pool, top))
    go("rotation wide top3, refuge IEF", rotation(E, E, P1, 3, refuge="IEF"))
    go("rotation wide top3, 6m only", rotation(E, E, P1, 3, looks=(126,)))
    go("rotation wide top3, 12m only", rotation(E, E, P1, 3, looks=(252,)))
    go("rotation wide top3, 3m only", rotation(E, E, P1, 3, looks=(63,)))
    for off in (5, 10, 15):
        go(f"rotation wide top3, start day +{off}", rotation(E, E, P1, 3, offset=off))
    go("rotation wide top3, weekly", rotation(E, E, P1, 3, every=5))
    print("\n-- Snapback (stocks) --")
    for st in (1.5, 2.5, 4, None):
        for hd in (5, 10):
            go(f"snapback stop {st} ATR, {hd}d, SPY gate", meanrev(S, E, stop=st, hold=hd))
    go("snapback stop 1.5, 5d, no gate", meanrev(S, E, gate=False))
    go("snapback no stop, 10d, no gate", meanrev(S, E, stop=None, hold=10, gate=False))
    go("snapback stop 1.5 5d + idle cash in SPY", meanrev(S, E, park=True))
    go("snapback stop 4 10d + idle cash in SPY", meanrev(S, E, stop=4, hold=10, park=True))
    go("snapback no stop 10d + idle cash in SPY", meanrev(S, E, stop=None, hold=10, park=True))
    print("\n-- Snapback (ETFs only) --")
    go("snapback ETFs stop 1.5, 5d", meanrev(E, E, names=BROAD + SECTORS))
    go("snapback ETFs no stop, 10d", meanrev(E, E, stop=None, hold=10, names=BROAD + SECTORS))
    go("snapback ETFs no stop 10d + SPY", meanrev(E, E, stop=None, hold=10, names=BROAD + SECTORS, park=True))
    return out


def live_book(P, spy, entry, exit_, size, slots, reserve, start_i=260):
    """The book as the firms really run it: cash account (every sale settles the next day), a working reserve of
    settled cash, and everything above the reserve held in SPY. reserve=1 means no SPY core (all cash)."""
    dates, O, C = P.c.index, P.o.values, P.c.values
    col = {s: k for k, s in enumerate(P.c.columns)}
    so, sc = spy.o["SPY"].values, spy.c["SPY"].values
    cash, due, core, pos, eq, trades, todo_x, todo_e = 1.0, 0.0, 0.0, {}, [], [], [], []
    for i in range(start_i, len(dates)):
        cash, due = cash + due, 0.0
        for s in todo_x:
            p = pos.pop(s)
            px = O[i, col[s]] if not np.isnan(O[i, col[s]]) else C[i - 1, col[s]]
            due += p["q"] * px * (1 - COST)
            trades.append((px * (1 - COST)) / (p["e"] * (1 + COST)) - 1)
        val = lambda px: sum(p["q"] * (px[col[s]] if not np.isnan(px[col[s]]) else p["e"]) for s, p in pos.items())
        total = cash + due + core * so[i] + val(C[i - 1])
        for s in todo_e:
            if len(pos) >= slots or s in pos or np.isnan(O[i, col[s]]):
                continue
            d = min(total * size, cash)
            if d < total * size * 0.4:
                break
            cash -= d
            pos[s] = {"q": d / (O[i, col[s]] * (1 + COST)), "e": O[i, col[s]], "i": i, "hi": O[i, col[s]],
                      "atr": P.atr.values[i - 1, col[s]], "lvl": P.h.values[max(i - 41, 0):i - 1, col[s]].max()}
        total = cash + due + core * sc[i] + val(C[i])
        want = reserve * total                                   # near the close: sweep or refill
        if reserve < 1 and cash > want * 1.25:
            core += (cash - want) * (1 - COST) / sc[i]; cash = want
        elif reserve < 1 and cash + due < want * 0.5 and core > 0 and len(pos) < slots:
            sell = min(core, (want - cash - due) / sc[i]); core -= sell; due += sell * sc[i] * (1 - COST)
        eq.append(cash + due + core * sc[i] + val(C[i]))
        todo_x = [s for s, p in pos.items() if exit_(s, p, i)]
        todo_e = entry(i)
    t = np.array(trades or [0.0])
    r = stats(pd.Series(eq, index=dates[start_i:]), spy.c["SPY"])
    r["trades"] = {"n": len(trades), "win": round(float((t > 0).mean() * 100)), "avg_pct": round(float(t.mean() * 100), 2)}
    return r


def final(b):
    """The rules the firms actually run, with real cash-account settlement."""
    fr, syms = {}, list(dict.fromkeys(BROAD + SECTORS + OTHER + STOCKS))
    for i in range(0, len(syms), 20):
        fr.update(fetch(b, syms[i:i + 20], "1Day", START))
    cal = sorted(set(fr["SPY"].index.date))
    E = Panel({s: fr[s] for s in BROAD + SECTORS + OTHER if s in fr}, cal)
    S = Panel({s: fr[s] for s in STOCKS if s in fr}, cal)
    global simulate
    plain, out = simulate, {}
    for label, res in (("no SPY core", 1), ("SPY core", None)):
        def sim(P, spy, ent, ex, size, slots, park=False):
            return live_book(P, spy, ent, ex, size, slots, res or size)
        simulate = sim
        for nm, f in (("trend 3x volume (old)", lambda: breakout(S, E, relv=3.0, size=.166)),
                      ("trend 1.2x volume", lambda: breakout(S, E, relv=1.2, size=.166, fail_exit=False)),
                      ("trend 1.2x volume, quick-fail exit", lambda: breakout(S, E, relv=1.2, size=.166)),
                      ("trend 1.2x volume, half size", lambda: breakout(S, E, relv=1.2, size=.083, fail_exit=False)),
                      ("snapback 1.5 ATR stop (old)", lambda: meanrev(S, E, stop=1.5, hold=5)),
                      ("snapback 4 ATR stop", lambda: meanrev(S, E, stop=4, hold=5)),
                      ("snapback 4 ATR stop, 10% size", lambda: meanrev(S, E, stop=4, hold=5, size=.1))):
            out[f"{nm} / {label}"] = r = f()
            line(f"{nm} / {label}", r)
    simulate = plain
    return out


def fair(b):
    """The survivorship check: the same rules on the 2016 list and on ETFs, next to simply holding the whole list."""
    fr, syms = {}, list(dict.fromkeys(BROAD + SECTORS + OTHER + STOCKS + OEX_2016))
    for i in range(0, len(syms), 20):
        fr.update(fetch(b, syms[i:i + 20], "1Day", START))
    cal = sorted(set(fr["SPY"].index.date))
    E = Panel({s: fr[s] for s in BROAD + SECTORS + OTHER if s in fr}, cal)
    global simulate
    plain, out = simulate, {}

    def sim(P, spy, ent, ex, size, slots, park=False):
        return live_book(P, spy, ent, ex, size, slots, size)
    simulate = sim
    for label, names in (("2016 list", OEX_2016), ("today's list", STOCKS), ("ETFs", BROAD + SECTORS + ["SMH", "GLD", "TLT"])):
        P = Panel({s: fr[s] for s in names if s in fr}, cal)
        print("\n--", label, len(P.c.columns), "symbols with data; missing", [s for s in names if s not in fr])
        r = P.c.pct_change().iloc[260:].mean(axis=1)
        eq = (1 + r).cumprod()
        tests = [("hold the whole list, equal weight", lambda: stats(eq, E.c["SPY"]))]
        for v in (1.0, 1.2, 1.5, 2.0):
            tests.append((f"breakout {v}x volume", lambda v=v: breakout(P, E, relv=v, size=.166, fail_exit=False)))
        for lk in (20, 55, 100):
            tests.append((f"breakout {lk}-day, 1.2x", lambda lk=lk: breakout(P, E, look=lk, relv=1.2, size=.166, fail_exit=False)))
        tests += [("breakout 1.2x, trail 5 ATR", lambda: breakout(P, E, relv=1.2, size=.166, fail_exit=False, trail=5)),
                  ("breakout 1.2x, half size", lambda: breakout(P, E, relv=1.2, size=.083, fail_exit=False)),
                  ("breakout 1.2x, quick-fail exit", lambda: breakout(P, E, relv=1.2, size=.166)),
                  ("snapback 1.5 ATR", lambda: meanrev(P, E, stop=1.5, hold=5)),
                  ("snapback 1.5 ATR, 10% size", lambda: meanrev(P, E, stop=1.5, hold=5, size=.1)),
                  ("snapback 2.5 ATR", lambda: meanrev(P, E, stop=2.5, hold=5))]
        for nm, f in tests:
            out[f"{label}: {nm}"] = x = f()
            line(f"{label}: {nm}", x)
    simulate = plain
    return out


def intraday(b, days=365):
    """Rapid Fire's VWAP bounce on 1-minute bars, scored by hour. Mirrors scalper.find_setup / exit_reason."""
    syms = ["SPY", "QQQ", "IWM", "NVDA", "AMD", "TSLA", "AAPL", "MU", "META", "XLV"]
    start = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
    rows = []
    for s in syms:
        d = fetch(b, [s], "1Min", start)[s].between_time("09:30", "15:59")
        for day, g in d.groupby(d.index.date):
            if len(g) < 300:
                continue
            c, h, l, v = (g[k].values for k in ("close", "high", "low", "volume"))
            tp = (h + l + c) / 3
            vw = np.cumsum(tp * v) / np.maximum(np.cumsum(v), 1)
            e9, e21 = pd.Series(c).ewm(span=9, adjust=False).mean().values, pd.Series(c).ewm(span=21, adjust=False).mean().values
            av = pd.Series(v).rolling(20).mean().values
            mins = (g.index.hour * 60 + g.index.minute).values
            busy = -1
            for i in range(20, len(c) - 2, 2):
                if i <= busy or mins[i] < 585 or mins[i] > 930:
                    continue
                px = c[i]
                ext = (px / vw[i] - 1) * 100
                if not (0 <= ext <= 0.875 and e9[i] > e21[i] and l[i - 3:i + 1].min() <= vw[i] * 1.0015 and px > h[i - 1]
                        and v[i - 2:i + 1].mean() >= 1.5 * av[i]):
                    continue
                en, j = c[i + 1], i + 1
                peak = 0
                while True:
                    j += 2
                    if j >= len(c) or mins[j] >= 950:
                        j = min(j, len(c) - 1); break
                    gain = (c[j] / en - 1) * 100
                    peak = max(peak, gain)
                    if gain >= .4 or gain <= -.3 or (peak >= .24 and gain <= .05) or c[j] < vw[j] * .998 or j - i >= 46:
                        break
                rows.append((s, str(day), int(mins[i] // 60), (c[j] / en - 1) * 100))
                busy = j
    t = pd.DataFrame(rows, columns=["sym", "day", "hour", "ret"])
    cost = 0.02                    # percent, round trip, for the most liquid names (1 bp a side)
    out = {}
    print("\n-- Rapid Fire VWAP bounce, 1-minute bars, last", days, "days, average % per trade before / after 0.02% cost --")
    half = t["day"].sort_values().iloc[len(t) // 2]
    for nm, g in [("all", t), ("before 11", t[t.hour < 11]), ("11 and later", t[t.hour >= 11]), ("index ETFs", t[t.sym.isin(["SPY", "QQQ", "IWM"])]),
                  ("first half", t[t.day < half]), ("second half", t[t.day >= half]),
                  ("before 11, first half", t[(t.hour < 11) & (t.day < half)]), ("before 11, second half", t[(t.hour < 11) & (t.day >= half)])] + \
                 [(f"hour {k}", g) for k, g in t.groupby("hour")]:
        se = g.ret.std() / max(len(g), 1) ** .5
        out[nm] = {"n": len(g), "win": round((g.ret > cost).mean() * 100), "avg": round(g.ret.mean(), 4), "net": round(g.ret.mean() - cost, 4), "t": round((g.ret.mean() - cost) / se, 2) if se else 0}
        print(f"{nm:<26}", out[nm])
    return out


if __name__ == "__main__":
    from broker import Broker
    what = sys.argv[1] if len(sys.argv) > 1 else "all"
    b, res = Broker(), store.load("backtest.json", {})
    if what in ("daily", "all"):
        res["daily"] = daily(b)
    if what in ("final", "all"):
        res["final"] = final(b)
    if what in ("fair", "all"):
        res["fair"] = fair(b)
    if what in ("intraday", "all"):
        res["intraday"] = intraday(b)
    res["made_at"] = store.now_et().isoformat(timespec="minutes")
    store.save("backtest.json", json.loads(json.dumps(res, default=float)))
