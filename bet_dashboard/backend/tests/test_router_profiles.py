"""[P0] API tests for the profiles router."""

BASE = "/api/profiles"


class TestSaveProfileSchedulePreservation:
    """[P0]a builder save must not wipe Services-configured scheduling."""

    def test_omitted_scheduling_keys_keep_persisted_values(self, client, fake_app) -> None:
        """[P0] Order/schedule/auto_generate/run_daily_count survive an omit."""
        fake_app.settings.get.return_value = {
            "safebet": {
                "order": 4,
                "auto_generate": True,
                "generate_hour": 7,
                "generate_minute": 15,
                "run_daily_count": 2,
            }
        }
        r = client.post(BASE, json={"name": "Safe Bet", "target_odds": 4.0})
        assert r.status_code == 200
        written = fake_app.settings.write.call_args[0][1]
        assert written["order"] == 4
        assert written["auto_generate"] is True
        assert written["generate_hour"] == 7
        assert written["generate_minute"] == 15
        assert written["run_daily_count"] == 2

    def test_provided_scheduling_keys_are_persisted(self, client, fake_app) -> None:
        """[P0] Explicitly sent scheduling fields are written through."""
        fake_app.settings.get.return_value = None
        r = client.post(
            BASE,
            json={
                "name": "Safe Bet",
                "target_odds": 4.0,
                "order": 1,
                "auto_generate": True,
                "generate_hour": 6,
                "generate_minute": 30,
            },
        )
        assert r.status_code == 200
        written = fake_app.settings.write.call_args[0][1]
        assert written["order"] == 1
        assert written["auto_generate"] is True
        assert written["generate_hour"] == 6
        assert written["generate_minute"] == 30

    def test_omitted_run_daily_count_keeps_legacy_value(self, client, fake_app) -> None:
        """[P0] The frontend no longer sends run_daily_count; legacy survives."""
        fake_app.settings.get.return_value = {"safebet": {"run_daily_count": 3}}
        client.post(BASE, json={"name": "Safe Bet", "target_odds": 4.0})
        written = fake_app.settings.write.call_args[0][1]
        assert written["run_daily_count"] == 3


class TestListProfiles:
    def test_list_returns_settings_profiles(self, client, fake_app) -> None:
        expected = {"safe": {"units": 1.0}, "bold": {"units": 2.0}}
        fake_app.settings.get.return_value = expected
        assert client.get(BASE).json() == {"profiles": expected}

    def test_list_empty_settings_returns_empty_dict(self, client, fake_app) -> None:
        fake_app.settings.get.return_value = None
        assert client.get(BASE).json() == {"profiles": {}}

    def test_list_uses_settings_key_profiles(self, client, fake_app) -> None:
        client.get(BASE)
        fake_app.settings.get.assert_called_once_with("profiles")


class TestSaveProfile:
    def _body(self, **overrides):
        body = {
            "name": "Safe Bet",
            "target_odds": 4.0,
            "units": 2.5,
            "run_daily_count": 3,
        }
        body.update(overrides)
        return body

    def test_save_sanitizes_name_to_slug(self, client, fake_app) -> None:
        r = client.post(BASE, json=self._body(name="My Cool Profile!"))
        assert r.status_code == 200
        fake_app.settings.write.assert_called_once()
        args = fake_app.settings.write.call_args
        assert args[0][0] == "mycoolprofile"
        assert args[1] == {"subpath": "profiles"}

    def test_save_returns_name_and_data(self, client, fake_app) -> None:
        data = client.post(BASE, json=self._body()).json()
        assert data["name"] == "safebet"
        assert "data" in data
        assert data["data"]["units"] == 2.5
        assert data["data"]["run_daily_count"] == 3

    def test_save_name_with_underscores_and_dashes_preserved(self, client, fake_app) -> None:
        client.post(BASE, json=self._body(name="Pro_2-Go"))
        assert fake_app.settings.write.call_args[0][0] == "pro_2-go"

    def test_save_invalid_name_returns_400(self, client, fake_app) -> None:
        r = client.post(BASE, json=self._body(name="!!!"))
        assert r.status_code == 400
        assert r.json()["detail"] == "Invalid profile name"

    def test_save_empty_name_returns_400(self, client, fake_app) -> None:
        assert client.post(BASE, json=self._body(name="")).status_code == 400

    def test_save_missing_name_returns_422(self, client, fake_app) -> None:
        body = self._body()
        del body["name"]
        assert client.post(BASE, json=body).status_code == 422

    def test_save_defaults_applied(self, client, fake_app) -> None:
        client.post(BASE, json={"name": "d"})
        written = fake_app.settings.write.call_args[0][1]
        assert written["target_odds"] == 3.0
        assert written["target_legs"] == 3
        assert written["units"] == 1.0
        # run_daily_count is opt-in — omitted it is not written as 0, so a
        # legacy auto-generation profile keeps its schedule across a builder save.
        assert "run_daily_count" not in written
        assert written["balance_decay"] == "linear"
        assert written["cash_out"] is False
        assert written["cash_out_threshold"] == 100.0

    def test_builder_save_preserves_services_owned_cash_out_settings(self, client, fake_app) -> None:
        fake_app.settings.get.return_value = {"safe": {"cash_out": True, "cash_out_threshold": 83}}
        response = client.post(
            BASE,
            json={"name": "safe", "cash_out": False, "cash_out_threshold": 100},
        )
        assert response.status_code == 200
        written = fake_app.settings.write.call_args[0][1]
        assert written["cash_out"] is True
        assert written["cash_out_threshold"] == 83


class TestDeleteProfile:
    def test_delete_delegates_to_app_logic(self, client, fake_app) -> None:
        """DELETE must go through AppLogic.delete_profile so the runtime_state
        profile_last_run entry is purged together with the profile YAML."""
        r = client.delete(f"{BASE}/gone")
        assert r.status_code == 200
        assert r.json() == {"deleted": "gone"}
        fake_app.delete_profile.assert_called_once_with("gone")


class TestSaveProfileMergeOnWrite:
    """[P0]: a Builder save must not clobber Services-owned units/target_payout."""

    def test_omitted_units_target_payout_keep_persisted(self, client, fake_app) -> None:
        """[P0] Omitted units/target_payload preserve the persisted profile values."""
        fake_app.settings.get.return_value = {"safebet": {"units": 2.5, "target_payout": 42.0}}
        r = client.post(BASE, json={"name": "Safe Bet", "target_odds": 4.0})
        assert r.status_code == 200
        written = fake_app.settings.write.call_args[0][1]
        assert written["units"] == 2.5
        assert written["target_payout"] == 42.0

    def test_explicit_units_target_payout_persist(self, client, fake_app) -> None:
        """[P0] Explicitly sent units/target_payout are written through."""
        fake_app.settings.get.return_value = {"safebet": {"units": 2.5, "target_payout": 42.0}}
        r = client.post(
            BASE,
            json={"name": "Safe Bet", "target_odds": 4.0, "units": 7.0, "target_payout": 100.0},
        )
        assert r.status_code == 200
        written = fake_app.settings.write.call_args[0][1]
        assert written["units"] == 7.0
        assert written["target_payout"] == 100.0

    def test_new_profile_omitted_gets_defaults(self, client, fake_app) -> None:
        """[P0] A brand-new profile with omitted stake fields gets defaults."""
        fake_app.settings.get.return_value = None
        r = client.post(BASE, json={"name": "Safe Bet", "target_odds": 4.0})
        assert r.status_code == 200
        written = fake_app.settings.write.call_args[0][1]
        assert written["units"] == 1.0
        assert written["target_payout"] is None


class TestSaveProfileFillRatioAutoRoundTrip:
    """[P0]: min_legs_fill_ratio=null must persist as null (Auto), not 0.90."""

    def test_null_fill_ratio_persists_as_null(self, client, fake_app) -> None:
        """[P0] Explicit null survives the save verbatim -- no 0.90 coercion."""
        r = client.post(
            BASE,
            json={"name": "Safe Bet", "target_odds": 4.0, "units": 1.0, "min_legs_fill_ratio": None},
        )
        assert r.status_code == 200
        written = fake_app.settings.write.call_args[0][1]
        assert written["min_legs_fill_ratio"] is None

    def test_explicit_fill_ratio_persists(self, client, fake_app) -> None:
        """[P0] An explicit fill ratio is written through unchanged."""
        r = client.post(
            BASE,
            json={"name": "Safe Bet", "target_odds": 4.0, "units": 1.0, "min_legs_fill_ratio": 0.62},
        )
        assert r.status_code == 200
        written = fake_app.settings.write.call_args[0][1]
        assert written["min_legs_fill_ratio"] == 0.62


class TestRenameProfile:
    """[P0] Atomic rename with slip migration."""

    def test_rename_happy_path_returns_migrated_count(self, client, fake_app) -> None:
        """[P0] Rename succeeds and returns migrated slip count."""
        fake_app.rename_profile.return_value = 3
        r = client.post(f"{BASE}/rename", json={"old_name": "old", "new_name": "new"})
        assert r.status_code == 200
        assert r.json() == {"renamed": "new", "migrated_count": 3}
        fake_app.rename_profile.assert_called_once_with("old", "new")

    def test_rename_zero_migrated_succeeds(self, client, fake_app) -> None:
        """[P0] Zero slips migrated is a valid success (profile had no slips)."""
        fake_app.rename_profile.return_value = 0
        r = client.post(f"{BASE}/rename", json={"old_name": "old", "new_name": "new"})
        assert r.status_code == 200
        assert r.json() == {"renamed": "new", "migrated_count": 0}

    def test_rename_duplicate_name_returns_409(self, client, fake_app) -> None:
        """[P0] Target name already exists → HTTP 409."""
        fake_app.rename_profile.side_effect = ValueError("Profile 'existing' already exists")
        r = client.post(f"{BASE}/rename", json={"old_name": "old", "new_name": "existing"})
        assert r.status_code == 409
        assert "already exists" in r.json()["detail"]

    def test_rename_missing_old_returns_404(self, client, fake_app) -> None:
        """[P0] Source profile does not exist → HTTP 404."""
        fake_app.rename_profile.side_effect = KeyError("ghost")
        r = client.post(f"{BASE}/rename", json={"old_name": "ghost", "new_name": "real"})
        assert r.status_code == 404
        assert "not found" in r.json()["detail"]

    def test_rename_empty_new_name_returns_400(self, client, fake_app) -> None:
        """[P0] Sanitized new_name empty → HTTP 400 before calling logic."""
        r = client.post(f"{BASE}/rename", json={"old_name": "old", "new_name": "   "})
        assert r.status_code == 400
        assert r.json()["detail"] == "Invalid profile name"

    def test_rename_sanitizes_like_save(self, client, fake_app) -> None:
        """[P0] Backend sanitizes new_name same as save_profile (alnum + _ - → lowercase)."""
        fake_app.rename_profile.return_value = 1
        r = client.post(f"{BASE}/rename", json={"old_name": "old", "new_name": "My Profile!"})
        assert r.status_code == 200
        # The sanitized value passed to logic is 'myprofile'
        fake_app.rename_profile.assert_called_once_with("old", "myprofile")

    def test_rename_slip_failure_returns_500(self, client, fake_app) -> None:
        """[P0] Slip UPDATE failure rolls back and returns HTTP 500."""
        fake_app.rename_profile.side_effect = RuntimeError("Slip migration failed for 'old' -> 'new'")
        r = client.post(f"{BASE}/rename", json={"old_name": "old", "new_name": "new"})
        assert r.status_code == 500
        assert "Slip migration failed" in r.json()["detail"]

    def test_rename_same_name_is_a_noop(self, client, fake_app) -> None:
        """[P0] Renaming to the sanitized same name must not rewrite-then-delete
        the profile — the endpoint is public even though the UI guards it."""
        fake_app.rename_profile.return_value = 0
        r = client.post(f"{BASE}/rename", json={"old_name": "bold", "new_name": "bold"})
        assert r.status_code == 200
        assert r.json() == {"renamed": "bold", "migrated_count": 0}
        fake_app.rename_profile.assert_called_once_with("bold", "bold")
