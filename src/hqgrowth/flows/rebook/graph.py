"""LangGraph writing graph (02 'The writing graph').

    write(AI) -> normalize -> validate(code) -> review(AI) -> route
    route: ok -> finalize(ready)
           problems and attempts < MAX -> rewrite(AI) -> normalize -> validate -> review -> route
           problems and attempts = MAX -> finalize(needs_review)
    AI unavailable (all providers down) -> finalize(waiting_ai)

Runs once per batch (<= AI_BATCH_SIZE items of the same touch). No checkpointer: results are returned to the
caller, which saves them; a crash leaves messages unwritten for the next run.
Item-level isolation: a malformed batch response is retried once whole, then split into single items.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from importlib import resources
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from ...ai.runner import AiRunner
from . import validate as V
from .facts import ai_view


@dataclass
class Item:
    key: Any                              # message id (or any caller object); items are matched by identity
    facts: dict[str, Any]
    channels: list[str]
    ctx: V.Context
    draft: dict[str, Any] | None = None   # {sms, email_subject, email_body} with [BOOKING_LINK]
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    attempts: int = 0
    reviewed: bool = False
    review: dict[str, Any] | None = None
    fresh: bool = False
    outcome: str | None = None            # ready | needs_review | waiting_ai
    provider: str | None = None
    log: list[str] = field(default_factory=list)

    def final_placeholder(self) -> dict[str, Any]:
        return dict(self.draft or {})

    def final(self) -> dict[str, Any]:
        d = self.draft or {}
        link = self.ctx.link
        return {"sms": V.substitute(d.get("sms"), link), "email_subject": d.get("email_subject"),
                "email_body": V.substitute(d.get("email_body"), link)}


class GState(TypedDict):
    items: list[Item]
    ai_down: bool
    calls: int


def _prompt(name: str) -> str:
    return resources.files("hqgrowth.ai").joinpath(f"prompts/{name}").read_text(encoding="utf-8")


def _schema(name: str) -> dict[str, Any]:
    return json.loads(resources.files("hqgrowth.ai").joinpath(f"schemas/{name}").read_text(encoding="utf-8"))


class WritingGraph:
    def __init__(self, runner: AiRunner, *, max_attempts: int = 2, review_touch2: bool = True,
                 split_on_bad_batch: bool = True):
        self.runner = runner
        self.max_attempts = max_attempts
        self.review_touch2 = review_touch2
        self.split = split_on_bad_batch
        self.writer_tpl = _prompt("writer.md")
        self.reviewer_tpl = _prompt("reviewer.md")
        self.rewrite_tpl = _prompt("rewrite.md")
        self.writer_schema = _schema("writer_output.json")
        self.reviewer_schema = _schema("reviewer_output.json")
        self.graph = self._build()

    # ------------------------------------------------------------------ graph
    def _build(self) -> Any:
        g = StateGraph(GState)
        g.add_node("write", self._write)
        g.add_node("normalize", self._normalize)
        g.add_node("validate", self._validate)
        g.add_node("review", self._review)
        g.add_node("rewrite", self._rewrite)
        g.add_node("finalize", self._finalize)
        g.add_edge(START, "write")
        g.add_conditional_edges("write", lambda s: "finalize" if s["ai_down"] else "normalize",
                                {"finalize": "finalize", "normalize": "normalize"})
        g.add_edge("normalize", "validate")
        g.add_edge("validate", "review")
        g.add_conditional_edges("review", self._route, {"rewrite": "rewrite", "finalize": "finalize"})
        g.add_conditional_edges("rewrite", lambda s: "finalize" if s["ai_down"] else "normalize",
                                {"finalize": "finalize", "normalize": "normalize"})
        g.add_edge("finalize", END)
        return g.compile()

    def run(self, items: list[Item]) -> list[Item]:
        if not items:
            return []
        out = self.graph.invoke({"items": items, "ai_down": False, "calls": 0}, {"recursion_limit": 50})
        return out["items"]

    # ------------------------------------------------------------------ AI calls
    def _call(self, task: str, items: list[Item], build_prompt: Any, schema: dict[str, Any]
              ) -> tuple[dict[Any, dict[str, Any]], bool, str | None]:
        """Run one AI call for ``items``; returns ({item.key: output}, ai_down, provider)."""
        ids = {f"m{i + 1}": it for i, it in enumerate(items)}
        prompt = build_prompt(ids)
        res = self.runner.run_json(task, prompt, schema, items=len(items))
        if not res.ok and res.error_class not in ("all_down", "no_providers"):
            res = self.runner.run_json(task, prompt, schema, items=len(items))  # retry the whole batch once
        if res.ok:
            out: dict[Any, dict[str, Any]] = {}
            for row in (res.data or {}).get("items") or []:
                it = ids.get(str(row.get("id")))
                if it is not None and id(it) not in out:   # an extra id is ignored
                    out[id(it)] = row
            return out, False, res.provider
        if res.error_class in ("all_down", "no_providers"):
            return {}, True, None
        if self.split and len(items) > 1:
            merged: dict[Any, dict[str, Any]] = {}
            provider = None
            for it in items:
                o, down, prov = self._call(task, [it], build_prompt, schema)
                if down:
                    return merged, True, provider
                merged.update(o)
                provider = provider or prov
            return merged, False, provider
        return {}, False, None

    def _writer_prompt(self, ids: dict[str, Item]) -> str:
        arr = []
        for mid, it in ids.items():
            f = ai_view(it.facts)
            f["id"] = mid
            arr.append(f)
        return self.writer_tpl.replace("{{ITEMS}}", json.dumps(arr, ensure_ascii=False, indent=1))

    def _rewrite_prompt(self, ids: dict[str, Item]) -> str:
        arr = []
        for mid, it in ids.items():
            f = ai_view(it.facts)
            f["id"] = mid
            f["previous_draft"] = it.draft
            f["problems"] = it.problems
            arr.append(f)
        writer = self.writer_tpl.replace("{{ITEMS}}", json.dumps(arr, ensure_ascii=False, indent=1))
        return self.rewrite_tpl.replace("{{WRITER}}", writer)

    def _reviewer_prompt(self, ids: dict[str, Item]) -> str:
        arr = []
        for mid, it in ids.items():
            f = ai_view(it.facts)
            f["id"] = mid
            arr.append({"id": mid, "facts": f, "draft": it.final_placeholder()})
        return self.reviewer_tpl.replace("{{ITEMS}}", json.dumps(arr, ensure_ascii=False, indent=1))

    def _apply_drafts(self, items: list[Item], out: dict[Any, dict[str, Any]], provider: str | None) -> None:
        for it in items:
            it.attempts += 1
            row = out.get(id(it))
            if row is None:
                it.draft = None
                it.problems = ["The AI returned no draft for this item"]
                it.fresh = False
                it.log.append(f"attempt {it.attempts}: no draft")
                continue
            it.draft = {"sms": row.get("sms") if "sms" in it.channels else None,
                        "email_subject": row.get("email_subject") if "email" in it.channels else None,
                        "email_body": row.get("email_body") if "email" in it.channels else None}
            it.problems, it.reviewed, it.review, it.fresh = [], False, None, True
            it.provider = provider or it.provider
            it.log.append(f"attempt {it.attempts}: drafted by {provider}")

    # ------------------------------------------------------------------ nodes
    def _write(self, s: GState) -> GState:
        todo = [it for it in s["items"] if it.outcome is None and it.draft is None and it.attempts == 0]
        if todo:
            out, down, prov = self._call("write", todo, self._writer_prompt, self.writer_schema)
            if down:
                return {**s, "ai_down": True}
            self._apply_drafts(todo, out, prov)
        return s

    def _normalize(self, s: GState) -> GState:
        for it in s["items"]:
            if not it.fresh or not it.draft:
                continue
            link = it.ctx.link
            sms = V.to_placeholder(V.normalize(it.draft.get("sms"), sms=True), link)
            subj = V.normalize(it.draft.get("email_subject"), sms=True)
            body = V.to_placeholder(V.normalize(it.draft.get("email_body"), sms=False), link)
            it.draft = {"sms": sms, "email_subject": subj, "email_body": body}
        return s

    def _validate(self, s: GState) -> GState:
        fresh = [it for it in s["items"] if it.fresh and it.draft]
        for it in fresh:
            it.problems = V.validate_draft(it.draft or {}, it.ctx, it.channels)
        warn = V.batch_warnings({str(id(it)): (it.draft or {}).get("sms") or "" for it in fresh})
        for it in fresh:
            it.warnings = warn.get(str(id(it)), [])
        return s

    def _review(self, s: GState) -> GState:
        todo = [it for it in s["items"] if it.fresh and it.draft and not it.problems]
        need = []
        for it in todo:
            if int(it.facts.get("touch") or 1) == 2 and not self.review_touch2:
                it.reviewed, it.review = True, {"verdict": "pass", "skipped": True}
            else:
                need.append(it)
        if need:
            out, down, _ = self._call("review", need, self._reviewer_prompt, self.reviewer_schema)
            if down:
                for it in s["items"]:
                    it.fresh = False
                return {**s, "ai_down": True}
            for it in need:
                r = out.get(id(it))
                if r is None:
                    it.problems = ["R: the reviewer returned no verdict for this draft"]
                    continue
                it.review = {k: r.get(k) for k in ("verdict", "problems", "accuracy", "relevance", "tone")}
                if r.get("verdict") != "pass" or int(r.get("accuracy") or 0) < 4:
                    probs = [f"R: {p}" for p in (r.get("problems") or [])] or ["R: the reviewer asked for a fix"]
                    if int(r.get("accuracy") or 0) < 4 and r.get("verdict") == "pass":
                        probs.append(f"R: accuracy score {r.get('accuracy')} is below 4")
                    it.problems = probs
                else:
                    it.reviewed = True
        for it in s["items"]:
            it.fresh = False
        return s

    def _route(self, s: GState) -> str:
        if s["ai_down"]:
            return "finalize"
        if any(it.outcome is None and it.problems and it.attempts < self.max_attempts for it in s["items"]):
            return "rewrite"
        return "finalize"

    def _rewrite(self, s: GState) -> GState:
        todo = [it for it in s["items"] if it.outcome is None and it.problems and it.attempts < self.max_attempts]
        if todo:
            out, down, prov = self._call("rewrite", todo, self._rewrite_prompt, self.writer_schema)
            if down:
                return {**s, "ai_down": True}
            self._apply_drafts(todo, out, prov)
        return s

    def _finalize(self, s: GState) -> GState:
        for it in s["items"]:
            if it.outcome:
                continue
            if it.draft and not it.problems and it.reviewed:
                it.outcome = "ready"
            elif it.draft and it.problems and it.attempts >= self.max_attempts:
                it.outcome = "needs_review"
            else:
                it.outcome = "waiting_ai"
        return s

