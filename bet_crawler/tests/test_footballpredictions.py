"""Tests for FootballPredictionsFinder (scrape-kit v0.4.0)."""

from datetime import datetime

from bet_crawler.finders.FootballPredictionsFinder import (
    FOOTBALLPREDICTIONS_NAME,
    TOP_LEAGUES,
    FootballPredictionsFinder,
)

from .finder_test_helpers import (
    load_fixture,
    make_finder,
    patch_fetch,
    patch_scrape,
    relax_date_window,
)

vb = __import__("bet_crawler.finders.FootballPredictionsFinder", fromlist=["*"])


def _finder(**kw):
    finder, collector = make_finder(FootballPredictionsFinder, **kw)
    return relax_date_window(finder), collector


_LEAGUE_HTML = """<html><body>
<div class="fp-hub-card-match">
  <span class="fp-hub-card-name">Alpha</span>
  <span class="fp-hub-card-name">City</span>
  <time class="fp-hub-card-when" datetime="2035-01-01T12:00:00+00:00"></time>
  <div class="fp-hub-card-foot">Prediction: 2-1</div>
</div>
</body></html>"""


class TestFootballPredictionsFinder:
    def test_top_leagues_keys_are_urls(self) -> None:
        assert all(url.startswith("https://footballpredictions.com/") for url in TOP_LEAGUES)

    def test_get_matches_urls(self) -> None:
        finder, _ = _finder()
        urls = finder.get_matches_urls()
        assert urls == list(TOP_LEAGUES.keys())

    def test_get_matches_uses_fast_mode(self, monkeypatch) -> None:
        from scrape_kit import ScrapeMode

        calls = []

        def fake_scrape(urls, callback, mode=None, max_concurrency=None, **kwargs) -> None:
            calls.append((list(urls), mode, max_concurrency))

        monkeypatch.setattr(vb, "scrape", fake_scrape)
        finder, _ = _finder(max_concurrency=1)
        finder.get_matches(["https://footballpredictions.com/x"])
        assert calls
        assert calls[0][1] == ScrapeMode.FAST
        assert calls[0][2] == 1

    def test_parse_page_extracts_match(self) -> None:
        finder, collector = _finder()
        url = list(TOP_LEAGUES.keys())[0]
        finder._parse_page(url, _LEAGUE_HTML)
        assert len(collector) == 1
        m = collector.first
        assert m.home_team == "Alpha"
        assert m.away_team == "City"
        assert m.datetime == datetime(2035, 1, 1, 0, 0, 0)
        assert m.predictions[0].source == FOOTBALLPREDICTIONS_NAME
        assert m.predictions[0].home == 2.0
        assert m.predictions[0].away == 1.0
        assert m.odds is None

    def test_parse_page_missing_prediction_skipped(self) -> None:
        finder, collector = _finder()
        url = list(TOP_LEAGUES.keys())[0]
        html_no_pred = _LEAGUE_HTML.replace("Prediction: 2-1", "No prediction yet")
        finder._parse_page(url, html_no_pred)
        assert len(collector) == 0
