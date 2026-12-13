from datetime import datetime, timedelta, timezone
from threading import Event, Thread
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

from bet_framework.BetAssistant import BetAssistant
from bet_framework.core.live_data import LiveMatchData
from bet_framework.core.Slip import CandidateLeg
from bet_framework.markets.enums import MarketKey, MarketType, Outcome


@pytest.fixture
def ba(tmp_path):
    def finished_provider(url, picks, *, timeout):
        return LiveMatchData(score="2:1", minute=None, live_odds={})

    assistant = BetAssistant(
        str(tmp_path / "validate.db"),
        tz=ZoneInfo("UTC"),
        live_data_provider=finished_provider,
    )
    yield assistant
    assistant.close()


# ── Tests for validate_slips ───────────────────────────────────────────────


def test_validate_slips_integration(ba) -> None:
    """Full integration test for the validation loop."""
    # 1. Setup DB with a pending slip
    legs = [
        CandidateLeg(
            match_name="A vs B",
            datetime=datetime.now(),
            market=MarketKey.HOME,
            market_type=MarketType.RESULT,
            odds=1.5,
            result_url="http://match1",
            consensus=80.0,
            sources=3,
        )
    ]
    ba.save_slip("test_profile", legs)

    progress = []
    report = ba.validate_slips(
        progress_callback=lambda checked, total, current: progress.append((checked, total, current)),
    )

    assert report.checked == 1
    assert len(report.settled) == 1
    assert report.settled[0].outcome == Outcome.WON
    assert progress[0] == (0, 1, "")
    assert progress[-1] == (1, 1, "A vs B")

    rows = ba.fetch_rows("SELECT status FROM legs")
    assert rows[0]["status"] == Outcome.WON


@pytest.mark.parametrize("endpoint_times_out", [False, True])
def test_validate_slips_returns_live_odds_from_provider(tmp_path, endpoint_times_out: bool) -> None:
    provider_calls = []

    def live_data_provider(url, picks, *, timeout):
        provider_calls.append((url, picks, timeout))
        if endpoint_times_out:
            raise TimeoutError("live-results request timed out")
        return LiveMatchData(
            score="1:0",
            minute="36'",
            live_odds={(MarketKey.BTTS_YES, MarketType.BTTS): 2.35},
        )

    ba = BetAssistant(
        str(tmp_path / "validate-live.db"),
        tz=ZoneInfo("UTC"),
        live_data_provider=live_data_provider,
    )
    leg = CandidateLeg(
        match_name="A vs B",
        datetime=datetime.now(),
        market=MarketKey.BTTS_YES,
        market_type=MarketType.BTTS,
        odds=1.5,
        result_url="https://scores.example/football/auxerre-toulouse/Uk44Jhpn/",
        consensus=80.0,
        sources=3,
    )
    try:
        ba.save_slip("test", [leg])
        report = ba.validate_slips()

        assert len(report.live) == (0 if endpoint_times_out else 1)
        if not endpoint_times_out:
            assert report.live[0].score == "1:0"
            assert report.live[0].minute == "36'"
            assert report.live[0].live_odds is None
        assert len(provider_calls) == 1
        url, picks, timeout = provider_calls[0]
        assert url == leg.result_url
        assert picks == [(MarketKey.BTTS_YES, MarketType.BTTS)]
        assert 0 < timeout <= 8
        assert report.errors == int(endpoint_times_out)
        rows = ba.fetch_rows("SELECT status, final_score, live_odds FROM legs")
        assert rows[0]["status"] == (Outcome.PENDING if endpoint_times_out else Outcome.LIVE)
        assert rows[0]["final_score"] == (None if endpoint_times_out else "1:0")
        assert rows[0]["live_odds"] == (None if endpoint_times_out else 2.35)
        if not endpoint_times_out:
            score_changed_at = (datetime.now(timezone.utc) - timedelta(minutes=4)).isoformat()
            ba.conn.execute(
                "UPDATE legs SET live_score_changed_at = ?",
                (score_changed_at,),
            )
            ba.conn.commit()
            next_report = ba.validate_slips()
            assert next_report.live[0].live_odds == 2.35
            assert len(provider_calls) == 2
    finally:
        ba.close()


@pytest.mark.parametrize(
    "market,market_type,score,expected",
    [
        (MarketKey.OVER_25, MarketType.OVER_UNDER_25, "2:1", Outcome.WON),
        (MarketKey.UNDER_25, MarketType.OVER_UNDER_25, "2:1", Outcome.LOST),
        (MarketKey.BTTS_YES, MarketType.BTTS, "1:1", Outcome.WON),
        (MarketKey.BTTS_NO, MarketType.BTTS, "1:1", Outcome.LOST),
    ],
)
def test_monotonic_live_markets_settle_only_after_score_cooldown(
    tmp_path,
    market: MarketKey,
    market_type: MarketType,
    score: str,
    expected: Outcome,
) -> None:
    def provider(_url, _picks, *, timeout):
        return LiveMatchData(score=score, minute="84'", live_odds={(market, market_type): 1.5})

    ba = BetAssistant(
        str(tmp_path / f"early-{market.value}.db"),
        tz=ZoneInfo("UTC"),
        live_data_provider=provider,
    )
    leg = CandidateLeg(
        match_name="A vs B",
        datetime=datetime.now(),
        market=market,
        market_type=market_type,
        odds=1.5,
        result_url=f"https://scores.example/{market.value}",
        consensus=80.0,
        sources=3,
    )
    try:
        slip_id = ba.save_slip("test", [leg])
        first_report = ba.validate_slips()
        assert len(first_report.live) == 1
        assert first_report.settled == []
        assert ba.get_slips()[0].legs[0].status == Outcome.LIVE

        score_changed_at = (datetime.now(timezone.utc) - timedelta(minutes=4)).isoformat()
        ba.conn.execute(
            "UPDATE legs SET live_score_changed_at = ? WHERE slip_id = ?",
            (score_changed_at, slip_id),
        )
        ba.conn.commit()

        second_report = ba.validate_slips()
        assert len(second_report.settled) == 1
        assert second_report.settled[0].outcome == expected
        assert second_report.live == []
        assert ba.get_slips()[0].legs[0].status == expected
    finally:
        ba.close()


def test_early_won_leg_keeps_multileg_slip_open_for_cashout(tmp_path) -> None:
    live_data = {
        "over": LiveMatchData(
            score="2:1",
            minute="84'",
            live_odds={(MarketKey.OVER_25, MarketType.OVER_UNDER_25): 1.3},
        ),
        "home": LiveMatchData(
            score="2:0",
            minute="84'",
            live_odds={(MarketKey.HOME, MarketType.RESULT): 1.4},
        ),
    }

    def provider(url, _picks, *, timeout):
        return live_data[url.rsplit("/", 1)[-1]]

    ba = BetAssistant(
        str(tmp_path / "multileg-early-won.db"),
        tz=ZoneInfo("UTC"),
        live_data_provider=provider,
    )
    legs = [
        CandidateLeg(
            match_name="Over match",
            datetime=datetime.now(),
            market=MarketKey.OVER_25,
            market_type=MarketType.OVER_UNDER_25,
            odds=1.5,
            result_url="https://scores.example/over",
            consensus=80.0,
            sources=3,
        ),
        CandidateLeg(
            match_name="Home match",
            datetime=datetime.now(),
            market=MarketKey.HOME,
            market_type=MarketType.RESULT,
            odds=1.6,
            result_url="https://scores.example/home",
            consensus=80.0,
            sources=3,
        ),
    ]
    try:
        slip_id = ba.save_slip("test", legs)
        ba.validate_slips()
        score_changed_at = (datetime.now(timezone.utc) - timedelta(minutes=4)).isoformat()
        ba.conn.execute(
            "UPDATE legs SET live_score_changed_at = ? WHERE slip_id = ?",
            (score_changed_at, slip_id),
        )
        ba.conn.commit()

        report = ba.validate_slips()
        slip = ba.get_slips()[0]

        assert [item.outcome for item in report.settled] == [Outcome.WON]
        assert [item.market for item in report.settled] == [MarketKey.OVER_25]
        assert [item.market for item in report.live] == [MarketKey.HOME]
        assert slip.slip_status == Outcome.LIVE
        assert {leg.market: leg.status for leg in slip.legs} == {
            MarketKey.OVER_25: Outcome.WON,
            MarketKey.HOME: Outcome.LIVE,
        }
        assert ba.cash_out_slip(slip_id)["cashout_return"] == pytest.approx(2.4 / 1.4)
    finally:
        ba.close()


def test_missing_live_odds_clears_previous_price_and_disables_cashout(tmp_path) -> None:
    def provider(_url, _picks, *, timeout):
        return LiveMatchData(score="1:0", minute="36'", live_odds={})

    ba = BetAssistant(
        str(tmp_path / "validate-live-missing-odds.db"),
        tz=ZoneInfo("UTC"),
        live_data_provider=provider,
    )
    leg = CandidateLeg(
        match_name="A vs B",
        datetime=datetime.now(),
        market=MarketKey.HOME,
        market_type=MarketType.RESULT,
        odds=1.83,
        result_url="https://scores.example/football/auxerre-toulouse/Uk44Jhpn/",
        consensus=80.0,
        sources=3,
    )
    try:
        slip_id = ba.save_slip("test", [leg])
        leg_id = ba.fetch_rows("SELECT leg_id FROM legs WHERE slip_id = ?", (slip_id,))[0]["leg_id"]
        ba.update_leg(leg_id, Outcome.LIVE)
        ba.update_live_odds(leg_id, 2.4)

        report = ba.validate_slips()

        assert report.live[0].live_odds is None
        row = ba.fetch_rows("SELECT live_odds FROM legs WHERE leg_id = ?", (leg_id,))[0]
        assert row["live_odds"] is None
        with pytest.raises(ValueError, match="Cash-out value is unavailable"):
            ba.cash_out_slip(slip_id)
    finally:
        ba.close()


def test_validate_slips_treats_provider_result_without_minute_as_final(tmp_path) -> None:
    provider_calls = []

    def provider(url, picks, *, timeout):
        provider_calls.append(url)
        return LiveMatchData(score="2:0", minute=None, live_odds={})

    ba = BetAssistant(
        str(tmp_path / "validate-finished.db"),
        tz=ZoneInfo("UTC"),
        live_data_provider=provider,
    )
    leg = CandidateLeg(
        match_name="A vs B",
        datetime=datetime.now(),
        market=MarketKey.HOME,
        market_type=MarketType.RESULT,
        odds=1.5,
        result_url="https://scores.example/finished-match",
        consensus=80.0,
        sources=3,
    )
    try:
        ba.save_slip("test", [leg])
        report = ba.validate_slips()

        assert provider_calls == [leg.result_url]
        assert len(report.settled) == 1
        assert report.settled[0].outcome == Outcome.WON
        assert report.settled[0].score == "2:0"
    finally:
        ba.close()


def test_validate_slips_keeps_unavailable_provider_result_pending(ba) -> None:
    ba._live_data_provider = lambda url, picks, *, timeout: None
    leg = CandidateLeg(
        match_name="A vs B",
        datetime=datetime.now(),
        market=MarketKey.HOME,
        market_type=MarketType.RESULT,
        odds=1.5,
        result_url="https://scores.example/upcoming-match",
        consensus=80.0,
        sources=3,
    )
    ba.save_slip("test", [leg])

    report = ba.validate_slips()

    assert report.errors == 0
    assert report.live == []
    assert report.settled == []
    assert ba.fetch_rows("SELECT status FROM legs")[0]["status"] == Outcome.PENDING


def test_validate_slips_reports_missing_provider(tmp_path) -> None:
    ba = BetAssistant(str(tmp_path / "validate-no-provider.db"), tz=ZoneInfo("UTC"))
    leg = CandidateLeg(
        match_name="A vs B",
        datetime=datetime.now(),
        market=MarketKey.HOME,
        market_type=MarketType.RESULT,
        odds=1.5,
        result_url="https://scores.example/match",
        consensus=80.0,
        sources=3,
    )
    try:
        ba.save_slip("test", [leg])

        report = ba.validate_slips()

        assert report.checked == 1
        assert report.errors == 1
        assert ba.fetch_rows("SELECT status FROM legs")[0]["status"] == Outcome.PENDING
    finally:
        ba.close()


def test_validate_slips_skips_processed(ba) -> None:
    """Verify validate_slips only touches Pending/Live legs."""
    legs = [
        CandidateLeg(
            match_name="A vs B",
            datetime=datetime.now(),
            market=MarketKey.HOME,
            market_type=MarketType.RESULT,
            odds=1.5,
            result_url="http://match1",
            consensus=80.0,
            sources=3,
        )
    ]
    # We have to manually insert to force status 'Won' for testing purposes or use update_leg
    ba.save_slip("test", legs)
    rows = ba.fetch_rows("SELECT leg_id FROM legs")
    ba.update_leg(rows[0]["leg_id"], Outcome.WON)

    report = ba.validate_slips()
    assert report.checked == 0
    assert report.cancelled is False


def test_validate_slips_checks_unique_urls_and_remaining_legs_in_lost_slips(ba) -> None:
    """Check each match URL once and continue settling pending legs after a slip loses."""
    provider_calls = []

    def provider(url, picks, *, timeout):
        provider_calls.append(url)
        return LiveMatchData(score="2:1", minute=None, live_odds={})

    ba._live_data_provider = provider
    active_leg = CandidateLeg(
        match_name="A vs B",
        datetime=datetime.now(),
        market=MarketKey.HOME,
        market_type=MarketType.RESULT,
        odds=1.5,
        result_url="http://active-match",
        consensus=80.0,
        sources=3,
    )
    ba.save_slip("active-one", [active_leg])
    ba.save_slip("active-two", [active_leg])
    settled_pending_leg = CandidateLeg(
        match_name="C vs D",
        datetime=datetime.now(),
        market=MarketKey.HOME,
        market_type=MarketType.RESULT,
        odds=1.5,
        result_url="http://remaining-match",
        consensus=80.0,
        sources=3,
    )
    settled_lost_leg = CandidateLeg(
        match_name="E vs F",
        datetime=datetime.now(),
        market=MarketKey.HOME,
        market_type=MarketType.RESULT,
        odds=1.5,
        result_url="http://finished-match",
        consensus=80.0,
        sources=3,
    )
    ba.save_slip("already-lost", [settled_pending_leg, settled_lost_leg])
    ba.update_leg(
        ba.fetch_rows("SELECT leg_id FROM legs WHERE match_name = 'E vs F'")[0]["leg_id"],
        Outcome.LOST,
    )

    progress = []
    report = ba.validate_slips(
        progress_callback=lambda checked, total, current: progress.append((checked, total, current)),
    )

    assert report.checked == 2
    assert len(report.settled) == 3
    assert set(provider_calls) == {
        "http://active-match",
        "http://remaining-match",
    }
    assert progress[-1][:2] == (2, 2)

    rows = ba.fetch_rows("SELECT match_name, status FROM legs ORDER BY match_name")
    statuses = {row["match_name"]: row["status"] for row in rows}
    assert statuses["A vs B"] == Outcome.WON
    assert statuses["C vs D"] == Outcome.WON
    assert statuses["E vs F"] == Outcome.LOST


def test_validate_slips_reports_progress_and_honors_cancel(ba) -> None:
    legs = [
        CandidateLeg(
            match_name="A vs B",
            datetime=datetime.now(),
            market=MarketKey.HOME,
            market_type=MarketType.RESULT,
            odds=1.5,
            result_url="http://match1",
            consensus=80.0,
            sources=3,
        )
    ]
    ba.save_slip("test", legs)
    progress = []
    cancel_event = Event()
    cancel_event.set()

    with patch.object(ba, "_live_data_provider") as mock_provider:
        report = ba.validate_slips(
            progress_callback=lambda checked, total, current: progress.append((checked, total, current)),
            cancel_event=cancel_event,
        )
        mock_provider.assert_not_called()

    assert report.cancelled is True
    assert progress[0] == (0, 1, "")
    assert ba.fetch_rows("SELECT status FROM legs")[0]["status"] == Outcome.PENDING


def test_validate_slips_returns_promptly_when_cancelled_during_provider_call(ba) -> None:
    leg = CandidateLeg(
        match_name="A vs B",
        datetime=datetime.now(),
        market=MarketKey.HOME,
        market_type=MarketType.RESULT,
        odds=1.5,
        result_url="http://match1",
        consensus=80.0,
        sources=3,
    )
    ba.save_slip("test", [leg])
    provider_started = Event()
    release_provider = Event()
    provider_finished = Event()
    cancel_event = Event()
    reports = []

    def slow_provider(url, picks, *, timeout):
        provider_started.set()
        try:
            release_provider.wait(timeout=3)
            return LiveMatchData(score="2:1", minute=None, live_odds={})
        finally:
            provider_finished.set()

    ba._live_data_provider = slow_provider
    worker = Thread(
        target=lambda: reports.append(ba.validate_slips(cancel_event=cancel_event)),
    )
    worker.start()
    assert provider_started.wait(timeout=2)
    cancel_event.set()
    worker.join(timeout=1)
    release_provider.set()
    worker.join(timeout=2)
    assert provider_finished.wait(timeout=2)

    assert not worker.is_alive()
    assert reports[0].cancelled is True
    assert reports[0].settled == []
