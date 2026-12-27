"""Tests for WinDrawWinFinder_per_match (scrape-kit v0.4.0)."""

import json
from datetime import datetime

from bet_crawler.finders.WinDrawWinFinder_per_match import (
    WINDRAWWIN_NAME,
    WinDrawWinFinder_per_match,
)

from .finder_test_helpers import (
    make_finder,
    fake_browser,
    relax_date_window,
)

vb = __import__("bet_crawler.finders.WinDrawWinFinder_per_match", fromlist=["*"])


def _finder(**kw):
    finder, collector = make_finder(WinDrawWinFinder_per_match, **kw)
    return relax_date_window(finder), collector


_PREDICTIONS_HTML = """<html><body>
<div class="widetable">
  <tr><td>European Leagues</td></tr>
  <tr><td><a href="/tips/england-premier-league/">England</a></td></tr>
</div>
</body></html>"""

_LEAGUE_HTML = """<html><body>
<div class="wtfixt"><a href="/match/123/">Match link</a></div>
</body></html>"""

_MATCH_PAGE_HTML = """<html><body>
<h1 class="h1sm">Home Team v Away Team</h1>
<script type="application/ld+json">
{"@type":"SportsEvent","startDate":"2035-12-23T14:30:00+00:00"}
</script>
<div class="featurescore">2-1</div>
<div class="compareoddswrapper">
  <div class="feature2">MATCH WINNER</div>
  <a class="btnstsm">1.50</a>
  <a class="btnstsm">3.20</a>
  <a class="btnstsm">4.10</a>
</div>
</body></html>"""


class TestWinDrawWinFinder_per_match:
    def test_get_matches_urls(self, monkeypatch) -> None:
        session_mgr = fake_browser(
            monkeypatch,
            vb,
            {
                "https://www.windrawwin.com/predictions/": _PREDICTIONS_HTML,
                "https://www.windrawwin.com/tips/england-premier-league/": _LEAGUE_HTML,
            },
        )
        finder, _ = _finder()
        urls = finder.get_matches_urls()
        assert len(urls) == 1
        assert "/match/123/" in urls[0]
        assert session_mgr.fetched

    def test_get_matches_uses_browser(self, monkeypatch) -> None:
        session_mgr = fake_browser(monkeypatch, vb, {"https://www.windrawwin.com/match/123/": _MATCH_PAGE_HTML})
        finder, _ = _finder()
        finder.get_matches(["https://www.windrawwin.com/match/123/"])
        assert session_mgr.fetched

    def test_parse_page_extracts_match(self) -> None:
        finder, collector = _finder(contributes_odds=True)
        url = "https://www.windrawwin.com/match/123/"
        finder._parse_page(url, _MATCH_PAGE_HTML)
        assert len(collector) == 1
        m = collector.first
        assert m.home_team == "Home Team"
        assert m.away_team == "Away Team"
        assert m.datetime == datetime(2035, 12, 23, 0, 0, 0)
        assert m.predictions[0].source == WINDRAWWIN_NAME
        assert m.predictions[0].home == 2.0
        assert m.predictions[0].away == 1.0
        assert m.odds is not None
        assert m.odds.home == 1.5
        assert m.odds.draw == 3.2
        assert m.odds.away == 4.1

    def test_parse_page_voting_closed(self) -> None:
        finder, collector = _finder()
        url = "https://www.windrawwin.com/match/123/"
        finder._parse_page(url, "Voting Is Now Closed")
        assert len(collector) == 0
