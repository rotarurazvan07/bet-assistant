"""Match finder for footballbettingtips daily tips (scrape-kit v0.4.0)."""

import re
from datetime import datetime, timedelta

from scrape_kit import browser
from scrape_kit.parse import parse

from bet_crawler.crawler_logging import get_logger, log_event

logger = get_logger(__name__)

from bet_framework.core.Match import Match, Odds, Score

from .BaseMatchFinder import _BROWSER_TIMEOUT_MS, BaseMatchFinder
from ._parse_utils import first_or_none

FOOTBALLBETTINGTIPS_URL = "https://www.footballbettingtips.org/"
FOOTBALLBETTINGTIPS_NAME = "footballbettingtips"


class FootballBettingTipsFinder(BaseMatchFinder):
    """Scrapes footballbettingtips prediction listings using scrape_kit v0.4.0."""

    def __init__(self, add_match_callback, **runtime_settings) -> None:
        """Wire the finder contract (see BaseMatchFinder)."""
        super().__init__(add_match_callback, **runtime_settings)

    def get_matches_urls(self):
        """Return footballbettingtips listing URLs."""
        today = datetime.now()
        urls = [
            f"https://www.footballbettingtips.org/tips/{today.strftime('%Y-%m-%d')}.html",
            f"https://www.footballbettingtips.org/tips/{(today + timedelta(days=1)).strftime('%Y-%m-%d')}.html",
        ]
        logger.info(f"Found {len(urls)} urls to scrape")
        return urls

    def get_matches(self, urls) -> None:
        """Scrape all footballbettingtips URLs and emit matches via callback."""
        with browser(
            solve_cloudflare=True,
            interactive=True,
            disable_resources=False,
            headless=False,
        ) as session:
            for url in urls:
                try:
                    html = (
                        session.fetch(url, wait_until="domcontentloaded", timeout=_BROWSER_TIMEOUT_MS) or ""
                    )
                except Exception as e:
                    log_event(
                        logger,
                        event="source.fetch.retry",
                        outcome="error",
                        reason_code="fetch_retry_failed",
                        level=40,
                        message=f"Skipping footballbettingtips page {url}: still blocked after browser fetch: {e}",
                        source_key=FOOTBALLBETTINGTIPS_NAME,
                        url=url,
                        error_type=type(e).__name__,
                        error_message=str(e),
                    )
                    continue
                self._parse_page_with_log_context(url, html)

    def _parse_page(self, url, html) -> None:
        """Parse one footballbettingtips page and emit matches via callback."""
        try:
            sel = parse(html, url=url)
            h2s = sel.css("h2")
            if not h2s:
                return
            match_datetime = datetime.strptime(h2s.last().text.strip(), "%A, %d %B %Y").replace(
                hour=0, minute=0, second=0, microsecond=0
            )

            results_table = first_or_none(sel.css("table.results"))
            if results_table is None:
                return

            for match_html in results_table.css("tr"):
                try:
                    if not match_html.css("a"):
                        continue

                    a = first_or_none(match_html.css("a"))
                    teams_text = a.text.strip()
                    home_team_name = teams_text.split(" - ")[0]
                    away_team_name = teams_text.split(" - ")[1]

                    tds_list = list(match_html.css("td"))
                    if len(tds_list) < 2:
                        continue
                    score_text = re.search(r"(\d+:\d+)", tds_list[-2].text.strip()).group(1)
                    score = Score(
                        FOOTBALLBETTINGTIPS_NAME,
                        score_text.split(":")[0],
                        score_text.split(":")[1],
                    )

                    try:
                        desktop_list = list(match_html.css(".desktop"))
                        odds = None
                        if len(desktop_list) >= 3:
                            odds = Odds(
                                home=desktop_list[0].text.strip(),
                                draw=desktop_list[1].text.strip(),
                                away=desktop_list[2].text.strip(),
                            )
                    except Exception as exc:
                        log_event(
                            logger,
                            event="match.odds_unavailable",
                            outcome="warning",
                            reason_code="odds_parse_failed",
                            level=30,
                            message=f"Could not parse odds for {home_team_name} vs {away_team_name}: {exc}",
                            source_key=FOOTBALLBETTINGTIPS_NAME,
                            url=url,
                            error_type=type(exc).__name__,
                            error_message=str(exc),
                        )
                        odds = None

                    self.add_match(
                        Match(
                            home_team=home_team_name,
                            away_team=away_team_name,
                            datetime=match_datetime,
                            predictions=[score],
                            odds=odds,
                        )
                    )
                except Exception as e:
                    logger.exception(
                        "Skipping malformed FootballBettingTips candidate on %s",
                        url,
                        extra={
                            "event": "match.skipped",
                            "outcome": "error",
                            "reason_code": "candidate_parse_failed",
                            "source_key": FOOTBALLBETTINGTIPS_NAME,
                            "url": url,
                            "error_type": type(e).__name__,
                            "error_message": str(e),
                        },
                    )
                    continue

        except Exception as e:
            logger.exception(
                "Failed to parse FootballBettingTips page %s",
                url,
                extra={
                    "event": "source.page.failed",
                    "outcome": "error",
                    "reason_code": "page_parse_failed",
                    "source_key": FOOTBALLBETTINGTIPS_NAME,
                    "url": url,
                    "error_type": type(e).__name__,
                    "error_message": str(e),
                },
            )
