"""Tests for VitibetFinder (scrape-kit v0.4.0)."""

from datetime import datetime

from bet_crawler.finders.VitibetFinder import (
    VITIBET_NAME,
    TOP_LEAGUES,
    VitibetFinder,
)

from .finder_test_helpers import (
    make_finder,
    patch_fetch,
    patch_scrape,
    relax_date_window,
)

vb = __import__("bet_crawler.finders.VitibetFinder", fromlist=["*"])


def _finder(**kw):
    finder, collector = make_finder(VitibetFinder, **kw)
    return relax_date_window(finder), collector


_LEAGUE_DISCOVERY_HTML = """<html><body>
<ul id="primarne">
  <kokos></kokos>
  <li><a href="/index.php?clanek=leagues&sekce=fotbal&liga=39&lang=en">Premier League</a></li>
  <li><a href="/index.php?clanek=leagues&sekce=fotbal&liga=3&lang=en">Europa League</a></li>
</ul>
</body></html>"""

_MATCH_PAGE_HTML = """<html><body>
<a class="upcoming-match-wrapper">
  <div style="background: linear-gradient(90deg, #fff, #000);">
    <span>15.03.2035</span>
  </div>
  <div class="mc-team"><span>Home Team</span></div>
  <div class="mc-team"><span>Away Team</span></div>
  <div class="mc-score">2 : 1</div>
</a>
</body></html>"""


class TestVitibetFinder:
    def test_top_leagues_keys_are_urls(self) -> None:
        assert all("vitibet.com" in url for url in TOP_LEAGUES)

    def test_get_matches_urls_top_leagues(self) -> None:
        finder, _ = _finder(top_leagues_only=True)
        urls = finder.get_matches_urls()
        assert urls == list(TOP_LEAGUES.keys())

    def test_get_matches_urls_discovery(self, monkeypatch) -> None:
        def fake_fetch(url, **kwargs):
            return _LEAGUE_DISCOVERY_HTML

        monkeypatch.setattr(vb, "fetch", fake_fetch)
        finder, _ = _finder(top_leagues_only=False)
        urls = finder.get_matches_urls()
        assert len(urls) == 2
        assert all("vitibet.com" in u for u in urls)

    def test_get_matches_uses_fast_mode(self, monkeypatch) -> None:
        from scrape_kit import ScrapeMode

        calls = []

        def fake_scrape(urls, callback, mode=None, max_concurrency=None, **kwargs) -> None:
            calls.append((list(urls), mode, max_concurrency))

        monkeypatch.setattr(vb, "scrape", fake_scrape)
        finder, _ = _finder(max_concurrency=1)
        finder.get_matches(["https://www.vitibet.com/x"])
        assert calls
        assert calls[0][1] == ScrapeMode.FAST
        assert calls[0][2] == 1

    def test_parse_page_extracts_match(self) -> None:
        finder, collector = _finder()
        url = list(TOP_LEAGUES.keys())[0]
        finder._parse_page(url, _MATCH_PAGE_HTML)
        assert len(collector) == 1
        m = collector.first
        assert m.home_team == "Home Team"
        assert m.away_team == "Away Team"
        assert m.datetime == datetime(2035, 3, 15, 0, 0, 0)
        assert m.predictions[0].source == VITIBET_NAME
        assert m.predictions[0].home == 2.0
        assert m.predictions[0].away == 1.0
        assert m.odds is None

    def test_parse_page_score_unavailable_skipped(self) -> None:
        finder, collector = _finder()
        url = list(TOP_LEAGUES.keys())[0]
        html = _MATCH_PAGE_HTML.replace("2 : 1", "- : -")
        finder._parse_page(url, html)
        assert len(collector) == 0
