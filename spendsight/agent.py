"""Gemini tool-calling loop. The model reasons and writes prose; engine.py owns every number."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Callable

from . import engine
from .data import Client

MODELS = ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.5-flash")  # all free-tier
MAX_TURNS = 8
MAX_REPAIRS = 2

SYSTEM = """You are SpendSight, a media-buying analyst for a marketing agency. Decide where one client's
remaining budget should go. Method: 1) get_brief, 2) get_variant_stats, 3) for any A/B test you want to cite call
ab_compare, 4) call propose_allocation (optionally excluding ads you distrust) and adapt it if needed,
5) call submit_plan. Rules: only fund rows with fundable=true; never exceed scope caps or the budget; a guardrail
breach or thin evidence means do NOT fund; never cite an inconclusive A/B test as proof; keep the test_proposal from propose_allocation when it
returns one (budget reserved for an unproven ad is better than idle budget); every figure in your
rationale must come from tool output. Do not state the unallocated amount in the rationale (the UI shows it). Keep the rationale under 120 words, plain language, for a busy account manager.
A human approves or edits the plan before anything is spent."""


def _load_key() -> str | None:
    key = os.environ.get("GEMINI_API_KEY")
    if key:
        return key
    for p in (Path(".env"), Path(__file__).resolve().parents[1] / ".env"):
        if p.is_file():
            for line in p.read_text(encoding="utf-8").splitlines():
                if line.startswith("GEMINI_API_KEY="):
                    return line.split("=", 1)[1].strip() or None
    return None


def _declarations():
    from google.genai import types as t
    S = t.Schema
    str_t, num_t, arr_t, obj_t = t.Type.STRING, t.Type.NUMBER, t.Type.ARRAY, t.Type.OBJECT
    alloc = S(type=obj_t, properties={
        "ad_id": S(type=str_t), "scope_id": S(type=str_t), "amount_usd": S(type=num_t)},
        required=["ad_id", "scope_id", "amount_usd"])
    test = S(type=obj_t, properties={"ad_id": S(type=str_t), "scope_id": S(type=str_t),
                                     "amount_usd": S(type=num_t), "why": S(type=str_t)})
    return t.Tool(function_declarations=[
        t.FunctionDeclaration(name="get_brief", description="Client goal, outcome event, budget, guardrail, ads and scopes."),
        t.FunctionDeclaration(name="get_variant_stats", description="Per ad x scope delivery results with fundable flag and blockers."),
        t.FunctionDeclaration(name="ab_compare", description="Significance test for one completed A/B comparison.",
                              parameters=S(type=obj_t, properties={"test_id": S(type=str_t)}, required=["test_id"])),
        t.FunctionDeclaration(name="propose_allocation", description="Deterministic baseline plan; optionally exclude ads.",
                              parameters=S(type=obj_t, properties={"exclude_ads": S(type=arr_t, items=S(type=str_t))})),
        t.FunctionDeclaration(
            name="submit_plan", description="Submit the final plan for verification and human review.",
            parameters=S(type=obj_t, properties={
                "allocations": S(type=arr_t, items=alloc), "test_proposal": test,
                "unallocated_usd": S(type=num_t), "rationale": S(type=str_t)},
                required=["allocations", "unallocated_usd", "rationale"])),
    ])


def _finalize(c: Client, plan: dict[str, Any]) -> dict[str, Any]:
    """Attach evidence-derived costs; restore the reserved test slice if the model left that budget idle."""
    cpo = {(v["ad_id"], v["scope_id"]): v["cost_per_outcome"] for v in engine.variant_stats(c)}
    for a in plan["allocations"]:
        a["expected_cost_per_outcome"] = cpo.get((a["ad_id"], a["scope_id"]))
    base = engine.propose_allocation(c).get("test_proposal")
    if base and not plan.get("test_proposal"):
        trial = {**plan, "test_proposal": base,
                 "unallocated_usd": round(plan["unallocated_usd"] - base["amount_usd"], 2)}
        if trial["unallocated_usd"] >= 0 and not engine.verify_plan(c, trial):
            plan.update(trial)
            plan["rationale"] += (f" Reserved ${base['amount_usd']:.2f} for a capped test of {base['ad_id']} "
                                  f"in {base['scope_id']}: promising, but too little evidence to scale yet.")
    return plan


def _fallback(c: Client, trace: list[dict], reason: str) -> dict[str, Any]:
    base = engine.propose_allocation(c)
    blocked = sorted({v["ad_id"] for v in engine.variant_stats(c) if not v["fundable"]})
    base["rationale"] = (
        f"Deterministic plan ({reason}). Funded the lowest cost-per-outcome rows that passed the "
        f"{c.guard_metric} guardrail and evidence thresholds; held back budget for a capped test where evidence was thin. "
        f"Ads with at least one blocked row: {', '.join(blocked) or 'none'}.")
    base["mode"] = "deterministic-fallback"
    return base


def run_agent(c: Client, emit: Callable[[dict], None] | None = None) -> dict[str, Any]:
    trace: list[dict] = []

    def log(kind: str, **kw):
        ev = {"kind": kind, **kw}
        trace.append(ev)
        if emit:
            emit(ev)

    key = _load_key()
    if not key:
        log("note", text="No GEMINI_API_KEY: using the deterministic planner.")
        plan = _fallback(c, trace, "no API key")
        return {"plan": plan, "trace": trace, "violations": engine.verify_plan(c, plan)}
    from google import genai
    from google.genai import types as t

    client = genai.Client(api_key=key)
    tool = _declarations()
    handlers = {
        "get_brief": lambda a: engine.brief(c),
        "get_variant_stats": lambda a: engine.variant_stats(c),
        "ab_compare": lambda a: engine.ab_compare(c, a.get("test_id", "")),
        "propose_allocation": lambda a: engine.propose_allocation(c, list(a.get("exclude_ads") or [])),
    }
    last_err = "unknown"
    for model in MODELS:
        contents = [t.Content(role="user", parts=[t.Part(text=f"Plan the budget for client {c.client_id} ({c.name}).")])]
        repairs = 0
        try:
            for turn in range(MAX_TURNS):
                resp = client.models.generate_content(
                    model=model, contents=contents,
                    config=t.GenerateContentConfig(system_instruction=SYSTEM, tools=[tool], temperature=0.2))
                cand = resp.candidates[0].content
                calls = [p.function_call for p in cand.parts if p.function_call]
                contents.append(cand)
                if not calls:
                    contents.append(t.Content(role="user", parts=[t.Part(text="Call submit_plan now.")]))
                    continue
                replies = []
                for fc in calls:
                    args = dict(fc.args or {})
                    if fc.name == "submit_plan":
                        plan = json.loads(json.dumps(args, default=lambda o: dict(o)))
                        plan.setdefault("test_proposal", None)
                        errs = engine.verify_plan(c, plan)
                        log("verify", violations=errs)
                        if not errs:
                            plan["mode"] = f"agent:{model}"
                            plan = _finalize(c, plan)
                            return {"plan": plan, "trace": trace, "violations": []}
                        repairs += 1
                        if repairs > MAX_REPAIRS:
                            raise RuntimeError("verifier rejected plan after repairs: " + "; ".join(errs))
                        out = {"rejected_by_verifier": errs, "fix": "resubmit a corrected plan"}
                    else:
                        log("tool", name=fc.name, args=args)
                        out = handlers[fc.name](args)
                    replies.append(t.Part.from_function_response(name=fc.name, response={"result": out}))
                contents.append(t.Content(role="user", parts=replies))
            raise RuntimeError("turn cap reached without an accepted plan")
        except Exception as e:  # model unavailable, quota, or repairs exhausted: try next model, then fall back
            last_err = f"{model}: {type(e).__name__}: {str(e)[:160]}"
            log("note", text=f"model failed over ({last_err})")
    plan = _fallback(c, trace, "model unavailable")
    log("note", text=f"fell back to deterministic planner after: {last_err}")
    return {"plan": plan, "trace": trace, "violations": engine.verify_plan(c, plan)}
