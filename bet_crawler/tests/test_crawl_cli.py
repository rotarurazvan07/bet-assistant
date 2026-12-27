"""CrawlerFactory + CLI wiring tests.

Pins: runner-set resolution, URL→crawler-key matching, class loading,
real finder construction safety (offline ctor), skip-pattern injection,
load_runtime/load_profile config plumbing, argparse mode validation.
"""

import os
import shutil

import pytest
import yaml
from scrape_kit import SettingsManager, configure

from bet_crawler.crawl import (
    CrawlerFactory,
    CrawlerRuntimeSettings,
    build_parser,
    load_profile,
    load_runtime,
)

RUNNER_SETS = {
    "actions": ["alpha", "beta"],
    "local": ["gamma"],
    "test": ["delta"],
}
CRAWLER_KEYS = {
    "alpha": {
        "class": "FakeFinderA",
        "contributes_odds": False,
        "top_leagues_only": True,
        "max_concurrency": 3,
    },
    "beta": {
        "class": "FakeFinderB",
        "contributes_odds": True,
        "top_leagues_only": False,
        "max_concurrency": 5,
    },
    "gamma": {
        "class": "FakeFinderA",
        "contributes_odds": False,
        "top_leagues_only": True,
        "max_concurrency": 1,
    },
    "delta": {
        "class": "FakeFinderB",
        "contributes_odds": False,
        "top_leagues_only": True,
    },
}


def _factory():
    rt = CrawlerRuntimeSettings(
        num_days_ahead=1,
        local_timezone="Europe/Bucharest",
        skip_patterns=((r"\bU\d{2}s?\b", "Youth team"),),
    )
    return CrawlerFactory(CRAWLER_KEYS, RUNNER_SETS, rt)


@pytest.fixture
def fake_finders(monkeypatch):
    """Redirect _load_class to offline stubs instead of real finder modules."""

    class FakeFinder:
        def __init__(
            self,
            on_match_callback,
            contributes_odds: bool = False,
            top_leagues_only: bool = False,
            max_concurrency: int = 1,
            num_days_ahead=1,
            local_timezone="UTC",
            skip_patterns=(),
        ) -> None:
            self.on_match_callback = on_match_callback
            self.contributes_odds = contributes_odds
            self.top_leagues_only = top_leagues_only
            self.max_concurrency = max_concurrency
            self.num_days_ahead = num_days_ahead
            self.local_timezone = local_timezone
            self.skip_patterns = tuple(skip_patterns)
            self.received_callback = on_match_callback is not None

    monkeypatch.setattr(
        "bet_crawler.crawl.CrawlerFactory._load_class",
        staticmethod(lambda name: FakeFinder),
    )
    return FakeFinder


class TestCrawlerFactoryP1:
    def test_runner_keys_resolve_per_set(self) -> None:
        f = _factory()
        assert f.runner_keys("actions") == ["alpha", "beta"]
        assert f.runner_keys("local") == ["gamma"]
        assert f.runner_keys("test") == ["delta"]
        assert f.runner_keys("ghost") == []

    def test_normalise_adds_all_set_with_every_key(self) -> None:
        f = _factory()
        assert set(f.runner_sets["all"]) == set(CRAWLER_KEYS.keys())
        assert f.runner_names() == ["actions", "local", "test", "all"]

    def test_crawler_key_for_url_matches_by_substring(self) -> None:
        f = _factory()
        assert f._crawler_key_for_url("https://www.alpha.com/match/1") == "alpha"
        assert f._crawler_key_for_url("https://beta.io/x") == "beta"

    def test_crawler_key_for_unknown_url_raises(self) -> None:
        f = _factory()
        with pytest.raises(ValueError, match="No crawler registered"):
            f._crawler_key_for_url("https://nowhere.example/1")

    def test_create_injects_runtime_settings_and_callback(self, fake_finders) -> None:
        f = _factory()
        inst = f.create("alpha", on_match_callback=print)
        assert isinstance(inst, fake_finders)
        assert inst.received_callback
        assert inst.contributes_odds is False
        assert inst.top_leagues_only is True
        assert inst.max_concurrency == 3
        assert inst.num_days_ahead == 1
        assert inst.local_timezone == "Europe/Bucharest"
        assert inst.skip_patterns == ((r"\bU\d{2}s?\b", "Youth team"),)

    def test_create_defaults_flags_from_config(self, fake_finders) -> None:
        f = _factory()
        inst = f.create("beta")
        assert inst.contributes_odds is True
        assert inst.top_leagues_only is False
        assert inst.max_concurrency == 5
        assert inst.received_callback is False

    def test_create_defaults_max_concurrency_to_1_when_missing(self, fake_finders) -> None:
        f = _factory()
        inst = f.create("delta")
        assert inst.max_concurrency == 1

    def test_create_for_url_resolves_and_creates(self, fake_finders) -> None:
        f = _factory()
        inst = f.create_for_url("https://www.gamma.com/m/1", on_match_callback=None)
        assert isinstance(inst, fake_finders)

    def test_create_for_runner_builds_whole_set(self, fake_finders) -> None:
        f = _factory()
        insts = f.create_for_runner("actions")
        assert len(insts) == 2


class TestLoadRuntimeP1:
    def test_load_runtime_on_tmp_config_dir(self, tmp_path) -> None:
        crawlers = {
            "num_days_ahead": 2,
            "local_timezone": "Europe/Berlin",
            "SKIP_PATTERNS": [{"pattern": "\\bW\\b", "description": "Women's team"}],
            "CRAWLER_KEYS": CRAWLER_KEYS,
            "RUNNER_SETS": RUNNER_SETS,
            "MAX_CHUNK_SIZE": {"actions": 5, "test": 1},
        }
        with open(tmp_path / "crawlers_config.yaml", "w") as fh:
            yaml.safe_dump(crawlers, fh)
        with open(tmp_path / "similarity_config.yaml", "w") as fh:
            yaml.safe_dump(
                {
                    "threshold": 65,
                    "weights": {"token": 0.4},
                    "acronyms": {},
                    "synonyms": {},
                    "weak_tokens": [],
                },
                fh,
            )
        rt = load_runtime(str(tmp_path))
        assert rt["max_chunk_size"] == {"actions": 5, "test": 1}
        assert rt["similarity_config"]["threshold"] == 65
        f = rt["factory"]
        assert f.runtime_settings.num_days_ahead == 2
        assert f.runtime_settings.local_timezone == "Europe/Berlin"
        assert f.runtime_settings.skip_patterns == (("\\bW\\b", "Women's team"),)
        assert f.runner_keys("test") == ["delta"]


class TestStatusRetriesP1:
    def test_repo_config_declares_status_retries(self) -> None:
        """scraper_config.yaml declares per-HTTP-status retry budgets (scrape-kit v0.3.0):
        transient timeout/server errors have a budget of 3, 429/503 have a budget of 10,
        integer keys are preserved, and configured values merge over the built-in 403."""
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        fetcher = configure(os.path.join(root, "config"))
        configured = {
            408: 3,
            429: 10,
            500: 3,
            502: 3,
            503: 10,
            504: 3,
            520: 3,
            521: 3,
            522: 3,
            524: 3,
        }
        assert fetcher._configured_status_retries == configured
        # v0.4.0 merges configured status_retries over built-in defaults
        # (401, 403, 407, 429, 444, 500, 502, 503, 504), so the merged map
        # includes all defaults plus configured entries.
        expected = {
            401: None,
            403: None,
            407: None,
            429: None,
            444: None,
            500: None,
            502: None,
            503: None,
            504: None,
        }
        expected.update(configured)
        assert fetcher.status_retries == expected
        body = SettingsManager(os.path.join(root, "config")).get("scraper_config")
        assert body is not None
        assert body["status_retries"] == configured

    def test_status_retries_value_lands_not_shadowed_by_defaults(self, tmp_path) -> None:
        """Configured values replace the built-in budgets for their status: a sentinel
        429 budget of 7 must show up in the merged map (if the built-in default ever
        equals the configured value, this catches the shadowing) while the built-in
        403 entry stays intact."""
        shutil.copyfile(
            os.path.join(
                os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                "config",
                "scraper_config.yaml",
            ),
            tmp_path / "scraper_config.yaml",
        )
        text = (tmp_path / "scraper_config.yaml").read_text(encoding="utf-8")
        (tmp_path / "scraper_config.yaml").write_text(text.replace("  429: 10", "  429: 7"), encoding="utf-8")
        fetcher = configure(str(tmp_path))
        assert fetcher._configured_status_retries == {
            408: 3,
            429: 7,
            500: 3,
            502: 3,
            503: 10,
            504: 3,
            520: 3,
            521: 3,
            522: 3,
            524: 3,
        }
        assert fetcher.status_retries[429] == 7
        assert fetcher.status_retries[403] is None


class TestLoadProfileP1:
    def test_load_profile_reads_flat_profile_file(self, tmp_path) -> None:
        p = tmp_path / "aggressive.yaml"
        with open(p, "w") as fh:
            yaml.safe_dump({"target_odds": 4.0, "units": 2.5}, fh)
        name, data = load_profile(str(p))
        assert name == "aggressive"
        assert data == {"target_odds": 4.0, "units": 2.5}

    def test_load_profile_returns_file_body_even_with_foreign_top_key(self, tmp_path) -> None:
        """SettingsManager.get(stem) returns the whole file body: a profile file
        whose top-level key mismatches still yields its body (quirk pinned;
        generate_slips then degrades gracefully to BetSlipConfig defaults)."""
        p = tmp_path / "mystery.yaml"
        with open(p, "w") as fh:
            yaml.safe_dump({"something_else": {"x": 1}}, fh)
        name, data = load_profile(str(p))
        assert name == "mystery"
        assert data == {"something_else": {"x": 1}}

    def test_load_profile_empty_file_yields_empty_dict(self, tmp_path) -> None:
        """The `or {}` guard: empty profile body → empty dict (no crash)."""
        p = tmp_path / "hollow.yaml"
        p.write_text("")
        name, data = load_profile(str(p))
        assert name == "hollow"
        assert data == {}


class TestBuildParserP2:
    @pytest.mark.parametrize(
        "mode",
        ["prepare-scrape", "scrape", "merge", "generate-slips", "validate-slips"],
    )
    def test_all_five_modes_accepted(self, mode) -> None:
        args = build_parser().parse_args(["--mode", mode])
        assert args.mode == mode

    def test_unknown_mode_rejected(self) -> None:
        with pytest.raises(SystemExit):
            build_parser().parse_args(["--mode", "explode"])

    def test_missing_mode_rejected(self) -> None:
        with pytest.raises(SystemExit):
            build_parser().parse_args([])

    def test_optional_args_default_none(self) -> None:
        args = build_parser().parse_args(["--mode", "merge"])
        assert args.matches_db_path is None
        assert args.chunks_dir is None
        assert args.urls is None
