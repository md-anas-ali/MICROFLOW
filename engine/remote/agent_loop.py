#!/usr/bin/env python3
"""Provider-agnostic agent loop (stdlib only) -- the fallback when Antigravity/Gemini cannot finish the render.

`agy` only speaks Gemini. This module drives ANY OpenAI-compatible chat API with three tools (bash, write_file,
read_file) inside the studio folder, so the same video prompt can be finished by Groq, Cerebras, Mistral, OpenRouter,
Cloudflare, DeepSeek, OpenAI, Anthropic (OpenAI-compat endpoint), ... whichever keys you have.

Token-saving rules (the whole point of this file):
  * cheapest / smallest model of each provider first, one short answer per step (max_tokens capped)
  * tool output is truncated (head + tail), old tool output is dropped from the history
  * a dead key (401/402/403) is skipped for the whole run, a limited model (429/404) is skipped for that key only
  * paid providers (openai / anthropic / deepseek) are last in the default order and only run when you set their key

Env:
  ENGINE_PROVIDERS        comma list to choose the ORDER, e.g. "groq,cerebras,openrouter" (default: all that have a key)
  (default)               model names are AUTO: read live from each provider's /models list, best fit first
  ENGINE_AUTO_MAX         how many auto-picked models to try per provider (default 3)
  ENGINE_MODEL_AUTO=0     turn auto off and use only the built-in names
  ENGINE_<NAME>_MODELS    force models for one provider, e.g. ENGINE_GROQ_MODELS=llama-3.3-70b-versatile
  ENGINE_<NAME>_BASE_URL  override the API base url of one provider
  ENGINE_AGENT_STEPS      max tool steps per attempt (default 90)
  ENGINE_AGENT_MAX_TOKENS max tokens of ONE answer (default 4096)
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

# name, key env var, base url, default models (cheapest first). None = discover (OpenRouter free list).
# "optin" providers have no documented no-card free tier: they run only when you NAME their models yourself.
PROVIDERS = {
    "groq": ("GROQ_API_KEY", "https://api.groq.com/openai/v1",
             ["llama-3.3-70b-versatile", "qwen/qwen3-32b", "openai/gpt-oss-120b"], False),
    "cerebras": ("CEREBRAS_API_KEY", "https://api.cerebras.ai/v1",
                 ["llama-3.3-70b", "qwen-3-32b", "gpt-oss-120b"], False),
    "mistral": ("MISTRAL_API_KEY", "https://api.mistral.ai/v1",
                ["mistral-small-latest", "open-mistral-nemo"], False),
    "openrouter": ("OPENROUTER_API_KEY", "https://openrouter.ai/api/v1", None, False),
    "cloudflare": ("CLOUDFLARE_API_TOKEN", "", ["@cf/qwen/qwen3-30b-a3b-fp8",
                                               "@cf/meta/llama-3.3-70b-instruct-fp8-fast"], False),
    "deepseek": ("DEEPSEEK_API_KEY", "https://api.deepseek.com/v1", ["deepseek-chat"], False),
    "openai": ("OPENAI_API_KEY", "https://api.openai.com/v1", ["gpt-4.1-mini"], False),
    "anthropic": ("ANTHROPIC_API_KEY", "https://api.anthropic.com/v1", ["claude-haiku-5-5"], False),
    "gemini": ("GEMINI_API_KEY", "https://generativelanguage.googleapis.com/v1beta/openai",
               ["gemini-2.5-flash-lite", "gemini-2.5-flash"], False),
    "sambanova": ("SAMBANOVA_API_KEY", "https://api.sambanova.ai/v1", [], True),
    "together": ("TOGETHER_API_KEY", "https://api.together.ai/v1", [], True),
    "deepinfra": ("DEEPINFRA_API_KEY", "https://api.deepinfra.com/v1/openai", [], True),
    "huggingface": ("HF_TOKEN", "https://router.huggingface.co/v1", [], True),
}
# default order: free tiers first, paid last. "gemini" is only used when you list it in ENGINE_PROVIDERS
# (the Gemini keys were already tried through agy).
DEFAULT_ORDER = ["groq", "cerebras", "mistral", "openrouter", "cloudflare", "deepseek", "openai", "anthropic"]

TOOLS = [
    {"type": "function", "function": {
        "name": "bash", "description": "Run a shell command in the project folder. Returns stdout+stderr (truncated).",
        "parameters": {"type": "object", "properties": {
            "command": {"type": "string"},
            "timeout": {"type": "integer", "description": "seconds, default 300, max 1500"}},
            "required": ["command"]}}},
    {"type": "function", "function": {
        "name": "write_file", "description": "Create or overwrite a text file (path relative to the project folder).",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                       "required": ["path", "content"]}}},
    {"type": "function", "function": {
        "name": "read_file", "description": "Read a text file (first 6000 chars).",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}},
]

SYSTEM = ("You are an autonomous video-production agent. Work ONLY through the tools. Be terse: no explanations, "
          "no repeated file listings, no long comments in code. Never print big files back. "
          "Finish the task, then reply with the single word FINISHED.")


class ApiError(Exception):
    def __init__(self, code, body):
        super().__init__(f"HTTP {code}: {body[:300]}")
        self.code, self.body = code, body


def log(msg):
    print(msg, flush=True)


def split_keys(raw):
    return list(dict.fromkeys(k.strip().strip("\"'") for k in re.split(r"[\s,;|]+", raw or "") if len(k.strip()) >= 8))


def chat(base, key, model, messages, max_tokens, timeout=180):
    body = {"model": model, "messages": messages, "tools": TOOLS, "tool_choice": "auto", "max_tokens": max_tokens}
    for attempt in range(2):
        req = urllib.request.Request(
            base.rstrip("/") + "/chat/completions", data=json.dumps(body).encode(), method="POST",
            headers={"Authorization": "Bearer " + key, "Content-Type": "application/json",
                     "User-Agent": "microflow-engine"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", "replace")
            # newer OpenAI models want max_completion_tokens instead of max_tokens
            if e.code == 400 and "max_completion_tokens" in text and "max_tokens" in body:
                body["max_completion_tokens"] = body.pop("max_tokens")
                continue
            err = ApiError(e.code, text)
            err.retry_after = float(e.headers.get("Retry-After") or 0) if e.headers else 0
            raise err
    raise ApiError(400, "request rejected")


def clip(text, n=2500):
    text = text or ""
    return text if len(text) <= n else text[: n // 2] + f"\n...[{len(text) - n} chars cut]...\n" + text[-n // 2:]


def run_tool(name, args, studio, env):
    try:
        if name == "bash":
            t = max(5, min(int(args.get("timeout") or 300), 1500))
            r = subprocess.run(["bash", "-c", args.get("command", "")], cwd=studio, env=env, capture_output=True,
                               text=True, timeout=t, stdin=subprocess.DEVNULL)
            return clip((r.stdout or "") + (r.stderr or "")) + (f"\n[exit {r.returncode}]" if r.returncode else "")
        path = (studio / str(args.get("path", ""))).resolve()
        if studio not in path.parents and path != studio:
            return "error: path is outside the project folder"
        if name == "write_file":
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(args.get("content", ""), encoding="utf-8")
            return f"ok, {len(args.get('content', ''))} chars written"
        if name == "read_file":
            return path.read_text(encoding="utf-8", errors="replace")[:6000]
        return "error: unknown tool " + str(name)
    except subprocess.TimeoutExpired:
        return "error: command timed out"
    except Exception as e:  # noqa: BLE001
        return f"error: {type(e).__name__}: {e}"


def trim(messages, keep=8):
    """Drop bulky old tool output: the model has already acted on it."""
    for m in messages[2:-keep]:
        if m.get("role") == "tool" and len(m.get("content", "")) > 200:
            m["content"] = "[old output omitted]"


def agent(base, key, model, prompt, studio, env, done, deadline, steps, max_tokens):
    """One model, one key. Returns 'done', 'key' (dead key), 'model' (rate-limited on this key),
    'badmodel' (model gone / no tool support) or 'fail'."""
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]
    transient = 0
    for step in range(steps):
        if time.time() > deadline:
            return "fail"
        try:
            data = chat(base, key, model, messages, max_tokens)
        except ApiError as e:
            if e.code in (401, 402, 403):
                log(f"  {model}: key rejected ({e.code})")
                return "key"
            if e.code == 429:
                wait = getattr(e, "retry_after", 0)
                if 0 < wait <= 30 and transient < 2:
                    transient += 1
                    time.sleep(wait + 1)
                    continue
                log(f"  {model}: rate limited")
                return "model"
            if e.code in (400, 404, 413, 422):
                log(f"  {model}: unusable ({e.code}) {e.body[:160]}")
                return "badmodel"
            transient += 1
            if transient > 2:
                return "fail"
            time.sleep(5 * transient)
            continue
        except Exception as e:  # noqa: BLE001  (timeout / network)
            transient += 1
            log(f"  {model}: {type(e).__name__}")
            if transient > 2:
                return "fail"
            continue
        try:
            msg = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError):
            return "model"
        calls = msg.get("tool_calls") or []
        messages.append({"role": "assistant", "content": msg.get("content") or "",
                         **({"tool_calls": calls} if calls else {})})
        if not calls:
            return "done" if done.exists() else "fail"
        for c in calls:
            fn = c.get("function", {})
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except ValueError:
                args = {}
                out = "error: arguments were not valid JSON"
            else:
                out = run_tool(fn.get("name"), args, studio, env)
            messages.append({"role": "tool", "tool_call_id": c.get("id"), "content": out})
        trim(messages)
        if done.exists():
            return "done"
    return "fail"


def discover_openrouter(key):
    """Only models whose live price is $0 for prompt AND completion and that support tools."""
    req = urllib.request.Request("https://openrouter.ai/api/v1/models", headers={"Authorization": "Bearer " + key})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            items = json.loads(r.read()).get("data", [])
    except Exception:  # noqa: BLE001
        return []
    ok = []
    for m in items:
        p = m.get("pricing") or {}
        try:
            free = float(p.get("prompt", 1)) == 0 and float(p.get("completion", 1)) == 0
        except (TypeError, ValueError):
            free = False
        mid = m.get("id", "")
        if free and mid.endswith(":free") and "tools" in (m.get("supported_parameters") or []) \
                and not re.search(r"embed|image|audio|guard", mid, re.I):
            ok.append((m.get("context_length") or 0, mid))
    return [mid for _, mid in sorted(ok, reverse=True)][:4]


NOT_CHAT = re.compile(r"(embed|guard|moderat|whisper|tts|rerank|image|audio|vision-only|ocr|safety|dall|transcrib|"
                      r"realtime|speech|search|computer-use|codex|diffusion|flux|sdxl)", re.I)
# paid providers: never auto-pick the expensive tiers
PRICEY = re.compile(r"(^|[/\-_.:])(pro|opus|sonnet|ultra|max|premium|reasoner|o1|o3|o4|gpt-5(?!-?(nano|mini)))([/\-_.:]|$)", re.I)
CHEAP = re.compile(r"(nano|mini|lite|small|haiku|flash|instant|8b|chat)", re.I)
PAID = {"openai", "anthropic", "deepseek"}


def discover_models(name, base, key, preferred):
    """AUTO model names: ask the provider which models this key can use, then rank.

    Order: (1) the known-good names in `preferred` that the provider really lists, (2) the other chat models,
    cheapest/smallest first for paid providers, newest-looking first for free ones. Returns [] if the list is unavailable.
    """
    req = urllib.request.Request(base.rstrip("/") + "/models", headers={"Authorization": "Bearer " + key,
                                                                         "User-Agent": "microflow-engine"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = json.loads(r.read())
    except Exception as e:  # noqa: BLE001
        log(f"{name}: model list unavailable ({type(e).__name__}), using built-in names")
        return []
    items = raw.get("data") if isinstance(raw, dict) else raw
    items = items or (raw.get("models") if isinstance(raw, dict) else []) or []
    ids = []
    for m in items:
        mid = (m.get("id") or m.get("name") or "") if isinstance(m, dict) else str(m)
        mid = mid[len("models/"):] if mid.startswith("models/") else mid
        if mid and not NOT_CHAT.search(mid) and not (name in PAID and PRICEY.search(mid)):
            ids.append(mid)
    ids = list(dict.fromkeys(ids))
    first = [m for m in (preferred or []) if m in ids]
    rest = [m for m in ids if m not in first]
    if name in PAID:
        rest.sort(key=lambda m: (0 if CHEAP.search(m) else 1, m))
    else:
        rest.sort(reverse=True)  # newer-looking ids (higher version numbers) first
    return first + rest


def plan(secrets):
    """[(provider, base, [keys], [models])] in the order they will be tried."""
    order = [p.strip().lower() for p in os.environ.get("ENGINE_PROVIDERS", "").split(",") if p.strip()] or DEFAULT_ORDER
    out = []
    for name in order:
        if name not in PROVIDERS:
            log(f"unknown provider '{name}' ignored")
            continue
        keyenv, base, models, optin = PROVIDERS[name]
        keys = split_keys(secrets.get(keyenv, ""))
        if not keys:
            continue
        base = os.environ.get(f"ENGINE_{name.upper()}_BASE_URL", base)
        if name == "cloudflare" and not base:
            acct = secrets.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
            if not acct:
                log("cloudflare skipped: CLOUDFLARE_ACCOUNT_ID is empty")
                continue
            base = f"https://api.cloudflare.com/client/v4/accounts/{acct}/ai/v1"
        named = [m.strip() for m in os.environ.get(f"ENGINE_{name.upper()}_MODELS", "").split(",") if m.strip()]
        if named:
            models = named
        elif name == "openrouter":
            models = discover_openrouter(keys[0])
        elif optin:
            log(f"{name} skipped: set ENGINE_{name.upper()}_MODELS to the model(s) you want (no proven free default)")
            continue
        elif os.environ.get("ENGINE_MODEL_AUTO", "1").strip().lower() not in ("0", "false", "no"):
            auto = discover_models(name, base, keys[0], models)
            if auto:
                models = auto[:max(1, int(os.environ.get("ENGINE_AUTO_MAX", "3")))]
        if models:
            out.append((name, base, keys, list(models)))
    return out


def run_providers(prompt, env, studio, done, check, deadline, secrets):
    """Try every provider/key/model until check() passes. Returns None on success, else the last problem."""
    steps = int(os.environ.get("ENGINE_AGENT_STEPS", "90"))
    max_tokens = int(os.environ.get("ENGINE_AGENT_MAX_TOKENS", "4096"))
    problem = "no other provider has a key (set GROQ_API_KEY, CEREBRAS_API_KEY, OPENROUTER_API_KEY, ... )"
    candidates = plan(secrets)
    log("fallback providers: " + (", ".join(f"{n}({len(k)} key, {len(m)} model)" for n, _, k, m in candidates) or "none"))
    for name, base, keys, models in candidates:
        dead = set()
        for model in models:
            for idx, key in enumerate(keys):
                if idx in dead:
                    continue
                if time.time() > deadline - 300:
                    return "time budget used up"
                done.unlink(missing_ok=True)
                log(f"attempt: {name} key {idx + 1}/{len(keys)} model {model}")
                note = f"\n\nA previous attempt stopped: {problem}. Reuse existing files and finish." \
                    if not problem.startswith("no other") else ""
                result = agent(base, key, model, prompt + note, studio, env, done, deadline, steps, max_tokens)
                problem = check() if result == "done" else f"{name}/{model} gave up ({result})"
                if not problem:
                    log(f"finished with {name} / {model}")
                    return None
                log(f"  {name}/{model}: {problem}")
                if result == "key":
                    dead.add(idx)
                    continue
                if result == "badmodel":
                    break  # the model itself is gone / has no tool support: no other key will help
    return problem
