"""
test_extratips.py
"""

import importlib
from datetime import datetime

from bet_crawler.finders.ExtraTipsFinder import (
    EXTRATIPS_NAME,
    TOP_LEAGUES,
    ExtraTipsFinder,
)

from .finder_test_helpers import (
    load_fixture,
    make_finder,
    patch_fetch,
    relax_date_window,
)

vb = importlib.import_module("bet_crawler.finders.ExtraTipsFinder")


def _finder(**kw):
    finder, collector = make_finder(ExtraTipsFinder, **kw)
    return relax_date_window(finder), collector


def _league_html(today_ymd, plus10_ymd, plus_far_ymd) -> str:
    return f"""<html><body>
<section id="league-fixtures">
  <p>Today</p>
  <a href="/a-vs-b-{today_ymd}-odds-betting-tips-h2h-results-live-center?id=1">A vs B</a>
  <a href="/c-vs-d-{plus10_ymd}-odds-betting-tips-h2h-results-live-center?id=2">C vs D</a>
  <a href="/e-vs-f-{plus_far_ymd}-odds-betting-tips-h2h-results-live-center?id=3">E vs F</a>
  <a href="/g-vs-h-{today_ymd}-odds-betting-tips-h2h-results-live-center">G vs H (no id)</a>
</section>
</body></html>"""


class TestExtraTipsFinder:
    def test_top_leagues_keys_are_urls(self) -> None:
        assert all(url.startswith("https://extratips.com/") for url in TOP_LEAGUES)

    def test_get_matches_urls_collects_match_links(self, monkeypatch) -> None:
        # far-future dates so every valid link passes the date window regardless of today
        league_html = _league_html("2035-01-01", "2035-01-01", "2035-01-01")
        # serve the same fixture for every league URL
        responses = dict.fromkeys(TOP_LEAGUES, league_html)
        patch_fetch(monkeypatch, vb, responses)
        finder, _ = _finder(num_days_ahead=3650)
        urls = finder.get_matches_urls()
        # dedupe across leagues: the fixture has 3 valid ?id= links (incl. footer link excluded)
        assert len(urls) == 3
        assert all("?id=" in u for u in urls)
        assert all("odds-betting-tips-h2h-results-live-center" in u for u in urls)

    def test_get_matches_urls_date_window(self, monkeypatch) -> None:
        today = datetime.now().date()
        today_ymd = today.strftime("%Y-%m-%d")
        plus10 = (
            today.replace(year=today.year + 1).strftime("%Y-%m-%d")
            if today.month == 12
            else today.replace(month=today.month + 1).strftime("%Y-%m-%d")
        )
        far = f"{today.year + 5:04d}-01-01"
        html = _league_html(today_ymd, plus10, far)
        responses = dict.fromkeys(TOP_LEAGUES, html)
        patch_fetch(monkeypatch, vb, responses)
        finder, _ = _finder(num_days_ahead=1)
        urls = finder.get_matches_urls()
        # only today's match (id=1) survives; plus10 and far are outside the window; no-id link excluded
        assert len(urls) == 1
        assert "id=1" in urls[0]

    def test_get_matches_urls_skips_failed_league(self, monkeypatch) -> None:
        # far-future dates so every valid link passes the date window regardless of today
        league_html = _league_html("2035-01-01", "2035-01-01", "2035-01-01")

        def flaky_fetch(url, **kwargs):
            if url.endswith("champions-league-europe-standings-fixtures-results-top-scorers"):
                raise RuntimeError("boom")
            return league_html

        monkeypatch.setattr(vb, "fetch", flaky_fetch)
        finder, _ = _finder(num_days_ahead=3650)
        urls = finder.get_matches_urls()
        # other leagues still yield urls despite one failing
        assert len(urls) == 3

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
        finder._parse_page(url, load_fixture("extratips", "match.html"))
        assert len(collector) == 1
        m = collector.first
        assert m.home_team == "Petrojet"
        assert m.away_team == "Modern Sport FC"
        assert m.datetime.year == 2026 and m.datetime.month == 12 and m.datetime.day == 24
        assert m.datetime.hour == 0 and m.datetime.minute == 0 and m.datetime.second == 0
        assert m.datetime.microsecond == 0
        assert m.predictions[0].source == EXTRATIPS_NAME
        assert m.predictions[0].home == 1.0
        assert m.predictions[0].away == 1.0
        assert m.result_url is None
        assert m.odds is None

    def test_broken_page_no_match(self) -> None:
        finder, collector = _finder()
        finder._parse_page("https://extratips.com/x?id=1", load_fixture("extratips", "broken.html"))
        assert len(collector) == 0
