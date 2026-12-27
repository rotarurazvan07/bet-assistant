"""Tests for ForebetFinder (scrape-kit v0.4.0)."""

from datetime import datetime

from bet_crawler.finders.ForebetFinder import (
    FOREBET_NAME,
    TOP_LEAGUES,
    ForebetFinder,
)

from .finder_test_helpers import (
    make_finder,
    fake_browser,
    relax_date_window,
)

vb = __import__("bet_crawler.finders.ForebetFinder", fromlist=["*"])


def _finder(**kw):
    finder, collector = make_finder(ForebetFinder, **kw)
    return relax_date_window(finder), collector


_LEAGUE_HTML = """<html><body>
<div id="body-main">
  <div class="rcnt">
    <div class="tnms"><span class="homeTeam">Home Team</span><span class="awayTeam">Away Team</span></div>
    <div class="scoreLnk"></div>
    <span class="date_bah">23/12/2035 14:30</span>
    <div class="ex_sc">2-1</div>
    <div class="haodd"><span>1.50</span><span>3.20</span><span>4.10</span></div>
  </div>
  <div class="rcnt">
    <div class="tnms"><span class="homeTeam">Ongoing Team</span><span class="awayTeam">Other Team</span></div>
    <div class="scoreLnk">LIVE</div>
    <span class="date_bah">23/12/2035 15:00</span>
    <div class="ex_sc">1-0</div>
    <div class="haodd"><span>2.00</span><span>3.00</span><span>4.00</span></div>
  </div>
</div>
</body></html>"""


class TestForebetFinder:
    def test_top_leagues_keys_are_urls(self) -> None:
        assert all("forebet.com" in url for url in TOP_LEAGUES)

    def test_get_matches_urls(self) -> None:
        finder, _ = _finder(top_leagues_only=True)
        urls = finder.get_matches_urls()
        assert urls == list(TOP_LEAGUES.keys())

    def test_get_matches_uses_browser(self, monkeypatch) -> None:
        session_mgr = fake_browser(
            monkeypatch,
            vb,
            {url: _LEAGUE_HTML for url in TOP_LEAGUES},
        )
        finder, _ = _finder(max_concurrency=1)
        finder.get_matches(list(TOP_LEAGUES.keys())[:1])
        assert session_mgr.fetched

    def test_parse_page_extracts_match(self) -> None:
        finder, collector = _finder(contributes_odds=True)
        url = list(TOP_LEAGUES.keys())[0]
        finder._parse_page(url, _LEAGUE_HTML)
        assert len(collector) == 1
        m = collector.first
        assert m.home_team == "Home Team"
        assert m.away_team == "Away Team"
        assert m.datetime == datetime(2035, 12, 23, 14, 30, 0)
        assert m.predictions[0].source == FOREBET_NAME
        assert m.predictions[0].home == 2.0
        assert m.predictions[0].away == 1.0
        assert m.odds is not None
        assert m.odds.home == 1.5
        assert m.odds.draw == 3.2
        assert m.odds.away == 4.1

    def test_parse_page_ongoing_skipped(self) -> None:
        finder, collector = _finder()
        url = list(TOP_LEAGUES.keys())[0]
        finder._parse_page(url, _LEAGUE_HTML)
        # Only 1 match added because the 2nd has scoreLnk="LIVE" (ongoing)
        assert len(collector) == 1

    def test_parse_page_no_body_main(self) -> None:
        finder, collector = _finder()
        url = list(TOP_LEAGUES.keys())[0]
        finder._parse_page(url, "<html><body>No body-main</body></html>")
        assert len(collector) == 0
