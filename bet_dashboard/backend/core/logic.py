"""AppLogic: unified business logic plus ticker daemons."""

import math
import os
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from threading import Event, Lock, RLock
from typing import Any
from urllib.parse import urlparse
from uuid import uuid4
from zoneinfo import ZoneInfo

import pandas as pd

# Import analytics utilities
from core.analytics_utils import (
    _get_realized_profit,
    _get_status_value,
    _is_financially_settled,
    calculate_biggest_win_loss,
    calculate_initial_bankroll,
    calculate_kelly_recommendation,
    calculate_overall_edge,
    calculate_profit_factor,
    calculate_streak_metrics,
    get_rolling_edge_trend,
)
from core.config_helpers import _RUNTIME_ONLY, _yaml_to_config, ensure_default_profiles
from core.ticker_service import TickerService
from core.ws import ws_manager
from scrape_kit import SettingsManager, configure

from bet_crawler.live_data_provider import fetch_betexplorer_live_data
from bet_framework.BetAssistant import BetAssistant, BetSlipConfig
from bet_framework.core import leagues
from bet_framework.core.cashout import CashoutThresholdNotMet, estimate_cashout
from bet_framework.core.Slip import CandidateLeg
from bet_framework.MatchesManager import MatchesManager


class ValidationInProgressError(RuntimeError):
    """Raised when a validation is already active for this application."""


class ThreadSafeSettingsManager(SettingsManager):
    """Serialize settings reloads and writes shared by API worker threads."""

    def __init__(self, directory: str) -> None:
        self._access_lock = RLock()
        super().__init__(directory)

    def get(self, *keys: str) -> Any | None:
        with self._access_lock:
            return super().get(*keys)

    def write(self, name: str, data: dict[str, Any], *, subpath: str | Path | None = None) -> None:
        with self._access_lock:
            super().write(name, data, subpath=subpath)

    def delete(self, name: str, *, subpath: str | Path | None = None) -> None:
        with self._access_lock:
            super().delete(name, subpath=subpath)


def _profile_is_active(cfg: dict) -> bool:
    """The gate the generator ticker actually uses — one place, no second opinion.

    A profile is active when ``auto_generate`` is set (the modern flag) OR it
    carries a legacy truthy ``run_daily_count``. An explicit
    ``auto_generate: False`` is authoritative and never overridden by a leftover
    count, which is what "Auto off hides and gates the Daily field, it does not
    rewrite it" means on disk.
    """
    if cfg.get("auto_generate") is False:
        return False
    return bool(cfg.get("auto_generate") or int(cfg.get("run_daily_count") or 0) > 0)


def _order_sort_key(value: Any) -> tuple[int, float]:
    """Sort key for profile ``order`` values that must never raise.

    Hand-edited profile YAML can hold "2" (string) or 2.5 (float) next to an
    int, and a TypeError inside the generator ticker predicate would kill the
    daemon thread. Numeric values sort first by their number;
    anything unparseable sorts last, alphabetically.
    """
    try:
        return (0, float(value))
    except (TypeError, ValueError):
        return (1, 0.0)


def _units_std(settled, n_settled: int, avg_units: float) -> float:
    """Sample standard deviation of stakes (0.0 when fewer than two slips)."""
    if n_settled <= 1:
        return 0.0
    return round((sum((s.units - avg_units) ** 2 for s in settled) / (n_settled - 1)) ** 0.5, 2)


def _daily_pnl_and_sharpe(settled) -> tuple[dict[str, float], float | None]:
    """Aggregate daily P&L and the annualised Sharpe ratio over those days."""
    daily_pnl: dict[str, float] = {}
    for s in settled:
        day = s.date_generated[:10]
        pnl = _get_realized_profit(s)
        if pnl is None:
            continue
        daily_pnl[day] = daily_pnl.get(day, 0.0) + pnl

    sharpe_ratio: float | None = None
    if len(daily_pnl) >= 3:
        vals = list(daily_pnl.values())
        _m = sum(vals) / len(vals)
        _std = (sum((v - _m) ** 2 for v in vals) / len(vals)) ** 0.5
        sharpe_ratio = round((_m / _std * (252**0.5)) if _std > 0 else 0.0, 2)
    return daily_pnl, sharpe_ratio


def _partition_slips(slips):
    """Split financially settled slips from outcome wins and pending predictions."""
    settled = [s for s in slips if _is_financially_settled(s)]
    won = [s for s in slips if _get_status_value(s.slip_status) == "Won"]
    pending = [s for s in slips if _get_status_value(s.slip_status) == "Pending"]
    return settled, won, pending


class AppLogic:
    """Unified application logic combining DashboardLogic and service orchestration.

    Lifecycle:
        1. Created at startup → starts TickerService daemon threads
        2. Lifespan sets event loop on ws_manager so broadcast_sync works
        3. TickerServices call _do_pull / _do_generate / _do_verify → broadcast events
        4. API routes call delegating methods that broadcast after state changes
    """

    def _get_status_value(self, status) -> str:
        """Extract value from enum or return string representation."""
        if hasattr(status, "value"):
            return status.value
        return str(status)

    def __init__(
        self,
        matches_db_path: str,
        slips_db_path: str,
        config_path: str,
    ) -> None:
        """Load config, open the logic DBs, and wire the WS manager."""
        self._matches_db_path = matches_db_path
        self._slips_db_path = slips_db_path
        self._config_path = config_path
        self._validation_lock = Lock()
        self._validation_run_lock = Lock()
        self._validation_job_id: str | None = None
        self._validation_cancel_event: Event | None = None

        configure(config_path)
        self._settings = ThreadSafeSettingsManager(config_path)
        ensure_default_profiles(config_path + "/profiles", self._settings)

        # Initialize core assistants
        self._assistant = BetAssistant(
            slips_db_path,
            self._local_tz(),
            live_data_provider=fetch_betexplorer_live_data,
        )
        self._matches_manager = MatchesManager(matches_db_path)
        self._manual_excluded: set[str] = set()

        # Pre-load match data
        self.refresh_data()

        # ETag tracking for change detection
        self._last_etag: str | None = None
        # Last run tracking for hour-based services
        self._last_generator_run: str | None = None

        # Initialize services
        svc_cfg = self._settings.get("services") or {}
        self._services: dict[str, TickerService] = {
            "puller": TickerService(
                "puller",
                self._do_pull,
                interval=5 * 60,  # Poll every 5 minutes
                predicate=self._check_for_changes,
            ),
            "generator": TickerService(
                "generator",
                self._do_generate,
                interval=60,  # Poll every minute — fire promptly at the window
                predicate=self._is_generator_hour_met,
            ),
            "verifier": TickerService(
                "verifier",
                self._do_verify,
                interval=60,
            ),
        }

        # Apply any saved toggle states
        toggles = svc_cfg.get("toggles", {})
        for name, enabled in toggles.items():
            svc = self._services.get(name)
            if svc and hasattr(svc, "set_enabled"):
                svc.set_enabled(enabled)

    # ── Broadcast helper ───────────────────────────────────────────────────────

    def _broadcast_slips_updated(self, live_data: dict | None = None) -> None:
        """Broadcast slips updated event."""
        payload = {
            "event": "slips_updated",
            "timestamp": datetime.now().isoformat(),
        }
        if live_data:
            payload["live_data"] = live_data
        ws_manager.broadcast_sync(payload)

    def _broadcast_matches_updated(self) -> None:
        """Broadcast matches updated event."""
        ws_manager.broadcast_sync(
            {
                "event": "matches_updated",
                "timestamp": self.last_pull_timestamp,
            }
        )

    def _broadcast_generation_updated(self) -> None:
        """Broadcast changes to generator run status and schedule metadata."""
        ws_manager.broadcast_sync(
            {
                "event": "generation_updated",
                "timestamp": datetime.now().isoformat(),
            }
        )

    # ── TickerService callbacks ───────────────────────────────────────────────

    def _is_generator_hour_met(self) -> bool:
        """Predicate: any active profile's own daily window is due.

        There is no global schedule time anymore: a profile without its own
        generate_hour/generate_minute never fires (per-profile windows only).
        Windows are wall-clock times in the configured ``local_timezone`` —
        the same timezone the Services UI shows Next run in — NOT
        container-local time (UTC in Docker), otherwise the gate skews by
        hours against what the UI displays.
        """
        now = self._local_now()

        # Per-profile windows: fire when one active profile is due.
        profiles_raw = self._settings.get("profiles") or {}
        for name in self._get_active_profiles():
            cfg = profiles_raw.get(name) or {}
            hour, minute = cfg.get("generate_hour"), cfg.get("generate_minute")
            if hour is not None and minute is not None and self._profile_schedule_met(name, cfg, now=now):
                return True

        # No global window: generator fires only on per-profile windows.
        return False

    def _check_for_changes(self) -> bool:
        """HEAD request to check if GitHub release has changed via ETag."""
        repo = os.environ.get("REPO", "rotarurazvan07/bet-assistant")
        url = f"https://github.com/{repo}/releases/download/latest-db/final_matches.db"
        try:
            req = urllib.request.Request(url, method="HEAD")
            with urllib.request.urlopen(req, timeout=15) as resp:  # nosec B310 - URL is hardcoded HTTPS to GitHub
                etag = resp.headers.get("ETag")
                if etag and etag != self._last_etag:
                    self._last_etag = etag
                    return True
                elif not etag:
                    # No ETag header, always download
                    return True
            return False
        except Exception as exc:
            print(f"[Puller] HEAD request failed: {exc}, will attempt download")
            return True  # On error, try to download anyway

    def _do_pull(self) -> None:
        """Ticker daemon: poll the upstream DB release and hot-swap on change."""
        try:
            print("[Puller] Change detected, downloading...")
            self.pull_matches_db(self._matches_db_path)
            self._broadcast_matches_updated()
        except Exception as exc:
            print(f"[Puller] ERROR: {exc}")

    def get_odds_movement(self, match_id: int) -> dict:
        """Get odds movement direction for a match (from embedded history)."""
        df = self.match_df
        if df.empty or match_id < 0 or match_id >= len(df):
            return {}
        odds_dict = df.iloc[match_id].get("odds")
        if not odds_dict or not isinstance(odds_dict, dict):
            return {}
        return self._matches_manager.calculate_movement_from_odds(odds_dict)

    def get_odds_movement_with_strength(self, match_id: int) -> dict:
        """Get odds movement with strength metrics for a match."""
        df = self.match_df
        if df.empty or match_id < 0 or match_id >= len(df):
            return {}
        odds_dict = df.iloc[match_id].get("odds")
        if not odds_dict or not isinstance(odds_dict, dict):
            return {}
        return self._matches_manager.calculate_movement_with_strength(odds_dict)

    def get_odds_history(self, match_id: int) -> list[dict]:
        """Get all odds snapshots for a match (from embedded history)."""
        df = self.match_df
        if df.empty or match_id < 0 or match_id >= len(df):
            return []
        odds_dict = df.iloc[match_id].get("odds")
        if not odds_dict or not isinstance(odds_dict, dict):
            return []
        history = MatchesManager._extract_history_from_odds(odds_dict)
        return [
            {
                "timestamp": h.get("ts", ""),
                "odds": {k: v for k, v in h.items() if k != "ts"},
            }
            for h in history
        ]

    def _do_generate(self) -> None:
        """Ticker daemon: generate slips for due profiles at their scheduled hour."""
        try:
            profiles = self._get_active_profiles()
            due = {name: tup for name, tup in profiles.items() if self._is_profile_due(name)}
            if due:
                results = self.generate_slips(due)
                successful = {name: due[name] for name, slips in results.items() if slips}
                if successful:
                    self._claim_profile_runs(successful, status="ok")
                self._broadcast_slips_updated()
                self._broadcast_generation_updated()
        except Exception as exc:
            print(f"[Generator] ERROR: {exc}")
            # Mark failing due profiles — status only, no separate stamp map
            due = {name: None for name in (self._get_active_profiles() or {}) if self._is_profile_due(name)}
            if due:
                self._claim_profile_runs(due, status="failed", error=str(exc))
                self._broadcast_generation_updated()

    # ── Per-profile generation schedule ──────────────────────────────────

    def _profile_cfg(self, name: str) -> dict:
        """Return the stored YAML dict for a profile (empty when missing)."""
        return (self._settings.get("profiles") or {}).get(name) or {}

    def _local_tz(self) -> ZoneInfo:
        """Configured crawler timezone (``crawlers_config.local_timezone``)."""
        crawlers_cfg = self._settings.get("crawlers_config") or {}
        tz_name = crawlers_cfg.get("local_timezone")
        if not tz_name:
            raise RuntimeError("crawlers_config.local_timezone not configured")
        return ZoneInfo(tz_name)

    def _local_now(self) -> datetime:
        """Current wall-clock time in the configured crawler timezone.

        Single source of truth for schedule math: the generator gate, the
        once-per-day guard and the Services UI's Next run all use this
        timezone so they can never disagree with each other. Container-local
        time (UTC in Docker) would skew the gate by hours against the UI.
        """
        return datetime.now(self._local_tz())

    def _profile_schedule_met(self, name: str, cfg: dict | None = None, now: datetime | None = None) -> bool:
        """True when the profile's own daily window has arrived today.

        Per-profile generate_hour/generate_minute only — there is no global
        services window anymore, so a profile without its own window never
        fires. A once-per-day guard blocks re-runs: the date is derived from
        the profile's single ``profile_last_run.at`` entry (stored ISO UTC,
        converted to the local tz — the same clock this gate reads) so the
        guard and the window check can never disagree across midnight.
        ``now`` defaults to the configured crawler timezone (see
        ``_local_now``) so the gate matches the UI's Next run.
        """
        cfg = self._profile_cfg(name) if cfg is None else cfg
        if not _profile_is_active(cfg):
            return False
        now = now or self._local_now()
        today_key = now.strftime("%Y-%m-%d")
        hour, minute = cfg.get("generate_hour"), cfg.get("generate_minute")
        # No global fallback: a profile without its own window never fires.
        if hour is None or minute is None:
            return False
        target = now.replace(
            hour=int(hour),
            minute=int(minute or 0),
            second=0,
            microsecond=0,
        )
        if now < target:
            return False
        return self._last_run_local_date(name) != today_key

    def _last_run_local_date(self, name: str) -> str | None:
        """Local-tz calendar date of the profile's last run, or None.

        Derived from the single ``profile_last_run[name].at`` ISO-UTC entry —
        there is no separate date-only stamp anymore.
        """
        runtime = self._settings.get("runtime_state") or {}
        entry = (runtime.get("profile_last_run") or {}).get(name) or {}
        at = entry.get("at")
        if not at:
            return None
        try:
            return datetime.fromisoformat(str(at)).astimezone(self._local_tz()).strftime("%Y-%m-%d")
        except ValueError:
            return None

    def _is_profile_due(self, name: str, now: datetime | None = None) -> bool:
        """Daemon due-check.

        Legacy profiles (no per-profile hour/minute) are gated by the same
        once-per-day stamp as per-profile ones, so a profile invoked directly
        (manual generation, tests) cannot regenerate twice in one day

        """
        return self._profile_schedule_met(name, now=now)

    def _claim_profile_runs(self, profiles: dict, *, status: str = "ok", error: str | None = None) -> None:
        """Record one entry per generated profile in ``profile_last_run``.

        Single source of truth for generation state:
        ``runtime_state.profile_last_run[name] = {"at": <ISO UTC>, "status":
        "ok"|"failed", "error": ...}``. The once-per-day guard derives its
        date from ``at`` (see ``_last_run_local_date``), the Services table
        shows ``at`` as "Last generated" and ``status``/``error`` as the run
        status. Covers both the scheduled ticker and the manual Generate
        button since both call this. Legacy keys (profile_last_generated,
        profile_last_generated_at, profile_run_status, last_time_generated)
        are dropped on write — no read fallback.
        """
        iso_now = datetime.now().astimezone(ZoneInfo("UTC")).isoformat()
        runtime = self._settings.get("runtime_state") or {}
        runs = runtime.get("profile_last_run") or {}
        for name in profiles:
            runs[name] = {"at": iso_now, "status": status, "error": error}
        runtime["profile_last_run"] = runs
        # Drop superseded keys — no legacy fallback.
        for legacy_key in ("profile_last_generated", "profile_last_generated_at", "profile_run_status", "last_time_generated"):
            runtime.pop(legacy_key, None)
        self._settings.write("runtime_state", runtime)

    def delete_profile(self, name: str) -> None:
        """Delete a profile YAML and purge its ``profile_last_run`` entry.

        The stamp must not outlive the profile, or a recreated profile would
        inherit the old once-per-day guard. runtime_state is rewritten only
        when an entry existed, so deleting a never-run profile creates nothing.
        """
        self._settings.delete(name, subpath="profiles")
        runtime = self._settings.get("runtime_state") or {}
        runs = runtime.get("profile_last_run") or {}
        if name in runs:
            runs.pop(name, None)
            runtime["profile_last_run"] = runs
            self._settings.write("runtime_state", runtime)

    def rename_profile(self, old_name: str, new_name: str) -> int:
        """Rename a profile and migrate its slips in one coordinated operation.

        Writes the new profile YAML and moves the ``profile_last_run`` stamp
        first, then runs the slip UPDATE inside the assistant's DB lock so a
        failure rolls both stores back: the new YAML is removed and the stamp
        restored before the error propagates. Returns the number of migrated
        slip rows (0 is valid — the profile simply had no slips).

        Raises:
            KeyError: ``old_name`` does not exist.
            ValueError: ``new_name`` already exists (case-sensitive key).
            RuntimeError: the slip UPDATE failed; profile writes rolled back.
        """
        if not new_name:
            raise ValueError("Invalid profile name")
        profiles = self._settings.get("profiles") or {}
        if old_name not in profiles:
            raise KeyError(old_name)
        # No-op rename: the frontend guards it, but the endpoint is public —
        # proceeding would rewrite the YAML and then delete it.
        if new_name == old_name:
            return 0
        if new_name in profiles:
            raise ValueError(f"Profile '{new_name}' already exists")
        data = profiles[old_name]

        # Step 1: profile YAML — write new, remember old for rollback.
        self._settings.write(new_name, data, subpath="profiles")

        # Step 2: move the once-per-day stamp with the name.
        runtime = self._settings.get("runtime_state") or {}
        runs = runtime.get("profile_last_run") or {}
        stamp = runs.pop(old_name, None)
        stamp_existed = stamp is not None
        if stamp_existed:
            runs[old_name] = stamp  # keep old until the DB step succeeds
            runtime["profile_last_run"] = runs
            self._settings.write("runtime_state", runtime)

        # Step 3: slip migration in one SQLite transaction under the DB lock.
        try:
            with self._assistant.db_lock:
                cur = self._assistant.conn.execute(
                    "UPDATE slips SET profile = ? WHERE profile = ?",
                    (new_name, old_name),
                )
                migrated = cur.rowcount
                self._assistant.conn.commit()
        except Exception as exc:
            # Compensate: remove the new YAML and restore the old stamp so
            # neither store has advanced. (Stamp still holds old_name here.)
            try:
                self._settings.delete(new_name, subpath="profiles")
            except Exception:
                pass  # the DB failure is the one worth reporting
            raise RuntimeError(f"Slip migration failed for '{old_name}' -> '{new_name}'") from exc

        # Step 4: finish the stamp move, then drop the old profile YAML.
        if stamp_existed:
            runs.pop(old_name, None)
            runs[new_name] = stamp
            runtime["profile_last_run"] = runs
            self._settings.write("runtime_state", runtime)
        self._settings.delete(old_name, subpath="profiles")
        return migrated

    def get_profile_schedules(self) -> list[dict]:
        """Profile schedule rows for the Services UI (every saved profile).

        Rows are returned in UI display order and ``order`` reports the
        EFFECTIVE position (0-based index after sorting), not the raw YAML
        value — a new profile with no ``order`` on disk still has a concrete
        position in the table, and the row must reflect that reality. The
        frontend's autosave sends these positional orders back, so the YAML
        materializes them on the next save.

        Other persisted fields report what is on disk so the UI never shows a
        value the system manufactured behind the user's back:

        * ``auto_generate`` reports ``auto_generate`` OR a legacy truthy
          ``run_daily_count`` (the gate the ticker actually uses).
        * ``run_daily_count`` reports the stored number *as stored*, including
          a stored ``0``; a legacy auto-only profile reports ``None``.
        * ``generate_hour``/``generate_minute`` report ``None`` when the
          profile has no window of its own (the UI shows a "--" placeholder;
          no fabricated 08:00).
        * ``cash_out_threshold`` reports 100 for legacy profiles whose cash-out
          toggle was off; enabled profiles retain their saved threshold.

        Computed scheduler state is reported alongside the persisted values:
        ``last_generated_at``/``last_run_status``/``last_run_error`` come from
        the single ``profile_last_run[name]`` entry (``at``/``status``/
        ``error``), ``next_run_at`` is derived server-side from the window and
        the configured timezone. ``next_run_at`` is ``None`` when auto is off
        or no window is set.
        """
        local_now = self._local_now()
        runtime = self._settings.get("runtime_state") or {}
        last_run_by_profile = runtime.get("profile_last_run") or {}

        rows = []
        for name, cfg in (self._settings.get("profiles") or {}).items():
            active = _profile_is_active(cfg)
            entry = last_run_by_profile.get(name) or {}
            cash_out_threshold = cfg.get("cash_out_threshold")
            if "cash_out" in cfg and not cfg.get("cash_out"):
                cash_out_threshold = 100.0
            elif cash_out_threshold is None:
                cash_out_threshold = 90.0 if cfg.get("cash_out") else 100.0
            rows.append(
                {
                    "name": name,
                    "auto_generate": active,
                    "generate_hour": cfg.get("generate_hour"),
                    "generate_minute": cfg.get("generate_minute"),
                    "units": cfg.get("units") if cfg.get("units") is not None else 1.0,
                    # Services-tab scope: payout defaults to 1 like units, so the
                    # row (and, after the next save, the YAML) never carries null.
                    "target_payout": cfg.get("target_payout") if cfg.get("target_payout") is not None else 1.0,
                    "cash_out_threshold": cash_out_threshold,
                    # Persisted stake_mode wins; fall back to inferring from which
                    # field has a value (legacy profiles have no stake_mode on disk).
                    "stake_mode": cfg.get("stake_mode") or ("payout" if (cfg.get("target_payout") or 0) > 0 else "units"),
                    "run_daily_count": cfg.get("run_daily_count"),
                    "order": cfg.get("order"),
                    "last_generated_at": entry.get("at"),
                    "last_run_status": entry.get("status"),
                    "last_run_error": entry.get("error"),
                    "next_run_at": self._profile_next_run(cfg, active, local_now=local_now),
                }
            )

        # Same comparator as the Services table (Number(order) || 0, then name):
        # unparseable/missing order counts as 0, tie-break alphabetical.
        def _ui_order_key(row: dict) -> tuple:
            try:
                return (float(row["order"]), row["name"])
            except (TypeError, ValueError):
                return (0.0, row["name"])

        rows.sort(key=_ui_order_key)
        for position, row in enumerate(rows):
            row["order"] = position
        return rows

    def _profile_next_run(self, cfg: dict, active: bool, *, local_now: datetime) -> str | None:
        """Next scheduled generation for one profile as a UTC ISO string.

        Server-side truth so the table never shows a time the scheduler would
        not honour. ``None`` when the profile is not active OR has no window of
        its own — a windowless active profile never fires (per-profile windows
        only, no global fallback), so there is no next run and no fabricated
        08:00 default written or displayed.
        """
        if not active:
            return None
        hour, minute = cfg.get("generate_hour"), cfg.get("generate_minute")
        if hour is None or minute is None:
            return None
        first = local_now.replace(hour=int(hour), minute=int(minute), second=0, microsecond=0)
        if first <= local_now:
            first += timedelta(days=1)
        return first.astimezone(ZoneInfo("UTC")).isoformat()

    def save_profile_schedules(self, rows: list[dict]) -> None:
        """Merge per-profile schedule rows into each profile's YAML.

        stake semantics: BOTH ``units`` and ``target_payout`` are
        always preserved on disk — ``stake_mode`` ("units"|"payout") only
        selects which one is active at generation time. A null value means
        "not provided" and never clears the persisted value, so switching
        the segmented control can never lose the other field's number.
        """
        for row in rows:
            name = row.get("name")
            if not name:
                continue
            cfg = dict(self._profile_cfg(name))
            if not cfg and name not in (self._settings.get("profiles") or {}):
                continue
            cfg.update(
                {
                    k: row[k]
                    for k in (
                        "auto_generate",
                        "generate_hour",
                        "generate_minute",
                        "run_daily_count",
                        "order",
                    )
                    if k in row
                }
            )
            if row.get("stake_mode") in ("units", "payout"):
                cfg["stake_mode"] = row["stake_mode"]
            # Tri-state: only non-null stake values write through; null = keep.
            if row.get("units") is not None:
                cfg["units"] = row["units"]
            if row.get("target_payout") is not None:
                cfg["target_payout"] = row["target_payout"]
            if row.get("cash_out_threshold") is not None:
                threshold = float(row["cash_out_threshold"])
                cfg["cash_out_threshold"] = threshold
                cfg["cash_out"] = threshold < 100
            # Services-tab scope only: both stake fields always land on disk as
            # real numbers (default 1, like units) — a null payout is never
            # persisted through this path. Other write paths (Smart Builder)
            # keep their own tri-state semantics.
            if cfg.get("units") is None:
                cfg["units"] = 1.0
            if cfg.get("target_payout") is None:
                cfg["target_payout"] = 1.0
            if row.get("run_daily_count") is not None:
                cfg["run_daily_count"] = row["run_daily_count"]
            # date_from/date_to/excluded_urls are runtime-only (Build page
            # filters, never persisted) — strip them from the profile file.
            for k in _RUNTIME_ONLY:
                cfg.pop(k, None)
            self._settings.write(name, cfg, subpath="profiles")

    def _do_verify(self) -> None:
        """Ticker daemon: poll live scores and settle active slips."""
        try:
            self.validate_and_broadcast()
        except ValidationInProgressError:
            return
        except Exception as exc:
            print(f"[Verifier] ERROR: {exc}")

    # ── Manual excluded URLs (server-lifetime) ────────────────────────────────

    def add_excluded(self, url: str) -> None:
        """Add a match URL to the manual exclusions table."""
        self._manual_excluded.add(url)

    def remove_excluded(self, url: str) -> None:
        """Remove a match URL from manual exclusions."""
        self._manual_excluded.discard(url)

    def clear_excluded(self) -> None:
        """Clear all manual exclusions."""
        self._manual_excluded.clear()

    def get_manual_excluded(self) -> list[str]:
        """Return manually excluded matches with reasons."""
        return sorted(self._manual_excluded)

    def _combined_excluded(self) -> list[str]:
        """Merge manual exclusions + DB exclusions (pending legs)."""
        return list(self._manual_excluded | set(self.get_excluded_urls()))

    # ── Properties ─────────────────────────────────────────────────────────[...]

    @property
    def match_df(self) -> pd.DataFrame:
        """Current match DataFrame (read-only reference)."""
        return self._assistant._df

    @property
    def last_pull_timestamp(self) -> str:
        """Returns the last modification time of the matches database."""
        try:
            mtime = os.path.getmtime(self._matches_db_path)
            return datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M")
        except Exception:
            return "Unknown"

    @property
    def logic(self) -> AppLogic:
        """Return self for backward compatibility with routers."""
        return self

    @property
    def services(self) -> dict[str, TickerService]:
        """Return service info for puller, generator and verifier."""
        return self._services

    @property
    def settings(self) -> SettingsManager:
        """Return scheduler settings (hour/minute) from config."""
        return self._settings

    @property
    def config_path(self) -> str:
        """Expose the resolved config directory path."""
        return self._config_path

    # ── League helpers ───────────────────────────────────────────────────────··[...]

    def get_leagues(self) -> list[str]:
        # 1. Get leagues from the core framework definitions
        """Return distinct leagues present in the matches DB."""
        framework_leagues = [
            getattr(leagues, name)
            for name in dir(leagues)
            if not name.startswith("__") and isinstance(getattr(leagues, name), str)
        ]

        # 2. Get leagues currently present in the matches database
        df = self._assistant._df
        db_leagues = []
        if df is not None and "league" in df.columns:
            db_leagues = df["league"].dropna().unique().tolist()

        # 3. Merge and sort
        return sorted(set(framework_leagues) | set(db_leagues))

    # ── Odds history sync ───────────────────────────────────────────────────

    def _sync_legs_odds_history(self) -> None:
        """Append a fresh odds snapshot to every pending leg's odds_history.

        Captures the closing line before a match leaves matches.db: the
        snapshot is written on every pull, so the last pre-kickoff snapshot
        survives in slips.db for CLV calculation.
        """
        raw_df = self._matches_manager.fetch_matches()
        if raw_df.empty:
            return

        by_url: dict[str, dict] = {}
        for _, row in raw_df.iterrows():
            url = row.get("result_url")
            if url:
                by_url[url] = row.get("odds") or {}

        if not by_url:
            return

        now_iso = self._local_now().isoformat()
        self._assistant.append_legs_odds_history(by_url, now_iso)

    # ── Match data ─────────────────────────────────────────────────────────[...]

    def refresh_data(self, excluded_sources: list[str] | None = None) -> pd.DataFrame:
        """Reload matches and odds snapshots from the DBs into cache."""
        raw_df = self._matches_manager.fetch_matches()
        self._assistant.load_matches(raw_df, excluded_sources=excluded_sources)
        return self._assistant._df.copy()

    def filter_matches(
        self,
        search_text: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        excluded_sources: list[str] | None = None,
    ) -> pd.DataFrame:
        """Return a filtered view of the loaded match DataFrame.

        If excluded_sources is provided (including empty list), reloads matches with
        consensus recalculated excluding those sources.
        """
        if excluded_sources is not None:
            # Reload matches with excluded sources to recalculate consensus
            # Empty list means include all sources (reload without exclusions)
            self.refresh_data(excluded_sources=excluded_sources)
        return self._assistant.filter_matches(search_text=search_text, date_from=date_from, date_to=date_to)

    def pull_matches_db(self, matches_db_path: str) -> str:
        """Download fresh database and merge with history preservation."""
        import tempfile

        repo = os.environ.get("REPO", "rotarurazvan07/bet-assistant")
        url = f"https://github.com/{repo}/releases/download/latest-db/final_matches.db"

        # Validate URL scheme to prevent file:// or other dangerous schemes (B310)
        parsed = urlparse(url)
        if parsed.scheme not in ("https", "http"):
            raise ValueError(f"Only HTTPS/HTTP URLs are allowed, got: {parsed.scheme}")

        # Download to temp file first
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
            temp_path = tmp.name

        try:
            urllib.request.urlretrieve(url, temp_path)  # nosec B310 - URL is hardcoded HTTPS to GitHub
        except urllib.error.URLError as e:
            os.unlink(temp_path)
            raise RuntimeError(f"Failed to download DB from Release: {e}") from e

        # Get config values for history preservation
        crawlers_cfg = self._settings.get("crawlers_config") or {}
        local_tz = crawlers_cfg.get("local_timezone")
        if not local_tz:
            raise RuntimeError("crawlers_config.local_timezone not configured")

        # Merge with history preservation — full snapshot history (needed for CLV)
        try:
            self._matches_manager.merge_with_history_preservation(
                fresh_db_path=temp_path,
                max_history=None,
                local_tz=local_tz,
            )
        finally:
            # Clean up temp file (best-effort, Windows may still lock it)
            try:
                if os.path.exists(temp_path):
                    os.unlink(temp_path)
            except OSError:
                pass  # Windows file locking; OS temp cleanup will handle it

        self.refresh_data()

        # Append a fresh snapshot to every pending leg's odds_history so the
        # closing line is captured before the match leaves matches.db.
        self._sync_legs_odds_history()
        return "Pull successful"

    # ── Slip building ────────────────────────────────────────────────────────[...]

    def build_slip(
        self,
        cfg: BetSlipConfig,
        extra_excluded_urls: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """
        Build a bet slip from a BetSlipConfig.

        Returns list of leg dicts:
            match, market, market_type, consensus, odds, result_url, sources, tier, score
        """
        # Reload matches with config's excluded_sources for complete isolation from other filters
        # Always reload when excluded_sources is explicitly set (including [] for "include all")
        if cfg.excluded_sources is not None:
            self.refresh_data(excluded_sources=cfg.excluded_sources)
        elif hasattr(cfg, "excluded_sources"):  # Field present but None - explicit "no filter"
            # Reload with empty list to ensure all sources are included
            self.refresh_data(excluded_sources=[])
        return self._assistant.build_slip(cfg, extra_excluded_urls=extra_excluded_urls)

    def build_preview(self, cfg: BetSlipConfig) -> list[CandidateLeg]:
        # Only use manual exclusions for preview - pending slip matches should show with warning
        # Reload matches with config's excluded_sources for complete isolation
        """Run the slip builder for a config and return candidate legs."""
        if cfg.excluded_sources is not None:
            self.refresh_data(excluded_sources=cfg.excluded_sources)
        elif hasattr(cfg, "excluded_sources"):
            # Reload with empty list to ensure all sources are included
            self.refresh_data(excluded_sources=[])
        return self.build_slip(cfg, extra_excluded_urls=list(self._manual_excluded))

    def generate_slips(self, profiles: dict[str, tuple]) -> dict[str, Any]:
        """
        Build and save slips for the given profiles.

        Parameters
        ----------
        profiles : {profile_name: (BetSlipConfig, units, count, target_payout)}
        """
        results = {}
        for name, (cfg, units, count, target_payout) in profiles.items():
            for _ in range(count):
                legs = self._assistant.build_slip_auto_exclude(cfg)
                if not legs:
                    break

                # Dynamic units calculation if target_payout is set
                final_units = units
                if target_payout and target_payout > 0:
                    total_odds = math.prod(leg.odds for leg in legs)
                    if total_odds > 0:
                        # Round to 1 decimal place to match dashboard convention
                        final_units = round(target_payout / total_odds, 1) or 0.1

                slip_id = self._assistant.save_slip(name, legs, final_units)
                results[name] = results.get(name, [])
                results[name].append(slip_id)
        return results

    # ── Slip persistence ──────────────────────────────────────────────────────

    def save_slip(
        self,
        profile: str,
        legs: list[dict[str, Any]],
        units: float = 1.0,
    ) -> int:
        """Persist a bet slip; return the new slip_id.

        Legs without odds_history (manual Build-page legs) get it seeded from
        the current matches.db row for their result_url, so the pull-time
        sync and CLV have a baseline snapshot — same as generated legs.
        """
        if legs and all(not getattr(leg, "odds_history", None) for leg in legs):
            raw_df = self._matches_manager.fetch_matches()
            if not raw_df.empty:
                by_url = {row.get("result_url"): row.get("odds") for _, row in raw_df.iterrows() if row.get("result_url")}
                now_iso = self._local_now().isoformat()
                for leg in legs:
                    odds_dict = by_url.get(getattr(leg, "result_url", None))
                    if odds_dict:
                        leg.odds_history = self._assistant.build_odds_history(odds_dict, now_iso)
        slip_id = self._assistant.save_slip(profile, legs, units)
        return slip_id

    # ── Validation ─────────────────────────────────────────────────────────[...]

    def validate_slips(
        self,
        progress_callback: Callable[[int, int, str], None] | None = None,
        cancel_event: Event | None = None,
    ) -> dict[str, Any]:
        """
        Scrape live / finished results and update leg statuses.

        Returns
        -------
        {
            "checked":  int,
            "settled":  int,
            "errors":   int,
            "live":     [{"leg_id", "match_name", "score", "minute", "live_odds"}, ...]
        }
        """
        result = self._assistant.validate_slips(
            progress_callback=progress_callback,
            cancel_event=cancel_event,
        )
        return result

    def cancel_validation(self, job_id: str) -> bool:
        """Request cooperative cancellation for the active validation job."""
        with self._validation_lock:
            if self._validation_job_id != job_id or self._validation_cancel_event is None:
                return False
            self._validation_cancel_event.set()
            return True

    # ── Slip retrieval ───────────────────────────────────────────────────────··[...]

    def get_slips(
        self,
        profile: str | list[str] | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
    ) -> list[Any]:
        """
        Return all slips with their legs, optionally filtered by profile and date horizon.
        """
        # Normalize "all" to None for backend
        if profile == "all":
            profile = None

        # Delegate to BetAssistant which now handles list of profiles efficiently
        slips = self._assistant.get_slips(profile)

        if date_from:
            slips = [s for s in slips if s.date_generated.split("T")[0] >= date_from]
        if date_to:
            slips = [s for s in slips if s.date_generated.split("T")[0] <= date_to]
        return slips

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
    ) -> tuple[list[Any], int, list[str]]:
        """Return one filtered slip page with total count and available profiles."""
        if profile == "all":
            profile = None
        return self._assistant.get_slips_page(
            profile=profile,
            date_from=date_from,
            date_to=date_to,
            hide_settled=hide_settled,
            live_only=live_only,
            page=page,
            page_size=page_size,
            sort_by=sort_by,
        )

    def get_daily_slip_pnl(
        self,
        date_from: str,
        date_to: str,
        profile: str | list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Return realized daily slip counts and P&L for the selected filters."""
        if profile == "all":
            profile = None
        return self._assistant.get_daily_slip_pnl(date_from, date_to, profile)

    def get_pending_urls(self) -> set:
        """result_urls already present in pending/live slip legs."""
        slips = self.get_slips()
        urls = set()
        for slip in slips:
            # spec: pending/live slip legs. A slip whose leg is Live
            # derives slip_status "Live" and must still report its leg URLs.
            if slip.slip_status in ("Pending", "Live"):
                for leg in slip.legs:
                    if leg.status in ("Pending", "Live"):
                        urls.add(leg.result_url)
        return urls

    def delete_slip(self, slip_id: int) -> None:
        """Delete a slip by id from the slips DB."""
        self._assistant.delete_slip(slip_id)

    def get_excluded_urls(self) -> list[str]:
        """URLs that must be excluded from new slip generation."""
        return self._assistant.get_excluded_urls()

    def stats(
        self,
        profile: str | list[str] | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
    ) -> dict[str, Any]:
        """Return aggregate slip statistics for the current filters."""
        slips = self.get_slips(profile, date_from, date_to)
        settled, won, pending = _partition_slips(slips)
        decided = [s for s in slips if _get_status_value(s.slip_status) in ("Won", "Lost")]
        cashed_out = [s for s in slips if s.cashout_return is not None]
        staked_settled = [s for s in settled if s.units > 0]
        staked_pending = [s for s in pending if s.units > 0 and s.cashout_return is None]
        open_exposure = round(sum(s.units for s in staked_pending), 2)

        n_settled = len(settled)
        n_decided = len(decided)
        n_cashed_out = len(cashed_out)
        n_won = len(won)
        stakes = sum(s.units for s in staked_settled)
        gross_return = sum(s.units + (_get_realized_profit(s) or 0) for s in staked_settled)
        net_profit = gross_return - stakes
        initial_bankroll = calculate_initial_bankroll(staked_settled)
        bankroll = round(initial_bankroll + net_profit, 2) if initial_bankroll is not None else None
        actual_win_rate = round((n_won / n_decided * 100) if n_decided else 0.0, 2)

        # ── New value metrics ────────────────────────────────────────────────
        avg_odds = round(sum(s.total_odds for s in decided) / n_decided, 3) if n_decided else 0.0
        implied_win_rate = round(
            (sum(1.0 / s.total_odds for s in decided if s.total_odds > 0) / n_decided * 100) if n_decided else 0.0,
            2,
        )

        # Calculate overall edge using the new unified function
        edge = calculate_overall_edge(settled)

        # ── Staking consistency ──────────────────────────────────────────────
        n_staked = len(staked_settled)
        avg_units = round(sum(s.units for s in staked_settled) / n_staked, 2) if n_staked else 0.0
        units_std = _units_std(staked_settled, n_staked, avg_units)

        # ── Sharpe ratio (daily P&L) ─────────────────────────────────────────
        daily_pnl, sharpe_ratio = _daily_pnl_and_sharpe(staked_settled)

        # Best and worst day P&L
        best_day_pnl = max(daily_pnl.values()) if daily_pnl else None
        worst_day_pnl = min(daily_pnl.values()) if daily_pnl else None

        kelly_rec = calculate_kelly_recommendation(n_won, n_decided, avg_odds, gross_return)
        edge_analysis = get_rolling_edge_trend(settled)

        # ── New advanced metrics ───────────────────────────────────────────────
        biggest_win_loss = calculate_biggest_win_loss(staked_settled)
        biggest_win_units = biggest_win_loss["biggest_win_units"]
        biggest_loss_units = biggest_win_loss["biggest_loss_units"]

        # Calculate streak metrics + profit factor
        streak_metrics = calculate_streak_metrics(slips)  # Pass all slips, not just settled ones
        profit_factor = calculate_profit_factor(staked_settled)

        return {
            "total_settled": n_settled,
            "total_decided_count": n_decided,
            "total_won_count": n_won,
            "total_cashed_out_count": n_cashed_out,
            "win_rate": actual_win_rate,
            "implied_win_rate": implied_win_rate,
            "edge": edge,
            "total_units_bet": round(stakes, 2),
            "gross_return": round(gross_return, 2),
            "net_profit": round(net_profit, 2),
            "initial_bankroll": round(initial_bankroll, 2) if initial_bankroll is not None else None,
            "bankroll": bankroll,
            "roi_percentage": round((net_profit / stakes * 100) if stakes else 0.0, 2),
            "avg_odds": avg_odds,
            "avg_units": avg_units,
            "units_std": units_std,
            "pending_count": len(pending),
            "open_exposure": open_exposure,
            "sharpe_ratio": sharpe_ratio,
            "kelly_suggested_units": kelly_rec,
            "edge_trend": edge_analysis["trend"],
            "recent_edge_value": edge_analysis["value"],
            # New advanced metrics
            "biggest_win_units": biggest_win_units,
            "biggest_loss_units": biggest_loss_units,
            "best_day_pnl": round(best_day_pnl, 2) if best_day_pnl is not None else None,
            "worst_day_pnl": round(worst_day_pnl, 2) if worst_day_pnl is not None else None,
            "current_streak": streak_metrics["current_streak"],
            "longest_win_streak": streak_metrics["longest_win_streak"],
            "longest_loss_streak": streak_metrics["longest_loss_streak"],
            "profit_factor": profit_factor,
        }

    # ── Analytics ─────────────────────────────────────────────────────────·[...]

    def daily_summary(
        self,
        profile: str | list[str] | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return daily P&L summary rows for analytics."""
        from core.analytics_utils import calculate_daily_summary

        slips = self.get_slips(profile or "all", date_from, date_to)
        return calculate_daily_summary(slips, profile, date_from, date_to)

    def market_accuracy(
        self,
        profile: str | list[str] | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return per-market accuracy breakdown for analytics."""
        from core.analytics_utils import calculate_market_accuracy

        slips = self.get_slips(profile or "all", date_from, date_to)
        return calculate_market_accuracy(slips)

    def correlation_data(
        self,
        profile: str | list[str] | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return source/market correlation data for analytics."""
        from core.analytics_utils import calculate_correlation_data

        slips = self.get_slips(profile or "all", date_from, date_to)
        decided_slips = [s for s in slips if self._get_status_value(s.slip_status) in ("Won", "Lost")]
        return calculate_correlation_data(decided_slips)

    # ── Builder ──────────────────────────────────────────────────────────[...]

    # build_preview is already defined above

    # ── Slips (with broadcast) ────────────────────────────────────────────────

    def validate_and_broadcast(self, job_id: str | None = None) -> Any:
        """Validate pending slips and broadcast live updates over WS."""
        job_id = job_id or str(uuid4())
        cancel_event = Event()
        with self._validation_lock:
            if self._validation_job_id is not None:
                raise ValidationInProgressError("Slip validation is already running")
            if not self._validation_run_lock.acquire(blocking=False):
                raise ValidationInProgressError("Slip validation is already running")
            self._validation_job_id = job_id
            self._validation_cancel_event = cancel_event

        def broadcast_progress(checked: int, total: int, current_match: str) -> None:
            ws_manager.broadcast_sync(
                {
                    "event": "validation_progress",
                    "job_id": job_id,
                    "checked": checked,
                    "total": total,
                    "current_match": current_match,
                }
            )

        try:
            result = self.validate_slips(
                progress_callback=broadcast_progress,
                cancel_event=cancel_event,
            )
            if not result.cancelled:
                self._cash_out_due_profiles()
            live_data = {
                str(item.leg_id): {
                    "score": item.score,
                    "minute": item.minute,
                    "live_odds": item.live_odds,
                }
                for item in result.live
            }
            self._broadcast_slips_updated(live_data)
            ws_manager.broadcast_sync(
                {
                    "event": "validation_completed",
                    "job_id": job_id,
                    "checked": result.checked,
                    "settled": len(result.settled),
                    "live": len(result.live),
                    "errors": result.errors,
                    "cancelled": result.cancelled,
                }
            )
            return result
        except Exception:
            ws_manager.broadcast_sync(
                {
                    "event": "validation_completed",
                    "job_id": job_id,
                    "failed": True,
                }
            )
            raise
        finally:
            with self._validation_lock:
                if self._validation_job_id == job_id:
                    self._validation_job_id = None
                    self._validation_cancel_event = None
            self._validation_run_lock.release()

    def generate_and_broadcast(self) -> dict:
        """Generate slips for active profiles and broadcast over WS.

        This is the manual Generate button (POST /api/slips/generate) — it IS
        a generation, so it claims the once-per-day guard like the ticker for profiles
        that produced at least 1 slip.
        Distinct from building a slip manually on the Build page
        (POST /api/slips -> save_slip_and_broadcast), which never touches
        generation state.
        """
        profiles = self._get_active_profiles()
        result: dict = {}
        try:
            if profiles:
                result = self.generate_slips(profiles)
                successful = {name: profiles[name] for name, slips in result.items() if slips}
                if successful:
                    self._claim_profile_runs(successful, status="ok")
                self._broadcast_generation_updated()
            self._broadcast_slips_updated()
            return result
        except Exception as exc:
            print(f"[Generator] manual ERROR: {exc}")
            self._claim_profile_runs(profiles, status="failed", error=str(exc))
            self._broadcast_generation_updated()
            self._broadcast_slips_updated()
            raise

    def save_slip_and_broadcast(self, profile: str, legs: list, units: float) -> int:
        """Persist a manual slip and broadcast the update over WS."""
        slip_id = self.save_slip(profile, legs, units)
        self._broadcast_slips_updated()
        return slip_id

    def cash_out_slip_and_broadcast(self, slip_id: int) -> dict[str, float | str]:
        """Settle a slip manually and broadcast the updated slip list."""
        result = self._assistant.cash_out_slip(slip_id)
        self._broadcast_slips_updated()
        return result

    def _cash_out_due_profiles(self) -> None:
        """Automatically settle open slips whose profile threshold is reached."""
        profiles = self._settings.get("profiles") or {}
        for slip in self.get_slips():
            if self._get_status_value(slip.slip_status) not in ("Pending", "Live"):
                continue
            if slip.cashout_return is not None:
                continue
            config = profiles.get(slip.profile) or {}
            if "cash_out" in config and not config.get("cash_out"):
                continue
            raw_threshold = config.get("cash_out_threshold")
            if raw_threshold is None:
                raw_threshold = 90.0 if config.get("cash_out") else 100.0
            threshold = float(raw_threshold)
            if not math.isfinite(threshold) or not 0 <= threshold <= 100:
                raise ValueError(f"Invalid cash-out threshold for profile '{slip.profile}'")
            if threshold >= 100:
                continue
            if (
                estimate_cashout(
                    float(slip.total_odds),
                    float(slip.units),
                    [
                        {
                            "status": self._get_status_value(leg.status),
                            "odds": leg.odds,
                            "live_odds": leg.live_odds,
                            "live_odds_at": leg.live_odds_at,
                            "live_score_changed_at": leg.live_score_changed_at,
                        }
                        for leg in slip.legs
                    ],
                )
                is None
            ):
                continue
            try:
                self._assistant.cash_out_slip(slip.slip_id, threshold_pct=threshold)
            except CashoutThresholdNotMet:
                continue

    def delete_slip_and_broadcast(self, slip_id: int) -> None:
        """Delete a slip and broadcast the update over WS."""
        self.delete_slip(slip_id)
        self._broadcast_slips_updated()

    def pull_and_broadcast(self) -> str:
        """Pull the upstream DB and broadcast refreshed matches over WS."""
        msg = self.pull_matches_db(self._matches_db_path)
        self._broadcast_matches_updated()
        return msg

    # ── Services ─────────────────────────────────────────────────────────··[...]

    def toggle_service(self, name: str) -> bool:
        """Enable or disable a named service and persist the setting."""
        svc = self._services.get(name)
        if not svc:
            return False
        new_state = not getattr(svc, "enabled", True)
        if hasattr(svc, "set_enabled"):
            svc.set_enabled(new_state)
        # Persist toggle state
        cfg = self._settings.get("services") or {}
        toggles = cfg.get("toggles", {})
        toggles[name] = new_state
        cfg["toggles"] = toggles
        self._settings.write("services", cfg)
        ws_manager.broadcast_sync(
            {
                "event": "service_toggled",
                "name": name,
                "enabled": new_state,
                "timestamp": datetime.now().isoformat(),
            }
        )
        return new_state

    # ── Helpers ──────────────────────────────────────────────────────────[...]

    def _get_active_profiles(self) -> dict[str, tuple]:
        """Active profiles as {name: (BetSlipConfig, units, count, target_payout)}.

        Ordering: explicit ``order`` ascending first, unordered profiles keep their
        settings-dict (insertion) order after them. A profile is active when
        ``auto_generate`` is set or it has a legacy truthy ``run_daily_count``;
        auto_generate-only profiles run once per day (count 1).
        """
        profiles_raw = self._settings.get("profiles") or {}
        active = {name: cfg for name, cfg in profiles_raw.items() if _profile_is_active(cfg)}
        ordered = sorted(
            (n for n, c in active.items() if c.get("order") is not None),
            key=lambda n: _order_sort_key(active[n]["order"]),
        )
        unordered = [n for n, c in active.items() if c.get("order") is None]

        def _active_stake(cfg: dict) -> tuple:
            """(units, target_payout) honouring persisted stake_mode.

            stake_mode="payout" → payout is the active stake (units still
            passed through, generate_slips prefers payout when > 0).
            "units" (or legacy absent) → payout reported as None so the
            generator uses fixed units. Both values stay on disk; only the
            selection changes.
            """
            units = cfg.get("units", 1.0)
            payout = cfg.get("target_payout")
            if cfg.get("stake_mode") == "payout":
                return (units, payout)
            return (units, None)

        result = {}
        for name in ordered + unordered:
            cfg = active[name]
            units, payout = _active_stake(cfg)
            result[name] = (
                _yaml_to_config(cfg),
                units,
                cfg.get("run_daily_count") or (1 if cfg.get("auto_generate") else 0),
                payout,
            )
        return result
