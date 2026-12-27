"""Tests for WinDrawWinFinder_per_league (scrape-kit v0.4.0)."""

from datetime import datetime

from bet_crawler.finders.WinDrawWinFinder_per_league import (
    WINDRAWWIN_NAME,
    TOP_LEAGUES,
    WinDrawWinFinder_per_league,
)

from .finder_test_helpers import (
    make_finder,
    patch_fetch,
    patch_scrape,
    relax_date_window,
)

vb = __import__("bet_crawler.finders.WinDrawWinFinder_per_league", fromlist=["*"])


def _finder(**kw):
    finder, collector = make_finder(WinDrawWinFinder_per_league, **kw)
    return relax_date_window(finder), collector


_LEAGUE_PAGE_HTML = """<html><body>
<div class="wdwtablest mb30">
  <div>Header</div>
  <div>Subheader</div>
  <div class="wttrdt">Monday, 23 December, 2035</div>
  <div>
    <div><div>Home Team</div></div>
    <div><div>Away Team</div></div>
    <div>2-1</div>
    <div class="wtmo"><span></span><span>1.50</span><span>3.20</span><span>4.10</span></div>
    <div class="wtou"><span></span><span>1.90</span><span>1.90</span></div>
    <div class="wtbt"><span></span><span>1.80</span><span>2.00</span></div>
  </div>
</div>
</body></html>"""


class TestWinDrawWinFinder_per_league:
    def test_top_leagues_keys_are_urls(self) -> None:
        assert all("windrawwin.com" in url for url in TOP_LEAGUES)

    def test_get_matches_urls_top_leagues(self) -> None:
        finder, _ = _finder(top_leagues_only=True)
        urls = finder.get_matches_urls()
        assert urls == list(TOP_LEAGUES.keys())

    def test_get_matches_uses_fast_mode(self, monkeypatch) -> None:
        from scrape_kit import ScrapeMode

        calls = []

        def fake_scrape(urls, callback, mode=None, max_concurrency=None, **kwargs) -> None:
            calls.append((list(urls), mode, max_concurrency))

        monkeypatch.setattr(vb, "scrape", fake_scrape)
        finder, _ = _finder(max_concurrency=5)
        finder.get_matches(["https://www.windrawwin.com/tips/england-premier-league/"])
        assert calls
        assert calls[0][1] == ScrapeMode.FAST
        assert calls[0][2] == 5

    def test_parse_page_extracts_match(self) -> None:
        finder, collector = _finder(contributes_odds=True)
        url = list(TOP_LEAGUES.keys())[0]
        finder._parse_page(url, _LEAGUE_PAGE_HTML)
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

    def test_parse_page_no_matches_div(self) -> None:
        finder, collector = _finder()
        url = list(TOP_LEAGUES.keys())[0]
        finder._parse_page(url, "<html><body>No matches</body></html>")
        assert len(collector) == 0
