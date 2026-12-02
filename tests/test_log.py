import logging

from hqgrowth import log as L


def test_mask_phones_emails_tokens_but_not_dates():
    s = L.mask("sent to +13235550101 / (323) 555-0101 kiara@example.com Bearer abc.def token=xyz at 2026-12-02 09:32:21")
    assert "3235550101" not in s and "555-0101" not in s and "kiara@" not in s
    assert "abc.def" not in s and "xyz" not in s
    assert "…0101" in s and "2026-12-02 09:32:21" in s


def test_last4():
    assert L.last4("+13235550101") == "…0101" and L.last4(None) == "-"


def test_filter_applies_to_records():
    rec = logging.LogRecord("x", logging.INFO, __file__, 1, "client %s", ("+13235550101",), None)
    L.PiiFilter().filter(rec)
    assert rec.getMessage() == "client …0101"
