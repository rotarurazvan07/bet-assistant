# Technical Requirements — Scrape-Kit v0.4.0 Crawler Rewrite

**Date:** 2026-12-26  
**Project:** bet-assistant  
**Status:** Draft  
**Related:** `docs/scrape-kit-v04-migration-analysis.md`, `docs/scrape-kit-upgrade-CS.md`

---

## 1. Requirements

### TR-1: Dependency upgrade

| ID | Requirement |
|----|-------------|
| TR-1.1 | bet-assistant installs scrape-kit from `git+https://github.com/rotarurazvan07/scrape-kit.git@v0.4.0` |
| TR-1.2 | `setup/runner.Dockerfile` runs `scrapling install` for browser binaries |
| TR-1.3 | `bet_dashboard/backend/requirements.txt` (or bet_crawler equivalent) pins scrape-kit @ v0.4.0 |
| TR-1.4 | `bs4`/`beautifulsoup4` removed from requirements after all finders are rewritten |

### TR-2: Configuration

| ID | Requirement |
|----|-------------|
| TR-2.1 | `config/scraper_config.yaml` gains `parser`, `browser`, `spider` sections (per v0.4.0 settings schema) |
| TR-2.2 | `crawl.py` calls `sk.configure(config_dir)` once at startup (shared fetcher instance) |
| TR-2.3 | Existing `status_retries`, `retry_indicators`, `block_indicators` preserved |

### TR-3: Finder rewrite (all 22 finders)

| ID | Requirement |
|----|-------------|
| TR-3.1 | Zero `from bs4 import BeautifulSoup` in `bet_crawler/finders/` |
| TR-3.2 | Every finder uses `from scrape_kit import parse, fetch, scrape, browser` (or subset) |
| TR-3.3 | `_parse_page(url, html)` uses `parse(html, url=url)` Selector, not BeautifulSoup |
| TR-3.4 | `get_matches_urls()` uses `parse.follow_links()` or `parse.extract_links()` for link discovery where applicable |
| TR-3.5 | `get_matches()` calls `sk.scrape(urls, callback, mode=..., max_concurrency=..., retry_hook=..., max_retries=...)` |
| TR-3.6 | Browser-based finders use `sk.browser()` + `InteractiveSession.wait_for_selector()` / `click()` / `scroll_to_bottom()` |
| TR-3.7 | `adaptive_select()` with `auto_save=True` used on at least one listing page per site category |
| TR-3.8 | Match output (teams, datetime, predictions, odds, league, result_url) byte-identical to pre-rewrite on same fixtures |
| TR-3.9 | `add_match()` callback signature unchanged; `BaseMatchFinder` logic untouched |

### TR-4: Testing

| ID | Requirement |
|----|-------------|
| TR-4.1 | Every rewritten finder has a test under `bet_crawler/tests/test_<finder>.py` |
| TR-4.2 | Tests use existing HTML fixtures + new fixtures for edge cases |
| TR-4.3 | Tests assert: match count, team names, datetimes, scores, odds, league |
| TR-4.4 | Tests cover: happy path, missing elements, blocked HTML, date-window exclusion, skip-pattern exclusion |
| TR-4.5 | `pytest` green on `bet_crawler/tests/` |
| TR-4.6 | Pipeline integration test (`test_pipeline_integration.py`) passes |

### TR-5: Pipeline compatibility

| ID | Requirement |
|----|-------------|
| TR-5.1 | `crawl.py` 5 modes unchanged: `prepare-scrape`, `scrape`, `merge`, `generate-slips`, `validate-slips` |
| TR-5.2 | `prepare_scrape()` still calls `crawler.get_matches_urls()` with 3 retries |
| TR-5.3 | `scrape()` still groups URLs by domain and creates one finder per domain |
| TR-5.4 | `MatchesManager` interface unchanged |

---

## 2. Finder inventory and rewrite effort

| # | Finder | Site | Mode | Est. LOC (current) | Est. LOC (target) | Adaptive selector? |
|---|--------|------|------|-------------------|-------------------|-------------------|
| 1 | ScorePredictorFinder | scorepredictor.com | fast | ~200 | ~90 | Yes (listing table) |
| 2 | WhoScoredFinder | whoscored.com | stealth/browser | ~180 | ~85 | Yes (fixture table) |
| 3 | WinDrawWinFinder_per_league | windrawwin.com | fast | ~160 | ~75 | Yes (league links) |
| 4 | WinDrawWinFinder_per_match | windrawwin.com | browser | ~195 | ~95 | Yes (match page) |
| 5 | ForebetFinder | forebet.com | browser | ~300 | ~110 | Yes (predictions table) |
| 6 | VitibetFinder | vitibet.com | fast | ~180 | ~85 | Yes |
| 7 | PredictzFinder | predictz.com | fast | ~170 | ~80 | Yes |
| 8 | FootballBettingTipsFinder | footballbettingtips.com | fast | ~160 | ~75 | Yes |
| 9 | xGScoreFinder | xgscore.com | fast | ~150 | ~70 | Yes |
| 10 | EaglePredictFinder | eaglepredict.com | fast | ~160 | ~75 | Yes |
| 11 | LegitPredictFinder | legitpredict.com | fast | ~170 | ~80 | Yes |
| 12 | BetClanFinder | betclan.com | fast | ~180 | ~85 | Yes |
| 13 | BetExplorerFinder | betexplorer.com | fast (odds) | ~200 | ~90 | Yes |
| 14 | FootballPredictionsFinder | footballpredictions.com | fast | ~126 | ~60 | Yes |
| 15 | SoccervitalFinder | soccervital.com | fast | ~218 | ~95 | Yes |
| 16 | FootballSuperTipsFinder | footballsupertips.com | fast | ~174 | ~80 | Yes |
| 17 | ExtraTipsFinder | extratips.com | fast | ~222 | ~95 | Yes |
| 18 | OneMillionPredictionsFinder | onemillionpredictions.com | fast | (commented out) | — | — |
| 19 | OddsPortalFinder | oddsportal.com | (commented out) | — | — | — |
| 20 | SoccerVistaFinder | soccervista.com | fast | ~200 | ~90 | Yes |

**Total current:** ~3,600 LOC → **Total target:** ~1,600 LOC (~55% reduction)

---

## 3. Interface contracts

### 3.1 BaseMatchFinder — unchanged

`BaseMatchFinder.__init__(add_match_callback, contributes_odds, top_leagues_only, max_concurrency, num_days_ahead, local_timezone, skip_patterns)` — no changes.

Abstract methods remain: `get_matches_urls()`, `get_matches(urls)`, `_parse_page(url, html)`.

### 3.2 Finder parse pattern (standardized)

```python
from scrape_kit import parse, fetch, scrape, ScrapeMode

class XxxFinder(BaseMatchFinder):
    def get_matches_urls(self):
        html = fetch(listing_url)
        sel = parse(html, url=listing_url)
        links = sel.css("a.match-link").getall()  # or parse.follow_links()
        return [urljoin(listing_url, l) for l in links if date_in_window(l)]

    def get_matches(self, urls):
        scrape(urls, self._parse_page_with_log_context,
               mode=ScrapeMode.FAST,
               max_concurrency=self.max_concurrency,
               retry_hook=self._quality_gate,
               max_retries=1)

    def _quality_gate(self, url, html) -> str | None:
        sel = parse(html, url=url)
        if not sel.css(".required-element"):
            return "missing-required-element"
        return None

    def _parse_page(self, url, html):
        sel = parse(html, url=url)
        home = sel.css(".home-team::text").get()
        away = sel.css(".away-team::text").get()
        ...
        self.add_match(Match(home, away, dt, [Score(...)], None, result_url=url))
```

### 3.3 Browser finder pattern (standardized)

```python
from scrape_kit import browser

class XxxFinder(BaseMatchFinder):
    def get_matches(self, urls):
        with browser(solve_cloudflare=True, headless=True) as session:
            for url in urls:
                session.wait_for_selector(".content", timeout=30000)
                html = session.fetch(url, timeout=_BROWSER_TIMEOUT_MS).html_content
                self._parse_page_with_log_context(url, html)
```

### 3.4 Config YAML additions

```yaml
# config/scraper_config.yaml
status_retries:
  408: 3
  429: 10
  500: 3
  502: 3
  503: 10
  504: 3
  520: 3
  521: 3
  522: 3
  524: 3

retry_indicators:
  - "403 Forbidden"
  - "429 Too Many Requests"
block_indicators:
  - "Just a moment"
  - "Checking your browser"
  - "cf-browser-verification"

parser:
  adaptive: true
  adaptive_domain: ""
  markdown:
    main_content_only: false

browser:
  block_ads: false
  dns_over_https: false
  blocked_domains: []
  pierce_shadow: false
  record_requests: false
  max_recorded_requests: 1000
  user_data_dir: ""
  save_state_path: ""
  load_state_path: ""
  extra_flags: []

spider:
  concurrent_requests: 16
  concurrent_requests_per_domain: 8
  download_delay: 0.25
  autothrottle_enabled: true
  autothrottle_start_delay: 5.0
  autothrottle_max_delay: 60.0
  autothrottle_target_concurrency: 1.0
  robots_txt_obey: true
  crawl_strategy: "breadth"
  crawldir: ""
  development_mode: false
```

---

## 4. Acceptance criteria (definition of done)

| # | Criterion |
|---|-----------|
| AC-1 | `pytest bet_crawler/tests/` — all tests pass |
| AC-2 | Zero `bs4` imports in `bet_crawler/finders/` |
| AC-3 | Scraped DB output identical on same fixtures (pre vs post rewrite) |
| AC-4 | `crawl.py` CLI contract unchanged (5 modes, same args) |
| AC-5 | Docker build succeeds with `scrapling install` |
| AC-6 | All 16 active finders rewritten; commented-out finders left as-is |
