"""BetExplorer finder tests with mocked match pages and odds endpoints."""

import datetime as dtmod
import importlib
import json
from urllib.parse import urlparse

import pytest
from bs4 import BeautifulSoup

from bet_crawler.finders.BetExplorerFinder import BETEXPLORER_NAME, BetExplorerFinder
from bet_framework.markets.enums import MarketKey, MarketType

from .finder_test_helpers import (
    load_fixture,
    make_finder,
    patch_fetch,
    relax_date_window,
)

be = importlib.import_module("bet_crawler.finders.BetExplorerFinder")

# (fixture-date rot): league.html carries a FIXED anchor date
# (2026-09-25, generator ANCHOR_TOMORROW). Freeze the discovery clock to
# 2026-09-24 so the anchor sits at today+1 — deterministically in-window on
# any runner, any day.
_FROZEN_NOW = dtmod.datetime(2026, 9, 24, 12, 0, 0, tzinfo=dtmod.timezone.utc)


class _FrozenDatetime(dtmod.datetime):
    @classmethod
    def now(cls, tz=None):
        if tz is not None:
            return _FROZEN_NOW.astimezone(tz)
        return _FROZEN_NOW.replace(tzinfo=None)


@pytest.fixture(autouse=True)
def _freeze_discovery_clock(monkeypatch) -> None:
    monkeypatch.setattr(be, "datetime", _FrozenDatetime)


def _finder(**kw):
    finder, collector = make_finder(BetExplorerFinder, **kw)
    return relax_date_window(finder), collector


class _FakeResponse:
    def __init__(self, body: bytes) -> None:
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def read(self) -> bytes:
        return self.body


def test_fetch_live_match_data_returns_score_and_selected_odds(monkeypatch) -> None:
    event_id = "Uk44Jhpn"
    payload = {
        "events": {
            event_id: {
                "live_bet": "y",
                "score": "1:0",
                "minute": 36,
                "live_odds_1x2": {"average": {"1": {"value": "2.25"}, "x": {"value": "3.10"}, "2": {"value": "3.60"}}},
                "live_odds_btts": {"average": {"yes": {"value": "2.34"}, "no": {"value": "1.50"}}},
                "live_odds_dc": {"average": {"1x": {"value": "1.40"}, "12": {"value": "1.35"}, "x2": {"value": "1.65"}}},
                "live_odds_ou": {"2.5": {"average": {"over": {"value": "1.85"}, "under": {"value": "1.95"}}}},
            }
        }
    }

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def read(self) -> bytes:
            return json.dumps(payload).encode("utf-8")

    requests = []

    def fake_urlopen(request, timeout):
        requests.append((request, timeout))
        return FakeResponse()

    monkeypatch.setattr(be, "urlopen", fake_urlopen)
    url = f"https://www.betexplorer.com/football/france/ligue-1/auxerre-toulouse/{event_id}/"
    picks = [
        (MarketKey.HOME, MarketType.RESULT),
        (MarketKey.AWAY, MarketType.RESULT),
        (MarketKey.BTTS_YES, MarketType.BTTS),
        (MarketKey.DC_X2, MarketType.DOUBLE_CHANCE),
        (MarketKey.OVER_25, MarketType.OVER_UNDER_25),
        (MarketKey.UNDER_25, MarketType.OVER_UNDER_25),
    ]

    result = be.fetch_live_match_data(url, picks, timeout=1.5)

    assert result is not None
    assert result.score == "1:0"
    assert result.minute == "36'"
    assert result.live_odds == {
        (MarketKey.HOME, MarketType.RESULT): 2.25,
        (MarketKey.AWAY, MarketType.RESULT): 3.6,
        (MarketKey.BTTS_YES, MarketType.BTTS): 2.34,
        (MarketKey.DC_X2, MarketType.DOUBLE_CHANCE): 1.65,
        (MarketKey.OVER_25, MarketType.OVER_UNDER_25): 1.85,
        (MarketKey.UNDER_25, MarketType.OVER_UNDER_25): 1.95,
    }
    request, timeout = requests[0]
    assert request.full_url == ("https://www.betexplorer.com/gres/ajax/live-results.php?GETeventId=Uk44Jhpn")
    assert timeout == 1.5


def test_fetch_live_match_data_returns_none_for_unsupported_urls() -> None:
    assert be.fetch_live_match_data("https://example.com/match/Uk44Jhpn/", [], timeout=1) is None


def test_fetch_live_match_data_returns_final_score_without_minute(monkeypatch) -> None:
    event_id = "Uk44Jhpn"
    payload = {"events": {event_id: {"finished": 1, "live_bet": "n", "score": "2:1", "minute": ""}}}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def read(self) -> bytes:
            return json.dumps(payload).encode("utf-8")

    monkeypatch.setattr(be, "urlopen", lambda request, timeout: FakeResponse())
    url = f"https://www.betexplorer.com/football/france/ligue-1/auxerre-toulouse/{event_id}/"

    result = be.fetch_live_match_data(url, [], timeout=1)

    assert result is not None
    assert result.score == "2:1"
    assert result.minute is None
    assert result.live_odds == {}


def test_fetch_live_match_data_falls_back_to_confirmed_ended_match_page(monkeypatch) -> None:
    event_id = "nBhkIVye"
    ended_page = f"""
        <script type="application/ld+json">
            {{"@type":"SportsEvent","url":"https://www.betexplorer.com/football/spain/laliga/malaga-barcelona/{event_id}/","eventStatus":"https://schema.org/EventEnded"}}
        </script>
        <span id="js-score">0:6</span>
    """
    requests = []

    def fake_urlopen(request, timeout):
        requests.append(request.full_url)
        if "live-results.php" in request.full_url:
            return _FakeResponse(b'{"events":[]}')
        return _FakeResponse(ended_page.encode())

    monkeypatch.setattr(be, "urlopen", fake_urlopen)
    url = f"https://www.betexplorer.com/football/spain/laliga/malaga-barcelona/{event_id}/"

    result = be.fetch_live_match_data(url, [], timeout=1)

    assert result is not None
    assert result.score == "0:6"
    assert result.minute is None
    assert len(requests) == 2


def test_fetch_live_match_data_does_not_settle_unfinished_page() -> None:
    event_id = "nBhkIVye"
    html = f"""
        <script type="application/ld+json">
            {{"@type":"SportsEvent","url":"https://www.betexplorer.com/football/spain/laliga/malaga-barcelona/{event_id}/","eventStatus":"https://schema.org/EventScheduled"}}
        </script>
        <span id="js-score">0:0</span>
    """

    assert be._finished_score_from_page(html, event_id) is None


def test_fetch_live_match_data_does_not_treat_unfinished_score_as_final(monkeypatch) -> None:
    event_id = "Uk44Jhpn"
    payload = {"events": {event_id: {"finished": 0, "live_bet": "n", "score": "0:0", "minute": ""}}}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def read(self) -> bytes:
            return json.dumps(payload).encode("utf-8")

    monkeypatch.setattr(be, "urlopen", lambda request, timeout: FakeResponse())
    url = f"https://www.betexplorer.com/football/france/ligue-1/auxerre-toulouse/{event_id}/"

    assert be.fetch_live_match_data(url, [], timeout=1) is None


def test_fetch_live_match_data_never_returns_a_finished_minute_for_live_events(monkeypatch) -> None:
    event_id = "Uk44Jhpn"
    payload = {"events": {event_id: {"finished": 0, "live_bet": "y", "score": "0:0"}}}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def read(self) -> bytes:
            return json.dumps(payload).encode("utf-8")

    monkeypatch.setattr(be, "urlopen", lambda request, timeout: FakeResponse())
    url = f"https://www.betexplorer.com/football/france/ligue-1/auxerre-toulouse/{event_id}/"

    result = be.fetch_live_match_data(url, [], timeout=1)

    assert result is not None
    assert result.minute == "LIVE"


@pytest.mark.parametrize("raw_minute", [0, "0"])
def test_fetch_live_match_data_maps_zero_minute_to_half_time(monkeypatch, raw_minute) -> None:
    event_id = "Uk44Jhpn"
    payload = {"events": {event_id: {"finished": 0, "live_bet": "y", "score": "0:1", "minute": raw_minute}}}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def read(self) -> bytes:
            return json.dumps(payload).encode("utf-8")

    monkeypatch.setattr(be, "urlopen", lambda request, timeout: FakeResponse())
    url = f"https://www.betexplorer.com/football/italy/serie-a/como-bologna/{event_id}/"

    result = be.fetch_live_match_data(url, [], timeout=1)

    assert result is not None
    assert result.minute == "HT"


class TestDiscovery:
    def test_json_ld_discovery_filters_and_dedupes(self, monkeypatch) -> None:
        url = be.TOP_LEAGUES[0]
        patch_fetch(monkeypatch, be, {url: load_fixture("betexplorer", "league.html")})
        monkeypatch.setattr(be, "TOP_LEAGUES", [url])
        finder, _ = _finder(top_leagues_only=True, num_days_ahead=2)
        urls = finder.get_matches_urls()
        # in-window scheduled kept; out-window + postponed (dict status) excluded
        assert urls == ["https://www.betexplorer.com/match/in-window-1/"]

    def test_fetch_error_continues_to_next_league(self, monkeypatch) -> None:
        def boom(url, **kw):
            raise RuntimeError("network down")

        monkeypatch.setattr(be, "TOP_LEAGUES", ["https://x/1/", "https://x/2/"])
        patch_fetch(monkeypatch, be, boom)
        finder, _ = _finder(top_leagues_only=True)
        assert finder.get_matches_urls() == []


class TestGetMatches:
    def test_empty_urls_short_circuit(self) -> None:
        finder, collector = _finder()
        finder.get_matches([])
        assert len(collector) == 0

    def test_single_concurrency_direct_batch(self, monkeypatch) -> None:
        seen = []

        def fake_batch(self, urls) -> None:
            seen.append(list(urls))

        monkeypatch.setattr(BetExplorerFinder, "_process_url_batch", fake_batch)
        finder, _ = _finder(max_concurrency=1)
        finder.get_matches(["u1", "u2"])
        assert seen == [["u1", "u2"]]

    def test_chunking_balances_uneven_url_count(self, monkeypatch) -> None:
        captured = {}

        def fake_batch(self, urls) -> None:
            captured.setdefault("batches", []).append(list(urls))

        monkeypatch.setattr(BetExplorerFinder, "_process_url_batch", fake_batch)
        finder, _ = _finder(max_concurrency=10)
        urls = [f"u{i:02d}" for i in range(39)]

        finder.get_matches(urls)

        assert sorted(len(batch) for batch in captured["batches"]) == [
            3,
            4,
            4,
            4,
            4,
            4,
            4,
            4,
            4,
            4,
        ]
        assert sorted(sum(captured["batches"], [])) == urls


class TestProcessUrlBatch:
    match_url = "https://www.betexplorer.com/match/in-window-1/"

    def _patch_market_endpoints(self, monkeypatch, *, failures=(), fragments=None):
        market_files = {
            "1x2": "match_1x2.html",
            "bts": "match_btts.html",
            "dc": "match_dc.html",
            "ou": "match_ou.html",
        }
        market_html = {market: load_fixture("betexplorer", filename) for market, filename in market_files.items()}
        if fragments:
            market_html.update(fragments)
        requests = []

        def fake_urlopen(request, timeout):
            market = urlparse(request.full_url).path.split("/")[4]
            requests.append((request, timeout))
            if market in failures:
                raise TimeoutError(f"{market} endpoint timed out")
            return _FakeResponse(json.dumps({"odds": market_html[market]}).encode("utf-8"))

        monkeypatch.setattr(be, "urlopen", fake_urlopen)
        return requests

    def test_full_odds_flow_adds_match(self, monkeypatch) -> None:
        patch_fetch(
            monkeypatch,
            be,
            {self.match_url: load_fixture("betexplorer", "match_base.html")},
        )
        requests = self._patch_market_endpoints(monkeypatch)
        finder, collector = _finder(contributes_odds=True)
        finder._process_url_batch([self.match_url])
        assert len(collector) == 1
        assert len(requests) == 4
        assert {request.full_url for request, _ in requests} == {
            f"https://www.betexplorer.com/match-odds/event1/0/{market}/bestOdds/?lang=en"
            for market in ("1x2", "bts", "dc", "ou")
        }
        assert all(timeout == be._ODDS_REQUEST_TIMEOUT_SECONDS for _, timeout in requests)
        assert all(request.get_header("Referer") == self.match_url for request, _ in requests)
        m = collector.first
        assert m.home_team == "Arsenal"
        assert m.away_team == "Chelsea"
        assert m.datetime == dtmod.datetime(2035, 6, 15)
        assert m.result_url == self.match_url
        odds = m.odds
        assert odds.home == 2.10
        assert odds.draw == 3.40
        assert odds.away == 3.75
        assert odds.btts_yes == 1.57
        assert odds.btts_no == 2.34
        assert odds.dc_1x == 1.67
        assert odds.dc_12 == 1.30
        assert odds.dc_x2 == 1.36
        assert odds.over_05 == 1.10
        assert odds.under_05 == 8.00
        assert odds.over_25 == 1.70
        assert odds.under_25 == 2.10
        assert odds.over_45 == 6.50
        assert (odds.dc_1x, odds.dc_12, odds.dc_x2) != (odds.home, odds.draw, odds.away)
        assert (odds.btts_yes, odds.btts_no) != (odds.home, odds.draw)

    def test_market_failure_keeps_successful_odds(self, monkeypatch) -> None:
        patch_fetch(
            monkeypatch,
            be,
            {self.match_url: load_fixture("betexplorer", "match_base.html")},
        )
        self._patch_market_endpoints(monkeypatch, failures={"bts"})
        finder, collector = _finder(contributes_odds=True)
        finder._process_url_batch([self.match_url])
        assert len(collector) == 1
        odds = collector.first.odds
        assert odds.home == 2.10
        assert odds.btts_yes is None
        assert odds.dc_1x == 1.67
        assert odds.over_25 == 1.70

    def test_match_page_failure_does_not_stop_batch(self, monkeypatch) -> None:
        failed_url = "https://www.betexplorer.com/match/unavailable/"
        base_html = load_fixture("betexplorer", "match_base.html")

        def fake_fetch(url):
            if url == failed_url:
                raise TimeoutError("match page timed out")
            return base_html

        patch_fetch(monkeypatch, be, fake_fetch)
        requests = self._patch_market_endpoints(monkeypatch)
        finder, collector = _finder(contributes_odds=True)
        finder._process_url_batch([failed_url, self.match_url])
        assert len(collector) == 1
        assert collector.first.result_url == self.match_url
        assert len(requests) == 4

    def test_missing_match_metadata_skips_url(self, monkeypatch) -> None:
        patch_fetch(
            monkeypatch,
            be,
            {self.match_url: "<html><body><p>nothing</p></body></html>"},
        )
        requests = self._patch_market_endpoints(monkeypatch)
        finder, collector = _finder()
        finder._process_url_batch([self.match_url])
        assert len(collector) == 0
        assert requests == []

    def test_incomplete_over_under_market_is_not_mapped(self, monkeypatch) -> None:
        ou = BeautifulSoup(load_fixture("betexplorer", "match_ou.html"), "html.parser")
        ou.select_one('[data-all-handicap="4.50"]').decompose()
        patch_fetch(
            monkeypatch,
            be,
            {self.match_url: load_fixture("betexplorer", "match_base.html")},
        )
        self._patch_market_endpoints(monkeypatch, fragments={"ou": str(ou)})
        finder, collector = _finder(contributes_odds=True)
        finder._process_url_batch([self.match_url])
        assert len(collector) == 1
        assert collector.first.odds.over_05 is None
        assert collector.first.odds.over_45 is None

    def test_average_ou_handicaps_multi_row(self, monkeypatch) -> None:
        finder, _ = _finder()
        ou = BeautifulSoup(load_fixture("betexplorer", "match_ou.html"), "html.parser")
        values = finder._average_ou_handicaps(ou)
        assert values == (1.1, 8.0, 1.35, 3.1, 1.7, 2.1, 3.2, 1.34, 6.5, 1.09)

    def test_average_ou_single_row_unchanged(self) -> None:
        """Single bookmaker row per half-line returns values unchanged."""
        ou_single = BeautifulSoup(
            """<html><body><div data-all-handicap="0.50">
<div class="oddsComparisonAll__average_text" data-odd="1.10">o</div>
<div class="oddsComparisonAll__average_text" data-odd="8.00">u</div>
</div><div data-all-handicap="1.50">
<div class="oddsComparisonAll__average_text" data-odd="1.35">o</div>
<div class="oddsComparisonAll__average_text" data-odd="3.10">u</div>
</div><div data-all-handicap="2.50">
<div class="oddsComparisonAll__average_text" data-odd="1.70">o</div>
<div class="oddsComparisonAll__average_text" data-odd="2.10">u</div>
</div><div data-all-handicap="3.50">
<div class="oddsComparisonAll__average_text" data-odd="3.20">o</div>
<div class="oddsComparisonAll__average_text" data-odd="1.34">u</div>
</div><div data-all-handicap="4.50">
<div class="oddsComparisonAll__average_text" data-odd="6.50">o</div>
<div class="oddsComparisonAll__average_text" data-odd="1.09">u</div>
            </div></body></html>""",
            "html.parser",
        )
        finder, _ = _finder()
        assert finder._average_ou_handicaps(ou_single) == (
            1.1,
            8.0,
            1.35,
            3.1,
            1.7,
            2.1,
            3.2,
            1.34,
            6.5,
            1.09,
        )


class TestSourceName:
    def test_name_constant(self) -> None:
        assert BETEXPLORER_NAME == "betexplorer"
