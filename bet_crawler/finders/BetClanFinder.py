"""Match finder for betclan.com daily tips (scrape-kit v0.4.0)."""

from datetime import datetime

from scrape_kit import ScrapeMode, fetch, scrape
from scrape_kit.parse import parse

from bet_crawler.crawler_logging import exception_event, get_logger

logger = get_logger(__name__)

from bet_framework.core.Match import *

from .BaseMatchFinder import BaseMatchFinder
from ._parse_utils import first_or_none

BETCLAN_NAME = "betclan"
BETCLAN_URL = "https://www.betclan.com/predictions/"

URLS = [
    "https://www.betclan.com/todays-football-predictions/",
    "https://www.betclan.com/tomorrows-football-predictions/",
    "https://www.betclan.com/day-after-tomorrows-football-predictions/",
    "https://www.betclan.com/future-football-predictions/",
]


class BetClanFinder(BaseMatchFinder):
    """Finder for BetClan football predictions using scrape_kit.parse."""

    def __init__(self, add_match_callback, **runtime_settings) -> None:
        """Wire the finder contract for betclan (see BaseMatchFinder)."""
        super().__init__(add_match_callback, **runtime_settings)

    def get_matches_urls(self):
        """Return list of match URLs to scrape from BetClan."""
        matches_urls = []
        for url in URLS:
            page = fetch(url, stealthy_headers=False)
            sel = parse(page, url=url)

            matches_anchors = sel.css("div.bclisttip")
            for anchor in matches_anchors:
                a = first_or_none(anchor.css("a"))
                if a is not None:
                    href = a.attrib.get("href")
                    if href:
                        matches_urls.append(href)

        logger.info(f"Found {len(matches_urls)} matches to scrape")
        return matches_urls

    def get_matches(self, urls) -> None:
        """Scrape match details from a list of URLs."""
        scrape(
            urls,
            self._parse_page_with_log_context,
            mode=ScrapeMode.FAST,
            max_concurrency=self.max_concurrency,
            retry_hook=self._quality_gate,
            max_retries=1,
        )

    def _quality_gate(self, url: str, html: str) -> str | None:
        """Reject pages missing team name containers."""
        sel = parse(html, url=url)
        if not sel.css("div.teamtophome") or not sel.css("div.teamtopaway"):
            return "missing-team-containers"
        return None

    def _parse_page(self, url, html) -> None:
        """Parse a single match page and add match via callback."""
        try:
            sel = parse(html, url=url)

            home_team = sel.css("div.teamtophome").first().text.strip()
            away_team = sel.css("div.teamtopaway").first().text.strip()

            date_span = first_or_none(sel.css("span.dategamedetailsis"))
            date_str = date_span.text.strip().replace("Date ", "").split(" ")[0]
            current_date = datetime.strptime(date_str, "%Y-%m-%d").replace(hour=0, minute=0, second=0, microsecond=0)

            predione = first_or_none(sel.css("div.predione"))
            if predione is None:
                return
            parttwo = first_or_none(predione.css("div.parttwo"))
            h5s = parttwo.css("h5")
            score_str = h5s[-1].text.strip()
            predictions = [
                Score(
                    BETCLAN_NAME,
                    home=(score_str.split("-")[0]),
                    away=(score_str.split("-")[1]),
                )
            ]
            odds = None

            self.add_match(Match(home_team, away_team, current_date, predictions, odds))

        except Exception as e:
            exception_event(
                logger,
                event="source.page.failed",
                reason_code="page_parse_failed",
                message=f"Failed to parse BetClan page {url}: {e}",
                source_key="betclan",
                url=url,
            )
