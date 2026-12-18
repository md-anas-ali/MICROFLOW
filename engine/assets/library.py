#!/usr/bin/env python3
"""Auto-download + cache of everything the Blender engine needs. Nothing is stored in the repository.

  python3 -m engine.assets.library --blender          # portable Blender (Linux x64) -> $ENGINE_BLENDER_DIR (default .cache/blender)
  python3 -m engine.assets.library --selftest         # offline unit checks

Used from Python:
  ensure_blender()                     -> Path to the blender executable (downloaded once, then cached; sha256 checked when the mirror publishes it)
  PolyHaven.hdri(queries)              -> Path .hdr/.exr   (CC0, 1k by default)
  PolyHaven.texture(queries)           -> {"diff": Path, "nor": Path, "rough": Path, "disp": Path|None, "ao": Path|None}   (CC0 PBR maps)
  PolyHaven.model(queries)             -> Path .gltf  (CC0 3D model; its .bin/texture files are fetched next to it)
  AudioFetcher.sfx(cue) / .bgm(style)  -> (Path, credit) from Openverse (CC0/PDM) then Wikimedia Commons (public domain / CC0 only)

Every function degrades to None instead of raising: the caller has a procedural fallback for each asset (sky, noise PBR, synth cue).
All downloads are cached under $ENGINE_ASSET_DIR (default .cache/assets), which the workflow keeps with actions/cache.
Licences: Poly Haven = CC0. Audio = only CC0 / public domain, the credit line is written to bgm_credit.txt.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE.parent))

UA = "microflow-engine/1.0 (github actions; CC0 asset fetch)"
BLENDER_VERSION = os.environ.get("ENGINE_BLENDER_VERSION", "4.2.3")                    # 4.2 LTS: EEVEE Next, Glare node, stable bpy API
BLENDER_MIRRORS = ["https://download.blender.org/release", "https://mirror.freedif.org/blender/release", "https://ftp.nluug.nl/pub/graphics/blender/release"]


def log(tag: str, msg: str) -> None:
    print(f"[{tag}] {msg}", file=sys.stderr, flush=True)


def asset_dir() -> Path:
    p = Path(os.environ.get("ENGINE_ASSET_DIR") or ROOT / ".cache" / "assets")
    p.mkdir(parents=True, exist_ok=True)
    return p


def http(url: str, *, timeout: int = 60, headers: dict | None = None, tries: int = 3) -> bytes:
    last: Exception | None = None
    for k in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (400, 401, 403, 404, 410):
                break                                                                    # retrying will not help
        except Exception as e:  # noqa: BLE001
            last = e
        time.sleep(1.5 * (k + 1))
    raise RuntimeError(f"GET {url.split('?')[0]} failed: {type(last).__name__}: {str(last)[:120]}")


def http_json(url: str, **kw):
    return json.loads(http(url, **kw).decode("utf-8"))


def download(url: str, dest: Path, *, timeout: int = 600, min_bytes: int = 200) -> Path:
    """Streamed download to a .part file, renamed when complete (an interrupted run never leaves a half file behind)."""
    if dest.exists() and dest.stat().st_size >= min_bytes:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    last: Exception | None = None
    for k in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r, open(part, "wb") as f:
                shutil.copyfileobj(r, f, 1 << 20)
            if part.stat().st_size < min_bytes:
                raise RuntimeError("download too small")
            part.replace(dest)
            return dest
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(2 * (k + 1))
    part.unlink(missing_ok=True)
    raise RuntimeError(f"download {url.split('?')[0]} failed: {type(last).__name__}: {str(last)[:120]}")


# ===================================================================== Blender ====
def blender_dir() -> Path:
    return Path(os.environ.get("ENGINE_BLENDER_DIR") or ROOT / ".cache" / "blender")


def _find_exe(base: Path) -> Path | None:
    for p in base.glob("blender-*/blender"):
        if p.is_file() and os.access(p, os.X_OK):
            return p
    return None


def ensure_blender() -> Path:
    """Portable Blender for Linux. Cached in .cache/blender (actions/cache). Raises RuntimeError with the reason if it cannot be had."""
    env_exe = os.environ.get("ENGINE_BLENDER_EXE")
    if env_exe and Path(env_exe).is_file():
        return Path(env_exe)
    on_path = shutil.which("blender")
    base = blender_dir()
    exe = _find_exe(base)
    if exe:
        return exe
    if on_path and os.environ.get("ENGINE_BLENDER_ALLOW_SYSTEM", "1") == "1":
        return Path(on_path)
    major = ".".join(BLENDER_VERSION.split(".")[:2])
    name = f"blender-{BLENDER_VERSION}-linux-x64.tar.xz"
    base.mkdir(parents=True, exist_ok=True)
    tar = base / name
    errs = []
    for m in BLENDER_MIRRORS:
        url = f"{m}/Blender{major}/{name}"
        try:
            log("blender", f"downloading {url} (about 350 MB, once; then cached)")
            download(url, tar, timeout=1500, min_bytes=100_000_000)
            _verify_sha(tar, f"{m}/Blender{major}/blender-{BLENDER_VERSION}.sha256", name)
            break
        except Exception as e:  # noqa: BLE001
            errs.append(str(e)[:140])
            tar.unlink(missing_ok=True)
    else:
        raise RuntimeError("could not download Blender from any mirror: " + " | ".join(errs))
    log("blender", "unpacking")
    with tarfile.open(tar, "r:xz") as t:
        t.extractall(base)
    tar.unlink(missing_ok=True)                                                         # keep the cache small: only the unpacked tree stays
    exe = _find_exe(base)
    if not exe:
        raise RuntimeError("Blender archive unpacked but no executable was found")
    exe.chmod(0o755)
    return exe


def _verify_sha(path: Path, sha_url: str, name: str) -> None:
    """The mirror publishes blender-X.Y.Z.sha256 (one 'hash  filename' line per file). A missing list is not fatal, a wrong hash is."""
    try:
        txt = http(sha_url, timeout=30, tries=1).decode()
    except Exception:  # noqa: BLE001
        log("blender", "no checksum list reachable; archive size and tar integrity are checked instead")
        return
    want = next((ln.split()[0] for ln in txt.splitlines() if ln.strip().endswith(name)), None)
    if not want:
        return
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    if h.hexdigest().lower() != want.lower():
        raise RuntimeError("Blender archive checksum mismatch")


def blender_version_ok(exe: Path) -> str:
    r = subprocess.run([str(exe), "-b", "--factory-startup", "--python-expr", "import bpy;print('BPYVER',bpy.app.version_string)"],
                       capture_output=True, text=True, timeout=180)
    m = re.search(r"BPYVER (\S+)", r.stdout or "")
    if not m:
        raise RuntimeError("Blender does not start: " + ((r.stderr or r.stdout or "")[-300:]))
    return m.group(1)


# =================================================================== Poly Haven ====
API = "https://api.polyhaven.com"
# Last-resort known ids (used only if the live listing cannot be read). All are CC0 Poly Haven assets.
KNOWN = {
    "hdri_studio": ["studio_small_09", "studio_small_08", "photo_studio_loft_hall", "brown_photostudio_02"],
    "hdri_outdoor": ["kloofendal_48d_partly_cloudy_puresky", "kiara_1_dawn", "autumn_field_puresky", "meadow_2"],
    "hdri_sunset": ["venice_sunset", "kloppenheim_06_puresky", "goegap_road"],
    "hdri_night": ["dikhololo_night", "satara_night", "moonless_golf"],
    "tex_metal": ["metal_plate", "rusty_metal_02", "brushed_metal_plate"],
    "tex_concrete": ["concrete_wall_008", "concrete_floor_02", "concrete_wall_003"],
    "tex_soil": ["brown_mud_leaves_01", "forest_ground_04", "coast_sand_rocks_02"],
    "tex_grass": ["aerial_grass_rock", "grass_path_2", "leafy_grass"],
    "tex_water": ["rock_pitted_mossy", "wet_rock"],
}


class PolyHaven:
    def __init__(self, res: str = "1k"):
        self.res = res
        self.dir = asset_dir() / "polyhaven"
        self.dir.mkdir(parents=True, exist_ok=True)
        self._lists: dict[str, dict] = {}
        self.used: list[dict] = []                                                       # credit / audit trail (CC0, no attribution needed)

    # ---- listing
    def listing(self, kind: str) -> dict:
        if kind in self._lists:
            return self._lists[kind]
        cache = self.dir / f"list_{kind}.json"
        data: dict = {}
        try:
            data = http_json(f"{API}/assets?t={kind}", timeout=40, tries=2)
            cache.write_text(json.dumps(data), encoding="utf-8")
        except Exception as e:  # noqa: BLE001
            log("polyhaven", f"listing {kind} unreachable ({str(e)[:90]}); {'cached copy used' if cache.exists() else 'no cache'}")
            if cache.exists():
                try:
                    data = json.loads(cache.read_text(encoding="utf-8"))
                except ValueError:
                    data = {}
        self._lists[kind] = data if isinstance(data, dict) else {}
        return self._lists[kind]

    @staticmethod
    def _score(aid: str, meta: dict, words: list[str]) -> float:
        hay = " ".join([aid.replace("_", " "), str(meta.get("name", "")), " ".join(meta.get("tags", [])), " ".join(meta.get("categories", []))]).lower()
        s = 0.0
        for i, w in enumerate(words):
            if w and w in hay:
                s += 3.0 if w in aid.lower() else 1.5
                s += 0.5 * max(0, 3 - i)                                                 # earlier words matter more
        s += min(1.0, float(meta.get("download_count", 0)) / 200000.0)                   # popular assets are usually the good ones
        return s

    def search(self, kind: str, queries: list[str], *, categories: list[str] | None = None, limit: int = 4) -> list[str]:
        lst = self.listing(kind)
        words = [w.lower() for q in queries for w in re.split(r"[\s,]+", str(q)) if len(w) > 2]
        out = []
        for aid, meta in lst.items():
            if categories and not any(c in (meta.get("categories") or []) for c in categories):
                continue
            sc = self._score(aid, meta, words)
            if words and sc < 1.5:
                continue
            out.append((sc, aid))
        out.sort(reverse=True)
        return [a for _, a in out[:limit]]

    def files(self, aid: str) -> dict:
        cache = self.dir / f"files_{aid}.json"
        if cache.exists():
            try:
                return json.loads(cache.read_text(encoding="utf-8"))
            except ValueError:
                pass
        d = http_json(f"{API}/files/{aid}", timeout=40, tries=2)
        cache.write_text(json.dumps(d), encoding="utf-8")
        return d

    def _res_key(self, node: dict) -> str | None:
        order = {"1k": ["1k", "2k", "4k"], "2k": ["2k", "1k", "4k"], "4k": ["4k", "2k", "1k"]}.get(self.res, ["1k", "2k"])
        return next((r for r in order if r in node), None)

    # ---- HDRI
    def hdri(self, queries: list[str], fallback_key: str = "hdri_studio", categories: list[str] | None = None) -> Path | None:
        cands = self.search("hdris", queries, categories=categories) + KNOWN.get(fallback_key, [])
        for aid in dict.fromkeys(cands):
            try:
                node = self.files(aid).get("hdri") or {}
                rk = self._res_key(node)
                if not rk:
                    continue
                fmt = node[rk].get("hdr") or node[rk].get("exr")
                if not fmt:
                    continue
                ext = ".hdr" if "hdr" in node[rk] else ".exr"
                p = download(fmt["url"], self.dir / "hdri" / f"{aid}_{rk}{ext}", min_bytes=50_000)
                self.used.append({"type": "hdri", "id": aid, "license": "CC0", "url": f"https://polyhaven.com/a/{aid}"})
                return p
            except Exception as e:  # noqa: BLE001
                log("polyhaven", f"hdri {aid}: {str(e)[:100]}")
        return None

    # ---- PBR texture
    def texture(self, queries: list[str], fallback_key: str | None = None, categories: list[str] | None = None) -> dict | None:
        cands = self.search("textures", queries, categories=categories) + (KNOWN.get(fallback_key or "", []))
        for aid in dict.fromkeys(cands):
            try:
                f = self.files(aid)
                maps: dict[str, Path] = {}
                for key, names in (("diff", ("Diffuse", "diff")), ("nor", ("nor_gl", "Normal")), ("rough", ("Rough", "rough")),
                                   ("disp", ("Displacement", "disp")), ("ao", ("AO", "ao"))):
                    node = next((f[n] for n in names if isinstance(f.get(n), dict)), None)
                    if not node:
                        continue
                    rk = self._res_key(node)
                    fmt = (node[rk].get("jpg") or node[rk].get("png") or node[rk].get("exr")) if rk else None
                    if not fmt:
                        continue
                    ext = Path(urllib.parse.urlparse(fmt["url"]).path).suffix or ".jpg"
                    maps[key] = download(fmt["url"], self.dir / "tex" / f"{aid}_{key}_{rk}{ext}", min_bytes=2_000)
                if "diff" in maps:
                    self.used.append({"type": "texture", "id": aid, "license": "CC0", "url": f"https://polyhaven.com/a/{aid}"})
                    return maps
            except Exception as e:  # noqa: BLE001
                log("polyhaven", f"texture {aid}: {str(e)[:100]}")
        return None

    # ---- 3D model (glTF + .bin + textures)
    def model(self, queries: list[str], categories: list[str] | None = None) -> Path | None:
        for aid in self.search("models", queries, categories=categories, limit=3):
            try:
                node = self.files(aid).get("gltf") or {}
                rk = self._res_key(node)
                if not rk:
                    continue
                g = node[rk].get("gltf")
                if not g:
                    continue
                base = self.dir / "models" / f"{aid}_{rk}"
                main = download(g["url"], base / Path(urllib.parse.urlparse(g["url"]).path).name, min_bytes=500)
                for rel, inc in (g.get("include") or {}).items():                         # the .bin and the textures the .gltf references
                    download(inc["url"], base / rel, min_bytes=50)
                self.used.append({"type": "model", "id": aid, "license": "CC0", "url": f"https://polyhaven.com/a/{aid}"})
                return main
            except Exception as e:  # noqa: BLE001
                log("polyhaven", f"model {aid}: {str(e)[:100]}")
        return None


# ======================================================================= audio ====
# cue -> search terms (Openverse / Wikimedia). The synthetic cue in sfx.py is always the fallback.
SFX_TERMS = {
    "whoosh": ["whoosh", "swoosh transition"], "pop": ["pop", "bubble pop"], "ding": ["ding bell", "notification chime"], "rise": ["riser", "whoosh rise"],
    "impact": ["cinematic impact", "boom hit"], "tick": ["clock tick"], "thunder": ["thunder"], "footsteps": ["footsteps gravel"], "coin": ["coin"],
    "click": ["mouse click", "button click"], "heartbeat": ["heartbeat"], "splash": ["water splash"], "rain": ["rain"], "wind": ["wind ambience"],
    "birds": ["birds morning"], "crowd": ["crowd murmur"], "water": ["stream water"], "fire": ["fire crackling"],
    "servo": ["servo motor", "mechanical whirr"], "beep": ["beep electronic"], "glitch": ["glitch digital"], "tractor": ["tractor engine"],
    "magnet": ["magnetic click"], "zoom": ["whoosh zoom"], "reveal": ["magic reveal", "sparkle"], "typing": ["keyboard typing"],
    "bass_drop": ["bass drop", "cinematic sub drop", "trailer hit"], "mechanical_click": ["mechanical click", "latch click"], "fluid_whoosh": ["water whoosh", "liquid swoosh"],
    "air_whoosh": ["air whoosh", "wind swoosh"], "xray_scan": ["scanner sweep", "scan beep"],
}
BGM_TERMS = {
    "tech": ["tech electronic ambient", "futuristic ambient", "synth ambient"], "nature": ["acoustic ambient nature", "gentle guitar", "peaceful ambient"],
    "data": ["corporate ambient", "minimal electronic", "upbeat documentary"],
    "zack_3d": ["dark ambient suspense", "cinematic tension drone", "dark ambient"], "story": ["emotional piano", "cinematic strings", "sad piano"],
}
PD_LICENSES = ("cc0", "pdm", "pd", "public domain", "cc-zero")


class AudioFetcher:
    def __init__(self):
        self.dir = asset_dir() / "audio"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.credits: list[str] = []
        self._fail: set[str] = set()

    def _cached(self, key: str) -> tuple[Path, str] | None:
        meta = self.dir / f"{key}.json"
        if meta.exists():
            try:
                m = json.loads(meta.read_text(encoding="utf-8"))
                p = Path(m["path"])
                if p.exists() and p.stat().st_size > 1000:
                    return p, m.get("credit", "")
            except (ValueError, KeyError):
                pass
        return None

    def _save(self, key: str, path: Path, credit: str) -> tuple[Path, str]:
        (self.dir / f"{key}.json").write_text(json.dumps({"path": str(path), "credit": credit}), encoding="utf-8")
        return path, credit

    @staticmethod
    def _slug(s: str) -> str:
        return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")[:40]

    def _openverse(self, term: str, min_s: float, max_s: float) -> list[dict]:
        q = urllib.parse.urlencode({"q": term, "license": "cc0,pdm", "page_size": "12", "filter_dead": "true"})
        d = http_json(f"https://api.openverse.org/v1/audio/?{q}", timeout=30, tries=2)
        out = []
        for it in d.get("results", []):
            sec = (it.get("duration") or 0) / 1000.0
            if it.get("url") and (not sec or min_s <= sec <= max_s):
                out.append({"url": it["url"], "title": it.get("title") or term, "creator": it.get("creator") or "unknown", "license": str(it.get("license") or "cc0").upper(),
                            "page": it.get("foreign_landing_url") or it["url"], "src": "Openverse"})
        return out

    def _wikimedia(self, term: str, min_s: float, max_s: float) -> list[dict]:
        q = urllib.parse.urlencode({"action": "query", "format": "json", "generator": "search", "gsrnamespace": "6", "gsrlimit": "12",
                                    "gsrsearch": f"{term} filetype:audio", "prop": "imageinfo", "iiprop": "url|extmetadata|size|mediatype"})
        d = http_json(f"https://commons.wikimedia.org/w/api.php?{q}", timeout=30, tries=2)
        out = []
        for pg in (d.get("query", {}).get("pages") or {}).values():
            ii = (pg.get("imageinfo") or [{}])[0]
            meta = ii.get("extmetadata") or {}
            lic = str((meta.get("LicenseShortName") or {}).get("value", "")).lower()
            if not ii.get("url") or not any(x in lic for x in PD_LICENSES):                # public domain / CC0 only: no attribution traps
                continue
            out.append({"url": ii["url"], "title": pg.get("title", term).replace("File:", ""), "creator": re.sub(r"<[^>]+>", "", str((meta.get("Artist") or {}).get("value", "unknown")))[:60],
                        "license": lic.upper(), "page": ii.get("descriptionurl") or ii["url"], "src": "Wikimedia Commons"})
        return out

    def _fetch(self, key: str, terms: list[str], min_s: float, max_s: float, max_bytes: int) -> tuple[Path, str] | None:
        hit = self._cached(key)
        if hit:
            return hit
        if key in self._fail:
            return None
        for term in terms:
            for finder in (self._openverse, self._wikimedia):
                try:
                    items = finder(term, min_s, max_s)
                except Exception as e:  # noqa: BLE001
                    log("audio", f"{finder.__name__.strip('_')} '{term}': {str(e)[:90]}")
                    continue
                for it in items:
                    try:
                        raw = self.dir / f"{key}_{hashlib.md5(it['url'].encode()).hexdigest()[:8]}{Path(urllib.parse.urlparse(it['url']).path).suffix[:5] or '.bin'}"
                        download(it["url"], raw, timeout=120, min_bytes=3000)
                        if raw.stat().st_size > max_bytes:
                            raw.unlink(missing_ok=True)
                            continue
                        wav = self.dir / f"{key}.wav"
                        r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(raw), "-t", f"{max_s:.1f}", "-ac", "1", "-ar", "48000", str(wav)], capture_output=True, timeout=120)
                        raw.unlink(missing_ok=True)
                        if r.returncode != 0 or not wav.exists() or wav.stat().st_size < 4000:
                            continue
                        credit = f"{it['src']}: \"{it['title']}\" by {it['creator']} ({it['license']}) {it['page']}"
                        return self._save(key, wav, credit)
                    except Exception as e:  # noqa: BLE001
                        log("audio", f"{it['src']} item failed: {str(e)[:90]}")
        self._fail.add(key)
        return None

    def sfx(self, cue: str) -> tuple[Path, str] | None:
        terms = SFX_TERMS.get(cue)
        return self._fetch(f"sfx_{cue}", terms, 0.15, 4.0, 3_000_000) if terms else None

    def bgm(self, style: str) -> tuple[Path, str] | None:
        terms = BGM_TERMS.get(style) or BGM_TERMS["tech"]
        r = self._fetch(f"bgm_{self._slug(style)}", terms, 25.0, 180.0, 25_000_000)
        if r:
            self.credits.append(r[1])
        return r


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--blender", action="store_true", help="download + cache portable Blender and print its path")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        ph = PolyHaven()
        meta = {"name": "Brushed Metal Plate", "tags": ["metal", "steel"], "categories": ["metal"], "download_count": 5000}
        assert ph._score("brushed_metal_plate", meta, ["metal"]) > ph._score("brick_wall", {"name": "Brick", "tags": [], "categories": ["brick"]}, ["metal"])
        assert AudioFetcher._slug("Tech Ambient!") == "tech_ambient"
        print("selftest ok")
        return 0
    if a.blender:
        try:
            exe = ensure_blender()
            print(blender_version_ok(exe), file=sys.stderr)
            print(exe)
            return 0
        except Exception as e:  # noqa: BLE001
            print(f"::error::Blender setup failed: {e}", file=sys.stderr)
            return 1
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
