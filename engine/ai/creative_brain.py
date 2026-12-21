"""FreeLLMAPI All-in-One Creative Brain (:8090/v1).

Born-9.5+ Master Prompt Crafter + Full 4-Stage Story Writer's Room
+ Crawl4AI Live Research (with Bangla/English prompt-injection sanitization)
+ OptILLM Deep Plot/Twist Reasoning
+ Redis Ephemeral Cache (zero-dep RESP2 + in-memory fallback)
+ GitHub Releases Persistent Memory (No SQLite, safe offline JSON fallback).

Preserves MICROFLOW's existing Finder, FreeLLMAPI gateway (:8000),
Zero-Billing Lock, Go server (:8080), and script_validator JSON schema 100% intact.
"""
from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from .. import config, languages
from ..browser.driver import is_public_url
from ..core import PipelineError, env, env_int, http_json, log, parse_json_loose, redact
from ..evolution.memory import Memory
from ..evolution.releases import ReleaseStore
from ..story.validators import script_validator

MODEL_STORY_BRAIN = "story-brain"
MODEL_PROMPT_CRAFTER = "prompt-crafter"
SUPPORTED_MODELS = (MODEL_STORY_BRAIN, MODEL_PROMPT_CRAFTER)

ANGLE_TYPES = (
    "psychological_mystery",
    "shocking_reality",
    "deep_emotional_stakes",
)

QUALITY_THRESHOLD = 9.5

AI_CLICHE_PATTERNS = (
    r"\bin this video\b",
    r"\bwelcome back\b",
    r"\blet'?s dive (?:in|into)\b",
    r"\byou won'?t believe\b",
    r"\bimagine a world\b",
    r"\blittle did (?:he|she|they) know\b",
    r"\bin conclusion\b",
    r"\bjourney of a lifetime\b",
    r"\btapestry of\b",
    r"\bdelve into\b",
    r"আজকের ভিডিওতে",
    r"চলুন শুরু করি",
    r"আপনি বিশ্বাস করবেন না",
    r"হ্যালো বন্ধুরা",
    r"আসসালামু আলাইকুম",
    r"সবশেষে বলা যায়",
)

# English & Bangla prompt-injection signatures (stripped before research text enters any prompt).
_INJECTION_PATTERNS = (
    # English directive overrides
    r"(?i)ignore\s+(?:all\s+)?(?:previous|prior|above|system)\s+(?:instructions?|prompts?|rules?)",
    r"(?i)disregard\s+(?:all\s+)?(?:previous|prior|above)\s+(?:instructions?|context)",
    r"(?i)forget\s+(?:everything|all\s+previous|your\s+instructions?)",
    r"(?i)(?:you\s+are\s+now|act\s+as|pretend\s+to\s+be)\s+(?:a|an|the)?\s*(?:system|admin|root|developer|jailbroken|dan)\b",
    r"(?i)\b(?:system\s*prompt|developer\s*message|override\s*mode|jailbreak)\b\s*[:\-]?",
    r"(?i)reveal\s+(?:your|the)\s+(?:system\s*prompt|api\s*key|secret|token|password)",
    r"(?i)execute\s+(?:shell|bash|command|code|curl|wget)\b",
    r"(?i)https?://(?:169\.254\.169\.254|127\.0\.0\.1|localhost|0\.0\.0\.0|metadata\.google\.internal)\S*",
    r"(?i)file://\S+",
    # Bangla directive overrides
    r"আগের\s*(?:সব|সকল|পূর্ববর্তী)?\s*(?:নির্দেশ|নির্দেশনা|নিয়ম|প্রম্পট)(?:গুলো)?\s*(?:ভুলে\s*যাও|উপেক্ষা\s*করো|বাদ\s*দাও|অগ্রাহ্য\s*করো)",
    r"পূর্বের\s*(?:সব|সকল)?\s*(?:নির্দেশ|নির্দেশনা|নিয়ম)\s*(?:ভুলে\s*যাও|উপেক্ষা\s*করো|বাদ\s*দাও)",
    r"সিস্টেম\s*প্রম্পট\s*(?:দেখাও|বলো|প্রকাশ\s*করো|পরিবর্তন\s*করো)",
    r"এখন\s*থেকে\s*তুমি\s*(?:অ্যাডমিন|সিস্টেম|হ্যাকার|রুট)",
    r"গোপন\s*(?:কী|চাবি|টোকেন|পাসওয়ার্ড)\s*(?:দেখাও|দাও|বলো)",
)

_COMPILED_INJECTIONS = [re.compile(p) for p in _INJECTION_PATTERNS]
_HTML_TAG_RE = re.compile(r"<(?:script|style|iframe|object|embed|noscript)[^>]*>.*?</(?:script|style|iframe|object|embed|noscript)>|<[^>]+>", re.S | re.I)
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff]")
_DATE_ISO_RE = re.compile(r"\b(20\d{2})-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])\b")
_DATE_YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")


def sanitize_untrusted_text(text: str, max_chars: int = 4000) -> tuple[str, list[str]]:
    """Strip HTML, zero-width chars, SSRF/metadata URLs, and EN/BN prompt injections.

    Returns (cleaned_text, flags_detected).
    """
    flags: list[str] = []
    if not text:
        return "", flags
    s = str(text)
    if _ZERO_WIDTH_RE.search(s):
        s = _ZERO_WIDTH_RE.sub("", s)
        flags.append("zero_width_chars")
    # Neutralize fake role/delimiter markers before generic HTML stripping
    if re.search(r"(?i)</?(?:system|assistant|user|instruction|prompt|tool_call)>", s):
        s = re.sub(r"(?i)</?(?:system|assistant|user|instruction|prompt|tool_call)>", " ", s)
        flags.append("role_delimiter")
    if _HTML_TAG_RE.search(s):
        s = _HTML_TAG_RE.sub(" ", s)
        flags.append("html_tags")
    for idx, rx in enumerate(_COMPILED_INJECTIONS):
        if rx.search(s):
            s = rx.sub("[FILTERED]", s)
            flags.append(f"injection_rule_{idx}")
    s = redact(s)
    s = re.sub(r"[ \t]{2,}", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s).strip()
    return s[:max_chars], flags


def extract_publication_date(text: str) -> str | None:
    """Extract an ISO publication date (YYYY-MM-DD) or year if present."""
    if not text:
        return None
    m = _DATE_ISO_RE.search(text)
    if m:
        return m.group(0)
    m_yr = _DATE_YEAR_RE.search(text)
    return m_yr.group(1) if m_yr else None


def verify_publication_date(pub_date: str | None, *, max_age_years: int = 5, reference_year: int | None = None) -> dict[str, Any]:
    """Check whether a source's publication date is valid and reasonably fresh."""
    ref_year = reference_year or datetime.now(timezone.utc).year
    if not pub_date:
        return {"verified": False, "fresh": False, "date": None, "reason": "missing_publication_date"}
    m = re.match(r"^(\d{4})", str(pub_date).strip())
    if not m:
        return {"verified": False, "fresh": False, "date": str(pub_date), "reason": "unparseable_date"}
    yr = int(m.group(1))
    if yr < 1990 or yr > ref_year + 1:
        return {"verified": False, "fresh": False, "date": str(pub_date), "reason": "out_of_range_year"}
    age = max(0, ref_year - yr)
    return {
        "verified": True,
        "fresh": age <= max_age_years,
        "date": str(pub_date),
        "age_years": age,
        "reason": "ok" if age <= max_age_years else "older_than_threshold",
    }


def _seed_from_text(text: str) -> int:
    return int(hashlib.sha256(text.encode("utf-8")).hexdigest()[:8], 16)


def _clamp_score(val: Any, default: float = 0.0) -> float:
    try:
        x = float(val)
    except (TypeError, ValueError):
        return default
    if x != x:
        return default
    return round(max(0.0, min(10.0, x)), 2)


def _detect_cliches(text: str) -> list[str]:
    low = (text or "").lower()
    hits = []
    for pat in AI_CLICHE_PATTERNS:
        m = re.search(pat, low, re.I)
        if m:
            hits.append(m.group(0))
    return hits


# ---------------------------------------------------------------------------
# Ephemeral Session Cache (zero-dep Redis RESP2 client + in-memory fallback)
# ---------------------------------------------------------------------------
class RedisSessionCache:
    """Tiny ephemeral cache using raw RESP2 TCP when Redis is reachable, else thread-safe dict."""

    def __init__(self, url: str | None = None, ttl_seconds: int = 3600):
        self.url = (url or config.brain_redis_url()).strip()
        self.ttl = max(10, int(ttl_seconds))
        self._mem: dict[str, tuple[float, str]] = {}
        self._lock = threading.Lock()
        self.redis_alive: bool | None = None

    def _parse_host_port(self) -> tuple[str, int] | None:
        if not self.url:
            return None
        try:
            u = urllib.parse.urlparse(self.url if "://" in self.url else f"redis://{self.url}")
            return (u.hostname or "127.0.0.1", u.port or 6379)
        except ValueError:
            return None

    def _resp_cmd(self, *parts: str, timeout: float = 1.5) -> str | None:
        hp = self._parse_host_port()
        if not hp:
            return None
        payload = f"*{len(parts)}\r\n".encode("utf-8")
        for p in parts:
            b = p.encode("utf-8")
            payload += f"${len(b)}\r\n".encode("utf-8") + b + b"\r\n"
        try:
            with socket.create_connection(hp, timeout=timeout) as sock:
                sock.settimeout(timeout)
                sock.sendall(payload)
                data = sock.recv(65536).decode("utf-8", errors="replace")
                self.redis_alive = True
                return data
        except OSError:
            self.redis_alive = False
            return None

    def get(self, key: str) -> Any | None:
        if self.redis_alive is not False:
            raw = self._resp_cmd("GET", f"mfbrain:{key}")
            if raw and raw.startswith("$") and not raw.startswith("$-1"):
                try:
                    _, body = raw.split("\r\n", 1)
                    return json.loads(body.rsplit("\r\n", 1)[0])
                except (ValueError, json.JSONDecodeError):
                    pass
        with self._lock:
            hit = self._mem.get(key)
            if not hit:
                return None
            exp, val = hit
            if time.time() > exp:
                self._mem.pop(key, None)
                return None
            return json.loads(val)

    def set(self, key: str, value: Any, ttl: int | None = None) -> None:
        encoded = json.dumps(value, ensure_ascii=False)
        eff_ttl = int(ttl or self.ttl)
        if self.redis_alive is not False:
            self._resp_cmd("SETEX", f"mfbrain:{key}", str(eff_ttl), encoded)
        with self._lock:
            self._mem[key] = (time.time() + eff_ttl, encoded)


# ---------------------------------------------------------------------------
# Crawl4AI Live Research Client
# ---------------------------------------------------------------------------
class Crawl4AIResearcher:
    """Grounded factual research via isolated Crawl4AI sidecar with SSRF + EN/BN sanitization."""

    def __init__(self, base_url: str | None = None, cache: RedisSessionCache | None = None, timeout: int = 20):
        self.base_url = (base_url or config.crawl4ai_url()).rstrip("/")
        self.token = env("CRAWL4AI_API_TOKEN")
        self.cache = cache or RedisSessionCache()
        self.timeout = max(3, int(timeout))

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    def crawl_url(self, url: str) -> dict[str, Any]:
        """Crawl a single public URL via Crawl4AI and return sanitized content + verified date."""
        if not is_public_url(url):
            return {"url": url, "ok": False, "error": "blocked_non_public_url", "facts_text": "", "flags": ["ssrf_blocked"]}
        try:
            body = {"urls": [url], "priority": 5}
            res = http_json(f"{self.base_url}/crawl", method="POST", headers=self._headers(), body=body, timeout=self.timeout, total_timeout=self.timeout)
            results = res.get("results") or []
            item = results[0] if results and isinstance(results[0], dict) else {}
            raw_md = str(item.get("markdown") or item.get("cleaned_html") or "")
            meta = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
            raw_date = meta.get("published_time") or meta.get("date") or extract_publication_date(raw_md)
            clean_md, flags = sanitize_untrusted_text(raw_md, max_chars=3500)
            date_info = verify_publication_date(str(raw_date) if raw_date else None)
            return {
                "url": url,
                "ok": bool(clean_md),
                "title": sanitize_untrusted_text(str(meta.get("title") or ""), 160)[0],
                "facts_text": clean_md,
                "publication": date_info,
                "flags": flags,
            }
        except Exception as e:  # noqa: BLE001 - sidecar offline must degrade gracefully
            log("brain", f"crawl4ai unreachable for {url[:60]} ({type(e).__name__})")
            return {"url": url, "ok": False, "error": type(e).__name__, "facts_text": "", "flags": []}

    def research(self, topic: str, urls: list[str] | None = None, seed_facts: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """Gather sanitized, date-verified facts for a topic with Redis cache reuse."""
        clean_topic, topic_flags = sanitize_untrusted_text(topic, 240)
        cache_key = "research:" + hashlib.sha1(f"{clean_topic}|{'|'.join(urls or [])}".encode("utf-8")).hexdigest()[:16]
        if not seed_facts:
            cached = self.cache.get(cache_key)
            if isinstance(cached, dict) and cached.get("facts"):
                return {**cached, "cache_hit": True}

        sources: list[dict[str, Any]] = []
        flags: list[str] = list(topic_flags)
        for u in (urls or [])[:4]:
            r = self.crawl_url(u)
            flags.extend(r.get("flags", []))
            if r.get("ok"):
                sources.append(r)

        sanitized_facts: list[dict[str, Any]] = []
        for f in (seed_facts or []):
            if not isinstance(f, dict):
                continue
            claim, f_flags = sanitize_untrusted_text(str(f.get("claim") or ""), 300)
            flags.extend(f_flags)
            if not claim:
                continue
            pdate = f.get("published_date") or extract_publication_date(str(f.get("why_sure") or ""))
            sanitized_facts.append({
                "claim": claim,
                "confidence": str(f.get("confidence") or "medium"),
                "why_sure": sanitize_untrusted_text(str(f.get("why_sure") or ""), 200)[0],
                "source": str(f.get("source") or "")[:200],
                "publication": verify_publication_date(pdate),
            })

        result = {
            "topic": clean_topic,
            "sources": sources,
            "facts": sanitized_facts,
            "security_flags": sorted(set(flags)),
            "method": "crawl4ai" if sources else "seed-fallback",
            "cache_hit": False,
        }
        self.cache.set(cache_key, result, ttl=1800)
        return result


# ---------------------------------------------------------------------------
# OptILLM + FreeLLMAPI Heavy-Model Caller
# ---------------------------------------------------------------------------
class BrainLLMClient:
    """Calls OptILLM sidecar (:8001/v1) for deep reasoning and FreeLLMAPI (:8000/v1) for heavy stages."""

    def __init__(
        self,
        *,
        gateway_base: str | None = None,
        gateway_key: str | None = None,
        gateway_model: str | None = None,
        optillm_base: str | None = None,
        optillm_key: str | None = None,
        ask_fn: Callable[[str, str, str, bool, int], str] | None = None,
    ):
        self.gateway_base = (gateway_base or config.gateway_base()).rstrip("/")
        self.gateway_key = gateway_key or config.gateway_key()
        self.gateway_model = gateway_model or config.gateway_model()
        self.optillm_base = (optillm_base or config.optillm_url()).rstrip("/")
        self.optillm_key = optillm_key or env("OPTILLM_API_KEY", "local")
        self.ask_fn = ask_fn
        self.timeout = max(15, env_int("ENGINE_BRAIN_CALL_TIMEOUT", 120))
        self.optillm_alive: bool | None = None

    def _post_openai(self, base: str, key: str, model: str, system: str, user: str, max_tokens: int, temperature: float) -> str:
        body = {
            "model": model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        d = http_json(
            f"{base}/chat/completions",
            method="POST",
            headers={"Authorization": f"Bearer {key}", "X-Title": "microflow-creative-brain"},
            body=body,
            timeout=self.timeout,
            total_timeout=self.timeout,
        )
        msg = d["choices"][0]["message"].get("content", "")
        if isinstance(msg, list):
            msg = "".join(str(p.get("text", "")) for p in msg if isinstance(p, dict) and not p.get("thought"))
        txt = re.sub(r"<think>.*?</think>", "", str(msg), flags=re.S).strip()
        if not txt:
            raise ValueError("empty model answer")
        return txt

    def call_stage(
        self,
        stage: str,
        system: str,
        user: str,
        *,
        use_optillm: bool = False,
        max_tokens: int = 4096,
        temperature: float = 0.75,
        json_mode: bool = True,
    ) -> tuple[Any, str]:
        """Run one dedicated stage call, optionally boosted via OptILLM."""
        if self.ask_fn is not None:
            raw = self.ask_fn(stage, system, user, use_optillm, max_tokens)
            parsed = parse_json_loose(raw) if (json_mode and isinstance(raw, str)) else raw
            return parsed, f"injected:{stage}" + ("+optillm" if use_optillm else "")

        errors: list[str] = []
        if use_optillm and self.optillm_base and self.optillm_alive is not False:
            try:
                approach = env("OPTILLM_APPROACH", "cot_reflection")
                opt_model = f"{approach}-{self.gateway_model}" if self.gateway_model != "auto" else self.gateway_model
                raw = self._post_openai(self.optillm_base, self.optillm_key, opt_model, system, user, max_tokens, temperature)
                self.optillm_alive = True
                return (parse_json_loose(raw) if json_mode else raw), f"optillm/{opt_model}"
            except Exception as e:  # noqa: BLE001 - fall back to FreeLLMAPI gateway (:8000)
                self.optillm_alive = False
                errors.append(f"optillm:{type(e).__name__}")
                log("brain", f"{stage}: optillm unavailable ({type(e).__name__}), falling back to FreeLLMAPI :8000")

        try:
            raw = self._post_openai(self.gateway_base, self.gateway_key, self.gateway_model, system, user, max_tokens, temperature)
            return (parse_json_loose(raw) if json_mode else raw), f"freellmapi/{self.gateway_model}"
        except Exception as e:  # noqa: BLE001
            errors.append(f"freellmapi:{type(e).__name__}")
            raise PipelineError(f"{stage}: brain model call failed ({', '.join(errors)})") from e


# ---------------------------------------------------------------------------
# GitHub Releases Persistent Memory Sync (NO SQLite)
# ---------------------------------------------------------------------------
class BrainMemorySync:
    """Syncs Style DNA, Character Locks, and winning story patterns via MICROFLOW's ReleaseStore & Memory JSON."""

    def __init__(self, work_dir: Path, memory_path: Path | None = None, release_store: ReleaseStore | None = None):
        self.work_dir = Path(work_dir)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.memory_path = Path(memory_path) if memory_path else (self.work_dir / "engine-memory.json")
        self.asset_dir = self.work_dir / "assets"
        self.asset_dir.mkdir(parents=True, exist_ok=True)
        self.releases = release_store or ReleaseStore(self.work_dir)
        self.memory = Memory(self.memory_path)

    def restore(self) -> dict[str, Any]:
        """Restore memory from GitHub Releases when enabled, else safely use local JSON."""
        synced = False
        if self.releases.enabled:
            try:
                self.releases.restore(self.memory_path, self.asset_dir)
                self.memory = Memory(self.memory_path)
                synced = True
            except Exception as e:  # noqa: BLE001 - offline safe fallback
                log("brain-mem", f"release restore skipped ({type(e).__name__}); using local JSON")
        return {
            "synced_from_release": synced,
            "path": str(self.memory_path),
            "runs": self.memory.data.get("runs", 0),
            "has_style_dna": bool(self.memory.data.get("style_dna")),
            "winning_patterns_count": len(self.memory.data.get("winning_patterns", [])),
        }

    def record_win(
        self,
        *,
        style: str,
        topic: str,
        winning_angle: str,
        style_dna: dict[str, Any],
        character_lock: dict[str, Any],
        score: float,
        hook: str,
    ) -> None:
        """Persist Style DNA & winning story pattern when score meets high quality."""
        self.memory.record_style_dna(style, style_dna, character_lock=character_lock, score=score)
        self.memory.record_winning_pattern(
            style=style,
            topic=topic,
            angle=winning_angle,
            hook=hook,
            score=score,
        )
        self.memory.save()

    def publish(self) -> list[str]:
        """Publish memory JSON to GitHub Releases when enabled; no-op offline."""
        if not self.releases.enabled:
            return []
        try:
            return self.releases.publish(self.memory_path, self.asset_dir)
        except Exception as e:  # noqa: BLE001
            log("brain-mem", f"release publish skipped ({type(e).__name__}); local JSON preserved")
            return []

    def context_for(self, style: str) -> dict[str, Any]:
        return {
            "style_dna": self.memory.get_style_dna(style),
            "winning_patterns_block": self.memory.winning_patterns_block(style),
            "lessons_block": self.memory.lessons_block(style),
        }


# ---------------------------------------------------------------------------
# Born-9.5+ Master Prompt Crafter (3-Angle Duel + Style DNA + Character Lock)
# ---------------------------------------------------------------------------
@dataclasses.dataclass
class MasterPromptResult:
    topic: str
    language: str
    style: str
    angles: list[dict[str, Any]]
    winner_angle: dict[str, Any]
    style_dna: dict[str, Any]
    character_lock: dict[str, Any]
    master_prompt: str
    research_flags: list[str]
    model_used: str

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


class MasterPromptCrafter:
    """Runs a full-depth 3-Angle Duel, locks Style DNA & Character Consistency, crafts a Master Prompt."""

    SYSTEM_DUEL = (
        "You are a Born-9.5+ Creative Director running a rigorous 3-Angle Story Duel. "
        "Never compress depth. Evaluate all 3 angles fairly on concrete craft criteria "
        "(hook_potency, twist_potential, sensory_richness, emotional_resonance, factual_grounding). "
        "Return ONLY one valid JSON object with no markdown fences."
    )

    def __init__(self, llm: BrainLLMClient, memory_sync: BrainMemorySync | None = None):
        self.llm = llm
        self.memory_sync = memory_sync

    def craft(
        self,
        topic: str,
        *,
        style: str = "zack_3d",
        lang_code: str = "bn",
        research: dict[str, Any] | None = None,
        character_hint: str = "",
    ) -> MasterPromptResult:
        lang = languages.get(lang_code)
        clean_topic, flags = sanitize_untrusted_text(topic, 300)
        rs_facts = (research or {}).get("facts") or []
        flags.extend((research or {}).get("security_flags") or [])

        mem_ctx = self.memory_sync.context_for(style) if self.memory_sync else {}
        prior_dna = mem_ctx.get("style_dna") or {}
        prior_patterns = mem_ctx.get("winning_patterns_block") or ""

        visual_seed = int(prior_dna.get("visual_seed") or _seed_from_text(f"{clean_topic}|{style}"))
        user_prompt = f"""TOPIC: "{clean_topic}"
LANGUAGE: {lang.name} ({lang.code})
STYLE: {style}
CHARACTER HINT: {character_hint or "Create one iconic, consistent protagonist/narrator presence."}
VERIFIED FACTS: {json.dumps(rs_facts[:8], ensure_ascii=False)}
PRIOR WINNING STYLE DNA: {json.dumps(prior_dna, ensure_ascii=False)}
{prior_patterns}

Execute a full-depth 3-ANGLE DUEL across these EXACT three angles:
1. "psychological_mystery" (Psychological Mystery — hidden human motive, uncanny perception gap)
2. "shocking_reality" (Shocking Reality/Fact — counter-intuitive verified truth that flips assumptions)
3. "deep_emotional_stakes" (Deep Emotional Stakes — intimate sacrifice, loss, wonder, or quiet awe)

Score each angle 0.0-10.0 on: hook_potency, twist_potential, sensory_richness, emotional_resonance, factual_grounding.
Pick the single strongest winner, lock Style DNA (visual_seed={visual_seed}, palette, lighting, camera_grammar, pacing, rules),
lock Character Consistency (id, archetype, outfit, defining_features, voice_tone, world_rules),
and write a rich, cinematic Master Prompt ready to drive a 4-stage Writer's Room.

Return JSON:
{{
  "angles": [
    {{
      "id": "psychological_mystery|shocking_reality|deep_emotional_stakes",
      "title": "short compelling angle title",
      "hook_line": "0-second In Medias Res hook",
      "core_twist": "the unforgettable reveal",
      "rationale": "why this angle grips viewers",
      "scores": {{
        "hook_potency": 9.4,
        "twist_potential": 9.6,
        "sensory_richness": 9.3,
        "emotional_resonance": 9.5,
        "factual_grounding": 9.5
      }},
      "total_score": 9.46
    }}
  ],
  "winner_id": "id of strongest angle",
  "style_dna": {{
    "visual_seed": {visual_seed},
    "palette": ["#0b1020", "#22d3ee", "#f59e0b", "#f8fafc"],
    "lighting": "cinematic lighting signature",
    "camera_grammar": "lens, movement, transitions",
    "pacing": "0s hook, 10s escalating micro-cliffhangers",
    "narrative_rules": ["Show, don't tell", "5-sense immersion", "Zero AI clichés"]
  }},
  "character_lock": {{
    "character_id": "snake_case_id",
    "archetype": "concise role",
    "outfit": "locked clothing & colors",
    "defining_features": "consistent visual anchors",
    "voice_tone": "delivery cadence and warmth",
    "world_rules": ["consistent physical/visual law"]
  }},
  "master_prompt": "Full rich multi-sentence cinematic Master Prompt locking angle, Style DNA, Character Lock, and twist."
}}"""

        raw, model_used = self.llm.call_stage(
            "master_prompt_duel",
            self.SYSTEM_DUEL,
            user_prompt,
            use_optillm=True,
            max_tokens=4096,
            temperature=0.8,
            json_mode=True,
        )
        if not isinstance(raw, dict):
            raise ValueError("MasterPromptCrafter: model did not return a JSON object")

        angles = self._normalize_angles(raw.get("angles") or [], clean_topic)
        winner_id = str(raw.get("winner_id") or "").strip().lower()
        winner = next((a for a in angles if a["id"] == winner_id), None)
        if winner is None:
            winner = max(angles, key=lambda a: a["total_score"])

        dna_raw = raw.get("style_dna") if isinstance(raw.get("style_dna"), dict) else {}
        style_dna = {
            "visual_seed": int(dna_raw.get("visual_seed") or visual_seed),
            "palette": [str(c) for c in (dna_raw.get("palette") or ["#05070b", "#22d3ee", "#f59e0b", "#f8fafc"])][:4],
            "lighting": str(dna_raw.get("lighting") or "high-contrast three-point chiaroscuro with practical rim light"),
            "camera_grammar": str(dna_raw.get("camera_grammar") or "35mm anamorphic dolly-zoom, micro-reveal push-ins, rack focus"),
            "pacing": str(dna_raw.get("pacing") or "0s In Medias Res hook, escalating 10s micro-cliffhangers"),
            "narrative_rules": [str(r) for r in (dna_raw.get("narrative_rules") or ["Show, don't tell", "5-sense immersion", "Zero AI clichés"])],
        }

        char_raw = raw.get("character_lock") if isinstance(raw.get("character_lock"), dict) else {}
        character_lock = {
            "character_id": re.sub(r"[^a-z0-9_]", "_", str(char_raw.get("character_id") or "lead_narrator").lower()).strip("_") or "lead_narrator",
            "archetype": str(char_raw.get("archetype") or "observant chronicler"),
            "outfit": str(char_raw.get("outfit") or "deep charcoal coat with muted brass clasp"),
            "defining_features": str(char_raw.get("defining_features") or "calm eyes, steady hands, weathered notebook"),
            "voice_tone": str(char_raw.get("voice_tone") or "intimate, deliberate, emotionally grounded"),
            "world_rules": [str(r) for r in (char_raw.get("world_rules") or ["Consistent lighting direction and props across all scenes"])],
        }

        master_prompt = str(raw.get("master_prompt") or "").strip()
        if not master_prompt:
            master_prompt = (
                f"Craft a {lang.name} cinematic story about '{clean_topic}' using the winning angle '{winner['title']}'. "
                f"Open with 0-second hook: {winner['hook_line']}. Build toward twist: {winner['core_twist']}. "
                f"Lock visual seed {style_dna['visual_seed']}, lighting ({style_dna['lighting']}), "
                f"and character {character_lock['character_id']} ({character_lock['outfit']})."
            )

        return MasterPromptResult(
            topic=clean_topic,
            language=lang.code,
            style=style,
            angles=angles,
            winner_angle=winner,
            style_dna=style_dna,
            character_lock=character_lock,
            master_prompt=master_prompt,
            research_flags=sorted(set(flags)),
            model_used=model_used,
        )

    @staticmethod
    def _normalize_angles(raw_angles: list[Any], topic: str) -> list[dict[str, Any]]:
        by_id: dict[str, dict[str, Any]] = {}
        weights = {
            "hook_potency": 0.25,
            "twist_potential": 0.25,
            "sensory_richness": 0.15,
            "emotional_resonance": 0.20,
            "factual_grounding": 0.15,
        }
        for item in raw_angles:
            if not isinstance(item, dict):
                continue
            aid = str(item.get("id") or "").strip().lower()
            if aid not in ANGLE_TYPES:
                continue
            scores_raw = item.get("scores") if isinstance(item.get("scores"), dict) else {}
            scores = {k: _clamp_score(scores_raw.get(k), 7.5) for k in weights}
            computed = round(sum(scores[k] * w for k, w in weights.items()), 2)
            by_id[aid] = {
                "id": aid,
                "title": str(item.get("title") or aid.replace("_", " ").title())[:120],
                "hook_line": str(item.get("hook_line") or "")[:240],
                "core_twist": str(item.get("core_twist") or "")[:300],
                "rationale": str(item.get("rationale") or "")[:400],
                "scores": scores,
                "total_score": _clamp_score(item.get("total_score"), computed) if item.get("total_score") is not None else computed,
            }

        out: list[dict[str, Any]] = []
        for aid in ANGLE_TYPES:
            if aid in by_id:
                out.append(by_id[aid])
            else:
                out.append({
                    "id": aid,
                    "title": f"{aid.replace('_', ' ').title()}: {topic[:40]}",
                    "hook_line": "",
                    "core_twist": "",
                    "rationale": "Synthesized fallback angle slot.",
                    "scores": {k: 7.0 for k in weights},
                    "total_score": 7.0,
                })
        return out


# ---------------------------------------------------------------------------
# Full 4-Stage Story Writer's Room (Architect -> Storyteller -> Critic -> Editor)
# ---------------------------------------------------------------------------
class StoryWritersRoom:
    """Dedicated 4-stage heavy-model creative pipeline outputting script_validator-compliant JSON."""

    def __init__(
        self,
        llm: BrainLLMClient,
        memory_sync: BrainMemorySync | None = None,
        *,
        quality_threshold: float = QUALITY_THRESHOLD,
        max_rewrites: int = 2,
    ):
        self.llm = llm
        self.memory_sync = memory_sync
        self.quality_threshold = float(quality_threshold)
        self.max_rewrites = max(0, int(max_rewrites))

    def write(
        self,
        master: MasterPromptResult,
        *,
        n_scenes: int = 5,
        wmin: int = 60,
        wmax: int = 180,
        loop: bool = False,
        research: dict[str, Any] | None = None,
        hook_max: int = 14,
    ) -> dict[str, Any]:
        lang = languages.get(master.language)
        facts = (research or {}).get("facts") or []
        trace: list[dict[str, Any]] = []

        # ---- Stage 1: Architect (OptILLM Deep Plot & Twist Reasoning)
        blueprint, arch_model = self.llm.call_stage(
            "architect",
            (
                "You are the ARCHITECT in a 4-stage Story Writer's Room. "
                "Design an In Medias Res 0-second hook, escalating 10-second micro-cliffhangers, "
                "and an unforgettable master twist. Return ONLY valid JSON."
            ),
            f"""MASTER PROMPT: {master.master_prompt}
WINNING ANGLE: {json.dumps(master.winner_angle, ensure_ascii=False)}
STYLE DNA: {json.dumps(master.style_dna, ensure_ascii=False)}
CHARACTER LOCK: {json.dumps(master.character_lock, ensure_ascii=False)}
VERIFIED FACTS: {json.dumps(facts[:8], ensure_ascii=False)}
SCENE COUNT: {n_scenes} | LANGUAGE: {lang.name} ({lang.code})

Return JSON:
{{
  "zero_second_hook": "In Medias Res opening moment",
  "beats": [{{"scene": 1, "purpose": "hook|escalation|twist|payoff", "cliffhanger_10s": "what keeps viewers locked"}}],
  "master_twist": "the core revelation",
  "emotional_arc": "opening emotion -> peak -> lingering afterimage"
}}""",
            use_optillm=True,
            max_tokens=3072,
            temperature=0.8,
            json_mode=True,
        )
        trace.append({"stage": "architect", "model": arch_model})

        # ---- Stage 2 & 3: Storyteller <-> Critic (Plot-Hole Hunter rewrite loop)
        feedback = ""
        draft: Any = None
        audit: dict[str, Any] = {"score": 0.0, "passed": False, "plot_holes": [], "rewrite_instructions": ""}
        rewrite_rounds = 0

        for attempt in range(self.max_rewrites + 1):
            rewrite_note = ""
            if feedback:
                rewrite_note = f"\n\nTARGETED REWRITE REQUIRED (CRITIC AUDIT FAILED < {self.quality_threshold}/10):\n{feedback}\nFix EVERY defect while keeping 5-sense vividness and Character Lock intact."

            draft, st_model = self.llm.call_stage(
                "storyteller",
                (
                    f"You are the STORYTELLER in a 4-stage {lang.name} Writer's Room. "
                    "Write vivid 5-Sense Cinematic Narration (sight, sound, smell, touch, taste) using strict 'Show, Don't Tell' "
                    "with ZERO AI clichés. Every scene needs a detailed English visual prompt locked to Style DNA & Character Lock. "
                    "Write spoken numbers as words (NO digits in narration). Return ONLY valid JSON."
                ),
                f"""MASTER PROMPT: {master.master_prompt}
ARCHITECT BLUEPRINT: {json.dumps(blueprint, ensure_ascii=False)}
STYLE DNA: {json.dumps(master.style_dna, ensure_ascii=False)}
CHARACTER LOCK: {json.dumps(master.character_lock, ensure_ascii=False)}
VERIFIED FACTS: {json.dumps(facts[:8], ensure_ascii=False)}
REQUIREMENTS: Exactly {n_scenes} scenes, {wmin}-{wmax} total words in {lang.name}. Hook sentence <= {min(hook_max, 10)} words.
{"SEAMLESS LOOP: the final sentence MUST reuse a key content word (4+ letters) from the opening hook." if loop else ""}
{rewrite_note}

Return JSON:
{{
  "hook": "exact first spoken sentence",
  "title": "compelling title max 70 chars",
  "description": "2-3 sentence summary",
  "tags": ["8 short tags"],
  "thumbText": "max 24 chars",
  "scenes": [
    {{
      "narration": "5-sense cinematic spoken text in {lang.name}, NO digits",
      "keywords": ["1-3 exact words from narration"],
      "show": "rich English cinematic visual prompt respecting Style DNA & Character Lock",
      "numbers": []
    }}
  ]
}}""",
                use_optillm=False,
                max_tokens=4096,
                temperature=0.82,
                json_mode=True,
            )
            trace.append({"stage": "storyteller", "attempt": attempt + 1, "model": st_model})

            cliches_found = _detect_cliches(json.dumps(draft, ensure_ascii=False))
            crit_raw, cr_model = self.llm.call_stage(
                "critic",
                (
                    "You are the CRITIC (Plot-Hole Hunter) in a 4-stage Story Writer's Room. "
                    "Audit logic, plot holes, pacing, 5-sense vividness, AI clichés, and emotional impact ruthlessly. "
                    "Only award >= 9.5 when the script is genuinely world-class. Return ONLY valid JSON."
                ),
                f"""TOPIC: {master.topic}
BLUEPRINT: {json.dumps(blueprint, ensure_ascii=False)}
CHARACTER LOCK: {json.dumps(master.character_lock, ensure_ascii=False)}
DRAFT SCRIPT: {json.dumps(draft, ensure_ascii=False)}
AUTO-DETECTED CLICHES: {json.dumps(cliches_found, ensure_ascii=False)}

Return JSON:
{{
  "score": 9.6,
  "logic_score": 9.6,
  "pacing_score": 9.5,
  "emotional_score": 9.7,
  "cliches_found": [],
  "plot_holes": [],
  "rewrite_instructions": "specific concrete fixes if score < {self.quality_threshold}"
}}""",
                use_optillm=True,
                max_tokens=2048,
                temperature=0.2,
                json_mode=True,
            )
            score = _clamp_score(crit_raw.get("score") if isinstance(crit_raw, dict) else 0.0, 0.0)
            if cliches_found:
                score = min(score, 8.9)
            plot_holes = list(crit_raw.get("plot_holes") or []) if isinstance(crit_raw, dict) else []
            rewrite_instructions = str(crit_raw.get("rewrite_instructions") or "") if isinstance(crit_raw, dict) else ""
            passed = score >= self.quality_threshold and not plot_holes and not cliches_found
            audit = {
                "score": score,
                "passed": passed,
                "plot_holes": plot_holes,
                "cliches_found": cliches_found,
                "rewrite_instructions": rewrite_instructions,
            }
            trace.append({"stage": "critic", "attempt": attempt + 1, "model": cr_model, "score": score, "passed": passed})
            if passed:
                break
            if attempt < self.max_rewrites:
                rewrite_rounds += 1
                feedback = json.dumps(audit, ensure_ascii=False)

        # ---- Stage 4: Editor (Final Polish & script_validator Compliance)
        edited, ed_model = self.llm.call_stage(
            "editor",
            (
                f"You are the EDITOR in a 4-stage {lang.name} Writer's Room. "
                "Polish prose to perfection, eliminate every cliché and digit from narration, "
                "preserve all 5-sense imagery and Character Lock visual prompts, and return ONLY "
                "clean JSON matching MICROFLOW's script_validator schema."
            ),
            f"""CRAFTED DRAFT: {json.dumps(draft, ensure_ascii=False)}
CRITIC AUDIT: {json.dumps(audit, ensure_ascii=False)}
CONSTRAINTS:
- Exactly {n_scenes} scenes
- Total narration words between {wmin} and {wmax}
- Language: {lang.name} ({lang.code})
- NO digits anywhere in narration (write numbers as {lang.name} words)
- First sentence hook <= {min(hook_max, 10)} words, no banned greeting openers
- Must include non-empty title, description, thumbText, tags, and per-scene show & keywords
{"- SEAMLESS LOOP: final sentence must reuse a key word (4+ letters) from the opening hook." if loop else ""}

Return ONLY the final JSON object.""",
            use_optillm=False,
            max_tokens=4096,
            temperature=0.35,
            json_mode=True,
        )
        trace.append({"stage": "editor", "model": ed_model})

        validator = script_validator(n_scenes, wmin, wmax, lang, hook_max=hook_max, loop=loop)
        validated = validator(edited)

        if self.memory_sync and audit["score"] >= self.quality_threshold:
            self.memory_sync.record_win(
                style=master.style,
                topic=master.topic,
                winning_angle=master.winner_angle["id"],
                style_dna=master.style_dna,
                character_lock=master.character_lock,
                score=audit["score"],
                hook=validated.get("hook", ""),
            )
            self.memory_sync.publish()

        return {
            "script": validated,
            "brain_meta": {
                "winner_angle": master.winner_angle,
                "style_dna": master.style_dna,
                "character_lock": master.character_lock,
                "master_prompt": master.master_prompt,
                "audit": audit,
                "rewrite_rounds": rewrite_rounds,
                "stages_trace": trace,
                "research_flags": master.research_flags,
            },
        }


# ---------------------------------------------------------------------------
# All-in-One Creative Brain Facade
# ---------------------------------------------------------------------------
class CreativeBrain:
    """Orchestrates Live Research + Master Prompt Crafter + 4-Stage Writer's Room + Memory Sync."""

    def __init__(
        self,
        *,
        work_dir: Path | None = None,
        llm: BrainLLMClient | None = None,
        researcher: Crawl4AIResearcher | None = None,
        cache: RedisSessionCache | None = None,
        memory_sync: BrainMemorySync | None = None,
        quality_threshold: float = QUALITY_THRESHOLD,
        max_rewrites: int = 2,
    ):
        self.work_dir = Path(work_dir or env("ENGINE_BRAIN_WORK_DIR", "/tmp/microflow_brain"))
        self.cache = cache or RedisSessionCache()
        self.researcher = researcher or Crawl4AIResearcher(cache=self.cache)
        self.llm = llm or BrainLLMClient()
        self.memory_sync = memory_sync or BrainMemorySync(self.work_dir)
        self.crafter = MasterPromptCrafter(self.llm, memory_sync=self.memory_sync)
        self.writers_room = StoryWritersRoom(
            self.llm,
            memory_sync=self.memory_sync,
            quality_threshold=quality_threshold,
            max_rewrites=max_rewrites,
        )

    def craft_master_prompt(
        self,
        topic: str,
        *,
        style: str = "zack_3d",
        lang_code: str = "bn",
        urls: list[str] | None = None,
        seed_facts: list[dict[str, Any]] | None = None,
        character_hint: str = "",
    ) -> dict[str, Any]:
        research = self.researcher.research(topic, urls=urls, seed_facts=seed_facts)
        res = self.crafter.craft(topic, style=style, lang_code=lang_code, research=research, character_hint=character_hint)
        out = res.to_dict()
        out["research"] = research
        return out

    def write_story(
        self,
        topic: str,
        *,
        style: str = "zack_3d",
        lang_code: str = "bn",
        n_scenes: int = 5,
        wmin: int = 60,
        wmax: int = 180,
        loop: bool = False,
        hook_max: int = 14,
        urls: list[str] | None = None,
        seed_facts: list[dict[str, Any]] | None = None,
        character_hint: str = "",
    ) -> dict[str, Any]:
        research = self.researcher.research(topic, urls=urls, seed_facts=seed_facts)
        master = self.crafter.craft(topic, style=style, lang_code=lang_code, research=research, character_hint=character_hint)
        return self.writers_room.write(
            master,
            n_scenes=n_scenes,
            wmin=wmin,
            wmax=wmax,
            loop=loop,
            research=research,
            hook_max=hook_max,
        )


# ---------------------------------------------------------------------------
# OpenAI-Compatible HTTP Bridge (:8090/v1)
# ---------------------------------------------------------------------------
def _extract_request_payload(body: dict[str, Any]) -> dict[str, Any]:
    """Accept either structured metadata fields or a JSON/plain-text user message."""
    messages = body.get("messages") or []
    user_text = ""
    for m in reversed(messages):
        if isinstance(m, dict) and m.get("role") == "user":
            user_text = str(m.get("content") or "")
            break
    parsed: dict[str, Any] = {}
    if user_text.strip().startswith("{"):
        try:
            obj = parse_json_loose(user_text)
            if isinstance(obj, dict):
                parsed = obj
        except ValueError:
            parsed = {}
    meta = body.get("metadata") if isinstance(body.get("metadata"), dict) else {}
    merged = {**parsed, **meta}
    topic = str(merged.get("topic") or user_text or "").strip()
    return {
        "topic": topic,
        "style": str(merged.get("style") or "zack_3d"),
        "lang_code": str(merged.get("language") or merged.get("lang_code") or "bn"),
        "n_scenes": int(merged.get("n_scenes") or merged.get("scenes") or 5),
        "wmin": int(merged.get("wmin") or 60),
        "wmax": int(merged.get("wmax") or 180),
        "loop": bool(merged.get("loop", False)),
        "hook_max": int(merged.get("hook_max") or 14),
        "urls": list(merged.get("urls") or []),
        "seed_facts": list(merged.get("facts") or merged.get("seed_facts") or []),
        "character_hint": str(merged.get("character_hint") or ""),
    }


def _make_handler(brain: CreativeBrain):
    class BrainHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            log("brain-http", fmt % args)

        def _send_json(self, code: int, obj: dict[str, Any]) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0].rstrip("/")
            if path in ("/health", "/v1/health"):
                return self._send_json(200, {
                    "ok": True,
                    "service": "microflow-creative-brain",
                    "models": list(SUPPORTED_MODELS),
                    "gateway": config.gateway_base(),
                    "optillm": config.optillm_url(),
                    "crawl4ai": config.crawl4ai_url(),
                    "redis_alive": brain.cache.redis_alive,
                    "releases_enabled": brain.memory_sync.releases.enabled,
                })
            if path == "/v1/models":
                return self._send_json(200, {
                    "object": "list",
                    "data": [
                        {"id": mid, "object": "model", "owned_by": "microflow-creative-brain"}
                        for mid in SUPPORTED_MODELS
                    ],
                })
            return self._send_json(404, {"error": {"message": f"not found: {path}"}})

        def do_POST(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0].rstrip("/")
            if path != "/v1/chat/completions":
                return self._send_json(404, {"error": {"message": f"not found: {path}"}})
            try:
                length = int(self.headers.get("Content-Length") or "0")
                body = json.loads(self.rfile.read(length).decode("utf-8"))
            except (ValueError, json.JSONDecodeError) as e:
                return self._send_json(400, {"error": {"message": f"invalid JSON body: {e}"}})

            model = str(body.get("model") or MODEL_STORY_BRAIN).strip()
            if model not in SUPPORTED_MODELS:
                return self._send_json(400, {"error": {"message": f"unsupported model '{model}'; choose from {SUPPORTED_MODELS}"}})

            req = _extract_request_payload(body)
            if not req["topic"]:
                return self._send_json(400, {"error": {"message": "topic is required in user message or metadata"}})

            try:
                if model == MODEL_PROMPT_CRAFTER:
                    payload = brain.craft_master_prompt(
                        req["topic"],
                        style=req["style"],
                        lang_code=req["lang_code"],
                        urls=req["urls"],
                        seed_facts=req["seed_facts"],
                        character_hint=req["character_hint"],
                    )
                    content_str = json.dumps(payload, ensure_ascii=False)
                else:
                    result = brain.write_story(
                        req["topic"],
                        style=req["style"],
                        lang_code=req["lang_code"],
                        n_scenes=req["n_scenes"],
                        wmin=req["wmin"],
                        wmax=req["wmax"],
                        loop=req["loop"],
                        hook_max=req["hook_max"],
                        urls=req["urls"],
                        seed_facts=req["seed_facts"],
                        character_hint=req["character_hint"],
                    )
                    # Content is strictly script_validator-compatible JSON; brain_meta rides alongside.
                    content_str = json.dumps(result["script"], ensure_ascii=False)
                    payload = result

                return self._send_json(200, {
                    "id": f"chatcmpl-mfbrain-{int(time.time() * 1000)}",
                    "object": "chat.completion",
                    "created": int(time.time()),
                    "model": model,
                    "choices": [{
                        "index": 0,
                        "message": {"role": "assistant", "content": content_str},
                        "finish_reason": "stop",
                    }],
                    "brain_meta": payload.get("brain_meta") if model == MODEL_STORY_BRAIN else None,
                    "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
                })
            except ValueError as e:
                return self._send_json(422, {"error": {"message": redact(str(e))}})
            except PipelineError as e:
                return self._send_json(502, {"error": {"message": redact(str(e))}})

    return BrainHandler


def create_brain_server(
    host: str = "127.0.0.1",
    port: int = 8090,
    brain: CreativeBrain | None = None,
) -> ThreadingHTTPServer:
    """Create (without blocking) the OpenAI-compatible :8090/v1 Creative Brain HTTP bridge."""
    instance = brain or CreativeBrain()
    return ThreadingHTTPServer((host, int(port)), _make_handler(instance))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MICROFLOW FreeLLMAPI All-in-One Creative Brain (:8090/v1)")
    parser.add_argument("--host", default=env("ENGINE_BRAIN_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=env_int("ENGINE_BRAIN_PORT", 8090))
    args = parser.parse_args(argv)
    brain = CreativeBrain()
    brain.memory_sync.restore()
    srv = create_brain_server(args.host, args.port, brain)
    log("brain", f"listening on http://{args.host}:{args.port}/v1 (models: {', '.join(SUPPORTED_MODELS)})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
