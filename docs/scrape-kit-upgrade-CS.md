# Customer Story — Scrape-Kit v0.4.0 Crawler Rewrite

**Date:** 2026-12-26  
**Project:** bet-assistant  
**Audience:** Product, Engineering, QA

---

## 1. Problem statement

bet-assistant runs 16+ crawler finders against football prediction sites. Every finder independently imports BeautifulSoup and re-implements HTML parsing, link discovery, retry logic, and error handling. The finders are ~150–250 lines each with duplicated scraping boilerplate.

scrape-kit v0.4.0 ships a unified parsing facade (`scrape_kit.parse`), a single fetch engine with per-status retry budgets, quality-gate hooks (`retry_hook`), and three reference consumer pipelines. Adopting v0.4.0 lets bet-assistant delete per-finder scraping boilerplate, reuse scrape-kit's tested fetching/parsing/storage primitives, and make the finders resilient to site redesigns via adaptive element relocation.

## 2. Goals (customer-visible)

| # | Goal | Success measure |
|---|------|-----------------|
| G1 | Every finder produces byte-identical match output (teams, datetimes, scores, odds, leagues) as before the rewrite | Diff of scraped DB before/after is empty on the same HTML fixtures |
| G2 | Total finder line count drops by ≥50% vs current BeautifulSoup-based implementations | LOC comparison per finder |
| G3 | All finders use scrape-kit v0.4.0 public API only (`parse`, `fetch`, `scrape`, `browser`, `adaptive_select`, `relocate`, `follow_links`, `extract_links`, `SimilarityEngine`, `retry_hook`) | Zero `BeautifulSoup` imports in `bet_crawler/finders/` |
| G4 | Site redesign resilience: selectors use `adaptive_select`/`relocate` so minor HTML changes don't break scraping | Adaptive selectors save fingerprints on first successful parse |
| G5 | All existing tests pass; new tests cover every rewritten finder against fixtures | `pytest` green on `bet_crawler/tests/` |
| G6 | Pipeline stages (`prepare-scrape`, `scrape`, `merge`, `generate-slips`, `validate-slips`) unchanged in behavior | CLI contract identical |

## 3. Non-goals

- Changing match storage schema (MatchesManager stays)
- Changing the 5 CLI modes
- Adding new data sources beyond the 16 existing finders
- Frontend changes

## 4. User stories

### US-1: As a crawler operator, I want all finders to use scrape-kit v0.4.0 so that fetching is stealthier and more resilient

**Acceptance criteria:**
- Every finder imports from `scrape_kit` only (no `bs4`)
- `scraper_config.yaml` is loaded via `sk.configure()` once at pipeline start
- Fast-path `fetch()` with automatic browser escalation on block indicators
- Browser-based finders use `InteractiveSession.wait_for_selector()` instead of fixed sleeps

### US-2: As a developer, I want finder parsing to use `scrape_kit.parse.Selector` so that parsing code is shorter and consistent

**Acceptance criteria:**
- Each finder's `_parse_page` uses `parse(html, url=)` then `.css()`/`.xpath()` selectors
- No `BeautifulSoup(html, "html.parser")` calls remain
- Team names, dates, scores extracted via selector `.get()`, `.getall()`, `.re_first()`

### US-3: As a developer, I want link discovery to use `follow_links()` / `extract_links()` so that URL discovery is robust

**Acceptance criteria:**
- `get_matches_urls()` uses `parse.follow_links()` or `parse.extract_links()` instead of manual `soup.find_all("a")` + `urljoin()`
- Relative URLs resolved to absolute automatically

### US-4: As an operator, I want adaptive selectors so that minor site HTML changes don't break scraping

**Acceptance criteria:**
- At least one finder per site category uses `adaptive_select()` with `auto_save=True`
- `relocate()` used when re-parsing previously-seen page structures

### US-5: As a QA engineer, I want every rewritten finder tested against fixtures so that output fidelity is guaranteed

**Acceptance criteria:**
- Each finder has a test file under `bet_crawler/tests/`
- Tests load HTML fixtures and assert extracted matches match expected output
- Test covers: happy path, empty/missing elements, blocked HTML, date-window filtering, skip patterns

### US-6: As an operator, I want `retry_hook` quality gates so that blocked or empty pages are retried through a different pass

**Acceptance criteria:**
- `scrape()` called with `retry_hook` that rejects pages missing required elements
- `max_retries ≥ 1` for finders where partial content is expected

## 5. Constraints

- Python 3.14 (per repo convention)
- scrape-kit installed from git (`git+https://github.com/rotarurazvan07/scrape-kit.git@v0.4.0`)
- `scrapling install` must run for browser binaries
- No changes to `bet_framework` or `bet_dashboard`
- Existing HTML fixtures remain the source of truth for expected output

## 6. Out of scope (explicitly)

- Rewriting `crawl_core/merge.py`, `generate_slips.py`, `validate_slips.py`
- Rewriting `bet_crawler/crawl.py` CLI entry point (only import path may change)
- Adding new crawler sources
- Frontend/dashboard changes
