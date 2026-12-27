"""Tests for ExtraTipsFinder (scrape-kit v0.4.0)."""

from bet_crawler.finders.ExtraTipsFinder import (
    EXTRATIPS_NAME,
    TOP_LEAGUES,
    ExtraTipsFinder,
)

from .finder_test_helpers import (
    load_fixture,
    make_finder,
    patch_fetch,
    patch_scrape,
    relax_date_window,
)

vb = __import__("bet_crawler.finders.ExtraTipsFinder", fromlist=["*"])


def _finder(**kw):
    finder, collector = make_finder(ExtraTipsFinder, **kw)
    return relax_date_window(finder), collector


_LEAGUE_HTML = """<html><body>
<a href="/a-vs-b-2035-01-01-odds-betting-tips-h2h-results-live-center?id=1">A vs B</a>
<a href="/c-vs-d-2035-01-01-odds-betting-tips-h2h-results-live-center?id=2">C vs D</a>
<a href="/e-vs-f-2035-01-01-odds-betting-tips-h2h-results-live-center?id=3">E vs F</a>
<a href="/g-vs-h-2035-01-01-odds-betting-tips-h2h-results-live-center">G vs H (no id)</a>
</body></html>"""

_MATCH_HTML = """<html><body>
<h1>Petrojet vs Modern Sport FC: Match Preview</h1>
<button>Correct Score: 1-1</button>
</body></html>"""


class TestExtraTipsFinder:
    def test_top_leagues_keys_are_urls(self) -> None:
        assert all(url.startswith("https://extratips.com/") for url in TOP_LEAGUES)

    def test_get_matches_urls_collects_match_links(self, monkeypatch) -> None:
        responses = dict.fromkeys(TOP_LEAGUES, _LEAGUE_HTML)

        def fake_fetch(url, **kwargs):
            return responses[url]

        monkeypatch.setattr(vb, "fetch", fake_fetch)
        finder, _ = _finder(num_days_ahead=3650)
        urls = finder.get_matches_urls()
        assert len(urls) == 3
        assert all("?id=" in u for u in urls)

    def test_get_matches_uses_fast_mode(self, monkeypatch) -> None:
        from scrape_kit import ScrapeMode

        calls = []

        def fake_scrape(urls, callback, mode=None, max_concurrency=None, **kwargs) -> None:
            calls.append((list(urls), mode, max_concurrency))

        monkeypatch.setattr(vb, "scrape", fake_scrape)
        finder, _ = _finder(max_concurrency=3)
        finder.get_matches(["https://extratips.com/x-odds-betting-tips-h2h-results-live-center?id=1"])
        assert calls
        assert calls[0][1] == ScrapeMode.FAST
        assert calls[0][2] == 3

    def test_parse_page_extracts_match(self) -> None:
        finder, collector = _finder()
        url = "https://extratips.com/petrojet-vs-modern-sport-fc-2026-12-24-odds-betting-tips-h2h-results-live-center?id=19792561"
        finder._parse_page(url, _MATCH_HTML)
        assert len(collector) == 1
        m = collector.first
        assert m.home_team == "Petrojet"
        assert m.away_team == "Modern Sport FC"
        assert m.datetime.year == 2026
        assert m.datetime.month == 12
        assert m.datetime.day == 24
        assert m.predictions[0].source == EXTRATIPS_NAME
        assert m.predictions[0].home == 1.0
        assert m.predictions[0].away == 1.0
        assert m.result_url is None
        assert m.odds is None

    def test_broken_page_no_match(self) -> None:
        finder, collector = _finder()
        finder._parse_page("https://extratips.com/x?id=1", load_fixture("extratips", "broken.html"))
        assert len(collector) == 0
