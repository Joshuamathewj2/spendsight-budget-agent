"""Seeded synthetic client campaigns. No real brands, no real performance data."""
from __future__ import annotations

import random
from dataclasses import dataclass, field

MARKETS = ("Austin", "Denver", "Lisbon", "Pune")
PLACEMENTS = ("feed", "stories", "search")


@dataclass
class Ad:
    ad_id: str
    copy: str
    cta: str
    media: str


@dataclass
class Scope:
    scope_id: str
    market: str
    placement: str
    cap_usd: float  # remaining approved spend for this scope; 0 = not eligible


@dataclass
class Row:
    """Delivery results for one ad in one scope, aggregated to the reporting cutoff."""
    ad_id: str
    scope_id: str
    impressions: int
    clicks: int
    spend: float
    outcomes: int
    guard_num: int
    guard_den: int
    pending_outcomes: bool = False  # outcome count still settling at the cutoff


@dataclass
class ABTest:
    test_id: str
    ad_a: str
    ad_b: str
    changed: str
    held_fixed: str
    a_n: int
    a_conv: int
    b_n: int
    b_conv: int


@dataclass
class Client:
    client_id: str
    name: str
    goal: str
    outcome: str
    objective: str  # cost_per_outcome
    budget: float
    guard_metric: str
    guard_limit_pct: float
    as_of: str
    ads: list[Ad] = field(default_factory=list)
    scopes: list[Scope] = field(default_factory=list)
    rows: list[Row] = field(default_factory=list)
    tests: list[ABTest] = field(default_factory=list)


_SPECS = [
    ("c01", "Northwind Coffee Roasters", "Get new subscribers to start a coffee subscription", "paid_subscription_start", "refund_rate", 8.0, 300),
    ("c02", "Lumen Solar", "Book home-solar assessments", "qualified_assessment_booked", "no_show_rate", 15.0, 520),
    ("c03", "Trailhead Gear", "Sell the new rain-shell jacket", "fulfilled_jacket_order", "return_rate", 12.0, 410),
    ("c04", "PocketLedger", "Install the budgeting app and link a bank", "linked_account_new_install", "seven_day_uninstall_rate", 20.0, 250),
    ("c05", "Verdant Meals", "Start a meal-kit trial", "trial_started_and_first_box_shipped", "cancel_in_week_one_rate", 25.0, 600),
    ("c06", "Quill Learning", "Enrol students in the spring coding course", "paid_enrolment", "refund_rate", 6.0, 380),
]

_COPY = [
    ("Free shipping on your first order this week.", "Shop Now", "image"),
    ("Made by people who actually use it every day.", "Learn More", "video"),
    ("Start today, cancel any time. No lock-in.", "Sign Up", "image"),
    ("Limited run: see why customers keep coming back.", "Get Offer", "video"),
    ("Compare it side by side before you decide.", "Learn More", "text"),
]


def build_clients(seed: int = 2026) -> dict[str, Client]:
    rng = random.Random(seed)
    clients: dict[str, Client] = {}
    for cid, name, goal, outcome, guard, limit, budget in _SPECS:
        c = Client(cid, name, goal, outcome, "cost_per_outcome", float(budget), guard, limit, "2026-12-10")
        for i, (copy, cta, media) in enumerate(_COPY[: rng.choice((4, 5))], start=1):
            c.ads.append(Ad(f"{cid}_ad{i}", copy, cta, media))
        for m in rng.sample(MARKETS, 3):
            for p in rng.sample(PLACEMENTS, 2):
                cap = 0.0 if rng.random() < 0.12 else float(rng.choice((60, 90, 120, 150)))
                c.scopes.append(Scope(f"{cid}_{m[:3].lower()}_{p}", m, p, cap))
        base_rate = {a.ad_id: rng.uniform(0.012, 0.05) for a in c.ads}
        trap = max(base_rate, key=base_rate.get)  # best-looking ad breaches the guardrail
        thin = min(base_rate, key=base_rate.get)  # one ad has almost no delivery
        for a in c.ads:
            tested = rng.sample(c.scopes, 1 if a.ad_id == thin else rng.randint(2, 4))
            for s in tested:
                impr = rng.randint(1500, 3000) if a.ad_id == thin else rng.randint(9000, 26000)
                clicks = int(impr * rng.uniform(0.012, 0.03))
                spend = round(clicks * rng.uniform(0.35, 0.9), 2)
                outs = int(clicks * base_rate[a.ad_id] * rng.uniform(5, 9))
                g_den = max(outs, 1)
                g_rate = (limit * rng.uniform(1.4, 2.0) if a.ad_id == trap else limit * rng.uniform(0.3, 0.85)) / 100
                row = Row(a.ad_id, s.scope_id, impr, clicks, spend, outs, int(g_den * g_rate), g_den)
                row.pending_outcomes = rng.random() < 0.06
                c.rows.append(row)
        ads = [a.ad_id for a in c.ads]
        for t in range(1, 3):
            a, b = rng.sample(ads, 2)
            n = rng.choice((900, 2400, 6000))
            pa, pb = base_rate[a] * 6, base_rate[b] * 6
            c.tests.append(ABTest(
                f"{cid}_t{t}", a, b,
                rng.choice(("headline", "media type", "call-to-action label")),
                "audience, placement, offer, dates, total spend",
                n, sum(rng.random() < pa for _ in range(n)), n, sum(rng.random() < pb for _ in range(n)),
            ))
        clients[cid] = c
    return clients
