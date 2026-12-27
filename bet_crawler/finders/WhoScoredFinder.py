"""Match finder for whoscored.com (UTC timestamps, browser pages, scrape-kit v0.4.0)."""

import json
import re
from datetime import datetime, timezone

from scrape_kit import browser, ScrapeMode, scrape
from scrape_kit.parse import parse

from bet_crawler.crawler_logging import exception_event, get_logger, log_event

logger = get_logger(__name__)

from bet_framework.core.Match import Match, Score

from .BaseMatchFinder import BaseMatchFinder
from ._parse_utils import first_or_none

WHOSCORED_URL = "https://www.whoscored.com/"
WHOSCORED_NAME = "whoscored"


class WhoScoredFinder(BaseMatchFinder):
    """Scrapes whoscored fixture pages via browser sessions using scrape_kit v0.4.0."""

    def __init__(self, add_match_callback, **runtime_settings) -> None:
        """Wire the finder contract for whoscored (see BaseMatchFinder)."""
        super().__init__(add_match_callback, **runtime_settings)

    def get_matches_urls(self):
        """Get match URLs via browser (needs JS rendering)."""
        with browser(solve_cloudflare=True) as session:
            page = session.fetch(WHOSCORED_URL + "previews")
            sel = parse(page, url=WHOSCORED_URL + "previews")

        table = first_or_none(sel.css("table.grid"))
        if table is None:
            logger.info("No grid table found on WhoScored previews page")
            return []
        urls = [WHOSCORED_URL + a.attrib["href"] for a in table.css("a[href]") if "matches" in a.attrib.get("href", "")]
        logger.info(f"{len(urls)} matches to scrape")
        return urls

    def get_matches(self, urls) -> None:
        """Fetch whoscored fixture URLs and parse them via scrape."""
        scrape(
            urls,
            self._parse_page_with_log_context,
            mode=ScrapeMode.STEALTH,
            max_concurrency=self.max_concurrency,
        )

    def _parse_page(self, url, html) -> None:
        """Parse one whoscored page (UTC datetimes) and emit matches."""
        try:
            # Look for the embedded JSON config that WhoScored now uses.
            # The regex runs on the raw HTML, as the JSON payload is bare page
            # text rather than a dedicated script element.
            match_json = re.search(r"matchHeaderJson: JSON\.parse\('(.*?)'\),", html)
            if not match_json:
                log_event(
                    logger,
                    event="match.skipped",
                    outcome="error",
                    reason_code="match_header_json_missing",
                    level=40,
                    message=f"Skipping WhoScored page without matchHeaderJson: {url}",
                    source_key="whoscored",
                    url=url,
                )
                return

            data = json.loads(match_json.group(1))
            home_team = data.get("HomeTeamName")
            away_team = data.get("AwayTeamName")

            # StartTimeUtc format: /Date(1772290800000)/
            ts_str = data.get("StartTimeUtc", "").strip("/Date()")
            ts = int(ts_str) / 1000
            match_datetime = datetime.fromtimestamp(ts, tz=timezone.utc).replace(tzinfo=None)

            # 2. Extract score predictions from DOM
            sel = parse(html, url=url)
            score_container = first_or_none(sel.css("div#preview-prediction"))
            if score_container is None:
                log_event(
                    logger,
                    event="match.skipped",
                    outcome="error",
                    reason_code="score_container_missing",
                    level=40,
                    message=f"Skipping WhoScored page without prediction container: {url}",
                    source_key="whoscored",
                    url=url,
                )
                return
            score_spans = score_container.css("span.predicted-score")
            if len(score_spans) < 2:
                log_event(
                    logger,
                    event="match.skipped",
                    outcome="warning",
                    reason_code="predicted_scores_incomplete",
                    level=30,
                    message=f"Skipping WhoScored match with incomplete scores: {url}",
                    source_key="whoscored",
                    url=url,
                )
                return

            try:
                scores = [
                    Score(
                        WHOSCORED_NAME,
                        score_spans[0].text.strip(),
                        score_spans[1].text.strip(),
                    )
                ]
            except Exception as e:
                exception_event(
                    logger,
                    event="match.parse.failed",
                    reason_code="match_object_creation_failed",
                    message=f"Skipping malformed WhoScored match at {url}: {e}",
                    source_key="whoscored",
                    url=url,
                )
                return

            self.add_match(
                Match(
                    home_team,
                    away_team,
                    match_datetime.replace(hour=0, minute=0, second=0, microsecond=0),
                    scores,
                    None,
                )
            )

        except Exception as e:
            exception_event(
                logger,
                event="source.page.failed",
                reason_code="page_parse_failed",
                message=f"Failed to parse WhoScored page {url}: {e}",
                source_key="whoscored",
                url=url,
            )
