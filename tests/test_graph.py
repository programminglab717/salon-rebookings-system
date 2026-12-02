"""LangGraph writing graph: routing, rewrites, needs_review, malformed batches, AI down, item isolation."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest

from hqgrowth.ai.providers import FakeProvider, ProviderResult
from hqgrowth.ai.runner import AiRunner, MemoryLog, MemoryState
from hqgrowth.flows.rebook.facts import build_facts
from hqgrowth.flows.rebook.fake_ai import _items, write_item
from hqgrowth.flows.rebook.graph import Item, WritingGraph
from hqgrowth.flows.rebook.models import Client
from hqgrowth.flows.rebook.plan import validation_context

from .conftest import NOW

NAMES = ["Kiara", "Nia", "Raven", "Tiana"]


@pytest.fixture()
def make_items(catalog, rules, settings_factory):
    s = settings_factory()

    def make(n=2, touch=1, channels=("sms", "email")):
        out = []
        for i in range(n):
            c = Client(client_key=f"+1323555010{i}", first_name=NAMES[i % len(NAMES)],
                       last_visit_at=NOW - timedelta(days=35), last_type_id=74054262,
                       last_type_name="Traditional Sew In", last_family="sew_in", visits_12m=2, types_12m=[74054262])
            prev = None
            if touch == 2:
                prev = {"sms": "Hair Queen LA: Hi there! It's been about 5 weeks since your sew-in, a good time "
                               "for a Sew-In Maintenance ($300) to keep it neat. We have openings this Thursday: "
                               "https://HairQueenLA.as.me/?appointmentType=87792196 Reply STOP to end",
                        "sent_text": "Nov 26"}
            f = build_facts(item_id="m", touch=touch, channels=list(channels), cycle_type="rebook", variant="recent",
                            client=c, service=catalog[87792196], is_suggestion=True,
                            why="a maintenance visit a few weeks in keeps a sew-in neat and fresh", offer=None,
                            featured_angle=None, openings=None, occasion=None, previous_touch=prev, catalog=catalog,
                            rules=rules, now=NOW)
            out.append(Item(key=i, facts=f, channels=list(channels),
                            ctx=validation_context(f, catalog, rules, s, None)))
        return out

    return make


def kind(prompt: str) -> str:
    if prompt.lstrip().startswith("You check marketing messages"):
        return "review"
    return "rewrite" if "REWRITE:" in prompt else "write"


def review_pass(items):
    return {"items": [{"id": it["id"], "verdict": "pass", "problems": [], "accuracy": 5, "relevance": 5, "tone": 5}
                      for it in items]}


def bad_draft(f):
    d = write_item(f)
    if d.get("sms"):
        d["sms"] = d["sms"].replace("Hair Queen LA: ", "HQ: ")   # fails S1
    return d


def graph_with(responder, *, state=None, review_touch2=True, providers=None):
    prov = FakeProvider("fake", responder)
    runner = AiRunner(providers or [prov], state=state or MemoryState(), log=MemoryLog(),
                      limit_patterns=("usage limit",), auth_patterns=("log in",), now=lambda: NOW)
    return WritingGraph(runner, max_attempts=2, review_touch2=review_touch2), prov, runner


def test_pass_first_time(make_items):
    def r(prompt, schema):
        items = _items(prompt)
        if kind(prompt) == "review":
            return json.dumps(review_pass(items))
        return json.dumps({"items": [write_item(it) for it in items]})

    g, prov, _ = graph_with(r)
    out = g.run(make_items(3))
    assert [it.outcome for it in out] == ["ready"] * 3
    assert all(it.attempts == 1 and it.reviewed and it.provider == "fake" for it in out)
    assert [kind(p) for p in prov.calls] == ["write", "review"]
    fin = out[0].final()
    assert "https://HairQueenLA.as.me/?appointmentType=87792196" in fin["sms"]
    assert "[BOOKING_LINK]" not in fin["email_body"]


def test_fail_validate_then_rewrite_passes(make_items):
    seen = {}

    def r(prompt, schema):
        items = _items(prompt)
        k = kind(prompt)
        if k == "review":
            return json.dumps(review_pass(items))
        if k == "write":
            return json.dumps({"items": [bad_draft(it) for it in items]})
        seen["rewrite"] = items
        return json.dumps({"items": [write_item(it) for it in items]})

    g, prov, _ = graph_with(r)
    out = g.run(make_items(2))
    assert [it.outcome for it in out] == ["ready", "ready"]
    assert all(it.attempts == 2 for it in out)
    assert any(p.startswith("S1") for p in seen["rewrite"][0]["problems"])
    assert seen["rewrite"][0]["previous_draft"]["sms"].startswith("HQ: ")
    assert [kind(p) for p in prov.calls] == ["write", "rewrite", "review"]   # failed drafts never go to review


def test_fail_twice_needs_review(make_items):
    def r(prompt, schema):
        items = _items(prompt)
        if kind(prompt) == "review":
            return json.dumps(review_pass(items))
        return json.dumps({"items": [bad_draft(it) for it in items]})

    g, _, _ = graph_with(r)
    out = g.run(make_items(1))
    assert out[0].outcome == "needs_review"
    assert out[0].attempts == 2
    assert out[0].problems and out[0].draft is not None


@pytest.mark.parametrize("verdict,accuracy", [("fix", 5), ("pass", 3)])
def test_reviewer_fix_triggers_rewrite(make_items, verdict, accuracy):
    reviews = []

    def r(prompt, schema):
        items = _items(prompt)
        if kind(prompt) == "review":
            reviews.append(len(items))
            if len(reviews) == 1:
                return json.dumps({"items": [{"id": it["id"], "verdict": verdict, "problems": ["sounds pushy"],
                                              "accuracy": accuracy, "relevance": 4, "tone": 2} for it in items]})
            return json.dumps(review_pass(items))
        return json.dumps({"items": [write_item(it) for it in items]})

    g, prov, _ = graph_with(r)
    out = g.run(make_items(1))
    assert out[0].outcome == "ready" and out[0].attempts == 2
    assert [kind(p) for p in prov.calls] == ["write", "review", "rewrite", "review"]


def test_reviewer_fix_twice_needs_review(make_items):
    def r(prompt, schema):
        items = _items(prompt)
        if kind(prompt) == "review":
            return json.dumps({"items": [{"id": it["id"], "verdict": "fix", "problems": ["invented a deadline"],
                                          "accuracy": 2, "relevance": 4, "tone": 4} for it in items]})
        return json.dumps({"items": [write_item(it) for it in items]})

    g, _, _ = graph_with(r)
    out = g.run(make_items(1))
    assert out[0].outcome == "needs_review"
    assert any("invented a deadline" in p for p in out[0].problems)
    assert out[0].review["verdict"] == "fix"


def test_malformed_batch_retried_whole_then_split(make_items):
    sizes = []

    def r(prompt, schema):
        items = _items(prompt)
        k = kind(prompt)
        if k == "review":
            return json.dumps(review_pass(items))
        sizes.append(len(items))
        if len(items) > 1:
            return "sorry, I cannot produce JSON today"
        return json.dumps({"items": [write_item(it) for it in items]})

    g, _, _ = graph_with(r)
    out = g.run(make_items(3))
    assert [it.outcome for it in out] == ["ready"] * 3
    # whole batch: 2 run_json calls x (1 + 1 same-provider retry) = 4 provider calls, then 3 single items
    assert sizes == [3, 3, 3, 3, 1, 1, 1]


def test_all_providers_down_waiting_ai(make_items):
    def r(prompt, schema):
        return ProviderResult(False, error_class="exit_code", error="exit 1", raw_stderr="You hit your usage limit")

    state = MemoryState()
    g, prov, runner = graph_with(r, state=state)
    out = g.run(make_items(2))
    assert [it.outcome for it in out] == ["waiting_ai", "waiting_ai"]
    assert state.down_until("fake") > NOW
    assert len(prov.calls) == 1          # usage limit: no retry, provider put in cooldown
    assert runner.all_down()
    # a provider already in cooldown is never called
    g2, prov2, _ = graph_with(lambda p, s: pytest.fail("must not be called"), state=state)
    out2 = g2.run(make_items(1))
    assert out2[0].outcome == "waiting_ai" and prov2.calls == []


def test_reviewer_down_leaves_items_waiting(make_items):
    def r(prompt, schema):
        items = _items(prompt)
        if kind(prompt) == "review":
            return ProviderResult(False, error_class="exit_code", raw_stderr="usage limit reached")
        return json.dumps({"items": [write_item(it) for it in items]})

    g, _, _ = graph_with(r)
    out = g.run(make_items(2))
    assert [it.outcome for it in out] == ["waiting_ai", "waiting_ai"]   # never ready without a review


def test_missing_id_fails_only_that_item_and_extra_id_ignored(make_items):
    rewrites = []

    def r(prompt, schema):
        items = _items(prompt)
        k = kind(prompt)
        if k == "review":
            return json.dumps(review_pass(items))
        if k == "write":
            rows = [write_item(it) for it in items if it["id"] != "m2"]
            rows.append({"id": "m9", "sms": "x", "email_subject": None, "email_body": None})   # extra id
            return json.dumps({"items": rows})
        rewrites.append([it["id"] for it in items])
        return json.dumps({"items": [write_item(it) for it in items]})

    g, _, _ = graph_with(r)
    out = g.run(make_items(3))
    assert [it.outcome for it in out] == ["ready"] * 3
    assert [it.attempts for it in out] == [1, 2, 1]
    assert rewrites == [["m1"]]           # only the missing item is rewritten (re-numbered within its call)


def test_touch2_skips_review_when_switched_off(make_items):
    def r(prompt, schema):
        items = _items(prompt)
        if kind(prompt) == "review":
            pytest.fail("touch 2 must not be reviewed when AI_REVIEW_TOUCH2=no")
        return json.dumps({"items": [write_item(it) for it in items]})

    g, prov, _ = graph_with(r, review_touch2=False)
    out = g.run(make_items(2, touch=2, channels=("sms",)))
    assert [it.outcome for it in out] == ["ready", "ready"], [it.problems for it in out]
    assert all(it.review == {"verdict": "pass", "skipped": True} for it in out)
    assert [kind(p) for p in prov.calls] == ["write"]


def test_one_bad_item_does_not_block_the_batch(make_items):
    def r(prompt, schema):
        items = _items(prompt)
        if kind(prompt) == "review":
            return json.dumps(review_pass(items))
        return json.dumps({"items": [bad_draft(it) if it["client"]["first_name"] == "Kiara" else write_item(it)
                                     for it in items]})

    g, _, _ = graph_with(r)
    out = g.run(make_items(3))
    assert [it.outcome for it in out] == ["needs_review", "ready", "ready"]


def test_empty_batch():
    g, prov, _ = graph_with(lambda p, s: "{}")
    assert g.run([]) == []
    assert prov.calls == []
