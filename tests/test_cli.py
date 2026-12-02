from conftest import FIXTURES, NOW
from hqgrowth.__main__ import main
from hqgrowth.jobs import run_job
from hqgrowth.clients import Apis
from hqgrowth.clients.fakes import FakeAcuity, FakeGhl, FakeReachInbox, FakeShopify


def test_selfcheck_fake_with_db(db, monkeypatch, capsys):
    monkeypatch.setenv("AI_PROVIDERS", "none")            # no CLIs installed in the test environment
    assert main(["selfcheck", "--fake"]) == 0
    out = capsys.readouterr().out
    assert "[ok] database connection" in out and "[ok] migrations applied: 001,002" in out
    assert main(["selfcheck", "--quick"]) == 0


def test_selfcheck_reports_missing_cli(db, monkeypatch, capsys):
    monkeypatch.setenv("AI_PROVIDERS", "codex")
    monkeypatch.setenv("PATH", "/nonexistent")
    assert main(["selfcheck", "--fake"]) == 1
    assert "[FAIL] AI CLI codex: not on PATH" in capsys.readouterr().out


def test_selfcheck_without_db(monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("AI_PROVIDERS", "none")
    assert main(["selfcheck", "--fake"]) == 0
    assert main(["selfcheck"]) == 1                       # no DB and real APIs without credentials


def test_explain(db, capsys):
    a = Apis(FakeAcuity.from_fixtures(FIXTURES), FakeGhl(), FakeReachInbox(), FakeShopify(), fake=True)
    run_job("sync_catalog", conn=db, apis=a, now=NOW)
    run_job("sync_visits", conn=db, apis=a, now=NOW)
    key = db.execute("SELECT client_key FROM growth.clients WHERE client_key LIKE '+1%' AND NOT excluded "
                     "ORDER BY last_visit_at DESC LIMIT 1").fetchone()["client_key"]
    assert main(["explain", key, "--fake"]) == 0
    out = capsys.readouterr().out
    assert "policy now:" in out and key not in out          # phone shown as last 4 only
    assert main(["explain", "+10000000000", "--fake"]) == 1


def test_job_command_fake(db, capsys):
    assert main(["job", "sync_catalog", "--fake"]) == 0
    assert '"types": 50' in capsys.readouterr().out
