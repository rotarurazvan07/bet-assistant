"""Tests for PredictzFinder (scrape-kit v0.4.0)."""

from bet_crawler.finders.PredictzFinder import (
    PREDICTZ_NAME,
    TOP_LEAGUES,
    PredictzFinder,
)

from .finder_test_helpers import (
    make_finder,
    patch_fetch,
    patch_scrape,
    relax_date_window,
)

vb = __import__("bet_crawler.finders.PredictzFinder", fromlist=["*"])


def _finder(**kw):
    finder, collector = make_finder(PredictzFinder, **kw)
    return relax_date_window(finder), collector


_MATCH_PAGE_HTML = """<html><body>
<div class="pzcnth">
  <h2>Monday, 23 December 2035</h2>
</div>
<div class="pzcnth">
  <span class="fixt">Home Team vs Away Team</span>
  <td>1:0</td>
  <span class="odds">1.50</span>
  <span class="odds">3.20</span>
  <span class="odds">4.10</span>
</div>
</body></html>"""


class TestPredictzFinder:
    def test_top_leagues_keys_are_urls(self) -> None:
        assert all("predictz.com" in url for url in TOP_LEAGUES)

    def test_get_matches_urls_top_leagues(self) -> None:
        finder, _ = _finder(top_leagues_only=True)
        urls = finder.get_matches_urls()
        assert urls == list(TOP_LEAGUES.keys())

    def test_get_matches_uses_fast_mode(self, monkeypatch) -> None:
        from scrape_kit import ScrapeMode, FetcherError

        calls = []

        def fake_scrape(urls, callback, mode=None, max_concurrency=None, **kwargs) -> None:
            calls.append((list(urls), mode, max_concurrency))
            for url in urls:
                callback(url, _MATCH_PAGE_HTML)

        monkeypatch.setattr(vb, "scrape", fake_scrape)
        finder, _ = _finder(max_concurrency=1)
        finder.get_matches(["https://www.predictz.com/x"])
        assert calls
        assert calls[0][1] == ScrapeMode.FAST

    def test_parse_page_extracts_match(self) -> None:
        finder, collector = _finder()
        url = list(TOP_LEAGUES.keys())[0]
        finder._parse_page(url, _MATCH_PAGE_HTML)
        assert len(collector) == 1
        m = collector.first
        assert m.home_team == "Home Team"
        assert m.away_team == "Away Team"
        assert m.predictions[0].source == PREDICTZ_NAME
        assert m.predictions[0].home == 1.0
        assert m.predictions[0].away == 0.0

    def test_parse_page_games_in_play_skipped(self) -> None:
        finder, collector = _finder()
        url = list(TOP_LEAGUES.keys())[0]
        finder._parse_page(url, "This could be due to games currently in play")
        assert len(collector) == 0
