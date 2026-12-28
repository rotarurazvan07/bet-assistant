"""Match finder for eaglepredict.com predictions (scrape-kit v0.4.0)."""

import re
from datetime import datetime

from scrape_kit import fetch
from scrape_kit.errors import FetcherError
from scrape_kit.parse import parse

from bet_crawler.crawler_logging import get_logger, log_event

logger = get_logger(__name__)

from bet_framework.core.Match import *

from ._parse_utils import first_or_none
from .BaseMatchFinder import BaseMatchFinder

EAGLEPREDICT_URL = "https://eaglepredict.com/predictions/correct-score/"
EAGLEPREDICT_NAME = "eaglepredict"


class EaglePredictFinder(BaseMatchFinder):
    """Scrapes eaglepredict.com daily prediction pages using scrape_kit.parse."""

    def __init__(self, add_match_callback, **runtime_settings) -> None:
        """Wire the finder contract for eaglepredict (see BaseMatchFinder)."""
        super().__init__(add_match_callback, **runtime_settings)

    def get_matches_urls(self):
        """Return eaglepredict fixture-page URLs for configured leagues."""
        return [EAGLEPREDICT_URL]

    def get_matches(self, urls=None) -> None:
        """Scrape all eaglepredict URLs and emit matches via callback."""
        page = fetch(EAGLEPREDICT_URL, stealthy_headers=False)
        self._parse_page(None, page)

    def _parse_page(self, _, html) -> None:
        """Parse the EaglePredict page and extract match data."""
        sel = parse(html, url=EAGLEPREDICT_URL)
        MONTHS = self._get_month_mapping()
        seen = set()
        current_date = None

        # Walk leaf text nodes in document order (mirrors BeautifulSoup's
        # NavigableString iteration): date headings and correct-score labels
        # are always direct text leaves.
        for el in sel.css("*"):
            text = el.text.strip()
            if not text:
                continue

            # Check for date heading: "Wed - 23 Dec 2026"
            date_info = self._extract_date(text, MONTHS)
            if date_info:
                current_date = date_info
                continue

            # Only consider text containing the Correct Score label; other
            # leaf text is ignored (no log noise).
            if "Correct Score:" not in text:
                continue

            score_match = re.search(r"(\d+)\s*-\s*(\d+)", text)
            if not score_match:
                log_event(
                    logger,
                    event="match.skipped",
                    outcome="warning",
                    reason_code="score_not_found",
                    level=30,
                    message="Skipping EaglePredict candidate: correct score could not be parsed",
                    candidate=text,
                )
                continue

            self._emit_scored_match(el, score_match, current_date, seen)

    def _emit_scored_match(self, score_el, score_match, current_date, seen) -> None:
        """Resolve one scored element to a match and emit it (skips on any gap)."""
        # Walk up the tree to find a container with 2+ team images.
        container = None
        current = score_el
        for _ in range(10):
            try:
                parent = first_or_none(current.xpath(".."))
            except FetcherError:
                break
            if parent is None:
                break
            try:
                imgs = parent.css("img")
            except FetcherError:
                break
            if len(imgs) >= 2:
                container = parent
                break
            current = parent
        if container is None:
            log_event(
                logger,
                event="match.skipped",
                outcome="warning",
                reason_code="match_container_missing",
                level=30,
                message="Skipping EaglePredict candidate: match container missing",
                candidate=str(score_el).strip(),
            )
            return

        teams = self._extract_teams(container)
        if len(teams) < 2:
            log_event(
                logger,
                event="match.skipped",
                outcome="warning",
                reason_code="teams_missing",
                level=30,
                message="Skipping EaglePredict candidate: fewer than two teams found",
                candidate=str(score_el).strip(),
            )
            return

        home, away = teams

        local_time = self._extract_time(container)
        if not (current_date and local_time):
            log_event(
                logger,
                event="match.skipped",
                outcome="warning",
                reason_code="date_or_time_missing",
                level=30,
                message=f"Skipping EaglePredict candidate {home} vs {away}: date or time missing",
            )
            return

        try:
            dt = self._build_datetime(current_date, local_time)
        except (ValueError, TypeError) as exc:
            log_event(
                logger,
                event="match.skipped",
                outcome="warning",
                reason_code="invalid_datetime",
                level=30,
                message=f"Skipping EaglePredict candidate {home} vs {away}: invalid date/time ({exc})",
                error_type=type(exc).__name__,
                error_message=str(exc),
            )
            return

        key = (home.lower(), away.lower(), dt)
        if key in seen:
            log_event(
                logger,
                event="match.skipped",
                outcome="warning",
                reason_code="duplicate_match",
                level=30,
                message=f"Skipping duplicate EaglePredict candidate {home} vs {away} ({dt})",
                match_id=f"{home}|{away}|{dt}",
            )
            return
        seen.add(key)

        self._create_and_add_match(home, away, dt, score_match)

    def _get_month_mapping(self) -> dict[str, int]:
        """Return mapping of month abbreviations to numbers."""
        return {
            "Jan": 1,
            "Feb": 2,
            "Mar": 3,
            "Apr": 4,
            "May": 5,
            "Jun": 6,
            "Jul": 7,
            "Aug": 8,
            "Sep": 9,
            "Oct": 10,
            "Nov": 11,
            "Dec": 12,
        }

    def _extract_date(self, text: str, months: dict[str, int]) -> tuple[int, int, int] | None:
        """Extract date tuple (year, month, day) from text. Returns None if not a date."""
        m = re.match(r"\w{3}\s*-\s*(\d{1,2})\s+(\w{3})\s+(\d{4})", text)
        if m:
            d, mth, y = m.groups()
            month = months.get(mth.title())
            if month is None:
                log_event(
                    logger,
                    event="source.date_heading.invalid",
                    outcome="warning",
                    reason_code="unknown_month_name",
                    level=30,
                    message=f"Ignoring unrecognized EaglePredict date heading: {text}",
                    heading=text,
                )
                return None
            return (int(y), month, int(d))
        return None

    def _extract_teams(self, container) -> list[str]:
        """Extract team names from image alt attributes in the container."""
        teams = []
        for img in container.css("img"):
            alt = img.attrib.get("alt", "").replace(" Logo", "").strip()
            if alt and alt not in teams:
                teams.append(alt)
            if len(teams) == 2:
                break
        return teams

    def _extract_time(self, container) -> str | None:
        """Extract time string (HH:MM) from container. Returns None if not found."""
        for el in container.css("*"):
            t = el.text.strip()
            if re.fullmatch(r"\d{2}:\d{2}", t):
                return t
        return None

    def _build_datetime(self, date_tuple: tuple[int, int, int], time_str: str) -> datetime:
        """Build datetime object from date tuple and time string."""
        h, m = map(int, time_str.split(":"))
        return datetime(date_tuple[0], date_tuple[1], date_tuple[2], 0, 0)

    def _create_and_add_match(self, home: str, away: str, dt: datetime, score_match) -> None:
        """Create Match object and add it via callback."""
        self.add_match(
            Match(
                home,
                away,
                dt,
                [
                    Score(
                        EAGLEPREDICT_NAME,
                        score_match.group(1),
                        score_match.group(2),
                    )
                ],
                odds=None,
                result_url=None,
            )
        )
