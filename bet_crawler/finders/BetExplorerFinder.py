"""Match finder for betexplorer.com odds pages."""

import json
import math
import re
import threading
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextvars import copy_context
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup
from scrape_kit import fetch

from bet_crawler.crawler_logging import exception_event, get_logger, log_event
from bet_framework.core.live_data import LiveMatchData
from bet_framework.core.Match import Match, Odds
from bet_framework.markets.enums import MarketKey, MarketType

from ._parallel import balanced_chunks
from .BaseMatchFinder import BaseMatchFinder

logger = get_logger(__name__)

BETEXPLORER_URL = ""
BETEXPLORER_NAME = "betexplorer"
_ODDS_REQUEST_TIMEOUT_SECONDS = 5
_ODDS_MARKETS = ("1x2", "bts", "dc", "ou")

TOP_LEAGUES = [
    "https://www.betexplorer.com/football/europe/champions-league/",
    "https://www.betexplorer.com/football/europe/europa-league/",
    "https://www.betexplorer.com/football/europe/conference-league/",
    "https://www.betexplorer.com/football/england/premier-league/",
    "https://www.betexplorer.com/football/italy/serie-a/",
    "https://www.betexplorer.com/football/spain/laliga/",
    "https://www.betexplorer.com/football/germany/bundesliga/",
    "https://www.betexplorer.com/football/france/ligue-1/",
    "https://www.betexplorer.com/football/belgium/jupiler-pro-league/",
    "https://www.betexplorer.com/football/england/championship/",
    "https://www.betexplorer.com/football/portugal/liga-portugal/",
    "https://www.betexplorer.com/football/brazil/serie-a-betano/",
    "https://www.betexplorer.com/football/usa/mls/",
    "https://www.betexplorer.com/football/netherlands/eredivisie/",
    "https://www.betexplorer.com/football/denmark/superliga/",
    "https://www.betexplorer.com/football/poland/ekstraklasa/",
    "https://www.betexplorer.com/football/argentina/liga-profesional/",
    "https://www.betexplorer.com/football/japan/j1-league/",
    "https://www.betexplorer.com/football/turkey/super-lig/",
    "https://www.betexplorer.com/football/sweden/allsvenskan/",
    "https://www.betexplorer.com/football/croatia/hnl/",
    "https://www.betexplorer.com/football/mexico/liga-mx/",
    "https://www.betexplorer.com/football/spain/laliga2/",
    "https://www.betexplorer.com/football/norway/eliteserien/",
    "https://www.betexplorer.com/football/austria/bundesliga/",
    "https://www.betexplorer.com/football/switzerland/super-league/",
    "https://www.betexplorer.com/football/italy/serie-b/",
    "https://www.betexplorer.com/football/germany/2-bundesliga/",
    "https://www.betexplorer.com/football/france/ligue-2/",
    "https://www.betexplorer.com/football/scotland/premiership/",
]

ALL_LINKS = [
    "https://www.betexplorer.com/football/albania/abissnet-superiore/",
    "https://www.betexplorer.com/football/albania/kategoria-e-pare/",
    "https://www.betexplorer.com/football/argentina/liga-profesional/",
    "https://www.betexplorer.com/football/argentina/primera-nacional/",
    "https://www.betexplorer.com/football/argentina/primera-b/",
    "https://www.betexplorer.com/football/argentina/primera-c/",
    "https://www.betexplorer.com/football/argentina/copa-argentina/",
    "https://www.betexplorer.com/football/argentina/reserve-league/",
    "https://www.betexplorer.com/football/argentina/primera-a-women/",
    "https://www.betexplorer.com/football/armenia/first-league/",
    "https://www.betexplorer.com/football/aruba/division-di-honor/",
    "https://www.betexplorer.com/football/asia/afc-champions-league-2/",
    "https://www.betexplorer.com/football/australia/a-league/",
    "https://www.betexplorer.com/football/australia/npl-act/",
    "https://www.betexplorer.com/football/australia/npl-northern-nsw/",
    "https://www.betexplorer.com/football/australia/npl-nsw/",
    "https://www.betexplorer.com/football/australia/npl-queensland/",
    "https://www.betexplorer.com/football/australia/npl-south-australia/",
    "https://www.betexplorer.com/football/australia/npl-victoria/",
    "https://www.betexplorer.com/football/australia/nsw-league-one/",
    "https://www.betexplorer.com/football/australia/queensland-premier-league/",
    "https://www.betexplorer.com/football/australia/sa-state-league/",
    "https://www.betexplorer.com/football/australia/victoria-premier-league/",
    "https://www.betexplorer.com/football/australia/victoria-premier-league-2/",
    "https://www.betexplorer.com/football/australia/a-league-women/",
    "https://www.betexplorer.com/football/australia-oceania/ofc-pro-league/",
    "https://www.betexplorer.com/football/austria/bundesliga/",
    "https://www.betexplorer.com/football/austria/2-liga/",
    "https://www.betexplorer.com/football/bahrain/premier-league/",
    "https://www.betexplorer.com/football/barbados/premier-league/",
    "https://www.betexplorer.com/football/belarus/vysshaya-liga/",
    "https://www.betexplorer.com/football/belarus/belarusian-cup/",
    "https://www.betexplorer.com/football/belgium/jupiler-pro-league/",
    "https://www.betexplorer.com/football/belgium/belgian-cup/",
    "https://www.betexplorer.com/football/belgium/pro-league-u21/",
    "https://www.betexplorer.com/football/bolivia/division-profesional/",
    "https://www.betexplorer.com/football/brazil/serie-a-betano/",
    "https://www.betexplorer.com/football/brazil/serie-b/",
    "https://www.betexplorer.com/football/brazil/serie-c/",
    "https://www.betexplorer.com/football/brazil/serie-d/",
    "https://www.betexplorer.com/football/brazil/catarinense-2/",
    "https://www.betexplorer.com/football/brazil/cearense-2/",
    "https://www.betexplorer.com/football/brazil/paranaense-2/",
    "https://www.betexplorer.com/football/brazil/paulista-a2/",
    "https://www.betexplorer.com/football/brazil/copa-betano-do-brasil/",
    "https://www.betexplorer.com/football/brazil/brasileiro-u20/",
    "https://www.betexplorer.com/football/brazil/kings-league-brazil/",
    "https://www.betexplorer.com/football/brazil/brasileiro-women/",
    "https://www.betexplorer.com/football/bulgaria/efbet-league/",
    "https://www.betexplorer.com/football/bulgaria/vtora-liga/",
    "https://www.betexplorer.com/football/cameroon/elite-two/",
    "https://www.betexplorer.com/football/canada/canadian-premier-league/",
    "https://www.betexplorer.com/football/canada/championship/",
    "https://www.betexplorer.com/football/chile/liga-de-primera/",
    "https://www.betexplorer.com/football/chile/liga-de-ascenso/",
    "https://www.betexplorer.com/football/chile/segunda-division/",
    "https://www.betexplorer.com/football/chile/copa-de-la-liga/",
    "https://www.betexplorer.com/football/china/super-league/",
    "https://www.betexplorer.com/football/colombia/primera-a/",
    "https://www.betexplorer.com/football/colombia/primera-b/",
    "https://www.betexplorer.com/football/colombia/copa-colombia/",
    "https://www.betexplorer.com/football/colombia/liga-women/",
    "https://www.betexplorer.com/football/costa-rica/primera-division/",
    "https://www.betexplorer.com/football/costa-rica/liga-de-ascenso/",
    "https://www.betexplorer.com/football/croatia/hnl/",
    "https://www.betexplorer.com/football/croatia/croatian-cup/",
    "https://www.betexplorer.com/football/croatia/1-hnl-women/",
    "https://www.betexplorer.com/football/cyprus/cyprus-league/",
    "https://www.betexplorer.com/football/czech-republic/chance-liga/",
    "https://www.betexplorer.com/football/czech-republic/chnl/",
    "https://www.betexplorer.com/football/czech-republic/3-cfl-group-a/",
    "https://www.betexplorer.com/football/denmark/superliga/",
    "https://www.betexplorer.com/football/denmark/1st-division/",
    "https://www.betexplorer.com/football/denmark/2nd-division/",
    "https://www.betexplorer.com/football/denmark/landspokal-cup/",
    "https://www.betexplorer.com/football/dominican-republic/ldf/",
    "https://www.betexplorer.com/football/ecuador/liga-pro/",
    "https://www.betexplorer.com/football/ecuador/serie-b/",
    "https://www.betexplorer.com/football/egypt/premier-league/",
    "https://www.betexplorer.com/football/egypt/division-2-a/",
    "https://www.betexplorer.com/football/el-salvador/primera-division/",
    "https://www.betexplorer.com/football/england/premier-league/",
    "https://www.betexplorer.com/football/england/championship/",
    "https://www.betexplorer.com/football/england/league-one/",
    "https://www.betexplorer.com/football/england/league-two/",
    "https://www.betexplorer.com/football/england/fa-cup/",
    "https://www.betexplorer.com/football/england/fa-trophy/",
    "https://www.betexplorer.com/football/england/professional-development-league/",
    "https://www.betexplorer.com/football/england/wsl/",
    "https://www.betexplorer.com/football/estonia/meistriliiga/",
    "https://www.betexplorer.com/football/estonia/esiliiga/",
    "https://www.betexplorer.com/football/ethiopia/premier-league/",
    "https://www.betexplorer.com/football/finland/veikkausliiga/",
    "https://www.betexplorer.com/football/finland/ykkosliiga/",
    "https://www.betexplorer.com/football/france/ligue-1/",
    "https://www.betexplorer.com/football/france/national/",
    "https://www.betexplorer.com/football/france/premiere-ligue-women/",
    "https://www.betexplorer.com/football/gambia/gfa-league/",
    "https://www.betexplorer.com/football/georgia/crystalbet-erovnuli-liga/",
    "https://www.betexplorer.com/football/germany/bundesliga/",
    "https://www.betexplorer.com/football/germany/2-bundesliga/",
    "https://www.betexplorer.com/football/germany/3-liga/",
    "https://www.betexplorer.com/football/germany/oberliga-hamburg/",
    "https://www.betexplorer.com/football/germany/oberliga-niedersachsen/",
    "https://www.betexplorer.com/football/germany/bundesliga-women/",
    "https://www.betexplorer.com/football/greece/super-league/",
    "https://www.betexplorer.com/football/guatemala/liga-nacional/",
    "https://www.betexplorer.com/football/honduras/liga-nacional/",
    "https://www.betexplorer.com/football/hungary/nb-i/",
    "https://www.betexplorer.com/football/iceland/besta-deild-karla/",
    "https://www.betexplorer.com/football/iceland/besta-deild-women/",
    "https://www.betexplorer.com/football/india/isl/",
    "https://www.betexplorer.com/football/india/i-league/",
    "https://www.betexplorer.com/football/indonesia/super-league/",
    "https://www.betexplorer.com/football/iran/azadegan-league/",
    "https://www.betexplorer.com/football/iraq/stars-league/",
    "https://www.betexplorer.com/football/ireland/premier-division/",
    "https://www.betexplorer.com/football/ireland/division-1/",
    "https://www.betexplorer.com/football/israel/ligat-ha-al/",
    "https://www.betexplorer.com/football/israel/leumit-league/",
    "https://www.betexplorer.com/football/italy/serie-a/",
    "https://www.betexplorer.com/football/italy/serie-b/",
    "https://www.betexplorer.com/football/italy/serie-d-group-c/",
    "https://www.betexplorer.com/football/italy/serie-d-group-f/",
    "https://www.betexplorer.com/football/italy/coppa-italia/",
    "https://www.betexplorer.com/football/jamaica/premier-league/",
    "https://www.betexplorer.com/football/japan/j1-league/",
    "https://www.betexplorer.com/football/japan/j2-j3-league/",
    "https://www.betexplorer.com/football/japan/nadeshiko-league-women/",
    "https://www.betexplorer.com/football/kazakhstan/kazakhstan-cup/",
    "https://www.betexplorer.com/football/kuwait/premier-league/",
    "https://www.betexplorer.com/football/kyrgyzstan/premier-liga/",
    "https://www.betexplorer.com/football/latvia/virsliga/",
    "https://www.betexplorer.com/football/lithuania/toplyga/",
    "https://www.betexplorer.com/football/lithuania/i-lyga/",
    "https://www.betexplorer.com/football/malawi/super-league/",
    "https://www.betexplorer.com/football/malaysia/super-league/",
    "https://www.betexplorer.com/football/mauritania/ligue-1/",
    "https://www.betexplorer.com/football/mexico/liga-mx/",
    "https://www.betexplorer.com/football/mexico/liga-de-expansion-mx/",
    "https://www.betexplorer.com/football/mexico/liga-mx-women/",
    "https://www.betexplorer.com/football/morocco/botola-pro/",
    "https://www.betexplorer.com/football/netherlands/eredivisie/",
    "https://www.betexplorer.com/football/niger/super-ligue/",
    "https://www.betexplorer.com/football/northern-ireland/nifl-premiership/",
    "https://www.betexplorer.com/football/norway/eliteserien/",
    "https://www.betexplorer.com/football/norway/obos-ligaen/",
    "https://www.betexplorer.com/football/norway/division-3-group-1/",
    "https://www.betexplorer.com/football/norway/division-3-group-2/",
    "https://www.betexplorer.com/football/norway/division-3-group-3/",
    "https://www.betexplorer.com/football/norway/division-3-group-4/",
    "https://www.betexplorer.com/football/norway/division-3-group-6/",
    "https://www.betexplorer.com/football/norway/toppserien-women/",
    "https://www.betexplorer.com/football/oman/professional-league/",
    "https://www.betexplorer.com/football/panama/lpf/",
    "https://www.betexplorer.com/football/paraguay/copa-de-primera/",
    "https://www.betexplorer.com/football/paraguay/division-intermedia/",
    "https://www.betexplorer.com/football/peru/liga-1/",
    "https://www.betexplorer.com/football/peru/liga-2/",
    "https://www.betexplorer.com/football/poland/ekstraklasa/",
    "https://www.betexplorer.com/football/poland/division-1/",
    "https://www.betexplorer.com/football/poland/division-2/",
    "https://www.betexplorer.com/football/poland/iii-liga-group-i/",
    "https://www.betexplorer.com/football/poland/iii-liga-group-ii/",
    "https://www.betexplorer.com/football/poland/iii-liga-group-iii/",
    "https://www.betexplorer.com/football/poland/iii-liga-group-iv/",
    "https://www.betexplorer.com/football/portugal/liga-portugal/",
    "https://www.betexplorer.com/football/portugal/liga-portugal-2/",
    "https://www.betexplorer.com/football/portugal/taca-revelacao-u23/",
    "https://www.betexplorer.com/football/romania/superliga/",
    "https://www.betexplorer.com/football/romania/liga-2/",
    "https://www.betexplorer.com/football/romania/romanian-cup/",
    "https://www.betexplorer.com/football/russia/premier-league/",
    "https://www.betexplorer.com/football/russia/fnl/",
    "https://www.betexplorer.com/football/russia/fnl-2-division-b-group-2/",
    "https://www.betexplorer.com/football/saudi-arabia/saudi-professional-league/",
    "https://www.betexplorer.com/football/scotland/premiership/",
    "https://www.betexplorer.com/football/scotland/championship/",
    "https://www.betexplorer.com/football/scotland/league-one/",
    "https://www.betexplorer.com/football/scotland/league-two/",
    "https://www.betexplorer.com/football/scotland/highland-league/",
    "https://www.betexplorer.com/football/scotland/lowland-league/",
    "https://www.betexplorer.com/football/senegal/ligue-1/",
    "https://www.betexplorer.com/football/serbia/mozzart-bet-prva-liga/",
    "https://www.betexplorer.com/football/serbia/mozzart-serbian-cup/",
    "https://www.betexplorer.com/football/singapore/premier-league/",
    "https://www.betexplorer.com/football/slovakia/nike-liga/",
    "https://www.betexplorer.com/football/slovenia/prva-liga/",
    "https://www.betexplorer.com/football/slovenia/2-snl/",
    "https://www.betexplorer.com/football/south-africa/betway-premiership/",
    "https://www.betexplorer.com/football/south-korea/k-league-1/",
    "https://www.betexplorer.com/football/south-korea/k-league-2/",
    "https://www.betexplorer.com/football/south-korea/k3-league/",
    "https://www.betexplorer.com/football/south-korea/wk-league-women/",
    "https://www.betexplorer.com/football/spain/laliga/",
    "https://www.betexplorer.com/football/spain/laliga2/",
    "https://www.betexplorer.com/football/spain/liga-f-women/",
    "https://www.betexplorer.com/football/suriname/sml/",
    "https://www.betexplorer.com/football/sweden/allsvenskan/",
    "https://www.betexplorer.com/football/sweden/superettan/",
    "https://www.betexplorer.com/football/sweden/division-1-norra/",
    "https://www.betexplorer.com/football/sweden/division-1-sodra/",
    "https://www.betexplorer.com/football/sweden/division-2-norra-gotaland/",
    "https://www.betexplorer.com/football/sweden/division-2-sodra-gotaland/",
    "https://www.betexplorer.com/football/sweden/division-2-vastra-gotaland/",
    "https://www.betexplorer.com/football/sweden/svenska-cupen/",
    "https://www.betexplorer.com/football/sweden/allsvenskan-women/",
    "https://www.betexplorer.com/football/switzerland/super-league/",
    "https://www.betexplorer.com/football/switzerland/challenge-league/",
    "https://www.betexplorer.com/football/tanzania/ligi-kuu-bara/",
    "https://www.betexplorer.com/football/tunisia/ligue-professionnelle-1/",
    "https://www.betexplorer.com/football/tunisia/ligue-2/",
    "https://www.betexplorer.com/football/turkey/super-lig/",
    "https://www.betexplorer.com/football/turkey/1-lig/",
    "https://www.betexplorer.com/football/turkey/turkish-cup/",
    "https://www.betexplorer.com/football/turkey/super-lig-women/",
    "https://www.betexplorer.com/football/ukraine/premier-league/",
    "https://www.betexplorer.com/football/ukraine/persha-liga/",
    "https://www.betexplorer.com/football/ukraine/u19-league/",
    "https://www.betexplorer.com/football/united-arab-emirates/uae-league/",
    "https://www.betexplorer.com/football/united-arab-emirates/pro-league-u23/",
    "https://www.betexplorer.com/football/uruguay/liga-auf-uruguaya/",
    "https://www.betexplorer.com/football/uruguay/segunda-division/",
    "https://www.betexplorer.com/football/usa/mls/",
    "https://www.betexplorer.com/football/usa/mls-next-pro/",
    "https://www.betexplorer.com/football/usa/usl-league-one/",
    "https://www.betexplorer.com/football/usa/usl-league-two/",
    "https://www.betexplorer.com/football/usa/nwsl-women/",
    "https://www.betexplorer.com/football/venezuela/liga-futve/",
    "https://www.betexplorer.com/football/venezuela/liga-futve-2/",
    "https://www.betexplorer.com/football/zambia/super-league/",
]


_LIVE_MARKET_TABLES = {
    MarketType.RESULT: ("live_odds_1x2", {MarketKey.HOME: "1", MarketKey.DRAW: "x", MarketKey.AWAY: "2"}),
    MarketType.BTTS: ("live_odds_btts", {MarketKey.BTTS_YES: "yes", MarketKey.BTTS_NO: "no"}),
    MarketType.DOUBLE_CHANCE: ("live_odds_dc", {MarketKey.DC_1X: "1x", MarketKey.DC_12: "12", MarketKey.DC_X2: "x2"}),
}
_LIVE_OVER_UNDER_TABLES = {
    MarketType.OVER_UNDER_05: ("0.5", {MarketKey.OVER_05: "over", MarketKey.UNDER_05: "under"}),
    MarketType.OVER_UNDER_15: ("1.5", {MarketKey.OVER_15: "over", MarketKey.UNDER_15: "under"}),
    MarketType.OVER_UNDER_25: ("2.5", {MarketKey.OVER_25: "over", MarketKey.UNDER_25: "under"}),
    MarketType.OVER_UNDER_35: ("3.5", {MarketKey.OVER_35: "over", MarketKey.UNDER_35: "under"}),
    MarketType.OVER_UNDER_45: ("4.5", {MarketKey.OVER_45: "over", MarketKey.UNDER_45: "under"}),
}


def _parse_live_event_odds(
    event: Mapping[str, Any],
    market: MarketKey,
    market_type: MarketType,
) -> float | None:
    if market_type in _LIVE_OVER_UNDER_TABLES:
        line, selections = _LIVE_OVER_UNDER_TABLES[market_type]
        tables = event.get("live_odds_ou")
        line_data = tables.get(line) if isinstance(tables, Mapping) else None
        average = line_data.get("average") if isinstance(line_data, Mapping) else None
        selection = selections.get(market)
    else:
        table = _LIVE_MARKET_TABLES.get(market_type)
        if table is None:
            return None
        table_name, selections = table
        market_data = event.get(table_name)
        average = market_data.get("average") if isinstance(market_data, Mapping) else None
        selection = selections.get(market)

    price = average.get(selection) if selection and isinstance(average, Mapping) else None
    raw_value = price.get("value") if isinstance(price, Mapping) else None
    if not isinstance(raw_value, (str, int, float)) or isinstance(raw_value, bool):
        return None
    try:
        odds = float(raw_value)
    except (OverflowError, ValueError):
        return None
    return odds if math.isfinite(odds) and odds > 0 else None


def _finished_score_from_page(html: str, event_id: str) -> str | None:
    soup = BeautifulSoup(html, "html.parser")
    for script in soup.find_all("script", type="application/ld+json"):
        raw_json = script.string or script.get_text(strip=True)
        if not raw_json:
            continue
        try:
            data = json.loads(raw_json)
        except json.JSONDecodeError:
            continue

        if isinstance(data, list):
            events = data
        elif isinstance(data, Mapping):
            graph = data.get("@graph")
            events = graph if isinstance(graph, list) else [data]
        else:
            continue

        for event in events:
            if not isinstance(event, Mapping):
                continue
            event_type = event.get("@type", [])
            event_types = event_type if isinstance(event_type, list) else [event_type]
            event_url = event.get("url")
            if "SportsEvent" not in event_types or not isinstance(event_url, str):
                continue
            page_event_id = urlparse(event_url).path.rstrip("/").rsplit("/", 1)[-1]
            event_status = str(event.get("eventStatus", "")).rstrip("/").rsplit("/", 1)[-1]
            if page_event_id != event_id or event_status != "EventEnded":
                continue

            score_node = soup.select_one("#js-score, .list-details__item__score")
            score = score_node.get_text(strip=True) if score_node else ""
            return score if re.fullmatch(r"\d{1,2}:\d{1,2}", score) else None
    return None


def _fetch_finished_match_data(url: str, event_id: str, timeout: float) -> LiveMatchData | None:
    parsed_url = urlparse(url)
    hostname = (parsed_url.hostname or "").lower()
    request = Request(
        f"https://{hostname}{parsed_url.path}",
        headers={"Accept": "text/html", "Referer": url, "User-Agent": "Mozilla/5.0"},
    )
    with urlopen(request, timeout=timeout) as response:  # nosec B310
        html = response.read().decode("utf-8", errors="replace")
    score = _finished_score_from_page(html, event_id)
    return LiveMatchData(score=score, minute=None, live_odds={}) if score else None


def fetch_live_match_data(
    url: str,
    picks: Sequence[tuple[MarketKey, MarketType]],
    *,
    timeout: float,
) -> LiveMatchData | None:
    """Fetch a BetExplorer match result and requested live odds.

    A scored non-live event is returned with no minute to mark a final result.
    Ended match pages supply the final score after it disappears from live results.
    Unsupported, upcoming, or not-yet-resolved matches return None.
    """
    parsed_url = urlparse(url)
    hostname = (parsed_url.hostname or "").lower()
    if parsed_url.scheme not in {"http", "https"} or not (
        hostname == "betexplorer.com" or hostname.endswith(".betexplorer.com")
    ):
        return None
    event_id = parsed_url.path.rstrip("/").rsplit("/", 1)[-1]
    if not re.fullmatch(r"[A-Za-z0-9]+", event_id):
        return None
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be a positive finite number of seconds")

    endpoint = f"https://{hostname}/gres/ajax/live-results.php?GETeventId={event_id}"
    request = Request(
        endpoint,
        headers={
            "Accept": "application/json",
            "Referer": url,
            "User-Agent": "Mozilla/5.0",
        },
    )
    # The input hostname was restricted to BetExplorer before building this HTTPS URL.
    with urlopen(request, timeout=timeout) as response:  # nosec B310
        payload = json.loads(response.read().decode("utf-8"))

    events = payload.get("events") if isinstance(payload, Mapping) else None
    event = events.get(event_id) if isinstance(events, Mapping) else None
    if not isinstance(event, Mapping):
        return _fetch_finished_match_data(url, event_id, timeout)

    raw_score = event.get("score")
    score = raw_score if isinstance(raw_score, str) and re.fullmatch(r"\d{1,2}:\d{1,2}", raw_score) else None
    if event.get("finished") in (1, "1", True):
        if score:
            return LiveMatchData(score=score, minute=None, live_odds={})
        return _fetch_finished_match_data(url, event_id, timeout)
    if event.get("live_bet") == "y":
        raw_minute = event.get("minute")
        if isinstance(raw_minute, str) and raw_minute.isdigit():
            raw_minute = int(raw_minute)
        if isinstance(raw_minute, int) and not isinstance(raw_minute, bool) and raw_minute > 0:
            minute = f"{raw_minute}'"
        elif isinstance(raw_minute, int) and not isinstance(raw_minute, bool) and raw_minute == 0:
            minute = "HT"
        elif isinstance(raw_minute, str) and raw_minute.strip():
            minute = raw_minute.strip()
            if re.fullmatch(r"\d+(?:\+\d+)?", minute):
                minute = f"{minute}'"
            elif minute.casefold() in {"half-time", "half time"}:
                minute = "HT"
        else:
            minute = "LIVE"
    else:
        return _fetch_finished_match_data(url, event_id, timeout) if score else None

    live_odds = {}
    for market, market_type in dict.fromkeys(picks):
        value = _parse_live_event_odds(event, market, market_type)
        if value is not None:
            live_odds[(market, market_type)] = value
        else:
            logger.warning(
                "[BetExplorerFinder] live odds unavailable on %s for %s (%s)",
                url,
                market,
                market_type,
            )
    return LiveMatchData(score=score, minute=minute, live_odds=live_odds)


class BetExplorerFinder(BaseMatchFinder):
    """Finder for BetExplorer football match data and odds."""

    # TIMEZONE = BaseMatchFinder._detect_local_timezone()

    def __init__(self, add_match_callback, **runtime_settings) -> None:
        """Wire the finder contract for betexplorer (see BaseMatchFinder)."""
        super().__init__(add_match_callback, **runtime_settings)
        self._add_match_lock = threading.Lock()

    def get_matches_urls(self):
        """Return list of match URLs to scrape from BetExplorer."""
        urls = []

        for url in TOP_LEAGUES if self.top_leagues_only else ALL_LINKS:
            try:
                html = fetch(url)
                soup = BeautifulSoup(html, "html.parser")

                today = datetime.now(timezone.utc).date()
                max_date = today + timedelta(days=self.num_days_ahead)

                links = []
                for script in soup.find_all("script", type="application/ld+json"):
                    if not script.string:
                        continue
                    try:
                        data = json.loads(script.string)
                        # Normalize data to a list of candidates (handle list, @graph, or single object)
                        candidates = []
                        if isinstance(data, list):
                            candidates = data
                        elif isinstance(data, dict):
                            candidates = data.get("@graph", [data])

                        for event in candidates:
                            if not isinstance(event, dict):
                                log_event(
                                    logger,
                                    event="source.discovery.candidate_invalid",
                                    outcome="warning",
                                    reason_code="event_candidate_not_object",
                                    level=30,
                                    message=f"Ignoring non-object BetExplorer JSON-LD candidate on {url}",
                                    source_key="betexplorer",
                                    url=url,
                                )
                                continue

                            event_type = event.get("@type", [])
                            event_types = event_type if isinstance(event_type, list) else [event_type]
                            if event_types and "SportsEvent" not in event_types:
                                continue

                            match_url = event.get("url")
                            start_date_str = event.get("startDate")
                            if not match_url or not start_date_str:
                                log_event(
                                    logger,
                                    event="source.discovery.candidate_invalid",
                                    outcome="warning",
                                    reason_code="event_identity_missing",
                                    level=30,
                                    message="Ignoring BetExplorer SportsEvent without URL or startDate",
                                    source_key="betexplorer",
                                    url=match_url,
                                )
                                continue

                            # eventStatus: assume Scheduled if missing, otherwise check for 'Scheduled'
                            status = str(event.get("eventStatus", "Scheduled"))
                            if "Scheduled" not in status:
                                log_event(
                                    logger,
                                    event="source.discovery.candidate_skipped",
                                    outcome="info",
                                    reason_code="event_not_scheduled",
                                    level=20,
                                    message=f"Ignoring non-scheduled BetExplorer event ({status})",
                                    source_key="betexplorer",
                                    url=match_url,
                                )
                                continue
                            try:
                                match_date = datetime.fromisoformat(start_date_str.replace("Z", "+00:00")).date()
                            except (ValueError, TypeError, AttributeError) as exc:
                                log_event(
                                    logger,
                                    event="source.discovery.candidate_invalid",
                                    outcome="warning",
                                    reason_code="start_date_invalid",
                                    level=30,
                                    message=f"Ignoring BetExplorer event with invalid startDate {start_date_str!r}: {exc}",
                                    source_key="betexplorer",
                                    url=match_url,
                                    error_type=type(exc).__name__,
                                    error_message=str(exc),
                                )
                                continue
                            if today <= match_date <= max_date:
                                links.append(match_url)
                            else:
                                log_event(
                                    logger,
                                    event="source.discovery.candidate_skipped",
                                    outcome="info",
                                    reason_code="outside_date_window",
                                    level=20,
                                    message=f"Ignoring BetExplorer event outside date window ({match_date})",
                                    source_key="betexplorer",
                                    url=match_url,
                                )
                    except (json.JSONDecodeError, TypeError) as exc:
                        log_event(
                            logger,
                            event="source.discovery.candidate_invalid",
                            outcome="warning",
                            reason_code="invalid_json_ld",
                            level=30,
                            message=f"Ignoring malformed BetExplorer JSON-LD on {url}: {exc}",
                            source_key="betexplorer",
                            url=url,
                            error_type=type(exc).__name__,
                            error_message=str(exc),
                        )
                        continue

                links = list(dict.fromkeys(links))
                urls.extend(links)
                logger.info("Found %d match URLs on %s (total: %d)", len(links), url, len(urls))
            except Exception as e:
                exception_event(
                    logger,
                    event="source.discovery.failed",
                    reason_code="league_fetch_failed",
                    message=f"Failed to discover BetExplorer match URLs from {url}: {e}",
                    source_key="betexplorer",
                    url=url,
                )
                continue

        logger.info("Total URLs found: %d", len(urls))
        return list(set(urls))

    _DECIMAL = re.compile(r"^\d+(\.\d+)?$")

    def _extract_match_metadata(self, soup) -> tuple[str, str, datetime, str]:
        """Read teams, event ID, and scheduled date from the static match page."""
        teams = [node.get_text(strip=True) for node in soup.select(".list-details__item__title")]
        if len(teams) < 2 or not teams[0] or not teams[1]:
            raise ValueError("match page is missing home or away team")

        event_node = soup.select_one("#eventID[data-event-id]")
        event_id = event_node.get("data-event-id") if event_node else None
        if not isinstance(event_id, str) or not re.fullmatch(r"[A-Za-z0-9]+", event_id):
            raise ValueError("match page is missing a valid event ID")

        for script in soup.find_all("script", type="application/ld+json"):
            raw_json = script.string or script.get_text(strip=True)
            if not raw_json:
                continue
            try:
                data = json.loads(raw_json)
            except json.JSONDecodeError:
                continue
            if isinstance(data, list):
                candidates = data
            elif isinstance(data, Mapping):
                graph = data.get("@graph")
                if isinstance(graph, list):
                    candidates = graph
                elif isinstance(graph, Mapping):
                    candidates = [graph]
                else:
                    candidates = [data]
            else:
                continue
            for event in candidates:
                if not isinstance(event, Mapping):
                    continue
                event_type = event.get("@type", [])
                event_types = event_type if isinstance(event_type, list) else [event_type]
                if "SportsEvent" not in event_types:
                    continue
                start_date = event.get("startDate")
                if not isinstance(start_date, str):
                    continue
                try:
                    match_day = datetime.fromisoformat(start_date.replace("Z", "+00:00")).date()
                except ValueError:
                    continue
                return (
                    teams[0],
                    teams[1],
                    datetime.combine(match_day, datetime.min.time()),
                    event_id,
                )

        raise ValueError("match page is missing a valid SportsEvent startDate")

    def _fetch_market_fragment(self, event_id: str, match_url: str, market: str):
        """Fetch and decode a raw BetExplorer odds fragment for one market."""
        endpoint = f"https://www.betexplorer.com/match-odds/{event_id}/0/{market}/bestOdds/?lang=en"
        request = Request(
            endpoint,
            headers={
                "Accept": "application/json",
                "Referer": match_url,
                "User-Agent": "Mozilla/5.0",
            },
        )
        # This fixed HTTPS endpoint uses an event ID validated from the match page.
        with urlopen(request, timeout=_ODDS_REQUEST_TIMEOUT_SECONDS) as response:  # nosec B310
            payload = json.loads(response.read().decode("utf-8"))
        if not isinstance(payload, Mapping):
            raise ValueError("market response is not a JSON object")
        fragment = payload.get("odds")
        if not isinstance(fragment, str) or not fragment.strip():
            raise ValueError("market response has no odds HTML fragment")
        return BeautifulSoup(fragment, "html.parser")

    def _average_decimals(self, soup) -> list[float]:
        """Read market prices from raw API data attributes, with rendered-text fallback."""
        odds = []
        for element in soup.find_all("div", class_="oddsComparisonAll__average_text"):
            value = element.get("data-odd") or element.get_text(strip=True)
            if not isinstance(value, str) or not self._DECIMAL.fullmatch(value):
                continue
            odd = float(value)
            if math.isfinite(odd) and odd > 0:
                odds.append(odd)
        return odds

    def _average_ou_handicaps(self, soup):
        """Average Over/Under odds across all bookmaker rows per half-line.

        Returns tuple of 10 values (over_05, under_05, ..., over_45, under_45).
        Averages `data-odd` cells per half-line across all bookmakers.
        Skips non-numeric cells. Single row returns unchanged. Zero numeric rows -> None.
        """
        out = [None] * 10
        keys = ("0.50", "1.50", "2.50", "3.50", "4.50")
        buckets = {
            "0.50": (0, 1),
            "1.50": (2, 3),
            "2.50": (4, 5),
            "3.50": (6, 7),
            "4.50": (8, 9),
        }

        # Collect all bookmaker data-odd values per half-line
        handicap_data: dict[str, list[tuple[float | None, float | None]]] = {k: [] for k in keys}
        for key in keys:
            row = soup.select_one(f'[data-all-handicap="{key}"]')
            if not row:
                continue
            odd_vals = [
                elem.get("data-odd")
                for elem in row.find_all("div", class_="oddsComparisonAll__average_text", attrs={"data-odd": True})
                if elem.get("data-odd") and self._DECIMAL.match(elem.get("data-odd"))
            ]
            # Group into (over, under) pairs
            for i in range(0, len(odd_vals), 2):
                if i + 1 < len(odd_vals):
                    handicap_data[key].append((float(odd_vals[i]), float(odd_vals[i + 1])))
                else:
                    logger.warning("Dropped unpaired Over odd for handicap %s: %s", key, odd_vals[i])

        # Average per half-line
        for key, (oi, ui) in buckets.items():
            pairs = handicap_data[key]
            if not pairs:
                continue
            if len(pairs) == 1:
                out[oi], out[ui] = pairs[0]
            else:
                over_vals = [p[0] for p in pairs]
                under_vals = [p[1] for p in pairs]
                out[oi] = round(sum(over_vals) / len(over_vals), 2)
                out[ui] = round(sum(under_vals) / len(under_vals), 2)
        return tuple(out)

    def _process_url_batch(self, urls: list) -> None:
        """Fetch match pages and odds endpoints without starting a browser."""
        thread_name = threading.current_thread().name
        logger.info("[%s] Starting batch of %d URLs", thread_name, len(urls))

        for url in urls:
            try:
                soup = BeautifulSoup(fetch(url), "html.parser")
                home_team, away_team, match_date, event_id = self._extract_match_metadata(soup)
            except Exception as exc:
                exception_event(
                    logger,
                    event="match.parse.failed",
                    reason_code="match_page_invalid",
                    message=f"[{thread_name}] Failed to fetch or parse BetExplorer match page {url}: {exc}",
                    source_key="betexplorer",
                    url=url,
                )
                continue

            odds_by_market = {}
            with ThreadPoolExecutor(max_workers=len(_ODDS_MARKETS), thread_name_prefix="betexp-odds") as executor:
                futures = {
                    market: executor.submit(self._fetch_market_fragment, event_id, url, market) for market in _ODDS_MARKETS
                }
                for market, future in futures.items():
                    try:
                        odds_by_market[market] = future.result()
                    except Exception as exc:
                        log_event(
                            logger,
                            event="source.market_odds.failed",
                            outcome="warning",
                            reason_code="market_odds_fetch_failed",
                            level=30,
                            message=f"[{thread_name}] Failed to fetch BetExplorer {market} odds for {url}: {exc}",
                            source_key="betexplorer",
                            url=url,
                            market=market,
                            error_type=type(exc).__name__,
                            error_message=str(exc),
                        )

            odds_values = {}
            expected_counts = {"1x2": 3, "bts": 2, "dc": 3}
            for market, expected_count in expected_counts.items():
                fragment = odds_by_market.get(market)
                if fragment is None:
                    continue
                values = self._average_decimals(fragment)
                if len(values) < expected_count:
                    log_event(
                        logger,
                        event="source.market_odds.invalid",
                        outcome="warning",
                        reason_code="market_odds_values_missing",
                        level=30,
                        message=f"[{thread_name}] BetExplorer {market} response has fewer than {expected_count} odds for {url}",
                        source_key="betexplorer",
                        url=url,
                        market=market,
                        expected_count=expected_count,
                        actual_count=len(values),
                    )
                    continue
                odds_values[market] = values

            ou_fragment = odds_by_market.get("ou")
            ou_values = None
            if ou_fragment is not None:
                parsed_ou = self._average_ou_handicaps(ou_fragment)
                if all(value is not None for value in parsed_ou):
                    ou_values = parsed_ou
                else:
                    log_event(
                        logger,
                        event="source.market_odds.invalid",
                        outcome="warning",
                        reason_code="market_odds_values_missing",
                        level=30,
                        message=f"[{thread_name}] BetExplorer Over/Under response is missing one or more half-lines for {url}",
                        source_key="betexplorer",
                        url=url,
                        market="ou",
                    )

            result = odds_values.get("1x2", [])
            btts = odds_values.get("bts", [])
            double_chance = odds_values.get("dc", [])
            odds = Odds(
                home=result[0] if len(result) == 3 else None,
                draw=result[1] if len(result) == 3 else None,
                away=result[2] if len(result) == 3 else None,
                over_05=ou_values[0] if ou_values else None,
                under_05=ou_values[1] if ou_values else None,
                over_15=ou_values[2] if ou_values else None,
                under_15=ou_values[3] if ou_values else None,
                over_25=ou_values[4] if ou_values else None,
                under_25=ou_values[5] if ou_values else None,
                over_35=ou_values[6] if ou_values else None,
                under_35=ou_values[7] if ou_values else None,
                over_45=ou_values[8] if ou_values else None,
                under_45=ou_values[9] if ou_values else None,
                btts_yes=btts[0] if len(btts) == 2 else None,
                btts_no=btts[1] if len(btts) == 2 else None,
                dc_1x=double_chance[0] if len(double_chance) == 3 else None,
                dc_12=double_chance[1] if len(double_chance) == 3 else None,
                dc_x2=double_chance[2] if len(double_chance) == 3 else None,
            )
            logger.info("[%s] %s", thread_name, odds)

            match = Match(
                home_team=home_team,
                away_team=away_team,
                datetime=match_date,
                predictions=None,
                odds=odds,
                result_url=url,
            )
            with self._add_match_lock:
                self.add_match(match)

        logger.info("[%s] Batch complete", thread_name)

    def get_matches(self, urls) -> None:
        """Fetch match data and odds using bounded direct HTTP requests."""
        if not urls:
            return

        if self.max_concurrency <= 1:
            self._process_url_batch(urls)
            return

        chunks = balanced_chunks(urls, self.max_concurrency)

        logger.info(
            "Parallelizing %d URLs across %d workers (chunks: %s)",
            len(urls),
            len(chunks),
            [len(c) for c in chunks],
        )

        with ThreadPoolExecutor(max_workers=self.max_concurrency, thread_name_prefix="betexp") as executor:
            futures = {
                executor.submit(copy_context().run, self._process_url_batch, chunk): i for i, chunk in enumerate(chunks)
            }
            for future in as_completed(futures):
                chunk_idx = futures[future]
                try:
                    future.result()
                    logger.info("Worker %d finished successfully", chunk_idx)
                except Exception as e:
                    exception_event(
                        logger,
                        event="source.worker.failed",
                        reason_code="worker_batch_failed",
                        message=f"BetExplorer worker {chunk_idx} failed: {e}",
                        source_key="betexplorer",
                        worker=chunk_idx,
                    )
