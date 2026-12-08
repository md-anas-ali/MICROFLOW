"""Ready-made, vendored open-source art (assets/libs/): the AI never draws people/animals/icons from scratch; it PICKS ids.

  storybook : open_peeps (people + emotions), open_doodles (poses, objects), lucide (icons)       - hand-drawn look
  modern    : humaaans (people), dropin/<pack> (e.g. Illlustrations.co if you add it), lucide     - flat modern look
All SVG text handed to the renderer comes from here (vendored, checked) - never from the LLM.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LIBS = ROOT / "assets" / "libs"

MODE_LIBS = {
    "storybook": ["open_peeps", "open_doodles", "lucide"],
    "modern": ["humaaans", "dropin", "lucide", "open_doodles"],
}
_UNSAFE = re.compile(r"<\s*script|\son\w+\s*=|javascript:|<\s*foreignObject|<\s*iframe|<\s*image[^>]+(?:href|src)\s*=\s*[\"'](?!data:image/(?:png|jpeg|webp);base64,)|<\s*use[^>]+href\s*=\s*[\"']https?:", re.I)
HEXCOL = re.compile(r"^#[0-9a-fA-F]{6}$")


class AssetError(ValueError):
    pass


def _safe_svg(text: str, origin: str) -> str:
    t = text.strip()
    if not t.lower().startswith("<svg") or "</svg>" not in t.lower():
        raise AssetError(f"{origin}: not an svg")
    if _UNSAFE.search(t) or len(t) > 900_000:
        raise AssetError(f"{origin}: unsafe or too large")
    return t


class Library:
    def __init__(self, root: Path = LIBS):
        self.root = root
        cat = json.loads((root / "catalog.json").read_text(encoding="utf-8")) if (root / "catalog.json").exists() else {"libs": {}, "items": []}
        self.libs: dict[str, dict] = cat.get("libs", {})
        self.items: list[dict] = list(cat.get("items", []))
        self.peeps = cat.get("peeps", {"roster": [], "emotions": []})
        self._load_dropins()
        self.index = {(i["lib"], i["id"]): i for i in self.items}
        self.used: set[str] = set()

    # ------------------------------------------------------------ drop-in packs
    def _load_dropins(self) -> None:
        base = self.root / "dropin"
        if not base.exists():
            return
        for pack in sorted(p for p in base.iterdir() if p.is_dir()):
            meta = {}
            if (pack / "pack.json").exists():
                try:
                    meta = json.loads((pack / "pack.json").read_text(encoding="utf-8"))
                except Exception:  # noqa: BLE001
                    meta = {}
            n = 0
            for f in sorted(pack.glob("*.svg"))[:400]:
                try:
                    svg = _safe_svg(f.read_text(encoding="utf-8"), str(f))
                except Exception:  # noqa: BLE001
                    continue
                vb = (re.search(r'viewBox="([^"]+)"', svg) or [None, "0 0 400 400"])[1]
                self.items.append({"lib": "dropin", "id": f"{pack.name}/{f.stem}", "kind": meta.get("kind", "scene"), "tags": re.split(r"[-_ ]+", f.stem.lower())[:6],
                                   "viewBox": vb, "recolor": [], "file": str(f)})
                n += 1
            if n:
                self.libs.setdefault("dropin", {"name": "drop-in packs", "license": "see each pack.json", "credit_required": True})
                self.libs[f"dropin:{pack.name}"] = {"name": meta.get("name", pack.name), "author": meta.get("author", ""), "license": meta.get("license", "unknown"),
                                                    "source": meta.get("source", ""), "credit_required": bool(meta.get("credit_required", True))}

    # ---------------------------------------------------------------- queries
    def has(self, lib: str, id_: str) -> bool:
        return (lib, id_) in self.index

    def libs_for(self, mode: str) -> list[str]:
        return [l for l in MODE_LIBS.get(mode, []) if any(i["lib"] == l for i in self.items)]

    def prompt_listing(self, mode: str) -> str:
        """Compact text of what the model may pick from (ids only - short, so it fits a small context)."""
        out = []
        for lib in self.libs_for(mode):
            its = [i for i in self.items if i["lib"] == lib]
            if lib == "open_peeps":
                r = ", ".join(f"{c['id']}({'/'.join(c['tags'][:3])})" for c in self.peeps.get("roster", []))
                out.append(f"peep characters: {r}; emotions: {', '.join(self.peeps.get('emotions', []))}  -> layer type 'peep' {{character, emotion}}")
            elif lib == "humaaans":
                ids = sorted({i["id"] for i in its})
                out.append(f"humaaans poses (add variant a|b|c): {', '.join(ids)}  -> layer type 'asset' {{lib:'humaaans', id, variant}}")
            elif lib == "lucide":
                out.append(f"icons: {', '.join(i['id'] for i in its)}  -> layer type 'icon' {{name}}")
            elif lib == "dropin":
                out.append("drop-in art: " + ", ".join(f"{i['id']}({'/'.join(i['tags'][:2])})" for i in its[:60]) + "  -> layer type 'asset' {lib:'dropin', id}")
            else:
                out.append(f"{lib} doodles: {', '.join(i['id'] + '(' + '/'.join(i['tags'][:2]) + ')' for i in its)}  -> layer type 'asset' {{lib:'{lib}', id, ink, accent}}")
        return "\n".join(out)

    # ---------------------------------------------------------------- resolve
    def _read(self, lib: str, id_: str, variant: str = "") -> tuple[str, dict]:
        it = self.index.get((lib, id_))
        if not it:
            raise AssetError(f"unknown asset {lib}/{id_}")
        if "file" in it:
            f = Path(it["file"])
        elif lib == "humaaans":
            v = variant if variant in it.get("variants", []) else it["variants"][0]
            f = self.root / lib / f"{id_}_{v}.svg"
        else:
            f = self.root / lib / f"{id_}.svg"
        self.used.add(lib if lib != "dropin" else f"dropin:{id_.split('/')[0]}")
        return _safe_svg(f.read_text(encoding="utf-8"), str(f)), it

    def resolve(self, layer: dict) -> dict:
        """layer (validated) -> {'svg','viewBox','w','h'}  ready for the renderer."""
        t = layer["type"]
        if t == "peep":
            ch, emo = layer["character"], layer.get("emotion", "neutral")
            if (("open_peeps"), f"{ch}__{emo}") not in self.index:
                emo = "neutral"
            svg, it = self._read("open_peeps", f"{ch}__{emo}")
        elif t == "icon":
            svg, it = self._read("lucide", layer["name"])
            svg = re.sub(r"#111111", layer.get("color", "#111111"), svg, flags=re.I)
        else:
            lib, id_ = layer["lib"], layer["id"]
            svg, it = self._read(lib, id_, layer.get("variant", ""))
            if "ink" in it.get("recolor", []):
                svg = re.sub(r"#111111", layer.get("ink", "#111111"), svg, flags=re.I)
            if "accent" in it.get("recolor", []):
                svg = re.sub(r"#e05566", layer.get("accent", "#e05566"), svg, flags=re.I)
        vb = [float(x) for x in re.split(r"[ ,]+", it.get("viewBox", "0 0 100 100").strip())]
        svg = re.sub(r"\s(width|height)=\"[^\"]*\"", "", svg, count=2)
        return {"svg": svg, "viewBox": vb, "w": vb[2], "h": vb[3]}

    # ---------------------------------------------------------------- credits
    def credit_lines(self) -> list[str]:
        """Attribution text for the video description (always added where a licence might require it)."""
        out = []
        for key in sorted(self.used):
            meta = self.libs.get(key) or self.libs.get(key.split(":")[0]) or {}
            if meta.get("credit_required") or meta.get("license", "").lower().startswith("cc by"):
                out.append(f"{meta.get('name', key)} - {meta.get('author', '')} ({meta.get('license', '')})".replace(" -  (", " ("))
        for key in sorted(self.used):
            meta = self.libs.get(key, {})
            if not meta.get("credit_required") and key in ("open_peeps", "open_doodles"):
                out.append(f"{meta.get('name')} by {meta.get('author')} (CC0)")
        return out
