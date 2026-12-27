"""Tests for LegitPredictFinder (scrape-kit v0.4.0)."""

from bet_crawler.finders.LegitPredictFinder import (
    LEGITPREDICT_NAME,
    LegitPredictFinder,
)

from .finder_test_helpers import (
    make_finder,
    patch_fetch,
    patch_scrape,
    relax_date_window,
)

vb = __import__("bet_crawler.finders.LegitPredictFinder", fromlist=["*"])


def _finder(**kw):
    finder, collector = make_finder(LegitPredictFinder, **kw)
    return relax_date_window(finder), collector


_MATCH_PAGE_HTML = """<html><body>
<div class="content nopaddingsmall">
  <table>
    <tbody>
      <tr>
        <td>14:30</td><td></td><td>Home Team VS Away Team</td><td>2-1</td>
      </tr>
    </tbody>
  </table>
</div>
</body></html>"""


class TestLegitPredictFinder:
    def test_get_matches_urls(self) -> None:
        finder, _ = _finder(num_days_ahead=1)
        urls = finder.get_matches_urls()
        assert len(urls) == 2  # today + tomorrow
        assert all("legitpredict.com/correct-score?dt=" in u for u in urls)

    def test_get_matches_uses_stealth_mode(self, monkeypatch) -> None:
        from scrape_kit import ScrapeMode

        calls = []

        def fake_scrape(urls, callback, mode=None, max_concurrency=None, **kwargs) -> None:
            calls.append((list(urls), mode, max_concurrency))

        monkeypatch.setattr(vb, "scrape", fake_scrape)
        finder, _ = _finder(max_concurrency=1)
        finder.get_matches(["https://legitpredict.com/correct-score?dt=26-12-2026"])
        assert calls
        assert calls[0][1] == ScrapeMode.STEALTH
        assert calls[0][2] == 1

    def test_parse_page_extracts_match(self) -> None:
        finder, collector = _finder()
        url = "https://legitpredict.com/correct-score?dt=26-12-2026"
        finder._parse_page(url, _MATCH_PAGE_HTML)
        assert len(collector) == 1
        m = collector.first
        assert m.home_team == "Home Team"
        assert m.away_team == "Away Team"
        assert m.predictions[0].source == LEGITPREDICT_NAME
        assert m.predictions[0].home == 2.0
        assert m.predictions[0].away == 1.0
        assert m.odds is None

    def test_parse_page_no_games(self) -> None:
        finder, collector = _finder()
        url = "https://legitpredict.com/correct-score?dt=26-12-2026"
        finder._parse_page(url, "<html><body>OOPS! NO GAME HERE</body></html>")
        assert len(collector) == 0
