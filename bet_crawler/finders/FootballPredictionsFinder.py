"""Match finder for footballpredictions daily tips (scrape-kit v0.4.0)."""

from bet_crawler.crawler_logging import exception_event, get_logger

logger = get_logger(__name__)

import re
from datetime import datetime

from scrape_kit import ScrapeMode, scrape
from scrape_kit.parse import parse

from bet_framework.core.leagues import *
from bet_framework.core.Match import *

from .BaseMatchFinder import BaseMatchFinder
from ._parse_utils import desc_text, first_or_none

FOOTBALLPREDICTIONS_URL = "https://footballpredictions.com/"
FOOTBALLPREDICTIONS_NAME = "footballpredictions"

TOP_LEAGUES = {
    "https://footballpredictions.com/footballpredictions/championsleaguepredictions/": CHAMPIONS_LEAGUE,
    "https://footballpredictions.com/footballpredictions/europaleaguepredictions/": EUROPA_LEAGUE,
    "https://footballpredictions.com/footballpredictions/europa-conference-league-predictions/": CONFERENCE_LEAGUE,
    "https://footballpredictions.com/footballpredictions/premierleaguepredictions/": PREMIER_LEAGUE,
    "https://footballpredictions.com/footballpredictions/serieapredictions/": SERIE_A,
    "https://footballpredictions.com/footballpredictions/primeradivisionpredictions/": LA_LIGA,
    "https://footballpredictions.com/footballpredictions/bundesligapredictions/": BUNDESLIGA,
    "https://footballpredictions.com/footballpredictions/ligue1predictions/": LIGUE_1,
    "https://footballpredictions.com/footballpredictions/belgium-pro-league-predictions/": JUPILER_PRO_LEAGUE,
    "https://footballpredictions.com/footballpredictions/championshippredictions/": CHAMPIONSHIP,
    "https://footballpredictions.com/footballpredictions/portugal-primeira-liga-predictions/": LIGA_PORTUGAL,
    "https://footballpredictions.com/footballpredictions/mlspredictions/": MLS,
    "https://footballpredictions.com/footballpredictions/netherlands-eredivisie-predictions/": EREDIVISIE,
    "https://footballpredictions.com/footballpredictions/sweden-allsvenskan-predictions/": ALLSVENSKAN,
    "https://footballpredictions.com/footballpredictions/segunda-division-predictions/": SEGUNDA_DIVISION,
    "https://footballpredictions.com/footballpredictions/norway-eliteserien-predictions/": ELITESERIEN,
    "https://footballpredictions.com/footballpredictions/serie-b-predictions/": SERIE_B,
    "https://footballpredictions.com/footballpredictions/bundesliga-2-predictions/": BUNDESLIGA_2,
    "https://footballpredictions.com/footballpredictions/scottish-premiership-predictions/": SCOTTISH_PREMIERSHIP,
}


class FootballPredictionsFinder(BaseMatchFinder):
    """Scrapes footballpredictions prediction listings using scrape_kit.parse."""

    def __init__(self, add_match_callback, **runtime_settings) -> None:
        """Wire the finder contract (see BaseMatchFinder)."""
        super().__init__(add_match_callback, **runtime_settings)

    def get_matches_urls(self):
        """Return footballpredictions listing URLs."""
        return list(TOP_LEAGUES.keys())

    def get_matches(self, urls) -> None:
        """Scrape all footballpredictions URLs and emit matches via callback."""
        scrape(
            urls,
            self._parse_page_with_log_context,
            mode=ScrapeMode.FAST,
            max_concurrency=self.max_concurrency,
            retry_hook=self._quality_gate,
            max_retries=1,
        )

    def _quality_gate(self, url: str, html: str) -> str | None:
        """Reject pages missing the match-card container so they get a retry pass."""
        sel = parse(html, url=url)
        if not sel.css("div.fp-hub-card-match"):
            return "missing-match-cards"
        return None

    def _parse_page(self, url, html) -> None:
        """Parse one footballpredictions page and emit matches via callback."""
        try:
            sel = parse(html, url=url)
            cards = sel.css("div.fp-hub-card-match")
            logger.info(f"Found {len(cards)} matches to scan")

            for card in cards:
                try:
                    # --- Team names ---
                    teams = card.css("span.fp-hub-card-name")
                    if len(teams) < 2:
                        continue
                    home_team = teams.first().text.strip()
                    away_team = teams.last().text.strip()

                    # --- Date and time ---
                    time_tag = first_or_none(card.css("time.fp-hub-card-when"))
                    if time_tag is None:
                        continue
                    match_date_str = time_tag.attrib.get("datetime", "")  # e.g. "2026-12-26T12:30:00+00:00"
                    match_date = datetime.fromisoformat(match_date_str).replace(
                        hour=0, minute=0, second=0, microsecond=0, tzinfo=None
                    )

                    # --- Prediction ---
                    # The foot block is a following sibling of the card, not a descendant.
                    foot = first_or_none(card.xpath("following-sibling::div[contains(@class, 'fp-hub-card-foot')][1]"))
                    prediction = None
                    if foot:
                        m = re.search(r"Prediction:\s*(\d+)-(\d+)", desc_text(foot))
                        if m:
                            prediction = Score(FOOTBALLPREDICTIONS_NAME, int(m.group(1)), int(m.group(2)))

                    if prediction is None:
                        exception_event(
                            logger,
                            event="match.parse.failed",
                            reason_code="missing_prediction",
                            message=f"Skipping FootballPredictions candidate on {url}: no score prediction found for {home_team} vs {away_team}",
                            source_key="footballpredictions",
                            url=url,
                        )
                        continue

                    # Add match to the collector
                    league = TOP_LEAGUES.get(url) if self.top_leagues_only and url in TOP_LEAGUES else None
                    self.add_match(
                        Match(
                            home_team,
                            away_team,
                            match_date,
                            [prediction],
                            None,
                            league=league,
                        )
                    )

                except Exception as e:
                    exception_event(
                        logger,
                        event="match.parse.failed",
                        reason_code="candidate_parse_failed",
                        message=f"Skipping FootballPredictions candidate on {url}: {e}",
                        source_key="footballpredictions",
                        url=url,
                    )

        except Exception as e:
            exception_event(
                logger,
                event="source.page.failed",
                reason_code="page_parse_failed",
                message=f"Failed to parse FootballPredictions page {url}: {e}",
                source_key="footballpredictions",
                url=url,
            )
