"""Match finder for predictz.com predictions (scrape-kit v0.4.0)."""

import re
from datetime import datetime

from scrape_kit import FetcherError, ScrapeMode, fetch, scrape
from scrape_kit.parse import parse

from bet_crawler.crawler_logging import exception_event, get_logger, log_event

logger = get_logger(__name__)

from bet_framework.core.leagues import *
from bet_framework.core.Match import *

from .BaseMatchFinder import BaseMatchFinder

PREDICTZ_URL = "https://www.predictz.com/"
PREDICTZ_NAME = "predictz"

TOP_LEAGUES = {
    "https://www.predictz.com/predictions/europe/champions-league/": CHAMPIONS_LEAGUE,
    "https://www.predictz.com/predictions/europe/europa-league/": EUROPA_LEAGUE,
    "https://www.predictz.com/predictions/europe/europa-conference-league/": CONFERENCE_LEAGUE,
    "https://www.predictz.com/predictions/england/premier-league/": PREMIER_LEAGUE,
    "https://www.predictz.com/predictions/italy/serie-a/": SERIE_A,
    "https://www.predictz.com/predictions/spain/la-liga/": LA_LIGA,
    "https://www.predictz.com/predictions/germany/bundesliga/": BUNDESLIGA,
    "https://www.predictz.com/predictions/france/ligue-1/": LIGUE_1,
    "https://www.predictz.com/predictions/belgium/first-division-a/": JUPILER_PRO_LEAGUE,
    "https://www.predictz.com/predictions/england/championship/": CHAMPIONSHIP,
    "https://www.predictz.com/predictions/portugal/primeira-liga/": LIGA_PORTUGAL,
    "https://www.predictz.com/predictions/brazil/serie-a/": SERIE_A_BRAZIL,
    "https://www.predictz.com/predictions/usa/major-league-soccer/": MLS,
    "https://www.predictz.com/predictions/netherlands/eredivisie/": EREDIVISIE,
    "https://www.predictz.com/predictions/denmark/superliga/": SUPERLIGA_DENMARK,
    "https://www.predictz.com/predictions/poland/ekstraklasa/": EKSTRAKLASA,
    "https://www.predictz.com/predictions/argentina/liga-profesional/": LIGA_PROFESIONAL,
    "https://www.predictz.com/predictions/japan/j-league/": J1_LEAGUE,
    "https://www.predictz.com/predictions/turkey/super-lig/": SUPER_LIG,
    "https://www.predictz.com/predictions/sweden/allsvenskan/": ALLSVENSKAN,
    "https://www.predictz.com/predictions/croatia/1-hnl/": HNL,
    "https://www.predictz.com/predictions/mexico/la-division/": LIGA_MX,
    "https://www.predictz.com/predictions/spain/segunda-division/": SEGUNDA_DIVISION,
    "https://www.predictz.com/predictions/norway/eliteserien/": ELITESERIEN,
    "https://www.predictz.com/predictions/austria/bundesliga/": BUNDESLIGA_AUSTRIA,
    "https://www.predictz.com/predictions/switzerland/super-league/": SUPER_LEAGUE_SWITZERLAND,
    "https://www.predictz.com/predictions/italy/serie-b/": SERIE_B,
    "https://www.predictz.com/predictions/germany/2-bundesliga/": BUNDESLIGA_2,
    "https://www.predictz.com/predictions/france/ligue-2/": LIGUE_2,
    "https://www.predictz.com/predictions/scotland/premiership/": SCOTTISH_PREMIERSHIP,
}


class PredictzFinder(BaseMatchFinder):
    """Scrapes predictz.com daily prediction listings using scrape_kit.parse."""

    def __init__(self, add_match_callback, **runtime_settings) -> None:
        """Wire the finder contract for predictz (see BaseMatchFinder)."""
        super().__init__(add_match_callback, **runtime_settings)

    def get_matches_urls(self):
        """Return predictz fixture URLs from league optgroups."""
        if self.top_leagues_only:
            return list(TOP_LEAGUES.keys())
        else:
            page = fetch(PREDICTZ_URL, stealthy_headers=False)
            sel = parse(page, url=PREDICTZ_URL)

            nav_select = sel.css(".dd.nav-select").first()
            if nav_select is None:
                log_event(
                    logger,
                    event="source.discovery.failed",
                    reason_code="nav_select_missing",
                    level=30,
                    message="Predictz nav-select container not found",
                    source_key="predictz",
                    url=PREDICTZ_URL,
                )
                return []

            league_urls = []
            optgroups = nav_select.css("optgroup")
            for optgroup in optgroups[3:]:
                for opt in optgroup.css("option"):
                    value = opt.attrib.get("value")
                    if value:
                        league_urls.append(value)

            logger.info(f"{len(league_urls)} leagues to scrape")
            return league_urls

    def get_matches(self, urls) -> None:
        """Scrape all predictz URLs and emit matches via callback."""
        if not urls:
            return
        parsed: set[str] = set()

        def _on_page(url, html) -> None:
            parsed.add(url)
            self._parse_page(url, html)

        try:
            scrape(urls, _on_page, mode=ScrapeMode.FAST, max_concurrency=self.max_concurrency)
        except FetcherError as exc:  # sample 403s must not hard-fail the crawler
            remaining = [u for u in urls if u not in parsed]
            log_event(
                logger,
                event="source.fetch.retry",
                outcome="warning",
                reason_code="fast_fetch_retry_stealth",
                level=30,
                message=f"Predictz FAST scrape had failures ({exc}); retrying {len(remaining)} URL(s) in STEALTH",
                source_key="predictz",
                attempt=1,
                max_attempts=2,
                error_type=type(exc).__name__,
                error_message=str(exc),
            )
            if remaining:
                try:
                    scrape(remaining, _on_page, mode=ScrapeMode.STEALTH, max_concurrency=1)
                except FetcherError as stealth_exc:
                    exception_event(
                        logger,
                        event="source.scrape.failed",
                        reason_code="stealth_retry_failed",
                        message=f"Predictz STEALTH retry failed: {stealth_exc}",
                        source_key="predictz",
                        urls=remaining,
                    )

    def _parse_page(self, url, html) -> None:
        """Parse one predictz league page and emit matches via callback."""
        try:
            sel = parse(html, url=url)

            if "This could be due to games currently in play" in sel.get():
                logger.info(f"No matches in {url}")
                return

            match_datetime = None
            for entry in sel.css(".pzcnth"):
                if entry.css("h2"):
                    date_str = entry.css("h2").first().text
                    clean = re.sub(r"(\d+)(st|nd|rd|th)", r"\1", date_str).replace(",", "")
                    # clean looks like "Monday 23 December 2035"
                    parts = clean.split()
                    _MONTHS = {
                        "January": 1, "February": 2, "March": 3, "April": 4,
                        "May": 5, "June": 6, "July": 7, "August": 8,
                        "September": 9, "October": 10, "November": 11, "December": 12,
                    }
                    match_datetime = datetime(
                        int(parts[3]), _MONTHS[parts[2]], int(parts[1])
                    ).replace(hour=0, minute=0, second=0, microsecond=0)
                else:
                    fixt = entry.css(".fixt").first()
                    if fixt is None:
                        continue
                    teams_text = fixt.text
                    home_team = teams_text.split(" vs ")[0]
                    away_team = teams_text.split(" vs ")[1]

                    td = entry.css("td").first()
                    score_text = td.text[-3:] if td else ""
                    scores = [
                        Score(
                            PREDICTZ_NAME,
                            int(score_text.split(":")[0]),
                            int(score_text.split(":")[1]),
                        )
                    ]

                    try:
                        odds_els = entry.css(".odds")
                        odds = Odds(
                            home=odds_els[0].text if len(odds_els) > 0 else None,
                            draw=odds_els[1].text if len(odds_els) > 1 else None,
                            away=odds_els[2].text if len(odds_els) > 2 else None,
                        )
                    except (AttributeError, IndexError) as exc:
                        log_event(
                            logger,
                            event="match.odds_unavailable",
                            outcome="warning",
                            reason_code="odds_cells_missing",
                            level=30,
                            message=f"Predictz odds unavailable for candidate on {url}: {exc}",
                            source_key="predictz",
                            url=url,
                            error_type=type(exc).__name__,
                            error_message=str(exc),
                        )
                        odds = None

                    league = TOP_LEAGUES.get(url) if self.top_leagues_only and url in TOP_LEAGUES else None
                    self.add_match(
                        Match(
                            home_team,
                            away_team,
                            match_datetime,
                            scores,
                            odds,
                            league=league,
                        )
                    )

        except Exception as e:
            exception_event(
                logger,
                event="source.page.failed",
                reason_code="page_parse_failed",
                message=f"Failed to parse Predictz page {url}: {e}",
                source_key="predictz",
                url=url,
            )
