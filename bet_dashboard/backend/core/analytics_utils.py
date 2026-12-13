"""
Analytics utilities for calculating betting statistics and metrics.
This module contains pure functions for analytics calculations.
"""

from datetime import datetime, timedelta, timezone
from typing import Any


def _parse_iso_ts(value: Any) -> datetime | None:
    """Parse an ISO timestamp into an aware datetime; None when it cannot be parsed."""
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(s)
    except ValueError:
        return None
    # DB snapshots are stored without an offset; the project treats them as UTC.
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def calculate_leg_clv(
    selection_odds: float, market_key: str, odds_history: list[dict], match_datetime: Any = None
) -> float | None:
    """Closing Line Value in percentage points (positive = value captured).

    Compares the implied probability at selection odds against the implied
    probability of the closing snapshot — the last history entry whose
    timestamp is before the match kickoff (or the last entry overall when
    kickoff is unknown). Returns None when CLV cannot be computed.
    """
    if not odds_history or selection_odds <= 0:
        return None

    closing = None
    if match_datetime is not None:
        kickoff = _parse_iso_ts(match_datetime)
        if kickoff is not None:
            # parse once per entry, skip unparsable (None) and post-kickoff stamps
            valid = []
            for h in odds_history:
                ts_val = h.get("ts")
                if ts_val:
                    ts = _parse_iso_ts(ts_val)
                    if ts is not None and ts < kickoff:
                        valid.append(h)
            closing = valid[-1] if valid else None
    if closing is None and odds_history:
        closing = odds_history[-1]

    closing_odds = closing.get(market_key) if closing else None
    if not closing_odds or closing_odds <= 0:
        return None

    return round((1.0 / selection_odds - 1.0 / closing_odds) * 100, 2)


def calculate_overall_edge(slips) -> float:
    """
    Calculate overall edge for slips.

    Parameters:
    slips: List of settled slips

    Returns:
    float: Overall edge value
    """
    if not slips:
        return 0.0

    # Filter for settled slips (Won or Lost)
    settled = [s for s in slips if hasattr(s, "slip_status") and _get_status_value(s.slip_status) in ("Won", "Lost")]

    if not settled:
        return 0.0

    n_won = len([s for s in settled if _get_status_value(s.slip_status) == "Won"])
    n_settled = len(settled)
    actual_win_rate = round((n_won / n_settled * 100) if n_settled else 0.0, 2)
    implied_win_rate = round(
        (sum(1.0 / s.total_odds for s in settled if s.total_odds > 0) / n_settled * 100) if n_settled else 0.0, 2
    )

    return round(actual_win_rate - implied_win_rate, 2)


def calculate_rolling_edge(slips, window_days: int) -> list[dict[str, Any]]:
    """
    Calculate rolling edge for slips over a specified window.

    Parameters:
    slips: List of settled slips
    window_days: Number of days for the rolling window

    Returns:
    list of dicts with rolling edge data points
    """
    import pandas as pd

    # Filter for settled slips (Won or Lost)
    settled = [s for s in slips if hasattr(s, "slip_status") and _get_status_value(s.slip_status) in ("Won", "Lost")]

    if not settled:
        return []

    # Prepare data for rolling calculation
    settled_data = [
        {
            "date": s.date_generated[:10],
            "won": _get_status_value(s.slip_status) == "Won",
            "implied": 1.0 / s.total_odds if s.total_odds > 0 else 0.0,
        }
        for s in settled
    ]

    dates = sorted({r["date"] for r in settled_data})
    result = []

    for date_str in dates:
        end_dt = pd.Timestamp(date_str)
        start_dt = end_dt - pd.Timedelta(days=window_days - 1)
        window = [r for r in settled_data if start_dt <= pd.Timestamp(r["date"]) <= end_dt]

        if len(window) < 3:
            continue

        wins = sum(1 for r in window if r["won"])
        n = len(window)
        rolling_wr = wins / n * 100
        rolling_implied = sum(r["implied"] for r in window) / n * 100

        result.append(
            {
                "date": date_str,
                "rolling_edge": round(rolling_wr - rolling_implied, 2),
                "rolling_win_rate": round(rolling_wr, 1),
                "rolling_implied": round(rolling_implied, 1),
                "sample_size": n,
            }
        )

    return result


def calculate_kelly_recommendation(n_won, n_settled, avg_odds, current_bankroll) -> float:
    """Calculates suggested units based on historical performance and current liquid funds."""
    if n_settled == 0 or avg_odds <= 1:
        return 0.0

    win_rate = n_won / n_settled
    b = avg_odds - 1  # Net odds
    p = win_rate
    q = 1 - p

    # Kelly % = (bp - q) / b
    kelly_fraction = (b * p - q) / b

    # Apply the fraction to the current gross_return (treated as bankroll)
    # Using 100 as a floor to prevent 0 units if gross_return is small/zero
    # effective_bankroll = max(current_bankroll, 100.0)
    suggested_units = kelly_fraction * current_bankroll if kelly_fraction > 0 else 0.0

    return round(suggested_units, 2)


def get_rolling_edge_trend(settled_slips) -> dict:
    """Analyzes the edge trend over the last 14 days."""
    today = datetime.now()
    fourteen_days_ago = today - timedelta(days=14)

    # Filter slips from the last 14 days
    recent_slips = [s for s in settled_slips if datetime.strptime(s.date_generated[:10], "%Y-%m-%d") >= fourteen_days_ago]

    if not recent_slips:
        return {"trend": "neutral", "value": 0.0}

    # Split into two 7-day buckets to find the trend
    seven_days_ago = today - timedelta(days=7)
    week_1 = [s for s in recent_slips if datetime.strptime(s.date_generated[:10], "%Y-%m-%d") < seven_days_ago]
    week_2 = [s for s in recent_slips if datetime.strptime(s.date_generated[:10], "%Y-%m-%d") >= seven_days_ago]

    edge_1 = calculate_overall_edge(week_1)
    edge_2 = calculate_overall_edge(week_2)

    diff = edge_2 - edge_1
    if diff > 0.02:
        trend = "growing"
    elif diff < -0.02:
        trend = "declining"
    else:
        trend = "stable"

    return {"trend": trend, "value": round(edge_2, 2)}


def _get_status_value(status) -> str:
    """Extract value from enum or return string representation."""
    if hasattr(status, "value"):
        return status.value
    return str(status)


def _get_units(slip) -> float:
    """Treat a missing stake as paper trading without monetary impact."""
    return 0.0 if slip.units is None else slip.units


def _is_financially_settled(slip) -> bool:
    """A cash-out settles the money even while the prediction is unresolved."""
    return (
        _get_status_value(slip.slip_status) in ("Won", "Lost")
        or getattr(slip, "cashout_return", None) is not None
    )


def _get_realized_profit(slip) -> float | None:
    """Return realized slip P&L when either the outcome or cash-out is settled."""
    units = _get_units(slip)
    cashout_return = getattr(slip, "cashout_return", None)
    if cashout_return is not None:
        return float(cashout_return) - units

    status = _get_status_value(slip.slip_status)
    if status == "Won":
        return (slip.total_odds - 1) * units
    if status == "Lost":
        return -units
    return None


def calculate_initial_bankroll(slips) -> float | None:
    """Infer the opening bankroll from the first settled slip with a stake."""
    staked_slips = [slip for slip in slips if _is_financially_settled(slip) and _get_units(slip) > 0]
    if not staked_slips:
        return None
    first_slip = min(
        staked_slips,
        key=lambda slip: (slip.date_generated, getattr(slip, "slip_id", 0)),
    )
    return _get_units(first_slip)


def calculate_daily_summary(
    slips, profile: str | list[str] | None = None, date_from: str | None = None, date_to: str | None = None
) -> list[dict[str, Any]]:
    """Aggregate settled-slip history into daily P&L rows."""
    settled_slips = [s for s in slips if _is_financially_settled(s)]
    settled_slips.sort(key=lambda x: (x.date_generated, getattr(x, "slip_id", 0)))
    initial_bankroll = calculate_initial_bankroll(settled_slips)

    daily_stats = {}
    for s in settled_slips:
        day = s.date_generated[:10]
        if day not in daily_stats:
            daily_stats[day] = {
                "date": day,
                "slips_count": 0,
                "units_bet": 0.0,
                "units_won": 0.0,
                "won_count": 0,
                "decided_count": 0,
            }

        stats = daily_stats[day]
        stats["slips_count"] += 1
        units = _get_units(s)
        stats["units_bet"] += units
        status = _get_status_value(s.slip_status)
        if status in ("Won", "Lost"):
            stats["decided_count"] += 1
        if status == "Won":
            stats["won_count"] += 1
        realized_profit = _get_realized_profit(s)
        if realized_profit is not None:
            stats["units_won"] += units + realized_profit

    summary = []
    cum_bet = 0.0
    cum_profit = 0.0
    cum_won_count = 0
    cum_decided_count = 0

    sorted_days = sorted(daily_stats.keys())
    for day in sorted_days:
        stats = daily_stats[day]
        profit = stats["units_won"] - stats["units_bet"]

        cum_bet += stats["units_bet"]
        cum_profit += profit
        cum_won_count += stats["won_count"]
        cum_decided_count += stats["decided_count"]

        summary.append(
            {
                "date": day,
                "slips_count": stats["slips_count"],
                "units_bet": round(stats["units_bet"], 2),
                "units_won": round(stats["units_won"], 2),
                "net_profit": round(profit, 2),
                "cumulative_profit": round(cum_profit, 2),
                "cumulative_bet": round(cum_bet, 2),
                "bankroll": round(initial_bankroll + cum_profit, 2) if initial_bankroll is not None else None,
                "roi_percentage": round((cum_profit / cum_bet * 100) if cum_bet else 0, 2),
                "win_rate": round(
                    (cum_won_count / cum_decided_count * 100) if cum_decided_count else 0,
                    2,
                ),
            }
        )

    return summary


def calculate_market_accuracy(slips) -> list[dict[str, Any]]:
    """Compute per-market hit-rate accuracy from settled legs."""
    market_stats: dict[str, dict[str, Any]] = {}
    processed_legs = set()

    for slip in slips:
        for leg in slip.legs:
            leg_status = _get_status_value(leg.status)
            if leg_status not in ("Won", "Lost"):
                continue

            mtype = leg.market or "Unknown"
            fingerprint = (leg.result_url, mtype)
            if fingerprint in processed_legs:
                continue
            processed_legs.add(fingerprint)

            if mtype not in market_stats:
                market_stats[mtype] = {
                    "market": mtype,
                    "won": 0,
                    "lost": 0,
                    "total": 0,
                }

            market_stats[mtype]["total"] += 1
            if leg_status == "Won":
                market_stats[mtype]["won"] += 1
            else:
                market_stats[mtype]["lost"] += 1

    results = []
    for m in market_stats.values():
        m["accuracy"] = round((m["won"] / m["total"] * 100) if m["total"] else 0, 2)
        results.append(m)

    return sorted(results, key=lambda x: x["total"], reverse=True)


def calculate_correlation_data(slips) -> list[dict[str, Any]]:
    """Build source/market correlation datasets for analytics."""
    data = []
    for s in slips:
        slip_status = _get_status_value(s.slip_status)
        profit = _get_realized_profit(s)
        if profit is not None:
            data.append(
                {
                    "legs_count": len(s.legs),
                    "total_odds": round(s.total_odds, 2),
                    "units": _get_units(s),
                    "status": slip_status,
                    "profit": round(profit, 2),
                }
            )
    return data


def _daily_pnl_by_date(slips) -> dict:
    """Aggregate settled-slip profit by calendar date (date -> net P&L)."""
    daily_pnl = {}
    for slip in slips:
        profit = _get_realized_profit(slip)
        if profit is None:
            continue
        units = _get_units(slip)
        if units <= 0:
            continue
        date_str = slip.date_generated.split("T")[0] if "T" in slip.date_generated else slip.date_generated
        date = datetime.strptime(date_str, "%Y-%m-%d")
        daily_pnl[date] = daily_pnl.get(date, 0) + profit
    return daily_pnl


def _scan_current_streak(daily_pnl) -> tuple[str | None, int]:
    """Walk days newest-first; return (day-type, run length) of the current streak."""
    streak_type = None
    streak = 0
    for date in sorted(daily_pnl.keys(), reverse=True):
        pnl = daily_pnl[date]
        if pnl == 0:
            continue
        day_type = "win" if pnl > 0 else "loss"
        if streak_type is None:
            streak_type = day_type
            streak = 1
        elif day_type == streak_type:
            streak += 1
        else:
            break
    return streak_type, streak


def _scan_longest_streaks(daily_pnl) -> tuple[int, int]:
    """Walk days chronologically; return (longest win run, longest loss run)."""
    longest_win = longest_loss = 0
    win_streak = loss_streak = 0
    for date in sorted(daily_pnl.keys()):
        pnl = daily_pnl[date]
        if pnl == 0:
            continue
        if pnl > 0:
            win_streak += 1
            loss_streak = 0
            longest_win = max(longest_win, win_streak)
        else:
            loss_streak += 1
            win_streak = 0
            longest_loss = max(longest_loss, loss_streak)
    return longest_win, longest_loss


def calculate_streak_metrics(slips) -> dict:
    """Calculate streak metrics from daily P&L (break-even days are skipped)."""
    empty = {"current_streak": 0, "longest_win_streak": 0, "longest_loss_streak": 0}
    if not slips:
        return empty

    settled_slips = [s for s in slips if _is_financially_settled(s)]
    if not settled_slips:
        return empty

    daily_pnl = _daily_pnl_by_date(settled_slips)

    streak_type, streak = _scan_current_streak(daily_pnl)
    longest_win, longest_loss = _scan_longest_streaks(daily_pnl)

    current_streak = streak if streak_type == "win" else -streak if streak_type == "loss" else 0

    return {
        "current_streak": current_streak,
        "longest_win_streak": longest_win,
        "longest_loss_streak": longest_loss,
    }


def calculate_profit_factor(settled_slips) -> float:
    """
    Calculate profit factor = sum(wins) / abs(sum(losses))

    Parameters:
    settled_slips: List of settled slips (Won or Lost)

    Returns:
    float: profit factor, 0.0 if no losses
    """
    if not settled_slips:
        return 0.0

    total_wins = 0.0
    total_losses = 0.0

    for slip in settled_slips:
        units = _get_units(slip)
        if units <= 0:
            continue

        profit = _get_realized_profit(slip)
        if profit is None:
            continue
        if profit >= 0:
            total_wins += profit
        else:
            total_losses += -profit

    if total_losses == 0:
        return 0.0

    profit_factor = total_wins / total_losses
    return round(profit_factor, 2)


def calculate_biggest_win_loss(settled_slips) -> dict:
    """
    Calculate biggest win and biggest loss from settled slips.

    Parameters:
    settled_slips: List of settled slips (Won or Lost)

    Returns:
    dict with biggest_win_units and biggest_loss_units
    """
    if not settled_slips:
        return {"biggest_win_units": None, "biggest_loss_units": None}

    biggest_win = None
    biggest_loss = None

    for slip in settled_slips:
        units = _get_units(slip)
        if units <= 0:
            continue

        profit = _get_realized_profit(slip)
        if profit is None:
            continue
        if profit >= 0 and (biggest_win is None or profit > biggest_win):
            biggest_win = profit
        if profit < 0 and (biggest_loss is None or profit < biggest_loss):
            biggest_loss = profit

    return {
        "biggest_win_units": round(biggest_win, 2) if biggest_win is not None else None,
        "biggest_loss_units": round(biggest_loss, 2) if biggest_loss is not None else None,
    }
