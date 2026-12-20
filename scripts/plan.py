#!/usr/bin/env python3
"""MICROFLOW plan.py - topic -> plan.json   (step 1 of 2, see .github/workflows/plan.yml)

  1. web research with ddgs; the LLM may only pick 6 facts from the sources it was given (numbers are checked against the source text)
  2. script: N scenes, 1-2 short sentences each, scene 1 = hook, last scene = closing line
  3. ONE visual style for the whole video
  4. one English text-to-video prompt (30-45 words, style last) per scene
  5. every LLM answer is validated; a wrong answer is retried up to 3 times with the reason

Only local open-source models (Ollama, Qwen2.5). No API key, nothing secret is read or printed.

  python3 scripts/plan.py --print-model                     -> prints the model that will be used (also GITHUB_OUTPUT model=...)
  TOPIC="..." python3 scripts/plan.py --out plan.json       (LANGUAGE=bn, SCENES=5, OLLAMA_MODEL= may be set as env or flags)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path

OLLAMA_URL = "http://127.0.0.1:11434"
TRIES = 3

LANG_NAMES = {"bn": "Bengali (বাংলা)", "en": "English", "hi": "Hindi", "mr": "Marathi", "ta": "Tamil", "te": "Telugu", "ur": "Urdu",
              "ar": "Arabic", "es": "Spanish", "fr": "French", "de": "German", "pt": "Portuguese", "id": "Indonesian", "tr": "Turkish", "ru": "Russian"}
# Unicode blocks per language: used to reject an answer that came back in the wrong language (Latin-script languages are not checked)
SCRIPT_RANGES = {"bn": [(0x0980, 0x09FF)], "hi": [(0x0900, 0x097F)], "mr": [(0x0900, 0x097F)], "ta": [(0x0B80, 0x0BFF)], "te": [(0x0C00, 0x0C7F)],
                 "ur": [(0x0600, 0x06FF)], "ar": [(0x0600, 0x06FF)], "ru": [(0x0400, 0x04FF)]}
# a text-to-video prompt must never ask for writing in the picture
BANNED_VISUAL = re.compile(r"\b(text|texts|logo|logos|caption|captions|subtitle|subtitles|watermark|letters?|words?|signs?|signage|writing|typography|title|banner)\b", re.I)


def log(msg: str) -> None:
    print(f"[plan] {msg}", flush=True)


def die(msg: str) -> None:
    print(f"::error::{msg}", flush=True)
    sys.exit(1)


def set_output(key: str, value: str) -> None:
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"{key}={value}\n")


# ------------------------------------------------------------------ small text helpers
def norm(s: str) -> str:
    """Bengali / Devanagari / Arabic digits -> ASCII digits, so numbers can be compared across languages."""
    return "".join(str(unicodedata.digit(c, c)) if c.isdigit() else c for c in s)


def numbers(s: str) -> set[str]:
    """Numbers with 2+ digits ('1969', '3.5', '1,000' -> '1000'). Single digits are ignored (too many harmless 'one/1')."""
    found = (n.replace(",", "").rstrip(".") for n in re.findall(r"\d+(?:[.,]\d+)*", norm(s)))
    return {n for n in found if len(n) > 1}


def has_numbers_only_from(text: str, corpus: str, what: str) -> None:
    corpus = norm(corpus).replace(",", "")
    bad = sorted(n for n in numbers(text) if n not in corpus)
    if bad:
        raise ValueError(f"{what} contains number(s) {bad} that are not in the allowed source text - never invent numbers")


def lang_ok(text: str, lang: str) -> bool:
    ranges = SCRIPT_RANGES.get(lang)
    if not ranges:
        return True
    letters = [c for c in text if c.isalpha()]
    inside = sum(1 for c in letters if any(a <= ord(c) <= b for a, b in ranges))
    return bool(letters) and inside / len(letters) >= 0.7


def words(s: str) -> int:
    return len(s.split())


# ------------------------------------------------------------------ model + Ollama
def vram_mb() -> int:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=20).stdout
        return max(int(x) for x in out.split() if x.isdigit())
    except Exception:  # noqa: BLE001  (no nvidia-smi = no GPU)
        return 0


def pick_model() -> str:
    return os.environ.get("OLLAMA_MODEL", "").strip() or ("qwen2.5:32b" if vram_mb() >= 24000 else "qwen2.5:14b")


def http_json(url: str, body: dict | None = None, timeout: int = 60) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST" if data else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def ollama_up() -> bool:
    try:
        http_json(OLLAMA_URL + "/api/version", timeout=3)
        return True
    except Exception:  # noqa: BLE001
        return False


def ensure_ollama(model: str, models_dir: Path) -> None:
    if not shutil.which("ollama"):
        die("ollama is not installed on this runner (the workflow step 'System packages + Ollama' installs it)")
    env = {**os.environ, "OLLAMA_MODELS": str(models_dir)}
    if not ollama_up():
        models_dir.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["ollama", "serve"], env=env, stdout=open(models_dir.parent / "ollama.log", "ab"), stderr=subprocess.STDOUT)
        for _ in range(60):
            if ollama_up():
                break
            time.sleep(1)
        else:
            die("the Ollama server did not start (see ollama.log)")
    log(f"pulling {model} (layers already in the cache are skipped)")
    if subprocess.run(["ollama", "pull", model], env=env).returncode != 0:
        die(f"could not pull the model {model}")


def chat(model: str, system: str, user: str, schema: dict, temperature: float, seed: int) -> str:
    body = {"model": model, "stream": False, "keep_alive": "30m", "format": schema,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "options": {"temperature": temperature, "num_ctx": 16384, "seed": seed}}
    try:
        res = http_json(OLLAMA_URL + "/api/chat", body, timeout=1800)
    except urllib.error.HTTPError as e:
        if e.code != 400:
            raise
        body["format"] = "json"                  # an older Ollama without JSON-schema output
        res = http_json(OLLAMA_URL + "/api/chat", body, timeout=1800)
    return res["message"]["content"]


def ask(model: str, system: str, user: str, schema: dict, check, label: str, temperature: float = 0.4) -> dict:
    """Ask, parse JSON, validate with check(data) (raises ValueError). 3 tries; the reason of a rejection is fed back to the model."""
    err = ""
    for attempt in range(1, TRIES + 1):
        prompt = user if not err else f"{user}\n\nYour previous answer was REJECTED: {err}\nFix exactly that and answer again."
        try:
            data = json.loads(chat(model, system, prompt, schema, temperature, seed=attempt))
            check(data)
            return data
        except (ValueError, KeyError, TypeError) as e:       # JSONDecodeError is a ValueError
            err = str(e)[:300]
            log(f"{label}: attempt {attempt}/{TRIES} rejected - {err}")
    die(f"{label}: the model did not give a valid answer after {TRIES} tries ({err})")
    return {}


# ------------------------------------------------------------------ 1. research
def page_text(url: str) -> str:
    try:
        import trafilatura
        html = trafilatura.fetch_url(url)
        return (trafilatura.extract(html) or "") if html else ""
    except Exception:  # noqa: BLE001  (a page that cannot be read is simply skipped)
        return ""


def research(topic: str) -> list[dict]:
    from ddgs import DDGS
    hits, seen = [], set()
    for q in (topic, f"{topic} facts", f"{topic} history and key numbers"):
        try:
            found = DDGS().text(q, max_results=8) or []
        except Exception as e:  # noqa: BLE001
            log(f"search '{q}' failed: {str(e)[:120]}")
            continue
        for h in found:
            url = h.get("href") or ""
            if url and url not in seen:
                seen.add(url)
                hits.append(h)
    sources = []
    for h in hits[:8]:
        text = f"{h.get('title', '')}. {h.get('body', '')}"
        if len(sources) < 5:                       # read the first pages in full, the rest only by snippet
            text += " " + page_text(h["href"])
        if len(text.strip()) > 80:
            sources.append({"id": len(sources) + 1, "title": h.get("title", ""), "url": h["href"], "text": " ".join(text.split())[:1800]})
    if not sources:
        die(f"web search found no usable sources for '{topic}'")
    log(f"{len(sources)} sources")
    return sources


def get_facts(model: str, topic: str, lang: str, sources: list[dict]) -> list[dict]:
    schema = {"type": "object", "required": ["facts"], "properties": {"facts": {"type": "array", "items": {
        "type": "object", "required": ["fact", "source"], "properties": {"fact": {"type": "string"}, "source": {"type": "integer"}}}}}}
    system = ("You extract facts ONLY from the numbered sources you are given. Never add anything from your own memory. "
              "Every fact must be stated in the source you name. Copy numbers exactly as the source writes them; never calculate or round. "
              f"Write each fact as one short sentence in {LANG_NAMES.get(lang, lang)}. Answer in JSON.")
    user = f"Topic: {topic}\n\nSources:\n" + "\n\n".join(f"[{s['id']}] {s['title']}\n{s['text']}" for s in sources) + \
           "\n\nGive exactly 6 different, interesting, true facts about the topic: {\"facts\": [{\"fact\": \"...\", \"source\": <source number>}]}"

    def check(d: dict) -> None:
        facts = d["facts"]
        if len(facts) != 6:
            raise ValueError(f"need exactly 6 facts, got {len(facts)}")
        for f in facts:
            sid = f["source"]
            if not isinstance(sid, int) or not 1 <= sid <= len(sources):
                raise ValueError(f"source must be a number from 1 to {len(sources)}")
            if len(f["fact"].strip()) < 15:
                raise ValueError("a fact is too short")
            if not lang_ok(f["fact"], lang):
                raise ValueError(f"facts must be written in {LANG_NAMES.get(lang, lang)}")
            has_numbers_only_from(f["fact"], sources[sid - 1]["text"], f"fact '{f['fact'][:40]}'")

    d = ask(model, system, user, schema, check, "facts", temperature=0.2)
    return [{"fact": f["fact"].strip(), "source": sources[f["source"] - 1]["url"]} for f in d["facts"]]


# ------------------------------------------------------------------ 2. script
def get_script(model: str, topic: str, lang: str, n: int, facts: list[dict]) -> dict:
    schema = {"type": "object", "required": ["title", "scenes"], "properties": {"title": {"type": "string"}, "scenes": {
        "type": "array", "items": {"type": "object", "required": ["narration"], "properties": {"narration": {"type": "string"}}}}}}
    lname = LANG_NAMES.get(lang, lang)
    system = (f"You write narration for a vertical short video in {lname}. Use ONLY the given facts; never invent facts or numbers. "
              f"Exactly {n} scenes. Each scene has 1-2 short, simple sentences (each under 14 words) that a child can follow. "
              "Scene 1 is a HOOK: a surprising question or claim that makes people keep watching. "
              f"Scene {n} is a memorable closing line. Answer in JSON.")
    user = f"Topic: {topic}\nFacts:\n" + "\n".join(f"- {f['fact']}" for f in facts) + f"\n\nWrite a short title and the {n} scenes in {lname}."
    corpus = " ".join(f["fact"] for f in facts)

    def check(d: dict) -> None:
        if not str(d["title"]).strip() or len(d["title"]) > 90:
            raise ValueError("title must be 1-90 characters")
        if len(d["scenes"]) != n:
            raise ValueError(f"need exactly {n} scenes, got {len(d['scenes'])}")
        for i, s in enumerate(d["scenes"], 1):
            t = s["narration"].strip()
            sentences = [x for x in re.split(r"[।.!?؟]+", t) if x.strip()]
            if not 1 <= len(sentences) <= 2:
                raise ValueError(f"scene {i} must have 1-2 sentences")
            if any(words(x) > 16 for x in sentences):
                raise ValueError(f"scene {i} has a sentence over 16 words - make it shorter and simpler")
            if not lang_ok(t, lang):
                raise ValueError(f"scene {i} is not written in {lname}")
            has_numbers_only_from(t, corpus, f"scene {i}")

    d = ask(model, system, user, schema, check, "script", temperature=0.6)
    return {"title": d["title"].strip(), "narrations": [s["narration"].strip() for s in d["scenes"]]}


# ------------------------------------------------------------------ 3. one style, 4. one prompt per scene
def get_style(model: str, title: str, facts: list[dict]) -> str:
    schema = {"type": "object", "required": ["style"], "properties": {"style": {"type": "string"}}}
    system = ("Choose ONE visual style for a whole short video: colour palette, lighting and camera look, as a short English phrase of 5-10 words. "
              "Example: warm golden tones, soft cinematic light, shallow depth of field. No words about text, logos or writing. Answer in JSON.")
    user = f"Video title: {title}\nFacts:\n" + "\n".join(f"- {f['fact']}" for f in facts)

    def check(d: dict) -> None:
        s = d["style"].strip()
        if not 5 <= words(s) <= 10:
            raise ValueError(f"style must be 5-10 words, got {words(s)}")
        if BANNED_VISUAL.search(s) or not s.isascii():
            raise ValueError("style must be plain English and must not mention text, logos or writing")

    return ask(model, system, user, schema, check, "style", temperature=0.5)["style"].strip().rstrip(".")


def get_prompts(model: str, title: str, style: str, narrations: list[str]) -> list[str]:
    n = len(narrations)
    schema = {"type": "object", "required": ["prompts"], "properties": {"prompts": {"type": "array", "items": {"type": "string"}}}}
    system = ("You write English text-to-video prompts, one per scene. Each prompt is 25-35 words and has: ONE clear subject, ONE simple action, "
              "ONE camera movement (for example slow push-in, pan left, tilt up, orbit), and the lighting. Describe only what the camera sees. "
              "Never mention text, letters, words, signs, titles, logos, captions or watermarks. Do not describe the overall style: it is added later. "
              f"Return exactly {n} prompts in scene order, as JSON.")
    user = f"Video title: {title}\nOverall style (added later, do not repeat): {style}\nScenes:\n" + "\n".join(f"{i}. {t}" for i, t in enumerate(narrations, 1))

    def check(d: dict) -> None:
        if len(d["prompts"]) != n:
            raise ValueError(f"need exactly {n} prompts, got {len(d['prompts'])}")
        for i, p in enumerate(d["prompts"], 1):
            if not 25 <= words(p) <= 35:
                raise ValueError(f"prompt {i} must be 25-35 words, got {words(p)}")
            if BANNED_VISUAL.search(p):
                raise ValueError(f"prompt {i} mentions text/logo/writing - remove it")
            if not p.isascii():
                raise ValueError(f"prompt {i} must be English")

    d = ask(model, system, user, schema, check, "prompts", temperature=0.6)
    return [f"{p.strip().rstrip('.')}. {style}." for p in d["prompts"]]        # 25-35 words + 5-10 words style = 30-45 words


# ------------------------------------------------------------------ main
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--topic", default=os.environ.get("TOPIC", ""))
    ap.add_argument("--language", default=os.environ.get("LANGUAGE", "bn") or "bn")
    ap.add_argument("--scenes", type=int, default=int(os.environ.get("SCENES", "5") or 5))
    ap.add_argument("--out", default="plan.json")
    ap.add_argument("--models-dir", default=os.environ.get("OLLAMA_DIR", str(Path.home() / ".ollama" / "models")))
    ap.add_argument("--print-model", action="store_true")
    a = ap.parse_args()

    model = pick_model()
    if a.print_model:
        print(model)
        set_output("model", model)
        return 0

    topic, lang, n = a.topic.strip(), a.language.strip().lower(), a.scenes
    if not topic:
        die("topic is empty")
    if not 2 <= n <= 12:
        die("scenes must be between 2 and 12")
    log(f"topic='{topic[:60]}' language={lang} scenes={n} model={model} vram={vram_mb()} MB")
    if vram_mb() == 0:
        log("::notice::no GPU found - the LLM runs on CPU and will be slow")

    ensure_ollama(model, Path(a.models_dir))
    sources = research(topic)
    facts = get_facts(model, topic, lang, sources)
    script = get_script(model, topic, lang, n, facts)
    style = get_style(model, script["title"], facts)
    prompts = get_prompts(model, script["title"], style, script["narrations"])

    plan = {"title": script["title"], "topic": topic, "language": lang, "model": model, "style": style, "facts": facts,
            "scenes": [{"narration": t, "video_prompt": p} for t, p in zip(script["narrations"], prompts)]}
    Path(a.out).write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"wrote {a.out}: '{plan['title']}', {n} scenes, style: {style}")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(f"### {plan['title']}\n*style:* {style}\n\n" + "\n".join(f"{i}. {s['narration']}" for i, s in enumerate(plan["scenes"], 1)) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
