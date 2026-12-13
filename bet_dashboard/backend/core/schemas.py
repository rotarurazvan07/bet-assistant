"""Pydantic request/response models for the API."""

from pydantic import BaseModel, field_validator

from bet_framework.markets.enums import MarketKey, MarketType

# ── Builder ───────────────────────────────────────────────────────────────────


class BetSlipConfigIn(BaseModel):
    """Builder config payload for preview requests."""

    target_odds: float = 3.0
    target_legs: int = 3
    max_legs_overflow: int | None = None
    consensus_floor: float = 50.0
    min_leg_odds: float = 1.05
    tolerance_factor: float | None = None
    stop_threshold: float | None = None
    min_legs_fill_ratio: float | None = 0.70
    quality_vs_balance: float = 0.5
    consensus_vs_sources: float = 0.5
    included_markets: list[str] | None = None
    included_leagues: list[str] | None = None
    date_from: str | None = None
    date_to: str | None = None
    excluded_sources: list[str] | None = None
    # Advanced
    consensus_shrinkage_k: float | None = None
    min_source_edge: float | None = None
    max_leg_odds: float = 3.5
    tol_lower: float | None = None
    tol_upper: float | None = None
    balance_decay: str = "linear"
    min_pick_quality: float | None = None
    odds_movement_weight: float | None = None
    odds_movement_strength_min: float | None = None


class ExcludeUrlIn(BaseModel):
    """URL payload for exclusion endpoints."""

    url: str


class CandidateLegOut(BaseModel):
    """Response model for one builder candidate leg."""

    match_name: str
    datetime: str | None = None
    market: MarketKey
    market_type: MarketType  # BetFw MarketType (bet_framework.markets enums)
    consensus: float
    odds: float
    result_url: str | None = None
    league: str | None = None
    sources: int
    tier: int = 1
    score: float = 0.0
    odds_movement_direction: str | None = None
    odds_movement_strength: float = 0.0
    predictions: list[dict] = []


class PreviewOut(BaseModel):
    """Response model for the builder preview result."""

    legs: list[CandidateLegOut]
    total_odds: float
    pending_urls: list[str]


# ── Profiles ──────────────────────────────────────────────────────────────────


class ProfileRenameIn(BaseModel):
    """Payload for renaming a profile with slip migration."""

    old_name: str
    new_name: str

    @field_validator("old_name", "new_name")
    @classmethod
    def sanitize(cls, v: str) -> str:
        """Apply same sanitization as save_profile: alnum + _ - only, lowercase."""
        return "".join(c for c in v if c.isalnum() or c in ("_", "-")).lower()


class ProfileIn(BaseModel):
    """Payload for saving a named builder profile."""

    name: str
    target_odds: float = 3.0
    target_legs: int = 3
    max_legs_overflow: int | None = None
    consensus_floor: float = 50.0
    min_leg_odds: float = 1.05
    tolerance_factor: float | None = None
    stop_threshold: float | None = None
    min_legs_fill_ratio: float | None = 0.70
    quality_vs_balance: float = 0.5
    consensus_vs_sources: float = 0.5
    included_markets: list[str] | None = None
    included_leagues: list[str] | None = None
    excluded_sources: list[str] | None = None
    # None = "not provided" → keep whatever is already persisted (desync C:
    # the Build tab no longer owns stake values; only the Services page does).
    units: float | None = None
    target_payout: float | None = None
    # None = "not provided" → keep whatever is already persisted (legacy
    # run_daily_count / per-profile schedule set on the Services page survive
    # a Smart Builder save instead of being reset to 0).
    run_daily_count: int | None = None
    # auto-generation ordering and per-profile schedule (tri-state: keep when omitted)
    order: int | None = None
    auto_generate: bool | None = None
    generate_hour: int | None = None
    generate_minute: int | None = None
    # Advanced
    consensus_shrinkage_k: float | None = None
    min_source_edge: float | None = None
    max_leg_odds: float = 3.5
    tol_lower: float | None = None
    tol_upper: float | None = None
    balance_decay: str = "linear"
    min_pick_quality: float | None = None
    odds_movement_weight: float | None = None
    odds_movement_strength_min: float | None = None


# ── Slips ─────────────────────────────────────────────────────────────────────


class ManualLegIn(BaseModel):
    """One manually-built leg in an add-slip payload."""

    match_name: str
    market: str
    market_type: str
    odds: float
    result_url: str
    datetime: str  # ISO format datetime, required for filtering/sorting
    consensus: float  # 0-100 percentage, required for scoring
    sources: int  # number of sources, required for scoring
    league: str | None = None
    predictions: list[dict] | None = None  # Per-source predictions for source reliability tracking


class SlipIn(BaseModel):
    """Payload for adding a slip (profile, legs, units)."""

    profile: str = "manual"
    legs: list[ManualLegIn]
    units: float = 1.0


class BetLegOut(BaseModel):
    """Response model for one slip leg."""

    leg_id: int | None = None
    match_name: str
    datetime: str | None = None
    market: MarketKey
    market_type: MarketType | None = None
    odds: float
    status: str
    result_url: str | None = None
    league: str | None = None
    predictions: list[dict] = []
    odds_history: list[dict] = []
    live_odds: float | None = None


class BetSlipOut(BaseModel):
    """Response model for one slip with its legs."""

    slip_id: int
    date_generated: str
    profile: str
    total_odds: float
    units: float
    legs: list[BetLegOut]
    slip_status: str


# ── Services ──────────────────────────────────────────────────────────────────


class ProfileScheduleIn(BaseModel):
    """Per-profile auto-generation schedule row.

    BOTH ``units`` and ``target_payout`` are always preserved on
     disk; ``stake_mode`` ("units" | "payout") only selects which one is active
     at generation time. A null ``units``/``target_payout`` means "not
     provided" and the persisted value is kept — switching the segmented
     control can never lose the other field's number.
    """

    name: str
    auto_generate: bool | None = None
    generate_hour: int | None = None
    generate_minute: int | None = None
    units: float | None = None
    target_payout: float | None = None
    stake_mode: str | None = None
    run_daily_count: int | None = None
    order: int | None = None
    cash_out_threshold: float | None = None

    @field_validator("cash_out_threshold")
    @classmethod
    def validate_cash_out_threshold(cls, value: float | None) -> float | None:
        if value is not None and not 0 <= value <= 100:
            raise ValueError("cash_out_threshold must be between 0 and 100")
        return value


class ServicesSettingsIn(BaseModel):
    """Payload for service scheduler settings.

    Per-profile schedules only — there is no global generation time anymore
    (user decision 2026-10-25): a legacy hour-only body fails validation
    because profile_schedules is required.
    """

    profile_schedules: list[ProfileScheduleIn]


# ── Odds History ──────────────────────────────────────────────────────────────


class OddsSnapshotOut(BaseModel):
    """Response model for an odds snapshot."""

    timestamp: str  # ISO datetime when snapshot was captured
    odds: dict  # Full odds object {home, draw, away, over_25, under_25, ...}


class OddsHistoryOut(BaseModel):
    """Response model for odds history rows."""

    match_id: int
    match_name: str
    datetime: str
    snapshots: list[OddsSnapshotOut]
    movement: dict  # {market: "up"|"down"|"stable"} for each odds field


class OddsMovementSummary(BaseModel):
    """Per-market odds movement directions and strengths."""

    home: str | None = None  # "up", "down", "stable", or None
    draw: str | None = None
    away: str | None = None
    over_05: str | None = None
    under_05: str | None = None
    over_15: str | None = None
    under_15: str | None = None
    over_25: str | None = None
    under_25: str | None = None
    over_35: str | None = None
    under_35: str | None = None
    over_45: str | None = None
    under_45: str | None = None
    btts_yes: str | None = None
    btts_no: str | None = None
    dc_1x: str | None = None
    dc_12: str | None = None
    dc_x2: str | None = None
