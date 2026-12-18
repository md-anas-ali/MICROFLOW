#!/usr/bin/env python3
"""Autonomous trend research agent -> researched_topic.json (the input of `python -m engine --topic-file ...`).

Pipeline
  1. browser-use (headless Chromium via Playwright) + langchain-openai, both pointed at the central FreeLLMAPI gateway
     (FREELLMAPI_BASE_URL, default http://localhost:8000/v1), browse the web and collect what is viral / curious RIGHT NOW
     (science and tech news, space, unexplained mysteries).
  2. One structuring call to the same gateway turns the findings into the JSON below (facts carry their source url).
  3. Fallbacks, so the factory never stops: no browser or agent failure -> RSS / API feeds read over plain HTTP;
     no feed or no gateway -> a curated evergreen topic.

Output (researched_topic.json)
  {"topic", "category", "language", "angle", "hook", "why_trending",
   "facts": [{"claim", "confidence": high|medium|low, "why_sure", "source"}],   <- same shape engine/story/prompts.research() uses
   "avoid": [...], "keywords": [...], "sources": [urls], "method": "browser-use|http-feeds|curated", "researched_at": ISO time}

This file is deliberately self-contained (standard library, plus browser-use / langchain-openai when installed) so it can run in
its own virtualenv: browser-use pins old langchain / pydantic versions that must not touch the video engine's environment.

  python scripts/trend_researcher.py --out researched_topic.json --language bn [--category science] [--hint "black holes"]
  python scripts/trend_researcher.py --no-browser          # feeds only
  python scripts/trend_researcher.py --raw-file notes.txt  # skip browsing: structure these notes
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

os.environ.setdefault("ANONYMIZED_TELEMETRY", "false")      # before browser-use is imported: no telemetry calls from the runner
DEFAULT_GATEWAY = "http://localhost:8000/v1"      # identical default in engine/config.py and scripts/auto_inject_keys.py (FREELLMAPI_BASE_URL overrides)
CATEGORIES = ("science", "technology", "space", "mystery", "nature", "history", "health")
START_PAGES = [
    "https://news.ycombinator.com/",
    "https://www.sciencedaily.com/news/top/science/",
    "https://phys.org/",
    "https://www.livescience.com/",
    "https://www.nasa.gov/news/",
]


def log(msg: str) -> None:
    print(f"[trend] {msg}", file=sys.stderr, flush=True)


# ---------------------------------------------------------------- gateway config
def gw_base() -> str:
    b = (os.environ.get("FREELLMAPI_BASE_URL") or os.environ.get("ENGINE_GATEWAY_URL") or DEFAULT_GATEWAY).strip().rstrip("/")
    return b if b.endswith("/v1") else b + "/v1"


def gw_key() -> str:
    return (os.environ.get("FREELLMAPI_API_KEY") or os.environ.get("FREELLMAPI_UNIFIED_KEY") or "local").strip()


def gw_model() -> str:
    return (os.environ.get("FREELLMAPI_MODEL") or "auto").strip()


def http_get(url: str, timeout: int = 20) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; microflow-trends/1.0)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(2_000_000)


def gateway_chat(system: str, user: str, max_tokens: int = 2500, timeout: int = 90) -> str:
    body = json.dumps({"model": gw_model(), "temperature": 0.4, "max_tokens": max_tokens,
                       "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}).encode()
    req = urllib.request.Request(gw_base() + "/chat/completions", data=body, method="POST",
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + gw_key()})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        d = json.loads(r.read())
    c = d["choices"][0]["message"].get("content")
    if isinstance(c, list):
        c = "".join(str(p.get("text", "")) for p in c if isinstance(p, dict))
    return re.sub(r"<think>.*?</think>", "", str(c or ""), flags=re.S).strip()


def parse_json(text: str):
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    m = re.search(r"\{.*\}", t, re.S)
    body = m.group(0) if m else t
    try:
        return json.loads(body, strict=False)
    except json.JSONDecodeError:
        return json.loads(re.sub(r",(\s*[}\]])", r"\1", body), strict=False)


# ---------------------------------------------------------------- 1. browser-use agent
def research_task(category: str, hint: str) -> str:
    focus = f"Focus on: {hint}." if hint else f"Focus on {category if category != 'auto' else 'science, technology, space or unexplained mysteries'}."
    return f"""You are a trend researcher for a viral educational short-video channel. Today is {dt.date.today().isoformat()}.
Find ONE topic that people are curious about RIGHT NOW and that can be explained truthfully in 40 seconds. {focus}
Start from these pages (open at most 5 pages in total, do not log in, skip anything with a paywall or captcha):
{chr(10).join('- ' + u for u in START_PAGES)}
You may open one search page such as https://duckduckgo.com/html/?q=<words> to verify a claim.
Pick the topic with the biggest curiosity gap: a surprising question, a mystery, a record, a new discovery.
When you are done, answer with plain text in exactly this layout and nothing else:
TOPIC: <one clear English title>
CATEGORY: <science|technology|space|mystery|nature|history|health>
WHY TRENDING: <one sentence>
FACT: <one specific verifiable fact> | SOURCE: <page url>
(5 to 8 FACT lines. Never invent numbers; only facts you actually read on a page.)"""


async def browse(task: str, max_steps: int, timeout: int) -> tuple[str, list[str]]:
    from browser_use import Agent, Browser, BrowserConfig          # noqa: PLC0415 - optional heavy dependency
    from langchain_openai import ChatOpenAI                        # noqa: PLC0415

    llm = ChatOpenAI(model=gw_model(), base_url=gw_base(), api_key=gw_key(), temperature=0.2, timeout=120, max_retries=2)
    cfg = {"headless": True, "extra_browser_args": ["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"]}
    if os.environ.get("BROWSER_BINARY_PATH"):
        cfg["browser_binary_path"] = os.environ["BROWSER_BINARY_PATH"]
    browser = Browser(config=BrowserConfig(**cfg))
    try:
        # tool_calling_method="raw": free gateway models do not all support function calling, plain JSON actions work everywhere
        agent = Agent(task=task, llm=llm, browser=browser, use_vision=False, tool_calling_method="raw",
                      max_actions_per_step=3, max_failures=4, generate_gif=False)
        history = await asyncio.wait_for(agent.run(max_steps=max_steps), timeout=timeout)
        text = history.final_result() or ""
        urls = [u for u in (history.urls() or []) if u and u.startswith("http")]
        return str(text), urls
    finally:
        try:
            await browser.close()
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------- 2. HTTP feeds fallback
def _rss(url: str, limit: int = 8) -> list[tuple[str, str]]:
    root = ET.fromstring(http_get(url))
    out = []
    for it in root.iter("item"):
        title, link = (it.findtext("title") or "").strip(), (it.findtext("link") or "").strip()
        if title and link:
            out.append((title, link))
        if len(out) >= limit:
            break
    return out


def collect_feeds() -> tuple[str, list[str]]:
    lines, urls = [], []

    def add(src: str, items):
        for title, link in items:
            lines.append(f"[{src}] {title} | {link}")
            urls.append(link)
    try:
        ids = json.loads(http_get("https://hacker-news.firebaseio.com/v0/topstories.json"))[:12]
        got = []
        for i in ids:
            d = json.loads(http_get(f"https://hacker-news.firebaseio.com/v0/item/{i}.json", 10))
            if d.get("title"):
                got.append((d["title"], d.get("url") or f"https://news.ycombinator.com/item?id={i}"))
        add("HackerNews", got)
    except Exception as e:  # noqa: BLE001
        log(f"HackerNews feed failed ({type(e).__name__})")
    for name, url in (("ScienceDaily", "https://www.sciencedaily.com/rss/top/science.xml"), ("Phys.org", "https://phys.org/rss-feed/"),
                      ("NASA", "https://www.nasa.gov/feed/"), ("LiveScience", "https://www.livescience.com/feeds/all")):
        try:
            add(name, _rss(url))
        except Exception as e:  # noqa: BLE001
            log(f"{name} feed failed ({type(e).__name__})")
    try:
        d = dt.date.today() - dt.timedelta(days=2)
        top = json.loads(http_get(f"https://wikimedia.org/api/rest_v1/metrics/pageviews/top/en.wikipedia/all-access/{d:%Y/%m/%d}"))["items"][0]["articles"]
        skip = ("Main_Page", "Special:", "Wikipedia:", "Portal:", "-", "Category:", "File:")
        add("WikipediaMostRead", [(a["article"].replace("_", " "), f"https://en.wikipedia.org/wiki/{a['article']}")
                                  for a in top if not a["article"].startswith(skip)][:10])
    except Exception as e:  # noqa: BLE001
        log(f"Wikipedia most-read failed ({type(e).__name__})")
    return "\n".join(lines), urls


# ---------------------------------------------------------------- 3. structuring
SYSTEM = "You are a fact-checking research editor for a short educational video channel. Answer with one JSON object only."


def structure_prompt(raw: str, category: str, hint: str, language: str) -> str:
    focus = f" The editor wants this subject: {hint}." if hint else (f" Prefer the category {category}." if category != "auto" else "")
    return f"""Raw research material (page notes, headlines, urls):
---
{raw[:9000]}
---
Choose ONE topic from this material that has the biggest curiosity gap and can be explained truthfully in about 40 seconds.{focus}
Facts must come from the material above or be undisputed textbook knowledge; never invent numbers, dates or quotes. Put the page url of each fact in "source" (empty string for textbook knowledge).
Return JSON:
{{"topic": "clear English title, max 90 chars", "category": "{'|'.join(CATEGORIES)}", "angle": "one surprising true angle, one sentence",
 "hook": "a first spoken sentence of at most 10 words that opens a question", "why_trending": "one sentence",
 "facts": [{{"claim": "short English claim", "confidence": "high|medium|low", "why_sure": "how a reader can verify it", "source": "url or empty"}}],
 "avoid": ["common myths or wrong claims about this topic"], "keywords": ["3-6 words"]}}
5-8 facts. The video will be narrated in {language}, but write this JSON in English."""


def validate(o) -> dict:
    if not isinstance(o, dict):
        raise ValueError("not an object")
    topic = str(o.get("topic", "")).strip()
    if len(topic) < 8:
        raise ValueError("topic missing")
    facts = []
    for f in o.get("facts") or []:
        if isinstance(f, dict) and str(f.get("claim", "")).strip():
            src = str(f.get("source", "")).strip()
            conf = str(f.get("confidence", "medium")).lower()
            conf = conf if conf in ("high", "medium", "low") else "medium"
            if conf == "high" and not src.startswith("http"):
                conf = "medium"                           # only a fact with a page behind it may be "high"
            facts.append({"claim": str(f["claim"]).strip()[:300], "confidence": conf, "why_sure": str(f.get("why_sure", ""))[:200], "source": src[:300]})
    if len(facts) < 3:
        raise ValueError("need at least 3 facts")
    cat = str(o.get("category", "science")).lower()
    return {"topic": topic[:120], "category": cat if cat in CATEGORIES else "science", "angle": str(o.get("angle", ""))[:300], "hook": str(o.get("hook", ""))[:140],
            "why_trending": str(o.get("why_trending", ""))[:300], "facts": facts[:8], "avoid": [str(x)[:160] for x in (o.get("avoid") or [])][:5],
            "keywords": [str(x)[:30] for x in (o.get("keywords") or [])][:6]}


def structure(raw: str, urls: list[str], category: str, hint: str, language: str, tries: int = 4) -> dict:
    last = ""
    for k in range(tries):
        try:
            prompt = structure_prompt(raw, category, hint, language) + (f"\nYour previous answer was rejected: {last}. Fix it." if last else "")
            out = validate(parse_json(gateway_chat(SYSTEM, prompt)))
            out["sources"] = list(dict.fromkeys([f["source"] for f in out["facts"] if f["source"].startswith("http")] + urls[:5]))[:8]
            return out
        except (ValueError, KeyError, json.JSONDecodeError, urllib.error.URLError, TimeoutError, OSError) as e:
            last = f"{type(e).__name__}: {str(e)[:120]}"
            log(f"structuring attempt {k + 1}/{tries} failed ({last})")
    raise RuntimeError("could not structure the research: " + last)


# ---------------------------------------------------------------- 4. curated fallback
CURATED = [
    {"topic": "Why we only ever see one side of the Moon", "category": "space", "angle": "The far side is not dark; we just never face it.",
     "hook": "Why is half the Moon always hidden?", "why_trending": "Evergreen space curiosity.",
     "facts": [("The Moon is tidally locked: it turns once on its axis in the same time it orbits Earth, about 27 days.", "Standard astronomy"),
               ("The far side gets as much sunlight as the near side; it is not permanently dark.", "Lunar phases"),
               ("The first pictures of the far side came from the Soviet probe Luna 3 in 1959.", "Space history"),
               ("China's Chang'e 4 made the first soft landing on the far side in 2019.", "Space history")],
     "avoid": ["The far side is permanently dark"], "keywords": ["moon", "tidal locking", "far side"]},
    {"topic": "If the universe is full of stars, why is the night sky dark?", "category": "space", "angle": "Olbers' paradox: darkness is evidence the universe had a beginning.",
     "hook": "Why isn't the night sky blazing white?", "why_trending": "Evergreen cosmology puzzle.",
     "facts": [("Heinrich Olbers popularised this puzzle in 1823, so it is called Olbers' paradox.", "History of astronomy"),
               ("The observable universe is about 13.8 billion years old, so light from farther away has not reached us yet.", "Cosmology"),
               ("The expansion of space stretches distant light to longer, redder wavelengths.", "Cosmological redshift"),
               ("A finite age is the main reason the night sky is dark.", "Standard cosmology")],
     "avoid": ["Space is dark because there is nothing out there"], "keywords": ["night sky", "olbers", "universe"]},
    {"topic": "The tiny animal that survived the vacuum of space", "category": "nature", "angle": "Tardigrades can switch their metabolism almost off.",
     "hook": "What animal survived open space?", "why_trending": "Evergreen nature curiosity.",
     "facts": [("In 2007 tardigrades were exposed to open space on the FOTON-M3 mission and some survived.", "ESA experiment"),
               ("Tardigrades are about half a millimetre long at most.", "Biology"),
               ("They survive extremes by entering a dried-out dormant state called cryptobiosis.", "Biology"),
               ("Surviving is not the same as thriving: they cannot live and reproduce in space.", "Biology")],
     "avoid": ["Tardigrades are indestructible"], "keywords": ["tardigrade", "water bear", "cryptobiosis"]},
    {"topic": "Venus: the planet where a day is longer than a year", "category": "space", "angle": "It spins backwards, slowly, under a runaway greenhouse.",
     "hook": "Which planet's day outlasts its year?", "why_trending": "Evergreen planetary science.",
     "facts": [("Venus turns once in about 243 Earth days but circles the Sun in about 225.", "Planetary science"),
               ("Venus rotates in the opposite direction to most planets.", "Planetary science"),
               ("Its surface is around 465 degrees Celsius, hotter than Mercury's average.", "NASA planetary data"),
               ("Its thick carbon dioxide atmosphere traps heat in a runaway greenhouse effect.", "Planetary science")],
     "avoid": ["Venus is hottest because it is closest to the Sun"], "keywords": ["venus", "rotation", "greenhouse"]},
]


def curated(category: str, hint: str) -> dict:
    pool = [c for c in CURATED if category in ("auto", c["category"])] or CURATED
    c = pool[dt.date.today().toordinal() % len(pool)]
    return {**{k: v for k, v in c.items() if k != "facts"}, "facts": [{"claim": t, "confidence": "high", "why_sure": s, "source": ""} for t, s in c["facts"]], "sources": []}


# ---------------------------------------------------------------- main
def run(args) -> dict:
    method, result, urls = "", None, []
    raw = Path(args.raw_file).read_text(encoding="utf-8") if args.raw_file else ""
    if raw:
        method = "raw-file"
    if not raw and not args.no_browser:
        try:
            log(f"browser-use agent starts (headless Chromium, gateway {gw_base()}, max {args.max_steps} steps)")
            raw, urls = asyncio.run(browse(research_task(args.category, args.hint), args.max_steps, args.timeout))
            method = "browser-use"
            if len(raw.strip()) < 80:
                raise RuntimeError("the browser agent returned no usable findings")
        except Exception as e:  # noqa: BLE001 - ImportError, missing Chromium, agent loop, timeout ...
            log(f"browser-use unavailable or failed ({type(e).__name__}: {str(e)[:140]}); reading feeds over HTTP instead")
            raw, urls = "", []
    if not raw:
        raw, urls = collect_feeds()
        method = "http-feeds"
        if len(raw) < 80:
            raw = ""
    if raw:
        try:
            result = structure(raw, urls, args.category, args.hint, args.language)
        except Exception as e:  # noqa: BLE001
            log(f"{e}; using a curated topic")
    if result is None:
        method, result = "curated", curated(args.category, args.hint)
    return {**result, "language": args.language, "method": method, "researched_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=os.environ.get("RESEARCH_OUT", "researched_topic.json"))
    ap.add_argument("--language", default=os.environ.get("ENGINE_LANGUAGE", "bn"))
    ap.add_argument("--category", default=os.environ.get("ENGINE_CATEGORY") or "auto")
    ap.add_argument("--hint", default=os.environ.get("RESEARCH_HINT", ""), help="optional subject to steer the research")
    ap.add_argument("--max-steps", type=int, default=int(os.environ.get("RESEARCH_MAX_STEPS", "18")))
    ap.add_argument("--timeout", type=int, default=int(os.environ.get("RESEARCH_TIMEOUT", "600")), help="seconds for the browser agent")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--raw-file", default="")
    args = ap.parse_args(argv)
    args.category = args.category.strip().lower() or "auto"
    out = run(args)
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"{out['method']}: '{out['topic']}' ({len(out['facts'])} facts) -> {args.out}")
    print(out["topic"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
