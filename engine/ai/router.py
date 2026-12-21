"""Free Model Finder + Provider Finder + Controller (one reusable instance for every AI step).

LLM_BACKEND (engine/config.py): gateway = everything below, unchanged. ollama = the gateway is off and the local Qwen 2.5 served by Ollama
(engine/ai/local_model.py OllamaModel) fills the runner slot for every text task. auto = the gateway first, Ollama behind it.

TIER 0 = THE ONLY ROUTE (default, ENGINE_USE_GATEWAY=1 + ENGINE_GATEWAY_FALLBACK=0, "strict mode"): the central FreeLLMAPI gateway
(engine/config.py, default http://localhost:8000/v1). One OpenAI-compatible endpoint that aggregates the free providers and performs
the automatic model fallback / key rotation / rate-limit benching ITSELF (model id "auto"). In strict mode 100% of the engine's LLM
calls (script, research, visual direction, scene code, vision QC, thumbnails, trend research) go through it: no provider SDK, no
direct provider API and no local model is ever contacted. The engine only retries the gateway (ENGINE_GATEWAY_RETRIES) and re-probes it
every few seconds while it is down.

LEGACY TIERS (only with ENGINE_GATEWAY_FALLBACK=1, i.e. NOT strict): six cloud tiers in this fixed order (skipped when no key / limit used up):
  1 Google Gemini    gemini-2.5-flash, gemini-2.5-flash-lite
  2 Groq             llama-3.3-70b-versatile, qwen/qwen3-32b
  3 Cerebras         llama-3.3-70b, qwen-3-32b
  4 Mistral AI       free chat models
  5 OpenRouter       ONLY verified ":free" models whose live price is $0 (biggest first)
  6 Cloudflare       @cf/qwen/qwen3-30b-a3b-fp8, @cf/meta/llama-3.3-70b-instruct-fp8-fast
  7 LAST RESORT      a small local Qwen3-4B (Q4_K_M, llama.cpp on the runner) - started LAZILY, only when tiers 1-6 are all
                     exhausted, and only for tasks that ask for it (runner_ok). It is never loaded when the cloud works.

Anti-hang rules (all configurable, all bounded):
  * every cloud call has a HARD wall-clock limit of ENGINE_CALL_TIMEOUT seconds (default 60)
  * one task (ask) may spend at most ENGINE_TASK_BUDGET seconds on cloud tiers (default 200), then it goes to the last resort / fails
  * the whole run may spend ENGINE_AI_BUDGET_MIN minutes (default 20) on AI; after that every ask fails fast and the pipeline
    uses its code-drawn fallbacks
  * a model that answers badly is asked to repair its answer at most ENGINE_REPAIR_ROUNDS times (default 1)
  * rate-limited models rest (Retry-After is honoured); if the soonest one is back within ENGINE_COOLDOWN_WAIT seconds the
    controller waits for it instead of loading the local model

ZERO-BILLING LOCK: a model is used only when freeness is PROVED by one of
  live-price    the provider's own live catalogue prices every field at 0 (OpenRouter, Together, SambaNova)
  documented    the provider has a documented no-card free tier AND the model is currently listed for this key
                (Google, Groq, Mistral, Cerebras, Cloudflare)
Providers with neither signal (HuggingFace, DeepInfra) are BLOCKED unless you name models yourself with
ENGINE_HUGGINGFACE_MODELS / ENGINE_DEEPINFRA_MODELS. Auto/default/best/latest/pro/premium/paid ids are always refused.
"""
from __future__ import annotations

import base64
import json
import re
import time
import urllib.error
from typing import Callable

from .. import config
from ..core import (PipelineError, add_secret, env, env_int, has_usable_key, http_json, key_wait, log, parse_json_loose,
                     redact, split_keys, with_keys)

GATEWAY = "freellmapi"
CLOUD_TIERS = ["google", "groq", "cerebras", "mistral", "openrouter", "cloudflare"]
# the four extra providers only run when you NAME them in ENGINE_BACKUP_PROVIDERS (they are not part of the six tiers)
PROVIDER_ORDER = CLOUD_TIERS + ["sambanova", "together", "huggingface", "deepinfra"]
LOCAL_TIER = len(CLOUD_TIERS) + 1
TIER = {p: (i + 1 if i < len(CLOUD_TIERS) else LOCAL_TIER + 1 + i - len(CLOUD_TIERS)) for i, p in enumerate(PROVIDER_ORDER)}   # extras (opt-in) rank after the local model
KEY_ENV = {"google": "GEMINI_API_KEY", "groq": "GROQ_API_KEY", "openrouter": "OPENROUTER_API_KEY",
           "mistral": "MISTRAL_API_KEY", "cloudflare": "CLOUDFLARE_API_TOKEN", "cerebras": "CEREBRAS_API_KEY",
           "sambanova": "SAMBANOVA_API_KEY", "together": "TOGETHER_API_KEY", "huggingface": "HF_TOKEN",
           "deepinfra": "DEEPINFRA_API_KEY"}
BASE = {"groq": "https://api.groq.com/openai/v1", "openrouter": "https://openrouter.ai/api/v1",
        "mistral": "https://api.mistral.ai/v1", "cerebras": "https://api.cerebras.ai/v1",
        "sambanova": "https://api.sambanova.ai/v1", "together": "https://api.together.ai/v1",
        "huggingface": "https://router.huggingface.co/v1", "deepinfra": "https://api.deepinfra.com/v1/openai"}
GOOGLE_BASE = "https://generativelanguage.googleapis.com/v1beta"
# documented free-tier model families (preference order). Intersected with what the provider lists live, so a model the
# provider retired is simply skipped. The LAST entry of Groq / Cerebras is a safety net in case the two named ones go away.
DOCUMENTED = {
    "google": ["gemini-3.7-flash", "gemini-3.6-flash", "gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-2.5-flash", "gemini-2.5-flash-lite"],
    "groq": ["llama-3.3-70b-versatile", "qwen/qwen3-32b", "openai/gpt-oss-120b"],
    "mistral": [r"^open-mistral-nemo$", r"^mistral-small-\d{4}$", r"^ministral-8b-\d{4}$"],
    "cerebras": ["llama-3.3-70b", "qwen-3-32b", "gpt-oss-120b"],
    "cloudflare": ["@cf/qwen/qwen3-30b-a3b-fp8", "@cf/meta/llama-3.3-70b-instruct-fp8-fast"],
}
FORBIDDEN = re.compile(r"(^|[/\-_.:\s])(auto|default|best|latest|pro|premium|paid)([/\-_.:\s]|$)", re.I)
ROUTER_DENY = {"openrouter/free", "openrouter/auto", "openrouter/auto-beta"}
HARNESS_ONLY = re.compile(r"^thinkingmachines/", re.I)
LIVE_PRICE_PROVIDERS = {"openrouter", "together", "sambanova"}
NOT_CHAT = re.compile(r"(embed|guard|moderat|whisper|tts|rerank|image|vision-only|lyria|veo|ocr|safety)", re.I)
DAILY = re.compile(r"(per\s*day|daily|requestsperday|tokens per day|\btpd\b|\brpd\b)", re.I)


def _size_b(model_id: str) -> float:
    """Rough parameter count in billions from an id like 'meta-llama/llama-3.3-70b-instruct:free' (0 when unknown)."""
    m = re.findall(r"(\d+(?:\.\d+)?)b(?![a-z])", model_id.lower())
    return max((float(x) for x in m), default=0.0)


def _text_of(content) -> str:
    if isinstance(content, list):
        return "".join(str(p.get("text", "")) for p in content if isinstance(p, dict) and not p.get("thought"))
    return str(content or "")


class Cand:
    def __init__(self, provider, model, evidence, vision=False, runner=False, url=None, qwen=True, timeout=0, max_tokens=0):
        self.provider, self.model, self.evidence = provider, model, evidence
        self.vision, self.runner, self.url = vision, runner, url
        self.qwen, self.timeout, self.max_tokens = qwen, timeout, max_tokens

    @property
    def key(self):
        return f"{self.provider}|{self.model}"

    @property
    def tier(self) -> int:
        if self.provider == GATEWAY:
            return 0
        return LOCAL_TIER if self.runner else TIER.get(self.provider, 99)


class Finder:
    def __init__(self, runner_url: str | None = None, runner_label: str = "runner"):
        self.cooldown: dict[str, float] = {}      # "provider|model" -> until
        self.blocked_provider: dict[str, str] = {}  # provider -> reason (whole run)
        self.blocked_model: set[str] = set()
        self.cache: dict[str, list[Cand]] = {}
        self.discover_retry: dict[str, float] = {}  # provider -> earliest time to retry a failed discovery
        self.bad_streak: dict[str, int] = {}      # model -> consecutive answers that failed validation
        self.gw_alive: bool | None = None         # None = not probed yet
        self.gw_probed_at = 0.0                   # strict mode re-probes a dead gateway every GW_REPROBE seconds
        self.strict = config.gateway_strict()     # True: the gateway is the ONLY LLM route (no direct tiers, no local model)
        self.calls = 0
        self.max_calls = env_int("ENGINE_MAX_AI_CALLS", 300)
        self.usage: dict[str, int] = {}
        # ---- anti-hang limits
        self.call_cap = max(1, env_int("ENGINE_CALL_TIMEOUT", 60))
        self.local_cap = max(30, env_int("ENGINE_LOCAL_CALL_TIMEOUT", 240))
        self.task_budget = env_int("ENGINE_TASK_BUDGET", 200)
        self.t_start = time.time()
        self.ai_deadline = self.t_start + env_int("ENGINE_AI_BUDGET_MIN", 20) * 60
        self.max_repair = max(0, env_int("ENGINE_REPAIR_ROUNDS", 1))
        self.cooldown_wait = env_int("ENGINE_COOLDOWN_WAIT", 20)
        self.wait_left = env_int("ENGINE_COOLDOWN_WAIT_TOTAL", 120)
        # ---- last-resort local model (tier 7): lazily started, see _start_local()
        self.runner_url = runner_url
        self.runner_label = runner_label
        self.runner_qwen = True                   # Qwen3 needs /no_think; Gemma must not get it
        self.runner_timeout = 0                   # seconds per completion on the runner (0 = ENGINE_LOCAL_CALL_TIMEOUT)
        self.runner_deadline = 0.0                # epoch seconds; after it the local model is skipped (0 = no deadline)
        self.runner_tokens = 0                    # per-answer token cap for the runner (0 = ENGINE_LOCAL_MAX_TOKENS)
        self.runner_fails = 0                     # runner answers that failed (timeout / bad JSON)
        self.runner_max_fails = env_int("ENGINE_RUNNER_MAX_FAILS", 2)
        self.local_factory: Callable | None = None   # () -> loaded runner (url, spec) or None
        self.local_stopper: Callable | None = None
        self.local_tried = False
        self.history: list[dict] = []
        allowed = [x.strip() for x in env("ENGINE_BACKUP_PROVIDERS").split(",") if x.strip()]
        self.providers = [p for p in PROVIDER_ORDER if p in allowed] if allowed else list(CLOUD_TIERS)
        if self.strict:
            self.providers = []                   # never contact a provider directly
        for p, k in KEY_ENV.items():
            add_secret(env(k))

    # ------------------------------------------------------- local model slot
    def set_runner(self, url: str, label: str, *, qwen: bool, timeout: int = 0, max_tokens: int = 0, stage_minutes: int = 0):
        """Point the local-model slot at the model that is loaded right now."""
        self.runner_url, self.runner_label, self.runner_qwen = url, label, qwen
        self.runner_timeout, self.runner_tokens = timeout, max_tokens
        self.runner_deadline = time.time() + stage_minutes * 60 if stage_minutes else 0.0
        self.runner_fails = 0

    def clear_runner(self):
        self.runner_url, self.runner_deadline = None, 0.0

    def set_local(self, factory: Callable, stopper: Callable | None = None):
        """Register how to start the last-resort local model. Nothing is loaded until every cloud tier is exhausted."""
        self.local_factory, self.local_stopper, self.local_tried = factory, stopper, False

    def _start_local(self) -> bool:
        if self.strict or self.local_tried or not self.local_factory or self.runner_url:
            return False
        self.local_tried = True
        log("finder", "every cloud tier is exhausted -> starting the LAST-RESORT local model (tier 7)")
        try:
            r = self.local_factory()
        except Exception as e:  # noqa: BLE001 - a local model must never break the run
            log("finder", f"local model could not start ({type(e).__name__}: {redact(str(e))[:120]})")
            return False
        if not r:
            return False
        self.set_runner(r.url, r.spec.label, qwen=r.spec.qwen, timeout=min(r.spec.timeout, self.local_cap),
                        max_tokens=env_int("ENGINE_LOCAL_MAX_TOKENS", 2500))
        return True

    def stop_local(self):
        if self.local_stopper and self.runner_url:
            try:
                self.local_stopper()
            except Exception as e:  # noqa: BLE001
                log("finder", f"local model stop failed ({type(e).__name__})")
        self.clear_runner()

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
        if self.discover_retry.get(p, 0) > time.time():
            return []
        out: list[Cand] = []
        try:
            out = self._discover(p)
        except Exception as e:  # noqa: BLE001 - discovery failure only skips this provider for a while
            self.discover_retry[p] = time.time() + 90
            log("finder", f"tier {TIER[p]} {p}: discovery failed ({type(e).__name__}: {redact(str(e))[:100]}); retry in 90 s")
            return []
        out = [c for c in out if not self.free_guard(c.provider, c.model)]
        self.cache[p] = out
        log("finder", f"tier {TIER[p]} {p}: {len(out)} verified-free model(s)" + (f" -> {', '.join(c.model for c in out[:3])}" if out else ""))
        return out

    def _pick_documented(self, p, live_ids, vision_ids=()):
        want = [w for w in (env(f"ENGINE_{p.upper()}_MODELS").split(",") if env(f"ENGINE_{p.upper()}_MODELS") else DOCUMENTED.get(p, [])) if w]
        picked, seen = [], set()
        for w in want:
            w = w.strip()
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
        override = [m.strip() for m in env(f"ENGINE_{p.upper()}_MODELS").split(",") if m.strip()]
        dt = min(20, self.call_cap)
        if p == "google":
            gb = env("ENGINE_BASE_GOOGLE") or GOOGLE_BASE
            d = with_keys(KEY_ENV[p], lambda k: http_json(f"{gb}/models?pageSize=200&key=" + k, timeout=dt))
            ids = [m["name"].split("/", 1)[1] for m in d.get("models", [])
                   if "generateContent" in (m.get("supportedGenerationMethods") or [])]
            return self._pick_documented(p, ids, vision_ids=set(ids))   # every Gemini text model accepts images
        if p == "cloudflare":
            if not env("CLOUDFLARE_ACCOUNT_ID"):
                return []
            ids = override or DOCUMENTED["cloudflare"]
            url = env("ENGINE_BASE_CLOUDFLARE") or f"https://api.cloudflare.com/client/v4/accounts/{env('CLOUDFLARE_ACCOUNT_ID')}/ai/v1"
            return [Cand(p, m, "documented-free-allocation(no-overage)", url=url) for m in ids]
        if p in ("huggingface", "deepinfra"):
            return [Cand(p, m, "user-named") for m in override]
        d = with_keys(KEY_ENV[p], lambda k: http_json((env(f"ENGINE_BASE_{p.upper()}") or BASE[p]) + "/models",
                                                       headers=self._headers(k), timeout=dt))
        rows = d.get("data", d if isinstance(d, list) else [])
        if p == "openrouter":
            res = []
            for m in rows:
                pr = m.get("pricing") or {}
                zero = bool(pr) and all(float(v or 0) == 0 for v in pr.values() if str(v).replace(".", "", 1).replace("-", "", 1).isdigit())
                arch = m.get("architecture") or {}
                mods = (arch.get("input_modalities") or [])
                outs = (arch.get("output_modalities") or ["text"])
                mid = m.get("id", "")
                if mid.endswith(":free") and zero and "text" in outs and "image" not in outs and not NOT_CHAT.search(mid):
                    res.append(Cand(p, mid, "live-price-zero", vision="image" in mods))
            res.sort(key=lambda c: (-_size_b(c.model), c.model))   # biggest (best) free model first, stable order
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
    def _usable(self, c: Cand, need_vision: bool) -> bool:
        if need_vision and not c.vision:
            return False
        if c.key in self.blocked_model or self.cooldown.get(c.key, 0) > time.time():
            return False
        return has_usable_key(KEY_ENV[c.provider], c.model)

    # --------------------------------------------------------------- gateway
    GW_REPROBE = 5.0

    def gateway_ok(self) -> bool:
        """Probe the central gateway (3 s). A reachable gateway answering 401 still counts as reachable: the call itself then blocks
        it with a clear log line. Non-strict mode probes ONCE per run; strict mode (the gateway is the only route) re-probes a dead
        gateway every few seconds, because a gateway that is still booting must not fail the whole run."""
        if not config.gateway_enabled():
            return False
        now = time.time()
        if self.gw_alive is None or (self.strict and not self.gw_alive and now - self.gw_probed_at >= self.GW_REPROBE):
            self.gw_probed_at = now
            was_dead = self.gw_alive is False
            try:
                http_json(config.gateway_base() + "/models", headers={"Authorization": "Bearer " + config.gateway_key()}, timeout=3)
                self.gw_alive = True
            except urllib.error.HTTPError:
                self.gw_alive = True
            except Exception as e:  # noqa: BLE001 - connection refused / timeout: the gateway is simply not running here
                self.gw_alive = False
                if not was_dead:
                    log("finder", f"tier 0 FreeLLMAPI gateway not reachable at {config.gateway_base()} ({type(e).__name__}); "
                        + ("STRICT mode: no other LLM route exists, retrying the gateway" if self.strict else "using the direct provider tiers"))
            if self.gw_alive:
                add_secret(config.gateway_key())
                log("finder", f"tier 0 FreeLLMAPI gateway is live at {config.gateway_base()} (model '{config.gateway_model()}', "
                    + ("strict: gateway-only" if self.strict else "with direct fallback") + ")")
        return bool(self.gw_alive)

    def _gateway_cand(self, skip=()) -> Cand | None:
        if not self.gateway_ok():
            return None
        c = Cand(GATEWAY, config.gateway_model(), "central-gateway(free-tier aggregator)", vision=True, url=config.gateway_base())
        # the gateway rotates its own free models behind one id, so a bad answer may be retried (bounded) before the direct tiers run
        if list(skip).count(c.key) >= max(1, env_int("ENGINE_GATEWAY_RETRIES", 6 if self.strict else 3)) or c.key in self.blocked_model or self.cooldown.get(c.key, 0) > time.time():
            return None
        return c

    def queue(self, need_vision=False, runner_ok=False, skip=(), full=False) -> list[Cand]:
        """Candidates for the next attempt: the models of the FIRST cloud tier that still has an untried usable model
        (discovery of later tiers is lazy, so a healthy tier 1 costs no extra HTTP calls). `full=True` lists every tier.
        The local last-resort model comes after all cloud tiers and only when the caller allows it."""
        q: list[Cand] = []
        gw = self._gateway_cand(skip)
        if gw:
            q.append(gw)
            if not full:
                return q
        if self.strict:                                   # gateway-only: nothing else may be contacted (direct providers, local model)
            return q
        gateway_only = bool(self.gw_alive) and not config.gateway_fallback()
        for p in ([] if gateway_only else self.providers):
            if p in self.blocked_provider or not has_usable_key(KEY_ENV[p]):
                continue
            cands = [c for c in self.discover(p) if c.key not in skip and self._usable(c, need_vision)]
            q.extend(cands)
            if cands and not full:
                return q
        if runner_ok and self.runner_url and not need_vision and self.runner_fails < self.runner_max_fails \
                and (not self.runner_deadline or time.time() < self.runner_deadline) and "runner|" + self.runner_label not in skip:
            q.append(Cand("runner", self.runner_label, "local-open-model-last-resort", runner=True, url=self.runner_url,
                          qwen=self.runner_qwen, timeout=self.runner_timeout, max_tokens=self.runner_tokens))
        return q

    def _resting(self, need_vision: bool) -> dict[str, float]:
        """{model key: seconds until usable again} for cloud models that are only RESTING (rate-limited), not dead or blocked."""
        out: dict[str, float] = {}
        now = time.time()
        gk = f"{GATEWAY}|{config.gateway_model()}"
        if self.strict and self.gw_alive and gk not in self.blocked_model and self.cooldown.get(gk, 0) > now:
            out[gk] = self.cooldown[gk] - now                 # the gateway itself is only resting (rate limit / hiccup)
        for p in self.providers:
            if p in self.blocked_provider or not split_keys(env(KEY_ENV[p])):
                continue
            for c in self.cache.get(p, []):
                if (need_vision and not c.vision) or c.key in self.blocked_model:
                    continue
                w = max(self.cooldown.get(c.key, 0) - now, key_wait(KEY_ENV[p], c.model), 0.0)
                if 0 < w < float("inf"):
                    out[c.key] = w
        return out

    # ----------------------------------------------------------------- call
    def _call(self, c: Cand, system: str, user: str, images: list[bytes] | None, json_mode: bool, max_tokens: int, timeout: int, thinking: int | None = None):
        eff = max(1, min(timeout, self.call_cap))
        if c.provider == GATEWAY:
            utext = user
            content = utext if not images else [{"type": "text", "text": utext}] + [
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(b).decode()}} for b in images]
            body = {"model": c.model, "temperature": 0.7, "max_tokens": max_tokens,
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}]}
            d = http_json(c.url.rstrip("/") + "/chat/completions", method="POST", body=body, timeout=eff, total_timeout=eff,
                          headers={"Authorization": "Bearer " + config.gateway_key(), "X-Title": "microflow-engine"})
            txt = _text_of(d["choices"][0]["message"].get("content"))
        elif c.provider == "google":
            parts = [{"text": user}] + [{"inlineData": {"mimeType": "image/jpeg", "data": base64.b64encode(b).decode()}} for b in (images or [])]
            gen = {"temperature": 0.7, "maxOutputTokens": max_tokens, **({"responseMimeType": "application/json"} if json_mode else {})}
            budget = thinking if thinking is not None else env_int("ENGINE_GEMINI_THINKING", 0)   # 0 = thinking off; the 3D code task asks for a budget
            if budget >= 0 and c.model.startswith("gemini-2.5"):
                gen["thinkingConfig"] = {"thinkingBudget": budget}
            body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": [{"role": "user", "parts": parts}], "generationConfig": gen}
            gb = env("ENGINE_BASE_GOOGLE") or GOOGLE_BASE
            d = with_keys(KEY_ENV["google"], lambda k: http_json(f"{gb}/models/{c.model}:generateContent?key={k}",
                                                                 method="POST", body=body, timeout=eff, total_timeout=eff), scope=c.model)
            txt = "".join(str(p.get("text", "")) for p in d["candidates"][0]["content"]["parts"] if not p.get("thought"))
        else:
            base = c.url or env(f"ENGINE_BASE_{c.provider.upper()}") or BASE[c.provider]
            utext = user
            if (c.runner and c.qwen) or (not c.runner and "qwen" in c.model.lower()):
                utext = user + "\n/no_think"                       # Qwen3 soft switch: answer now, no long reasoning
            content = utext if not images else [{"type": "text", "text": utext}] + [
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(b).decode()}} for b in images]
            body = {"model": c.model, "temperature": 0.7, "max_tokens": max_tokens,
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}]}
            extra = {"X-Title": "microflow-engine"} if c.provider == "openrouter" else {}
            url = base.rstrip("/") + "/chat/completions"
            if c.runner:
                # a small local Qwen3 on a CPU: no thinking mode, a hard cap on tokens, and its own (longer) timeout
                if c.qwen:
                    body["chat_template_kwargs"] = {"enable_thinking": False}
                    body["top_p"], body["top_k"] = 0.8, 20
                else:
                    body["top_p"], body["top_k"] = 0.95, 64          # Gemma 3 recommended sampling
                body["max_tokens"] = min(max_tokens, c.max_tokens or env_int("ENGINE_LOCAL_MAX_TOKENS", 2500))
                if json_mode:
                    body["response_format"] = {"type": "json_object"}
                leff = min(c.timeout or self.local_cap, self.local_cap)
                d = http_json(url, method="POST", headers=extra, body=body, timeout=leff, total_timeout=leff)
            else:
                d = with_keys(KEY_ENV[c.provider], lambda k: http_json(
                    url, method="POST", headers={**self._headers(k), **extra}, body=body, timeout=eff, total_timeout=eff), scope=c.model)
            txt = _text_of(d["choices"][0]["message"].get("content"))
        txt = re.sub(r"<think>.*?</think>", "", str(txt), flags=re.S).strip()
        if "<think>" in txt:
            raise ValueError("the model used all its tokens thinking and gave no answer")
        if not txt:
            raise ValueError("empty answer")
        return txt

    def ask(self, task: str, system: str, user: str, *, validate: Callable | None = None, json_mode: bool = True,
            images: list[bytes] | None = None, runner_ok: bool = False, max_attempts: int = 10,
            max_tokens: int = 4096, timeout: int = 60, repair_rounds: int = 0, thinking: int | None = None):
        """Return (parsed_or_text, label). `validate(obj)` may raise ValueError to reject an answer.

        Walks the tiers in order (see the module docstring). repair_rounds > 0: a rejected answer is sent back to the SAME
        model together with the validator's message (capped by ENGINE_REPAIR_ROUNDS); only when that fails does the next
        model/tier get the task. runner_ok=True allows the last-resort local model for this task."""
        if time.time() > self.ai_deadline:
            raise PipelineError(f"{task}: the AI time budget of this run is used up")
        need_vision = bool(images)
        if config.uses_ollama() and not need_vision:      # LLM_BACKEND=ollama|auto: the local Qwen 2.5 (Ollama) is an allowed route for EVERY text task
            runner_ok = True
        repair_rounds = min(repair_rounds, self.max_repair)
        tried: list[str] = []
        t_task = time.time()
        waited = 0.0
        attempts = 0
        while attempts < max_attempts:
            if self.calls >= self.max_calls:
                raise PipelineError(f"AI call budget exhausted ({self.max_calls}) during {task}")
            q = self.queue(need_vision, runner_ok, skip=tried)
            if time.time() - t_task > self.task_budget:               # cloud tiers had their time: only the local last resort is left
                q = [c for c in q if c.runner]
            if not q:
                resting = self._resting(need_vision)
                wait = min(resting.values()) if resting else None
                if (wait is not None and wait <= self.cooldown_wait and waited + wait <= self.cooldown_wait
                        and self.wait_left >= wait and time.time() - t_task + wait < self.task_budget):
                    log("finder", f"{task}: all tiers resting, the nearest is back in {wait:.0f}s - waiting instead of loading the local model")
                    time.sleep(wait + 0.5)
                    waited += wait
                    self.wait_left -= int(wait + 1)
                    tried = [k for k in tried if not (k in resting and resting[k] <= wait + 0.5)]   # those are back: they may be tried again
                    continue
                if runner_ok and not need_vision and self._start_local():
                    continue
                break
            c = q[0]
            tried.append(c.key)
            attempts += 1
            self.calls += 1
            self.usage[c.provider] = self.usage.get(c.provider, 0) + 1
            t0 = time.time()
            try:
                prompt = user
                for rnd in range(repair_rounds + 1):
                    raw = self._call(c, system, prompt, images, json_mode, max_tokens, timeout, thinking)
                    try:
                        obj = parse_json_loose(raw) if json_mode else raw
                        if validate:
                            obj = validate(obj) or obj
                        break
                    except ValueError as ve:                       # includes JSONDecodeError
                        if rnd >= repair_rounds or time.time() > self.ai_deadline or self.calls >= self.max_calls or time.time() - t_task > self.task_budget:
                            raise
                        self.calls += 1
                        self.usage[c.provider] = self.usage.get(c.provider, 0) + 1
                        why = redact(str(ve))[:420]
                        log("ai", f"{task}: {c.provider}/{c.model} answer rejected ({why[:160]}); sending the error back for repair {rnd + 1}/{repair_rounds}")
                        prompt = (user + f"\n\nYOUR PREVIOUS ANSWER WAS REJECTED. Fix exactly this and return the complete corrected JSON object: {why}\n"
                                  f"Previous answer (shortened): {str(raw)[:2400]}")
                self.bad_streak.pop(c.key, None)
                self.history.append({"task": task, "provider": c.provider, "model": c.model, "tier": c.tier, "ok": True, "s": round(time.time() - t0, 1)})
                log("ai", f"{task}: ok via tier {c.tier} {c.provider}/{c.model} ({c.evidence}) in {time.time() - t0:.1f}s")
                return obj, f"{c.provider}/{c.model}"
            except urllib.error.HTTPError as e:
                code = e.code
                if c.runner:
                    self.runner_fails += 1
                self._penalize(c, code, e)
                self.history.append({"task": task, "provider": c.provider, "model": c.model, "tier": c.tier, "ok": False, "err": f"HTTP {code}"})
                log("ai", f"{task}: tier {c.tier} {c.provider}/{c.model} HTTP {code}; next model/tier")
            except ValueError as e:        # the model answered, but the answer was unusable: the model is healthy, do not bench it for long
                if c.runner:
                    self.runner_fails += 1
                n = self.bad_streak.get(c.key, 0) + 1
                self.bad_streak[c.key] = n
                if n >= 3:
                    self.cooldown[c.key] = time.time() + 120
                    self.bad_streak[c.key] = 0
                self.history.append({"task": task, "provider": c.provider, "model": c.model, "tier": c.tier, "ok": False, "err": "invalid answer"})
                log("ai", f"{task}: tier {c.tier} {c.provider}/{c.model} gave an unusable answer ({redact(str(e))[:120]}); next")
            except Exception as e:  # noqa: BLE001 - timeout / connection / anything else -> next candidate
                if c.runner:
                    self.runner_fails += 1
                self.cooldown[c.key] = time.time() + (30 if c.runner else (6 if (c.provider == GATEWAY and self.strict) else 60))
                self.history.append({"task": task, "provider": c.provider, "model": c.model, "tier": c.tier, "ok": False, "err": type(e).__name__})
                log("ai", f"{task}: tier {c.tier} {c.provider}/{c.model} failed ({type(e).__name__}: {redact(str(e))[:140]}); next")
        if self.strict and not self.gw_alive:
            raise PipelineError(f"{task}: the FreeLLMAPI gateway is not reachable at {config.gateway_base()} "
                                "(ENGINE_USE_GATEWAY=1 and ENGINE_GATEWAY_FALLBACK=0: it is the only LLM route; start it or set FREELLMAPI_BASE_URL)")
        raise PipelineError(f"{task}: no free model produced a valid answer (tried {len(tried)}: {', '.join(tried[-6:])})")

    def _penalize(self, c: Cand, code: int, err: urllib.error.HTTPError | None = None):
        if code in (401, 403):
            if c.runner or c.provider == GATEWAY:
                self.blocked_model.add(c.key)
            # cloud providers: every key was tried and the rejected ones are dropped by the key pool;
            # queue() skips the provider once no usable key is left, so nothing to block here
        elif c.provider == GATEWAY and code != 402:
            # the gateway rotates its own models behind one id, so 400/413/429/5xx are short hiccups of ONE upstream model
            self.cooldown[c.key] = time.time() + (6.0 if self.strict else 20.0)
        elif code in (402, 404):
            self.blocked_model.add(c.key)         # 402 = would be billed: never retry this model
        elif code == 429:
            wait = 60.0
            try:
                ra = err.headers.get("Retry-After") if err is not None else None
                if ra and str(ra).strip().replace(".", "", 1).isdigit():
                    wait = max(15.0, min(float(ra), 900.0))
                body = err.read(800).decode("utf-8", "replace") if err is not None else ""
                if DAILY.search(body):
                    wait = max(wait, 1800.0)                # a DAILY limit will not be back in a minute
            except Exception:  # noqa: BLE001
                pass
            self.cooldown[c.key] = time.time() + wait
        elif code in (400, 413):
            self.cooldown[c.key] = time.time() + 45   # request too large for this model's limit right now / unsupported option
        else:
            self.cooldown[c.key] = time.time() + 90


    def ask_creative_brain(
        self,
        topic: str,
        *,
        model: str = "story-brain",
        style: str = "zack_3d",
        language: str = "bn",
        n_scenes: int = 5,
        wmin: int = 60,
        wmax: int = 180,
        loop: bool = False,
        facts: list[dict] | None = None,
        urls: list[str] | None = None,
        timeout: int = 180,
    ):
        """Opt-in call to the isolated Creative Brain bridge (:8090/v1). Never alters Finder's default :8000 / Zero-Billing routes."""
        url = config.brain_base().rstrip("/") + "/chat/completions"
        payload = {
            "topic": topic,
            "style": style,
            "language": language,
            "n_scenes": n_scenes,
            "wmin": wmin,
            "wmax": wmax,
            "loop": loop,
            "facts": facts or [],
            "urls": urls or [],
        }
        body = {
            "model": model,
            "messages": [{"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
            "metadata": payload,
        }
        d = http_json(url, method="POST", body=body, timeout=timeout, total_timeout=timeout,
                      headers={"X-Title": "microflow-engine-finder"})
        txt = _text_of(d["choices"][0]["message"].get("content"))
        return parse_json_loose(txt), f"creative_brain/{model}"

    def report(self) -> dict:
        tiers = {}
        for h in self.history:
            t = tiers.setdefault(f"tier{h.get('tier', '?')}:{h['provider']}", {"ok": 0, "failed": 0})
            t["ok" if h["ok"] else "failed"] += 1
        return {"calls": self.calls, "per_provider": self.usage, "per_tier": tiers, "blocked_providers": self.blocked_provider,
                "gateway": {"url": config.gateway_base(), "strict": self.strict, "alive": self.gw_alive},
                "local_last_resort_started": bool(self.local_tried and self.runner_url), "history": self.history[-60:]}
