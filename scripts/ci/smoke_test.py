#!/usr/bin/env python3
"""Smoke test that runs BEFORE the expensive production render. Each check is independent and reports pass | fail | skip with a reason.

  python3 scripts/ci/smoke_test.py [--require graphs,captions,...] [--report smoke_report.json]

checks: graphs   every ComfyUI workflow (FLUX, Wan 5B, Wan A14B +- Lightning) is internally consistent, and the hardware plan resolves
        browser  headless Chromium opens a public page, returns Markdown, and leaves NO browser process behind   (ENABLE_AI_BROWSER=1)
        ollama   Ollama serves the planned Qwen 2.5 model and answers a JSON prompt                              (LLM_BACKEND=ollama|auto)
        tts      Kokoro (or the configured backend) speaks one sentence
        captions Faster-Whisper word timestamps -> .srt/.ass -> FFmpeg burns the .ass into a test video
        memory   release_memory() returns RAM, and torch.cuda.empty_cache() runs when CUDA exists
Skips are never failures unless the check is listed in --require (the workflow requires only what its inputs enabled).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from engine import config, runtime                                 # noqa: E402
from engine.render import hardware                                 # noqa: E402

RESULTS: dict[str, dict] = {}


def check(name):
    def deco(fn):
        def run():
            t0 = time.time()
            try:
                r = fn()
                RESULTS[name] = {"status": "skip" if r and r.startswith("skip:") else "pass", "detail": (r or "")[:300], "s": round(time.time() - t0, 1)}
            except Exception as e:  # noqa: BLE001
                RESULTS[name] = {"status": "fail", "detail": f"{type(e).__name__}: {str(e)[:300]}", "s": round(time.time() - t0, 1)}
                traceback.print_exc()
            print(f"[{RESULTS[name]['status'].upper():4}] {name}: {RESULTS[name]['detail']}")
        run.check_name = name
        return run
    return deco


@check("graphs")
def graphs():
    from engine.visual import comfy
    hw = hardware.detect_ml()
    plan = hardware.plan_models(hw, dry_run=config.dry_run())
    built = {"flux-gguf": comfy.flux_graph("a heart", 1, 704, 1280), "flux-fp8": comfy.flux_graph("a heart", 1, 704, 1280, gguf=False),
             "wan5b-gguf": comfy.wan5b_graph("k.png", "m", 1, 704, 1280, 121), "wan5b-fp16": comfy.wan5b_graph("k.png", "m", 1, 704, 1280, 121, gguf=False),
             "a14b-gguf-lightning": comfy.wana14b_graph("k.png", "m", 1, 480, 832, 81), "a14b-fp8-lightning": comfy.wana14b_graph("k.png", "m", 1, 480, 832, 81, gguf=False),
             "a14b-fp8-plain": comfy.wana14b_graph("k.png", "m", 1, 480, 832, 81, gguf=False, lightning=False),
             "t2v-a14b-gguf": comfy.wana14b_t2v_graph("m", 1, 480, 832, 81), "t2v-a14b-fp8": comfy.wana14b_t2v_graph("m", 1, 480, 832, 81, gguf=False),
             "t2v-5b-text-only": comfy.wan5b_graph(None, "m", 1, 704, 1280, 121)}
    for name, g in built.items():
        bad = comfy.validate_graph(g)
        assert not bad, f"{name}: {bad}"
        json.dumps(g)
    return f"{len(built)} workflows valid; tier={plan['tier']} wan={plan['wan']} flux={plan['flux']} llm={plan['llm']}"


@check("browser")
def browser():
    if not config.ai_browser_enabled():
        return "skip: ENABLE_AI_BROWSER is off"
    from engine.browser import driver, tools
    page = tools.browse_and_extract("https://example.com", 2000)
    assert "example" in page["markdown"].lower(), "no content extracted"
    for blocked in ("http://127.0.0.1:8188", "http://169.254.169.254/latest/meta-data", "file:///etc/passwd"):
        assert not driver.is_public_url(blocked), f"SSRF guard let {blocked} through"
    left = driver.shutdown_all_sync()
    ps = subprocess.run(["pgrep", "-fc", "chrom"], capture_output=True, text=True).stdout.strip()
    assert left == 0 and ps in ("0", ""), f"browser left behind (registry={left}, chromium procs={ps})"
    return f"extracted {len(page['markdown'])} chars, SSRF guard ok, no leftover browser"


@check("ollama")
def ollama():
    if not config.uses_ollama():
        return "skip: LLM_BACKEND=gateway"
    from engine.ai.local_model import OllamaModel
    plan = hardware.plan_models(hardware.detect_ml(), dry_run=config.dry_run())
    m = OllamaModel(Path(tempfile.gettempdir()), plan["llm"])
    try:
        assert m.start(), "Ollama did not start / pull the model"
        from engine.core import http_json
        r = http_json(m.url + "/chat/completions", method="POST", timeout=300, body={
            "model": m.model, "messages": [{"role": "user", "content": 'Reply with exactly this JSON and nothing else: {"ok": true}'}],
            "response_format": {"type": "json_object"}, "max_tokens": 40, "temperature": 0})
        txt = r["choices"][0]["message"]["content"]
        assert json.loads(txt).get("ok") is True, f"unexpected answer {txt[:80]}"
        return f"{m.model} answered"
    finally:
        m.stop()


@check("tts")
def tts():
    from engine import languages
    from engine.audio import voice
    out = Path(tempfile.mkdtemp()) / "t.wav"
    r = voice.narrate("The human heart beats about one hundred thousand times every single day.", out, languages.get("en"))
    assert r["dur"] > 1.5, f"voice too short ({r['dur']}s)"
    voice.unload_tts()
    return f"{r['source']}: {r['dur']:.1f}s, chain={voice.tts_chain(languages.get('en'))}"


@check("captions")
def captions():
    from engine.audio import captions as cap
    d = Path(tempfile.mkdtemp())
    words = [{"w": w, "start": i * 0.4, "end": i * 0.4 + 0.35} for i, w in enumerate("the heart beats about one hundred thousand times a day".split())]
    chunks = cap.group(words)
    cap.write_srt(chunks, d / "c.srt")
    cap.write_ass(chunks, d / "c.ass", 540, 960)
    assert (d / "c.srt").stat().st_size > 20 and (d / "c.ass").stat().st_size > 200
    if not cap.ass_supported():
        return "skip: this ffmpeg has no libass"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=0x101820:s=540x960:d=4:r=24", "-f", "lavfi", "-i", "sine=f=220:d=4", "-shortest",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(d / "in.mp4")], check=True, timeout=120)
    cap.burn_ass(d / "in.mp4", d / "c.ass", d / "out.mp4")
    assert (d / "out.mp4").stat().st_size > 5000
    return "srt + ass written, ass burned by ffmpeg"


@check("memory")
def memory():
    before = runtime.ram_mb().get("available", 0)
    blob = bytearray(300 * 1024 * 1024)                               # simulate a stage that allocates, then ends
    blob[0] = 1
    del blob
    runtime.release_memory("smoke")
    after = runtime.ram_mb().get("available", 0)
    assert not before or after >= before - 150, f"RAM did not come back (before {before} MB, after {after} MB)"
    torch = sys.modules.get("torch")
    return f"ram {before}->{after} MB; cuda cleanup {'ran' if torch and torch.cuda.is_available() else 'n/a (no CUDA)'}"


ALL = [graphs, browser, ollama, tts, captions, memory]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--require", default="graphs,captions,memory")
    ap.add_argument("--only", default="")
    ap.add_argument("--report", default="smoke_report.json")
    a = ap.parse_args()
    required = {x for x in a.require.split(",") if x}
    for fn in ALL:
        if a.only and fn.check_name not in a.only.split(","):
            continue
        with runtime.stage("smoke-" + fn.check_name):
            fn()
    failed = [n for n, r in RESULTS.items() if r["status"] == "fail" or (r["status"] == "skip" and n in required)]
    Path(a.report).write_text(json.dumps({"results": RESULTS, "required": sorted(required), "failed": failed, "toggles": config.summary()}, indent=2))
    print("SMOKE", "FAILED: " + ", ".join(failed) if failed else "PASSED")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
