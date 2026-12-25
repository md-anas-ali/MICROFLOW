"""Validators of model answers. A ValueError is sent back to the model as a repair instruction."""
from __future__ import annotations

import re
import unicodedata

from ..languages import Language
from .direction import _name

HEX = re.compile(r"^#[0-9a-fA-F]{6}$")

_SENT = re.compile(r"(?<=[।?!.؟۔])\s+")


def _fit_scene_count(sc: list, n: int) -> list:
    """Small models often return n-1 or n+1 scenes. Merge the two shortest neighbours / split the longest scene
    instead of throwing a whole (expensive) answer away."""
    sc = [dict(s) for s in sc if isinstance(s, dict) and str(s.get("narration", "")).strip()]
    while len(sc) > n >= 1:
        i = min(range(len(sc) - 1), key=lambda k: len(str(sc[k]["narration"]).split()) + len(str(sc[k + 1]["narration"]).split()))
        a, b = sc[i], sc.pop(i + 1)
        a["narration"] = (str(a["narration"]).strip() + " " + str(b["narration"]).strip()).strip()
        a["keywords"] = list(a.get("keywords") or []) + list(b.get("keywords") or [])
        a["show"] = (str(a.get("show") or "") + "; " + str(b.get("show") or "")).strip("; ")
        a["numbers"] = list(a.get("numbers") or []) or list(b.get("numbers") or [])
    while 0 < len(sc) < n:
        i = max(range(len(sc)), key=lambda k: len(_SENT.split(str(sc[k]["narration"]).strip())))
        parts = _SENT.split(str(sc[i]["narration"]).strip())
        if len(parts) < 2:
            break
        cut = len(parts) // 2
        a, b = dict(sc[i]), dict(sc[i])
        a["narration"], b["narration"] = " ".join(parts[:cut]), " ".join(parts[cut:])
        b["numbers"] = []
        sc[i:i + 1] = [a, b]
    return sc


_STOP = {"this", "that", "with", "from", "have", "what", "your", "their", "there", "which", "about", "into", "than", "then", "when", "does", "been", "just", "only", "every"}


def words_of(text: str) -> list[str]:
    """Words of ANY script. `re` \\w+ stops at combining marks (Bangla/Hindi/Tamil vowel signs and the virama), which cut every Bangla word into 1-2 letter
    fragments and made the seamless-loop check fail for every Bangla script. Letters, digits AND marks belong to a word."""
    out, cur = [], []
    for ch in text:
        if ch.isalnum() or unicodedata.category(ch).startswith("M"):
            cur.append(ch)
        elif cur:
            out.append("".join(cur))
            cur = []
    if cur:
        out.append("".join(cur))
    return out


def loop_ok(hook: str, last: str) -> bool:
    """Seamless-loop check: the final sentence must reuse a content word (stem of 4+ letters) of the opening hook, so that
    'last line + hook' reads as one continuous thought when the Short restarts."""
    toks = lambda t: [w for w in words_of(t.lower()) if len(w) >= 4 and w not in _STOP]      # noqa: E731
    stems = {w[:4] for w in toks(hook)}
    return bool(stems & {w[:4] for w in toks(last)})


def script_validator(n: int, wmin: int, wmax: int, lang: Language, hook_max: int = 14, loop: bool = False):
    def v(o):
        if not isinstance(o, dict):
            raise ValueError("not an object")
        sc = o.get("scenes")
        if isinstance(sc, list):
            sc = o["scenes"] = _fit_scene_count(sc, n)
        if not isinstance(sc, list) or len(sc) != n:
            got = len(sc) if isinstance(sc, list) else 0
            raise ValueError(f"need exactly {n} scenes in the \"scenes\" array (you gave {got}); every scene needs its own multi-sentence narration")
        words = 0
        for i, s in enumerate(sc):
            t = str(s.get("narration", "")).strip()
            if not t or not lang.matches(t):
                raise ValueError(f"scene {i + 1}: narration missing or not written in {lang.name}")
            if not t.rstrip("\"'”’)»").endswith(("।", "?", "!", ".", "…", "؟", "۔", "。", "？", "！")):
                raise ValueError(f"scene {i + 1}: the narration stops mid-sentence; finish the sentence and end it with punctuation")
            if re.search(r"\d", t):
                raise ValueError(f"scene {i + 1}: digits in spoken text (write numbers as {lang.name} words)")
            s["narration"], s["show"] = t, str(s.get("show") or "")[:400]
            s["keywords"] = [k for k in (str(x).strip() for x in (s.get("keywords") or [])) if k and k in t][:3]
            s["numbers"] = [{"value": x["value"], "label": str(x.get("label") or "")[:26]} for x in (s.get("numbers") or [])[:1]
                            if isinstance(x, dict) and isinstance(x.get("value"), (int, float)) and not isinstance(x.get("value"), bool) and x["value"] >= 0]
            words += len(t.split())
        if not wmin <= words <= wmax:
            raise ValueError(f"total words {words} outside {wmin}-{wmax}")
        first = re.split(r"(?<=[।?!.؟۔])\s+|\.\.\.\s*", sc[0]["narration"])[0].strip()
        if len(first.split()) > hook_max:
            raise ValueError(f"the FIRST SENTENCE has {len(first.split())} words: make it a hook of at most {min(hook_max, 10)} words (about 2 seconds)")
        if any(first.lower().startswith(b) for b in lang.banned_openers):
            raise ValueError("the script starts with a greeting/intro: start with a surprising picture or question")
        if loop:
            last = [x for x in re.split(r"(?<=[।?!.؟۔])\s+|\.\.\.\s*", sc[-1]["narration"].strip()) if x.strip()][-1]
            if not loop_ok(first, last):
                raise ValueError("SEAMLESS LOOP: the LAST sentence must reuse the key word / phrase of the opening hook and end open, so that "
                                 f"'last sentence + hook' reads as one thought. Hook: \"{first}\". Last sentence now: \"{last}\"")
        for k in ("title", "description", "thumbText"):
            if not str(o.get(k, "")).strip():
                raise ValueError(f"missing {k}")
        o["hook"], o["title"], o["thumbText"] = first, str(o["title"]).strip()[:95], str(o["thumbText"]).strip()[:30]
        o["tags"] = [str(t) for t in (o.get("tags") or [])][:12]
        return o
    return v


def bible_validator(n: int, base: dict):
    def v(o):
        if not isinstance(o, dict) or not isinstance(o.get("parts"), list) or len(o["parts"]) < 3:
            raise ValueError("need at least 3 parts")
        st = o.get("style") if isinstance(o.get("style"), dict) else {}
        pal = dict(base)
        pal.update({k: x for k, x in (st.get("palette") or {}).items() if k in ("bg", "accent", "accent2", "ink") and isinstance(x, str) and HEX.match(x)})
        o["style"] = {"palette": pal, "mood": str(st.get("mood", ""))[:140]}
        o["parts"] = [{"name": _name(p.get("name")) or f"part{j}", "what": str(p.get("what", ""))[:140], "size": str(p.get("size", ""))[:40],
                       "color": p.get("color") if HEX.match(str(p.get("color", ""))) else "#445566", "material": str(p.get("material", "metal"))[:12]}
                      for j, p in enumerate(o["parts"][:9]) if isinstance(p, dict)]
        sc = [x for x in (o.get("scenes") or []) if isinstance(x, dict)][:n]
        o["scenes"] = sc + [{"focus": "", "shot": "overview"}] * (n - len(sc))
        o["subject"] = str(o.get("subject", ""))[:200]
        return o
    return v


def research_validator(o):
    if not isinstance(o, dict) or len([x for x in o.get("facts", []) if isinstance(x, dict)]) < 3:
        raise ValueError("need at least 3 facts")


def style_validator(o):
    from .styles import STYLES
    if not isinstance(o, dict) or str(o.get("style", "")).lower() not in STYLES:
        raise ValueError("style must be one of " + "|".join(STYLES))
    return o


def thumbnail_validator(n: int, lang: Language):
    def v(o):
        if not isinstance(o, dict) or not lang.matches(str(o.get("headline", ""))):
            raise ValueError(f"headline must be written in {lang.name}")
        try:
            scene, moment = int(o.get("scene", 1)) - 1, float(o.get("moment", 0.5))
        except (TypeError, ValueError):
            raise ValueError("scene and moment must be numbers") from None
        return {"headline": str(o["headline"]).strip()[:30], "scene": max(0, min(n - 1, scene)), "moment": max(0.1, min(0.9, moment)),
                "side": "right" if o.get("side") == "right" else "left", "accent": o["accent"] if HEX.match(str(o.get("accent", ""))) else None}
    return v
