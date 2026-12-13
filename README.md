# SpendSight

**An agent that tells a marketing agency where a client's remaining ad budget should go, and a person approves every dollar.**

Agencies spend hours per client pulling delivery reports, checking guardrail metrics, doing scope-cap maths and writing the case for a plan. SpendSight reads the evidence, proposes an allocation, explains it, and stops at a human checkpoint. Nothing is "spent" until a reviewer approves, optionally after editing amounts.

[Demo video](#demo) · Python 3.12 · Flask · Gemini free tier

## What makes it trustworthy

| Layer | Owns | Why |
| --- | --- | --- |
| Gemini (tool-calling loop) | Which evidence to inspect, which ads to distrust, the plain-language rationale | Judgment and prose |
| Deterministic tools (`spendsight/engine.py`) | Every number: cost per outcome, guardrail rates, A/B significance, baseline allocation | The model never invents a figure |
| Independent verifier (`verify_plan`) | Budget, scope caps, fundability, guardrails, arithmetic | A bad plan is bounced back for up to 2 repair rounds, and re-checked again when a human edits it |
| Human checkpoint (UI) | Approve, edit, or reject | Accountability; decisions are logged to `approvals.jsonl` |

If the model is unavailable or fails verification, a deterministic planner produces the plan, labelled as such.

```mermaid
flowchart LR
  A[Client brief + delivery evidence] --> B[Gemini tool-calling agent]
  B <--> C[Deterministic tools]
  B --> D[submit_plan]
  D --> E{Verifier}
  E -- violations --> B
  E -- ok --> F[Human review: approve / edit / reject]
  F --> G[(approvals.jsonl)]
  B -. model down .-> H[Deterministic planner] --> E
```

Cases the evidence is built to test: an ad with the best cost per outcome that breaches the guardrail, an ad with too little delivery, outcomes still settling at the cutoff, scopes with no approved spend, and A/B tests that are inconclusive and must not be cited as proof.

## Run it

```bash
python -m venv .venv && .venv/Scripts/activate      # source .venv/bin/activate on macOS/Linux
pip install -r requirements.txt
echo GEMINI_API_KEY=your-key > .env                 # free key from https://aistudio.google.com/apikey
python -m spendsight.app                            # http://127.0.0.1:5057
python -m pytest -q tests
```

Without a key the app still runs using the deterministic planner.

## Data

All data is synthetic and seeded (`spendsight/data.py`): six fictional clients, no real brands, no personal data. `build_clients(seed)` is deterministic.

## AI disclosure

- **Runtime:** Gemini via the Google AI Studio free tier (`gemini-3.5-flash-lite`, failing over to `gemini-3.1-flash-lite` then `gemini-3.5-flash`). No paid plan or credits.
- **Per run:** about 4 to 6 model calls (brief, stats, baseline, submit, plus a repair round if the verifier objects), roughly 6 to 12 k tokens.
- **Built with AI assistance:** this code was written with Claude Code (Anthropic) under the author's direction.
- **No secrets** are committed; `.env` is git-ignored.

## Time saved (estimate)

By hand: about 25 minutes per client (pull reports, check the guardrail, cap arithmetic, write the note). With SpendSight: a 5 to 15 second agent run plus about 3 minutes of review, so roughly 20 minutes saved per client. The app records an estimate per approved decision. The 25-minute baseline is an assumption, not a measurement.

## Origin

SpendSight grew out of an agent built for the HackerRank Orchestrate December 2026 campaign-planning challenge (not submitted). That private code was tied to the challenge dataset, so this repository is a fresh implementation of the same idea on synthetic data, with a web interface and the human approval step added. No challenge data is included.

## Limitations

- Evidence is aggregated per ad and scope; there is no time-series or creative-content analysis here.
- Thresholds (minimum spend and outcomes, 15% test reserve) are fixed constants, not learned.
- The 50% single-row concentration cap and greedy allocation are simple heuristics, not an optimiser.
- Small samples mean the planner can still be wrong; that is what the reviewer is for.

## Demo

`python tools/record_demo.py` re-records the walkthrough video (Playwright, edge-tts, ffmpeg).
