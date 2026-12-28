"""Match finder for xgscore.pw (browser-rendered predictions, scrape-kit v0.4.0)."""

import re
import time
from datetime import datetime

from scrape_kit import browser
from scrape_kit.parse import parse
from scrape_kit import ScrapeMode, scrape

from bet_crawler.crawler_logging import get_logger, log_event

logger = get_logger(__name__)

from bet_framework.core.Match import Match, Odds, Score
from bet_framework.markets.enums import MarketKey

from .BaseMatchFinder import BaseMatchFinder
from ._parse_utils import desc_text, first_or_none

XGSCORE_URL = "https://xgscore.io/predictions/correct-score"
XGSCORE_NAME = "xgscore"


class xGScoreFinder(BaseMatchFinder):
    """Scrapes xgscore predictions via browser sessions using scrape_kit v0.4.0."""

    def __init__(self, add_match_callback, **runtime_settings) -> None:
        """Wire the finder contract for xgscore (see BaseMatchFinder)."""
        super().__init__(add_match_callback, **runtime_settings)

    def get_matches_urls(self):
        """Load predictions page, execute JS to expand, then return match URLs."""
        matches_urls = []
        with browser(solve_cloudflare=True, interactive=True) as session:
            logger.info("Loading predictions page...")
            session.fetch(XGSCORE_URL)

            logger.info("Clicking on Week view.")
            try:
                clicked = session.execute_script("""
                    (function() {
                        const buttons = Array.from(document.querySelectorAll('.mat-button-toggle-label-content'));
                        const weekBtn = buttons.find(el => el.textContent.trim() === 'Week');
                        if (weekBtn) {
                            weekBtn.scrollIntoView({behavior: 'smooth', block: 'center'});
                            weekBtn.click();
                            return true;
                        }
                        return false;
                    })()
                """)
                if clicked:
                    logger.info("Successfully switched to Week view")
                    time.sleep(5)
                else:
                    logger.info("Could not find 'Week' button; using default view")
                    time.sleep(2)
            except Exception as e:
                logger.warning(
                    "Failed to switch xGScore to Week view; using the current view: %s",
                    e,
                    extra={
                        "event": "source.view_fallback",
                        "outcome": "warning",
                        "reason_code": "week_view_click_failed",
                        "source_key": "xgscore",
                        "error_type": type(e).__name__,
                        "error_message": str(e),
                    },
                )

            html = session.page.content() or ""

        if not html:
            logger.info("Found 0 matches.")
            return matches_urls

        sel = parse(html, url=XGSCORE_URL)
        fixtures = sel.css("div.xgs-category-forecast-fixture")
        for fixture in fixtures:
            href_tag = first_or_none(fixture.css("a.xgs-category-forecast-fixture_teams"))
            if href_tag is None or not href_tag.attrib.get("href"):
                log_event(
                    logger,
                    event="source.discovery.candidate_skipped",
                    outcome="warning",
                    reason_code="fixture_link_missing",
                    level=30,
                    message="Skipping xGScore fixture without a match link",
                    source_key="xgscore",
                )
                continue
            matches_urls.append("https://xgscore.io" + href_tag.attrib["href"])

        logger.info(f"Found {len(matches_urls)} matches.")
        return matches_urls

    def get_matches(self, urls=None) -> None:
        """Fetch match pages via stealth mode and emit matches via callback."""
        if not urls:
            return

        scrape(
            urls,
            self._parse_page_with_log_context,
            mode=ScrapeMode.STEALTH,
            max_concurrency=self.max_concurrency,
        )

    def _parse_page(self, url, html) -> None:
        """Parse one xgscore payload and emit matches via callback."""
        sel = parse(html, url=url)
        try:
            team_els = sel.css("strong.xgs-game-header_team-name")
            if len(team_els) < 2:
                log_event(
                    logger,
                    event="match.skipped",
                    outcome="error",
                    reason_code="team_names_missing",
                    level=40,
                    message=f"Skipping xGScore page without team names: {url}",
                    source_key="xgscore",
                    url=url,
                )
                return
            home_team = team_els[0].text.strip()
            away_team = team_els[1].text.strip()

            try:
                date_el = first_or_none(sel.css("div.xgs-game-header_datetime"))
                if date_el is None:
                    raise ValueError("datetime element missing")
                date_str = date_el.text.strip()
                m = re.search(r"[A-Z][a-z]+ \d+, \d+", date_str)
                if not m:
                    raise ValueError("date pattern not found")
                match_datetime = datetime.strptime(m.group(), "%B %d, %Y").replace(
                    hour=0, minute=0
                )
            except (AttributeError, ValueError, TypeError) as exc:
                date_el = first_or_none(sel.css("div.xgs-game-header_datetime"))
                date_text = desc_text(date_el)
                if "finished" in date_text.casefold():
                    logger.info("Match finished")
                    return
                log_event(
                    logger,
                    event="match.skipped",
                    outcome="warning",
                    reason_code="match_date_unparseable",
                    source_key="xgscore",
                    url=url,
                    error_type=type(exc).__name__,
                    error_message=str(exc),
                )
                return

            score_match = re.search(r"Correct Score:\s*(\d+)-(\d+)", sel.get())
            if not score_match:
                log_event(
                    logger,
                    event="match.skipped",
                    outcome="warning",
                    reason_code="score_not_found",
                    level=30,
                    message=f"Skipping xGScore match without correct score: {url}",
                    source_key="xgscore",
                    url=url,
                )
                return

            home, away = score_match.group(1), score_match.group(2)
            predictions = [Score(XGSCORE_NAME, home, away)]

            odds = self._extract_odds_from_html(sel)

            self.add_match(Match(home_team, away_team, match_datetime, predictions, odds))

        except Exception as e:
            logger.exception(
                "Skipping malformed xGScore match at %s",
                url,
                extra={
                    "event": "match.skipped",
                    "outcome": "error",
                    "reason_code": "match_parse_failed",
                    "source_key": "xgscore",
                    "url": url,
                    "error_type": type(e).__name__,
                    "error_message": str(e),
                },
            )

    def _extract_odds_from_html(self, sel):
        """Extract bookmaker odds from HTML and return a safe Odds object."""
        from dataclasses import fields

        init_data = {f.name: f.default for f in fields(Odds)}

        try:
            odds_elements = sel.css("xgs-odds")

            if len(odds_elements) >= 2:
                parsed_data = self._parse_odds_from_element(odds_elements[1])
                if parsed_data:
                    init_data.update(parsed_data)

            return Odds(**init_data)

        except Exception as e:
            logger.warning(
                "Could not extract xGScore odds; keeping prediction without odds: %s",
                e,
                extra={
                    "event": "match.odds_unavailable",
                    "outcome": "warning",
                    "reason_code": "odds_extraction_failed",
                    "source_key": "xgscore",
                    "error_type": type(e).__name__,
                    "error_message": str(e),
                },
            )
            return None

    def _parse_odds_from_element(self, element):
        """Regex helper that returns a dictionary mapped to field names."""
        element_str = element.get()

        labels = {
            "1x": MarketKey.DC_1X.value,
            "12": MarketKey.DC_12.value,
            "x2": MarketKey.DC_X2.value,
        }
        found_data = {}

        for label, field_name in labels.items():
            pattern = (
                rf'class="[^"]*odds-cell_label[^>]*>{label}</span>.*?class="[^"]*text-sm-tiny[^>]*>\s*([0-9.]+)\s*</span>'
            )
            match = re.search(pattern, element_str, re.DOTALL)
            if match:
                try:
                    found_data[field_name] = float(match.group(1))
                except (ValueError, TypeError) as exc:
                    log_event(
                        logger,
                        event="match.odds_field_unavailable",
                        outcome="warning",
                        reason_code="odds_value_invalid",
                        level=30,
                        message=f"Could not parse xGScore odds value for {label}: {exc}",
                        source_key="xgscore",
                        error_type=type(exc).__name__,
                        error_message=str(exc),
                    )
                    continue

        return found_data
