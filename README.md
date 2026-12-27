# Beat SPY: AI trading firms, $1,000 each, on paper

Each firm got **$1,000** of paper money in a shared Alpaca paper account. The goal is to **beat SPY** bought on the same
day and held. There is no finish line: firms are ranked by how many points of return they are ahead of or behind SPY.

> Settings live in `config.py` (`RACE`, `AGENTS`, `RULES`). If this README and `config.py` disagree, `config.py` wins.

| Firm | What it does | Status |
|---|---|---|
| **Snapback Partners** | Buys sharp dips in stocks above their 200-day average, while SPY is above its own. 10% positions | Racing |
| **Rapid Fire Trading** | Quick VWAP and opening-range trades, new entries 9:45 to 11:00 AM only | Racing |
| **Trend Co.** | Buys 40-day breakouts on 1.2x volume; only its stops sell | Trading, not ranked |
| **Premium House**, **Black Swan & Co.**, **Full Throttle** | Credit spreads, crash bets, aggressive scalps | Not trading |
| **Index Booth (SPY)**, **Monkey Business** | Buy and hold; random picks | Yardsticks |

## Rules (the only things firms can't decide)

- **Cash account.** No margin, no naked options. Money from a sale can be spent the next trading day.
- **Idle cash sits in SPY** (`core.py`). Each trading firm keeps a working reserve (`core_reserve_pct`) and sweeps the rest once a day.
- **Orders are approved at the most they can cost**, and options with a bid-ask gap over 15% of their price are skipped.
- **Stops can be tightened, never loosened.** Below **$10** a firm is eliminated.
- A firm pauses for the day after 30 orders, in case of a software fault.
- Self-tuning is locked until each racing firm has 30 new closed trades.

## Testing a rule before using it

`backtest.py` tests the rules against SPY and places no orders. *Actions → Trading agent race → Run workflow*, task `backtest`,
agent `daily`, `final`, `fair` or `intraday`. Results land in `data/backtest.json`.

What it showed in Dec 2026 (2016 to 2026, costs and next-day settlement included): **no rule tested reliably beats SPY.**
Trend was about 1 point a year ahead on the 2016 large caps, but behind in the first half and sensitive to its settings.
Snapback trailed on every list. What did hold up everywhere: selling breakouts quickly hurts, idle cash hurts, and smaller
Snapback positions do better than bigger ones. Tests on today's large caps look much better than they should, because
today's list leaves out the companies that failed.

## How a run works (every 30 min in market hours)

```
default exits run for every position
-> each active agent sees: its balance, positions, its scanner's setups, its notes, the standings
-> the agent decides: close / tighten stops / open (dollars + instrument) / write a note
-> the rulebook checks every order (cash, instrument, caps, cooldown)
-> orders go to Alpaca paper; every agent's ledger is updated
-> idle cash swept into SPY; fail checks; dashboard data saved and committed
Fridays after the close: each racing firm reviews its full record and, once unlocked, may retune up to 2 of its own
strategy settings (within hard bounds, max 25% of the range per week)
```

## Is the Anthropic API required?

**For the race, yes.** The API is what lets each agent actually make its own decisions.
Without `ANTHROPIC_API_KEY`, the agents fall back to simple default rules (take the top setup with
40% of cash), which is useful for testing but isn't the experiment you want.

Expected cost at current API pricing is roughly **$1–2 per month**:
- Per-run decisions use **Claude Haiku 5.5**, about $0.0007 per decision. Up to ~950 decisions a month,
  and agents with nothing to decide are skipped.
- Weekly reviews and the final post-mortem use **Claude Sonnet 5.5**, which is a few cents each.

Set a monthly spend limit in the Claude Console to be safe. You can change models with the
`BRAIN_MODEL` / `REVIEW_MODEL` repository variables.

## Setup (all from your iPhone)

1. **Alpaca paper keys.** Sign up at alpaca.markets, open the paper account, and generate API
   keys. The paper account's own balance doesn't matter; each agent keeps its own $1,000 ledger.
2. **Anthropic API key.** Create one at console.anthropic.com, add billing, and set a spend limit.
3. **Create a public GitHub repo** and upload every file from the zip, keeping the folders
   (including `.github/workflows/agent.yml`).
4. **Secrets.** *Settings → Secrets and variables → Actions*: add `ALPACA_API_KEY`,
   `ALPACA_API_SECRET`, `ANTHROPIC_API_KEY`.
5. **Optional screener.** *Variables* tab: `SCREENER_URL` = `https://<your-screener>/api/candidates`,
   returning `{"candidates":[{"ticker":"XYZ"}]}`.
6. **Pages.** *Settings → Pages → Deploy from a branch → main / (root)*, then add
   `https://<you>.github.io/<repo>/` to your home screen.
7. **Start.** *Actions → Trading agent race → Run workflow*. From then on it runs itself.

Keys live only in GitHub Secrets. The public repo shows paper trades and agent notes, never keys.

## Controls

- **Pause:** *Actions → Trading agent race → ⋯ → Disable workflow*.
- **New race:** delete the files in `data/` (keep `.gitkeep`) and reset the Alpaca paper account.
- **Change the stakes:** `RACE` and `RULES` in `config.py`.

## Things to know

- **Paper fills are approximate.** The free data feeds are delayed or indicative, and GitHub Actions schedules can drift a few minutes.
- All firms share one Alpaca account, so two agents can't hold shares of the same stock at
  the same time.
