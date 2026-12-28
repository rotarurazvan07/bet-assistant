"""
BetAssistant — All-in-one sports betting toolkit.
══════════════════════════════════════════════════

Combines three concerns into a single, self-contained module:

  1. ANALYSIS & SLIP BUILDING  — Score and select picks from a match DataFrame.
  2. SLIP STORAGE              — Persist slips/legs in a local SQLite database.
  3. RESULT VALIDATION         — Retrieve provider match data and settle legs.

No external database manager is required.  Feed match data via load_matches(df)
and the module handles everything else.

──────────────────────────────────────────────────────────────────────────────
SCORING MODEL
──────────────────────────────────────────────────────────────────────────────
Every candidate pick is scored on three normalised axes (each 0.0 → 1.0):

  consensus_score — agreement between independent data sources on the predicted outcome
                    floor (cfg.consensus_floor) → 0.0 ; 100 % → 1.0

  sources_score — number of independent data sources backing the pick
                  0 → 0.0 ; highest count in pool → 1.0

  balance_score — proximity of pick odds to the ideal per-leg target
                  perfect match → 1.0 ; at/beyond tolerance edge → 0.0

Two top-level levers control how these axes are combined:

  quality_vs_balance   0.0 = balance only  │  1.0 = quality only
  consensus_vs_sources 0.0 = sources only  │  1.0 = consensus only

Formula:
  quality = consensus_vs_sources × consensus_score + (1 − consensus_vs_sources) × sources_score
  final   = quality_vs_balance × quality + (1 − quality_vs_balance) × balance_score

Picks inside the ±tolerance band are "Tier 1" and always rank above "Tier 2"
picks, preventing the slip from drifting far from the target total odds.
"""

import hashlib
import math
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import UTC, datetime
from threading import Event, Lock
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
from scrape_kit import BaseStorageManager, get_logger

from bet_framework.core.cashout import (
    CashoutThresholdNotMet,
    estimate_cashout,
    is_live_quote_usable,
    is_score_cooldown_elapsed,
)
from bet_framework.core.consensus import calc_consensus
from bet_framework.core.live_data import LiveMatchData, LiveMatchDataProvider
from bet_framework.core.outcomes import determine_live_early_outcome, determine_outcome, parse_score
from bet_framework.core.scoring import (
    adjusted_consensus,
    resolve_max_leg_odds,
    resolve_max_legs,
    resolve_min_pick_quality,
    resolve_min_source_edge,
    resolve_shrinkage_k,
    resolve_stop_threshold,
    score_pick,
)
from bet_framework.core.Slip import (
    BetLeg,
    BetSlip,
    BetSlipConfig,
    CandidateLeg,
    LegOutcomeInfo,
    MatchResultInfo,
    ValidationReport,
    get_profile,
)
from bet_framework.core.utils import coerce_datetime_str, is_valid_url
from bet_framework.markets.catalog import MARKET_CATALOG
from bet_framework.markets.enums import MarketKey, MarketType, MatchStatus, Outcome
from bet_framework.markets.keys import stripped_key

logger = get_logger(__name__)
LIVE_DATA_TIMEOUT_SECONDS = 8.0

# (cons_col, odds_col, display_label)
# Key-indexed by MarketType, derived from the canonical catalog
# (bet_framework/markets/catalog.py) — never a hand-written literal matrix.
MARKET_MAP: dict[MarketType, list[tuple[str, str, MarketKey]]] = {}
for _spec in MARKET_CATALOG:
    MARKET_MAP.setdefault(MarketType(_spec.market_type), []).append((_spec.cons_key, _spec.odds_key, MarketKey(_spec.key)))


class BetAssistant(BaseStorageManager):
    """
    All-in-one betting assistant.

    Initialise with a path to an SQLite database (created automatically)
    and a timezone for generation-time filtering.

    Match data is fed in via load_matches(df) — no external database manager
    is involved.

    Typical workflow
    ────────────────
    assistant = BetAssistant("bets.db", tz=ZoneInfo("Europe/Bucharest"))
    assistant.load_matches(my_dataframe)

    slip_legs = assistant.build_slip("medium_risk")
    slip_id   = assistant.save_slip("medium_risk", slip_legs)

    assistant.validate_slips()                   # settle finished legs

    """

    # ── Construction ──────────────────────────────────────────────────────────

    def __init__(
        self,
        db_path: str,
        tz: ZoneInfo,
        *,
        live_data_provider: LiveMatchDataProvider | None = None,
    ) -> None:
        """
        Parameters
        ----------
        db_path     : Path to the SQLite file (created if it doesn't exist).
        tz          : Timezone (ZoneInfo) for generation-time filtering.
                      Must be provided by caller; no fallback in production code.
        live_data_provider: Provider returning match score, minute, and applicable live odds.
        """
        super().__init__(db_path)
        self._df = pd.DataFrame()
        self._tz = tz
        self._live_data_provider = live_data_provider

    def _create_tables(self) -> None:
        """Create slips and legs tables if missing."""
        with self.db_lock:
            self.conn.executescript("""
                CREATE TABLE IF NOT EXISTS slips (
                    slip_id        INTEGER PRIMARY KEY AUTOINCREMENT,
                    date_generated TEXT,
                    profile        TEXT,
                    total_odds     REAL,
                    units          REAL DEFAULT 1.0,
                    cashout_return REAL,
                    cashout_at     TEXT
                );

                CREATE TABLE IF NOT EXISTS legs (
                    leg_id      INTEGER PRIMARY KEY AUTOINCREMENT,
                    slip_id     INTEGER,
                    match_name  TEXT,
                    match_datetime TEXT,
                    market      TEXT,
                    market_type TEXT,
                    odds        REAL,
                    result_url  TEXT,
                    status      TEXT DEFAULT 'Pending',
                    league      TEXT,
                    predictions TEXT,
                    final_score TEXT,
                    live_score_changed_at TEXT,
                    live_odds_at TEXT,
                    FOREIGN KEY(slip_id) REFERENCES slips(slip_id)
                );
            """)

            # Schema Migration: Add league column to legs if it doesn't exist
            # (sqlite's CREATE TABLE IF NOT EXISTS won't add columns to existing tables)
            cursor = self.conn.execute("PRAGMA table_info(legs)")
            columns = [row[1] for row in cursor.fetchall()]
            if "league" not in columns:
                self.conn.execute("ALTER TABLE legs ADD COLUMN league TEXT")
            if "predictions" not in columns:
                self.conn.execute("ALTER TABLE legs ADD COLUMN predictions TEXT")
            if "final_score" not in columns:
                self.conn.execute("ALTER TABLE legs ADD COLUMN final_score TEXT")
            if "odds_history" not in columns:
                self.conn.execute("ALTER TABLE legs ADD COLUMN odds_history TEXT")
            if "live_odds" not in columns:
                self.conn.execute("ALTER TABLE legs ADD COLUMN live_odds REAL")
            if "live_score_changed_at" not in columns:
                self.conn.execute("ALTER TABLE legs ADD COLUMN live_score_changed_at TEXT")
            if "live_odds_at" not in columns:
                self.conn.execute("ALTER TABLE legs ADD COLUMN live_odds_at TEXT")

            slip_columns = [row[1] for row in self.conn.execute("PRAGMA table_info(slips)").fetchall()]
            if "cashout_return" not in slip_columns:
                self.conn.execute("ALTER TABLE slips ADD COLUMN cashout_return REAL")
            if "cashout_at" not in slip_columns:
                self.conn.execute("ALTER TABLE slips ADD COLUMN cashout_at TEXT")

            self.conn.commit()

    def close(self) -> None:
        """Flush and close the SQLite connection."""
        self.flush_and_close()

    def __enter__(self) -> BetAssistant:
        """Open the DB connection (context-manager support)."""
        return self

    def __exit__(self, *_: object) -> None:
        """Close the DB connection on context exit."""
        self.close()

    # ── Data loading ──────────────────────────────────────────────────────────

    def load_matches(self, df: pd.DataFrame, excluded_sources: list[str] | None = None) -> None:
        """
        Ingest a raw match DataFrame and build the internal flat representation.

        Expected columns (all others are ignored):
            home_name, away_name, datetime, result_url, odds (dict), scores (list)

        The 'scores' column must be a list of dicts with keys:
            home, away, source  (source used to count unique data providers)

        Parameters
        ----------
        excluded_sources : list[str] | None
            Source names to exclude from consensus calculation and source counting.
            Predictions from these sources will be filtered out before consensus is computed.
        """
        if df.empty:
            self._df = pd.DataFrame()
            return

        excluded = set(excluded_sources or [])

        rows: list[dict] = []
        for idx, row in df.iterrows():
            try:
                rows.append(self._build_match_row(idx, row, excluded))
            except Exception as e:
                logger.info(f"[BetAssistant] Skipping row {idx}: {e}")

        self._df = pd.DataFrame(rows)

    def _build_match_row(self, idx, row, excluded: set) -> dict:
        """Build the flat match dict (consensus + odds keys) for one raw row."""
        match_key = f"{row['home_name']}_{row['away_name']}_{row['datetime']}"
        # MD5 used for deterministic ID generation, not security (B324 fix)
        match_id = f"match_{idx}_{hashlib.md5(match_key.encode(), usedforsecurity=False).hexdigest()}"
        odds = row.get("odds") or {}
        scores = row.get("scores") or []

        # Filter out excluded sources
        filtered_scores = [s for s in scores if s.get("source") not in excluded]
        cons_data = calc_consensus(filtered_scores)
        n_sources = len({s.get("source", "") for s in filtered_scores if s.get("source")})

        row_data = {
            "match_id": match_id,
            "datetime": row["datetime"],
            "home": row["home_name"],
            "away": row["away_name"],
            "sources": n_sources,
            "odds": row.get("odds"),
            "result_url": row.get("result_url"),
            "league": row.get("league"),
            "_filtered_scores": filtered_scores,
            f"cons_{MarketKey.HOME.value}": cons_data["result"]["home"],
            f"cons_{MarketKey.DRAW.value}": cons_data["result"]["draw"],
            f"cons_{MarketKey.AWAY.value}": cons_data["result"]["away"],
            f"cons_{MarketKey.OVER_15.value}": cons_data[f"over_under_{MarketKey.OVER_15.value.split('_')[-1]}"]["over"],
            f"cons_{MarketKey.UNDER_15.value}": cons_data[f"over_under_{MarketKey.OVER_15.value.split('_')[-1]}"]["under"],
            f"cons_{MarketKey.OVER_05.value}": cons_data[f"over_under_{MarketKey.OVER_05.value.split('_')[-1]}"]["over"],
            f"cons_{MarketKey.UNDER_05.value}": cons_data[f"over_under_{MarketKey.OVER_05.value.split('_')[-1]}"]["under"],
            f"cons_{MarketKey.OVER_25.value}": cons_data[f"over_under_{MarketKey.OVER_25.value.split('_')[-1]}"]["over"],
            f"cons_{MarketKey.UNDER_25.value}": cons_data[f"over_under_{MarketKey.OVER_25.value.split('_')[-1]}"]["under"],
            f"cons_{MarketKey.OVER_35.value}": cons_data[f"over_under_{MarketKey.OVER_35.value.split('_')[-1]}"]["over"],
            f"cons_{MarketKey.UNDER_35.value}": cons_data[f"over_under_{MarketKey.OVER_35.value.split('_')[-1]}"]["under"],
            f"cons_{MarketKey.OVER_45.value}": cons_data[f"over_under_{MarketKey.OVER_45.value.split('_')[-1]}"]["over"],
            f"cons_{MarketKey.UNDER_45.value}": cons_data[f"over_under_{MarketKey.OVER_45.value.split('_')[-1]}"]["under"],
            f"cons_{MarketKey.BTTS_YES.value}": cons_data["btts"]["yes"],
            f"cons_{MarketKey.BTTS_NO.value}": cons_data["btts"]["no"],
            f"cons_{MarketKey.DC_1X.value}": cons_data["double" + chr(95) + "chance"]["1x"],
            f"cons_{MarketKey.DC_12.value}": cons_data["double" + chr(95) + "chance"]["12"],
            f"cons_{MarketKey.DC_X2.value}": cons_data["double" + chr(95) + "chance"]["x2"],
        }
        row_data.update(self._flatten_odds(odds))
        return row_data

    _ODDS_KEY_MAP = {spec.odds_key.removeprefix("odds_"): spec.key for spec in MARKET_CATALOG}

    def _flatten_odds(self, odds: dict) -> dict:
        """Flatten an odds dict into odds_* columns (None entries become 0.0)."""
        return {f"odds_{key}": (odds.get(src) or 0.0) for key, src in self._ODDS_KEY_MAP.items()}

    # ── Match browsing ────────────────────────────────────────────────────────

    def filter_matches(
        self,
        search_text: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        min_sources: int | None = None,
    ) -> pd.DataFrame:
        """
        Return a filtered view of the loaded match DataFrame.

        Parameters
        ----------
        search_text  : Substring match on home or away team name (case-insensitive).
        date_from    : ISO date string; include only matches on or after this date.
        date_to      : ISO date string; include only matches on or before this date.
        min_sources  : Keep only rows with at least this many data sources.
        """
        if self._df.empty:
            return self._df.copy()

        out = self._df.copy()

        if search_text:
            mask = out["home"].str.contains(search_text, case=False, na=False) | out["away"].str.contains(
                search_text, case=False, na=False
            )
            out = out[mask]

        if date_from:
            out = out[out["datetime"] >= pd.to_datetime(date_from)]

        if date_to:
            end = pd.to_datetime(date_to) + pd.Timedelta(days=1) - pd.Timedelta(seconds=1)
            out = out[out["datetime"] <= end]

        if min_sources and min_sources > 1:
            out = out[out["sources"] >= min_sources]

        return out

    # ── Slip building ─────────────────────────────────────────────────────────

    def build_slip(
        self,
        profile_or_config: str | BetSlipConfig = "medium_risk",
        extra_excluded_urls: list[str] | None = None,
    ) -> list[CandidateLeg]:
        """
        Build a list of candidate legs passing the risk profile filters.

        Returns:
            list[CandidateLeg]: Structured leg data.
        """
        if self._df.empty:
            return []

        cfg = get_profile(profile_or_config) if isinstance(profile_or_config, str) else profile_or_config

        if extra_excluded_urls:
            current = list(cfg.excluded_urls or [])
            cfg.excluded_urls = current + extra_excluded_urls

        candidates = self._collect_candidates(cfg)
        if not candidates:
            return []

        return self._select_legs(candidates, cfg)

    def build_slip_auto_exclude(
        self,
        profile_or_config: str | BetSlipConfig = "medium_risk",
    ) -> list[dict[str, Any]]:
        """
        Convenience wrapper that automatically excludes all URLs that are
        already present in the slip database (active pending slips + settled).
        """
        excluded = self.get_excluded_urls()
        return self.build_slip(profile_or_config, extra_excluded_urls=excluded)

    # ── Slip persistence ──────────────────────────────────────────────────────

    def save_slip(
        self,
        profile: str,
        legs: list[CandidateLeg],
        units: float = 1.0,
    ) -> int:
        """
        Persist a bet slip and its legs to the database.

        Parameters
        ----------
        profile : Descriptive label stored alongside the slip (e.g. "medium_risk").
        legs    : List of CandidateLeg objects.
        units   : Stake size in units (default 1.0).

        Returns
        -------
        The auto-assigned slip_id.
        """
        with self.db_lock:
            total_odds = math.prod(leg.odds for leg in legs)
            # date_generated is config-tz naive wall clock (uniform with match datetimes)
            date_today = pd.Timestamp.now(tz=self._tz).tz_localize(None).strftime("%Y-%m-%d")

            cursor = self.conn.execute(
                "INSERT INTO slips (date_generated, profile, total_odds, units) VALUES (?, ?, ?, ?)",
                (date_today, profile, total_odds, units),
            )
            slip_id = cursor.lastrowid

            for leg in legs:
                # Store market value as string, not enum representation
                market_value = leg.market.value if hasattr(leg.market, "value") else str(leg.market)
                market_type_value = (
                    leg.market_type.value
                    if hasattr(leg.market_type, "value")
                    else str(leg.market_type)
                    if leg.market_type
                    else None
                )

                # Serialize predictions and odds history to JSON
                import json

                predictions_json = json.dumps(leg.predictions) if leg.predictions else None
                odds_history_json = json.dumps(leg.odds_history) if leg.odds_history else None

                self.conn.execute(
                    """INSERT INTO legs
                    (slip_id, match_name, match_datetime, market, market_type, odds,
                     result_url, league, predictions, final_score, odds_history, live_odds)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        slip_id,
                        leg.match_name,
                        coerce_datetime_str(leg.datetime),
                        market_value,
                        market_type_value,
                        leg.odds,
                        leg.result_url,
                        leg.league,
                        predictions_json,
                        None,  # final_score will be set when leg is settled
                        odds_history_json,
                        None,
                    ),
                )

            self.conn.commit()
            return slip_id

    # ── Slip retrieval ────────────────────────────────────────────────────────

    def get_slips(self, profile: str | list[str] | None = None) -> list[dict[str, Any]]:
        """
        Fetch all slips with their legs, optionally filtered by profile(s).

        Slip-level status is derived from leg statuses:
            Lost    — at least one leg is Lost
            Live    — no legs Lost but at least one Live
            Pending — no legs Lost or Live but at least one Pending
            Won     — all legs Won

        Parameters
        ----------
        profile : str | list[str] | None
            - None or "all": return all profiles
            - str: filter by single profile name
            - list[str]: filter by multiple profile names (IN clause)
        """
        query = """
            SELECT
                s.slip_id, s.date_generated, s.profile, s.total_odds, s.units,
                s.cashout_return, s.cashout_at,
                l.leg_id,
                l.match_name, l.match_datetime, l.market, l.market_type, l.odds,
                l.status, l.result_url, l.league, l.predictions, l.final_score, l.odds_history,
                l.live_odds, l.live_odds_at, l.live_score_changed_at
            FROM slips s
            LEFT JOIN legs l ON s.slip_id = l.slip_id
        """
        params: list = []

        # Handle profile filtering with support for lists
        if profile:
            if isinstance(profile, list):
                # Multiple profiles: use IN clause
                if profile:  # non-empty list
                    placeholders = ", ".join("?" for _ in profile)
                    query += f" WHERE s.profile IN ({placeholders})"
                    params.extend(profile)
            elif profile != "all":
                # Single profile
                query += " WHERE s.profile = ?"
                params.append(profile)

        query += " ORDER BY s.date_generated DESC, s.slip_id DESC"

        rows = self.fetch_rows(query, params)
        return self._rows_to_slips(rows)

    def get_slips_page(
        self,
        profile: str | list[str] | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        hide_settled: bool = False,
        live_only: bool = False,
        page: int = 1,
        page_size: int = 20,
        sort_by: str = "date_desc",
    ) -> tuple[list[BetSlip], int, list[str]]:
        """Return one filtered, sorted page of slips, its total, and available profiles."""
        if page < 1 or page_size < 1:
            raise ValueError("page and page_size must be positive")
        if page_size > 100:
            raise ValueError("page_size must not exceed 100")

        sort_expressions = {
            "date_desc": "s.date_generated DESC",
            "date_asc": "s.date_generated ASC",
            "odds_desc": "s.total_odds DESC",
            "odds_asc": "s.total_odds ASC",
            "stake_desc": "COALESCE(s.units, 0) DESC",
            "stake_asc": "COALESCE(s.units, 0) ASC",
            "net_profit_desc": """CASE
                WHEN s.cashout_return IS NOT NULL THEN s.cashout_return - COALESCE(s.units, 0)
                WHEN EXISTS (SELECT 1 FROM legs l WHERE l.slip_id = s.slip_id AND l.status = 'Lost') THEN -COALESCE(s.units, 0)
                WHEN EXISTS (SELECT 1 FROM legs l WHERE l.slip_id = s.slip_id AND l.status = 'Live') THEN 0
                WHEN EXISTS (SELECT 1 FROM legs l WHERE l.slip_id = s.slip_id AND l.status = 'Pending') THEN -1e100
                ELSE s.total_odds * COALESCE(s.units, 0) - COALESCE(s.units, 0)
            END DESC""",
            "net_profit_asc": """CASE
                WHEN s.cashout_return IS NOT NULL THEN s.cashout_return - COALESCE(s.units, 0)
                WHEN EXISTS (SELECT 1 FROM legs l WHERE l.slip_id = s.slip_id AND l.status = 'Lost') THEN -COALESCE(s.units, 0)
                WHEN EXISTS (SELECT 1 FROM legs l WHERE l.slip_id = s.slip_id AND l.status = 'Live') THEN 0
                WHEN EXISTS (SELECT 1 FROM legs l WHERE l.slip_id = s.slip_id AND l.status = 'Pending') THEN 1e100
                ELSE s.total_odds * COALESCE(s.units, 0) - COALESCE(s.units, 0)
            END ASC""",
        }
        if sort_by not in sort_expressions:
            raise ValueError(f"Unsupported slip sort order: {sort_by}")

        conditions = []
        params: list[Any] = []
        if profile:
            if isinstance(profile, list):
                placeholders = ", ".join("?" for _ in profile)
                conditions.append(f"s.profile IN ({placeholders})")
                params.extend(profile)
            elif profile != "all":
                conditions.append("s.profile = ?")
                params.append(profile)
        if date_from:
            conditions.append("substr(s.date_generated, 1, 10) >= ?")
            params.append(date_from)
        if date_to:
            conditions.append("substr(s.date_generated, 1, 10) <= ?")
            params.append(date_to)
        if hide_settled:
            conditions.extend(
                [
                    "NOT EXISTS (SELECT 1 FROM legs l WHERE l.slip_id = s.slip_id AND l.status = 'Lost')",
                    """(
                        EXISTS (SELECT 1 FROM legs l WHERE l.slip_id = s.slip_id AND l.status = 'Pending')
                        OR EXISTS (SELECT 1 FROM legs l WHERE l.slip_id = s.slip_id AND l.status = 'Live')
                    )""",
                ]
            )
        if live_only:
            conditions.append("EXISTS (SELECT 1 FROM legs l WHERE l.slip_id = s.slip_id AND l.status = 'Live')")

        where_sql = f" WHERE {' AND '.join(conditions)}" if conditions else ""
        count_rows = self.fetch_rows(f"SELECT COUNT(*) FROM slips s{where_sql}", params)
        total = int(count_rows[0][0]) if count_rows else 0

        profile_conditions = []
        profile_params: list[Any] = []
        if date_from:
            profile_conditions.append("substr(date_generated, 1, 10) >= ?")
            profile_params.append(date_from)
        if date_to:
            profile_conditions.append("substr(date_generated, 1, 10) <= ?")
            profile_params.append(date_to)
        profiles_where = f" WHERE {' AND '.join(profile_conditions)}" if profile_conditions else ""
        profile_rows = self.fetch_rows(
            f"SELECT DISTINCT profile FROM slips{profiles_where} ORDER BY profile",
            profile_params,
        )
        profiles = [row[0] for row in profile_rows]

        offset = (page - 1) * page_size
        rows = self.fetch_rows(
            f"""
            SELECT
                s.slip_id, s.date_generated, s.profile, s.total_odds, s.units,
                s.cashout_return, s.cashout_at,
                l.leg_id,
                l.match_name, l.match_datetime, l.market, l.market_type, l.odds,
                l.status, l.result_url, l.league, l.predictions, l.final_score, l.odds_history,
                l.live_odds, l.live_odds_at, l.live_score_changed_at
            FROM (
                SELECT s.*
                FROM slips s{where_sql}
                ORDER BY {sort_expressions[sort_by]}, s.date_generated DESC, s.slip_id DESC
                LIMIT ? OFFSET ?
            ) s
            LEFT JOIN legs l ON s.slip_id = l.slip_id
            ORDER BY {sort_expressions[sort_by]}, s.date_generated DESC, s.slip_id DESC
            """,
            [*params, page_size, offset],
        )
        return self._rows_to_slips(rows), total, profiles

    def get_daily_slip_pnl(
        self,
        date_from: str,
        date_to: str,
        profile: str | list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Return per-day slip counts and realized P&L for a date range."""
        conditions = ["substr(s.date_generated, 1, 10) >= ?", "substr(s.date_generated, 1, 10) <= ?"]
        params: list[Any] = [date_from, date_to]
        if profile:
            if isinstance(profile, list):
                placeholders = ", ".join("?" for _ in profile)
                conditions.append(f"s.profile IN ({placeholders})")
                params.extend(profile)
            elif profile != "all":
                conditions.append("s.profile = ?")
                params.append(profile)

        status_sql = """CASE
            WHEN EXISTS (SELECT 1 FROM legs lost WHERE lost.slip_id = s.slip_id AND lost.status = 'Lost') THEN 'Lost'
            WHEN EXISTS (SELECT 1 FROM legs live WHERE live.slip_id = s.slip_id AND live.status = 'Live') THEN 'Live'
            WHEN EXISTS (SELECT 1 FROM legs pending WHERE pending.slip_id = s.slip_id AND pending.status = 'Pending') THEN 'Pending'
            ELSE 'Won'
        END"""
        rows = self.fetch_rows(
            f"""
            WITH filtered_slips AS (
                SELECT s.*, {status_sql} AS slip_status
                FROM slips s
                WHERE {" AND ".join(conditions)}
            )
            SELECT
                substr(date_generated, 1, 10) AS slip_date,
                COUNT(*) AS slips,
                SUM(CASE WHEN slip_status = 'Won' THEN 1 ELSE 0 END) AS wins,
                SUM(CASE WHEN slip_status = 'Lost' THEN 1 ELSE 0 END) AS losses,
                SUM(CASE
                    WHEN cashout_return IS NOT NULL THEN cashout_return - units
                    WHEN slip_status = 'Won' THEN (total_odds * units) - units
                    WHEN slip_status = 'Lost' THEN -units
                    ELSE 0
                END) AS net_profit
            FROM filtered_slips
            GROUP BY substr(date_generated, 1, 10)
            ORDER BY slip_date
            """,
            params,
        )
        return [
            {
                "date": row["slip_date"],
                "slips": int(row["slips"]),
                "wins": int(row["wins"]),
                "losses": int(row["losses"]),
                "net_profit": float(row["net_profit"] or 0),
            }
            for row in rows
        ]

    def delete_slip(self, slip_id: int) -> None:
        """Delete a slip and its legs by id."""
        with self.db_lock:
            self.conn.execute("DELETE FROM legs  WHERE slip_id = ?", (slip_id,))
            self.conn.execute("DELETE FROM slips WHERE slip_id = ?", (slip_id,))
            self.conn.commit()

    def get_excluded_urls(self) -> list[str]:
        """
        Return all result_urls that must be excluded from new slip generation.

        Rule 1 — Settled (Won/Lost) legs are excluded forever.
        Rule 2 — Pending legs are excluded only while their slip is still alive
                 (i.e. the slip has no Lost leg yet).
        """
        try:
            rows = self.fetch_rows("""
                SELECT DISTINCT result_url FROM legs
                WHERE status IN ('Won', 'Lost', 'Live')
                   OR (
                       status = 'Pending'
                       AND slip_id NOT IN (
                           SELECT slip_id FROM legs WHERE status = 'Lost'
                       )
                   )
            """)
            return [r[0] for r in rows if r[0] is not None]
        except Exception as e:
            logger.info(f"[BetAssistant] get_excluded_urls error: {e}")
            return []

    # ── Validation ────────────────────────────────────────────────────────────

    def settle_leg_manually(
        self,
        leg_id: int,
        score: str,
        market: str,
        market_type: str,
    ) -> str:
        """
        Manually settle a single leg from a plain score string.

        Parameters
        ----------
        leg_id      : Primary key of the leg row.
        score       : Full-time score in 'H:A' format (e.g. '2:1').
        market      : Leg market label (e.g. '1', 'X', 'Over 2.5', 'Over 1.5', 'Over 0.5', 'Over 3.5', 'Over 4.5').
        market_type : One of 'result', 'btts', 'over_under_25', 'over_under_15',
            'over_under_05', 'over_under_35', 'over_under_45'.

        Returns
        -------
        The outcome string ('Won' or 'Lost') written to the database.

        Raises
        ------
        ValueError  : If *score* cannot be parsed.
        """
        h, a = parse_score(score)
        outcome = determine_outcome(h, a, market, market_type)
        self.update_leg(leg_id, outcome, final_score=score)
        logger.info(f"[BetAssistant] Manually settled leg {leg_id} → {outcome} ({score})")
        return outcome

    def score_match(
        self,
        row: dict,
        cfg: BetSlipConfig,
    ) -> list[dict]:
        """
        Score a single match row against a config and return candidate leg dicts.

        Useful for inspecting why a particular match was or was not included in a
        slip, or for building custom selection pipelines.

        Parameters
        ----------
        row : A dict with the same keys produced by :meth:`load_matches`, e.g.:
              home, away, datetime, result_url, sources,
              cons_home, cons_draw, cons_away, ... odds_home, ...
        cfg : A named profile string or a BetSlipConfig instance.

        Returns
        -------
        List of candidate dicts (may be empty) — each contains
        market, market_type, consensus, odds, tier, score.
        """
        candidates: list[dict] = []
        url = row.get("result_url")
        if not is_valid_url(url):
            return candidates

        match_name = f"{row['home']} vs {row['away']}"
        for m_type, market_cols in MARKET_MAP.items():
            for cons_col, odds_col, label in market_cols:
                if cfg.included_markets and label not in cfg.included_markets:
                    continue
                consensus = float(row.get(cons_col, 0))
                odds = float(row.get(odds_col, 0))
                if consensus >= cfg.consensus_floor and odds >= cfg.min_leg_odds:
                    sources = int(row.get("sources", 0))
                    opt = CandidateLeg(
                        match_name=match_name,
                        datetime=row["datetime"],
                        market=label,
                        market_type=m_type,
                        consensus=consensus,
                        odds=odds,
                        result_url=url,
                        sources=sources,
                    )
                    ideal = cfg.target_odds ** (1.0 / max(1, cfg.target_legs))
                    max_s = sources or 1
                    tier, sc, qual = score_pick(opt, ideal, max_s, cfg)
                    candidates.append(
                        {
                            "match": match_name,
                            "datetime": row["datetime"],
                            "market": label,
                            "market_type": m_type,
                            "consensus": consensus,
                            "odds": odds,
                            "result_url": url,
                            "sources": sources,
                            "tier": tier,
                            "score": sc,
                            "quality": qual,
                        }
                    )

        return candidates

    def build_slip_from_df(
        self,
        df: pd.DataFrame,
        profile_or_config: str | BetSlipConfig = "medium_risk",
        extra_excluded_urls: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """
        One-shot convenience: load *df*, build a slip, and return legs without
        persisting anything to the database.

        Equivalent to calling :meth:`load_matches` then :meth:`build_slip`,
        but restores the original internal DataFrame afterwards so callers
        that already have data loaded are not affected.
        """
        previous_df = self._df.copy()
        try:
            self.load_matches(df)
            return self.build_slip(profile_or_config, extra_excluded_urls)
        finally:
            self._df = previous_df

    def process_leg_result(
        self,
        leg_id: int,
        info: MatchResultInfo,
        market: MarketKey,
        market_type: MarketType,
        match_name: str,
    ) -> LegOutcomeInfo | None:
        """
        Evaluate a MatchResultInfo against a specific leg's market, calculate outcome,
        and apply the update to the SQLite database if the leg status has advanced.
        Can be used manually to force-process an explicit match result object against a leg.
        """
        outcome_info = LegOutcomeInfo(
            leg_id=leg_id,
            match_name=match_name,
            market=market,
            score=info.score,
            minute=info.minute,
        )

        if info.status == MatchStatus.FT and info.score:
            try:
                h, a = parse_score(info.score)
                outcome_info.outcome = determine_outcome(h, a, market, market_type)
            except Exception:
                pass

            if outcome_info.outcome in (Outcome.WON, Outcome.LOST):
                self.update_leg(leg_id, outcome_info.outcome, final_score=info.score)
                return outcome_info

        elif info.status == MatchStatus.LIVE:
            self.update_live_leg(leg_id, info.score)
            if info.score:
                score_rows = self.fetch_rows(
                    "SELECT live_score_changed_at FROM legs WHERE leg_id = ?",
                    (leg_id,),
                )
                if score_rows and is_score_cooldown_elapsed(score_rows[0]["live_score_changed_at"]):
                    try:
                        home, away = parse_score(info.score)
                    except ValueError:
                        return outcome_info
                    early_outcome = determine_live_early_outcome(home, away, market, market_type)
                    if early_outcome is not None:
                        self.update_leg(leg_id, early_outcome, final_score=info.score)
                        outcome_info.outcome = early_outcome
            return outcome_info

        return None

    def validate_slips(
        self,
        progress_callback: Callable[[int, int, str], None] | None = None,
        cancel_event: Event | None = None,
    ) -> ValidationReport:
        """Retrieve match data from the provider, settle legs, and optionally report progress."""
        self.reopen_if_changed()

        pending = self.fetch_rows(
            """
            SELECT l.leg_id, l.result_url, l.market, l.market_type, l.match_name
            FROM legs l
            WHERE l.status IN ('Pending', 'Live')
              AND COALESCE(TRIM(l.result_url), '') != ''
            """
        )

        errors = [0]
        live_matches: list[LegOutcomeInfo] = []
        settled_matches: list[LegOutcomeInfo] = []

        url_to_legs = {}
        for row in pending:
            leg_id, url, market, market_type, match_name = tuple(row)
            if url not in url_to_legs:
                url_to_legs[url] = []
            url_to_legs[url].append((leg_id, market, market_type, match_name))

        urls = list(url_to_legs.keys())
        checked = len(urls)
        if not urls:
            if progress_callback:
                progress_callback(0, 0, "")
            return ValidationReport(checked=0, settled=[], live=[], errors=0)

        def _fetch_match_data(url: str) -> tuple[str, LiveMatchData | None]:
            """Retrieve provider data for one match in a worker thread."""
            if cancel_event and cancel_event.is_set():
                return url, None
            provider = self._live_data_provider
            if provider is None:
                raise RuntimeError("A live_data_provider is required to validate match results")
            picks = list(dict.fromkeys((market, market_type) for _, market, market_type, _ in url_to_legs[url]))
            data = provider(url, picks, timeout=LIVE_DATA_TIMEOUT_SECONDS)
            return url, data

        max_concurrency = 10
        completed = 0
        progress_lock = Lock()

        def _report_progress(current_url: str = "") -> None:
            if not progress_callback:
                return
            with progress_lock:
                leg_rows = url_to_legs.get(current_url)
                current_match = leg_rows[0][3] if leg_rows else ""
                checked_so_far = completed
            progress_callback(checked_so_far, checked, current_match)

        executor = ThreadPoolExecutor(max_workers=max_concurrency)
        futures: dict[Future[tuple[str, LiveMatchData | None]], str] = {}
        next_url = 0
        cancelled = False
        pending_results: list[tuple[str, LiveMatchData | None]] = []
        try:
            _report_progress()
            while next_url < len(urls) and len(futures) < max_concurrency:
                if cancel_event and cancel_event.is_set():
                    cancelled = True
                    break
                url = urls[next_url]
                futures[executor.submit(_fetch_match_data, url)] = url
                next_url += 1

            while futures and not cancelled:
                if cancel_event and cancel_event.is_set():
                    cancelled = True
                    break
                done, _ = wait(futures, timeout=0.2, return_when=FIRST_COMPLETED)
                for future in done:
                    url = futures.pop(future)
                    if cancel_event and cancel_event.is_set():
                        cancelled = True
                        break
                    try:
                        pending_results.append(future.result())
                    except Exception as exc:
                        errors[0] += 1
                        logger.error("[BetAssistant] match data lookup failure on %s: %s", url, exc)

                    with progress_lock:
                        completed += 1
                    _report_progress(url)
                    if next_url < len(urls) and not (cancel_event and cancel_event.is_set()):
                        next_url_url = urls[next_url]
                        futures[executor.submit(_fetch_match_data, next_url_url)] = next_url_url
                        next_url += 1
                cancelled = bool(cancel_event and cancel_event.is_set())
        finally:
            if cancelled:
                for future in futures:
                    future.cancel()
            executor.shutdown(wait=not cancelled, cancel_futures=cancelled)

        for url, live_data in pending_results:
            if live_data is None:
                continue
            try:
                if live_data.minute is None:
                    if not live_data.score:
                        raise ValueError("provider returned a finished match without a final score")
                    parse_score(live_data.score)
                    status = MatchStatus.FT
                else:
                    status = MatchStatus.LIVE
                base_info = MatchResultInfo(
                    status=status,
                    score=live_data.score or "",
                    minute=live_data.minute or "",
                )

                for leg_id, market, market_type, match_name in url_to_legs[url]:
                    outcome_info = self.process_leg_result(leg_id, base_info, market, market_type, match_name)
                    if not outcome_info:
                        continue
                    if base_info.status == MatchStatus.LIVE and outcome_info.outcome not in (Outcome.WON, Outcome.LOST):
                        outcome_info.live_odds = live_data.live_odds.get((market, market_type))
                        self.update_live_odds(leg_id, outcome_info.live_odds)
                        quote_state = self.fetch_rows(
                            "SELECT live_odds_at, live_score_changed_at FROM legs WHERE leg_id = ?",
                            (leg_id,),
                        )[0]
                        if not is_live_quote_usable(
                            outcome_info.live_odds,
                            quote_state["live_score_changed_at"],
                            quote_state["live_odds_at"],
                        ):
                            outcome_info.live_odds = None
                    elif base_info.status == MatchStatus.LIVE:
                        outcome_info.live_odds = None

                    if outcome_info.outcome in (Outcome.WON, Outcome.LOST):
                        settled_matches.append(outcome_info)

                    elif base_info.status == MatchStatus.LIVE:
                        live_matches.append(outcome_info)

            except Exception as e:
                errors[0] += 1
                logger.error("[BetAssistant] match data processing failure on %s: %s", url, e)

        return ValidationReport(
            checked=checked,
            settled=settled_matches,
            live=live_matches,
            errors=errors[0],
            cancelled=cancelled,
        )

    def update_leg(self, leg_id: int, status: str, final_score: str | None = None) -> None:
        """Manually override a leg outcome ('Won', 'Lost', or 'Pending')."""
        with self.db_lock:
            if final_score is not None:
                self.conn.execute(
                    "UPDATE legs SET status = ?, final_score = ? WHERE leg_id = ?",
                    (status, final_score, leg_id),
                )
            else:
                self.conn.execute("UPDATE legs SET status = ? WHERE leg_id = ?", (status, leg_id))
            self.conn.commit()

    def update_live_leg(self, leg_id: int, score: str | None) -> None:
        """Store the latest live score and restart its cash-out cooldown on change."""
        now = datetime.now(UTC).isoformat()
        with self.db_lock:
            rows = self.fetch_rows(
                "SELECT final_score, live_score_changed_at FROM legs WHERE leg_id = ?",
                (leg_id,),
            )
            if not rows:
                raise KeyError(f"Leg {leg_id} not found")
            previous_score, changed_at = rows[0]
            if score is not None and (score != previous_score or changed_at is None):
                changed_at = now
            if score is None:
                self.conn.execute(
                    "UPDATE legs SET status = ? WHERE leg_id = ?",
                    (Outcome.LIVE, leg_id),
                )
            else:
                self.conn.execute(
                    """UPDATE legs
                       SET status = ?, final_score = ?, live_score_changed_at = ?
                       WHERE leg_id = ?""",
                    (Outcome.LIVE, score, changed_at, leg_id),
                )
            self.conn.commit()

    def update_live_odds(self, leg_id: int, live_odds: float | None) -> None:
        """Persist the latest live price for a leg, clearing it when unavailable."""
        if live_odds is not None and (not math.isfinite(live_odds) or live_odds <= 0):
            return
        with self.db_lock:
            self.conn.execute(
                """UPDATE legs
                   SET live_odds = ?, live_odds_at = ?
                   WHERE leg_id = ? AND status = 'Live'""",
                (live_odds, datetime.now(UTC).isoformat() if live_odds is not None else None, leg_id),
            )
            self.conn.commit()

    def cash_out_slip(self, slip_id: int, threshold_pct: float | None = None) -> dict[str, float | str]:
        """Settle an open slip at its current estimated gross return."""
        if threshold_pct is not None and (not math.isfinite(threshold_pct) or not 0 <= threshold_pct <= 100):
            raise ValueError("Cash-out threshold must be between 0 and 100")

        with self.db_lock:
            slip_rows = self.fetch_rows(
                "SELECT total_odds, units, cashout_return FROM slips WHERE slip_id = ?",
                (slip_id,),
            )
            if not slip_rows:
                raise KeyError(f"Slip {slip_id} not found")
            total_odds, units, existing_return = slip_rows[0]
            if existing_return is not None:
                raise ValueError("Slip has already been cashed out")

            leg_rows = self.fetch_rows(
                "SELECT status, odds, live_odds, live_odds_at, live_score_changed_at FROM legs WHERE slip_id = ?",
                (slip_id,),
            )
            status = self._derive_slip_status([row["status"] for row in leg_rows])
            if status not in (Outcome.PENDING, Outcome.LIVE):
                raise ValueError("Only pending or live slips can be cashed out")

            estimate = estimate_cashout(
                float(total_odds),
                float(units),
                [
                    {
                        "status": row["status"],
                        "odds": row["odds"],
                        "live_odds": row["live_odds"],
                        "live_odds_at": row["live_odds_at"],
                        "live_score_changed_at": row["live_score_changed_at"],
                    }
                    for row in leg_rows
                ],
            )
            if estimate is None:
                raise ValueError("Cash-out value is unavailable for this slip")
            cashout_return = estimate["cashout_value"]
            if threshold_pct is not None:
                maximum_return = float(total_odds) * float(units)
                potential_profit = maximum_return - float(units)
                threshold_return = float(units) + potential_profit * threshold_pct / 100
                if cashout_return < threshold_return and not math.isclose(
                    cashout_return,
                    threshold_return,
                    rel_tol=1e-12,
                    abs_tol=1e-12,
                ):
                    raise CashoutThresholdNotMet("Cash-out threshold has not been reached")

            cashout_at = datetime.now(UTC).isoformat()
            cursor = self.conn.execute(
                """UPDATE slips
                   SET cashout_return = ?, cashout_at = ?
                   WHERE slip_id = ? AND cashout_return IS NULL""",
                (cashout_return, cashout_at, slip_id),
            )
            if cursor.rowcount != 1:
                raise ValueError("Slip has already been cashed out")
            self.conn.commit()
            return {
                "cashout_return": cashout_return,
                "cashout_profit": cashout_return - float(units),
                "cashout_at": cashout_at,
            }

    # ══════════════════════════════════════════════════════════════════════════
    # Private helpers
    # ══════════════════════════════════════════════════════════════════════════

    # ── Consensus calculation ─────────────────────────────────────────────────

    @staticmethod
    def _calc_consensus(scores: list) -> dict[str, dict[str, float]]:
        """Derive result / over-under / BTTS consensus from historical scores."""
        return calc_consensus(scores)

    # ── Candidate collection ──────────────────────────────────────────────────

    def _collect_candidates(self, cfg: BetSlipConfig) -> list[dict]:
        """Collect candidate legs passing config filters from matches."""
        # Compute now in config timezone, strip tzinfo for naive comparison
        # with match datetimes (which are naive wall-clock in config tz).
        now = pd.Timestamp.now(tz=self._tz).tz_localize(None)
        date_from = pd.to_datetime(cfg.date_from) if cfg.date_from else None
        # Effective floor is max of profile date_from and current time
        effective_date_from = max(date_from, now) if date_from is not None else now
        date_to = (pd.to_datetime(cfg.date_to) + pd.Timedelta(days=1)) if cfg.date_to else None
        excluded = set(cfg.excluded_urls or [])
        markets = cfg.included_markets

        candidates = []
        filtered_past_ongoing = 0
        for _, row in self._df.iterrows():
            if not self._row_passes_filters(row, cfg, effective_date_from, date_to, excluded):
                filtered_past_ongoing += 1
                continue

            league = None if pd.isna(row.get("league", None)) else row.get("league", None)
            match_name = f"{row['home']} vs {row['away']}"

            # Get filtered scores for this match (already filtered by excluded_sources in load_matches)
            filtered_scores = row.get("_filtered_scores", [])

            for m_type, market_cols in MARKET_MAP.items():
                for cons_col, odds_col, label in market_cols:
                    leg = self._cell_to_candidate(
                        row,
                        cfg,
                        markets,
                        m_type,
                        cons_col,
                        odds_col,
                        label,
                        match_name,
                        league,
                        filtered_scores,
                    )
                    if leg is not None:
                        candidates.append(leg)

        if filtered_past_ongoing:
            logger.debug(f"Excluded {filtered_past_ongoing} past/ongoing matches (generation-time filter)")
        return candidates

    def _row_passes_filters(self, row, cfg, date_from, date_to, excluded) -> bool:
        """
        Check date, URL and league filters for one match row.

        date_from is the effective floor (max of profile date_from and current time
        in config timezone).
        """
        if date_from and row["datetime"] < date_from:
            return False
        if date_to and row["datetime"] >= date_to:
            return False
        url = row.get("result_url")
        if not is_valid_url(url) or url in excluded:
            return False

        # --- league filter ---
        league = row.get("league", None)
        if pd.isna(league):
            league = None
        return not (cfg.included_leagues and (league is None or league not in cfg.included_leagues))

    def _cell_to_candidate(
        self,
        row,
        cfg,
        markets,
        m_type,
        cons_col,
        odds_col,
        label,
        match_name,
        league,
        filtered_scores,
    ):
        """Build a CandidateLeg from one market cell if it passes all gate filters."""
        if markets and label not in markets:
            return None
        consensus = float(row.get(cons_col, 0))
        odds = float(row.get(odds_col, 0))
        if not (consensus >= cfg.consensus_floor and odds >= cfg.min_leg_odds):
            return None
        # Hard filter for max single leg odds
        if odds > resolve_max_leg_odds(cfg):
            return None

        # Apply shrinkage BEFORE edge check (Phase 1 fix)
        sources = int(row["sources"])
        shrinkage_k = resolve_shrinkage_k(cfg)
        adj_cons = adjusted_consensus(consensus, sources, shrinkage_k)
        # Apply min_source_edge hard filter with adjusted consensus
        min_edge = resolve_min_source_edge(cfg)
        implied_prob = 1.0 / odds
        source_edge = (adj_cons / 100.0) - implied_prob
        if source_edge < min_edge:
            return None
        # Odds movement per market
        mov_dir, mov_str = self._get_market_movement(row.get("odds"), stripped_key(odds_col))

        # Build per-source predictions for this leg's market
        leg_predictions = self._build_leg_predictions(filtered_scores, m_type)

        # Build flat odds history: past snapshots keep their 'ts'; current
        # top-level odds become the final snapshot stamped with 'now'.
        now_iso = pd.Timestamp.now(tz=self._tz).isoformat()
        odds_history = self.build_odds_history(row.get("odds"), now_iso)

        return CandidateLeg(
            match_name=match_name,
            datetime=row["datetime"],
            market=label,
            market_type=m_type,
            consensus=consensus,
            odds=odds,
            result_url=row["result_url"],
            sources=sources,
            league=league,
            _adjusted_consensus=adj_cons,
            odds_movement_direction=mov_dir,
            odds_movement_strength=mov_str,
            predictions=leg_predictions,
            odds_history=odds_history,
        )

    @staticmethod
    def build_odds_history(odds_dict: dict | None, now_iso: str) -> list[dict]:
        """Build the flat odds-history list stored on slips.db legs.

        Historical snapshots from ``odds_dict['history']`` keep their
        original ``ts``; the current top-level odds are appended as the
        final snapshot with ``ts`` set to ``now_iso``.
        """
        if not odds_dict:
            return []
        history = [dict(h) for h in odds_dict.get("history", []) if isinstance(h, dict)]
        current = {k: v for k, v in odds_dict.items() if k != "history" and v is not None}
        if current:
            snapshot = {"ts": now_iso}
            snapshot.update(current)
            history.append(snapshot)
        return history

    def append_legs_odds_history(self, odds_by_url: dict[str, dict], now_iso: str) -> int:
        """Append a fresh snapshot to every pending leg matched by result_url.

        Called on each matches.db pull so the closing line survives in
        slips.db even after the match leaves matches.db. Returns the number
        of legs updated.
        """
        import json

        updated = 0
        with self.db_lock:
            rows = self.fetch_rows("SELECT leg_id, result_url, odds_history FROM legs WHERE status IN ('Pending', 'Live')")
            for leg_id, url, odds_history_json in rows:
                odds_dict = odds_by_url.get(url)
                if not odds_dict:
                    continue
                current = {k: v for k, v in odds_dict.items() if k != "history" and v is not None}
                if not current:
                    continue
                snapshot = {"ts": now_iso}
                snapshot.update(current)

                try:
                    history = json.loads(odds_history_json) if odds_history_json else []
                except (json.JSONDecodeError, TypeError):
                    history = []
                if not isinstance(history, list):
                    history = []

                # Skip duplicate consecutive snapshots (same values)
                if history and all(history[-1].get(k) == v for k, v in current.items()):
                    continue

                history.append(snapshot)
                self.conn.execute(
                    "UPDATE legs SET odds_history = ? WHERE leg_id = ?",
                    (json.dumps(history), leg_id),
                )
                updated += 1
            self.conn.commit()
        return updated

    def _build_leg_predictions(self, filtered_scores: list[dict], market_type: MarketType) -> list[dict]:
        """
        Build per-source predictions for a specific market from filtered scores.

        Each prediction dict contains:
        - source: str
        - home: float (predicted home goals)
        - away: float (predicted away goals)
        NOTE: predicted_outcome is NOT stored - it's computed at query time from home/away + market
        """
        predictions = []
        for score in filtered_scores:
            source = score.get("source", "unknown")
            home = score.get("home", 0) or 0
            away = score.get("away", 0) or 0

            predictions.append(
                {
                    "source": source,
                    "home": home,
                    "away": away,
                }
            )

        return predictions

    @staticmethod
    def _get_market_movement(odds_dict: dict | None, market_key: str) -> tuple[str | None, float]:
        """Extract movement direction and strength for a specific market from odds history."""
        if not odds_dict or not isinstance(odds_dict, dict):
            return None, 0.0
        history = odds_dict.get("history", [])
        if not history or len(history) < 2:
            return None, 0.0
        first = history[0]
        cur_val = odds_dict.get(market_key)
        first_val = first.get(market_key)
        if cur_val is None or first_val is None or first_val == 0:
            return None, 0.0
        if not isinstance(cur_val, (int, float)) or not isinstance(first_val, (int, float)):
            return None, 0.0
        change_pct = abs(cur_val - first_val) / first_val
        if cur_val > first_val:
            return "up", round(change_pct, 4)
        elif cur_val < first_val:
            return "down", round(change_pct, 4)
        return "stable", 0.0

    # ── Leg selection loop ────────────────────────────────────────────────────

    @staticmethod
    def _select_legs(candidates: list[CandidateLeg], cfg: BetSlipConfig) -> list[CandidateLeg]:
        """Pick legs for a slip from candidates using the scoring config."""
        stop_threshold = resolve_stop_threshold(cfg)
        max_legs = resolve_max_legs(cfg)
        min_legs = max(1, int(cfg.target_legs * cfg.min_legs_fill_ratio))
        max_sources = max((c.sources for c in candidates), default=1)

        selected: list[CandidateLeg] = []
        seen_matches: set = set()
        total_odds: float = 1.0

        while len(selected) < max_legs:
            if total_odds >= cfg.target_odds * stop_threshold and len(selected) >= min_legs:
                break

            remaining_target = cfg.target_odds / total_odds
            remaining_legs = max(1, cfg.target_legs - len(selected))
            ideal_per_leg = remaining_target ** (1.0 / remaining_legs)

            scored = []
            for c in candidates:
                if c.match_name not in seen_matches:
                    tier, score, quality = score_pick(c, ideal_per_leg, max_sources, cfg, use_preadjusted=True)
                    scored.append((tier, score, quality, c))

            if not scored:
                break

            # Sort by score DESC (continuous penalty already applied), tier as tiebreaker
            scored.sort(key=lambda x: (-x[1], x[0]))
            tier, score, quality, best = scored[0]

            # Quality floor check using pre-computed value
            min_quality = resolve_min_pick_quality(cfg)
            if min_quality > 0.0 and quality < min_quality:
                break

            # Populate UI-only fields
            best.tier = tier
            best.score = score
            best.quality = quality

            selected.append(best)
            seen_matches.add(best.match_name)
            total_odds *= best.odds

        if len(selected) < min_legs:
            return []

        return selected

    # ── DB row → structured slip ──────────────────────────────────────────────

    @staticmethod
    def _derive_slip_status(leg_statuses: list[str]) -> Outcome:
        """
        Derive the overall slip status from a list of leg statuses.

        Priority: Lost > Live > Pending > Won
        """
        statuses = set(leg_statuses)
        if Outcome.LOST in statuses:
            return Outcome.LOST
        if Outcome.LIVE in statuses:
            return Outcome.LIVE
        if Outcome.PENDING in statuses:
            return Outcome.PENDING
        return Outcome.WON

    @staticmethod
    def _rows_to_slips(rows: list) -> list[BetSlip]:
        """
        Group flat SQL rows from the slips+legs JOIN into nested BetSlip objects.
        """
        slips: dict[int, BetSlip] = {}

        for (
            slip_id,
            date,
            profile,
            total_odds,
            units,
            cashout_return,
            cashout_at,
            leg_id,
            match,
            dt,
            market,
            m_type,
            odds,
            status,
            url,
            league,
            predictions_json,
            final_score,
            odds_history_json,
            live_odds,
            live_odds_at,
            live_score_changed_at,
        ) in rows:
            if slip_id not in slips:
                slips[slip_id] = BetSlip(
                    slip_id=slip_id,
                    date_generated=date,
                    profile=profile,
                    total_odds=total_odds,
                    units=units,
                    legs=[],
                    cashout_return=cashout_return,
                    cashout_at=cashout_at,
                )

            if match:
                leg_dt = None
                if dt:
                    try:
                        leg_dt = datetime.strptime(dt, "%Y-%m-%dT%H:%M:%S")
                    except (ValueError, TypeError):
                        leg_dt = dt

                # Parse predictions JSON
                import json

                predictions = []
                if predictions_json:
                    try:
                        predictions = json.loads(predictions_json)
                    except (json.JSONDecodeError, TypeError):
                        predictions = []

                odds_history = []
                if odds_history_json:
                    try:
                        odds_history = json.loads(odds_history_json)
                    except (json.JSONDecodeError, TypeError):
                        odds_history = []

                slips[slip_id].legs.append(
                    BetLeg(
                        leg_id=leg_id,
                        match_name=match,
                        datetime=leg_dt,
                        market=market,
                        market_type=m_type,
                        odds=odds,
                        status=status,
                        result_url=url,
                        league=league,
                        predictions=predictions,
                        final_score=final_score,
                        odds_history=odds_history,
                        live_odds=live_odds,
                        live_odds_at=live_odds_at,
                        live_score_changed_at=live_score_changed_at,
                    )
                )

        result = []
        for slip in slips.values():
            slip.slip_status = BetAssistant._derive_slip_status([leg.status for leg in slip.legs])
            result.append(slip)

        return result
