"""Match finder for vitibet.com predictions (scrape-kit v0.4.0)."""

import re
from datetime import datetime

from scrape_kit import ScrapeMode, fetch, scrape
from scrape_kit.parse import parse

from bet_crawler.crawler_logging import exception_event, get_logger, log_event

logger = get_logger(__name__)

from bet_framework.core.leagues import *
from bet_framework.core.Match import *

from .BaseMatchFinder import BaseMatchFinder
from ._parse_utils import desc_text, first_or_none

VITIBET_URL = "https://www.vitibet.com/index.php?clanek=quicktips&sekce=fotbal&lang=en"
VITIBET_NAME = "vitibet"

TOP_LEAGUES = {
    "https://www.vitibet.com/index.php?clanek=leagues&sekce=fotbal&liga=2&lang=en": CHAMPIONS_LEAGUE,
    "https://www.vitibet.com/index.php?clanek=leagues&sekce=fotbal&liga=3&lang=en": EUROPA_LEAGUE,
    "https://www.vitibet.com/index.php?clanek=leagues&sekce=fotbal&liga=848&lang=en": CONFERENCE_LEAGUE,
    "https://www.vitibet.com/index.php?clanek=leagues&sekce=fotbal&liga=39&lang=en": PREMIER_LEAGUE,
    "https://www.vitibet.com/index.php?clanek=leagues&sekce=fotbal&liga=135&lang=en": SERIE_A,
    "https://www.vitibet.com/index.php?clanek=leagues&sekce=fotbal&liga=140&lang=en": LA_LIGA,
    "https://www.vitibet.com/index.php?clanek=leagues&sekce=fotbal&liga=78&lang=en": BUNDESLIGA,
    "https://www.vitibet.com/index.php?clanek=leagues&sekce=fotbal&liga=61&lang=en": LIGUE_1,
    "https://www.vitibet.com/index.php?clanek=leagues&sekce=fotbal&liga=144&lang=en": JUPILER_PRO_LEAGUE,
    "https://www.vitibet.com/index.php?clanek=leagues&sekce=fotbal&liga=40&lang=en": CHAMPIONSHIP,
    "https://www.vitibet.com/index.php?clanek=leagues&sekce=fotbal&liga=94&lang=en": LIGA_PORTUGAL,
    "https://www.vitibet.com/index.php?clanek=leagues&sekce=fotbal&liga=71&lang=en": SERIE_A_BRAZIL,
    "https://www.vitibet.com/index.php?clanek=leagues&sekce=fotbal&liga=253&lang=en": MLS,
    "https://www.vitibet.com/index.php?clanek=leagues&sekce=fotbal&liga=88&lang=en": EREDIVISIE,
    "https://www.vitibet.com/index.php?clanek=leagues&sekce=fotbal&liga=119&lang=en": SUPERLIGA_DENMARK,
    "https://www.vitibet.com/index.php?clanek=leagues&sekce=fotbal&liga=106&lang=en": EKSTRAKLASA,
    "https://www.vitibet.com/index.php?clanek=leagues&sekce=fotbal&liga=128&lang=en": LIGA_PROFESIONAL,
    "https://www.vitibet.com/index.php?clanek=leagues&sekce=fotbal&liga=98&lang=en": J1_LEAGUE,
    "https://www.vitibet.com/index.php?clanek=leagues&sekce=fotbal&liga=203&lang=en": SUPER_LIG,
    "https://www.vitibet.com/index.php?clanek=leagues&sekce=fotbal&liga=113&lang=en": ALLSVENSKAN,
    "https://www.vitibet.com/index.php?clanek=leagues&sekce=fotbal&liga=210&lang=en": HNL,
    "https://www.vitibet.com/index.php?clanek=leagues&sekce=fotbal&liga=262&lang=en": LIGA_MX,
    "https://www.vitibet.com/index.php?clanek=leagues&sekce=fotbal&liga=141&lang=en": SEGUNDA_DIVISION,
    "https://www.vitibet.com/index.php?clanek=leagues&sekce=fotbal&liga=103&lang=en": ELITESERIEN,
    "https://www.vitibet.com/index.php?clanek=leagues&sekce=fotbal&liga=218&lang=en": BUNDESLIGA_AUSTRIA,
    "https://www.vitibet.com/index.php?clanek=leagues&sekce=fotbal&liga=207&lang=en": SUPER_LEAGUE_SWITZERLAND,
    "https://www.vitibet.com/index.php?clanek=leagues&sekce=fotbal&liga=136&lang=en": SERIE_B,
    "https://www.vitibet.com/index.php?clanek=leagues&sekce=fotbal&liga=79&lang=en": BUNDESLIGA_2,
    "https://www.vitibet.com/index.php?clanek=leagues&sekce=fotbal&liga=62&lang=en": LIGUE_2,
    "https://www.vitibet.com/index.php?clanek=leagues&sekce=fotbal&liga=179&lang=en": SCOTTISH_PREMIERSHIP,
}


class VitibetFinder(BaseMatchFinder):
    """Scrapes vitibet.com daily prediction listings using scrape_kit.parse."""

    def __init__(self, add_match_callback, **runtime_settings) -> None:
        """Wire the finder contract for vitibet (see BaseMatchFinder)."""
        super().__init__(add_match_callback, **runtime_settings)

    def get_matches_urls(self):
        """Return vitibet listing URLs."""
        if self.top_leagues_only:
            return list(TOP_LEAGUES.keys())
        else:
            html = fetch(VITIBET_URL, stealthy_headers=True)
            sel = parse(html, url=VITIBET_URL)

            # <ul id="primarne"><kokos> ... <li><a href="...">league</a></li> ...
            primarne = first_or_none(sel.css("ul#primarne"))
            if primarne is None:
                log_event(
                    logger,
                    event="source.discovery.failed",
                    reason_code="league_container_missing",
                    level=30,
                    message="Vitibet primarne league container not found",
                    source_key="vitibet",
                    url=VITIBET_URL,
                )
                return []

            kokos = first_or_none(primarne.css("kokos"))
            if kokos is None:
                log_event(
                    logger,
                    event="source.discovery.failed",
                    reason_code="kokos_tag_missing",
                    level=30,
                    message="Vitibet kokos tag not found",
                    source_key="vitibet",
                    url=VITIBET_URL,
                )
                return []

            # All <li> siblings after <kokos> inside #primarne, then their <a> hrefs
            league_links = sel.xpath("//ul[@id='primarne']/kokos/following-sibling::li/a")
            league_urls = []
            for link in league_links:
                href = link.attrib.get("href", "")
                if not href:
                    log_event(
                        logger,
                        event="source.discovery.candidate_skipped",
                        outcome="warning",
                        reason_code="league_link_missing",
                        level=30,
                        message="Skipping Vitibet league entry without a link",
                        source_key="vitibet",
                    )
                    continue
                league_urls.append("https://www.vitibet.com" + href)

            logger.info(f"Found {len(league_urls)} leagues to scrape")
            return league_urls

    def get_matches(self, urls) -> None:
        """Scrape all vitibet URLs and emit matches via callback."""
        scrape(
            urls,
            self._parse_page_with_log_context,
            mode=ScrapeMode.FAST,
            max_concurrency=self.max_concurrency,
            retry_hook=self._quality_gate,
            max_retries=1,
        )

    def _quality_gate(self, url: str, html: str) -> str | None:
        """Reject pages missing the upcoming-match-wrapper links."""
        sel = parse(html, url=url)
        if not sel.css("a.upcoming-match-wrapper"):
            return "missing-match-links"
        return None

    def _parse_page(self, url, html) -> None:
        """Parse one vitibet page and emit matches via callback."""
        try:
            sel = parse(html, url=url)

            for match_link in sel.css("a.upcoming-match-wrapper"):
                try:
                    # The date lives in a style-attributed div that PRECEDES the
                    # match link (a sibling, not a descendant).
                    date_str = None
                    date_div = first_or_none(
                        match_link.xpath(
                            "preceding-sibling::div[contains(@style, 'background: linear-gradient')][1]"
                        )
                    )
                    if date_div is not None:
                        m = re.search(r"(\d{2}\.\d{2}\.\d{4})", desc_text(date_div))
                        if m:
                            date_str = m.group(1)
                    if not date_str:
                        continue
                    match_datetime = datetime.strptime(date_str, "%d.%m.%Y").replace(hour=0, minute=0, second=0)

                    # Home team
                    home_div = first_or_none(match_link.css("div.mc-team"))
                    if home_div is None:
                        continue
                    home_team = home_div.css("span").first().text.strip()

                    # Away team - second mc-team div
                    away_divs = match_link.css("div.mc-team")
                    if len(away_divs) < 2:
                        continue
                    away_team = away_divs[1].css("span").first().text.strip()

                    # Score prediction
                    score_div = first_or_none(match_link.css("div.mc-score"))
                    score_text = desc_text(score_div).strip() if score_div else ""
                    if score_text == "- : -":
                        log_event(
                            logger,
                            event="match.skipped",
                            outcome="info",
                            reason_code="score_unavailable",
                            level=30,
                            message=f"Skipping row with unavailable score: {url}",
                            source_key="vitibet",
                            url=url,
                        )
                        continue
                    tokens = score_text.split(" : ")
                    if len(tokens) < 2:
                        log_event(
                            logger,
                            event="match.skipped",
                            outcome="warning",
                            reason_code="score_incomplete",
                            level=30,
                            message=f"Skipping Vitibet row with incomplete score: {url}",
                            source_key="vitibet",
                            url=url,
                        )
                        continue
                    try:
                        home_score = float(tokens[0])
                        away_score = float(tokens[1])
                    except ValueError:
                        log_event(
                            logger,
                            event="match.skipped",
                            outcome="warning",
                            reason_code="score_invalid",
                            level=30,
                            message=f"Skipping Vitibet row with non-numeric score {score_text!r}",
                            source_key="vitibet",
                            url=url,
                        )
                        continue
                    predictions = [Score(VITIBET_NAME, home_score, away_score)]

                    league = TOP_LEAGUES.get(url) if self.top_leagues_only and url in TOP_LEAGUES else None
                    self.add_match(
                        Match(
                            home_team=home_team,
                            away_team=away_team,
                            datetime=match_datetime,
                            predictions=predictions,
                            odds=None,
                            league=league,
                        )
                    )

                except Exception as e:
                    exception_event(
                        logger,
                        event="match.parse.failed",
                        reason_code="candidate_parse_failed",
                        message=f"Skipping malformed Vitibet candidate on {url}: {e}",
                        source_key="vitibet",
                        url=url,
                    )

        except Exception as e:
            exception_event(
                logger,
                event="source.page.failed",
                reason_code="page_parse_failed",
                message=f"Failed to parse Vitibet page {url}: {e}",
                source_key="vitibet",
                url=url,
            )
