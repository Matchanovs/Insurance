from claimsos.secretbox import SecretBox, mask


def test_secrets_round_trip_and_stay_unreadable_without_the_key(service):
    box = SecretBox("a-long-test-key-1234567890")
    sealed = box.seal("123456:ABC-very-secret-token")
    assert "very-secret" not in sealed
    assert box.open(sealed) == "123456:ABC-very-secret-token"
    assert SecretBox("another-long-key-0987654321").open(sealed) is None
    assert not SecretBox("").ready
    service.store.setting_put("telegram_token", sealed, secret=True)
    row = service.store.settings_rows()["telegram_token"]
    assert row["secret"] == 1 and box.open(row["value"]).endswith("token")
    service.store.setting_delete("telegram_token")
    assert "telegram_token" not in service.store.settings_rows()


def test_mask_shows_at_most_the_last_four():
    assert mask("123456:ABC-very-secret-token") == "••••oken"
    assert mask("short") == "••••"
    assert mask("") == ""
