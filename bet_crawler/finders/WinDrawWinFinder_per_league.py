"""Match finder for windrawwin.com league pages (fast plain-HTTP fetch, scrape-kit v0.4.0)."""

import re
from datetime import datetime

from scrape_kit import ScrapeMode, fetch, scrape
from scrape_kit.parse import parse

from bet_crawler.crawler_logging import exception_event, get_logger

logger = get_logger(__name__)

from bet_framework.core.leagues import *
from bet_framework.core.Match import *

from .BaseMatchFinder import BaseMatchFinder
from ._parse_utils import desc_text, first_or_none

WINDRAWWIN_NAME = "windrawwin"
WINDRAWWIN_URL = "https://www.windrawwin.com/predictions/"

TOP_LEAGUES = {
    "https://www.windrawwin.com/tips/champions-league/": CHAMPIONS_LEAGUE,
    "https://www.windrawwin.com/tips/europa-league/": EUROPA_LEAGUE,
    "https://www.windrawwin.com/tips/europa-conference-league/": CONFERENCE_LEAGUE,
    "https://www.windrawwin.com/tips/england-premier-league/": PREMIER_LEAGUE,
    "https://www.windrawwin.com/tips/italy-serie-a/": SERIE_A,
    "https://www.windrawwin.com/tips/spain-la-liga/": LA_LIGA,
    "https://www.windrawwin.com/tips/germany-bundesliga/": BUNDESLIGA,
    "https://www.windrawwin.com/tips/france-ligue-1/": LIGUE_1,
    "https://www.windrawwin.com/tips/belgium-first-division-a/": JUPILER_PRO_LEAGUE,
    "https://www.windrawwin.com/tips/england-championship/": CHAMPIONSHIP,
    "https://www.windrawwin.com/tips/portugal-primeira-liga/": LIGA_PORTUGAL,
    "https://www.windrawwin.com/tips/brazil-serie-a/": SERIE_A_BRAZIL,
    "https://www.windrawwin.com/tips/usa-major-league-soccer/": MLS,
    "https://www.windrawwin.com/tips/netherlands-eredivisie/": EREDIVISIE,
    "https://www.windrawwin.com/tips/denmark-superliga/": SUPERLIGA_DENMARK,
    "https://www.windrawwin.com/tips/poland-ekstraklasa/": EKSTRAKLASA,
    "https://www.windrawwin.com/tips/argentina-liga-profesional/": LIGA_PROFESIONAL,
    "https://www.windrawwin.com/tips/japan-j-league/": J1_LEAGUE,
    "https://www.windrawwin.com/tips/turkey-super-lig/": SUPER_LIG,
    "https://www.windrawwin.com/tips/sweden-allsvenskan/": ALLSVENSKAN,
    "https://www.windrawwin.com/tips/croatia-1-hnl/": HNL,
    "https://www.windrawwin.com/tips/mexico-liga-mx/": LIGA_MX,
    "https://www.windrawwin.com/tips/spain-segunda-division/": SEGUNDA_DIVISION,
    "https://www.windrawwin.com/tips/norway-eliteserien/": ELITESERIEN,
    "https://www.windrawwin.com/tips/austria-bundesliga/": BUNDESLIGA_AUSTRIA,
    "https://www.windrawwin.com/tips/switzerland-super-league/": SUPER_LEAGUE_SWITZERLAND,
    "https://www.windrawwin.com/tips/italy-serie-b/": SERIE_B,
    "https://www.windrawwin.com/tips/germany-2-bundesliga/": BUNDESLIGA_2,
    "https://www.windrawwin.com/tips/france-ligue-2/": LIGUE_2,
    "https://www.windrawwin.com/tips/scotland-premiership/": SCOTTISH_PREMIERSHIP,
}


class WinDrawWinFinder_per_league(BaseMatchFinder):
    """Scrapes windrawwin league prediction listings via fast plain-HTTP fetch."""

    def __init__(self, add_match_callback, **runtime_settings) -> None:
        """Wire the finder contract (see BaseMatchFinder)."""
        super().__init__(add_match_callback, **runtime_settings)

    def get_matches_urls(self):
        """Return windrawwin league listing URLs."""
        if self.top_leagues_only:
            return list(TOP_LEAGUES.keys())
        page = fetch(WINDRAWWIN_URL, stealthy_headers=True)
        sel = parse(page, url=WINDRAWWIN_URL)

        widetable = first_or_none(sel.css("div.widetable"))
        if widetable is None:
            logger.info("No widetable found on WindDrawWin predictions page")
            return []

        all_trs = widetable.css("tr")
        start = 0
        for i, r in enumerate(all_trs):
            if "European Leagues" in desc_text(r):
                start = i + 1
                break

        league_urls = []
        for tr in all_trs[start:]:
            anchors = tr.css("a")
            if anchors:
                href = anchors[-1].attrib.get("href")
                if href:
                    league_urls.append(href)

        logger.info(f"Found {len(league_urls)} leagues to scrape")
        return league_urls

    def get_matches(self, urls) -> None:
        """Scrape all windrawwin league URLs and emit matches via callback."""
        if not urls:
            return
        scrape(
            urls,
            self._parse_page_with_log_context,
            mode=ScrapeMode.FAST,
            max_concurrency=self.max_concurrency,
            retry_hook=self._quality_gate,
            max_retries=1,
        )

    def _quality_gate(self, url: str, html: str) -> str | None:
        """Reject pages missing the matches table."""
        sel = parse(html, url=url)
        if not sel.css("div.wdwtablest"):
            return "missing-matches-table"
        return None

    def _parse_page(self, url, html) -> None:
        """Parse one windrawwin league page and emit matches via callback."""
        try:
            sel = parse(html, url=url)

            matches_div = first_or_none(sel.css("div.wdwtablest.mb30"))
            if matches_div is None:
                logger.info(f"SKIPPED [{url}]: No matches")
                return

            current_date = None
            # Direct children of the container, skipping the first two <b> placeholders
            # (mirrors BeautifulSoup's ``matches_div.contents[2:]``).
            for match_div in matches_div.xpath("./*")[2:]:
                try:
                    classes = match_div.attrib.get("class", "")
                    if "wttrdt" in classes.split():
                        date_str = re.sub(r"(?<=\d)(st|nd|rd|th)", "", desc_text(match_div))
                        date_str = date_str.replace("Today, ", "").replace("Tomorrow, ", "")
                        current_date = datetime.strptime(date_str, "%A, %B %d, %Y").replace(
                            hour=0, minute=0, second=0, microsecond=0
                        )
                        continue

                    inner = match_div.xpath("./*")[:-1]
                    if len(inner) < 3:
                        continue
                    # Teams were nested one level further: inner[0].find("div").get_text()
                    home_team = desc_text(first_or_none(inner[0].css("div")))
                    away_team = desc_text(first_or_none(inner[1].css("div")))

                    score_text = desc_text(inner[-1])
                    home = float(score_text.split("-")[0])
                    away = float(score_text.split("-")[1])
                    predictions = [Score(WINDRAWWIN_NAME, home, away)]

                    mo_tag = first_or_none(match_div.css("div.wtmo"))
                    ou_tag = first_or_none(match_div.css("div.wtou"))
                    bt_tag = first_or_none(match_div.css("div.wtbt"))

                    def _child_text(tag, idx):
                        if tag is None:
                            return None
                        kids = tag.xpath("./*")
                        return kids[idx].text.strip() if idx < len(kids) else None

                    odds = Odds(
                        home=_child_text(mo_tag, 1) if mo_tag else None,
                        draw=_child_text(mo_tag, 2) if mo_tag else None,
                        away=_child_text(mo_tag, 3) if mo_tag else None,
                        over_25=_child_text(ou_tag, 1) if ou_tag else None,
                        under_25=_child_text(ou_tag, 2) if ou_tag else None,
                        btts_yes=_child_text(bt_tag, 1) if bt_tag else None,
                        btts_no=_child_text(bt_tag, 2) if bt_tag else None,
                    )

                    league = TOP_LEAGUES.get(url) if self.top_leagues_only and url in TOP_LEAGUES else None
                    self.add_match(
                        Match(
                            home_team,
                            away_team,
                            current_date,
                            predictions,
                            odds,
                            league=league,
                        )
                    )

                except Exception as e:
                    exception_event(
                        logger,
                        event="match.parse.failed",
                        reason_code="candidate_parse_failed",
                        message=f"Skipping malformed WinDrawWin candidate on {url}: {e}",
                        source_key="windrawwin",
                        url=url,
                    )

        except Exception as e:
            exception_event(
                logger,
                event="source.page.failed",
                reason_code="page_parse_failed",
                message=f"Failed to parse WinDrawWin league page {url}: {e}",
                source_key="windrawwin",
                url=url,
            )
