"""What the engine learns from every run: lessons (what went wrong and how it was fixed), proven scene recipes and render facts.

Safety: nothing stored here is ever executed. Lessons and recipes only become part of a PROMPT; whatever the model then
writes still has to pass the same sandbox lint, Blender run and quality checks as any other code."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from ..core import redact

MIN_RECIPE_SCORE, MAX_RECIPES_PER_STYLE, MAX_LESSONS = 8, 8, 60


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z]{4,}", text.lower()))


class Memory:
    def __init__(self, path: Path):
        self.path = path
        self.data = {"version": 1, "runs": 0, "lessons": {}, "recipes": [], "render": {}, "research": {}, "style_dna": {}, "winning_patterns": []}
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and loaded.get("version") == 1:
                self.data.update(loaded)
        except (OSError, ValueError):
            pass

    def lesson(self, style: str, kind: str, advice: str) -> None:
        advice = redact(" ".join(str(advice).split()))[:200]
        if not advice:
            return
        item = self.data["lessons"].setdefault(f"{style}:{kind}", {"advice": advice, "count": 0})
        item.update(advice=advice, count=item["count"] + 1, run=self.data["runs"])

    def lessons_block(self, style: str) -> str:
        items = sorted((v for k, v in self.data["lessons"].items() if k.startswith(style + ":")), key=lambda v: (-v["count"], -v.get("run", 0)))[:8]
        return "" if not items else "LESSONS FROM EARLIER RUNS (avoid repeating these):\n" + "\n".join(f"- {v['advice']}" for v in items)

    def add_recipe(self, style: str, brief: str, code: str, score: int) -> None:
        if score < MIN_RECIPE_SCORE:
            return
        same = [r for r in self.data["recipes"] if r["style"] == style and r["code"] != code]
        same.append({"style": style, "brief": redact(brief)[:400], "code": redact(code)[:9000], "score": score, "run": self.data["runs"]})
        same.sort(key=lambda r: (-r["score"], -r["run"]))
        self.data["recipes"] = [r for r in self.data["recipes"] if r["style"] != style] + same[:MAX_RECIPES_PER_STYLE]

    def reference_block(self, style: str, brief: str) -> str:
        words = _tokens(brief)
        pool = [r for r in self.data["recipes"] if r["style"] == style]
        if not pool:
            return ""
        best = max(pool, key=lambda r: (len(words & _tokens(r["brief"])), r["score"]))
        return ("A PROVEN SCENE from an earlier video (reuse its techniques and level of detail, NOT its subject):\n"
                f"```python\n{best['code'][:6000]}\n```")

    # ---- web research cache (engine/browser): sourced facts only, no cookies / session data ever lands here (this file goes to a GitHub Release)
    @staticmethod
    def _topic_key(topic: str) -> str:
        return hashlib.sha1(" ".join(topic.lower().split()).encode()).hexdigest()[:16]

    def remember_research(self, topic: str, result: dict, keep: int = 20) -> None:
        facts = [{k: redact(str(f.get(k, "")))[:300] for k in ("claim", "confidence", "why_sure", "source")} for f in result.get("facts", []) if isinstance(f, dict)]
        self.data.setdefault("research", {})[self._topic_key(topic)] = {"run": self.data["runs"], "topic": redact(topic)[:120], "angle": redact(str(result.get("angle", "")))[:300],
                                                                          "facts": facts[:8], "avoid": [redact(str(x))[:120] for x in result.get("avoid", [])][:6],
                                                                          "sources": [str(u)[:200] for u in result.get("sources", [])][:6]}
        for k, _ in sorted(self.data["research"].items(), key=lambda kv: -kv[1].get("run", 0))[keep:]:
            self.data["research"].pop(k, None)

    def recall_research(self, topic: str, max_age_runs: int = 30) -> dict | None:
        hit = self.data.get("research", {}).get(self._topic_key(topic))
        if not hit or self.data["runs"] - hit.get("run", 0) > max_age_runs or len(hit.get("facts", [])) < 3:
            return None
        return {"angle": hit["angle"], "facts": hit["facts"], "avoid": hit.get("avoid", []), "sources": hit.get("sources", []), "method": "memory-cache"}


    # ---- Creative Brain persistent memory (Style DNA, Character Lock & winning patterns; synced via GitHub Releases, NO SQLite)
    def record_style_dna(self, style: str, style_dna: dict, *, character_lock: dict | None = None, score: float = 0.0) -> None:
        if score < MIN_RECIPE_SCORE:
            return
        store = self.data.setdefault("style_dna", {})
        prev = store.get(style) if isinstance(store.get(style), dict) else {}
        if float(score) >= float(prev.get("score", 0.0)):
            clean_dna = {k: (redact(str(v))[:240] if isinstance(v, str) else v) for k, v in (style_dna or {}).items()}
            entry = {"style_dna": clean_dna, "score": round(float(score), 2), "run": self.data["runs"]}
            if isinstance(character_lock, dict):
                entry["character_lock"] = {k: (redact(str(v))[:200] if isinstance(v, str) else v) for k, v in character_lock.items()}
            store[style] = entry

    def get_style_dna(self, style: str) -> dict:
        entry = (self.data.get("style_dna") or {}).get(style)
        if not isinstance(entry, dict):
            return {}
        return dict(entry.get("style_dna") or {})

    def record_winning_pattern(self, *, style: str, topic: str, angle: str, hook: str, score: float, keep: int = 20) -> None:
        if score < MIN_RECIPE_SCORE:
            return
        pats = list(self.data.get("winning_patterns") or [])
        pats.append({
            "style": str(style)[:32],
            "topic": redact(str(topic))[:120],
            "angle": redact(str(angle))[:60],
            "hook": redact(str(hook))[:200],
            "score": round(float(score), 2),
            "run": self.data["runs"],
        })
        pats.sort(key=lambda p: (-float(p.get("score", 0.0)), -int(p.get("run", 0))))
        self.data["winning_patterns"] = pats[:keep]

    def winning_patterns_block(self, style: str, limit: int = 5) -> str:
        pool = [p for p in (self.data.get("winning_patterns") or []) if p.get("style") == style][:limit]
        if not pool:
            return ""
        lines = [f"- [{p.get('angle', '')}, {p.get('score', 0)}/10] Hook: {p.get('hook', '')}" for p in pool]
        return "WINNING STORY PATTERNS FROM PRIOR RELEASES:\n" + "\n".join(lines)

    def save(self) -> None:
        self.data["runs"] += 1
        keep = sorted(self.data["lessons"].items(), key=lambda kv: (-kv[1].get("run", 0), -kv[1]["count"]))[:MAX_LESSONS]
        self.data["lessons"] = dict(keep)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
