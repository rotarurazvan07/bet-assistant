"""Profiles API: list, save and delete builder profiles."""

from core.config_helpers import _RUNTIME_ONLY, _config_to_yaml_dict
from core.schemas import ProfileIn, ProfileRenameIn
from fastapi import APIRouter, HTTPException, Request

from bet_framework.core.Slip import BetSlipConfig

router = APIRouter(prefix="/api/profiles", tags=["profiles"])


def _get(request: Request):
    """Dependency: yield the shared AppLogic instance."""
    return request.app.state.app_logic


@router.get("")
def list_profiles(request: Request):
    """Return all saved builder profiles."""
    app = _get(request)
    profiles = app.settings.get("profiles") or {}
    return {"profiles": profiles}


@router.post("")
def save_profile(request: Request, body: ProfileIn):
    """Persist a named builder profile.

    Scheduling/ordering keys (run_daily_count, order, auto_generate,
    generate_hour, generate_minute) are tri-state in the payload: when the
    caller omits them, the values already persisted for this profile are
    carried over instead of being reset. That keeps a Smart Builder save from
    silently wiping a schedule configured on the Services page.
    """
    app = _get(request)
    name = "".join(c for c in body.name if c.isalnum() or c in ("_", "-")).lower()
    if not name:
        raise HTTPException(400, "Invalid profile name")

    existing = (app.settings.get("profiles") or {}).get(name, {})
    if not isinstance(existing, dict):
        existing = {}

    # units/target_payout are owned by the Services page. A
    # Smart Builder save omits them (they are session-only in the Build tab),
    # so an omitted value keeps whatever is already persisted; only an
    # explicit body value writes through.
    units = body.units if body.units is not None else existing.get("units", 1.0)
    target_payout = body.target_payout if body.target_payout is not None else existing.get("target_payout")

    # Use shared helper to convert ProfileIn to YAML dict
    data = _config_to_yaml_dict(
        BetSlipConfig(
            target_odds=body.target_odds,
            target_legs=body.target_legs,
            max_legs_overflow=body.max_legs_overflow,
            consensus_floor=body.consensus_floor,
            min_leg_odds=body.min_leg_odds,
            tolerance_factor=body.tolerance_factor,
            stop_threshold=body.stop_threshold,
            min_legs_fill_ratio=body.min_legs_fill_ratio,
            quality_vs_balance=body.quality_vs_balance,
            consensus_vs_sources=body.consensus_vs_sources,
            included_markets=body.included_markets,
            included_leagues=body.included_leagues,
            excluded_sources=body.excluded_sources,
            # Advanced
            consensus_shrinkage_k=body.consensus_shrinkage_k,
            min_source_edge=body.min_source_edge,
            max_leg_odds=body.max_leg_odds,
            tol_lower=body.tol_lower,
            tol_upper=body.tol_upper,
            balance_decay=body.balance_decay,
            min_pick_quality=body.min_pick_quality,
            odds_movement_weight=body.odds_movement_weight,
            odds_movement_strength_min=body.odds_movement_strength_min,
        ),
        units=units,
        target_payout=target_payout,
        run_daily_count=body.run_daily_count,
        order=body.order,
        auto_generate=body.auto_generate,
        generate_hour=body.generate_hour,
        generate_minute=body.generate_minute,
    )
    # Omitted scheduling keys keep their persisted values; unknown keys on
    # disk are carried over so future additions are not dropped.
    for key in (
        "run_daily_count",
        "order",
        "auto_generate",
        "generate_hour",
        "generate_minute",
    ):
        if key not in data and key in existing:
            data[key] = existing[key]
    # min_legs_fill_ratio=None means Auto. BetSlipConfig.__post_init__
    # resolves None to 0.90 and asdict would persist that explicit number, so
    # the request value is restored verbatim — null stays null (Auto).
    data["min_legs_fill_ratio"] = body.min_legs_fill_ratio
    for key, value in existing.items():
        data.setdefault(key, value)
    existing_cash_out_threshold = existing.get("cash_out_threshold")
    cash_out_enabled = (
        bool(existing["cash_out"])
        if "cash_out" in existing
        else isinstance(existing_cash_out_threshold, (int, float)) and existing_cash_out_threshold < 100
    )
    data["cash_out"] = cash_out_enabled
    data["cash_out_threshold"] = existing.get(
        "cash_out_threshold",
        90.0 if cash_out_enabled else 100.0,
    )
    # Runtime-only keys (date_from/date_to/excluded_urls) are Build-page
    # filters and must never be persisted into profile YAML.
    for k in _RUNTIME_ONLY:
        data.pop(k, None)
    app.settings.write(name, data, subpath="profiles")
    return {"name": name, "data": data}


@router.post("/rename")
def rename_profile(request: Request, body: ProfileRenameIn):
    """Rename a profile and migrate its slips atomically.

    The backend moves the profile YAML, its runtime_state stamp and every
    slip row carrying the old name in one coordinated operation; any failure
    leaves both stores untouched. Returns the migrated slip-row count (0 when
    the profile had no slips).
    """
    if not body.new_name:
        raise HTTPException(400, "Invalid profile name")
    try:
        migrated = _get(request).rename_profile(body.old_name, body.new_name)
    except KeyError:
        raise HTTPException(404, f"Profile '{body.old_name}' not found") from None
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    except RuntimeError as exc:
        raise HTTPException(500, str(exc)) from None
    return {"renamed": body.new_name, "migrated_count": migrated}


@router.delete("/{name}")
def delete_profile(request: Request, name: str):
    """Delete a named builder profile and its runtime_state entry."""
    _get(request).delete_profile(name)
    return {"deleted": name}
