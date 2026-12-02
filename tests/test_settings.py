from datetime import time

import pytest

from hqgrowth import settings as S


def _resolve(env=None, db=None):
    return S.resolve(S.load_defaults(), env or {}, db or {})


def test_defaults_load_and_types():
    s = _resolve()
    assert s.SEND_MODE == "shadow"
    assert s.EMAIL_ENABLED is True and s.ALLOW_INTL_SMS is False
    assert s.SEND_DAYS == ("Tue", "Wed", "Thu", "Fri", "Sat")
    assert s.SEND_START == time(10, 30) and s.SEND_END == time(18, 0)
    assert s.AI_PROVIDERS == ("codex", "gemini")
    assert "Nicole" in s.STYLIST_NAMES
    assert "usage limit" in s.AI_LIMIT_PATTERNS
    assert not s.email_configured          # REACHINBOX_CAMPAIGN_ID = SET_ME -> email off


def test_send_mode_env_is_the_floor():
    assert _resolve({"SEND_MODE": "shadow"}, {"SEND_MODE": "live"}).SEND_MODE == "shadow"
    assert _resolve({}, {"SEND_MODE": "live"}).SEND_MODE == "shadow"          # env missing = shadow
    assert _resolve({"SEND_MODE": "live"}, {}).SEND_MODE == "shadow"          # defaults say shadow
    assert _resolve({"SEND_MODE": "live"}, {"SEND_MODE": "live"}).SEND_MODE == "live"


def test_layers_db_wins_over_env_over_defaults():
    s = _resolve({"MAX_NEW_CYCLES_PER_DAY": "15"}, {})
    assert s.MAX_NEW_CYCLES_PER_DAY == 15
    s = _resolve({"MAX_NEW_CYCLES_PER_DAY": "15"}, {"MAX_NEW_CYCLES_PER_DAY": "20", "UNKNOWN_KEY": "x"})
    assert s.MAX_NEW_CYCLES_PER_DAY == 20


def test_hard_send_window_limits():
    s = _resolve({}, {"SEND_START": "07:00", "SEND_END": "22:00"})
    assert s.send_start_effective == time(9, 0) and s.send_end_effective == time(20, 0)


def test_email_configured_needs_campaign():
    assert _resolve({}, {"REACHINBOX_CAMPAIGN_ID": "123"}).email_configured
    assert not _resolve({}, {"REACHINBOX_CAMPAIGN_ID": "123", "EMAIL_ENABLED": "no"}).email_configured


def test_bad_values_raise():
    with pytest.raises(Exception):
        _resolve({}, {"EMAIL_ENABLED": "maybe"})
    with pytest.raises(Exception):
        _resolve({}, {"SEND_DAYS": "Mon,Funday"})
