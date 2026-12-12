"""Provider contract for match results and live odds used during slip validation."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from bet_framework.markets.enums import MarketKey, MarketType


@dataclass(frozen=True)
class LiveMatchData:
    """Match score and minute; a missing minute marks a finished scored match."""

    score: str | None
    minute: str | None
    live_odds: Mapping[tuple[MarketKey, MarketType], float]


class LiveMatchDataProvider(Protocol):
    """Fetch result data for one match within the supplied timeout.

    Return None when the match is unsupported, not started, or has no result.
    A non-None result with a minute is live; without a minute it must contain
    the final score.
    """

    def __call__(
        self,
        url: str,
        picks: Sequence[tuple[MarketKey, MarketType]],
        *,
        timeout: float,
    ) -> LiveMatchData | None: ...
