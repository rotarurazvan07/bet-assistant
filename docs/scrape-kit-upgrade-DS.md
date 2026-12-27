# Design Specification — Scrape-Kit v0.4.0 Crawler Rewrite

**Date:** 2026-12-26  
**Project:** bet-assistant  
**Status:** Approved  
**References:** `docs/scrape-kit-v04-migration-analysis.md`, `docs/scrape-kit-upgrade-TR.md`, `docs/scrape-kit-upgrade-CS.md`

---

## 1. Architecture Overview

### 1.1 Current state

Each finder in `bet_crawler/finders/` independently:
- Imports `bs4.BeautifulSoup`
- Fetches HTML with `scrape_kit.fetch()` / `scrape_kit.scrape()` / `scrape_kit.browser()`
- Parses with BeautifulSoup `.find()`/`.find_all()` + manual attribute access
- Discovers links with manual `soup.find_all("a", href=True)` + `urljoin()`
- Implements its own retry loops for browser-based finders

### 1.2 Target state

All finders use the `scrape_kit` v0.4.0 public API exclusively:

```
fetch() / scrape() / browser()     →  scraping transport
parse() / Selector / Selectors     →  HTML parsing (replaces BeautifulSoup)
follow_links() / extract_links()   →  link discovery
adaptive_select() / relocate()     →  redesign-resilient selection
SimilarityEngine                   →  team-name dedup (optional)
retry_hook + max_retries           →  quality-gate retries
```

`BaseMatchFinder` remains unchanged — it owns match emission, skip patterns, date windows, timezone normalization, and structured logging.

---

## 2. Component Design

### 2.1 Shared fetcher configuration

`crawl.py::load_runtime()` calls `sk.configure(config_dir)` once at startup. The returned shared `WebFetcher` is used by all module-level proxies (`fetch`, `scrape`, `browser`, `is_blocked`). Config sections:

```yaml
status_retries, retry_indicators, block_indicators   # preserved from v0.3.1
parser, browser, spider                                # new in v0.4.0
```

### 2.2 Standard finder parse pattern (fast-path HTTP)

```python
from scrape_kit import parse, fetch, scrape, ScrapeMode

class XxxFinder(BaseMatchFinder):
    def get_matches_urls(self):
        html = fetch(listing_url)
        sel = parse(html, url=listing_url)
        links = parse.follow_links(html, "a.match-link", base_url=listing_url)
        return [l for l in links if self._date_in_window(l)]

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
        self.add_match(Match(home, away, dt, [Score(...)], None, result_url=url))
```

### 2.3 Standard finder pattern (browser-based)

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

### 2.4 Adaptive selector usage

At least one listing selector per site category uses `adaptive_select(html, url, selector, auto_save=True, adaptive_domain="<domain>")` on first successful parse, enabling `relocate()` on subsequent page versions.

---

## 3. Interface Specifications

### 3.1 BaseMatchFinder — unchanged

No modifications to `BaseMatchFinder`. Abstract contract:
- `get_matches_urls() -> list[str]`
- `get_matches(urls) -> None`
- `_parse_page(url, html) -> None`

### 3.2 crawl.py changes

`load_runtime()` adds `sk.configure(config_dir)` call. The shared fetcher is stored but all finders continue using module-level proxies (no instance passing required).

### 3.3 Config YAML changes

`config/scraper_config.yaml` gains `parser`, `browser`, `spider` sections per v0.4.0 settings schema (TR-2.1).

### 3.4 Finder interface — per finder

| Method | Input | Output | Notes |
|--------|-------|--------|-------|
| `get_matches_urls()` | none | `list[str]` | Uses `parse()` + `follow_links()` |
| `get_matches(urls)` | `list[str]` | None | Calls `sk.scrape()` with callback |
| `_parse_page(url, html)` | `str, str` | None | Uses `parse(html, url=url)` Selector |

---

## 4. Data Flow

```
prepare-scrape
  └─ crawler.get_matches_urls()        →  fetch + parse + follow_links
  └─ write chunk task JSON to stdout

scrape
  └─ group URLs by domain
  └─ crawler_factory.create_for_url()  →  one finder per domain
  └─ crawler.get_matches(group_urls)   →  sk.scrape() + callback
  └─ callback → MatchesManager.add_match() → chunk SQLite DB

merge
  └─ merge chunk DBs → final DB (unchanged)

generate-slips / validate-slips
  └─ downstream stages (unchanged)
```

---

## 5. Error Handling Strategy

| Layer | Strategy |
|-------|----------|
| Fetch | `FetcherError` from `sk.fetch()` / `sk.scrape()` — caught by `scrape.py` per-source try/except |
| Parse | `FetcherError` from `parse()` — caught in `_parse_page` try/except, logged via `exception_event()` |
| Quality gate | `retry_hook` returns reason string → URL deferred to retry pass; `max_retries` bounds passes |
| Browser | `session.wait_for_selector()` timeout → exception caught, logged, next URL |
| Match emission | `add_match()` exceptions → `log_counts["match_errors"]`, logged via structured event |

All finder exceptions are caught at the `_parse_page` level (per-page isolation) and at the `get_matches` level (per-source isolation in `scrape.py`).

---

## 6. Testing Strategy

| Test type | Coverage |
|-----------|----------|
| Unit per finder | `bet_crawler/tests/test_<finder>.py` — loads HTML fixtures, asserts extracted matches |
| Edge cases | `broken.html`, empty listings, blocked HTML, date-window exclusion, skip-pattern exclusion |
| Pipeline integration | `test_pipeline_integration.py` — end-to-end `scrape()` → `merge()` DB parity |
| Fidelity | Pre/post rewrite DB diff on identical fixtures must be empty |

---

## 7. Migration Strategy

- **Big-bang per finder**: each finder is rewritten atomically; `BaseMatchFinder` contract unchanged so old and new finders can coexist in one pipeline run
- **Rollback**: revert individual finder to `main` version if fidelity check fails
- **Dependency**: scrape-kit @ v0.4.0 + `scrapling install` in Docker

---

## 8. File Inventory

### Files to create
- `bet_crawler/tests/test_*.py` — one per rewritten finder (missing tests only)
- `docs/scrape-kit-upgrade-DS.md` (this document)

### Files to modify
- `config/scraper_config.yaml` — add parser/browser/spider sections
- `bet_crawler/crawl.py` — add `sk.configure()` call
- `bet_crawler/crawl_core/scrape.py` — optional shared fetcher wiring
- `setup/runner.Dockerfile` — add `scrapling install`
- `bet_dashboard/backend/requirements.txt` — pin scrape-kit @ v0.4.0
- `bet_crawler/finders/*.py` — all 16 active finders (rewrite)

### Files to leave unchanged
- `bet_crawler/crawl_core/prepare_scrape.py`, `merge.py`, `generate_slips.py`, `validate_slips.py`
- `bet_crawler/finders/BaseMatchFinder.py`
- `bet_crawler/finders/OneMillionPredictionsFinder.py`, `OddsPortalFinder.py` (commented out in config)
