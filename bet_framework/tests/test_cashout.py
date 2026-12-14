from datetime import UTC, datetime, timedelta

import pytest

from bet_framework.core.cashout import estimate_cashout, is_live_quote_usable, is_score_cooldown_elapsed


def _live_leg(score_changed_at: datetime, odds_at: datetime, live_odds: float = 1.83) -> dict:
    return {
        "status": "Live",
        "odds": 3.09,
        "live_odds": live_odds,
        "live_score_changed_at": score_changed_at.isoformat(),
        "live_odds_at": odds_at.isoformat(),
    }


def test_live_cashout_waits_for_cooldown_and_a_post_cooldown_price() -> None:
    now = datetime.now(UTC)
    score_changed_at = now - timedelta(minutes=4)
    odds_at = score_changed_at + timedelta(minutes=3, seconds=1)
    leg = _live_leg(score_changed_at, odds_at)

    estimate = estimate_cashout(3.09, 1.0, [leg], now=now)

    assert estimate is not None
    assert estimate["estimated_chance"] == pytest.approx(100 / 1.83)
    assert estimate["cashout_value"] == pytest.approx(3.09 / 1.83)


def test_live_cashout_is_unavailable_during_cooldown_or_when_price_is_stale() -> None:
    now = datetime.now(UTC)
    score_changed_at = now - timedelta(minutes=2)
    leg = _live_leg(score_changed_at, now)

    assert not is_live_quote_usable(leg["live_odds"], leg["live_score_changed_at"], leg["live_odds_at"], now=now)
    assert estimate_cashout(3.09, 1.0, [leg], now=now) is None


def test_score_cooldown_elapsed_requires_a_valid_old_timestamp() -> None:
    now = datetime.now(UTC)

    assert not is_score_cooldown_elapsed((now - timedelta(minutes=2)).isoformat(), now=now)
    assert is_score_cooldown_elapsed((now - timedelta(minutes=4)).isoformat(), now=now)
    assert not is_score_cooldown_elapsed(None, now=now)

    score_changed_at = now - timedelta(minutes=6)
    odds_at = now - timedelta(minutes=3)
    leg = _live_leg(score_changed_at, odds_at)

    assert not is_live_quote_usable(leg["live_odds"], leg["live_score_changed_at"], leg["live_odds_at"], now=now)
    assert estimate_cashout(3.09, 1.0, [leg], now=now) is None
