"""Record the demo video: Playwright drives the live app, edge-tts narrates, ffmpeg muxes.

Run with the app already serving on 127.0.0.1:5057:  python tools/record_demo.py
Output: recordings/spendsight-demo.mp4
"""
from __future__ import annotations

import asyncio
import shutil
import subprocess
import time
from pathlib import Path

import edge_tts
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "recordings"
VOICE = "en-US-AndrewNeural"
URL = "http://127.0.0.1:5057/"
FFMPEG = shutil.which("ffmpeg") or r"C:\Users\Administrator.TNEB\AppData\Local\Programs\ffmpeg\bin\ffmpeg.exe"
FFPROBE = str(Path(FFMPEG).with_name("ffprobe.exe")) if Path(FFMPEG).suffix else "ffprobe"

# (narration, action name)
STEPS = [
    ("Marketing agencies lose hours deciding where a client's last budget should go. SpendSight is an agent that does the analysis in seconds, and a person approves every dollar.", "intro"),
    ("Here is Northwind Coffee Roasters. Three hundred dollars left, and a guardrail: the refund rate must stay under eight percent.", "open"),
    ("This is the evidence at the reporting cutoff. Ad three has the best cost per outcome, but its refund rate is over the limit, so it is blocked. Ad two simply has too little data.", "scroll_evidence"),
    ("Completed A B tests are checked for significance. This one is inconclusive, so the agent is not allowed to cite it as proof.", "scroll_tests"),
    ("Now the agent runs. Gemini calls deterministic tools to read the brief, the delivery stats, and a baseline allocation. Every number comes from those tools, never from the model.", "run"),
    ("Before the plan reaches me, an independent verifier checks caps, budget, and guardrails. Nothing is spent yet.", "show_plan"),
    ("This is the human checkpoint. If I try to overspend a placement, the verifier blocks the approval.", "overspend"),
    ("So I correct the amount, leave a note, and approve. The decision is logged, along with the estimated time saved.", "approve"),
    ("Let us try a second client. Lumen Solar has a larger budget, and a fifteen percent no show guardrail instead of a refund rate.", "open2"),
    ("Under the hood there are three layers. The model reasons and writes the explanation. Deterministic Python tools own every number. And an independent verifier gates each plan, with up to two repair rounds, before a human ever sees it. If the model is unavailable, a deterministic planner takes over, so the tool never fails silently.", "run2"),
    ("The agent explains what it funded and what it excluded. Rejecting is always an option. This time I reject the plan, and the reason is logged for the account team, so a person stays accountable for every decision.", "reject"),
    ("That is about twenty minutes saved per client, on free tier Gemini models only. SpendSight: the agent proposes, a human decides.", "outro"),
]


def tts_all() -> list[tuple[Path, float]]:
    OUT.mkdir(exist_ok=True)
    clips = []
    for i, (text, _) in enumerate(STEPS):
        p = OUT / f"vo_{i}.mp3"
        asyncio.run(edge_tts.Communicate(text, VOICE, rate="-4%").save(str(p)))
        dur = float(subprocess.check_output([FFPROBE, "-v", "error", "-show_entries", "format=duration",
                                             "-of", "default=nw=1:nk=1", str(p)], text=True).strip())
        clips.append((p, dur))
    return clips


def record(clips: list[tuple[Path, float]]) -> tuple[Path, list[float]]:
    starts: list[float] = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1280, "height": 720},
                                  record_video_dir=str(OUT / "raw"), record_video_size={"width": 1280, "height": 720})
        page = ctx.new_page()
        page.goto(URL)
        page.wait_for_selector(".client")
        t0 = time.time()
        original = {}
        for (clip, dur), (_, act) in zip(clips, STEPS):
            starts.append(time.time() - t0 + 0.3)
            t_step = time.time()
            if act == "open":
                page.click(".client >> nth=0")
                page.wait_for_selector("#run")
            elif act == "scroll_evidence":
                page.mouse.wheel(0, 330)
            elif act == "scroll_tests":
                page.mouse.wheel(0, 420)
            elif act == "run":
                page.click("#run")
                page.wait_for_selector("#plan table", timeout=180_000)
            elif act == "show_plan":
                page.evaluate("document.querySelector('#plan').scrollIntoView({behavior:'smooth'})")
            elif act == "overspend":
                inp = page.locator("#plan input").first
                original["v"] = inp.input_value()
                inp.fill("500")
                page.click("#ok")
                page.wait_for_selector("#msg .bad")
            elif act == "approve":
                page.locator("#plan input").first.fill(original["v"])
                page.fill("#note", "Reviewed the exclusions and caps. Approved.")
                page.click("#ok")
                page.wait_for_selector("#msg .ok")
            elif act == "open2":
                page.evaluate("window.scrollTo({top:0,behavior:'smooth'})")
                page.click(".client >> nth=1")
                page.wait_for_selector("#run")
            elif act == "run2":
                page.click("#run")
                page.wait_for_selector("#plan table", timeout=180_000)
            elif act == "reject":
                page.evaluate("document.querySelector('#plan').scrollIntoView({behavior:'smooth'})")
                page.fill("#note", "Rejected for now: want to review the market caps first.")
                page.click("#no")
                page.wait_for_selector("#msg .ok")
            remaining = dur + 0.6 - (time.time() - t_step)
            if remaining > 0:
                page.wait_for_timeout(int(remaining * 1000))
        page.wait_for_timeout(1200)
        video = page.video
        ctx.close()
        path = Path(video.path())
        browser.close()
    return path, starts


def mux(video: Path, clips: list[tuple[Path, float]], starts: list[float]) -> Path:
    inputs, filters = [], []
    for i, ((clip, _), st) in enumerate(zip(clips, starts)):
        inputs += ["-i", str(clip)]
        filters.append(f"[{i + 1}:a]adelay={int(st * 1000)}|{int(st * 1000)}[a{i}]")
    mix = "".join(f"[a{i}]" for i in range(len(clips))) + f"amix=inputs={len(clips)}:normalize=0[aout]"
    out = OUT / "spendsight-demo.mp4"
    cmd = [FFMPEG, "-y", "-i", str(video), *inputs, "-filter_complex", ";".join(filters + [mix]),
           "-map", "0:v", "-map", "[aout]", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "23",
           "-c:a", "aac", "-b:a", "128k", "-shortest", str(out)]
    subprocess.run(cmd, check=True, capture_output=True)
    return out


if __name__ == "__main__":
    c = tts_all()
    v, s = record(c)
    print("video:", mux(v, c, s))
