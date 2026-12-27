# Scrape-Kit v0.4.0 Migration Analysis

**Date:** 2026-12-26  
**Project:** bet-assistant  
**Scope:** bet_crawler finders + crawl_core pipeline  
**Source:** scrape-kit repo at `C:\MyGit\scrape-kit`, tags v0.3.1 → v0.4.0

---

## 1. What changed in scrape-kit v0.4.0

The v0.3.1 → v0.4.0 diff touches 60 files (+7234/−1462). The five commits between the tags are:

| Commit | Summary |
|--------|---------|
| `2dc199c` | **feat: add `scrape_kit.parse` package** (Selector, Selectors, adaptive, follow) — issues #48–#52 |
| `1749f50` | **feat: P2 session capability exposure** — issues #53–#56 |
| `ba9073b` | **docs: add `spiders.md` migration guide** — issue #57 |
| `3bc8266` | **refactor: single-engine migration + status_retries unification + example app** — epic #43 |
| `d1ca7ec` | **chore: bump version to 0.4.0** |

### 1.1 New `scrape_kit.parse` package (the big one)

A brand-new parsing facade over scrapling, exposed through the `scrape_kit` top-level facade:

| Export | Purpose |
|--------|---------|
| `parse(html, url=)` | Create a `Selector` from HTML |
| `Selector` | CSS / XPath / text / regex / similar-element selection; `.text`, `.attrib`, `.html_content`, `.url` |
| `Selectors` | List container with `.first()`, `.last()`, `.get()`, `.getall()`, `.filter()`, `.css()`, `.xpath()` |
| `adaptive_select(html, url, selector, auto_save, adaptive_domain)` | Select with adaptive element relocation (survives site redesigns) |
| `relocate(html, url, identifier, percentage)` | Relocate a previously saved element fingerprint on a new page version |
| `follow_links(html, selector, base_url)` → `list[str]` | Extract absolute URLs from matched elements |
| `extract_links(html, selector, base_url)` → `list[dict]` | Extract links with `{url, text, attributes}` metadata |
| `ParseError` | Alias for `FetcherError` |

### 1.2 Unified fetch engine

All fetch paths (`fetch()`, `scrape()`, browser escalation) now dispatch through a single `ScraplingEngineAdapter`. `status_retries` (per-HTTP-status retry budgets) is merged over built-in defaults (`401, 403, 407, 429, 444, 500, 502, 503, 504`).

### 1.3 New raw-response API (no configure needed)

| Function | Returns |
|----------|---------|
| `fetch_raw(url, *, headers, timeout, max_bytes, method, data)` | `RawResponse` (frozen dataclass: `url`, `status`, `headers`, `body`) |
| `fetch_html(url, ...)` | `str` decoded body |
| `fetch_json(url, ...)` | parsed JSON |

### 1.4 Enhanced `scrape()`

| Parameter | Purpose |
|-----------|---------|
| `retry_hook` | Quality gate `(url, html) -> str\|None`; non-empty return defers the URL to another pass |
| `max_retries` | Additional full retry passes for hook-flagged URLs |
| `mode` | `ScrapeMode.FAST` or `ScrapeMode.STEALTH` |
| `max_concurrency` | Concurrent request limit |

### 1.5 Browser session (`InteractiveSession`)

| Method | Purpose |
|--------|---------|
| `fetch(url, timeout, wait_until)` | Navigate, return settled HTML |
| `execute_script(script)` | Run JS |
| `wait_for_selector(selector, timeout)` | Wait for CSS selector |
| `click(selector, text=)` | Click element |
| `scroll_to_bottom()` | Scroll until content stops growing |
| `save_state(path)` / `load_state(path)` | Persist/restore browser profile |
| `network.search(query)` | Query captured network requests (when `record_requests=True`) |

`browser()` kwargs: `record_requests`, `max_recorded_requests`, `pierce_shadow`, `block_ads`, `dns_over_https`, `blocked_domains`, `user_data_dir`, `extra_flags`, `proxy_rotator`.

### 1.6 SimilarityEngine

Fuzzy entity matching with configurable weights (token, shared_word, phonetic, ratio, partial, strong_mismatch_cap) and threshold.

### 1.7 Storage

`BufferedStorageManager`, `BaseStorageManager`, `MergeReport` — buffered SQLite insert/flush pattern.

### 1.8 Three example consumer pipelines

| Example | What it demonstrates |
|---------|---------------------|
| `examples/news/pipeline.py` | Full consumer pipeline: configure → fetch_raw/fetch_html/fetch_json → fetch → is_blocked → parse → adaptive_select → relocate → extract_links/follow_links → browser → SimilarityEngine → BufferedStorageManager → MergeReport → scrape() with retry_hook → reset_shared |
| `examples/products/pipeline.py` | Same surface as news, different selectors |
| `examples/quotes/` | Four-stage CLI pipeline: `scrape_quotes.py` (argparse `--pages/--out/--js`) → `parse_quotes.py` (Selector + SimilarityEngine dedup) → `storage_quotes.py` (BufferedStorageManager) → `pipeline.py` (full contract test) |

---

## 2. How bet-assistant currently uses scrape-kit (v0.3.1-era)

### 2.1 Imports per finder

Every finder does its own import mix:

```python
from scrape_kit import ScrapeMode, fetch, scrape        # ExtraTips, Soccervital, FootballPredictions
from scrape_kit import browser                           # Forebet, WhoScored, WinDrawWin_per_match
from scrape_kit import ScrapeMode, browser, scrape       # WhoScored
```

Plus `from bs4 import BeautifulSoup` in **every** finder.

### 2.2 Current finder anatomy (22 finders)

Each finder independently implements:

1. **URL discovery** (`get_matches_urls`) — manual `fetch()` + `BeautifulSoup` anchor iteration + `urljoin()` + regex date filtering
2. **Page scraping** (`get_matches`) — `scrape(urls, callback, mode=ScrapeMode.FAST, max_concurrency=...)`
3. **Page parsing** (`_parse_page`) — `BeautifulSoup(html, "html.parser")` + manual `.find()`, `.find_all()`, `.get_text()`, attribute access
4. **Match emission** — `add_match(Match(home, away, datetime, [Score(...)], None, result_url=...))`
5. **Error handling** — try/except with `exception_event()` logging

### 2.3 BaseMatchFinder (shared infrastructure)

Handles: match callback, skip-pattern filtering (`skip_match_by_patterns`), date-window validation (`validate_match_date`), timezone normalisation (`normalise_datetime`), structured logging (`log_context`, `log_event`), attempt counting (`log_counts`).

### 2.4 crawl_core pipeline

- `prepare_scrape.py`: calls `crawler.get_matches_urls()` with 3 retries per source, shuffles URLs, writes chunk task JSON to stdout
- `scrape.py`: groups URLs by domain (`urlparse(url).netloc` → `core_name`), creates one finder per domain via `crawler_factory.create_for_url()`, calls `crawler.get_matches(group_urls)`, persists via `MatchesManager`
- `merge.py`, `generate_slips.py`, `validate_slips.py`: downstream stages (unchanged by this migration)

---

## 3. Gap analysis: what each finder must change

| Area | Current (v0.3.1) | Target (v0.4.0) | Affected finders |
|------|-----------------|-----------------|------------------|
| HTML parsing | `BeautifulSoup` + `.find()`/`.find_all()` | `scrape_kit.parse()` Selector `.css()`/`.xpath()` | All 22 |
| Link discovery | Manual `soup.find_all("a", href=True)` + `urljoin()` | `parse.follow_links()` / `parse.extract_links()` | ExtraTips, WinDrawWin_per_match, Soccervital (discovery mode), BetClan, Forebet |
| Fetch | `fetch()` / `scrape()` / `browser()` direct | Same functions, but via shared `configure()` instance | All 22 |
| Retry/block | Per-finder try/except loops | `retry_hook` + `max_retries` in `scrape()` | All 22 |
| Browser | Manual `browser()` + `session.session.fetch(...)` + manual retry loops | `InteractiveSession` with `wait_for_selector`, `click`, `scroll_to_bottom` | WhoScored, Forebet, WinDrawWin_per_match |
| Raw API/JSON | Not used | `fetch_raw`/`fetch_json` for API endpoints | WhoScored (JSON embedded in HTML) |
| Similarity/dedup | Not used (manual team extraction) | `SimilarityEngine` for team name matching | All (candidate dedup) |
| Config | `scraper_config.yaml` has `retry_indicators`, `block_indicators`, `status_retries` | Add `parser`, `browser`, `spider` sections | Config only |
| Storage | `MatchesManager` (bet_framework) | `BufferedStorageManager` optional for intermediate | Optional |

### 3.1 Finder-by-finder parsing targets

| Finder | Sites | Current parse approach | v0.4.0 replacement |
|--------|-------|----------------------|-------------------|
| ExtraTips | extratips.com | BeautifulSoup: `soup.find_all("a")`, `soup.find("h1")`, `soup.find_all("button")` | `Selector.css("a[href]")`, `Selector.css("h1")`, `Selector.css("button")` |
| FootballPredictions | footballpredictions.com | BeautifulSoup: `.find_all("div", class_="fp-hub-card-match")`, `.find("time")` | `Selector.css("div.fp-hub-card-match")`, `Selector.css("time.fp-hub-card-when")` |
| Soccervital | soccervital.com | BeautifulSoup: `soup.find("h2")`, `table.main`, `tr.twom`, `td.center32` | `Selector.css("h2")`, `Selector.css("table.main")` |
| Forebet | forebet.com | BeautifulSoup + browser | `parse()` + `browser()` session with `wait_for_selector` |
| WhoScored | whoscored.com | BeautifulSoup + regex on embedded JSON | `parse()` + `fetch_json()` or `Selector.css()` + `re_first()` |
| WinDrawWin_per_match | windrawwin.com | BeautifulSoup + `json.loads()` on `application/ld+json` + browser | `parse()` + `browser()` session |
| All others | various | BeautifulSoup | `parse()` Selector |

---

## 4. Risks and open questions

1. **scrapling dependency**: bet-assistant currently installs scrape-kit from git. v0.4.0 requires `scrapling install` for browser binaries. Dockerfile (`setup/runner.Dockerfile`) must be updated.
2. **BeautifulSoup removal**: Removing `bs4` from `requirements.txt` is safe only after all finders are rewritten.
3. **Fidelity**: Every rewrite must produce byte-identical match output (same teams, dates, scores, odds) — tested against existing HTML fixtures.
4. **Async constraint**: `ScrapeMode.STEALTH` uses `asyncio.run` and cannot run from a running event loop — the `scrape.py` pipeline is synchronous, so STEALTH mode must be used carefully.
5. **Fixture compatibility**: Existing HTML fixtures must continue to parse identically; new adaptive selectors need seed HTML for fingerprint storage.
