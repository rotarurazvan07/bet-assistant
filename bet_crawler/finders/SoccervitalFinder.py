"""Match finder for soccervital.com predictions (scrape-kit v0.4.0)."""

import re
from datetime import datetime, timedelta

from scrape_kit import ScrapeMode, fetch, scrape
from scrape_kit.parse import parse

from bet_crawler.crawler_logging import exception_event, get_logger

logger = get_logger(__name__)

from bet_framework.core.leagues import *
from bet_framework.core.Match import *

from ._parse_utils import first_or_none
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
    """Scrapes soccervital.com league prediction pages using scrape_kit.parse."""

    def __init__(self, add_match_callback, **runtime_settings) -> None:
        """Wire the finder contract (see BaseMatchFinder)."""
        super().__init__(add_match_callback, **runtime_settings)

    def get_matches_urls(self):
        """Return soccervital league URLs from TOP_LEAGUES or all discovered leagues."""
        if self.top_leagues_only:
            return list(TOP_LEAGUES.keys())
        else:
            html = fetch(SOCCERVITAL_URL, stealthy_headers=False)
            sel = parse(html, url=SOCCERVITAL_URL)

            league_urls = []
            # Find links matching table-*.soccer-results-and-prediction.html
            for a in sel.css("a[href]"):
                href = a.attrib.get("href", "")
                if "table-" in href and href.endswith("-soccer-results-and-prediction.html"):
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
            retry_hook=self._quality_gate,
            max_retries=1,
        )

    def _quality_gate(self, url: str, html: str) -> str | None:
        """Reject pages missing the upcoming predictions table."""
        sel = parse(html, url=url)
        if not sel.css("table.main"):
            return "missing-predictions-table"
        return None

    def _parse_page(self, url, html) -> None:
        """Parse one soccervital league page and emit matches via callback."""
        try:
            sel = parse(html, url=url)

            upcoming_h2 = None
            for h2 in sel.css("h2"):
                if h2.text.strip() == "Upcoming Predictions":
                    upcoming_h2 = h2
                    break
            if upcoming_h2 is None:
                logger.info(f"No 'Upcoming Predictions' section in {url}")
                return

            table = first_or_none(sel.css("table.main"))
            if table is None:
                logger.info(f"No predictions table after 'Upcoming Predictions' in {url}")
                return

            tbody = first_or_none(table.css("tbody"))
            if tbody is None:
                return

            league = TOP_LEAGUES.get(url) if self.top_leagues_only and url in TOP_LEAGUES else None

            rows = tbody.css("tr.twom")
            for row in rows:
                try:
                    home_cell = first_or_none(row.css("td.home"))
                    if home_cell is None:
                        continue
                    hometeam_div = first_or_none(home_cell.css("div.hometeam"))
                    away_cell = first_or_none(row.css("td.away"))
                    awayteam_div = first_or_none(away_cell.css("div.awayteam")) if away_cell else None

                    if hometeam_div is None or awayteam_div is None:
                        continue

                    home_team = hometeam_div.text.strip()
                    away_team = awayteam_div.text.strip()

                    date_td = first_or_none(row.css("td"))
                    timegame_a = first_or_none(date_td.css("a.timegame")) if date_td else None
                    if timegame_a is None:
                        continue

                    date_str = timegame_a.text.strip()
                    if not date_str:
                        continue

                    day_str, mon_str = date_str.split()
                    day = int(day_str)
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

                    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
                    candidate = datetime(today.year, month, day)
                    if candidate - today > timedelta(days=300):
                        candidate = candidate.replace(year=today.year - 1)
                    elif today - candidate > timedelta(days=300):
                        candidate = candidate.replace(year=today.year + 1)

                    score = None
                    center_cells = row.css("td.center32")
                    for cell in reversed(center_cells):
                        txt = cell.text.strip()
                        if re.match(r"^\d+[-:]\d+$", txt):
                            home_s, away_s = map(float, re.split(r"[-:]", txt))
                            score = Score(SOCCERVITAL_NAME, home_s, away_s)
                            break

                    if not score:
                        logger.debug(f"No valid score found for {home_team} vs {away_team} on {url}")
                        continue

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
