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

        widetable = sel.css("div.widetable").first()
        if widetable is None:
            logger.info("No widetable found on WindDrawWin predictions page")
            return []

        all_trs = widetable.css("tr")
        start = 0
        for i, r in enumerate(all_trs):
            if "European Leagues" in r.text:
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

            matches_div = sel.css("div.wdwtablest.mb30").first()
            if matches_div is None:
                logger.info(f"SKIPPED [{url}]: No matches")
                return

            current_date = None
            children = matches_div.css("*")
            # Skip the first two wrapper divs
            for match_div in children[2:]:
                try:
                    classes = match_div.attrib.get("class", "")
                    if "wttrdt" in classes.split():
                        date_str = re.sub(r"(?<=\d)(st|nd|rd|th)", "", match_div.text)
                        date_str = date_str.replace("Today, ", "").replace("Tomorrow, ", "")
                        # "Monday, 23 December 2035" -> parse manually (locale-safe)
                        clean = date_str.replace(",", "").strip()
                        parts = clean.split()
                        _MONTHS = {
                            "January": 1, "February": 2, "March": 3, "April": 4,
                            "May": 5, "June": 6, "July": 7, "August": 8,
                            "September": 9, "October": 10, "November": 11, "December": 12,
                        }
                        current_date = datetime(
                            int(parts[3]), _MONTHS[parts[2]], int(parts[1])
                        ).replace(hour=0, minute=0, second=0, microsecond=0)
                        continue

                    inner = match_div.css("div")
                    # Find divs whose text is exactly two capitalized words (team names),
                    # keeping only the first occurrence of each unique text to avoid
                    # counting nested divs twice.
                    seen_texts = set()
                    team_divs = []
                    for div in inner:
                        t = div.text.strip()
                        if re.match(r"^[A-Z][a-z]+ [A-Z][a-z]+$", t) and t not in seen_texts:
                            seen_texts.add(t)
                            team_divs.append(div)
                    if len(team_divs) < 2:
                        continue
                    home_team = team_divs[0].text.strip()
                    away_team = team_divs[1].text.strip()

                    # Find the score div (contains \d+-\d+ pattern)
                    score_text = ""
                    for div in inner:
                        t = div.text.strip()
                        if re.match(r"^\d+[-:]\d+$", t):
                            score_text = t
                            break
                    home = float(score_text.split("-")[0])
                    away = float(score_text.split("-")[1])
                    predictions = [Score(WINDRAWWIN_NAME, home, away)]

                    # Extract odds from span elements inside market divs
                    odds = None
                    mo_tag = match_div.css("div.wtmo").first()
                    if mo_tag is not None:
                        mo_spans = mo_tag.css("span")
                        if len(mo_spans) >= 4:
                            odds = Odds(
                                home=mo_spans[1].text.strip(),
                                draw=mo_spans[2].text.strip(),
                                away=mo_spans[3].text.strip(),
                            )
                    ou_tag = match_div.css("div.wtou").first()
                    if ou_tag is not None:
                        ou_spans = ou_tag.css("span")
                        if len(ou_spans) >= 4 and odds is not None:
                            odds.over_25 = ou_spans[1].text.strip()
                            odds.under_25 = ou_spans[2].text.strip()
                    bt_tag = match_div.css("div.wtbt").first()
                    if bt_tag is not None:
                        bt_spans = bt_tag.css("span")
                        if len(bt_spans) >= 4 and odds is not None:
                            odds.btts_yes = bt_spans[1].text.strip()
                            odds.btts_no = bt_spans[2].text.strip()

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
