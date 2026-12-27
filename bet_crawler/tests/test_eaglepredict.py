"""Tests for EaglePredictFinder (scrape-kit v0.4.0)."""

from bet_crawler.finders.EaglePredictFinder import (
    EAGLEPREDICT_NAME,
    EaglePredictFinder,
)

from .finder_test_helpers import (
    make_finder,
    patch_fetch,
    relax_date_window,
)

vb = __import__("bet_crawler.finders.EaglePredictFinder", fromlist=["*"])


def _finder(**kw):
    finder, collector = make_finder(EaglePredictFinder, **kw)
    return relax_date_window(finder), collector


_PAGE_HTML = """<html><body>
<div>
  Wed - 23 Dec 2026
  <div>
    <span>14:30</span>
    <img src="/home.png" alt="Home Team Logo"/>
    <img src="/away.png" alt="Away Team Logo"/>
    <span>Correct Score: 2-1</span>
  </div>
</div>
</body></html>"""


class TestEaglePredictFinder:
    def test_get_matches_urls(self) -> None:
        finder, _ = _finder()
        urls = finder.get_matches_urls()
        assert urls == ["https://eaglepredict.com/predictions/correct-score/"]

    def test_get_matches_calls_fetch(self, monkeypatch) -> None:
        called = []

        def fake_fetch(url, **kwargs):
            called.append(url)
            return _PAGE_HTML

        monkeypatch.setattr(vb, "fetch", fake_fetch)
        finder, _ = _finder()
        finder.get_matches()
        assert called
        assert called[0] == "https://eaglepredict.com/predictions/correct-score/"

    def test_parse_page_extracts_match(self) -> None:
        finder, collector = _finder()
        finder._parse_page(None, _PAGE_HTML)
        assert len(collector) == 1
        m = collector.first
        assert m.home_team == "Home Team"
        assert m.away_team == "Away Team"
        assert m.datetime.year == 2026
        assert m.datetime.month == 12
        assert m.datetime.day == 23
        assert m.predictions[0].source == EAGLEPREDICT_NAME
        assert m.predictions[0].home == 2.0
        assert m.predictions[0].away == 1.0
        assert m.odds is None

    def test_parse_page_no_score(self) -> None:
        finder, collector = _finder()
        finder._parse_page(None, "<html><body>No scores here</body></html>")
        assert len(collector) == 0
