"""Match finder for soccervital.com predictions."""

import re
from datetime import datetime, timedelta

from bs4 import BeautifulSoup

from bet_crawler.crawler_logging import exception_event, get_logger

logger = get_logger(__name__)

from scrape_kit import ScrapeMode, fetch, scrape

from bet_framework.core.leagues import *
from bet_framework.core.Match import *

from .BaseMatchFinder import BaseMatchFinder

SOCCERVITAL_URL = "https://www.soccervital.com/"
SOCCERVITAL_NAME = "soccervital"

TOP_LEAGUES = {
    "https://www.soccervital.com/table-england-premier-league-soccer-results-and-prediction.html": PREMIER_LEAGUE,
    "https://www.soccervital.com/table-spain-la-liga-soccer-results-and-prediction.html": LA_LIGA,
    "https://www.soccervital.com/table-germany-bundesliga-soccer-results-and-prediction.html": BUNDESLIGA,
    "https://www.soccervital.com/table-italy-serie-a-soccer-results-and-prediction.html": SERIE_A,
    "https://www.soccervital.com/table-france-ligue-1-soccer-results-and-prediction.html": LIGUE_1,
    "https://www.soccervital.com/table-uefa-champions-league-soccer-results-and-prediction.html": CHAMPIONS_LEAGUE,
    "https://www.soccervital.com/table-netherlands-eredivisie-soccer-results-and-prediction.html": EREDIVISIE,
    "https://www.soccervital.com/table-portugal-primeira-liga-soccer-results-and-prediction.html": LIGA_PORTUGAL,
    "https://www.soccervital.com/table-scotland-premiership-soccer-results-and-prediction.html": SCOTTISH_PREMIERSHIP,
    "https://www.soccervital.com/table-argentina-liga-profesional-argentina-soccer-results-and-prediction.html": LIGA_PROFESIONAL,
    "https://www.soccervital.com/table-austria-bundesliga-soccer-results-and-prediction.html": BUNDESLIGA_AUSTRIA,
    "https://www.soccervital.com/table-belgium-jupiler-pro-league-soccer-results-and-prediction.html": JUPILER_PRO_LEAGUE,
    "https://www.soccervital.com/table-croatia-hnl-soccer-results-and-prediction.html": HNL,
    "https://www.soccervital.com/table-denmark-superliga-soccer-results-and-prediction.html": SUPERLIGA_DENMARK,
    "https://www.soccervital.com/table-mexico-liga-mx-soccer-results-and-prediction.html": LIGA_MX,
    "https://www.soccervital.com/table-norway-eliteserien-soccer-results-and-prediction.html": ELITESERIEN,
    "https://www.soccervital.com/table-poland-ekstraklasa-soccer-results-and-prediction.html": EKSTRAKLASA,
    "https://www.soccervital.com/table-sweden-allsvenskan-soccer-results-and-prediction.html": ALLSVENSKAN,
    "https://www.soccervital.com/table-switzerland-super-league-soccer-results-and-prediction.html": SUPER_LEAGUE_SWITZERLAND,
    "https://www.soccervital.com/table-turkey-s%C3%BCper-lig-soccer-results-and-prediction.html": SUPER_LIG,
    "https://www.soccervital.com/table-usa-major-league-soccer-soccer-results-and-prediction.html": MLS,
}


class SoccervitalFinder(BaseMatchFinder):
    """Scrapes soccervital.com league prediction pages."""

    def __init__(self, add_match_callback, **runtime_settings) -> None:
        """Wire the finder contract (see BaseMatchFinder)."""
        super().__init__(add_match_callback, **runtime_settings)

    def get_matches_urls(self):
        """Return soccervital league URLs from TOP_LEAGUES or all discovered leagues."""
        if self.top_leagues_only:
            return list(TOP_LEAGUES.keys())
        else:
            html = fetch(SOCCERVITAL_URL, stealthy_headers=False)
            soup = BeautifulSoup(html, "html.parser")

            league_urls = []
            # Sidebar has three sections: Top Leagues, Good Leagues, Others in col3
            # Links are absolute URLs (https://www.soccervital.com/table-...)
            for container_id in ["col3", "navcontainer"]:
                container = soup.find(id=container_id)
                if container:
                    for a in container.find_all("a", href=True):
                        href = a["href"]
                        if "table-" in href and href.endswith("-soccer-results-and-prediction.html"):
                            # Already absolute URL
                            if href not in league_urls:
                                league_urls.append(href)

            logger.info(f"{len(league_urls)} leagues to scrape")
            return league_urls

    def get_matches(self, urls) -> None:
        """Scrape all soccervital URLs and emit matches via callback."""
        scrape(
            urls,
            self._parse_page_with_log_context,
            mode=ScrapeMode.FAST,
            max_concurrency=self.max_concurrency,
        )

    def _parse_page(self, url, html) -> None:
        """Parse one soccervital league page and emit matches via callback."""
        try:
            soup = BeautifulSoup(html, "html.parser")

            # Find "Upcoming Predictions" h2 and the table.main immediately after it
            upcoming_h2 = soup.find("h2", string="Upcoming Predictions")
            if not upcoming_h2:
                logger.info(f"No 'Upcoming Predictions' section in {url}")
                return

            table = upcoming_h2.find_next("table", class_="main")
            if not table:
                logger.info(f"No predictions table after 'Upcoming Predictions' in {url}")
                return

            tbody = table.find("tbody")
            if not tbody:
                return

            # League mapping (for top_leagues_only)
            league = TOP_LEAGUES.get(url) if self.top_leagues_only and url in TOP_LEAGUES else None

            # Each match is a <tr class="twom"> possibly followed by <tr class="blueyellow"> (confidence)
            # Some rows are empty/ads - we only process rows that have a .hometeam div
            rows = tbody.find_all("tr", class_="twom")

            for row in rows:
                try:
                    # Must have home team cell
                    home_cell = row.find("td", class_="home")
                    if not home_cell:
                        continue

                    hometeam_div = home_cell.find("div", class_="hometeam")
                    away_cell = row.find("td", class_="away")
                    awayteam_div = away_cell.find("div", class_="awayteam") if away_cell else None

                    if not hometeam_div or not awayteam_div:
                        continue

                    home_team = hometeam_div.get_text(strip=True)
                    away_team = awayteam_div.get_text(strip=True)

                    # Date: from <a class="timegame"> in first td
                    date_td = row.find("td")
                    timegame_a = date_td.find("a", class_="timegame") if date_td else None
                    if not timegame_a:
                        continue

                    date_str = timegame_a.get_text(strip=True)  # e.g., "24 Dec"
                    if not date_str:
                        continue

                    # Parse "DD Mon" format, infer year like ScorePredictorFinder
                    try:
                        day_str, mon_str = date_str.split()
                        day = int(day_str)
                        # Month abbreviation to number
                        mon_map = {
                            "Jan": 1,
                            "Feb": 2,
                            "Mar": 3,
                            "Apr": 4,
                            "May": 5,
                            "Jun": 6,
                            "Jul": 7,
                            "Aug": 8,
                            "Sep": 9,
                            "Oct": 10,
                            "Nov": 11,
                            "Dec": 12,
                        }
                        month = mon_map.get(mon_str[:3].title())
                        if not month:
                            continue
                    except (ValueError, IndexError):
                        continue

                    # Year inference (same logic as ScorePredictorFinder)
                    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
                    candidate = datetime(today.year, month, day)
                    if candidate - today > timedelta(days=300):
                        candidate = candidate.replace(year=today.year - 1)
                    elif today - candidate > timedelta(days=300):
                        candidate = candidate.replace(year=today.year + 1)

                    # Score tip: last center32 cell that matches \d+:\d+
                    score = None
                    center_cells = row.find_all("td", class_="center32")
                    for cell in reversed(center_cells):
                        txt = cell.get_text(strip=True)
                        if re.match(r"^\d+:\d+$", txt):
                            home_s, away_s = map(int, txt.split(":"))
                            score = Score(SOCCERVITAL_NAME, float(home_s), float(away_s))
                            break

                    if not score:
                        logger.debug(f"No valid score found for {home_team} vs {away_team} on {url}")
                        continue

                    # Build match - no odds (contributes_odds=False)
                    match = Match(
                        home_team=home_team,
                        away_team=away_team,
                        datetime=candidate.replace(hour=0, minute=0, second=0, microsecond=0),
                        predictions=[score],
                        odds=None,
                        league=league,
                    )
                    self.add_match(match)

                except Exception as e:
                    exception_event(
                        logger,
                        event="match.parse.failed",
                        reason_code="candidate_parse_failed",
                        message=f"Skipping Soccervital match on {url}: {e}",
                        source_key="soccervital",
                        url=url,
                    )
                    continue

        except Exception as e:
            exception_event(
                logger,
                event="source.page.failed",
                reason_code="page_parse_failed",
                message=f"Failed to parse Soccervital page {url}: {e}",
                source_key="soccervital",
                url=url,
            )
