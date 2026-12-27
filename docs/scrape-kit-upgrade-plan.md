# Technical Implementation Plan — Scrape-Kit v0.4.0 Crawler Rewrite

**Date:** 2026-12-26  
**Project:** bet-assistant  
**Phases:** 6 phases, autonomous execution  
**References:** `docs/scrape-kit-v04-migration-analysis.md`, `docs/scrape-kit-upgrade-TR.md`, `docs/scrape-kit-upgrade-CS.md`

---

## Phase 0 — Preparation & baseline

**Objective:** Lock the current behavior so we can prove fidelity after the rewrite.

1. Pin bet-assistant to current `main` (already done — pulled 6 commits, on `0ec5489`).
2. Record baseline test results: `cd bet_crawler && python -m pytest` (all green).
3. Record baseline LOC per finder (wc -l on `bet_crawler/finders/*.py`).
4. Install scrape-kit v0.4.0 in a venv alongside the project for testing imports.
5. Create a scratch directory `bet_crawler/finders/_v04_drafts/` for rewrite prototypes (not committed).

**Exit criteria:** Baseline tests green; LOC recorded; v0.4.0 importable.

---

## Phase 1 — Shared infrastructure & config

**Objective:** Wire scrape-kit v0.4.0 into the crawler entry point and config.

1. Update `config/scraper_config.yaml` with `parser`, `browser`, `spider` sections (TR-2).
2. Update `crawl.py` `load_runtime()` to call `sk.configure(config_dir)` once and store the shared `WebFetcher` in the runtime dict.
3. Update `bet_crawler/crawl_core/scrape.py` to receive the shared fetcher (or use module-level `sk.scrape`).
4. Update `setup/runner.Dockerfile` to add `scrapling install`.
5. Update Python requirements to pin scrape-kit @ v0.4.0.

**Exit criteria:** `crawl.py` imports and configures scrape-kit v0.4.0 without errors; Dockerfile updated.

---

## Phase 2 — Rewrite finder group A: fast-path HTTP finders (8 finders)

**Objective:** Rewrite the simplest finders first to validate the pattern.

Finders: `FootballPredictionsFinder`, `VitibetFinder`, `PredictzFinder`, `xGScoreFinder`, `EaglePredictFinder`, `LegitPredictFinder`, `BetClanFinder`, `FootballBettingTipsFinder`

Per finder:
1. Replace `from bs4 import BeautifulSoup` with `from scrape_kit import parse, fetch, scrape, ScrapeMode`.
2. Rewrite `get_matches_urls()` using `parse(html, url=)` + `Selector.css()` / `parse.follow_links()`.
3. Rewrite `get_matches()` using `sk.scrape(urls, callback, mode=ScrapeMode.FAST, max_concurrency=..., retry_hook=..., max_retries=1)`.
4. Rewrite `_parse_page()` using `parse(html, url=url)` Selector (`.css()`, `.get()`, `.getall()`, `.re_first()`).
5. Add `adaptive_select()` with `auto_save=True` on the listing selector.
6. Write/update test against existing fixtures.
7. Run test; compare output to baseline.

**Exit criteria:** All 8 finders rewritten, tests green, output identical to baseline.

---

## Phase 3 — Rewrite finder group B: medium complexity (6 finders)

**Objective:** Rewrite finders with date-window filtering in URL discovery and team extraction from multiple fallback sources.

Finders: `ExtraTipsFinder`, `SoccervitalFinder`, `FootballSuperTipsFinder`, `ScorePredictorFinder`, `BetExplorerFinder`, `SoccerVistaFinder`

Per finder: same pattern as Phase 2, plus:
- `parse.extract_links()` for link discovery with metadata
- Date extraction from URL regex or `Selector.css("time::attr(datetime)")`
- Team fallback chains via `Selector.css().first()` / `.last()`

**Exit criteria:** All 6 finders rewritten, tests green, output identical to baseline.

---

## Phase 4 — Rewrite finder group C: browser-based finders (4 finders)

**Objective:** Rewrite finders that need JavaScript rendering / Cloudflare bypass.

Finders: `WhoScoredFinder`, `ForebetFinder`, `WinDrawWinFinder_per_match`, `WinDrawWinFinder_per_league`

Per finder:
1. Replace manual `browser()` + `session.session.fetch(...)` retry loops with `sk.browser()` + `InteractiveSession.wait_for_selector()`.
2. Replace `BeautifulSoup` parsing with `parse(html, url=url)`.
3. For WhoScored: replace regex-on-HTML JSON extraction with `Selector.re_first()` or `fetch_json()`.
4. For WinDrawWin_per_match: use `session.wait_for_selector(".featurescore")` before parsing.

**Exit criteria:** All 4 browser finders rewritten, tests green, output identical to baseline.

---

## Phase 5 — Finders with odds (2 finders)

**Objective:** Rewrite odds-contributing finders with correct Odds field mapping.

Finders: `BetExplorerFinder` (already in group B — odds), plus any odds finder activated from comments.

- Map scraped odds to `Odds(home, draw, away, over_25, under_25, ...)` fields
- `contributes_odds=True` finders keep odds; others set `odds=None`

**Exit criteria:** Odds values match baseline on fixtures.

---

## Phase 6 — Test suite, cleanup, and verification

**Objective:** Full test coverage, remove dead code, verify end-to-end.

1. Ensure every finder has a test file under `bet_crawler/tests/`.
2. Add edge-case fixtures: broken.html variants, empty listings, blocked HTML.
3. Add pipeline integration test asserting `scrape()` + `merge()` produce identical DB to baseline.
4. Remove `bs4`/`beautifulsoup4` from requirements (TR-1.4).
5. Delete `bet_crawler/finders/_v04_drafts/` scratch directory.
6. Run full `bet_crawler` test suite + `bet_framework` tests.
7. Run `ruff check` and `ruff format` on changed files.
8. Commit all changes on a feature branch (not main — PR required per repo policy).

**Exit criteria:** All tests green; lint clean; commit ready for PR.

---

## Parallelism plan

Phases 2–5 finder rewrites are independent and can be executed in parallel subagent batches:
- Batch 1: FootballPredictions, Vitibet, Predictz, xGScore
- Batch 2: EaglePredict, LegitPredict, BetClan, FootballBettingTips
- Batch 3: ExtraTips, Soccervital, FootballSuperTips, ScorePredictor
- Batch 4: BetExplorer, SoccerVista, WhoScored, Forebet
- Batch 5: WinDrawWin_per_match, WinDrawWin_per_league

## Rollback

If any rewrite fails fidelity checks, revert that finder to the `main` version and keep BeautifulSoup for it until the issue is resolved. The `BaseMatchFinder` contract is unchanged, so mixed old/new finders can coexist in the same pipeline run.

## Deliverables

1. `docs/scrape-kit-v04-migration-analysis.md` — done
2. `docs/scrape-kit-upgrade-CS.md` — done
3. `docs/scrape-kit-upgrade-TR.md` — done
4. `docs/scrape-kit-upgrade-plan.md` — done
5. Rewritten finders in `bet_crawler/finders/` (implementation, not yet started)
6. Updated `config/scraper_config.yaml`
7. Updated `crawl.py` (configure call)
8. Updated `setup/runner.Dockerfile` (scrapling install)
9. Updated requirements
10. Test files for every finder
