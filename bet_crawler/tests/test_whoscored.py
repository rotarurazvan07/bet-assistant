"""Tests for WhoScoredFinder (scrape-kit v0.4.0)."""

from datetime import datetime, timezone

from bet_crawler.finders.WhoScoredFinder import (
    WHOSCORED_NAME,
    WHOSCORED_URL,
    WhoScoredFinder,
)

from .finder_test_helpers import (
    make_finder,
    fake_browser,
    relax_date_window,
)

vb = __import__("bet_crawler.finders.WhoScoredFinder", fromlist=["*"])


def _finder(**kw):
    finder, collector = make_finder(WhoScoredFinder, **kw)
    return relax_date_window(finder), collector


_PREVIEWS_HTML = """<html><body>
<table class="grid">
  <tr><td><a href="/matches/12345/">Match 1</a></td></tr>
  <tr><td><a href="/other/67890/">Not a match</a></td></tr>
</table>
</body></html>"""

_MATCH_PAGE_HTML = """<html><body>
<script type="application/json">
matchHeaderJson: JSON.parse('{"HomeTeamName":"Home Team","AwayTeamName":"Away Team","StartTimeUtc":"/Date(1734950400000)/"}'),
</script>
<div id="preview-prediction">
  <span class="predicted-score">2</span>
  <span class="predicted-score">1</span>
</div>
</body></html>"""


class TestWhoScoredFinder:
    def test_get_matches_urls(self, monkeypatch) -> None:
        session_mgr = fake_browser(
            monkeypatch,
            vb,
            {WHOSCORED_URL + "previews": _PREVIEWS_HTML},
        )
        finder, _ = _finder()
        urls = finder.get_matches_urls()
        assert len(urls) == 1
        assert "matches/12345" in urls[0]
        assert session_mgr.fetched

    def test_get_matches_uses_stealth_mode(self, monkeypatch) -> None:
        from scrape_kit import ScrapeMode

        calls = []

        def fake_scrape(urls, callback, mode=None, max_concurrency=None, **kwargs) -> None:
            calls.append((list(urls), mode, max_concurrency))
            for url in urls:
                callback(url, _MATCH_PAGE_HTML)

        monkeypatch.setattr(vb, "scrape", fake_scrape)
        finder, _ = _finder(max_concurrency=3)
        finder.get_matches(["https://www.whoscored.com/matches/12345/"])
        assert calls
        assert calls[0][1] == ScrapeMode.STEALTH
        assert calls[0][2] == 3

    def test_parse_page_extracts_match(self) -> None:
        finder, collector = _finder()
        url = "https://www.whoscored.com/matches/12345/"
        finder._parse_page(url, _MATCH_PAGE_HTML)
        assert len(collector) == 1
        m = collector.first
        assert m.home_team == "Home Team"
        assert m.away_team == "Away Team"
        # 1734950400000 ms = 2024-12-23 10:40:00 UTC
        assert m.datetime == datetime(2024, 12, 23, 10, 40, 0)
        assert m.predictions[0].source == WHOSCORED_NAME
        assert m.predictions[0].home == 2.0
        assert m.predictions[0].away == 1.0
        assert m.odds is None

    def test_parse_page_no_json_skipped(self) -> None:
        finder, collector = _finder()
        url = "https://www.whoscored.com/matches/12345/"
        finder._parse_page(url, "<html><body>No JSON here</body></html>")
        assert len(collector) == 0
