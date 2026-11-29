"""HQ item p20261124curiosity: Snapback skips entries whose stop is wider than 1.5x its average win."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import meanrev


def led(n_wins, pct=2.5):
    return [{"type": "trade_closed", "agent": "meanrev", "pnl": 1.0, "return_pct": pct} for _ in range(n_wins)] + \
           [{"type": "trade_closed", "agent": "meanrev", "pnl": -9.0, "return_pct": -9.0},
            {"type": "trade_closed", "agent": "other", "pnl": 50.0, "return_pct": 50.0},
            {"type": "trade_closed", "agent": "meanrev", "pnl": 99.0, "return_pct": 99.0, "partial": True}]


def test_cap_is_1_5x_average_win():
    assert meanrev.stop_cap_pct(led(10)) == 3.75


def test_no_cap_until_enough_winners():
    assert meanrev.stop_cap_pct(led(7)) is None


def test_can_be_turned_off():
    assert meanrev.stop_cap_pct(led(10), {"mult": None}) is None
