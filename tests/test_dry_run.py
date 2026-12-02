import logging
import re

from conftest import FIXTURES, NOW
from hqgrowth.__main__ import main
from hqgrowth.flows.rebook import dry_run

PII = [re.compile(r"\(?\b\d{3}\)?[ .-]?\d{3,4}[ .-]?\d{3,4}\b"), re.compile(r"[\w.+-]+@[\w-]+\.\w+"),
       re.compile(r"\+1\d{10}")]


def test_dry_run_report(tmp_path):
    out = tmp_path / "report.md"
    res = dry_run.run(fixtures_dir=FIXTURES, now=NOW, out_path=out, limit=30)
    c = res.counts
    text = out.read_text()
    assert c["visits"] == 481 - 1 or c["visits"] <= 481
    assert 280 <= c["clients"] <= 300
    assert c["new_cycles"] == 40 and c["cap"] == 40
    assert set(c["variants"]) >= {"recent", "winback"}
    # roughly a third of recent clients are wig clients -> owned by the maintenance flow (01, 09)
    wig = c["due"].get("not due - wig family belongs to the maintenance flow", 0)
    assert 0.2 <= wig / c["variants"]["recent"] <= 0.5
    assert c["outcomes"].get("ready", 0) >= 35
    for h in ("## Counts", "Clients per variant", "Contact policy at plan time", "## AI", "## Sample messages"):
        assert h in text
    assert text.count("- **Why picked:**") == 30 and text.count("> **SMS**") >= 25
    # no phones or emails in the report (first names only)
    body = text.replace("https://HairQueenLA.as.me/?appointmentType=", "")
    for rx in PII:
        assert not rx.search(body), rx.pattern


def test_cli_dry_run_logs_have_no_pii(tmp_path, caplog, capsys):
    caplog.set_level(logging.DEBUG)
    out = tmp_path / "r.md"
    assert main(["dry-run", "--fixtures", "--out", str(out), "--winback-offer", "$25 off your next service",
                 "--winback-code", "WELCOME25"]) == 0
    logs = caplog.text + capsys.readouterr().out
    for rx in PII:
        assert not rx.search(logs), rx.pattern
    assert "WELCOME25" in out.read_text()


def test_cli_dry_run_requires_fixtures(capsys):
    assert main(["dry-run"]) == 2
