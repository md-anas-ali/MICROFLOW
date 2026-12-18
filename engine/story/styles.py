"""The five looks of the universal 3D engine and the keyword fallback that picks one when the AI classifier is unavailable.

  zack_3d  Zack D. Films style 3D Shorts: 2-second curiosity hook, fast 30-40 s educational narration, X-ray / anatomical / mechanical
           cross-sections, dolly-zoom + rack-focus camera, dark studio with three-point light, 1-2 word pop-in captions, SEAMLESS LOOP ending
           (the last line flows straight back into the opening hook). The default when the AI is unsure.
  tech   dark studio, glossy floor, HDRI reflections only, exploded views + micro-zoom, bloom on glowing accents
  nature daylight photoreal outdoor: sky / outdoor HDRI, sun, real PBR ground, CC0 models (plants, rocks...), shallow DoF
  data   clean 3-D infographic: bars / rings / big numbers on a glossy light-navy stage, crisp and bright
  story  emotional: warm low sun / dusk HDRI, strong bokeh, soft handheld camera, lifted blacks, figures built from primitives

Everything here is a plain dict: blender_runner.py reads `style` (render + stage), the pipeline reads the rest (assets, audio, grade).
"""
from __future__ import annotations

import re

STYLES: dict[str, dict] = {
    "zack_3d": {
        "label": "Zack D. Films 3D (hook-first X-ray / cross-section explainer, seamless loop)",
        "run": {"bg": "#05070b", "floor": "studio", "floor_color": "#070b10", "floor_rough": 0.12, "hide_env_from_camera": True, "world_strength": 0.5, "dof": True,
                "fstop": 1.8, "shake": 0.003, "exposure": 0.15, "bloom_threshold": 0.8, "bloom_mix": -0.45, "detail": 1.3,
                "rig": {"shake": 0.003},                      # scene 1 additionally gets the dolly-zoom hook (pipeline.program)
                "lights": [{"kind": "AREA", "loc": (3.6, -3.8, 4.4), "energy": 1000, "color": "#fff1e0", "size": 2.4},
                           {"kind": "AREA", "loc": (-4.0, -2.6, 2.2), "energy": 380, "color": "#9ec5ff", "size": 4.0},
                           {"kind": "AREA", "loc": (-1.4, 4.2, 3.6), "energy": 1300, "color": "@accent", "size": 1.8}]},
        "hdri": {"queries": ["studio", "small", "softbox"], "key": "hdri_studio", "categories": ["studio"]},
        "textures": {"metal": ["metal plate", "brushed metal"], "concrete": ["concrete wall"]},
        "bgm": "zack_3d", "sfx_default": ["impact", "whoosh", "click", "heartbeat"], "ambient": None,
        "grade": "eq=contrast=1.1:saturation=1.15:gamma=0.97,colorbalance=rs=-0.04:bs=0.06:rh=0.05:bh=-0.04,vignette=PI/5,noise=alls=3:allf=t",
        "arc": ("HOOK (first 2 seconds): an impossible question or a shocking claim over the sealed hero object with a dolly-zoom -> the object turns X-ray "
                "(translucent shell, glowing silhouette) -> cut-away / cross-section to the first hidden mechanism -> micro-zoom into the part that "
                "does the work, with a labelled number -> the surprising reason it works -> a final line that flows straight back into the opening hook (LOOP)"),
        "scene_hint": ("dark studio, three-point light (warm key, cool fill, accent rim), translucent X-ray shells with glowing edges, anatomical / mechanical "
                       "cross-sections, exploded layers, glowing flow of particles, micro detail, shallow depth of field with rack focus"),
        "pacing": {"wps": (12, 17), "hook_seconds": 2.0, "target_seconds": (30, 40)},      # words per scene: 7 scenes -> 84-119 words -> 30-40 s
        "loop": True, "captions": "zack",
    },
    "tech": {
        "label": "Dark studio 3D (exploded view + micro-zoom)",
        "run": {"bg": "#04080c", "floor": "studio", "floor_color": "#0a1117", "floor_rough": 0.16, "hide_env_from_camera": True, "world_strength": 0.55, "dof": True,
                "fstop": 2.0, "shake": 0.0025, "exposure": 0.1, "bloom_threshold": 0.85, "bloom_mix": -0.5, "detail": 1.25,
                "lights": [{"kind": "AREA", "loc": (3.2, -3.4, 4.2), "energy": 1100, "color": "#ffffff", "size": 3.0},
                           {"kind": "AREA", "loc": (-3.6, 3.0, 2.6), "energy": 900, "color": "@accent", "size": 2.0},
                           {"kind": "AREA", "loc": (0.0, -5.0, 1.4), "energy": 160, "color": "#cfe3ff", "size": 4.0}]},
        "hdri": {"queries": ["studio", "small", "softbox"], "key": "hdri_studio", "categories": ["studio"]},
        "textures": {"metal": ["metal plate", "brushed metal"], "concrete": ["concrete wall"]},
        "bgm": "tech", "sfx_default": ["whoosh", "ding", "servo"], "ambient": None,
        "grade": "eq=contrast=1.07:saturation=1.12:gamma=0.98,colorbalance=rs=-0.03:bs=0.05:rh=0.04:bh=-0.03,vignette=PI/6,noise=alls=4:allf=t",
        "arc": "whole hero object -> open it (exploded view, every layer named) -> one part -> DEEP micro-zoom (a tiny structure: grid lines, micro-circuit, screws) -> signal / particles flowing inside -> big number -> pull back with a human comparison",
        "scene_hint": "dark studio, glossy black floor, rim light in the accent colour, glowing accents, brushed metal, glass, circuit boards, screws, micro-bevels",
    },
    "nature": {
        "label": "Daylight photoreal environment (nature / farming / real events)",
        "run": {"bg": "#9cc4e8", "floor": "ground", "floor_kind": "soil", "world_strength": 1.0, "sky": True, "sun_elev": 36, "sun_rot": 140, "dof": True, "fstop": 3.2,
                "shake": 0.004, "exposure": 0.0, "bloom_threshold": 1.0, "bloom_mix": -0.75, "detail": 1.0,
                "lights": [{"kind": "SUN", "loc": (5, -4, 9), "energy": 4.0, "color": "#fff1dc", "size": 1.2, "target": (0, 0, 0)}]},
        "hdri": {"queries": ["sky", "field", "meadow", "partly cloudy"], "key": "hdri_outdoor", "categories": ["skies", "outdoor"]},
        "textures": {"soil": ["mud", "ground soil", "forest ground"], "grass": ["grass"], "rock": ["rock"]},
        "models": ["plant", "tree", "rock", "wheat", "crop", "barrel", "tractor", "house"],
        "bgm": "nature", "sfx_default": ["wind", "birds"], "ambient": "birds",
        "grade": "eq=contrast=1.05:saturation=1.18,colorbalance=rs=0.02:bs=-0.03:rh=0.05:bh=-0.04,vignette=PI/7,noise=alls=3:allf=t",
        "arc": "wide establishing shot of the real place in daylight -> the subject close up (soil / leaf / machine / water) -> a cut-away or cross-section showing what happens (roots, water flow, growth over time) -> macro detail -> the result -> wide pull-back with a human-scale comparison",
        "scene_hint": "real daylight, PBR soil / grass / rock ground, scattered plants and rocks, sun shadows, haze, shallow depth of field, natural colours",
    },
    "data": {
        "label": "3D infographic and data charts",
        "run": {"bg": "#0c1626", "floor": "studio", "floor_color": "#dfe6ee", "floor_rough": 0.12, "hide_env_from_camera": True, "world_strength": 0.9, "dof": True, "fstop": 4.5,
                "shake": 0.0015, "exposure": 0.2, "bloom_threshold": 0.95, "bloom_mix": -0.7, "detail": 0.9,
                "lights": [{"kind": "AREA", "loc": (3.0, -4.0, 5.0), "energy": 1400, "color": "#ffffff", "size": 4.0},
                           {"kind": "AREA", "loc": (-4.0, 2.0, 3.0), "energy": 500, "color": "@accent", "size": 3.0}]},
        "hdri": {"queries": ["studio", "softbox", "photo studio"], "key": "hdri_studio", "categories": ["studio"]},
        "textures": {"metal": ["brushed metal"]},
        "bgm": "data", "sfx_default": ["pop", "tick", "ding"], "ambient": None,
        "grade": "eq=contrast=1.06:saturation=1.1,unsharp=5:5:0.45:5:5:0.0,vignette=PI/8",
        "arc": "the big number or question as a huge 3D object -> bars / rings / blocks grow to the real values one by one (each labelled) -> highlight the surprising one (glow + camera push) -> compare with something familiar -> final total with a counter",
        "scene_hint": "glossy chart objects (bars, rings, stacked blocks, a growing line tube), clean light stage, strong colour coding, soft reflections, generous empty space for labels",
    },
    "story": {
        "label": "Emotional cinematic story",
        "run": {"bg": "#1b1208", "floor": "ground", "floor_kind": "soil", "floor_color": "#3a2a1c", "world_strength": 0.8, "sky": True, "sun_elev": 8, "sun_rot": 200, "dof": True,
                "fstop": 1.8, "shake": 0.006, "exposure": 0.05, "bloom_threshold": 0.8, "bloom_mix": -0.45, "detail": 1.0,
                "lights": [{"kind": "SUN", "loc": (-6, -3, 3), "energy": 3.2, "color": "#ffb36b", "size": 2.0, "target": (0, 0, 0.8)},
                           {"kind": "AREA", "loc": (2.5, -3.0, 1.8), "energy": 260, "color": "#9ec5ff", "size": 3.0}]},
        "hdri": {"queries": ["sunset", "dusk", "evening"], "key": "hdri_sunset", "categories": ["skies", "outdoor"]},
        "textures": {"soil": ["ground soil", "mud"], "concrete": ["concrete"]},
        "models": ["house", "tree", "chair", "table", "lantern", "window"],
        "bgm": "story", "sfx_default": ["wind", "heartbeat"], "ambient": "wind",
        "grade": "eq=contrast=1.04:saturation=0.96:gamma=1.03,colorbalance=rs=0.04:bs=-0.04:rh=0.06:bh=-0.05,curves=all='0/0.04 0.5/0.5 1/0.97',vignette=PI/5,noise=alls=6:allf=t",
        "arc": "a quiet detail that hints at the feeling (hook) -> the person / object in its place -> the moment things change (light, weather, a small gesture) -> the emotional peak in a close, shallow-focus shot -> a calm pull-back that leaves one question",
        "scene_hint": "warm low sun, long shadows, dust or mist, stylised figures built from simple forms, strong bokeh, one meaningful prop per scene",
    },
}

KEYWORDS = {
    "zack_3d": ["ভেতরে", "ভিতরে", "কীভাবে কাজ করে", "এক্স-রে", "অ্যানাটমি", "শরীর", "হৃৎপিণ্ড", "মস্তিষ্ক", "কোষ", "অঙ্গ", "inside", "how it works", "x-ray", "xray", "anatomy",
                "cross-section", "cross section", "cutaway", "heart", "brain", "organ", "cell", "dna", "muscle", "bone", "blood", "lung", "engine", "turbine", "gear", "mechanism",
                "inner workings", "under the hood", "what happens", "secret"],
    "data": ["পরিসংখ্যান", "শতাংশ", "তুলনা", "র‍্যাংক", "র্যাংক", "জিডিপি", "অর্থনীতি", "বাজেট", "জনসংখ্যা", "রেকর্ড", "সংখ্যা", "হার", "ডেটা", "statistics", "percent", "compare", "gdp", "ranking", "population", "data", "economy", "price", "market"],
    "nature": ["কৃষি", "চাষ", "ফসল", "ধান", "মাটি", "নদী", "বন", "গাছ", "বৃষ্টি", "বন্যা", "ঝড়", "পাহাড়", "সমুদ্র", "প্রাণী", "পাখি", "জলবায়ু", "পরিবেশ", "সূর্য", "agriculture", "farm", "crop", "soil", "river", "forest", "tree", "rain", "flood", "storm", "mountain", "ocean", "animal", "climate", "weather", "volcano", "earthquake"],
    "story": ["গল্প", "মা ", "বাবা", "স্মৃতি", "ভালোবাসা", "কষ্ট", "স্বপ্ন", "একাকী", "বন্ধু", "শৈশব", "সংগ্রাম", "জীবন", "প্রতীক্ষা", "ঈদ", "ফিরে", "story", "mother", "father", "memory", "love", "lonely", "dream", "childhood", "struggle", "sad", "hope"],
    "tech": ["প্রযুক্তি", "যন্ত্র", "মেশিন", "চিপ", "প্রসেসর", "ফোন", "কম্পিউটার", "ব্যাটারি", "ইঞ্জিন", "রোবট", "মেমোরি", "কার্ড", "সার্কিট", "ড্রোন", "রকেট", "এআই", "কীভাবে কাজ করে", "technology", "machine", "chip", "processor", "phone", "computer", "battery", "engine", "robot", "memory", "circuit", "drone", "rocket", "ai ", "how it works", "sensor", "motor", "turbine"],
}


DEFAULT_STYLE = "zack_3d"


def classify_keywords(topic: str) -> str:
    t = f" {topic.lower()} "
    score = {k: sum(1 for w in ws if w.lower() in t) for k, ws in KEYWORDS.items()}
    best = max(score, key=lambda k: (score[k], k == "zack_3d", k == "tech"))        # ties go to the signature look
    return best if score[best] > 0 else DEFAULT_STYLE


def resolve_style(name: str | None, topic: str) -> str:
    n = (name or "").strip().lower()
    return n if n in STYLES else classify_keywords(topic)


def run_style(name: str, accent: str, bg: str | None = None, overrides: dict | None = None) -> dict:
    """The `style` dict handed to blender_runner.py: '@accent' placeholders become the real accent colour."""
    s = {**STYLES[name]["run"], **(overrides or {})}
    s["lights"] = [{**ln, "color": accent if ln.get("color") == "@accent" else ln.get("color", "#ffffff")} for ln in s.get("lights", [])]
    if bg and name in ("tech", "data", "zack_3d"):
        s["bg"] = bg
    return s


def selftest() -> None:
    assert classify_keywords("microSD কার্ড কীভাবে কাজ করে") == "tech"
    assert classify_keywords("ধান চাষে মাটির ভূমিকা") == "nature"
    assert classify_keywords("বাংলাদেশের জনসংখ্যা তুলনা") == "data"
    assert classify_keywords("zzz") == DEFAULT_STYLE == "zack_3d"
    assert classify_keywords("how the human heart works inside") == "zack_3d"
    assert STYLES["zack_3d"]["pacing"]["target_seconds"] == (30, 40) and STYLES["zack_3d"]["loop"]
    assert resolve_style("NATURE", "x") == "nature" and resolve_style("bogus", "বৃষ্টি") == "nature"
    assert run_style("zack_3d", "#22d3ee")["lights"][2]["color"] == "#22d3ee"
    st = run_style("tech", "#38bdf8")
    assert all(not ln["color"].startswith("@") for ln in st["lights"])
    assert re.fullmatch(r"#[0-9a-f]{6}", st["lights"][1]["color"])
