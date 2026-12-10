"""Free Model Finder + Provider Finder + Controller (one reusable instance for every AI step).

Order of attempts for every task:
  1. RUNNER model  - an open GGUF model served by llama.cpp on this very GitHub runner (only for tasks marked
                     runner_ok, and only when STUDIO_RUNNER_MODEL=1). Output must pass the task's validator.
  2. PROVIDERS     - free-tier API providers, keys read from the environment (the MacroFlow Service/Global
                     Environment values arrive here through the encrypted bundle). Order: google, groq, openrouter,
                     mistral, cloudflare, cerebras, sambanova, together, huggingface, deepinfra.
A model/provider that fails (HTTP error, timeout, empty, invalid output, rate limit) is put on cooldown and the next
one is tried automatically. Everything is bounded by max_attempts per call and STUDIO_MAX_AI_CALLS per run.

ZERO-BILLING LOCK: a model is used only when freeness is PROVED by one of
  live-price    the provider's own live catalogue prices every field at 0 (OpenRouter, Together, SambaNova)
  documented    the provider has a documented no-card free tier AND the model is currently listed for this key
                (Google, Groq, Mistral, Cerebras, Cloudflare)
Providers with neither signal (HuggingFace, DeepInfra) are BLOCKED unless you name models yourself with
STUDIO_HUGGINGFACE_MODELS / STUDIO_DEEPINFRA_MODELS. Auto/default/best/latest/pro/premium/paid ids are always refused.
"""
from __future__ import annotations

import base64
import json
import re
import time
import urllib.error
from typing import Callable

from .common import (PipelineError, add_secret, env, env_int, has_usable_key, http_json, log, parse_json_loose, redact,
                     split_keys, with_keys)

PROVIDER_ORDER = ["google", "groq", "openrouter", "mistral", "cloudflare", "cerebras", "sambanova", "together",
                  "huggingface", "deepinfra"]
KEY_ENV = {"google": "GEMINI_API_KEY", "groq": "GROQ_API_KEY", "openrouter": "OPENROUTER_API_KEY",
           "mistral": "MISTRAL_API_KEY", "cloudflare": "CLOUDFLARE_API_TOKEN", "cerebras": "CEREBRAS_API_KEY",
           "sambanova": "SAMBANOVA_API_KEY", "together": "TOGETHER_API_KEY", "huggingface": "HF_TOKEN",
           "deepinfra": "DEEPINFRA_API_KEY"}
BASE = {"groq": "https://api.groq.com/openai/v1", "openrouter": "https://openrouter.ai/api/v1",
        "mistral": "https://api.mistral.ai/v1", "cerebras": "https://api.cerebras.ai/v1",
        "sambanova": "https://api.sambanova.ai/v1", "together": "https://api.together.ai/v1",
        "huggingface": "https://router.huggingface.co/v1", "deepinfra": "https://api.deepinfra.com/v1/openai"}
# documented free-tier model families (preference order). Intersected with what the provider lists live.
DOCUMENTED = {
    "google": ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.0-flash", "gemini-2.0-flash-lite"],
    "groq": ["llama-3.3-70b-versatile", "openai/gpt-oss-120b", "qwen/qwen3-32b", "openai/gpt-oss-20b",
             "llama-3.1-8b-instant"],
    "mistral": [r"^open-mistral-nemo$", r"^mistral-small-\d{4}$", r"^ministral-8b-\d{4}$"],
    "cerebras": ["llama-3.3-70b", "gpt-oss-120b", "qwen-3-32b", "llama3.1-8b"],
    "cloudflare": ["@cf/meta/llama-3.3-70b-instruct-fp8-fast", "@cf/meta/llama-3.1-8b-instruct"],
}
FORBIDDEN = re.compile(r"(^|[/\-_.:\s])(auto|default|best|latest|pro|premium|paid)([/\-_.:\s]|$)", re.I)
ROUTER_DENY = {"openrouter/free", "openrouter/auto", "openrouter/auto-beta"}
HARNESS_ONLY = re.compile(r"^thinkingmachines/", re.I)
LIVE_PRICE_PROVIDERS = {"openrouter", "together", "sambanova"}


class Cand:
    def __init__(self, provider, model, evidence, vision=False, runner=False, url=None, qwen=True, timeout=0, max_tokens=0):
        self.provider, self.model, self.evidence = provider, model, evidence
        self.vision, self.runner, self.url = vision, runner, url
        self.qwen, self.timeout, self.max_tokens = qwen, timeout, max_tokens

    @property
    def key(self):
        return f"{self.provider}|{self.model}"


class Finder:
    def __init__(self, runner_url: str | None = None, runner_label: str = "runner"):
        self.cooldown: dict[str, float] = {}      # "provider|model" -> until
        self.blocked_provider: dict[str, str] = {}  # provider -> reason (whole run)
        self.blocked_model: set[str] = set()
        self.cache: dict[str, list[Cand]] = {}
        self.calls = 0
        self.max_calls = env_int("STUDIO_MAX_AI_CALLS", 300)
        self.usage: dict[str, int] = {}
        self.runner_url = runner_url
        self.runner_label = runner_label
        self.runner_qwen = True                   # Qwen3 needs /no_think; Gemma must not get it
        self.runner_timeout = 0                   # seconds per completion on the runner (0 = STUDIO_RUNNER_TIMEOUT)
        self.runner_deadline = 0.0                # epoch seconds; after it the local model is skipped for this stage
        self.runner_tokens = 0                    # per-answer token cap for the runner (0 = STUDIO_RUNNER_MAX_TOKENS)
        self.runner_fails = 0                     # runner answers that failed (timeout / bad SVG / bad JSON)
        self.runner_max_fails = env_int("STUDIO_RUNNER_MAX_FAILS", 4)
        allowed = [x.strip() for x in env("STUDIO_BACKUP_PROVIDERS").split(",") if x.strip()]
        self.providers = [p for p in PROVIDER_ORDER if not allowed or p in allowed]
        self.history: list[dict] = []
        for p, k in KEY_ENV.items():
            add_secret(env(k))

    # ------------------------------------------------------- local model slot
    def set_runner(self, url: str, label: str, *, qwen: bool, timeout: int = 0, max_tokens: int = 0, stage_minutes: int = 0):
        """Point the local-model slot at the model that is loaded right now (the previous one is already unloaded)."""
        self.runner_url, self.runner_label, self.runner_qwen = url, label, qwen
        self.runner_timeout, self.runner_tokens = timeout, max_tokens
        self.runner_deadline = time.time() + stage_minutes * 60 if stage_minutes else 0.0
        self.runner_fails = 0

    def clear_runner(self):
        self.runner_url, self.runner_deadline = None, 0.0

    # ---------------------------------------------------------------- guard
    @staticmethod
    def free_guard(provider: str, model: str) -> str | None:
        if not model or model in ROUTER_DENY or HARNESS_ONLY.match(model):
            return "router/harness model"
        if FORBIDDEN.search(model):
            return "auto/default/best/latest/pro/premium/paid id"
        if provider == "openrouter" and not model.endswith(":free"):
            return "openrouter model without :free"
        return None

    # ------------------------------------------------------------ discovery
    @staticmethod
    def _headers(key):
        return {"Authorization": "Bearer " + key} if key else {}

    def discover(self, p: str) -> list[Cand]:
        if p in self.cache:
            return self.cache[p]
        out: list[Cand] = []
        try:
            out = self._discover(p)
        except Exception as e:  # noqa: BLE001 - discovery failure only skips this provider for now
            log("finder", f"{p}: discovery failed ({type(e).__name__}: {str(e)[:100]}); provider skipped this run")
        out = [c for c in out if not self.free_guard(c.provider, c.model)]
        self.cache[p] = out
        log("finder", f"{p}: {len(out)} verified-free model(s)" + (f" -> {out[0].model}" if out else ""))
        return out

    def _pick_documented(self, p, live_ids, vision_ids=()):
        want = [w for w in (env(f"STUDIO_{p.upper()}_MODELS").split(",") if env(f"STUDIO_{p.upper()}_MODELS") else DOCUMENTED.get(p, [])) if w]
        picked, seen = [], set()
        for w in want:
            for mid in live_ids:
                if mid in seen:
                    continue
                if (w == mid) or (w.startswith("^") and re.search(w, mid)):
                    picked.append(Cand(p, mid, "documented-free-tier+listed", vision=mid in vision_ids))
                    seen.add(mid)
        return picked

    def _discover(self, p):
        if not split_keys(env(KEY_ENV[p])):
            return []
        override = [m.strip() for m in env(f"STUDIO_{p.upper()}_MODELS").split(",") if m.strip()]
        if p == "google":
            d = with_keys(KEY_ENV[p], lambda k: http_json("https://generativelanguage.googleapis.com/v1beta/models?pageSize=200&key=" + k, timeout=20))
            ids = [m["name"].split("/", 1)[1] for m in d.get("models", [])
                   if "generateContent" in (m.get("supportedGenerationMethods") or [])]
            return self._pick_documented(p, ids, vision_ids=set(ids))   # every Gemini text model accepts images
        if p == "cloudflare":
            if not env("CLOUDFLARE_ACCOUNT_ID"):
                return []
            ids = override or DOCUMENTED["cloudflare"]
            url = f"https://api.cloudflare.com/client/v4/accounts/{env('CLOUDFLARE_ACCOUNT_ID')}/ai/v1"
            return [Cand(p, m, "documented-free-allocation(no-overage)", url=url) for m in ids]
        if p in ("huggingface", "deepinfra"):
            return [Cand(p, m, "user-named") for m in override]
        d = with_keys(KEY_ENV[p], lambda k: http_json((env(f"STUDIO_BASE_{p.upper()}") or BASE[p]) + "/models",
                                                       headers=self._headers(k), timeout=25))
        rows = d.get("data", d if isinstance(d, list) else [])
        if p == "openrouter":
            res = []
            for m in rows:
                pr = m.get("pricing") or {}
                zero = bool(pr) and all(float(v or 0) == 0 for v in pr.values() if str(v).replace(".", "", 1).replace("-", "", 1).isdigit())
                mods = ((m.get("architecture") or {}).get("input_modalities") or [])
                if m.get("id", "").endswith(":free") and zero:
                    res.append(Cand(p, m["id"], "live-price-zero", vision="image" in mods))
            res.sort(key=lambda c: (not c.vision, c.model))   # vision-capable first, then stable order
            return res[:12]
        if p in ("together", "sambanova"):
            res = []
            for m in rows:
                pr = m.get("pricing") or {}
                vals = [pr.get(k) for k in ("prompt", "completion", "input", "output") if pr.get(k) is not None]
                if vals and all(float(v) == 0 for v in vals) and (m.get("type") in (None, "chat", "language")):
                    res.append(Cand(p, m["id"], "live-price-zero"))
            return res[:8]
        ids = [m.get("id", "") for m in rows if isinstance(m, dict)]
        return self._pick_documented(p, ids)

    # ---------------------------------------------------------------- queue
    def queue(self, need_vision=False, runner_ok=False) -> list[Cand]:
        q: list[Cand] = []
        in_time = not self.runner_deadline or time.time() < self.runner_deadline
        if runner_ok and self.runner_url and not need_vision and self.runner_fails < self.runner_max_fails and in_time:
            q.append(Cand("runner", self.runner_label, "local-open-model", runner=True, url=self.runner_url,
                          qwen=self.runner_qwen, timeout=self.runner_timeout, max_tokens=self.runner_tokens))
        for p in self.providers:
            if p in self.blocked_provider or not has_usable_key(KEY_ENV[p]):
                continue
            for c in self.discover(p):
                if need_vision and not c.vision:
                    continue
                if c.key in self.blocked_model or self.cooldown.get(c.key, 0) > time.time():
                    continue
                q.append(c)
        return q

    # ----------------------------------------------------------------- call
    def _call(self, c: Cand, system: str, user: str, images: list[bytes] | None, json_mode: bool, max_tokens: int, timeout: int):
        if c.provider == "google":
            parts = [{"text": user}] + [{"inlineData": {"mimeType": "image/jpeg", "data": base64.b64encode(b).decode()}} for b in (images or [])]
            body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": [{"role": "user", "parts": parts}],
                    "generationConfig": {"temperature": 0.6, "maxOutputTokens": max_tokens,
                                         **({"responseMimeType": "application/json"} if json_mode else {})}}
            d = with_keys(KEY_ENV["google"], lambda k: http_json(
                f"https://generativelanguage.googleapis.com/v1beta/models/{c.model}:generateContent?key={k}",
                method="POST", body=body, timeout=timeout))
            return d["candidates"][0]["content"]["parts"][0]["text"]
        base = c.url or env(f"STUDIO_BASE_{c.provider.upper()}") or BASE[c.provider]
        content = user if not images else [{"type": "text", "text": user}] + [
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(b).decode()}} for b in images]
        body = {"model": c.model, "temperature": 0.6, "max_tokens": max_tokens,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}]}
        extra = {"X-Title": "microflow-studio"} if c.provider == "openrouter" else {}
        url = base.rstrip("/") + "/chat/completions"
        if c.runner:
            # Qwen3 on a CPU: no thinking mode, a hard cap on tokens, and a long timeout (150 s is far too short)
            if c.qwen:
                body["messages"][1]["content"] = (content if isinstance(content, str) else str(content)) + "\n/no_think"
                body["chat_template_kwargs"] = {"enable_thinking": False}
                body["top_p"], body["top_k"] = 0.8, 20
            else:
                body["top_p"], body["top_k"] = 0.95, 64          # Gemma 3 recommended sampling
            body["max_tokens"] = min(max_tokens, c.max_tokens or env_int("STUDIO_RUNNER_MAX_TOKENS", 3500))
            if json_mode:
                body["response_format"] = {"type": "json_object"}
            d = http_json(url, method="POST", headers=extra, body=body, timeout=max(timeout, c.timeout or env_int("STUDIO_RUNNER_TIMEOUT", 900)))
        else:
            d = with_keys(KEY_ENV[c.provider], lambda k: http_json(
                url, method="POST", headers={**self._headers(k), **extra}, body=body, timeout=timeout))
        txt = d["choices"][0]["message"]["content"]
        if c.runner and txt:
            txt = re.sub(r"<think>.*?</think>", "", str(txt), flags=re.S).strip()
        if not txt or not str(txt).strip():
            raise ValueError("empty answer")
        return txt

    def ask(self, task: str, system: str, user: str, *, validate: Callable | None = None, json_mode: bool = True,
            images: list[bytes] | None = None, runner_ok: bool = False, max_attempts: int = 10,
            max_tokens: int = 4096, timeout: int = 150, repair_rounds: int = 0):
        """Return (parsed_or_text, label). `validate(obj)` may raise ValueError to reject an answer.

        repair_rounds > 0: a rejected answer is NOT thrown away blindly. The validator's message (what is wrong and where)
        and the rejected answer are sent back to the SAME model, which must fix its own code; only when the repair rounds
        are used up does the next model/provider get the task."""
        need_vision = bool(images)
        tried: list[str] = []
        for attempt in range(max_attempts):
            if self.calls >= self.max_calls:
                raise PipelineError(f"AI call budget exhausted ({self.max_calls}) during {task}")
            q = self.queue(need_vision, runner_ok)
            q = [c for c in q if c.key not in tried]
            if not q:
                break
            c = q[0]
            tried.append(c.key)
            self.calls += 1
            self.usage[c.provider] = self.usage.get(c.provider, 0) + 1
            t0 = time.time()
            try:
                prompt = user
                for rnd in range(repair_rounds + 1):
                    raw = self._call(c, system, prompt, images, json_mode, max_tokens, timeout)
                    try:
                        obj = parse_json_loose(raw) if json_mode else raw
                        if validate:
                            obj = validate(obj) or obj
                        break
                    except ValueError as ve:                       # includes JSONDecodeError, svgsafe.UnsafeSvg, scene_code.ArtError
                        out_of_time = c.runner and self.runner_deadline and time.time() >= self.runner_deadline
                        if rnd >= repair_rounds or out_of_time or self.calls >= self.max_calls:
                            raise
                        self.calls += 1
                        self.usage[c.provider] = self.usage.get(c.provider, 0) + 1
                        why = redact(str(ve))[:420]
                        log("ai", f"{task}: {c.provider}/{c.model} answer rejected ({why[:160]}); sending the error back for repair {rnd + 1}/{repair_rounds}")
                        prompt = (user + f"\n\nYOUR PREVIOUS ANSWER WAS REJECTED. Fix exactly this and return the complete corrected JSON object: {why}\n"
                                  f"Previous answer (shortened): {str(raw)[:2400]}")
                self.history.append({"task": task, "provider": c.provider, "model": c.model, "ok": True, "s": round(time.time() - t0, 1)})
                log("ai", f"{task}: ok via {c.provider}/{c.model} ({c.evidence}) in {time.time() - t0:.1f}s")
                return obj, f"{c.provider}/{c.model}"
            except urllib.error.HTTPError as e:
                code = e.code
                if c.runner:
                    self.runner_fails += 1
                self._penalize(c, code)
                self.history.append({"task": task, "provider": c.provider, "model": c.model, "ok": False, "err": f"HTTP {code}"})
                log("ai", f"{task}: {c.provider}/{c.model} HTTP {code}; next model/provider")
            except Exception as e:  # noqa: BLE001 - any failure -> next candidate
                if c.runner:
                    self.runner_fails += 1
                self.cooldown[c.key] = time.time() + (30 if c.runner else 120)
                self.history.append({"task": task, "provider": c.provider, "model": c.model, "ok": False, "err": type(e).__name__})
                log("ai", f"{task}: {c.provider}/{c.model} failed ({type(e).__name__}: {redact(str(e))[:140]}); next")
        raise PipelineError(f"{task}: no free model produced a valid answer (tried {len(tried)}: {', '.join(tried[-6:])})")

    def _penalize(self, c: Cand, code: int):
        if code in (401, 403):
            if c.runner:
                self.blocked_model.add(c.key)
            # cloud providers: every key was tried and the rejected ones are dropped by the key pool;
            # queue() skips the provider once no usable key is left, so nothing to block here
        elif code in (402, 404):
            self.blocked_model.add(c.key)         # 402 = would be billed: never retry this model
        elif code == 429:
            self.cooldown[c.key] = time.time() + 90
        else:
            self.cooldown[c.key] = time.time() + 150

    def report(self) -> dict:
        return {"calls": self.calls, "per_provider": self.usage, "blocked_providers": self.blocked_provider,
                "history": self.history[-60:]}
