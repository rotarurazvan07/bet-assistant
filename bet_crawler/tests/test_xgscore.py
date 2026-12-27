"""Tests for xGScoreFinder (scrape-kit v0.4.0)."""

from datetime import datetime

from bet_crawler.finders.xGScoreFinder import (
    XGSCORE_NAME,
    XGSCORE_URL,
    xGScoreFinder,
)

from .finder_test_helpers import (
    make_finder,
    fake_browser,
    relax_date_window,
)

vb = __import__("bet_crawler.finders.xGScoreFinder", fromlist=["*"])


def _finder(**kw):
    finder, collector = make_finder(xGScoreFinder, **kw)
    return relax_date_window(finder), collector


_LISTING_HTML = """<html><body>
<div class="xgs-category-forecast-fixture">
  <a class="xgs-category-forecast-fixture_teams" href="/match/123/">Match</a>
</div>
<div class="xgs-category-forecast-fixture">
  <a class="xgs-category-forecast-fixture_teams" href="/match/456/">Match 2</a>
</div>
</body></html>"""

_MATCH_PAGE_HTML = """<html><body>
<strong class="xgs-game-header_team-name">Home Team</strong>
<strong class="xgs-game-header_team-name">Away Team</strong>
<div class="xgs-game-header_datetime">December 23, 2035</div>
<span>Correct Score: 2-1</span>
<xgs-odds>
  <span class="odds-cell_label">1x</span>
  <span class="text-sm-tiny">1.50</span>
  <span class="odds-cell_label">12</span>
  <span class="text-sm-tiny">1.20</span>
  <span class="odds-cell_label">x2</span>
  <span class="text-sm-tiny">3.40</span>
</xgs-odds>
<xgs-odds>
  <span class="odds-cell_label">1x</span>
  <span class="text-sm-tiny">2.00</span>
  <span class="odds-cell_label">12</span>
  <span class="text-sm-tiny">1.50</span>
  <span class="odds-cell_label">x2</span>
  <span class="text-sm-tiny">4.00</span>
</xgs-odds>
</body></html>"""


class TestxGScoreFinder:
    def test_get_matches_urls(self, monkeypatch) -> None:
        session_mgr = fake_browser(monkeypatch, vb, {XGSCORE_URL: _LISTING_HTML})
        finder, _ = _finder()
        urls = finder.get_matches_urls()
        assert len(urls) == 2
        assert "https://xgscore.io/match/123/" in urls
        assert "https://xgscore.io/match/456/" in urls
        assert session_mgr.fetched
        assert session_mgr.fetched[0] == XGSCORE_URL

    def test_get_matches_uses_stealth_mode(self, monkeypatch) -> None:
        from scrape_kit import ScrapeMode

        calls = []

        def fake_scrape(urls, callback, mode=None, max_concurrency=None, **kwargs) -> None:
            calls.append((list(urls), mode, max_concurrency))
            for url in urls:
                callback(url, _MATCH_PAGE_HTML)

        monkeypatch.setattr(vb, "scrape", fake_scrape)
        finder, _ = _finder(max_concurrency=1)
        finder.get_matches(["https://xgscore.io/match/123/"])
        assert calls
        assert calls[0][1] == ScrapeMode.STEALTH

    def test_parse_page_extracts_match(self) -> None:
        finder, collector = _finder(contributes_odds=True)
        url = "https://xgscore.io/match/123/"
        finder._parse_page(url, _MATCH_PAGE_HTML)
        assert len(collector) == 1
        m = collector.first
        assert m.home_team == "Home Team"
        assert m.away_team == "Away Team"
        assert m.datetime == datetime(2035, 12, 23, 0, 0, 0)
        assert m.predictions[0].source == XGSCORE_NAME
        assert m.predictions[0].home == 2.0
        assert m.predictions[0].away == 1.0
        assert m.odds is not None
        assert m.odds.dc_1x == 2.0
