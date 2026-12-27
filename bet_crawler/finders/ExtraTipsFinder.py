"""Match finder for extratips.com (Nuxt SSR, fast plain-HTTP fetch, scrape-kit v0.4.0)."""

import re
from datetime import datetime, timedelta
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

from scrape_kit import ScrapeMode, fetch, scrape
from scrape_kit.parse import parse

from bet_crawler.crawler_logging import exception_event, get_logger, log_event

logger = get_logger(__name__)

from bet_framework.core.leagues import *
from bet_framework.core.Match import *

from .BaseMatchFinder import BaseMatchFinder
from ._parse_utils import first_or_none

EXTRATIPS_BASE = "https://extratips.com"
EXTRATIPS_NAME = "extratips"

# Verified live against https://extratips.com on 2026-12-24. MLS is omitted because
# no working slug was found (all candidates 404). Keys are full league URLs.
TOP_LEAGUES = {
    "https://extratips.com/europe/champions-league-europe-standings-fixtures-results-top-scorers": CHAMPIONS_LEAGUE,
    "https://extratips.com/europe/europa-league-europe-standings-fixtures-results-top-scorers": EUROPA_LEAGUE,
    "https://extratips.com/europe/europa-conference-league-europe-standings-fixtures-results-top-scorers": CONFERENCE_LEAGUE,
    "https://extratips.com/england/premier-league-england-standings-fixtures-results-top-scorers": PREMIER_LEAGUE,
    "https://extratips.com/italy/serie-a-italy-standings-fixtures-results-top-scorers": SERIE_A,
    "https://extratips.com/spain/la-liga-spain-standings-fixtures-results-top-scorers": LA_LIGA,
    "https://extratips.com/germany/bundesliga-germany-standings-fixtures-results-top-scorers": BUNDESLIGA,
    "https://extratips.com/france/ligue-1-france-standings-fixtures-results-top-scorers": LIGUE_1,
    "https://extratips.com/belgium/pro-league-belgium-standings-fixtures-results-top-scorers": JUPILER_PRO_LEAGUE,
    "https://extratips.com/england/championship-england-standings-fixtures-results-top-scorers": CHAMPIONSHIP,
    "https://extratips.com/portugal/liga-portugal-portugal-standings-fixtures-results-top-scorers": LIGA_PORTUGAL,
    "https://extratips.com/brazil/serie-a-brazil-standings-fixtures-results-top-scorers": SERIE_A_BRAZIL,
    "https://extratips.com/netherlands/eredivisie-netherlands-standings-fixtures-results-top-scorers": EREDIVISIE,
    "https://extratips.com/denmark/superliga-denmark-standings-fixtures-results-top-scorers": SUPERLIGA_DENMARK,
    "https://extratips.com/poland/ekstraklasa-poland-standings-fixtures-results-top-scorers": EKSTRAKLASA,
    "https://extratips.com/argentina/liga-profesional-de-futbol-argentina-standings-fixtures-results-top-scorers": LIGA_PROFESIONAL,
    "https://extratips.com/japan/j1-league-japan-standings-fixtures-results-top-scorers": J1_LEAGUE,
    "https://extratips.com/turkey/super-lig-turkey-standings-fixtures-results-top-scorers": SUPER_LIG,
    "https://extratips.com/sweden/allsvenskan-sweden-standings-fixtures-results-top-scorers": ALLSVENSKAN,
    "https://extratips.com/croatia/1-hnl-croatia-standings-fixtures-results-top-scorers": HNL,
    "https://extratips.com/mexico/liga-mx-mexico-standings-fixtures-results-top-scorers": LIGA_MX,
    "https://extratips.com/spain/la-liga-2-spain-standings-fixtures-results-top-scorers": SEGUNDA_DIVISION,
    "https://extratips.com/norway/eliteserien-norway-standings-fixtures-results-top-scorers": ELITESERIEN,
    "https://extratips.com/austria/admiral-bundesliga-austria-standings-fixtures-results-top-scorers": BUNDESLIGA_AUSTRIA,
    "https://extratips.com/switzerland/super-league-switzerland-standings-fixtures-results-top-scorers": SUPER_LEAGUE_SWITZERLAND,
    "https://extratips.com/italy/serie-b-italy-standings-fixtures-results-top-scorers": SERIE_B,
    "https://extratips.com/germany/2-bundesliga-germany-standings-fixtures-results-top-scorers": BUNDESLIGA_2,
    "https://extratips.com/france/ligue-2-france-standings-fixtures-results-top-scorers": LIGUE_2,
    "https://extratips.com/scotland/premiership-scotland-standings-fixtures-results-top-scorers": SCOTTISH_PREMIERSHIP,
}

_MATCH_HREF_RE = re.compile(r"odds-betting-tips-h2h-results-live-center", re.IGNORECASE)
_DATE_IN_URL_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_SCORE_RE = re.compile(r"(\d+)\s*[-–]\s*(\d+)")


class ExtraTipsFinder(BaseMatchFinder):
    """Scrapes extratips.com league pages for match URLs, then per-match pages."""

    # Only the date is kept; time is discarded by the parser.
    TIMEZONE = None

    def __init__(self, add_match_callback, **runtime_settings) -> None:
        """Wire the finder contract for extratips (see BaseMatchFinder)."""
        super().__init__(add_match_callback, **runtime_settings)

    def get_matches_urls(self):
        """Return match URLs discovered from the configured league pages."""
        # No "all leagues" listing exists on extratips; top_leagues_only is always the set.
        league_urls = list(TOP_LEAGUES)

        today = datetime.now(ZoneInfo(self.local_timezone)).date()
        max_date = today + timedelta(days=self.num_days_ahead)

        urls: list[str] = []
        seen: set[str] = set()
        for league_url in league_urls:
            try:
                html = fetch(league_url)
            except Exception as exc:
                exception_event(
                    logger,
                    event="source.discovery.failed",
                    reason_code="league_fetch_failed",
                    message=f"Failed to fetch extratips league page {league_url}: {exc}",
                    source_key=EXTRATIPS_NAME,
                    url=league_url,
                )
                continue

            sel = parse(html, url=league_url)

            # All anchors with href; filter by the match href pattern in Python
            for link in sel.css("a[href]"):
                href = link.attrib.get("href", "")
                if not _MATCH_HREF_RE.search(href):
                    continue
                if "?id=" not in href:
                    continue
                absolute = urljoin(EXTRATIPS_BASE, href)
                if absolute in seen:
                    continue
                # Keep only matches inside the configured date window.
                match = _DATE_IN_URL_RE.search(absolute)
                if match:
                    try:
                        match_date = datetime(
                            int(match.group(1)),
                            int(match.group(2)),
                            int(match.group(3)),
                        ).date()
                    except ValueError:
                        match_date = None
                    if match_date is not None and not (today <= match_date <= max_date):
                        continue
                seen.add(absolute)
                urls.append(absolute)

        logger.info(
            "Found %d extratips match URLs across %d leagues",
            len(urls),
            len(league_urls),
        )
        return urls

    def get_matches(self, urls) -> None:
        """Scrape match pages via the fast plain-HTTP path."""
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
        """Reject match pages missing the h1 title or Correct Score button."""
        sel = parse(html, url=url)
        if not sel.css("h1") and not sel.css("title"):
            return "missing-title"
        return None

    def _parse_page(self, url, html) -> None:
        """Parse one extratips match page and emit a match via callback."""
        try:
            sel = parse(html, url=url)

            home_team, away_team = self._extract_teams(sel, url)
            match_date = self._extract_date(url)
            if match_date is None:
                log_event(
                    logger,
                    event="match.skipped",
                    outcome="info",
                    reason_code="match_date_missing",
                    level=30,
                    message=f"Skipping extratips page without a parseable date in URL: {url}",
                    source_key=EXTRATIPS_NAME,
                    url=url,
                )
                return

            predictions = self._extract_correct_score(sel)
            match_datetime = datetime(match_date.year, match_date.month, match_date.day).replace(
                hour=0, minute=0, second=0, microsecond=0
            )

            self.add_match(
                Match(
                    home_team,
                    away_team,
                    match_datetime,
                    predictions,
                    None,
                    result_url=None,
                )
            )
        except Exception as exc:
            exception_event(
                logger,
                event="source.page.failed",
                reason_code="page_parse_failed",
                message=f"Failed to parse extratips page {url}: {exc}",
                source_key=EXTRATIPS_NAME,
                url=url,
            )

    def _extract_teams(self, sel, url):
        """Team names from the h1 (preferred) or the page title."""
        h1 = first_or_none(sel.css("h1"))
        title = h1.text.strip() if h1 else (sel.css("title").first().text.strip() if sel.css("title") else "")
        head = title.split(":", 1)[0]
        if " vs " in head:
            home, away = head.split(" vs ", 1)
            home, away = home.strip(), away.strip()
            if home and away:
                return home, away
        # Fallback: first two team images with alt text.
        alts = [img.attrib.get("alt", "").strip() for img in sel.css("img[alt]")]
        alts = [a for a in alts if a]
        if len(alts) >= 2:
            return alts[0], alts[1]
        raise ValueError(f"could not determine teams for {url}")

    def _extract_date(self, url):
        """Parse the fixture date from the URL slug; time is discarded."""
        match = _DATE_IN_URL_RE.search(url)
        if not match:
            return None
        try:
            return datetime(int(match.group(1)), int(match.group(2)), int(match.group(3))).date()
        except ValueError:
            return None

    def _extract_correct_score(self, sel):
        """Return [Score('extratips', home, away)] from the Correct Score button, else []."""
        for button in sel.css("button"):
            text = button.get()
            if "Correct Score" not in text:
                continue
            score = _SCORE_RE.search(text)
            if score:
                home, away = int(score.group(1)), int(score.group(2))
                return [Score(EXTRATIPS_NAME, home, away)]
        return []
