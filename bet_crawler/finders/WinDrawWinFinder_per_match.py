"""Match finder for windrawwin.com per-match pages (scrape-kit v0.4.0)."""

import json
from datetime import datetime

from urllib.parse import urljoin

from scrape_kit import browser
from scrape_kit.errors import FetcherError
from scrape_kit.parse import parse

from bet_crawler.crawler_logging import exception_event, get_logger, log_event

logger = get_logger(__name__)

from bet_framework.core.Match import Match, Odds, Score
from bet_framework.markets.catalog import MARKET_BY_KEY

from .BaseMatchFinder import _BROWSER_TIMEOUT_MS, BaseMatchFinder

WINDRAWWIN_NAME = "windrawwin"
WINDRAWWIN_URL = "https://www.windrawwin.com/predictions/"


class WinDrawWinFinder_per_match(BaseMatchFinder):
    """Scrapes windrawwin per-match prediction pages using scrape_kit v0.4.0."""

    def __init__(self, add_match_callback, **runtime_settings) -> None:
        """Wire the finder contract (see BaseMatchFinder)."""
        super().__init__(add_match_callback, **runtime_settings)

    def get_matches_urls(self):
        """Return windrawwin match listing URLs."""
        with browser(solve_cloudflare=True, headless=True) as session:
            page = session.fetch(WINDRAWWIN_URL, wait_until="domcontentloaded", timeout=_BROWSER_TIMEOUT_MS) or ""
            html_str = str(page)
            if not html_str:
                return []
            sel = parse(html_str, url=WINDRAWWIN_URL)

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
                href = anchors.last().attrib.get("href")
                if href:
                    league_urls.append(href)

        logger.info(f"Found {len(league_urls)} leagues to scrape")
        matches_urls = []
        for url in league_urls:
            abs_url = urljoin(WINDRAWWIN_URL, url)
            with browser(solve_cloudflare=True, headless=True) as session:
                page = session.fetch(abs_url, wait_until="domcontentloaded", timeout=_BROWSER_TIMEOUT_MS) or ""
                html_str = str(page)
                if not html_str:
                    continue
                sel = parse(html_str, url=abs_url)

            fixtures = sel.css("div.wtfixt")
            for fixture in fixtures:
                a = fixture.css("a").first()
                if a is not None:
                    match_url = a.attrib.get("href")
                    if match_url:
                        matches_urls.append(match_url)

        logger.info(f"Found {len(matches_urls)} matches to scrape")
        return matches_urls

    def get_matches(self, urls) -> None:
        """Scrape all windrawwin match URLs and emit matches via callback."""
        with browser(solve_cloudflare=True, headless=True) as session:
            for url in urls:
                html = None
                last_error = None
                for attempt in range(3):
                    try:
                        html = (
                            session.fetch(url, wait_until="domcontentloaded", timeout=_BROWSER_TIMEOUT_MS) or ""
                        )
                        break
                    except Exception as e:
                        last_error = e
                        import time
                        import random
                        wait = 5 * (attempt + 1) * random.uniform(0.5, 1.5)
                        logger.warning("Retry %d/3 for %s: %s — waiting %.0fs", attempt + 1, url, e, wait)
                        time.sleep(wait)
                if html is None:
                    exception_event(
                        logger,
                        event="source.fetch.retry",
                        reason_code="fetch_retry_failed",
                        message=f"Skipping windrawwin page {url}: still blocked after browser fetch: {last_error}",
                        source_key=WINDRAWWIN_NAME,
                        url=url,
                    )
                    continue
                self._parse_page_with_log_context(url, html)

    def _parse_page(self, url, html) -> None:
        """Parse one windrawwin match page and emit matches via callback."""
        try:
            sel = parse(html, url=url)
            if "Voting Is Now Closed" in sel.text:
                log_event(
                    logger,
                    event="match.skipped",
                    outcome="warning",
                    reason_code="voting_closed",
                    level=30,
                    message=f"Skipping WinDrawWin match because voting is closed: {url}",
                    source_key="windrawwin",
                    url=url,
                )
                return

            h1 = sel.css("h1.h1sm").first()
            teams_text = h1.text.strip().split(" v ") if h1 else []
            home_team = teams_text[0].strip() if len(teams_text) > 0 else "Unknown"
            away_team = teams_text[1].strip() if len(teams_text) > 1 else "Unknown"

            date_time = None
            for script in sel.css('script[type="application/ld+json"]'):
                raw_json = script.text
                if not raw_json:
                    continue
                try:
                    data = json.loads(raw_json)
                except json.JSONDecodeError:
                    continue
                if isinstance(data, dict) and "SportsEvent" in str(data.get("@type", [])) and "startDate" in data:
                    try:
                        date_time = datetime.strptime(
                            data["startDate"], "%Y-%m-%dT%H:%M:%S%z"
                        ).replace(tzinfo=None, hour=0, minute=0, second=0, microsecond=0)
                        break
                    except (ValueError, KeyError):
                        continue

            if date_time is None:
                log_event(
                    logger,
                    event="match.skipped",
                    outcome="error",
                    reason_code="match_date_missing",
                    level=40,
                    message=f"Skipping WinDrawWin match without date: {url}",
                    source_key="windrawwin",
                    url=url,
                )
                return

            score_div = sel.css("div.featurescore").first()
            if score_div is None:
                log_event(
                    logger,
                    event="match.skipped",
                    outcome="error",
                    reason_code="score_missing",
                    level=40,
                    message=f"Skipping WinDrawWin match without score: {url}",
                    source_key="windrawwin",
                    url=url,
                )
                return
            score_text = score_div.text.strip()
            home_score = float(score_text.split("-")[0].strip())
            away_score = float(score_text.split("-")[1].strip())
            predictions = [Score(WINDRAWWIN_NAME, home_score, away_score)]

            market_map = {
                "MATCH WINNER": ["home", "draw", "away"],
                "BOTH TEAMS TO SCORE": [
                    MARKET_BY_KEY["btts_yes"].key,
                    MARKET_BY_KEY["btts_no"].key,
                ],
                "OVER/UNDER 2.5 GOALS": ["over_25", "under_25"],
                "OVER/UNDER 1.5 GOALS": ["over_15", "under_15"],
            }

            odds_data = {}

            for header_text, attr_names in market_map.items():
                try:
                    div = sel.xpath(f"//div[normalize-space()='{header_text}']").first()
                except FetcherError:
                    continue
                if div is None:
                    continue
                try:
                    parent = div.xpath("ancestor::div[contains(@class, 'compareoddswrapper')][1]").first()
                except FetcherError:
                    continue
                if parent is None:
                    continue
                try:
                    links = parent.css("a.btnstsm")
                except FetcherError:
                    continue
                if len(links) == len(attr_names):
                    for i, attr in enumerate(attr_names):
                        try:
                            odds_data[attr] = float(links[i].text.strip())
                        except (ValueError, TypeError):
                            continue

            odds = Odds(**odds_data) if odds_data else None

            match = Match(
                home_team=home_team,
                away_team=away_team,
                datetime=date_time,
                predictions=predictions,
                odds=odds,
            )

            self.add_match(match)

        except Exception as e:
            exception_event(
                logger,
                event="source.page.failed",
                reason_code="page_parse_failed",
                message=f"Failed to parse WinDrawWin match page {url}: {e}",
                source_key="windrawwin",
                url=url,
            )
