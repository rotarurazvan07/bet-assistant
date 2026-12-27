"""Tests for BetClanFinder (scrape-kit v0.4.0)."""

from bet_crawler.finders.BetClanFinder import (
    BETCLAN_NAME,
    BetClanFinder,
)

from .finder_test_helpers import (
    make_finder,
    patch_fetch,
    patch_scrape,
    relax_date_window,
)

vb = __import__("bet_crawler.finders.BetClanFinder", fromlist=["*"])


def _finder(**kw):
    finder, collector = make_finder(BetClanFinder, **kw)
    return relax_date_window(finder), collector


_LISTING_HTML = """<html><body>
<div class="bclisttip"><a href="/match/123/">Match 1</a></div>
<div class="bclisttip"><a href="/match/456/">Match 2</a></div>
</body></html>"""

_MATCH_PAGE_HTML = """<html><body>
<div class="teamtophome">Home Team</div>
<div class="teamtopaway">Away Team</div>
<span class="dategamedetailsis">Date 2035-01-01 UTC</span>
<div class="predione">
  <div class="parttwo">
    <h5>1.5</h5>
    <h5>2-1</h5>
  </div>
</div>
</body></html>"""


class TestBetClanFinder:
    def test_get_matches_urls_collects_match_links(self, monkeypatch) -> None:
        from bet_crawler.finders.BetClanFinder import URLS

        def fake_fetch(url, **kwargs):
            return _LISTING_HTML

        monkeypatch.setattr(vb, "fetch", fake_fetch)
        finder, _ = _finder()
        urls = finder.get_matches_urls()
        assert len(urls) == len(URLS) * 2
        assert all("/match/" in u for u in urls)

    def test_get_matches_uses_fast_mode(self, monkeypatch) -> None:
        from scrape_kit import ScrapeMode

        calls = []

        def fake_scrape(urls, callback, mode=None, max_concurrency=None, **kwargs) -> None:
            calls.append((list(urls), mode, max_concurrency))

        monkeypatch.setattr(vb, "scrape", fake_scrape)
        finder, _ = _finder(max_concurrency=1)
        finder.get_matches(["https://www.betclan.com/match/123/"])
        assert calls
        assert calls[0][1] == ScrapeMode.FAST
        assert calls[0][2] == 1

    def test_parse_page_extracts_match(self) -> None:
        finder, collector = _finder()
        url = "https://www.betclan.com/match/123/"
        finder._parse_page(url, _MATCH_PAGE_HTML)
        assert len(collector) == 1
        m = collector.first
        assert m.home_team == "Home Team"
        assert m.away_team == "Away Team"
        assert m.datetime.year == 2035
        assert m.datetime.month == 1
        assert m.datetime.day == 1
        assert m.predictions[0].source == BETCLAN_NAME
        assert m.predictions[0].home == 2.0
        assert m.predictions[0].away == 1.0
        assert m.odds is None
