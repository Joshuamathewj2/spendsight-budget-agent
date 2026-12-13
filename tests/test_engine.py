from spendsight import engine
from spendsight.data import build_clients

CLIENTS = build_clients()


def test_seed_is_deterministic():
    a, b = build_clients(), build_clients()
    assert [r.spend for r in a["c01"].rows] == [r.spend for r in b["c01"].rows]


def test_baseline_plan_passes_verifier_for_every_client():
    for c in CLIENTS.values():
        plan = engine.propose_allocation(c)
        assert engine.verify_plan(c, plan) == [], c.client_id


def test_guardrail_breach_is_never_fundable():
    for c in CLIENTS.values():
        for v in engine.variant_stats(c):
            if v["guardrail_pct"] is not None and v["guardrail_pct"] > c.guard_limit_pct:
                assert not v["fundable"]


def test_verifier_rejects_overspend_and_unfundable_rows():
    c = CLIENTS["c01"]
    bad = next(v for v in engine.variant_stats(c) if not v["fundable"])
    plan = {"allocations": [{"ad_id": bad["ad_id"], "scope_id": bad["scope_id"], "amount_usd": c.budget * 2}],
            "test_proposal": None, "unallocated_usd": 0}
    errs = engine.verify_plan(c, plan)
    assert any("not fundable" in e for e in errs) and any("exceeds budget" in e for e in errs)


def test_ab_compare_flags_inconclusive():
    verdicts = {engine.ab_compare(c, t.test_id)["verdict"] for c in CLIENTS.values() for t in c.tests}
    assert "inconclusive" in verdicts


def test_unknown_test_reports_known_ids():
    assert "known" in engine.ab_compare(CLIENTS["c01"], "nope")
