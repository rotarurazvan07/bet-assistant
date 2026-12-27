"""Tests for SoccervitalFinder (scrape-kit v0.4.0)."""

from datetime import datetime

from bet_crawler.finders.SoccervitalFinder import (
    SOCCERVITAL_NAME,
    TOP_LEAGUES,
    SoccervitalFinder,
)

from .finder_test_helpers import (
    make_finder,
    patch_fetch,
    patch_scrape,
    relax_date_window,
)

vb = __import__("bet_crawler.finders.SoccervitalFinder", fromlist=["*"])


def _finder(**kw):
    finder, collector = make_finder(SoccervitalFinder, **kw)
    return relax_date_window(finder), collector


_LEAGUE_PAGE_HTML = """<html><body>
<h2>Upcoming Predictions</h2>
<table class="main">
  <tbody>
    <tr class="twom">
      <td><a class="timegame">23 Dec</a></td>
      <td class="home"><div class="hometeam">Home Team</div></td>
      <td class="away"><div class="awayteam">Away Team</div></td>
      <td class="center32">2-1</td>
    </tr>
  </tbody>
</table>
</body></html>"""


class TestSoccervitalFinder:
    def test_top_leagues_keys_are_urls(self) -> None:
        assert all("soccervital.com" in url for url in TOP_LEAGUES)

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
        finder, _ = _finder(max_concurrency=1)
        finder.get_matches(["https://www.soccervital.com/x"])
        assert calls
        assert calls[0][1] == ScrapeMode.FAST
        assert calls[0][2] == 1

    def test_parse_page_extracts_match(self) -> None:
        finder, collector = _finder()
        url = list(TOP_LEAGUES.keys())[0]
        finder._parse_page(url, _LEAGUE_PAGE_HTML)
        assert len(collector) == 1
        m = collector.first
        assert m.home_team == "Home Team"
        assert m.away_team == "Away Team"
        assert m.datetime.year == datetime.now().year
        assert m.datetime.month == 12
        assert m.datetime.day == 23
        assert m.predictions[0].source == SOCCERVITAL_NAME
        assert m.predictions[0].home == 2.0
        assert m.predictions[0].away == 1.0
        assert m.odds is None

    def test_parse_page_no_upcoming_section(self) -> None:
        finder, collector = _finder()
        url = list(TOP_LEAGUES.keys())[0]
        finder._parse_page(url, "<html><body>No predictions</body></html>")
        assert len(collector) == 0
