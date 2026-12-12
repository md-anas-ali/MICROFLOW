"""Shared helpers: logging with secret redaction, env access, HTTP, run budget."""
from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

SECRET_HINTS = ("KEY", "TOKEN", "SECRET", "PASS", "CRED", "AUTH", "PRIVATE", "BUNDLE")
_secret_values: set[str] = set()
_T0 = time.time()


def env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def truthy(name: str, default: bool = False) -> bool:
    v = os.environ.get(name)
    return default if v is None or v == "" else v.strip().lower() in ("1", "true", "yes", "on")


def env_int(name: str, default: int) -> int:
    try:
        return int(env(name, str(default)))
    except ValueError:
        return default


# ------------------------------------------------------------ multi-key pool ----
# One secret may hold SEVERAL keys, separated by comma, semicolon, space or newline:
#     GEMINI_API_KEY = key1,key2,key3
# Keys are used in rotation. A key that is rejected (401/402/403, or 400 "API key not valid") is dropped for the rest
# of the run; a key that is rate-limited (429) or hits a server error (5xx) rests for a while, then comes back.
_KEY_DEAD: set[str] = set()
_KEY_COOL: dict[str, float] = {}
_KEY_STRIKES: dict[str, int] = {}
_KEY_RR: dict[str, int] = {}


def split_keys(raw: str) -> list[str]:
    """'k1, k2\nk3' -> ['k1','k2','k3'] (order kept, duplicates and quotes removed)."""
    out: list[str] = []
    for k in re.split(r"[,;\s]+", raw or ""):
        k = k.strip().strip("\"'")
        if k and k not in out:
            out.append(k)
    return out


def _kid(key: str, scope: str = "") -> str:
    return f"{scope}\x00{key}" if scope else key


# `scope` = a model id. A rate limit (429) or a server error (5xx) is remembered per (key, model): Gemini, Groq and Cerebras
# count their free-tier limits per model, so gemini-2.5-flash being busy must not also lock gemini-2.5-flash-lite.
# A rejected key (401/402/403) is dead for every model.
def key_wait(name: str, scope: str = "") -> float:
    """Seconds until a key of env var `name` may be used for `scope` (0 = usable now, inf = every key is dead)."""
    now = time.time()
    waits = [max(0.0, _KEY_COOL.get(_kid(k, scope), 0) - now) for k in split_keys(os.environ.get(name, "")) if k not in _KEY_DEAD]
    return min(waits) if waits else float("inf")


def has_usable_key(name: str, scope: str = "") -> bool:
    return key_wait(name, scope) <= 0


def usable_keys(name: str, scope: str = "") -> list[str]:
    """Keys of env var `name` that may be used right now, rotated so that load is spread across them."""
    now = time.time()
    ok = [k for k in split_keys(os.environ.get(name, "")) if k not in _KEY_DEAD and _KEY_COOL.get(_kid(k, scope), 0) <= now]
    if len(ok) > 1:
        i = _KEY_RR.get(name, 0) % len(ok)
        _KEY_RR[name] = i + 1
        ok = ok[i:] + ok[:i]
    return ok


def key_failed(key: str, code: int, scope: str = "") -> None:
    if code in (401, 402, 403):
        _KEY_DEAD.add(key)
    elif code == 429 or code >= 500:
        kid = _kid(key, scope)
        n = _KEY_STRIKES.get(kid, 0) + 1
        _KEY_STRIKES[kid] = n
        _KEY_COOL[kid] = time.time() + min(30 * 2 ** (n - 1), 1800)   # 30 s, 1, 2, 4 ... max 30 minutes


def key_ok(key: str, scope: str = "") -> None:
    _KEY_STRIKES.pop(_kid(key, scope), None)


def with_keys(name: str, fn, scope: str = ""):
    """Call fn(key) with each usable key of env var `name` until one works.
    HTTP 401/402/403/429/5xx (and Gemini's 400 'API key not valid') move on to the next key; any other error is raised.
    When every key failed, the last HTTPError is raised so existing `except HTTPError` handlers keep working."""
    last: Exception | None = None
    for key in usable_keys(name, scope):
        try:
            res = fn(key)
            key_ok(key, scope)
            return res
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
                key_failed(key, e.code, scope)
                last = e
                continue
            raise
    if last is not None:
        raise last
    raise PipelineError(f"no usable key left in {name} (all rejected or resting)")


def register_secrets_from_env() -> int:
    """Remember every secret-looking env value so log() can scrub it (values are never printed)."""
    n = 0
    for k, v in os.environ.items():
        if v and len(v) >= 8 and any(h in k.upper() for h in SECRET_HINTS):
            add_secret(v)
            n += 1
    return n


def add_secret(v: str) -> None:
    if v and len(v) >= 8:
        _secret_values.add(v)
        if not v.lstrip().startswith(("{", "[")):          # multi-key value: mask each key on its own too
            for k in split_keys(v):
                if len(k) >= 8:
                    _secret_values.add(k)


def redact(text) -> str:
    s = str(text)
    for v in sorted(_secret_values, key=len, reverse=True):
        s = s.replace(v, "***")
    # key-in-URL and bearer patterns, even for values we never registered
    s = re.sub(r"([?&](?:key|api_key|token|access_token)=)[^&\s\"']+", r"\1***", s)
    s = re.sub(r"(Bearer\s+)[A-Za-z0-9._\-]{12,}", r"\1***", s, flags=re.I)
    s = re.sub(r"\b(AIza[0-9A-Za-z_\-]{20,}|sk-[A-Za-z0-9_\-]{16,}|gsk_[A-Za-z0-9]{16,}|hf_[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{16,})", "***", s)
    return s


def log(stage: str, msg: str) -> None:
    print(f"[{time.time() - _T0:7.1f}s] [{stage}] {redact(msg)}", file=sys.stderr, flush=True)


class PipelineError(RuntimeError):
    pass


def http_json(url, *, method="GET", headers=None, body=None, timeout=120, total_timeout=None):
    """JSON over HTTP. `timeout` is the socket timeout; `total_timeout` (default = timeout) is a hard wall-clock limit for the
    WHOLE answer, so a server that drips bytes slowly can never keep a job waiting past it."""
    data = None
    h = {"User-Agent": "microflow-engine/1.0", **(headers or {})}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        h.setdefault("Content-Type", "application/json")
    cap = float(total_timeout or timeout)
    t0 = time.monotonic()
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    chunks: list[bytes] = []
    with urllib.request.urlopen(req, timeout=min(float(timeout), cap)) as r:
        while True:
            if time.monotonic() - t0 > cap:
                raise TimeoutError(f"no complete answer within {cap:.0f}s")
            part = r.read1(65536) if hasattr(r, "read1") else r.read(4096)     # returns as soon as ANY bytes arrive, so the deadline is checked often
            if not part:
                break
            chunks.append(part)
    return json.loads(b"".join(chunks).decode("utf-8", "replace"))


def http_bytes(url, *, method="GET", headers=None, body=None, timeout=180) -> bytes:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    h = {"User-Agent": "microflow-engine/1.0", **(headers or {})}
    if body is not None:
        h.setdefault("Content-Type", "application/json")
    with urllib.request.urlopen(urllib.request.Request(url, data=data, method=method, headers=h), timeout=timeout) as r:
        return r.read()


def _repair_json(t: str) -> str:
    """Typical model slips: an unescaped " inside a Bangla sentence (a quote that is not followed by , } ] or : cannot end a string)
    and a trailing comma. The stray quote becomes a typographic quote."""
    out, i, in_str = [], 0, False
    while i < len(t):
        c = t[i]
        if in_str:
            if c == "\\":
                out.append(t[i:i + 2]); i += 2
                continue
            if c == '"':
                j = i + 1
                while j < len(t) and t[j] in " \t\r\n":
                    j += 1
                if (t[j] if j < len(t) else "") in (",", "}", "]", ":", ""):
                    in_str = False; out.append(c)
                else:
                    out.append("\u201d")
            else:
                out.append(c)
        else:
            if c == '"':
                in_str = True
            out.append(c)
        i += 1
    return re.sub(r",(\s*[}\]])", r"\1", "".join(out))


def parse_json_loose(text: str):
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", str(text).strip())
    m = re.search(r"[\[{].*[\]}]", t, re.S)
    body = m.group(0) if m else t
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        try:
            return json.loads(body, strict=False)                         # raw newlines / tabs inside strings
        except json.JSONDecodeError:
            return json.loads(_repair_json(body), strict=False)


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
