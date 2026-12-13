"""Flask app: evidence, agent run, and the human approval checkpoint."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory

from . import engine
from .agent import run_agent
from .data import build_clients

ROOT = Path(__file__).resolve().parents[1]
LOG = ROOT / "approvals.jsonl"
MANUAL_MINUTES = 25  # assumed hand time per client: pull reports, check guardrail, cap maths, write note

app = Flask(__name__, static_folder=str(ROOT / "static"), static_url_path="/static")
CLIENTS = build_clients()
PENDING: dict[str, dict] = {}


@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.get("/api/clients")
def clients():
    return jsonify([{"client_id": c.client_id, "name": c.name, "budget_usd": c.budget, "goal": c.goal} for c in CLIENTS.values()])


@app.get("/api/clients/<cid>")
def client_detail(cid):
    c = CLIENTS.get(cid)
    if not c:
        return jsonify({"error": "unknown client"}), 404
    return jsonify({"brief": engine.brief(c), "stats": engine.variant_stats(c),
                    "tests": [engine.ab_compare(c, t.test_id) for t in c.tests]})


@app.post("/api/run/<cid>")
def run(cid):
    c = CLIENTS.get(cid)
    if not c:
        return jsonify({"error": "unknown client"}), 404
    t0 = time.time()
    res = run_agent(c)
    res["seconds"] = round(time.time() - t0, 1)
    PENDING[cid] = res
    return jsonify(res)


@app.post("/api/decision/<cid>")
def decision(cid):
    """Human checkpoint: nothing is 'spent' until a person approves, optionally after editing amounts."""
    c = CLIENTS.get(cid)
    body = request.get_json(force=True)
    if not c or cid not in PENDING:
        return jsonify({"error": "run the agent first"}), 400
    plan = body.get("plan") or PENDING[cid]["plan"]
    verdict = body.get("decision")
    errs = engine.verify_plan(c, plan) if verdict == "approve" else []
    if errs:
        return jsonify({"error": "edited plan fails verification", "violations": errs}), 422
    edited = plan != PENDING[cid]["plan"]
    record = {"client_id": cid, "decision": verdict, "edited_by_human": edited, "note": body.get("note", ""),
              "plan": plan if verdict == "approve" else None, "agent_seconds": PENDING[cid]["seconds"],
              "ts": time.strftime("%Y-%m-%dT%H:%M:%S")}
    with LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")
    PENDING.pop(cid, None)
    saved = max(0.0, MANUAL_MINUTES - 3 - record["agent_seconds"] / 60)
    return jsonify({"recorded": True, "edited_by_human": edited, "estimated_minutes_saved": round(saved, 1)})


@app.get("/api/approvals")
def approvals():
    rows = [json.loads(x) for x in LOG.read_text(encoding="utf-8").splitlines()] if LOG.is_file() else []
    return jsonify(rows)


def main() -> None:
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "5057")), debug=False)


if __name__ == "__main__":
    main()
