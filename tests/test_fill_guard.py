"""HQ item p20261125curiosity: a reported spread fill above its limit is booked at the limit, so a firm's
cash can't go negative on bad broker data (Black Swan & Co. ALNY, Nov 9 2026)."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import run


def test_fill_above_limit_is_clamped():
    assert run.fill_within_limit(4.15, 0.30) == (0.30, 4.15)


def test_fill_at_or_below_limit_unchanged():
    assert run.fill_within_limit(0.28, 0.30) == (0.28, None)
    assert run.fill_within_limit(0.30, 0.30) == (0.30, None)
