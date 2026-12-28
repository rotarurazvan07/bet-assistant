"""Analytics API: aggregated stats and chart datasets."""

import math
from datetime import datetime, timezone

# Import analytics utilities
from core.analytics_utils import (
    _get_units,
    calculate_correlation_data,
    calculate_daily_summary,
    calculate_leg_clv,
    calculate_market_accuracy,
    calculate_rolling_edge,
)
from fastapi import APIRouter, Request
from utils.json_utils import sanitize_floats
from utils.profile_utils import get_profile_params

from bet_framework.markets.enums import MarketKey
from bet_framework.markets.keys import stripped_key

WILSON_Z_90 = 1.645  # two-sided 90% Wilson interval
INSIGHT_MIN_SAMPLE_SIZE = 10
INSIGHT_MIN_EDGE = 2.0


def _wilson_lower_bound(c: int, n: int) -> float:
    """Lower bound of the two-sided 90% Wilson score interval for c/n."""
    if n <= 0:
        return 0.0
    p = c / n
    z = WILSON_Z_90
    denom = 1 + z * z / n
    center = p + z * z / (2 * n)
    variance = max(0.0, p * (1 - p) / n + z * z / (4 * n * n))
    margin = z * math.sqrt(variance)
    return max(0.0, min(1.0, (center - margin) / denom))


def _recency_weight(latest_date_str: str | None) -> float:
    """Recency weight from the age in days of the latest qualifying prediction."""
    if not latest_date_str:
        return 0.2
    try:
        latest_dt = datetime.fromisoformat(latest_date_str.replace("Z", "+00:00"))
        if latest_dt.tzinfo is None:
            latest_dt = latest_dt.replace(tzinfo=timezone.utc)
        age_days = (datetime.now(timezone.utc) - latest_dt).days
    except (ValueError, AttributeError):
        return 0.2
    if age_days < 7:
        return 1.0
    if age_days < 30:
        return 0.8
    if age_days < 90:
        return 0.5
    return 0.2


def _trust_score(correct: int, total: int, latest_date_str: str | None) -> tuple[float, float]:
    """Return (trust_score, recency_weight) for a source's settled predictions."""
    base = _wilson_lower_bound(correct, total)
    rw = _recency_weight(latest_date_str)
    return round(base * rw, 6), rw


router = APIRouter(prefix="/api/analytics", tags=["analytics"])


def _get(request: Request):
    """Dependency: yield the shared AppLogic instance."""
    return request.app.state.app_logic


def _get_status_value(status) -> str:
    """Extract a status field from a row dict with a default."""
    if hasattr(status, "value"):
        return status.value
    return str(status)


def _is_settled_or_cashed_out(slip) -> bool:
    """Include actual outcomes and cash-outs without redefining the outcome."""
    return _get_status_value(slip.slip_status) in ("Won", "Lost") or getattr(slip, "cashout_return", None) is not None


# ── Drawdown ───────────────────────────────────────────────────────────────────


def _drawdown_data(history: list[dict]) -> list[dict]:
    """Build drawdown series rows from history."""
    if not history:
        return []
    peak = 0.0
    result = []
    for day in history:
        cum = day["cumulative_profit"]
        peak = max(peak, cum)
        result.append(
            {
                "date": day["date"],
                "drawdown": round(cum - peak, 2),
                "peak": round(peak, 2),
                "cumulative_profit": cum,
            }
        )
    return result


# ── Market breakdown (with per-leg implied win rate) ───────────────────────────


def _market_breakdown(slips) -> list[dict]:
    # data: market -> { "market": str, "unique_legs": set, "won": 0, "lost": 0, "sum_odds": 0.0, "sum_implied": 0.0, "net_profit": 0.0 }
    """Aggregate market hit/miss counts into breakdown rows."""
    data: dict[str, dict] = {}

    # Track unique legs to count them only once for win/loss but aggregate profit
    # fingerprint: (result_url, market)
    processed_legs = set()

    for slip in slips:
        if not _is_settled_or_cashed_out(slip):
            continue
        n_legs = max(len(slip.legs), 1)
        per_leg_stake = _get_units(slip) / n_legs

        for leg in slip.legs:
            l_status = _get_status_value(leg.status)
            if l_status not in ("Won", "Lost"):
                continue

            m = str(leg.market)
            if m not in data:
                data[m] = {
                    "market": m,
                    "legs": 0,
                    "won": 0,
                    "lost": 0,
                    "sum_odds": 0.0,
                    "sum_implied": 0.0,
                    "net_profit": 0.0,
                    "clv_sum": 0.0,
                    "clv_count": 0,
                }

            clv = calculate_leg_clv(
                leg.odds,
                stripped_key(str(leg.market)),
                getattr(leg, "odds_history", None) or [],
                getattr(leg, "datetime", None),
            )
            if clv is not None:
                data[m]["clv_sum"] += clv
                data[m]["clv_count"] += 1

            # Always aggregate profit (money is real even if leg is duplicated)
            if l_status == "Won":
                data[m]["net_profit"] += (leg.odds - 1) * per_leg_stake
            else:
                data[m]["net_profit"] -= per_leg_stake

            # Only count win/loss and odds once per unique prediction
            fingerprint = (leg.result_url, m)
            if fingerprint not in processed_legs:
                processed_legs.add(fingerprint)
                data[m]["legs"] += 1
                data[m]["sum_odds"] += leg.odds
                data[m]["sum_implied"] += (1.0 / leg.odds) if leg.odds > 0 else 0.0
                if l_status == "Won":
                    data[m]["won"] += 1
                else:
                    data[m]["lost"] += 1

    result = []
    for m, d in data.items():
        total = d["legs"]
        win_rate = round(d["won"] / total * 100, 1) if total else 0.0
        implied = round(d["sum_implied"] / total * 100, 1) if total else 0.0
        result.append(
            {
                "market": m,
                "legs": total,
                "won": d["won"],
                "lost": d["lost"],
                "win_rate": win_rate,
                "implied_win_rate": implied,
                "edge": round(win_rate - implied, 1),
                "avg_odds": round(d["sum_odds"] / total, 2) if total else 0.0,
                "net_profit": round(d["net_profit"], 2),
                "clv_pct": round(d["clv_sum"] / d["clv_count"], 2) if d["clv_count"] else None,
            }
        )
    return sorted(result, key=lambda x: x["edge"], reverse=True)


# ── League breakdown (same pattern as market) ──────────────────────────────────


def _league_breakdown(slips) -> list[dict]:
    """Aggregate league hit/miss counts into breakdown rows."""
    data: dict[str, dict] = {}
    processed_legs = set()

    for slip in slips:
        if not _is_settled_or_cashed_out(slip):
            continue
        n_legs = max(len(slip.legs), 1)
        per_leg_stake = _get_units(slip) / n_legs

        for leg in slip.legs:
            l_status = _get_status_value(leg.status)
            if l_status not in ("Won", "Lost"):
                continue

            lg = getattr(leg, "league", None) or "Unknown"
            if lg not in data:
                data[lg] = {
                    "league": lg,
                    "legs": 0,
                    "won": 0,
                    "lost": 0,
                    "sum_odds": 0.0,
                    "sum_implied": 0.0,
                    "net_profit": 0.0,
                    "clv_sum": 0.0,
                    "clv_count": 0,
                }

            clv = calculate_leg_clv(
                leg.odds,
                stripped_key(str(leg.market)),
                getattr(leg, "odds_history", None) or [],
                getattr(leg, "datetime", None),
            )
            if clv is not None:
                data[lg]["clv_sum"] += clv
                data[lg]["clv_count"] += 1

            # Always aggregate profit
            if l_status == "Won":
                data[lg]["net_profit"] += (leg.odds - 1) * per_leg_stake
            else:
                data[lg]["net_profit"] -= per_leg_stake

            # Only count win/loss and odds once per unique prediction
            fingerprint = (leg.result_url, leg.market)
            if fingerprint not in processed_legs:
                processed_legs.add(fingerprint)
                data[lg]["legs"] += 1
                data[lg]["sum_odds"] += leg.odds
                data[lg]["sum_implied"] += (1.0 / leg.odds) if leg.odds > 0 else 0.0
                if l_status == "Won":
                    data[lg]["won"] += 1
                else:
                    data[lg]["lost"] += 1

    result = []
    for lg, d in data.items():
        total = d["legs"]
        win_rate = round(d["won"] / total * 100, 1) if total else 0.0
        implied = round(d["sum_implied"] / total * 100, 1) if total else 0.0
        result.append(
            {
                "league": lg,
                "legs": total,
                "won": d["won"],
                "lost": d["lost"],
                "win_rate": win_rate,
                "implied_win_rate": implied,
                "edge": round(win_rate - implied, 1),
                "avg_odds": round(d["sum_odds"] / total, 2) if total else 0.0,
                "net_profit": round(d["net_profit"], 2),
                "clv_pct": round(d["clv_sum"] / d["clv_count"], 2) if d["clv_count"] else None,
            }
        )
    return sorted(result, key=lambda x: x["edge"], reverse=True)


# ── Source Reliability Breakdown ────────────────────────────────────────────────


def _predict_outcome_from_score(home_goals: int, away_goals: int, market_label: str, market_type: str) -> str:
    """Predict outcome for a market based on a score prediction."""
    total_goals = home_goals + away_goals

    def _result() -> str:
        if home_goals > away_goals:
            return "HOME"
        if home_goals == away_goals:
            return "DRAW"
        return "AWAY"

    def _double_chance() -> str:
        if home_goals > away_goals:
            return "DC_1X"
        if home_goals == away_goals:
            return "DC_X2"
        return "DC_12"

    def _over_under(threshold: float, suffix: str) -> str:
        return f"OVER_{suffix}" if total_goals > threshold else f"UNDER_{suffix}"

    # Dispatch table keyed by canonical MarketType values - replaces the
    # if/elif ladder that replicated the enum by hand. Return values are the
    # exact historical suffix strings (OVER_25/UNDER_25/...).
    handlers = {
        "result": _result,
        f"over_under_{MarketKey.OVER_25.value.split('_')[-1]}": lambda: _over_under(2.5, "25"),
        f"over_under_{MarketKey.OVER_15.value.split('_')[-1]}": lambda: _over_under(1.5, "15"),
        f"over_under_{MarketKey.OVER_05.value.split('_')[-1]}": lambda: _over_under(0.5, "05"),
        f"over_under_{MarketKey.OVER_35.value.split('_')[-1]}": lambda: _over_under(3.5, "35"),
        f"over_under_{MarketKey.OVER_45.value.split('_')[-1]}": lambda: _over_under(4.5, "45"),
        "btts": lambda: "BTTS_YES" if home_goals > 0 and away_goals > 0 else "BTTS_NO",
        "double" + chr(95) + "chance": _double_chance,
    }

    handler = handlers.get(market_type)
    return handler() if handler else "UNKNOWN"


# Outcome string that a given canonical market key corresponds to — the side
# that wins when the leg's market is settled. Used to tell whether a source
# endorsed the picked side (for CLV attribution), independent of the actual
# match result.
_PICKED_OUTCOME_BY_KEY = {
    "home": "HOME",
    "draw": "DRAW",
    "away": "AWAY",
    "over_25": "OVER_25",
    "under_25": "UNDER_25",
    "over_15": "OVER_15",
    "under_15": "UNDER_15",
    "over_05": "OVER_05",
    "under_05": "UNDER_05",
    "over_35": "OVER_35",
    "under_35": "UNDER_35",
    "over_45": "OVER_45",
    "under_45": "UNDER_45",
    MarketKey.BTTS_YES.value: "BTTS_YES",
    MarketKey.BTTS_NO.value: "BTTS_NO",
    "dc_1x": "DC_1X",
    "dc_12": "DC_12",
    "dc_x2": "DC_X2",
}


def _picked_outcome(market_label: str) -> str:
    """Outcome string of the side the leg picked, from its canonical market key."""
    return _PICKED_OUTCOME_BY_KEY.get(stripped_key(str(market_label)), "UNKNOWN")


def _source_market_correlation(slips) -> dict:
    """
    Compute Source x Market correlation matrix showing prediction performance per market.

    Returns:
        {
            "sources": [...],
            "markets": [...],
            "matrix": {
                "source_name": {
                    "market": { "win_rate": float, "edge": float, "total": int }
                }
            }
        }
    """
    source_data: dict[str, dict] = {}
    sources_set = set()
    markets_set = set()

    for slip in slips:
        if not _is_settled_or_cashed_out(slip):
            continue

        for leg in slip.legs:
            l_status = _get_status_value(leg.status)
            if l_status not in ("Won", "Lost"):
                continue

            predictions = getattr(leg, "predictions", None)
            if not predictions:
                continue

            final_score = getattr(leg, "final_score", None)
            if not final_score:
                continue

            try:
                actual_home, actual_away = map(int, final_score.split(":"))
            except (ValueError, AttributeError):
                continue

            market_label = str(leg.market)
            market_type = str(leg.market_type)
            actual_outcome = _predict_outcome_from_score(actual_home, actual_away, market_label, market_type)

            markets_set.add(market_label)

            for pred in predictions:
                source = pred.get("source", "unknown")
                pred_home = pred.get("home", 0)
                pred_away = pred.get("away", 0)

                sources_set.add(source)

                if source not in source_data:
                    source_data[source] = {}
                if market_label not in source_data[source]:
                    source_data[source][market_label] = {
                        "correct": 0,
                        "total": 0,
                        "sum_implied": 0.0,
                    }

                source_data[source][market_label]["total"] += 1
                source_data[source][market_label]["sum_implied"] += (1.0 / leg.odds) if leg.odds > 0 else 0.0

                predicted_outcome = _predict_outcome_from_score(pred_home, pred_away, market_label, market_type)
                is_correct = predicted_outcome == actual_outcome

                if is_correct:
                    source_data[source][market_label]["correct"] += 1

    # Build matrix
    matrix = {}
    for source in sorted(sources_set):
        matrix[source] = {}
        for market in sorted(markets_set):
            data = source_data.get(source, {}).get(market, {"correct": 0, "total": 0, "sum_implied": 0.0})
            total = data["total"]
            win_rate = round(data["correct"] / total * 100, 1) if total else 0.0
            implied_win_rate = round(data["sum_implied"] / total * 100, 1) if total else 0.0
            matrix[source][market] = {
                "win_rate": win_rate,
                "edge": round(win_rate - implied_win_rate, 1),
                "total": total,
            }

    return {
        "sources": sorted(sources_set),
        "markets": sorted(markets_set),
        "matrix": matrix,
    }


def _source_breakdown(slips) -> list[dict]:
    """
    Analyze source reliability by looking at per-leg predictions.

    For each source, track:
    - Total predictions made
    - Correct predictions (computed from final_score)
    - Accuracy rate
    - Markets they predict well/poorly
    - Mean Absolute Error (MAE) for score predictions
    - Trust score (Wilson lower bound x recency weight) with latest prediction date
    """
    source_data: dict[str, dict] = {}

    for slip in slips:
        if not _is_settled_or_cashed_out(slip):
            continue

        for leg in slip.legs:
            l_status = _get_status_value(leg.status)
            if l_status not in ("Won", "Lost"):
                continue

            # Get predictions for this leg
            predictions = getattr(leg, "predictions", None)
            if not predictions:
                continue

            # Get final score for this leg
            final_score = getattr(leg, "final_score", None)
            if not final_score:
                continue  # Skip legs without final score

            try:
                actual_home, actual_away = map(int, final_score.split(":"))
            except (ValueError, AttributeError):
                continue

            # Determine actual outcome for this leg's market
            market_label = str(leg.market)
            market_type = str(leg.market_type)
            actual_outcome = _predict_outcome_from_score(actual_home, actual_away, market_label, market_type)
            # The side this leg bet on (from its market key) — CLV is credited
            # to sources that endorsed THIS side, not the actual result.
            picked_outcome = _picked_outcome(market_label)

            # CLV of this leg, credited to sources that predicted the picked side
            leg_clv = calculate_leg_clv(
                leg.odds,
                stripped_key(market_label),
                getattr(leg, "odds_history", None) or [],
                getattr(leg, "datetime", None),
            )

            for pred in predictions:
                source = pred.get("source", "unknown")
                pred_home = pred.get("home", 0)
                pred_away = pred.get("away", 0)

                if source not in source_data:
                    source_data[source] = {
                        "source": source,
                        "total_predictions": 0,
                        "correct_predictions": 0,
                        "markets": {},
                        "score_mae_sum": 0.0,  # Sum of |pred_home - actual_home| + |pred_away - actual_away|
                        "sum_implied": 0.0,
                        "sum_odds": 0.0,
                        "latest_date": None,
                        "clv_sum": 0.0,
                        "clv_count": 0,
                    }

                # Track latest qualifying prediction date (from the slip's date_generated)
                slip_date = getattr(slip, "date_generated", None)
                if slip_date:
                    if source_data[source]["latest_date"] is None or slip_date > source_data[source]["latest_date"]:
                        source_data[source]["latest_date"] = slip_date

                source_data[source]["total_predictions"] += 1
                source_data[source]["sum_implied"] += (1.0 / leg.odds) if leg.odds > 0 else 0.0
                source_data[source]["sum_odds"] += leg.odds

                # Compute predicted outcome for this market from source's predicted score
                predicted_outcome = _predict_outcome_from_score(pred_home, pred_away, market_label, market_type)

                # Check if prediction was correct
                is_correct = predicted_outcome == actual_outcome

                if is_correct:
                    source_data[source]["correct_predictions"] += 1

                # Source endorsed the picked side (not necessarily the actual
                # result): credit it with the leg's CLV
                if predicted_outcome == picked_outcome and leg_clv is not None:
                    source_data[source]["clv_sum"] += leg_clv
                    source_data[source]["clv_count"] += 1

                # Track score MAE
                source_data[source]["score_mae_sum"] += abs(pred_home - actual_home) + abs(pred_away - actual_away)

                # Track per-market performance
                if market_label not in source_data[source]["markets"]:
                    source_data[source]["markets"][market_label] = {
                        "total": 0,
                        "correct": 0,
                    }
                source_data[source]["markets"][market_label]["total"] += 1
                if is_correct:
                    source_data[source]["markets"][market_label]["correct"] += 1

    result = []
    for source, data in source_data.items():
        total = data["total_predictions"]
        correct = data["correct_predictions"]
        accuracy = round(correct / total * 100, 1) if total else 0.0
        implied_win_rate = round(data["sum_implied"] / total * 100, 1) if total else 0.0
        edge = round(accuracy - implied_win_rate, 1)
        avg_odds = round(data["sum_odds"] / total, 2) if total else 0.0
        score_mae = round(data["score_mae_sum"] / (total * 2), 2) if total else 0.0  # Avg goals error per team

        # Per-market breakdown
        market_breakdown = []
        for mkt, mkt_data in data["markets"].items():
            mkt_total = mkt_data["total"]
            mkt_correct = mkt_data["correct"]
            market_breakdown.append(
                {
                    "market": mkt,
                    "predictions": mkt_total,
                    "correct": mkt_correct,
                    "accuracy": round(mkt_correct / mkt_total * 100, 1) if mkt_total else 0.0,
                }
            )

        trust_score, recency_weight = _trust_score(correct, total, data["latest_date"])
        latest_date = data["latest_date"]
        # Expose date part only when present
        latest_prediction_date = latest_date[:10] if latest_date else None
        clv_count = data["clv_count"]

        result.append(
            {
                "source": source,
                "total_predictions": total,
                "correct_predictions": correct,
                "accuracy": accuracy,
                "implied_win_rate": implied_win_rate,
                "edge": edge,
                "avg_odds": avg_odds,
                "score_mae": score_mae,
                "trust_score": trust_score,
                "recency_weight": recency_weight,
                "latest_prediction_date": latest_prediction_date,
                "clv_pct": round(data["clv_sum"] / clv_count, 2) if clv_count else None,
                "clv_legs": clv_count,
                "markets": sorted(market_breakdown, key=lambda x: x["accuracy"], reverse=True),
            }
        )

    return sorted(result, key=lambda x: x["accuracy"], reverse=True)


def _add_insight_observation(data: dict, key: tuple, won: bool, odds: float) -> None:
    """Accumulate an outcome and its market-implied probability for an insight candidate."""
    if key not in data:
        data[key] = {"won": 0, "total": 0, "sum_implied": 0.0, "sum_variance": 0.0}
    probability = (1.0 / odds) if odds > 0 else 0.0
    data[key]["won"] += int(won)
    data[key]["total"] += 1
    data[key]["sum_implied"] += probability
    data[key]["sum_variance"] += probability * (1.0 - probability)


def _insight_confidence(total: int, z_score: float) -> tuple[str, str] | None:
    """Classify evidence strength for a sufficiently large, non-trivial result."""
    absolute_z = abs(z_score)
    if total >= 30 and absolute_z >= 1.96:
        return "high", "high"
    if total >= 20 and absolute_z >= 1.28:
        return "medium", "medium"
    if total >= INSIGHT_MIN_SAMPLE_SIZE and absolute_z >= 0.67:
        return "watch", "low"
    return None


def _generate_insights(slips) -> list[dict]:
    """Return evidence-backed market, source, and league actions from settled slips."""
    market_data: dict[tuple, dict] = {}
    source_data: dict[tuple, dict] = {}
    league_data: dict[tuple, dict] = {}
    processed_markets = set()

    for slip in slips:
        if not _is_settled_or_cashed_out(slip):
            continue
        for leg in slip.legs:
            leg_status = _get_status_value(leg.status)
            if leg_status not in ("Won", "Lost"):
                continue

            market = str(leg.market)
            league = getattr(leg, "league", None) or "Unknown"
            fingerprint = (getattr(leg, "result_url", None), market)
            if fingerprint not in processed_markets:
                processed_markets.add(fingerprint)
                won = leg_status == "Won"
                _add_insight_observation(market_data, ("market", market), won, leg.odds)
                _add_insight_observation(league_data, ("league", league), won, leg.odds)

            predictions = getattr(leg, "predictions", None)
            final_score = getattr(leg, "final_score", None)
            if not predictions or not final_score:
                continue
            try:
                actual_home, actual_away = map(int, final_score.split(":"))
            except (ValueError, AttributeError):
                continue

            market_type = str(leg.market_type)
            actual_outcome = _predict_outcome_from_score(actual_home, actual_away, market, market_type)
            for prediction in predictions:
                predicted_outcome = _predict_outcome_from_score(
                    prediction.get("home", 0), prediction.get("away", 0), market, market_type
                )
                _add_insight_observation(
                    source_data,
                    ("source", prediction.get("source", "unknown")),
                    predicted_outcome == actual_outcome,
                    leg.odds,
                )

    insights = []
    for kind, observations in (
        ("market", market_data),
        ("source", source_data),
        ("league", league_data),
    ):
        for key, data in observations.items():
            total = data["total"]
            if total < INSIGHT_MIN_SAMPLE_SIZE:
                continue
            win_rate = data["won"] / total * 100
            implied_win_rate = data["sum_implied"] / total * 100
            edge = win_rate - implied_win_rate
            if abs(edge) < INSIGHT_MIN_EDGE or data["sum_variance"] <= 0:
                continue
            z_score = (data["won"] - data["sum_implied"]) / math.sqrt(data["sum_variance"])
            classification = _insight_confidence(total, z_score)
            if classification is None:
                continue
            priority, confidence = classification
            direction = "opportunity" if edge > 0 else "risk"
            target = {"section": kind}
            if kind == "market":
                target["market"] = key[1]
            elif kind == "source":
                target["source"] = key[1]
            else:
                target["league"] = key[1]
            insights.append(
                {
                    "id": ":".join(key),
                    "priority": priority,
                    "confidence": confidence,
                    "direction": direction,
                    "edge": round(edge, 1),
                    "sample_size": total,
                    "win_rate": round(win_rate, 1),
                    "implied_win_rate": round(implied_win_rate, 1),
                    "target": target,
                }
            )

    priority_order = {"high": 0, "medium": 1, "watch": 2}
    return sorted(insights, key=lambda item: (priority_order[item["priority"]], -abs(item["edge"]), -item["sample_size"]))


# ── Existing helpers (unchanged) ───────────────────────────────────────────────


def _pnl_by_market(slips) -> list[dict]:
    """Aggregate net P&L per market into rows."""
    data: dict[str, dict] = {}
    processed_legs = set()

    for slip in slips:
        if not _is_settled_or_cashed_out(slip):
            continue
        n_legs = max(len(slip.legs), 1)
        per_leg_stake = _get_units(slip) / n_legs

        for leg in slip.legs:
            leg_status_str = _get_status_value(leg.status)
            if leg_status_str not in ("Won", "Lost"):
                continue

            m = str(leg.market)
            if m not in data:
                data[m] = {"market": m, "won": 0, "lost": 0, "net_profit": 0.0}

            # PnL should always aggregate because money is real even for duplicates
            if leg_status_str == "Won":
                data[m]["net_profit"] += (leg.odds - 1) * per_leg_stake
            else:
                data[m]["net_profit"] -= per_leg_stake

            # Deduplicate counts for "Market Intelligence" truth
            fingerprint = (leg.result_url, m)
            if fingerprint not in processed_legs:
                processed_legs.add(fingerprint)
                if leg_status_str == "Won":
                    data[m]["won"] += 1
                else:
                    data[m]["lost"] += 1

    return sorted(
        (dict(v, net_profit=round(v["net_profit"], 2)) for v in data.values()),
        key=lambda x: abs(x["net_profit"]),
        reverse=True,
    )


def _profile_scatter(slips) -> list[dict]:
    """Build profile scatter points (odds vs profit)."""
    profiles: dict[str, dict] = {}
    for slip in slips:
        status_str = _get_status_value(slip.slip_status)
        if not _is_settled_or_cashed_out(slip):
            continue
        p = slip.profile
        if p not in profiles:
            profiles[p] = {
                "profile": p,
                "total": 0,
                "decided": 0,
                "won": 0,
                "lost": 0,
                "cashed_out": 0,
                "sum_odds": 0.0,
                "sum_profit": 0.0,
            }
        profiles[p]["total"] += 1
        units = _get_units(slip)
        cashout_return = getattr(slip, "cashout_return", None)
        if cashout_return is not None:
            profiles[p]["cashed_out"] += 1
            profiles[p]["sum_profit"] += float(cashout_return) - units
        else:
            if status_str == "Won":
                profiles[p]["sum_profit"] += (slip.total_odds - 1) * units
            elif status_str == "Lost":
                profiles[p]["sum_profit"] -= units

        if status_str in ("Won", "Lost"):
            profiles[p]["decided"] += 1
            profiles[p]["sum_odds"] += slip.total_odds
            if status_str == "Won":
                profiles[p]["won"] += 1
            else:
                profiles[p]["lost"] += 1
    return [
        {
            "profile": p,
            "avg_odds": round(d["sum_odds"] / d["decided"], 2) if d["decided"] else 0.0,
            "win_rate": round((d["won"] / d["decided"]) * 100, 1) if d["decided"] else 0.0,
            "net_profit": round(d["sum_profit"], 2),
            "volume": d["total"],
            "decided": d["decided"],
            "won": d["won"],
            "lost": d["lost"],
            "cashed_out": d["cashed_out"],
            "break_even_win_rate": round(d["decided"] / d["sum_odds"] * 100, 1) if d["sum_odds"] > 0 else 0.0,
        }
        for p, d in profiles.items()
    ]


# ── Main endpoint ──────────────────────────────────────────────────────────────


@router.get("")
def get_analytics(
    request: Request,
    profiles: list[str] | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
):
    """Return the full analytics payload for the given filters."""
    logic = _get(request).logic

    if profiles is None:
        profiles_param = get_profile_params(request)
        if profiles_param:
            profiles = profiles_param

    prof = profiles if profiles and len(profiles) > 0 else None
    df_ = date_from or None
    dt_ = date_to or None

    slips = logic.get_slips(prof, df_, dt_)
    all_slips = logic.get_slips(None, df_, dt_)

    # Get slips for daily summary calculation
    daily_summary_slips = logic.get_slips(prof or "all", df_, dt_)

    response_data = {
        "history": calculate_daily_summary(daily_summary_slips, prof, df_, dt_),
        "market_accuracy": calculate_market_accuracy(daily_summary_slips),
        "pnl_by_market": _pnl_by_market(slips),
        "correlation": calculate_correlation_data(daily_summary_slips),
        "profile_scatter": _profile_scatter(slips),
        "stats": logic.stats(prof, df_, dt_),
        "profiles": sorted({slip.profile for slip in all_slips}),
        # ── Phase 1 additions ──────────────────────────────────────────
        "rolling_edge": calculate_rolling_edge(slips, 14),
        "drawdown": _drawdown_data(calculate_daily_summary(daily_summary_slips, prof, df_, dt_)),
        "market_breakdown": _market_breakdown(slips),
        "league_breakdown": _league_breakdown(slips),
        "correlation_matrix": _correlation_matrix(slips),
        # ── Source Reliability ─────────────────────────────────────────
        "source_breakdown": _source_breakdown(slips),
        "source_market_correlation": _source_market_correlation(slips),
        "insights": _generate_insights(slips),
        "clv_distribution": _clv_distribution(slips),
    }
    return sanitize_floats(response_data)


def _clv_distribution(slips) -> list[dict]:
    """Histogram of per-leg CLV values for settled slips (2pp bins)."""
    values: list[float] = []
    for slip in slips:
        if not _is_settled_or_cashed_out(slip):
            continue
        for leg in slip.legs:
            if _get_status_value(leg.status) not in ("Won", "Lost"):
                continue
            clv = calculate_leg_clv(
                leg.odds,
                stripped_key(str(leg.market)),
                getattr(leg, "odds_history", None) or [],
                getattr(leg, "datetime", None),
            )
            if clv is not None:
                values.append(clv)
    if not values:
        return []
    lo = min(values)
    hi = max(values)
    start = math.floor(lo / 2) * 2
    end = math.ceil(hi / 2) * 2
    bins: dict[int, int] = {}
    for v in values:
        b = math.floor(v / 2) * 2
        bins[b] = bins.get(b, 0) + 1
    # Emit every 2pp bin in range, defaulting empty bins to 0
    return [{"bin_start": b, "bin_end": b + 2, "count": bins.get(b, 0)} for b in range(int(start), int(end) + 2, 2)]


def _correlation_matrix(slips) -> dict:
    # Matrix of (League, Market) stats
    """Build league/market correlation matrices for analytics."""
    data = {}
    leagues = set()
    markets = set()
    processed_legs = set()

    for slip in slips:
        if not _is_settled_or_cashed_out(slip):
            continue

        for leg in slip.legs:
            l_status = _get_status_value(leg.status)
            if l_status not in ("Won", "Lost"):
                continue

            m = str(leg.market)
            lg = getattr(leg, "league", None) or "Unknown"

            fingerprint = (leg.result_url, m)
            if fingerprint in processed_legs:
                continue
            processed_legs.add(fingerprint)

            leagues.add(lg)
            markets.add(m)

            if lg not in data:
                data[lg] = {}
            if m not in data[lg]:
                data[lg][m] = {"won": 0, "total": 0, "sum_implied": 0.0}

            data[lg][m]["total"] += 1
            data[lg][m]["sum_implied"] += (1.0 / leg.odds) if leg.odds > 0 else 0.0
            if l_status == "Won":
                data[lg][m]["won"] += 1

    # Finalize matrix
    matrix = {}
    for lg in data:
        matrix[lg] = {}
        for m in data[lg]:
            d = data[lg][m]
            wr = round(d["won"] / d["total"] * 100, 1)
            implied = round(d["sum_implied"] / d["total"] * 100, 1)
            matrix[lg][m] = {
                "win_rate": wr,
                "edge": round(wr - implied, 1),
                "total": d["total"],
            }

    return {"leagues": sorted(leagues), "markets": sorted(markets), "matrix": matrix}
