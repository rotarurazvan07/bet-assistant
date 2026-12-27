"""Tests for FootballSuperTipsFinder (scrape-kit v0.4.0)."""

from bet_crawler.finders.FootballSuperTipsFinder import (
    FOOTBALL_SUPER_TIPS_NAME,
    CORRECT_SCORE_URLS,
    FootballSuperTipsFinder,
)

from .finder_test_helpers import (
    make_finder,
    patch_fetch,
    patch_scrape,
    relax_date_window,
)

vb = __import__("bet_crawler.finders.FootballSuperTipsFinder", fromlist=["*"])


def _finder(**kw):
    finder, collector = make_finder(FootballSuperTipsFinder, **kw)
    return relax_date_window(finder), collector


_MATCH_PAGE_HTML = """<html><body>
<div class="group w-100">
  <div class="panel-heading col-space"><strong class="cb-bold">Premier League</strong></div>
  <div class="poolList">
    <a class="gamelink">
      <div class="pool_list_item">
        <div class="homedisp">Home Team</div>
        <div class="awaydisp">Away Team</div>
        <div class="datedisp">23/12/26 17:30</div>
        <span class="prediresults">2-1</span>
      </div>
    </a>
  </div>
</div>
</body></html>"""


class TestFootballSuperTipsFinder:
    def test_correct_score_urls(self) -> None:
        assert len(CORRECT_SCORE_URLS) == 3
        assert all(url.startswith("https://www.footballsuper.tips/") for url in CORRECT_SCORE_URLS)

    def test_get_matches_urls(self) -> None:
        finder, _ = _finder()
        urls = finder.get_matches_urls()
        assert urls == CORRECT_SCORE_URLS

    def test_get_matches_uses_fast_mode(self, monkeypatch) -> None:
        from scrape_kit import ScrapeMode

        calls = []

        def fake_scrape(urls, callback, mode=None, max_concurrency=None, **kwargs) -> None:
            calls.append((list(urls), mode, max_concurrency))

        monkeypatch.setattr(vb, "scrape", fake_scrape)
        finder, _ = _finder(max_concurrency=1)
        finder.get_matches(CORRECT_SCORE_URLS)
        assert calls
        assert calls[0][1] == ScrapeMode.FAST
        assert calls[0][2] == 1

    def test_parse_page_extracts_match(self) -> None:
        finder, collector = _finder()
        url = CORRECT_SCORE_URLS[0]
        finder._parse_page(url, _MATCH_PAGE_HTML)
        assert len(collector) == 1
        m = collector.first
        assert m.home_team == "Home Team"
        assert m.away_team == "Away Team"
        assert m.datetime.year == 2026
        assert m.datetime.month == 12
        assert m.datetime.day == 23
        assert m.predictions[0].source == FOOTBALL_SUPER_TIPS_NAME
        assert m.predictions[0].home == 2.0
        assert m.predictions[0].away == 1.0
        assert m.odds is None
        assert m.league is None

    def test_parse_page_no_groups(self) -> None:
        finder, collector = _finder()
        url = CORRECT_SCORE_URLS[0]
        finder._parse_page(url, "<html><body>No groups here</body></html>")
        assert len(collector) == 0
