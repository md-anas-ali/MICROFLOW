#!/usr/bin/env python3
"""Standalone Bangla Shorts pipeline for GitHub Actions (no n8n, no always-on server).

Stages (run sequentially in one process):
  1 topic    pick an unused topic and reserve it in the ledger BEFORE any AI call
  2 script   free multi-provider AI chain -> 7 scenes, 135-155 Bangla words, JSON
  3 voice    ElevenLabs (primary) -> edge-tts bn-BD fallback; optional ElevenLabs SFX
  4 render   scripts/vector_director/renderer.py, one scene per process, 1080x1920 @ 30 fps
  5 mix      concat, Openverse CC0/PD music (or synthesized pad), sidechain ducking,
             two-pass loudnorm to -14 LUFS, final mux
  6 publish  YouTube upload + thumbnail, ledger -> uploaded, optional e-mail

Secrets: read from the env bundle file (MF_BUNDLE_FILE) sent by the Render trigger; the
file is deleted on read and the values are scrubbed from the environment at exit.

Outputs (uploaded as a GitHub Actions artifact by the workflow):
  output/final.mp4  output/thumb.jpg  output/run.json

Usage:
  python3 scripts/run_full_pipeline.py            # full run (uploads unless DRY_RUN=true)
  python3 scripts/run_full_pipeline.py --dry-run  # render only, no upload, no ledger writes
  python3 scripts/run_full_pipeline.py --check    # verify config/tools, call nothing
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import random
import re
import shutil
import smtplib
import ssl
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from email.message import EmailMessage
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
OUT = ROOT / "output"
WORK = Path(os.environ.get("MF_WORK_DIR") or Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "mf_work")
RENDERER = ROOT / "scripts" / "vector_director" / "renderer.py"

SCENES = int(os.environ.get("MF_SCENE_COUNT", "7"))
WORDS_MIN, WORDS_MAX = 135, 155
VISUALS = ["shark", "satellite", "anchor", "volcano", "wind_turbine", "solar_panel", "heart",
           "microscope", "server", "tower", "line_chart", "pie_chart", "character"]
DISCOVER_MARK = "নিজে একদম নতুন"  # the "discover a brand-new topic yourself" slot in each category
UA = "microflow-bangla-shorts/1.0"
HTTP_TIMEOUT = 150


class PipelineError(RuntimeError):
    pass


# ----------------------------------------------------------------- helpers ----
def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def log(step: str, msg: str) -> None:
    print(f"[{now():%H:%M:%S}] [{step}] {msg}", flush=True)


def env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def truthy(name: str, default: bool = False) -> bool:
    v = os.environ.get(name)
    if v is None or not v.strip():
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def norm(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip().lower()


def run(cmd, timeout=None, check=True) -> subprocess.CompletedProcess:
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if check and r.returncode != 0:
        raise PipelineError(f"{Path(cmd[0]).name} failed ({r.returncode}): {r.stderr[-500:]}")
    return r


def http_bytes(url, *, method="GET", headers=None, body=None, timeout=HTTP_TIMEOUT) -> bytes:
    h = {"User-Agent": UA}
    if headers:
        h.update(headers)
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def http_json(url, *, method="GET", headers=None, body=None, timeout=HTTP_TIMEOUT):
    h = {"Accept": "application/json"}
    if headers:
        h.update(headers)
    raw = http_bytes(url, method=method, headers=h, body=body, timeout=timeout)
    return json.loads(raw.decode("utf-8") or "{}")


# ------------------------------------------------------------ multi-key pool ----
# One secret may hold SEVERAL keys separated by comma / semicolon / space / newline (GEMINI_API_KEY = k1,k2,k3).
# Rejected keys (401/402/403, Gemini 400 "API key not valid") are dropped for the run; rate-limited ones (429/5xx) rest.
_KEY_DEAD: set[str] = set()
_KEY_COOL: dict[str, float] = {}
_KEY_STRIKES: dict[str, int] = {}
_KEY_RR: dict[str, int] = {}


def split_keys(raw: str) -> list[str]:
    out: list[str] = []
    for k in re.split(r"[,;\s]+", raw or ""):
        k = k.strip().strip("\"'")
        if k and k not in out:
            out.append(k)
    return out


def usable_keys(name: str) -> list[str]:
    now = time.time()
    ok = [k for k in split_keys(os.environ.get(name, "")) if k not in _KEY_DEAD and _KEY_COOL.get(k, 0) <= now]
    if len(ok) > 1:
        i = _KEY_RR.get(name, 0) % len(ok)
        _KEY_RR[name] = i + 1
        ok = ok[i:] + ok[:i]
    return ok


def key_failed(key: str, code: int) -> None:
    if code in (401, 402, 403):
        _KEY_DEAD.add(key)
    elif code == 429 or code >= 500:
        n = _KEY_STRIKES.get(key, 0) + 1
        _KEY_STRIKES[key] = n
        _KEY_COOL[key] = time.time() + min(60 * 2 ** (n - 1), 1800)


def with_keys(name: str, fn):
    """fn(key) with each usable key of env var `name` until one works; the last HTTPError is raised if all fail."""
    last: Exception | None = None
    for key in usable_keys(name):
        try:
            return fn(key)
        except urllib.error.HTTPError as e:
            if e.code == 400:
                try:
                    body = e.read(600).decode("utf-8", "replace").lower()
                except Exception:  # noqa: BLE001
                    body = ""
                if "api key" in body or "api_key" in body:
                    _KEY_DEAD.add(key)
                    last = e
                    continue
                raise
            if e.code in (401, 402, 403, 429) or e.code >= 500:
                key_failed(key, e.code)
                last = e
                continue
            raise
    if last is not None:
        raise last
    raise PipelineError(f"no usable key left in {name} (all rejected or resting)")


def probe_duration(path: Path) -> float:
    r = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)])
    return float(r.stdout.strip())


# ------------------------------------------------------------ topic ledger ----
class Ledger:
    """Used-topic store. Google Sheet tab (GOOGLE_SHEET_ID + GOOGLE_CREDENTIALS_JSON) if set,
    otherwise data/used_topics.json, which the workflow commits back to the repo.
    Every topic is written as 'reserved' before any AI call, so it can never be picked twice.
    Concurrency is serialised by the workflow's concurrency group."""

    HEADER = ["ts", "category", "topic", "title", "status", "youtube_url", "run_id"]

    def __init__(self, readonly: bool = False):
        self.readonly = readonly
        self.sheet_id = env("GOOGLE_SHEET_ID")
        self.creds_json = env("GOOGLE_CREDENTIALS_JSON")
        self.tab = env("GOOGLE_SHEET_TAB", "UsedTopics")
        self.local = DATA / "used_topics.json"
        self.use_sheet = bool(self.sheet_id and self.creds_json)
        self._svc = None
        log("ledger", "google sheet" if self.use_sheet else "data/used_topics.json")

    def _spreadsheets(self):
        if self._svc is None:
            from google.oauth2.service_account import Credentials
            from googleapiclient.discovery import build
            creds = Credentials.from_service_account_info(
                json.loads(self.creds_json),
                scopes=["https://www.googleapis.com/auth/spreadsheets"])
            self._svc = build("sheets", "v4", credentials=creds, cache_discovery=False).spreadsheets()
        return self._svc

    def rows(self) -> list[dict]:
        if self.use_sheet:
            res = self._spreadsheets().values().get(
                spreadsheetId=self.sheet_id, range=f"{self.tab}!A2:G").execute()
            out = []
            for i, r in enumerate(res.get("values", [])):
                row = dict(zip(self.HEADER, (r + [""] * 7)[:7]))
                row["_row"] = i + 2
                out.append(row)
            return out
        if self.local.exists():
            return json.loads(self.local.read_text(encoding="utf-8") or "[]")
        return []

    def _save_local(self, rows: list[dict]) -> None:
        clean = [{k: v for k, v in r.items() if k != "_row"} for r in rows]
        self.local.write_text(json.dumps(clean, ensure_ascii=False, indent=1), encoding="utf-8")

    def used_keys(self) -> set[str]:
        keys = set()
        for r in self.rows():
            for k in ("topic", "title"):
                v = norm(r.get(k))
                if v:
                    keys.add(v)
        return keys

    def recent_labels(self, n: int = 80) -> list[str]:
        labels = [str(r.get("title") or r.get("topic") or "") for r in self.rows()]
        return [x for x in labels if x][-n:]

    def reserve(self, category: str, topic: str, title: str, run_id: str) -> None:
        if self.readonly:
            log("ledger", "dry run: reservation not written")
            return
        row = {"ts": now().isoformat(timespec="seconds"), "category": category, "topic": topic,
               "title": title, "status": "reserved", "youtube_url": "", "run_id": run_id}
        if self.use_sheet:
            self._spreadsheets().values().append(
                spreadsheetId=self.sheet_id, range=f"{self.tab}!A:G", valueInputOption="RAW",
                insertDataOption="INSERT_ROWS", body={"values": [[row[k] for k in self.HEADER]]}).execute()
        else:
            rows = self.rows()
            rows.append(row)
            self._save_local(rows)
        log("ledger", f"reserved: {topic}")

    def mark(self, run_id: str, status: str, title: str = "", url: str = "") -> None:
        if self.readonly:
            return
        rows = self.rows()
        hits = [r for r in rows if r.get("run_id") == run_id]
        if not hits:
            log("ledger", f"no reservation found for run {run_id}")
            return
        if self.use_sheet:
            hit = hits[-1]
            r = hit["_row"]
            self._spreadsheets().values().update(
                spreadsheetId=self.sheet_id, range=f"{self.tab}!D{r}:F{r}", valueInputOption="RAW",
                body={"values": [[title or hit["title"], status, url or hit["youtube_url"]]]}).execute()
        else:
            for r in hits:
                r["status"] = status
                if title:
                    r["title"] = title
                if url:
                    r["youtube_url"] = url
            self._save_local(rows)
        log("ledger", f"marked {status}")


# ------------------------------------------------------------ topic choice ----
def load_categories() -> dict[str, list[str]]:
    return json.loads((DATA / "topic_categories.json").read_text(encoding="utf-8"))["categories"]


def pick_topic(cats: dict[str, list[str]], used: set[str], manual: str) -> dict:
    if manual:
        if norm(manual) in used:
            raise PipelineError("MICROFLOW_TOPIC was already used; choose a different topic")
        return {"category": "manual", "topic": manual.strip(), "discover": False}
    pool = [(cat, t) for cat, topics in cats.items() for t in topics
            if DISCOVER_MARK not in t and norm(t) not in used]
    if pool:
        cat, topic = random.choice(pool)
        return {"category": cat, "topic": topic, "discover": False}
    cat = random.choice(list(cats))
    brief = next(t for t in cats[cat] if DISCOVER_MARK in t)
    return {"category": cat, "topic": brief, "discover": True}


# -------------------------------------------------------------- AI script ----
# Free-first provider chain. Only providers whose key is set are called.
# Model IDs are defaults; override with <NAME>_MODEL (e.g. GROQ_MODEL) when a provider retires one.
PROVIDERS = [
    dict(name="gemini", key="GEMINI_API_KEY", model="gemini-2.0-flash", kind="gemini"),
    dict(name="groq", key="GROQ_API_KEY", model="llama-3.3-70b-versatile", kind="openai",
         url="https://api.groq.com/openai/v1/chat/completions"),
    dict(name="openrouter", key="OPENROUTER_API_KEY", model="meta-llama/llama-3.3-70b-instruct:free",
         kind="openai", url="https://openrouter.ai/api/v1/chat/completions"),
    dict(name="mistral", key="MISTRAL_API_KEY", model="mistral-small-latest", kind="openai",
         url="https://api.mistral.ai/v1/chat/completions"),
    dict(name="cloudflare", key="CLOUDFLARE_API_TOKEN", model="@cf/meta/llama-3.3-70b-instruct-fp8-fast",
         kind="openai", url="https://api.cloudflare.com/client/v4/accounts/{account}/ai/v1/chat/completions"),
    dict(name="cerebras", key="CEREBRAS_API_KEY", model="llama-3.3-70b", kind="openai",
         url="https://api.cerebras.ai/v1/chat/completions"),
    dict(name="huggingface", key="HF_TOKEN", model="meta-llama/Llama-3.3-70B-Instruct", kind="openai",
         url="https://router.huggingface.co/v1/chat/completions"),
    dict(name="deepinfra", key="DEEPINFRA_API_KEY", model="meta-llama/Llama-3.3-70B-Instruct", kind="openai",
         url="https://api.deepinfra.com/v1/openai/chat/completions"),
    dict(name="together", key="TOGETHER_API_KEY", model="meta-llama/Llama-3.3-70B-Instruct-Turbo",
         kind="openai", url="https://api.together.ai/v1/chat/completions"),
    dict(name="sambanova", key="SAMBANOVA_API_KEY", model="Meta-Llama-3.3-70B-Instruct", kind="openai",
         url="https://api.sambanova.ai/v1/chat/completions"),
]


def provider_chain() -> list[dict]:
    chain = []
    for p in PROVIDERS:
        if not split_keys(env(p["key"])):
            continue
        model = env(f"{p['name'].upper()}_MODEL") or p["model"]
        url = p.get("url", "")
        if p["name"] == "cloudflare":
            acct = env("CLOUDFLARE_ACCOUNT_ID")
            if not acct:
                continue
            url = url.format(account=acct)
        # zero-billing guard: OpenRouter only ever runs its ':free' models
        if p["name"] == "openrouter" and not model.endswith(":free"):
            log("ai", "skip openrouter: zero-billing guard (model must end in ':free')")
            continue
        chain.append(dict(p, model=model, url=url))
    return chain


def call_gemini(p, system, user) -> str:
    base = f"https://generativelanguage.googleapis.com/v1beta/models/{p['model']}:generateContent?key="
    body = {"systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"temperature": 0.7, "responseMimeType": "application/json"}}
    data = with_keys(p["key"], lambda k: http_json(base + k, method="POST", body=body))
    return data["candidates"][0]["content"]["parts"][0]["text"]


def call_openai(p, system, user) -> str:
    body = {"model": p["model"], "temperature": 0.7, "max_tokens": 1500,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    data = with_keys(p["key"], lambda k: http_json(p["url"], method="POST",
                                                    headers={"Authorization": "Bearer " + k}, body=body))
    return data["choices"][0]["message"]["content"]


CALLERS = {"gemini": call_gemini, "openai": call_openai}


def parse_json_loose(text: str):
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    m = re.search(r"\{.*\}", t, re.S)
    return json.loads(m.group(0) if m else t)


def validate_script(obj: dict) -> dict:
    scenes = obj.get("scenes")
    if not isinstance(scenes, list) or len(scenes) != SCENES:
        got = len(scenes) if isinstance(scenes, list) else "none"
        raise ValueError(f"expected {SCENES} scenes, got {got}")
    words = 0
    for i, s in enumerate(scenes):
        text = str(s.get("text", "")).strip()
        if not text:
            raise ValueError(f"scene {i + 1} has no text")
        words += len(text.split())
        s["text"] = text
        s["visual"] = s.get("visual") if s.get("visual") in VISUALS else None
        s["keywords"] = [str(k).strip() for k in (s.get("keywords") or []) if str(k).strip()][:6]
    if not WORDS_MIN <= words <= WORDS_MAX:
        raise ValueError(f"total words {words} outside {WORDS_MIN}-{WORDS_MAX}")
    for k in ("title", "description", "thumbText"):
        if not str(obj.get(k, "")).strip():
            raise ValueError(f"missing {k}")
    obj["title"] = str(obj["title"]).strip()[:95]
    obj["tags"] = [str(x) for x in (obj.get("tags") or [])][:12]
    return obj


def build_prompts(topic: str, bans: list[str]) -> tuple[str, str]:
    system = ("You are a Bangla short-video scriptwriter and 2D motion-graphics director. "
              "Return ONLY valid JSON. No markdown, no commentary.")
    ban_text = "; ".join(bans[-60:]) if bans else "none"
    user = f"""Write a {SCENES}-scene YouTube Shorts script in natural Bangladeshi Bengali (bn-BD).
Topic: "{topic}"

Rules:
- Exactly {SCENES} scenes. Total spoken words across all scenes: {WORDS_MIN} to {WORDS_MAX}. Each scene 15-25 words.
- Scene 1 is a strong hook: a surprising question or fact within the first 3 seconds.
- Facts must be accurate and specific. Do not invent statistics; leave out a number if unsure.
- Write numbers in Bengali words inside "text" (for example: পঁয়তাল্লিশ হাজার). No digits in "text".
- Do not repeat any of these already-used topics or titles: {ban_text}

Return JSON with exactly this shape:
{{"title": "Bangla title, max 70 characters",
  "description": "Bangla description, 2-3 sentences",
  "tags": ["short tags"],
  "thumbText": "Bangla overlay text, max 24 characters",
  "scenes": [
    {{"text": "Bangla narration for this scene",
      "keywords": ["1-4 words from the text to highlight"],
      "visual": "one of: {", ".join(VISUALS)}",
      "emotion": "happy | surprised | sad | thinking",
      "sfx": "4-7 word English sound-effect description",
      "title": "optional short headline, scene 1 only"}}
  ]}}"""
    return system, user


def generate_script(topic: str, bans: list[str]) -> dict:
    chain = provider_chain()
    if not chain:
        raise PipelineError("no AI provider key is set (GEMINI_API_KEY, GROQ_API_KEY, ...)")
    system, user = build_prompts(topic, bans)
    errors = []
    for attempt in range(2):  # two passes over the chain before giving up
        for p in chain:
            try:
                raw = CALLERS[p["kind"]](p, system, user)
                obj = validate_script(parse_json_loose(raw))
                words = sum(len(s["text"].split()) for s in obj["scenes"])
                log("ai", f"script from {p['name']} ({words} words, {len(obj['scenes'])} scenes)")
                return obj
            except urllib.error.HTTPError as e:
                errors.append(f"{p['name']}: HTTP {e.code}")
                log("ai", f"{p['name']} HTTP {e.code}, trying next provider")
            except Exception as e:  # noqa: BLE001 - any failure moves to the next provider
                errors.append(f"{p['name']}: {type(e).__name__}: {str(e)[:120]}")
                log("ai", f"{p['name']} failed: {str(e)[:160]}")
        time.sleep(5)
    raise PipelineError("all AI providers failed: " + " | ".join(errors[-6:]))


# ------------------------------------------------------------------ voice ----
def tts_elevenlabs(text: str, out: Path) -> None:
    voice = env("ELEVENLABS_VOICE_ID")
    if not split_keys(env("ELEVENLABS_API_KEY")) or not voice:
        raise PipelineError("ElevenLabs not configured")
    body = {"text": text, "model_id": env("ELEVENLABS_MODEL", "eleven_multilingual_v2"),
            "voice_settings": {"stability": 0.45, "similarity_boost": 0.78, "style": 0.35,
                               "use_speaker_boost": True}}
    if env("ELEVENLABS_LANGUAGE"):
        body["language_code"] = env("ELEVENLABS_LANGUAGE")
    data = with_keys("ELEVENLABS_API_KEY", lambda key: http_bytes(
        f"https://api.elevenlabs.io/v1/text-to-speech/{voice}?output_format=mp3_44100_128",
        method="POST", headers={"xi-api-key": key, "Accept": "audio/mpeg"}, body=body))
    if len(data) < 2000:
        raise PipelineError("ElevenLabs returned too little audio")
    out.write_bytes(data)


def tts_edge(text: str, out: Path) -> None:
    voice = env("EDGE_TTS_VOICE", "bn-BD-PradeepNeural")
    run([sys.executable, "-m", "edge_tts", "--voice", voice, "--rate", "+5%",
         "--text", text, "--write-media", str(out)], timeout=180)


def make_voice(i: int, text: str) -> tuple[Path, str]:
    mp3 = WORK / f"voice_{i}.mp3"
    try:
        tts_elevenlabs(text, mp3)
        src = "elevenlabs"
    except Exception as e:  # noqa: BLE001
        log("voice", f"scene {i + 1}: ElevenLabs unavailable ({str(e)[:100]}), using edge-tts")
        tts_edge(text, mp3)
        src = "edge-tts"
    if not mp3.exists() or mp3.stat().st_size < 1000:
        raise PipelineError(f"no voice audio for scene {i + 1}")
    return mp3, src


def make_sfx(i: int, prompt: str, dur: float) -> Path | None:
    if not truthy("SFX_ENABLED", True) or not split_keys(env("ELEVENLABS_API_KEY")) or not prompt:
        return None
    try:
        data = with_keys("ELEVENLABS_API_KEY", lambda key: http_bytes(
            "https://api.elevenlabs.io/v1/sound-generation?output_format=mp3_44100_128",
            method="POST", headers={"xi-api-key": key, "Accept": "audio/mpeg"},
            body={"text": prompt, "duration_seconds": max(0.5, min(dur, 8.0)), "prompt_influence": 0.3}))
        p = WORK / f"sfx_{i}.mp3"
        p.write_bytes(data)
        return p
    except Exception as e:  # noqa: BLE001 - SFX is optional, never fatal
        log("sfx", f"scene {i + 1}: skipped ({str(e)[:100]})")
        return None


def scene_audio(voice: Path, sfx: Path | None, dur: float, out: Path) -> None:
    common = ["-t", f"{dur:.3f}", "-ac", "2", "-ar", "48000", "-c:a", "aac", "-b:a", "192k"]
    if sfx is None:
        run(["ffmpeg", "-y", "-i", str(voice), "-filter_complex", "[0:a]apad,aresample=48000[m]",
             "-map", "[m]", *common, str(out)])
    else:
        run(["ffmpeg", "-y", "-i", str(voice), "-stream_loop", "-1", "-i", str(sfx), "-filter_complex",
             "[0:a]apad,aresample=48000[v];[1:a]aresample=48000,volume=0.18[s];"
             "[v][s]amix=inputs=2:duration=first:normalize=0[m]",
             "-map", "[m]", *common, str(out)])


# ----------------------------------------------------------------- render ----
def render_env() -> dict:
    e = os.environ.copy()
    e.setdefault("MICROFLOW_HD", "1")
    e.setdefault("MICROFLOW_FPS", "30")
    e.setdefault("MICROFLOW_FFMPEG_THREADS", "2")
    e.setdefault("MICROFLOW_FONT_DIR", str(ROOT / ".fonts"))
    return e


def scene_payload(s: dict) -> dict:
    p = {"text": s["text"], "keywords": s.get("keywords") or [], "theme": "dark", "particles": "dust"}
    if s.get("visual"):
        p["visual"] = s["visual"]
    if s.get("emotion") in ("happy", "surprised", "sad", "thinking"):
        p["emotion"] = s["emotion"]
    if s.get("title"):
        p["title"] = str(s["title"])[:60]
    return p


def render_scene(i: int, total: int, scene: dict, voice: Path, dur: float, thumb: Path | None) -> Path:
    sj = WORK / f"scene_{i}.json"
    sj.write_text(json.dumps(scene_payload(scene), ensure_ascii=False), encoding="utf-8")
    out = WORK / f"anim_{i}.mp4"
    cmd = [sys.executable, str(RENDERER), "--idx", str(i), "--total", str(total),
           "--scene-json", str(sj), "--audio", str(voice), "--duration", f"{dur:.3f}", "--out", str(out)]
    if thumb is not None:
        cmd += ["--thumb", str(thumb)]
    last = ""
    for attempt in range(2):
        r = subprocess.run(cmd, capture_output=True, text=True, env=render_env(), timeout=900)
        if r.returncode == 0 and out.exists() and out.stat().st_size > 10_000:
            return out
        last = (r.stderr or r.stdout)[-500:]
        log("render", f"scene {i + 1} attempt {attempt + 1} failed; retrying")
    raise PipelineError(f"render scene {i + 1} failed: {last}")


def mux_segment(anim: Path, audio: Path, out: Path) -> None:
    run(["ffmpeg", "-y", "-i", str(anim), "-i", str(audio), "-map", "0:v:0", "-map", "1:a:0",
         "-c:v", "copy", "-c:a", "copy", "-shortest", str(out)])


def concat_segments(segs: list[Path], out: Path) -> None:
    lst = WORK / "concat.txt"
    lst.write_text("".join(f"file '{p.as_posix()}'\n" for p in segs), encoding="utf-8")
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(lst),
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-r", "30",
         "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", str(out)])


# ------------------------------------------------------------------- music ----
BGM_HINTS = [("সমুদ্র", "ocean ambient"), ("মহাকাশ", "space ambient"), ("স্বাস্থ্য", "calm piano"),
             ("ইতিহাস", "documentary orchestral"), ("প্রযুক্তি", "tech electronic ambient"),
             ("বিজ্ঞান", "science ambient"), ("মনোবিজ্ঞান", "calm ambient piano"), ("কৃষি", "acoustic ambient")]


def fetch_bgm(category: str) -> tuple[Path | None, str]:
    """CC0 / public-domain track from Openverse. Returns (path, credit) or (None, '')."""
    terms = [h for c, h in BGM_HINTS if c in category] + ["cinematic ambient", "documentary background"]
    for term in terms:
        q = urllib.parse.urlencode({"q": term, "license": "cc0,pdm", "page_size": "10", "filter_dead": "true"})
        try:
            data = http_json(f"https://api.openverse.org/v1/audio/?{q}")
        except Exception as e:  # noqa: BLE001
            log("bgm", f"openverse '{term}' failed: {str(e)[:100]}")
            continue
        for item in data.get("results", []):
            url = item.get("url")
            dur_s = (item.get("duration") or 0) / 1000
            if not url or (dur_s and dur_s < 20):
                continue
            try:
                blob = http_bytes(url, timeout=60)
            except Exception:  # noqa: BLE001
                continue
            if not (100_000 < len(blob) < 30_000_000):
                continue
            p = WORK / "bgm_src"
            p.write_bytes(blob)
            try:
                run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)])
            except PipelineError:
                continue
            credit = f"Music: \"{item.get('title', 'track')}\" by {item.get('creator', 'unknown')} " \
                     f"({item.get('license', 'CC0').upper()}), {url}"
            return p, credit
    return None, ""


def synth_bgm(dur: float, out: Path) -> None:
    d = f"{dur:.2f}"
    run(["ffmpeg", "-y",
         "-f", "lavfi", "-i", f"sine=frequency=110:duration={d}",
         "-f", "lavfi", "-i", f"sine=frequency=165:duration={d}",
         "-f", "lavfi", "-i", f"anoisesrc=color=pink:duration={d}:amplitude=0.02",
         "-filter_complex", "[0:a][1:a][2:a]amix=inputs=3:normalize=0,lowpass=f=900,volume=0.6[a]",
         "-map", "[a]", "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le", str(out)])


def mix_and_normalize(joined: Path, bgm: Path, dur: float, out_m4a: Path) -> None:
    """Sidechain-duck the music under the voice, then two-pass loudnorm to -14 LUFS."""
    pre = WORK / "mix_pre.wav"
    run(["ffmpeg", "-y", "-i", str(joined), "-stream_loop", "-1", "-i", str(bgm), "-filter_complex",
         "[0:a]aresample=48000,asplit=2[v][vk];"
         f"[1:a]aresample=48000,volume=0.32,atrim=0:{dur:.3f}[bgm];"
         "[bgm][vk]sidechaincompress=threshold=0.02:ratio=8:attack=15:release=350[duck];"
         "[v][duck]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[m]",
         "-map", "[m]", "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le", str(pre)], timeout=900)
    # pass 1: measure
    r = run(["ffmpeg", "-hide_banner", "-i", str(pre), "-af",
             "loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"], check=False)
    blobs = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", r.stderr, re.S)
    if not blobs:
        raise PipelineError("loudnorm measurement produced no output")
    m = json.loads(blobs[-1])
    # pass 2: apply with measured values
    af = (f"loudnorm=I=-14:TP=-1.5:LRA=11:measured_I={m['input_i']}:measured_TP={m['input_tp']}:"
          f"measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:"
          f"offset={m['target_offset']}:linear=true")
    run(["ffmpeg", "-y", "-i", str(pre), "-af", af, "-ar", "48000", "-c:a", "aac", "-b:a", "192k", str(out_m4a)])


def mux_final(video: Path, audio: Path, out: Path) -> None:
    run(["ffmpeg", "-y", "-i", str(video), "-i", str(audio), "-map", "0:v:0", "-map", "1:a:0",
         "-c:v", "copy", "-c:a", "copy", "-shortest", "-movflags", "+faststart", str(out)])


# ------------------------------------------------------------- thumbnail ----
def make_thumb(raw: Path | None, text: str, out: Path) -> None:
    from PIL import Image, ImageDraw, ImageFilter, ImageFont, features

    W, H = 1280, 720
    if raw is not None and raw.exists():
        src = Image.open(raw).convert("RGB")
        scale = max(W / src.width, H / src.height)
        src = src.resize((int(src.width * scale) + 1, int(src.height * scale) + 1))
        left, top = (src.width - W) // 2, (src.height - H) // 2
        base = src.crop((left, top, left + W, top + H)).filter(ImageFilter.GaussianBlur(6))
    else:
        base = Image.new("RGB", (W, H), (10, 12, 24))
    draw = ImageDraw.Draw(base, "RGBA")
    draw.rectangle((0, 0, W, H), fill=(0, 0, 0, 110))

    font_dir = Path(env("MICROFLOW_FONT_DIR", str(ROOT / ".fonts")))
    font_path = font_dir / "NotoSansBengali-Bold.ttf"
    if not font_path.exists():
        font_path = font_dir / "DejaVuSans-Bold.ttf"
    engine = ImageFont.Layout.RAQM if features.check("raqm") else ImageFont.Layout.BASIC
    font = ImageFont.truetype(str(font_path), 96, layout_engine=engine)

    words, lines, cur = text.split(), [], ""
    for w in words:
        trial = f"{cur} {w}".strip()
        if draw.textlength(trial, font=font) > W - 160 and cur:
            lines.append(cur)
            cur = w
        else:
            cur = trial
    lines.append(cur)
    y = (H - len(lines) * 120) // 2
    for line in lines:
        x = (W - draw.textlength(line, font=font)) // 2
        draw.text((x, y), line, font=font, fill=(255, 255, 255), stroke_width=6, stroke_fill=(0, 0, 0))
        y += 120
    base.save(out, "JPEG", quality=92)


# --------------------------------------------------------------- YouTube ----
def youtube_upload(video: Path, thumb: Path, title: str, description: str, tags: list[str]) -> str:
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload
    from google.oauth2.credentials import Credentials

    for need in ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN"):
        if not env(need):
            raise PipelineError(f"{need} is not set")
    creds = Credentials(None, refresh_token=env("YOUTUBE_REFRESH_TOKEN"),
                        token_uri="https://oauth2.googleapis.com/token",
                        client_id=env("YOUTUBE_CLIENT_ID"), client_secret=env("YOUTUBE_CLIENT_SECRET"),
                        scopes=["https://www.googleapis.com/auth/youtube.upload"])
    yt = build("youtube", "v3", credentials=creds, cache_discovery=False)

    status = {"privacyStatus": env("YOUTUBE_PRIVACY", "public"), "selfDeclaredMadeForKids": False}
    hours = env("YOUTUBE_PUBLISH_AT_HOURS")
    if hours:  # schedule: upload private now, YouTube flips it public at publishAt
        status["privacyStatus"] = "private"
        status["publishAt"] = (now() + dt.timedelta(hours=float(hours))).strftime("%Y-%m-%dT%H:%M:%SZ")
    body = {"snippet": {"title": title[:95], "description": description[:4900], "tags": tags[:12],
                        "categoryId": env("YOUTUBE_CATEGORY_ID", "27"), "defaultLanguage": "bn"},
            "status": status}
    req = yt.videos().insert(part="snippet,status", body=body,
                             media_body=MediaFileUpload(str(video), chunksize=8 * 1024 * 1024, resumable=True))
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    vid = resp["id"]
    yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(thumb), mimetype="image/jpeg")).execute()
    return vid


# ----------------------------------------------------------- notifications ----
def notify(subject: str, body: str) -> None:
    host, to = env("SMTP_HOST"), env("NOTIFY_EMAIL")
    if not host or not to:
        return
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = env("SMTP_FROM") or env("SMTP_USER")
    msg["To"] = to
    msg.set_content(body)
    port = int(env("SMTP_PORT", "465"))
    try:
        ctx = ssl.create_default_context()
        if port == 465:
            s = smtplib.SMTP_SSL(host, port, context=ctx, timeout=30)
        else:
            s = smtplib.SMTP(host, port, timeout=30)
            s.starttls(context=ctx)
        with s:
            if env("SMTP_USER"):
                s.login(env("SMTP_USER"), env("SMTP_PASSWORD"))
            s.send_message(msg)
        log("notify", "email sent")
    except Exception as e:  # noqa: BLE001
        log("notify", f"email failed: {e}")


# ---------------------------------------------------------------- checks ----
def check_only() -> int:
    ok = True
    for tool in ("ffmpeg", "ffprobe"):
        found = shutil.which(tool) is not None
        ok &= found
        log("check", f"{tool}: {'ok' if found else 'MISSING'}")
    log("check", f"renderer: {'ok' if RENDERER.exists() else 'MISSING'} ({RENDERER})")
    ok &= RENDERER.exists()
    try:
        from PIL import features
        log("check", f"pillow raqm: {'ok' if features.check('raqm') else 'MISSING (Bengali will break)'}")
        ok &= features.check("raqm")
    except ImportError:
        log("check", "pillow: MISSING")
        ok = False
    chain = provider_chain()
    log("check", "ai providers configured: " + (", ".join(p["name"] for p in chain) or "NONE"))
    ok &= bool(chain)
    log("check", f"elevenlabs: {'configured' if env('ELEVENLABS_API_KEY') and env('ELEVENLABS_VOICE_ID') else 'not set (edge-tts fallback)'}")
    log("check", f"ledger: {'google sheet' if env('GOOGLE_SHEET_ID') and env('GOOGLE_CREDENTIALS_JSON') else 'data/used_topics.json'}")
    log("check", f"youtube: {'configured' if all(env(k) for k in ('YOUTUBE_CLIENT_ID', 'YOUTUBE_CLIENT_SECRET', 'YOUTUBE_REFRESH_TOKEN')) else 'NOT configured'}")
    return 0 if ok else 1


# ------------------------------------------------------------ bundle env ----
SECRET_NAMES: list[str] = []


def load_bundle_file() -> int:
    """Read the private file written by load_bundle.py, delete it, and export the values.
    Values already set in the environment win (except empty ones)."""
    path = env("MF_BUNDLE_FILE")
    if not path:
        return 0
    p = Path(path)
    try:
        values = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        log("bundle", "no bundle file found; using environment as-is")
        return 0
    finally:
        try:
            p.unlink()  # plaintext copy never outlives this read, even on error
        except FileNotFoundError:
            pass
    loaded = 0
    for k, v in values.items():
        if isinstance(v, str) and v and not os.environ.get(k):
            os.environ[k] = v
            SECRET_NAMES.append(k)
            loaded += 1
    log("bundle", f"loaded {loaded} values into the environment (values never printed)")
    return loaded


def scrub_env() -> None:
    """Remove bundle values from this process and drop scratch files."""
    for k in SECRET_NAMES:
        os.environ.pop(k, None)
    SECRET_NAMES.clear()


# ------------------------------------------------------------------ main ----
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true", default=truthy("DRY_RUN"))
    ap.add_argument("--topic", default=env("MICROFLOW_TOPIC"))
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--keep-work", action="store_true")
    args = ap.parse_args()
    load_bundle_file()
    if args.check:
        return check_only()

    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise SystemExit("ffmpeg/ffprobe not found on PATH")
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    OUT.mkdir(exist_ok=True)

    dry = args.dry_run
    run_id = env("GITHUB_RUN_ID") or dt.datetime.now().strftime("local%Y%m%d%H%M%S")
    record: dict = {"run_id": run_id, "dry_run": dry, "started": now().isoformat(), "stages": {}}
    ledger = Ledger(readonly=dry)
    reserved = False
    title = ""
    try:
        cats = load_categories()
        used = ledger.used_keys()
        pick = pick_topic(cats, used, args.topic)
        log("topic", f"{pick['category']} :: {pick['topic']}")
        if not pick["discover"]:
            ledger.reserve(pick["category"], pick["topic"], "", run_id)  # reserve BEFORE any AI call
            reserved = True
        script = generate_script(pick["topic"], ledger.recent_labels(80))
        title = script["title"]
        if norm(title) in used:
            raise PipelineError("generated title duplicates a used topic")
        if pick["discover"]:
            ledger.reserve(pick["category"], pick["topic"], title, run_id)
            reserved = True
        record["topic"] = {"category": pick["category"], "topic": pick["topic"], "title": title}

        # --- voice + per-scene render ---------------------------------------
        n = len(script["scenes"])
        segs, voice_src = [], {}
        for i, s in enumerate(script["scenes"]):
            voice, src = make_voice(i, s["text"])
            voice_src[src] = voice_src.get(src, 0) + 1
            dur = probe_duration(voice) + 0.25
            sfx = make_sfx(i, s.get("sfx", ""), dur)
            aud = WORK / f"scene_audio_{i}.m4a"
            scene_audio(voice, sfx, dur, aud)
            anim = render_scene(i, n, s, aud, dur, WORK / "thumb_raw.jpg" if i == 0 else None)  # padded audio: voice alone is shorter than dur, and ffmpeg -shortest would close the pipe early
            seg = WORK / f"seg_{i}.mp4"
            mux_segment(anim, aud, seg)
            segs.append(seg)
            log("render", f"scene {i + 1}/{n} done ({dur:.1f}s, voice={src})")
        record["stages"]["voice"] = voice_src

        joined = WORK / "joined.mp4"
        concat_segments(segs, joined)
        total = probe_duration(joined)

        # --- music + loudness -------------------------------------------------
        bgm, credit = fetch_bgm(pick["category"])
        if bgm is None:
            bgm = WORK / "bgm_synth.wav"
            synth_bgm(total, bgm)
            credit = ""
            log("bgm", "no CC0/PD track found; using synthesized ambient pad")
        mix_and_normalize(joined, bgm, total, WORK / "mix_final.m4a")
        final = OUT / "final.mp4"
        mux_final(joined, WORK / "mix_final.m4a", final)

        thumb = OUT / "thumb.jpg"
        make_thumb(WORK / "thumb_raw.jpg", script["thumbText"], thumb)
        record["stages"]["render"] = {"seconds": round(total, 1), "scenes": n}

        # --- publish ------------------------------------------------------------
        url = ""
        if dry:
            log("publish", "dry run: YouTube upload skipped")
        else:
            tags = script["tags"]
            desc = script["description"].strip()
            if credit:
                desc += f"\n\n{credit}"
            vid = youtube_upload(final, thumb, title, desc, tags)
            url = f"https://youtu.be/{vid}"
            ledger.mark(run_id, "uploaded", title=title, url=url)
            reserved = False
            log("publish", f"uploaded {url}")
        record["youtube_url"] = url
        record["social"] = {"status": "skipped",
                            "reason": "Facebook/Instagram/TikTok/Dailymotion posting is not in this runner yet"}
        record["ok"] = True
        (OUT / "run.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        notify(f"[MICROFLOW] OK: {title}", json.dumps(record, ensure_ascii=False, indent=2))
        print(json.dumps({"ok": True, "title": title, "url": url, "dry_run": dry}, ensure_ascii=False))
        return 0
    except Exception as e:  # noqa: BLE001
        err = "".join(traceback.format_exception_only(type(e), e)).strip()
        log("error", err)
        if reserved:
            try:
                ledger.mark(run_id, "failed", title=title)
            except Exception as me:  # noqa: BLE001
                log("ledger", f"could not mark failed: {me}")
        record.update({"ok": False, "error": err})
        OUT.mkdir(exist_ok=True)
        (OUT / "run.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        notify("[MICROFLOW] FAILED", err)
        return 1
    finally:
        scrub_env()
        if not args.keep_work:
            shutil.rmtree(WORK, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
