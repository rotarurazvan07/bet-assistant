"""Finder registry mapping crawler keys to finder classes."""

from .BaseMatchFinder import BaseMatchFinder
from .BetClanFinder import BetClanFinder
from .BetExplorerFinder import BetExplorerFinder
from .EaglePredictFinder import EaglePredictFinder
from .ExtraTipsFinder import ExtraTipsFinder
from .FootballBettingTipsFinder import FootballBettingTipsFinder
from .FootballPredictionsFinder import FootballPredictionsFinder
from .FootballSuperTipsFinder import FootballSuperTipsFinder
from .ForebetFinder import ForebetFinder
from .LegitPredictFinder import LegitPredictFinder
from .OddsPortalFinder import OddsPortalFinder
from .OneMillionPredictionsFinder import OneMillionPredictionsFinder
from .PredictzFinder import PredictzFinder
from .ScorePredictorFinder import ScorePredictorFinder
from .SoccervitalFinder import SoccervitalFinder
from .VitibetFinder import VitibetFinder
from .WhoScoredFinder import WhoScoredFinder
from .WinDrawWinFinder_per_league import WinDrawWinFinder_per_league
from .WinDrawWinFinder_per_match import WinDrawWinFinder_per_match
from .xGScoreFinder import xGScoreFinder

__all__ = [
    "BaseMatchFinder",
    "BetClanFinder",
    "BetExplorerFinder",
    "EaglePredictFinder",
    "ExtraTipsFinder",
    "FootballBettingTipsFinder",
    "FootballPredictionsFinder",
    "FootballSuperTipsFinder",
    "ForebetFinder",
    "LegitPredictFinder",
    "OddsPortalFinder",
    "OneMillionPredictionsFinder",
    "PredictzFinder",
    "ScorePredictorFinder",
    "SoccervitalFinder",
    "VitibetFinder",
    "WhoScoredFinder",
    "WinDrawWinFinder_per_league",
    "WinDrawWinFinder_per_match",
    "xGScoreFinder",
]
