import pytest

from hqgrowth.core import identity as I


@pytest.mark.parametrize("raw,expected,us", [
    ("(323) 555-0101", "+13235550101", True),
    ("323.555.0101", "+13235550101", True),
    ("+1 323 555 0101", "+13235550101", True),
    ("13235550101", "+13235550101", True),
    ("3235550101", "+13235550101", True),
    ("(555) 0175-538", "+15550175538", True),       # anonymised fixture format
    ("+44 20 7946 0958", "+442079460958", False),   # kept, international
])
def test_phone_normalisation(raw, expected, us):
    p = I.normalize_phone(raw)
    assert p is not None and p.e164 == expected and p.is_us is us


@pytest.mark.parametrize("raw", ["555-0101", "5550101", "", None, "   ", "123", "0235550101", "+1 23", "abc"])
def test_phone_invalid(raw):
    assert I.normalize_phone(raw) is None


def test_intl_phone_is_not_sms_capable_unless_allowed():
    p = I.normalize_phone("+44 20 7946 0958")
    assert not I.sms_capable(p, allow_intl=False)
    assert I.sms_capable(p, allow_intl=True)
    assert I.sms_capable(I.normalize_phone("3235550101"), allow_intl=False)
    assert not I.sms_capable(None, allow_intl=True)


def test_client_key_email_fallback():
    assert I.client_key_for(None, "kiara@example.com") == "email:kiara@example.com"
    assert I.client_key_for(I.normalize_phone("3235550101"), "k@example.com") == "+13235550101"
    assert I.client_key_for(None, None) is None


def test_email_normalisation():
    assert I.normalize_email("  Kiara.B@Example.COM ") == "kiara.b@example.com"
    assert I.normalize_email("not-an-email") is None
    assert I.normalize_email("") is None
    assert I.normalize_email("a@b") is None


def test_email_only_record_merges_into_phone_client():
    p = I.normalize_phone("3235550101")
    keys = I.assign_keys([(p, "k@example.com"), (None, "k@example.com"), (None, "other@example.com")])
    assert keys == ["+13235550101", "+13235550101", "email:other@example.com"]


def test_email_merge_prefers_latest_phone():
    a, b = I.normalize_phone("3235550101"), I.normalize_phone("3235550102")
    keys = I.assign_keys([(a, "k@example.com"), (b, "k@example.com"), (None, "k@example.com")])
    assert keys[2] == "+13235550102"


@pytest.mark.parametrize("raw,expected", [
    ("KIARA", "Kiara"), ("kiara", "Kiara"), ("Kiara Brown", "Kiara"), ("Mary-Jane", "Mary-Jane"),
    ("mary-jane", "Mary-Jane"), ("o'neil", "O'Neil"), ("McKenzie", "McKenzie"), (" Nia ", "Nia"),
    ("k", None), ("Test", None), ("testing123", None), ("JD", None), ("Brrr", None), ("J.", None),
    ("", None), (None, None), ("A" * 21, None), ("Kiara2", None), ("Client", None),
])
def test_name_cleaning(raw, expected):
    assert I.clean_first_name(raw) == expected


def test_phone_from_key():
    assert I.phone_from_key("+13235550101") == "+13235550101"
    assert I.phone_from_key("email:x@example.com") is None
