"""Cash-out valuation from the slip's original and latest live odds."""

import math
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta


class CashoutThresholdNotMet(ValueError):
    """Raised when an automatic cash-out value has not reached its threshold."""


LIVE_SCORE_COOLDOWN = timedelta(minutes=3)
LIVE_ODDS_MAX_AGE = timedelta(minutes=2)


def _parse_utc_timestamp(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=UTC)
    return timestamp.astimezone(UTC)


def is_score_cooldown_elapsed(score_changed_at: object, *, now: datetime | None = None) -> bool:
    """Return whether the latest observed score has stayed unchanged for the cooldown."""
    changed = _parse_utc_timestamp(score_changed_at)
    if changed is None:
        return False
    current_time = now.astimezone(UTC) if now is not None else datetime.now(UTC)
    return changed + LIVE_SCORE_COOLDOWN <= current_time


def is_live_quote_usable(
    live_odds: object,
    score_changed_at: object,
    odds_at: object,
    *,
    now: datetime | None = None,
) -> bool:
    """Require a fresh price fetched after the post-score cooldown."""
    if not isinstance(live_odds, (int, float)) or not math.isfinite(live_odds) or live_odds < 1:
        return False
    changed = _parse_utc_timestamp(score_changed_at)
    quoted = _parse_utc_timestamp(odds_at)
    if changed is None or quoted is None:
        return False
    current_time = now.astimezone(UTC) if now is not None else datetime.now(UTC)
    eligible_at = changed + LIVE_SCORE_COOLDOWN
    return eligible_at <= quoted <= current_time and current_time - quoted <= LIVE_ODDS_MAX_AGE


def estimate_cashout(
    total_odds: float,
    units: float,
    legs: Iterable[Mapping[str, object]],
    *,
    now: datetime | None = None,
) -> dict[str, float] | None:
    """Return implied win chance and gross cash-out return, or None if unavailable."""
    unresolved = []
    for leg in legs:
        status = str(leg.get("status", ""))
        if status == "Lost":
            return None
        if status in ("Pending", "Live"):
            odds = leg.get("live_odds") if status == "Live" else leg.get("odds")
            if status == "Live" and not is_live_quote_usable(
                odds,
                leg.get("live_score_changed_at"),
                leg.get("live_odds_at"),
                now=now,
            ):
                return None
            if (
                not isinstance(odds, (int, float))
                or not math.isfinite(odds)
                or odds < 1
            ):
                return None
            unresolved.append(float(odds))

    if (
        not unresolved
        or not math.isfinite(total_odds)
        or total_odds <= 0
        or not math.isfinite(units)
        or units < 0
    ):
        return None

    probability = math.prod(1.0 / odds for odds in unresolved)
    maximum_return = total_odds * units
    return {
        "estimated_chance": min(100.0, probability * 100.0),
        "cashout_value": maximum_return * probability,
    }
