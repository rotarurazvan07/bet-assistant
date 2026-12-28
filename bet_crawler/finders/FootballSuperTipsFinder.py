"""Match finder for footballsuper.tips correct score predictions (scrape-kit v0.4.0)."""

import re
from datetime import datetime

from scrape_kit import ScrapeMode, scrape
from scrape_kit.parse import parse

from bet_crawler.crawler_logging import exception_event, get_logger

logger = get_logger(__name__)

from bet_framework.core.Match import *

from ._parse_utils import first_or_none
from .BaseMatchFinder import BaseMatchFinder

FOOTBALL_SUPER_TIPS_BASE = "https://www.footballsuper.tips/"
FOOTBALL_SUPER_TIPS_NAME = "footballsuper"

# Known correct score URLs - the main page is JavaScript-rendered so we use direct URLs
CORRECT_SCORE_URLS = [
    "https://www.footballsuper.tips/todays-correct-score-football-super-tips/",
    "https://www.footballsuper.tips/tomorrows-correct-score-football-super-tips/",
    "https://www.footballsuper.tips/weekends-correct-score-football-super-tips/",
]


class FootballSuperTipsFinder(BaseMatchFinder):
    """Scrapes footballsuper.tips correct score prediction pages using scrape_kit.parse."""

    def __init__(self, add_match_callback, **runtime_settings) -> None:
        """Wire the finder contract (see BaseMatchFinder)."""
        super().__init__(add_match_callback, **runtime_settings)

    def get_matches_urls(self):
        """Return correct score URLs for today, tomorrow, and weekend.

        The main page is JavaScript-rendered, so we use the known URL patterns directly.
        """
        logger.info(f"{len(CORRECT_SCORE_URLS)} correct score pages to scrape: {CORRECT_SCORE_URLS}")
        return CORRECT_SCORE_URLS

    def get_matches(self, urls) -> None:
        """Scrape all correct score URLs and emit matches via callback."""
        scrape(
            urls,
            self._parse_page_with_log_context,
            mode=ScrapeMode.FAST,
            max_concurrency=self.max_concurrency,
            retry_hook=self._quality_gate,
            max_retries=1,
        )

    def _quality_gate(self, url: str, html: str) -> str | None:
        """Reject pages missing league group containers."""
        sel = parse(html, url=url)
        if not sel.css("div.group.w-100"):
            return "missing-league-groups"
        return None

    def _parse_page(self, url, html) -> None:
        """Parse one correct score page and emit matches via callback."""
        try:
            sel = parse(html, url=url)

            # Find all league groups: <div class="group w-100">
            league_groups = sel.css("div.group.w-100")

            if not league_groups:
                logger.info(f"No league groups found in {url}")
                return

            for group in league_groups:
                # Find all matches in this league: <div class="poolList"> > <a class="gamelink">
                pool_lists = group.css("div.poolList")

                for pool in pool_lists:
                    try:
                        gamelink = first_or_none(pool.css("a.gamelink"))
                        if gamelink is None:
                            continue

                        item = first_or_none(gamelink.css("div.pool_list_item"))
                        if item is None:
                            continue

                        # Extract teams from .homedisp and .awaydisp
                        home_div = first_or_none(item.css("div.homedisp"))
                        away_div = first_or_none(item.css("div.awaydisp"))

                        if home_div is None or away_div is None:
                            continue

                        home_team = home_div.text.strip()
                        away_team = away_div.text.strip()

                        if not home_team or not away_team:
                            continue

                        # Extract date from .datedisp (format: "DD/MM/YY HH:MM")
                        date_div = first_or_none(item.css("div.datedisp"))
                        if date_div is None:
                            logger.debug(f"No date found for {home_team} vs {away_team}")
                            continue

                        date_str = date_div.text.strip()  # e.g., "23/12/26 17:30"
                        if not date_str:
                            continue

                        # Parse "DD/MM/YY HH:MM" format
                        try:
                            date_part, time_part = date_str.split()
                            day_str, month_str, year_str = date_part.split("/")
                            day = int(day_str)
                            month = int(month_str)
                            year = 2000 + int(year_str)  # 26 -> 2026

                            # Force hour/minute to 00:00 as per requirement
                            match_datetime = datetime(year, month, day, 0, 0, 0)
                        except (ValueError, IndexError) as e:
                            logger.debug(f"Failed to parse date '{date_str}' for {home_team} vs {away_team}: {e}")
                            continue

                        # Extract score from .prediresults (format: "X-Y" or "X:Y")
                        score_span = first_or_none(item.css("span.prediresults"))
                        if score_span is None:
                            logger.debug(f"No score found for {home_team} vs {away_team}")
                            continue

                        score_str = score_span.text.strip()  # e.g., "1-0", "2-1"
                        if not score_str:
                            continue

                        # Parse score - handle both "X-Y" and "X:Y" formats
                        score_match = re.match(r"^(\d+)[-:](\d+)$", score_str)
                        if not score_match:
                            logger.debug(f"Invalid score format '{score_str}' for {home_team} vs {away_team}")
                            continue

                        home_score = int(score_match.group(1))
                        away_score = int(score_match.group(2))

                        score = Score(FOOTBALL_SUPER_TIPS_NAME, float(home_score), float(away_score))

                        # Build match - no odds (contributes_odds=False), no league mapping needed
                        match = Match(
                            home_team=home_team,
                            away_team=away_team,
                            datetime=match_datetime.replace(hour=0, minute=0, second=0, microsecond=0),
                            predictions=[score],
                            odds=None,
                            league=None,  # No league mapping for footballsuper
                        )
                        self.add_match(match)

                    except Exception as e:
                        exception_event(
                            logger,
                            event="match.parse.failed",
                            reason_code="candidate_parse_failed",
                            message=f"Skipping footballsuper match on {url}: {e}",
                            source_key="footballsuper",
                            url=url,
                        )
                        continue

        except Exception as e:
            exception_event(
                logger,
                event="page.parse.failed",
                reason_code="page_parse_failed",
                message=f"Failed to parse footballsuper page {url}: {e}",
                source_key="footballsuper",
                url=url,
            )
