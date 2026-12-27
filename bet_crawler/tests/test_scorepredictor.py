"""Tests for ScorePredictorFinder (scrape-kit v0.4.0)."""

from bet_crawler.finders.ScorePredictorFinder import (
    SCOREPREDICTOR_NAME,
    TOP_LEAGUES,
    ScorePredictorFinder,
)

from .finder_test_helpers import (
    make_finder,
    patch_fetch,
    patch_scrape,
    relax_date_window,
)

vb = __import__("bet_crawler.finders.ScorePredictorFinder", fromlist=["*"])


def _finder(**kw):
    finder, collector = make_finder(ScorePredictorFinder, **kw)
    return relax_date_window(finder), collector


_MATCH_PAGE_HTML = """<html><body>
<table class="table_dark">
  <tr><th>Date</th><th>Home</th><th>Score</th><th>Away Score</th><th>Away</th></tr>
  <tr>
    <td>23.12</td><td>Home Team</td><td>2</td><td>1</td><td>Away Team</td>
  </tr>
</table>
</body></html>"""


class TestScorePredictorFinder:
    def test_top_leagues_keys_are_urls(self) -> None:
        assert all("scorepredictor.net" in url for url in TOP_LEAGUES)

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
        finder, _ = _finder(max_concurrency=3)
        finder.get_matches(["https://scorepredictor.net/x"])
        assert calls
        assert calls[0][1] == ScrapeMode.FAST
        assert calls[0][2] == 3

    def test_parse_page_extracts_match(self) -> None:
        finder, collector = _finder()
        url = list(TOP_LEAGUES.keys())[0]
        finder._parse_page(url, _MATCH_PAGE_HTML)
        assert len(collector) == 1
        m = collector.first
        assert m.home_team == "Home Team"
        assert m.away_team == "Away Team"
        assert m.predictions[0].source == SCOREPREDICTOR_NAME
        assert m.predictions[0].home == 2.0
        assert m.predictions[0].away == 1.0
        assert m.odds is None

    def test_parse_page_invalid_score_skipped(self) -> None:
        finder, collector = _finder()
        url = list(TOP_LEAGUES.keys())[0]
        html = _MATCH_PAGE_HTML.replace("<td>2</td><td>1</td>", "<td>X</td><td>Y</td>")
        finder._parse_page(url, html)
        assert len(collector) == 0
