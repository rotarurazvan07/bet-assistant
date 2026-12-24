"""Match finder for windrawwin.com per-match pages."""

from bet_crawler.crawler_logging import exception_event, get_logger, log_event

logger = get_logger(__name__)

import json
import random
import time
from datetime import datetime

from bs4 import BeautifulSoup
from scrape_kit import browser, fetch

from bet_framework.core.Match import *
from bet_framework.markets.catalog import MARKET_BY_KEY

from .BaseMatchFinder import _BROWSER_TIMEOUT_MS, BaseMatchFinder

WINDRAWWIN_NAME = "windrawwin"
WINDRAWWIN_URL = "https://www.windrawwin.com/predictions/"


class WinDrawWinFinder_per_match(BaseMatchFinder):
    """Scrapes windrawwin per-match prediction pages."""

    def __init__(self, add_match_callback, **runtime_settings) -> None:
        """Wire the finder contract (see BaseMatchFinder)."""
        super().__init__(add_match_callback, **runtime_settings)

    def get_matches_urls(self):
        """Return windrawwin match listing URLs."""
        page = fetch(WINDRAWWIN_URL, stealthy_headers=True)
        soup = BeautifulSoup(page, "html.parser")

        all_trs = soup.find("div", class_="widetable").find_all("tr")
        start = next(i for i, r in enumerate(all_trs) if "European Leagues" in r.text) + 1
        league_urls = []
        for tr in all_trs[start:]:
            anchors = tr.find_all("a")
            if anchors:
                league_urls.append(anchors[-1]["href"])

        logger.info(f"Found {len(league_urls)} leagues to scrape")
        matches_urls = []
        for url in league_urls:
            page = fetch(url, stealthy_headers=True)
            soup = BeautifulSoup(page, "html.parser")
            fixtures = soup.find_all("div", class_="wtfixt")
            for fixture in fixtures:
                match_url = fixture.find("a").get("href")
                matches_urls.append(match_url)

        logger.info(f"Found {len(matches_urls)} matches to scrape")
        return matches_urls

    def get_matches(self, urls) -> None:
        """Scrape all windrawwin match URLs and emit matches via callback."""
        with browser(
            solve_cloudflare=True,
            interactive=True,
            disable_resources=False,
            headless=False,
        ) as session:
            for url in urls:
                html = None
                last_error = None
                for attempt in range(3):
                    try:
                        html = (
                            session.session.fetch(url, wait_until="domcontentloaded", timeout=_BROWSER_TIMEOUT_MS).html_content
                            or ""
                        )
                        break
                    except Exception as e:
                        last_error = e
                        wait = 5 * (attempt + 1) * random.uniform(0.5, 1.5)
                        logger.warning("Retry %d/3 for %s: %s — waiting %.0fs", attempt + 1, url, e, wait)
                        time.sleep(wait)
                if html is None:
                    exception_event(
                        logger,
                        event="source.fetch.retry",
                        reason_code="fetch_retry_failed",
                        message=f"Skipping windrawwin page {url}: still blocked after browser fetch: {last_error}",
                        source_key=WINDRAWWIN_NAME,
                        url=url,
                    )
                    continue
                self._parse_page_with_log_context(url, html)

    def _parse_page(self, url, html) -> None:
        """Parse one windrawwin match page and emit matches via callback."""
        try:
            soup = BeautifulSoup(html, "html.parser")
            if "Voting Is Now Closed" in html:
                log_event(
                    logger,
                    event="match.skipped",
                    outcome="warning",
                    reason_code="voting_closed",
                    level=30,
                    message=f"Skipping WinDrawWin match because voting is closed: {url}",
                    source_key="windrawwin",
                    url=url,
                )
                return
            # Extract teams
            home_team, away_team = "Unknown", "Unknown"
            h1 = soup.find("h1", class_="h1sm")
            teams_text = h1.get_text().strip().split(" v ") if h1 else []
            home_team = teams_text[0].strip()
            away_team = teams_text[1].strip()

            start_date = next(
                (
                    json.loads(s.string)["startDate"]
                    for s in soup.find_all("script", type="application/ld+json")
                    if s.string and "SportsEvent" in s.string and "startDate" in s.string
                ),
                None,
            )
            date_time = datetime.strptime(start_date, "%Y-%m-%dT%H:%M:%S%z").replace(
                tzinfo=None, hour=0, minute=0, second=0, microsecond=0
            )

            # Extract predictions from feature tip
            score_text = soup.find("div", class_="featurescore").get_text().strip()
            home_score = float(score_text.split("-")[0].strip())
            away_score = float(score_text.split("-")[1].strip())
            predictions = [Score(WINDRAWWIN_NAME, home_score, away_score)]

            # Extract odds
            market_map = {
                "MATCH WINNER": ["home", "draw", "away"],
                "BOTH TEAMS TO SCORE": [
                    MARKET_BY_KEY["btts_yes"].key,
                    MARKET_BY_KEY["btts_no"].key,
                ],
                "OVER/UNDER 2.5 GOALS": ["over_25", "under_25"],
                "OVER/UNDER 1.5 GOALS": ["over_15", "under_15"],
            }

            # 2. Collect data into a dictionary first
            odds_data = {}

            for header_text, attr_names in market_map.items():
                div = soup.find("div", class_="feature2", string=header_text)
                if div:
                    parent = div.find_parent("div", class_="compareoddswrapper")
                    links = parent.find_all("a", class_="btnstsm")
                    if len(links) == len(attr_names):
                        for i, attr in enumerate(attr_names):
                            try:
                                odds_data[attr] = float(links[i].get_text(strip=True))
                            except (ValueError, TypeError) as exc:
                                log_event(
                                    logger,
                                    event="match.odds_field_unavailable",
                                    outcome="warning",
                                    reason_code="odds_value_invalid",
                                    level=30,
                                    message=f"Could not parse WinDrawWin odds field {attr} in {url}: {exc}",
                                    source_key="windrawwin",
                                    url=url,
                                    error_type=type(exc).__name__,
                                    error_message=str(exc),
                                )
                                continue

            # 3. Create the object in "one shot" if we found any data
            # We unpack odds_data into the constructor; missing fields will use dataclass defaults
            odds = Odds(**odds_data) if odds_data else None

            # Create the Match object
            match = Match(
                home_team=home_team,
                away_team=away_team,
                datetime=date_time,
                predictions=predictions,
                odds=odds,
            )

            self.add_match(match)

        except Exception as e:
            exception_event(
                logger,
                event="source.page.failed",
                reason_code="page_parse_failed",
                message=f"Failed to parse WinDrawWin match page {url}: {e}",
                source_key="windrawwin",
                url=url,
            )
