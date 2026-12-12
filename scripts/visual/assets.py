"""Stage 3 - Visual assets. For every scene: Iconify SVG icons (permissive licences only) + Pexels portrait footage.
Everything is cached and every failure degrades to procedural art, never to an empty frame."""
import hashlib, json, os, re, sys, urllib.parse
from common import http, jload, jsave, split_keys, with_keys
OK_LIC = {"apache 2.0", "mit", "cc0 1.0", "isc", "mpl 2.0"}
SETS = "mdi,tabler,lucide,ph,fluent-emoji-flat,noto,twemoji,streamline-emojis"   # flat / emoji sets; licences re-checked below
SAFE_SETS = {"mdi": 1, "tabler": 1, "lucide": 1, "ph": 1, "fluent-emoji-flat": 1, "noto": 1, "twemoji": 0, "streamline-emojis": 0}
_lic = {}
def licence_ok(prefix):
    if prefix not in _lic:
        try: _lic[prefix] = str(json.loads(http(f"https://api.iconify.design/collections?prefixes={prefix}"))[prefix]["license"]["title"]).lower()
        except Exception: _lic[prefix] = ""
    return _lic[prefix] in OK_LIC
def clean_svg(s):
    s = re.sub(r"<(script|foreignObject|image)[\s\S]*?(</\1>|/>)", "", s, flags=re.I); s = re.sub(r"\son\w+=\"[^\"]*\"", "", s)
    return s if "<svg" in s and "viewBox" in s and len(s) < 60000 else None
def icon(word, cache):
    f = f"{cache}/icon_{hashlib.md5(word.encode()).hexdigest()[:10]}.svg"
    if os.path.exists(f): return open(f, encoding="utf-8").read()
    try:
        r = json.loads(http(f"https://api.iconify.design/search?query={urllib.parse.quote(word)}&prefixes={SETS}&limit=12"))
        for name in r.get("icons", []):
            pre, nm = name.split(":", 1)
            if not licence_ok(pre): continue
            svg = clean_svg(http(f"https://api.iconify.design/{pre}/{nm}.svg?height=256").decode())
            if svg:
                if 'fill="' not in svg and "currentColor" in svg: svg = svg.replace("currentColor", "#f8fafc")
                open(f, "w", encoding="utf-8").write(svg); return svg
    except Exception as e: print("icon fail", word, e)
    return None
def footage(query, need, out, key):
    if os.path.exists(out) and os.path.getsize(out) > 5000: return out
    if not split_keys(key): return None
    try:
        url = "https://api.pexels.com/videos/search?" + urllib.parse.urlencode({"query": query, "orientation": "portrait", "size": "medium", "per_page": 15})
        r = json.loads(with_keys("PEXELS_API_KEY", lambda k: http(url, {"Authorization": k})))
        vids = sorted(r.get("videos", []), key=lambda v: (v.get("duration", 0) < need, abs(v.get("duration", 0) - need - 3)))
        for v in vids:
            fs = [x for x in v.get("video_files", []) if x.get("file_type") == "video/mp4" and 500 <= (x.get("width") or 0) <= 1100 and (x.get("height") or 0) > (x.get("width") or 0)]
            if not fs: continue
            best = sorted(fs, key=lambda x: abs((x["width"] or 0) - 720))[0]
            open(out, "wb").write(http(best["link"], timeout=90))
            if os.path.getsize(out) > 5000: return out
    except Exception as e: print("footage fail", query, e)
    return None
if __name__ == "__main__":
    plan_p, out = sys.argv[1], sys.argv[2]; os.makedirs(out, exist_ok=True); plan = jload(plan_p); key = os.getenv("PEXELS_API_KEY", ""); got = 0
    if plan.get("kind") == "story": print("story mode: engine draws the scenes, no external assets"); sys.exit(0)
    for i, s in enumerate(plan["scenes"]):
        s["icon_svgs"] = [{"en": ic["en"], "at": ic["at"], "svg": icon(ic["en"], out)} for ic in s.get("icons", [])]
        s["bgVideo"] = footage(s["footage_query"], s.get("duration", 4), f"{out}/foot_{i}.mp4", key)
        got += bool(s["bgVideo"]) + sum(1 for x in s["icon_svgs"] if x["svg"])
    jsave(plan_p, plan); print("assets fetched:", got)
