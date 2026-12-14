"""Lazy bridge from framework validation to the BetExplorer scraper."""

from collections.abc import Sequence

from bet_framework.core.live_data import LiveMatchData
from bet_framework.markets.enums import MarketKey, MarketType


def fetch_betexplorer_live_data(
    url: str,
    picks: Sequence[tuple[MarketKey, MarketType]],
    *,
    timeout: float,
) -> LiveMatchData | None:
    """Load BetExplorer's finder only when result data is requested."""
    from bet_crawler.finders.BetExplorerFinder import fetch_live_match_data

    return fetch_live_match_data(url, picks, timeout=timeout)
