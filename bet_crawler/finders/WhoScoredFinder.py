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

        table = sel.css("table.grid").first()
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
            sel = parse(html, url=url)

            # Look for the embedded JSON config that WhoScored now uses
            match_json_str = None
            for script in sel.css('script[type="application/json"], script[type="application/javascript"]'):
                raw = script.text
                if raw and "matchHeaderJson" in raw:
                    m = re.search(r"matchHeaderJson: JSON\.parse\('(.*?)'\),", raw)
                    if m:
                        match_json_str = m.group(1)
                        break
            if not match_json_str:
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

            # The captured string is JSON-encoded (double-quoted), so json.loads works directly.
            # Unescape any remaining escape sequences from the HTML context.
            raw = match_json_str.replace("\\'", "'")
            data = json.loads(raw)
            home_team = data.get("HomeTeamName")
            away_team = data.get("AwayTeamName")

            # StartTimeUtc format: /Date(1772290800000)/
            ts_str = str(data.get("StartTimeUtc", "")).strip("/Date()")
            ts = int(ts_str) / 1000
            match_datetime = datetime.fromtimestamp(ts, tz=timezone.utc).replace(tzinfo=None)

            # Extract score predictions from DOM
            score_container = sel.css("div#preview-prediction").first()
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
                log_event(
                    logger,
                    event="match.skipped",
                    outcome="error",
                    reason_code="score_conversion_failed",
                    level=40,
                    message=f"Skipping WhoScored match with invalid score values at {url}: {e}",
                    source_key="whoscored",
                    url=url,
                )
                return

            self.add_match(
                Match(
                    home_team,
                    away_team,
                    match_datetime,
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
