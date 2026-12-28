"""Match finder for scorepredictor.net predictions (scrape-kit v0.4.0)."""

from datetime import datetime, timedelta

from scrape_kit import ScrapeMode, fetch, scrape
from scrape_kit.parse import parse

from bet_crawler.crawler_logging import exception_event, get_logger, log_event

logger = get_logger(__name__)

from bet_framework.core.leagues import *
from bet_framework.core.Match import *

from ._parse_utils import first_or_none
from .BaseMatchFinder import BaseMatchFinder

SCOREPREDICTOR_URL = "https://scorepredictor.net/"
SCOREPREDICTOR_NAME = "scorepredictor"

TOP_LEAGUES = {
    "https://scorepredictor.net/index.php?section=football&season=ChampionsLeague": CHAMPIONS_LEAGUE,
    "https://scorepredictor.net/index.php?section=football&season=EuropaLeague": EUROPA_LEAGUE,
    "https://scorepredictor.net/index.php?section=football&season=ConferenceLeague": CONFERENCE_LEAGUE,
    "https://scorepredictor.net/index.php?section=football&season=England": PREMIER_LEAGUE,
    "https://scorepredictor.net/index.php?section=football&season=Italy": SERIE_A,
    "https://scorepredictor.net/index.php?section=football&season=Spain": LA_LIGA,
    "https://scorepredictor.net/index.php?section=football&season=Germany": BUNDESLIGA,
    "https://scorepredictor.net/index.php?section=football&season=France": LIGUE_1,
    "https://scorepredictor.net/index.php?section=football&season=Belgium": JUPILER_PRO_LEAGUE,
    "https://scorepredictor.net/index.php?section=football&season=England2": CHAMPIONSHIP,
    "https://scorepredictor.net/index.php?section=football&season=Portugal": LIGA_PORTUGAL,
    "https://scorepredictor.net/index.php?section=football&season=Netherlands": EREDIVISIE,
    "https://scorepredictor.net/index.php?section=football&season=Denmark": SUPERLIGA_DENMARK,
    "https://scorepredictor.net/index.php?section=football&season=Poland": EKSTRAKLASA,
    "https://scorepredictor.net/index.php?section=football&season=Turkey": SUPER_LIG,
    "https://scorepredictor.net/index.php?section=football&season=Sweden": ALLSVENSKAN,
    "https://scorepredictor.net/index.php?section=football&season=Croatia": HNL,
    "https://scorepredictor.net/index.php?section=football&season=Spain2": SEGUNDA_DIVISION,
    "https://scorepredictor.net/index.php?section=football&season=Norway": ELITESERIEN,
    "https://scorepredictor.net/index.php?section=football&season=Austria": BUNDESLIGA_AUSTRIA,
    "https://scorepredictor.net/index.php?section=football&season=Switzerland": SUPER_LEAGUE_SWITZERLAND,
    "https://scorepredictor.net/index.php?section=football&season=Italy2": SERIE_B,
    "https://scorepredictor.net/index.php?section=football&season=Germany2": BUNDESLIGA_2,
    "https://scorepredictor.net/index.php?section=football&season=France2": LIGUE_2,
    "https://scorepredictor.net/index.php?section=football&season=Scotland": SCOTTISH_PREMIERSHIP,
}


class ScorePredictorFinder(BaseMatchFinder):
    """Scrapes scorepredictor.net daily prediction listings using scrape_kit.parse."""

    def __init__(self, add_match_callback, **runtime_settings) -> None:
        """Wire the finder contract (see BaseMatchFinder)."""
        super().__init__(add_match_callback, **runtime_settings)

    def get_matches_urls(self):
        """Return scorepredictor listing URLs."""
        if self.top_leagues_only:
            return list(TOP_LEAGUES.keys())
        else:
            html = fetch(SCOREPREDICTOR_URL + "index.php?section=football")
            sel = parse(html, url=SCOREPREDICTOR_URL)

            block = first_or_none(sel.css(".block_categories"))
            if block is None:
                log_event(
                    logger,
                    event="source.discovery.failed",
                    reason_code="category_block_missing",
                    level=30,
                    message="ScorePredictor block_categories container not found",
                    source_key="scorepredictor",
                    url=SCOREPREDICTOR_URL,
                )
                return []

            league_urls = []
            for a in block.css("a[href]"):
                href = a.attrib.get("href", "")
                if href != "#":
                    league_urls.append(SCOREPREDICTOR_URL + href)

            logger.info(f"{len(league_urls)} leagues to scrape")
            return league_urls

    def get_matches(self, urls) -> None:
        """Scrape all scorepredictor URLs and emit matches via callback."""
        scrape(
            urls,
            self._parse_page_with_log_context,
            mode=ScrapeMode.FAST,
            max_concurrency=self.max_concurrency,
            retry_hook=self._quality_gate,
            max_retries=1,
        )

    def _quality_gate(self, url: str, html: str) -> str | None:
        """Reject pages missing the match table."""
        sel = parse(html, url=url)
        if not sel.css(".table_dark"):
            return "missing-match-table"
        return None

    def _parse_page(self, url, html) -> None:
        """Parse one scorepredictor page and emit matches via callback."""
        try:
            sel = parse(html, url=url)

            if "No matches within next 5 days" in sel.get():
                logger.info(f"No matches in {url}")
                return

            table = first_or_none(sel.css(".table_dark"))
            if table is None:
                return

            for entry in table.css("tr")[1:]:
                try:
                    tds = entry.css("td")
                    if len(tds) < 5:
                        continue

                    # Parse date
                    date_str = tds[0].text.strip()
                    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
                    day, month = map(int, date_str.split("."))
                    candidate = datetime(today.year, month, day).replace(hour=0, minute=0, second=0, microsecond=0)
                    if candidate - today > timedelta(days=300):
                        candidate = candidate.replace(year=today.year - 1)
                    elif today - candidate > timedelta(days=300):
                        candidate = candidate.replace(year=today.year + 1)

                    # Parse team names
                    home_team = tds[1].text.strip()
                    away_team = tds[4].text.strip()

                    # Parse scores
                    home_score_text = tds[2].text.strip()
                    away_score_text = tds[3].text.strip()

                    if not home_score_text.isdigit() or not away_score_text.isdigit():
                        log_event(
                            logger,
                            event="match.skipped",
                            outcome="warning",
                            reason_code="score_invalid",
                            level=30,
                            message=(
                                f"Skipping ScorePredictor match {home_team} vs {away_team} on {url}: "
                                f"invalid score {home_score_text!r}-{away_score_text!r}"
                            ),
                            source_key="scorepredictor",
                            url=url,
                        )
                        continue

                    scores = [Score(SCOREPREDICTOR_NAME, int(home_score_text), int(away_score_text))]

                    league = TOP_LEAGUES.get(url) if self.top_leagues_only and url in TOP_LEAGUES else None
                    self.add_match(
                        Match(
                            home_team,
                            away_team,
                            candidate.replace(hour=0, minute=0, second=0, microsecond=0),
                            scores,
                            None,
                            league=league,
                        )
                    )

                except ValueError as e:
                    exception_event(
                        logger,
                        event="match.parse.failed",
                        reason_code="candidate_parse_invalid",
                        message=f"Skipping ScorePredictor match on {url}: {e}",
                        source_key="scorepredictor",
                        url=url,
                    )
                    continue
                except Exception as e:
                    exception_event(
                        logger,
                        event="match.parse.failed",
                        reason_code="candidate_parse_failed",
                        message=f"Skipping ScorePredictor match on {url}: {e}",
                        source_key="scorepredictor",
                        url=url,
                    )
                    continue

        except Exception as e:
            exception_event(
                logger,
                event="source.page.failed",
                reason_code="page_parse_failed",
                message=f"Failed to parse ScorePredictor page {url}: {e}",
                source_key="scorepredictor",
                url=url,
            )
