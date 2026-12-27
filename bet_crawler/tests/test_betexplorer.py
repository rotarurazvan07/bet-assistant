"""Tests for BetExplorerFinder (scrape-kit v0.4.0)."""

import json
from datetime import datetime, timezone

from bet_crawler.finders.BetExplorerFinder import (
    BETEXPLORER_NAME,
    BetExplorerFinder,
    fetch_live_match_data,
)

from .finder_test_helpers import (
    make_finder,
    patch_fetch,
    relax_date_window,
)

vb = __import__("bet_crawler.finders.BetExplorerFinder", fromlist=["*"])


def _finder(**kw):
    finder, collector = make_finder(BetExplorerFinder, **kw)
    return relax_date_window(finder), collector


_LEAGUE_HTML = """<html><body>
<script type="application/ld+json">
[{"@type":"SportsEvent","url":"https://www.betexplorer.com/football/england/premier-league/abc123/","startDate":"2035-12-23T14:30:00+00:00","eventStatus":"Scheduled"}]
</script>
</body></html>"""

_MATCH_PAGE_HTML = """<html><body>
<div class="list-details__item__title">Home Team</div>
<div class="list-details__item__title">Away Team</div>
<div id="eventID" data-event-id="abc123"></div>
<script type="application/ld+json">
[{"@type":"SportsEvent","startDate":"2035-12-23T14:30:00+00:00"}]
</script>
</body></html>"""

_ODDS_1X2_HTML = """<html><body>
<div class="oddsComparisonAll__average_text" data-odd="1.50"></div>
<div class="oddsComparisonAll__average_text" data-odd="3.20"></div>
<div class="oddsComparisonAll__average_text" data-odd="4.10"></div>
</body></html>"""

_ODDS_BTTS_HTML = """<html><body>
<div class="oddsComparisonAll__average_text" data-odd="1.80"></div>
<div class="oddsComparisonAll__average_text" data-odd="2.00"></div>
</body></html>"""

_ODDS_DC_HTML = """<html><body>
<div class="oddsComparisonAll__average_text" data-odd="1.20"></div>
<div class="oddsComparisonAll__average_text" data-odd="1.05"></div>
<div class="oddsComparisonAll__average_text" data-odd="3.40"></div>
</body></html>"""

_ODDS_OU_HTML = """<html><body>
<div data-all-handicap="2.50">
  <div class="oddsComparisonAll__average_text" data-odd="1.90"></div>
  <div class="oddsComparisonAll__average_text" data-odd="1.90"></div>
</div>
</body></html>"""


class FakeRawResponse:
    def __init__(self, body: bytes):
        self.body = body


def _odds_raw(url: str, *, headers=None, timeout=5.0, **kwargs):
    if "1x2" in url:
        return FakeRawResponse(_ODDS_1X2_HTML.encode())
    if "bts" in url:
        return FakeRawResponse(_ODDS_BTTS_HTML.encode())
    if "dc" in url:
        return FakeRawResponse(_ODDS_DC_HTML.encode())
    if "ou" in url:
        return FakeRawResponse(_ODDS_OU_HTML.encode())
    raise KeyError(f"unexpected odds url: {url}")


class TestBetExplorerFinder:
    def test_get_matches_urls_top_leagues(self, monkeypatch) -> None:
        def fake_fetch(url, **kwargs):
            return _LEAGUE_HTML

        monkeypatch.setattr(vb, "fetch", fake_fetch)
        finder, _ = _finder(top_leagues_only=True, num_days_ahead=3650)
        urls = finder.get_matches_urls()
        assert len(urls) == 1
        assert "abc123" in urls[0]

    def test_get_matches_urls_skips_non_scheduled(self, monkeypatch) -> None:
        html = _LEAGUE_HTML.replace('"eventStatus":"Scheduled"', '"eventStatus":"InPlay"')

        def fake_fetch(url, **kwargs):
            return html

        monkeypatch.setattr(vb, "fetch", fake_fetch)
        finder, _ = _finder(top_leagues_only=True)
        urls = finder.get_matches_urls()
        assert urls == []

    def test_extract_match_metadata(self) -> None:
        finder, _ = _finder()
        sel = vb.parse(_MATCH_PAGE_HTML, url="https://www.betexplorer.com/x")
        home, away, dt, event_id = finder._extract_match_metadata(sel)
        assert home == "Home Team"
        assert away == "Away Team"
        assert event_id == "abc123"

    def test_fetch_live_match_data_finished(self, monkeypatch) -> None:
        def fake_fetch_raw(url, *, headers=None, timeout=5.0, **kwargs):
            return FakeRawResponse(b'{"events":{"abc123":{"score":"2:1","finished":1,"live_bet":"n"}}}')

        monkeypatch.setattr(vb, "fetch_raw", fake_fetch_raw)
        result = fetch_live_match_data(
            "https://www.betexplorer.com/football/england/premier-league/abc123/",
            [],
            timeout=5,
        )
        assert result is not None
        assert result.score == "2:1"
        assert result.minute is None

    def test_fetch_live_match_data_not_live_no_score(self, monkeypatch) -> None:
        def fake_fetch_raw(url, *, headers=None, timeout=5.0, **kwargs):
            return FakeRawResponse(b'{"events":{"abc123":{"score":null,"finished":0,"live_bet":"n"}}}')

        monkeypatch.setattr(vb, "fetch_raw", fake_fetch_raw)
        result = fetch_live_match_data(
            "https://www.betexplorer.com/football/england/premier-league/abc123/",
            [],
            timeout=5,
        )
        assert result is None
