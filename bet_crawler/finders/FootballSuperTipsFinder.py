"""Match finder for footballsuper.tips correct score predictions."""

from datetime import datetime, timedelta
import re

from bs4 import BeautifulSoup

from bet_crawler.crawler_logging import exception_event, get_logger, log_event

logger = get_logger(__name__)

from scrape_kit import ScrapeMode, fetch, scrape

from bet_framework.core.Match import *

from .BaseMatchFinder import BaseMatchFinder

FOOTBALL_SUPER_TIPS_BASE = "https://www.footballsuper.tips/"
FOOTBALL_SUPER_TIPS_NAME = "footballsupertips"

# Known correct score URLs - the main page is JavaScript-rendered so we use direct URLs
CORRECT_SCORE_URLS = [
    "https://www.footballsuper.tips/todays-correct-score-football-super-tips/",
    "https://www.footballsuper.tips/tomorrows-correct-score-football-super-tips/",
    "https://www.footballsuper.tips/weekends-correct-score-football-super-tips/",
]


class FootballSuperTipsFinder(BaseMatchFinder):
    """Scrapes footballsuper.tips correct score prediction pages for today, tomorrow, and weekend."""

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
        )

    def _parse_page(self, url, html) -> None:
        """Parse one correct score page and emit matches via callback."""
        try:
            soup = BeautifulSoup(html, "html.parser")

            # Find all league groups: <div class="group w-100">
            league_groups = soup.find_all("div", class_=re.compile(r"group\s+w-100"))
            
            if not league_groups:
                logger.info(f"No league groups found in {url}")
                return

            for group in league_groups:
                # Extract league name from <div class="panel-heading col-space"> > <strong class="cb-bold">
                league_name = None
                panel_heading = group.find("div", class_="panel-heading")
                if panel_heading:
                    league_strong = panel_heading.find("strong", class_="cb-bold")
                    if league_strong:
                        league_name = league_strong.get_text(strip=True)

                # Find all matches in this league: <div class="poolList"> > <a class="gamelink">
                pool_lists = group.find_all("div", class_="poolList")
                
                for pool in pool_lists:
                    try:
                        gamelink = pool.find("a", class_="gamelink")
                        if not gamelink:
                            continue

                        item = gamelink.find("div", class_="pool_list_item")
                        if not item:
                            continue

                        # Extract teams from .homedisp and .awaydisp
                        home_div = item.find("div", class_="homedisp")
                        away_div = item.find("div", class_="awaydisp")
                        
                        if not home_div or not away_div:
                            continue

                        home_team = home_div.get_text(strip=True)
                        away_team = away_div.get_text(strip=True)

                        if not home_team or not away_team:
                            continue

                        # Extract date from .datedisp (format: "DD/MM/YY HH:MM")
                        date_div = item.find("div", class_="datedisp")
                        if not date_div:
                            logger.debug(f"No date found for {home_team} vs {away_team}")
                            continue

                        date_str = date_div.get_text(strip=True)  # e.g., "23/12/26 17:30"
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
                        score_span = item.find("span", class_="prediresults")
                        if not score_span:
                            logger.debug(f"No score found for {home_team} vs {away_team}")
                            continue

                        score_str = score_span.get_text(strip=True)  # e.g., "1-0", "2-1"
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
                            datetime=match_datetime,
                            predictions=[score],
                            odds=None,
                            league=None,  # No league mapping for footballsupertips
                        )
                        self.add_match(match)

                    except Exception as e:
                        exception_event(
                            logger,
                            event="match.parse.failed",
                            reason_code="candidate_parse_failed",
                            message=f"Skipping footballsupertips match on {url}: {e}",
                            source_key="footballsupertips",
                            url=url,
                        )
                        continue

        except Exception as e:
            exception_event(
                logger,
                event="page.parse.failed",
                reason_code="page_parse_failed",
                message=f"Failed to parse footballsupertips page {url}: {e}",
                source_key="footballsupertips",
                url=url,
            )