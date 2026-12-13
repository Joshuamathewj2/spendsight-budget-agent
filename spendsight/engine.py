"""Deterministic tools: every number the agent may quote comes from here."""
from __future__ import annotations

import math
from typing import Any

from .data import Client

MIN_SPEND_FOR_DECISION = 40.0
MIN_OUTCOMES = 8
TEST_RESERVE_PCT = 0.15
GAP_BLOCKER = "scope not eligible (cap 0)"
THIN_BLOCKER = "thin evidence"


def _row_view(c: Client, r) -> dict[str, Any]:
    scope = next(s for s in c.scopes if s.scope_id == r.scope_id)
    cpo = round(r.spend / r.outcomes, 2) if r.outcomes else None
    guard = round(100 * r.guard_num / r.guard_den, 1) if r.guard_den else None
    reasons = []
    if scope.cap_usd <= 0:
        reasons.append(GAP_BLOCKER)
    if r.pending_outcomes:
        reasons.append("outcomes still settling at cutoff")
    if r.spend < MIN_SPEND_FOR_DECISION or r.outcomes < MIN_OUTCOMES:
        reasons.append(THIN_BLOCKER)
    if guard is not None and guard > c.guard_limit_pct:
        reasons.append(f"{c.guard_metric} {guard}% > limit {c.guard_limit_pct}%")
    return {
        "ad_id": r.ad_id, "scope_id": r.scope_id, "market": scope.market, "placement": scope.placement,
        "scope_cap_usd": scope.cap_usd, "impressions": r.impressions, "clicks": r.clicks,
        "spend_usd": r.spend, "outcomes": r.outcomes, "cost_per_outcome": cpo,
        "guardrail_pct": guard, "fundable": not reasons, "blockers": reasons,
    }


def brief(c: Client) -> dict[str, Any]:
    return {
        "client_id": c.client_id, "client": c.name, "goal": c.goal, "outcome_event": c.outcome,
        "objective": "minimise cost per outcome", "budget_usd": c.budget, "as_of": c.as_of,
        "guardrail": f"{c.guard_metric} must stay <= {c.guard_limit_pct}%",
        "ads": [{"ad_id": a.ad_id, "copy": a.copy, "cta": a.cta, "media": a.media} for a in c.ads],
        "scopes": [{"scope_id": s.scope_id, "market": s.market, "placement": s.placement, "cap_usd": s.cap_usd} for s in c.scopes],
    }


def variant_stats(c: Client) -> list[dict[str, Any]]:
    return [_row_view(c, r) for r in c.rows]


def ab_compare(c: Client, test_id: str) -> dict[str, Any]:
    t = next((x for x in c.tests if x.test_id == test_id), None)
    if t is None:
        return {"error": f"unknown test {test_id}", "known": [x.test_id for x in c.tests]}
    pa, pb = t.a_conv / t.a_n, t.b_conv / t.b_n
    pool = (t.a_conv + t.b_conv) / (t.a_n + t.b_n)
    se = math.sqrt(pool * (1 - pool) * (1 / t.a_n + 1 / t.b_n)) or 1e-9
    z = (pb - pa) / se
    p = math.erfc(abs(z) / math.sqrt(2))
    verdict = "B better" if p < 0.05 and pb > pa else "A better" if p < 0.05 else "inconclusive"
    return {
        "test_id": t.test_id, "ad_a": t.ad_a, "ad_b": t.ad_b, "changed_element": t.changed,
        "held_fixed": t.held_fixed, "a_rate_pct": round(100 * pa, 2), "b_rate_pct": round(100 * pb, 2),
        "n_per_arm": t.a_n, "p_value": round(p, 4), "verdict": verdict,
        "note": "inconclusive: do not cite as proof, propose a larger test" if verdict == "inconclusive" else "",
    }


def propose_allocation(c: Client, exclude_ads: list[str] | None = None) -> dict[str, Any]:
    """Greedy by lowest cost per outcome across fundable rows, honouring scope caps; reserve a test slice."""
    exclude = set(exclude_ads or [])
    rows = [v for v in variant_stats(c) if v["fundable"] and v["ad_id"] not in exclude]
    rows.sort(key=lambda v: v["cost_per_outcome"])
    thin = [v for v in variant_stats(c)
            if THIN_BLOCKER in v["blockers"] and GAP_BLOCKER not in v["blockers"] and v["outcomes"] > 0]
    reserve = round(c.budget * TEST_RESERVE_PCT, 2) if thin else 0.0
    spendable = c.budget - reserve
    cap_left = {s.scope_id: s.cap_usd for s in c.scopes}
    allocs, left = [], spendable
    for v in rows:
        amt = round(min(left, cap_left[v["scope_id"]], spendable * 0.5), 2)
        if amt < 5:
            continue
        allocs.append({"ad_id": v["ad_id"], "scope_id": v["scope_id"], "amount_usd": amt,
                       "expected_cost_per_outcome": v["cost_per_outcome"]})
        cap_left[v["scope_id"]] = round(cap_left[v["scope_id"]] - amt, 2)
        left = round(left - amt, 2)
    test = None
    if thin and cap_left[thin[0]["scope_id"]] >= reserve:
        test = {"ad_id": thin[0]["ad_id"], "scope_id": thin[0]["scope_id"], "amount_usd": reserve,
                "why": "promising but too little evidence to scale; run a capped test first"}
    used = sum(a["amount_usd"] for a in allocs) + (reserve if test else 0)
    return {"allocations": allocs, "test_proposal": test, "unallocated_usd": round(c.budget - used, 2)}


def verify_plan(c: Client, plan: dict[str, Any]) -> list[str]:
    """Independent gate. Returns violations; an empty list means the plan may be shown to the human."""
    errs: list[str] = []
    views = {(v["ad_id"], v["scope_id"]): v for v in variant_stats(c)}
    caps = {s.scope_id: s.cap_usd for s in c.scopes}
    used: dict[str, float] = {}
    total = 0.0
    for a in plan.get("allocations", []):
        key = (a.get("ad_id"), a.get("scope_id"))
        amt = float(a.get("amount_usd", 0))
        total += amt
        used[key[1]] = used.get(key[1], 0) + amt
        v = views.get(key)
        if v is None:
            errs.append(f"{key}: no delivery evidence for this ad in this scope")
        elif not v["fundable"]:
            errs.append(f"{key}: not fundable ({'; '.join(v['blockers'])})")
        if amt <= 0:
            errs.append(f"{key}: amount must be positive")
    t = plan.get("test_proposal")
    if t:
        total += float(t.get("amount_usd", 0))
        used[t.get("scope_id")] = used.get(t.get("scope_id"), 0) + float(t.get("amount_usd", 0))
    for sid, amt in used.items():
        if amt > caps.get(sid, 0) + 1e-6:
            errs.append(f"{sid}: {round(amt, 2)} exceeds scope cap {caps.get(sid, 0)}")
    if total > c.budget + 1e-6:
        errs.append(f"total {round(total, 2)} exceeds budget {c.budget}")
    if abs((c.budget - total) - float(plan.get("unallocated_usd", -1))) > 0.01:
        errs.append(f"unallocated_usd should be {round(c.budget - total, 2)}")
    return errs
