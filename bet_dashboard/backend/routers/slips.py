"""Slips API: add, list, delete, validate and generate."""

import math
import uuid
from datetime import date
from typing import Literal

from core.logic import ValidationInProgressError
from core.schemas import ManualLegIn, SlipIn
from fastapi import APIRouter, Body, HTTPException, Query, Request
from utils.json_utils import sanitize_floats
from utils.profile_utils import get_profile_params

from bet_framework.core.Slip import CandidateLeg
from bet_framework.core.cashout import estimate_cashout, is_live_quote_usable
from bet_framework.core.utils import is_valid_url
from bet_framework.markets.enums import MarketKey, MarketType
from bet_framework.markets.views import ALLOWED_MARKET_KEYS as ALLOWED_MARKETS

router = APIRouter(prefix="/api/slips", tags=["slips"])


def _get(request: Request):
    """Dependency: yield the shared AppLogic instance."""
    return request.app.state.app_logic


def _enum_or_str(val):
    """Extract value from enum or return string representation."""
    if hasattr(val, "value"):
        return val.value
    return str(val)


def validate_manual_leg(leg: dict, logic) -> dict:
    """
    Validate a single manual leg dict against the current match DataFrame.

    Parameters
    ----------
    leg : dict
        The leg data to validate.
    logic : AppLogic
        The application logic instance providing access to match data.

    Returns
    -------
    {"valid": True} on success or {"valid": False, "error": str} on failure.
    """
    # 1 — match existence (fuzzy search on home/away)
    match_name = leg.get("match_name", "")
    df = logic.match_df
    # Try to split by known separators to match both home and away precisely
    separator = None
    if " - " in match_name:
        separator = " - "
    elif " vs " in match_name:
        separator = " vs "

    if separator:
        home_part, away_part = match_name.split(separator, 1)
        match_row = df[
            (df["home"].str.contains(home_part.strip(), case=False, na=False))
            & (df["away"].str.contains(away_part.strip(), case=False, na=False))
        ]
    else:
        # Fallback: fuzzy search in either home or away
        match_row = df[
            (df["home"].str.contains(match_name, case=False, na=False))
            | (df["away"].str.contains(match_name, case=False, na=False))
        ]
    if match_row.empty:
        return {"valid": False, "error": f"Match not found: {match_name}"}

    # 2 — market allow-list
    market_raw = leg.get("market", "")
    market = market_raw.value if hasattr(market_raw, "value") else str(market_raw)
    if market not in ALLOWED_MARKETS:
        return {
            "valid": False,
            "error": f"Invalid market '{market}'. Allowed: {sorted(ALLOWED_MARKETS)}",
        }

    # 3 — odds sanity
    odds = leg.get("odds")
    try:
        odds_val = float(odds)
        if odds_val <= 0:
            raise ValueError()
    except (TypeError, ValueError):
        return {"valid": False, "error": f"Invalid odds: {odds}"}

    # 4 — optional URL format
    url = leg.get("result_url")
    if url and not is_valid_url(url):
        return {"valid": False, "error": f"Invalid result_url: {url}"}

    return {"valid": True}


def _leg_to_dict(leg) -> dict:
    """Convert a BetLeg into a response dict."""
    live_odds = getattr(leg, "live_odds", None)
    live_odds_at = getattr(leg, "live_odds_at", None)
    live_score_changed_at = getattr(leg, "live_score_changed_at", None)
    return {
        "leg_id": getattr(leg, "leg_id", None),
        "match_name": leg.match_name,
        "datetime": leg.datetime.isoformat()
        if hasattr(leg.datetime, "isoformat")
        else str(leg.datetime)
        if leg.datetime
        else None,
        "market": _enum_or_str(leg.market),
        "market_type": _enum_or_str(leg.market_type) if leg.market_type else None,
        "odds": leg.odds,
        "status": _enum_or_str(leg.status),
        "result_url": leg.result_url,
        "league": leg.league,
        "predictions": leg.predictions,
        "odds_history": getattr(leg, "odds_history", []),
        "live_odds": live_odds
        if _enum_or_str(leg.status) == "Live"
        and is_live_quote_usable(live_odds, live_score_changed_at, live_odds_at)
        else None,
    }


def _slip_to_dict(slip) -> dict:
    # Handle slip_status as enum or string
    """Convert a BetSlip (with legs) into a response dict."""
    status_val = slip.slip_status
    status_val = status_val.value if hasattr(status_val, "value") else str(status_val)

    estimate = None
    if status_val in ("Pending", "Live"):
        estimate = estimate_cashout(
            float(slip.total_odds),
            float(slip.units),
            [
                {
                    "status": _enum_or_str(leg.status),
                    "odds": leg.odds,
                    "live_odds": getattr(leg, "live_odds", None),
                    "live_odds_at": getattr(leg, "live_odds_at", None),
                    "live_score_changed_at": getattr(leg, "live_score_changed_at", None),
                }
                for leg in slip.legs
            ],
        )
    return {
        "slip_id": slip.slip_id,
        "date_generated": slip.date_generated,
        "profile": slip.profile,
        "total_odds": slip.total_odds,
        "units": slip.units,
        "slip_status": status_val,
        "cashout_return": getattr(slip, "cashout_return", None),
        "cashout_at": getattr(slip, "cashout_at", None),
        "cashout_value": estimate["cashout_value"] if estimate and slip.cashout_return is None else None,
        "estimated_chance": estimate["estimated_chance"] if estimate else None,
        "legs": [_leg_to_dict(leg) for leg in slip.legs],
    }


def _parse_odds(d: dict) -> float:
    """Validate odds is a positive number."""
    try:
        odds_val = float(d["odds"])
        if odds_val <= 0:
            raise ValueError("odds must be positive")
    except (TypeError, ValueError) as e:
        raise ValueError(f"Invalid odds: {d['odds']}") from e
    return odds_val


def _parse_consensus(d: dict) -> float:
    """Validate consensus is a percentage in [0, 100]."""
    try:
        consensus_val = float(d["consensus"])
        if consensus_val < 0 or consensus_val > 100:
            raise ValueError("consensus must be between 0 and 100")
    except (TypeError, ValueError) as e:
        raise ValueError(f"Invalid consensus: {d['consensus']}") from e
    return consensus_val


def _parse_sources(d: dict) -> int:
    """Validate sources is a non-negative integer."""
    try:
        sources_val = int(d["sources"])
        if sources_val < 0:
            raise ValueError("sources must be non-negative")
    except (TypeError, ValueError) as e:
        raise ValueError(f"Invalid sources: {d['sources']}") from e
    return sources_val


def _dict_to_candidate_leg(d: dict) -> CandidateLeg:
    """Convert a request leg dict into a CandidateLeg."""
    market_str = d.get("market")
    mtype_str = d.get("market_type")

    if not market_str:
        raise ValueError("market is required")
    if not mtype_str:
        raise ValueError("market_type is required")

    try:
        # Post-shim: canonical keys only. Pre-U1 rows in old
        # slips.db files display fine (read path is passthrough) but re-saving
        # validation rejects unknown/legacy labels with a 400 before this
        # point (validate_manual_leg allow-list); see docs/migration.md.
        # See docs/migration.md for the one-time migrator.
        market = MarketKey(market_str)
    except ValueError:
        # Unknown market string: keep the raw value; validation surfaces the error.
        market = market_str

    try:
        market_type = MarketType(mtype_str)
    except ValueError as e:
        raise ValueError(f"Invalid market_type '{mtype_str}'. Must be one of: {[mt.value for mt in MarketType]}") from e

    # Required fields - raise if missing
    required_fields = ["match_name", "odds", "result_url", "consensus", "sources"]
    for field in required_fields:
        if field not in d or d[field] is None:
            raise ValueError(f"{field} is required")

    odds_val = _parse_odds(d)
    consensus_val = _parse_consensus(d)
    sources_val = _parse_sources(d)

    return CandidateLeg(
        match_name=d["match_name"],
        datetime=d.get("datetime"),
        market=market,
        market_type=market_type,
        consensus=consensus_val,
        odds=odds_val,
        result_url=d["result_url"],
        sources=sources_val,
        league=d.get("league"),
        tier=d.get("tier", 1),
        score=d.get("score", 0.0),
        odds_movement_direction=d.get("odds_movement_direction"),
        odds_movement_strength=d.get("odds_movement_strength", 0.0),
        predictions=d.get("predictions", []),
    )


@router.post("")
def add_slip(request: Request, body: SlipIn):
    """Persist a manually-built slip and return its id."""
    app = _get(request)
    logic = app.logic

    # Validate every leg
    for leg in body.legs:
        leg_dict = leg.dict()
        result = validate_manual_leg(leg_dict, logic)
        if not result["valid"]:
            from fastapi import HTTPException

            raise HTTPException(status_code=400, detail=result["error"])

    # Convert to CandidateLeg objects (invalid odds/consensus/sources/market_type → 400, not 500)
    try:
        legs = [_dict_to_candidate_leg(leg.dict()) for leg in body.legs]
    except ValueError as exc:
        from fastapi import HTTPException

        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # Default profile to "manual" if not provided (already defaulted in schema)
    profile = body.profile or "manual"

    slip_id = app.save_slip_and_broadcast(profile, legs, body.units)
    return {"slip_id": slip_id}


@router.get("")
def get_slips(
    request: Request,
    profiles: list[str] | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    hide_settled: str | None = None,
    live_only: str | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    sort_by: Literal[
        "net_profit_desc",
        "net_profit_asc",
        "date_desc",
        "date_asc",
        "odds_desc",
        "odds_asc",
        "stake_desc",
        "stake_asc",
    ] = "date_desc",
):
    """Return one page of filtered slips and pagination metadata."""
    app = _get(request)
    logic = app.logic

    # Handle both 'profiles' and 'profiles[]' query parameter names
    # FastAPI's 'profiles' parameter only catches 'profiles', not 'profiles[]'
    if profiles is None:
        # Try to get from 'profiles[]' if 'profiles' was not provided
        profiles_param = get_profile_params(request)
        if profiles_param:
            profiles = profiles_param

    # Normalize: empty list or None means all profiles (pass None to backend)
    prof = profiles if profiles and len(profiles) > 0 else None

    # Coerce query params to booleans
    def to_bool(val) -> bool:
        if val is None:
            return False
        return str(val).lower() in ("true", "1", "yes", "on")

    hide_settled_bool = to_bool(hide_settled)
    live_only_bool = to_bool(live_only)

    slips, total, profiles_with_slips = logic.get_slips_page(
        profile=prof,
        date_from=date_from or None,
        date_to=date_to or None,
        hide_settled=hide_settled_bool,
        live_only=live_only_bool,
        page=page,
        page_size=page_size,
        sort_by=sort_by,
    )

    response_data = {
        "slips": [_slip_to_dict(s) for s in slips],
        "profiles": profiles_with_slips,
        "page": page,
        "page_size": page_size,
        "total": total,
        "total_pages": math.ceil(total / page_size) if total else 0,
    }
    return sanitize_floats(response_data)


@router.get("/calendar")
def get_slip_calendar(
    request: Request,
    date_from: date,
    date_to: date,
    profiles: list[str] | None = None,
):
    """Return daily slip counts and realized P&L for a calendar date range."""
    if date_from > date_to:
        raise HTTPException(status_code=422, detail="date_from must not be after date_to")
    if (date_to - date_from).days > 366:
        raise HTTPException(status_code=422, detail="date range must not exceed 366 days")

    if profiles is None:
        profiles = get_profile_params(request)
    profile_filter = profiles if profiles else None
    days = _get(request).logic.get_daily_slip_pnl(
        date_from=date_from.isoformat(),
        date_to=date_to.isoformat(),
        profile=profile_filter,
    )
    return sanitize_floats({"days": days})


@router.post("/validate_manual")
def validate_manual(request: Request, legs: list[ManualLegIn]):
    """
    Validate a list of manual leg payloads without creating a slip.
    Returns per-leg validation results and an overall `all_valid` flag.
    """
    logic = _get(request).logic
    results = []
    for leg in legs:
        leg_dict = leg.dict()
        result = validate_manual_leg(leg_dict, logic)
        results.append(result)

    all_valid = all(r["valid"] for r in results)
    return {"legs": results, "all_valid": all_valid}


@router.delete("/{slip_id}")
def delete_slip(request: Request, slip_id: int):
    """Delete a slip by id."""
    _get(request).delete_slip_and_broadcast(slip_id)
    return {"deleted": slip_id}


@router.post("/{slip_id}/cash-out")
def cash_out_slip(request: Request, slip_id: int):
    """Settle an open slip at its latest estimated cash-out value."""
    app = _get(request)
    try:
        result = app.cash_out_slip_and_broadcast(slip_id)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Slip {slip_id} not found") from None
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return {"slip_id": slip_id, **result}


@router.post("/validate")
def validate_slips(request: Request, body: dict[str, str] | None = Body(default=None)):
    """Validate pending slips and return live scores with selected live odds."""
    job_id = body.get("job_id") if body else None
    if job_id is not None and not job_id.strip():
        raise HTTPException(status_code=422, detail="job_id must not be empty")
    job_id = job_id or str(uuid.uuid4())
    try:
        result = _get(request).validate_and_broadcast(job_id)
    except ValidationInProgressError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    live = [
        {
            "leg_id": item.leg_id,
            "match_name": item.match_name,
            "score": item.score,
            "minute": item.minute,
            "live_odds": item.live_odds,
        }
        for item in result.live
    ]
    response = {
        "checked": result.checked,
        "settled": len(result.settled),
        "live": len(result.live),
        "errors": result.errors,
        "live_data": live,
    }
    if getattr(result, "cancelled", False):
        response["cancelled"] = True
    return response


@router.post("/validate/{job_id}/cancel")
def cancel_validation(request: Request, job_id: str):
    """Request cancellation of an active slip validation."""
    if not _get(request).cancel_validation(job_id):
        raise HTTPException(status_code=409, detail="Validation is not running")
    return {"cancelled": True}


@router.post("/generate")
def generate_slips(request: Request):
    """Generate slips for active profiles and return counts."""
    result = _get(request).generate_and_broadcast()
    total = sum(len(v) for v in result.values())
    return {
        "generated": total,
        "by_profile": {k: len(v) for k, v in result.items()},
    }
