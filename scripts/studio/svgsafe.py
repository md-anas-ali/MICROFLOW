"""Sanitizer for AI-written SVG. AI art is untrusted input: only an allow-list of shapes/attributes survives.
No scripts, styles, images, filters, text, external references. Ids are namespaced per layer so gradients of
different layers can never collide."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", NS)
TAGS = {"g", "path", "circle", "ellipse", "rect", "line", "polyline", "polygon", "defs", "lineargradient",
        "radialgradient", "stop", "clippath", "mask", "use"}
ATTRS = {"id", "d", "cx", "cy", "r", "rx", "ry", "x", "y", "x1", "y1", "x2", "y2", "width", "height", "points",
         "fill", "stroke", "stroke-width", "stroke-linecap", "stroke-linejoin", "stroke-opacity", "fill-opacity",
         "opacity", "transform", "offset", "stop-color", "stop-opacity", "gradientunits", "gradienttransform",
         "fx", "fy", "clip-path", "mask", "href", "fill-rule", "clip-rule", "stroke-dasharray"}
MAX_BYTES, MAX_NODES = 24_000, 400
_NUM = re.compile(r"^[\s0-9eE+\-.,%a-zA-Z()#_/ :]*$")
_BAD_VALUE = re.compile(r"(javascript:|data:|http:|https:|<|>|url\s*\(\s*[^#\s)])", re.I)


class UnsafeSvg(ValueError):
    pass


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def sanitize_layer(markup: str, prefix: str) -> str:
    """Return safe inner SVG markup for one layer, ids prefixed with `prefix`. Raises UnsafeSvg."""
    s = str(markup or "").strip()
    if not s:
        raise UnsafeSvg("empty svg")
    if len(s.encode("utf-8")) > MAX_BYTES:
        raise UnsafeSvg("svg too large")
    if re.search(r"<!|<\?", s):
        raise UnsafeSvg("doctype/entity/processing instruction not allowed")
    s = re.sub(r"^\s*<svg[^>]*>|</svg>\s*$", "", s, flags=re.I)
    s = re.sub(r"\sxmlns(:\w+)?=\"[^\"]*\"", "", s)
    try:
        root = ET.fromstring(f'<g xmlns="{NS}">{s}</g>')
    except ET.ParseError as e:
        raise UnsafeSvg(f"not well-formed: {e}") from e
    ids: dict[str, str] = {}
    count = 0

    def walk(el):
        nonlocal count
        count += 1
        if count > MAX_NODES:
            raise UnsafeSvg("too many elements")
        tag = _local(el.tag)
        if tag not in TAGS and el is not root:
            raise UnsafeSvg(f"element <{tag}> not allowed")
        for k in list(el.attrib):
            kn = _local(k)
            if kn not in ATTRS:
                raise UnsafeSvg(f"attribute {kn} not allowed")
            v = el.attrib.pop(k)
            if _BAD_VALUE.search(v) or not _NUM.match(v) and kn not in ("d", "points"):
                raise UnsafeSvg(f"unsafe value in {kn}")
            if kn == "href":
                if not v.startswith("#"):
                    raise UnsafeSvg("external href")
            el.attrib[kn] = v
        if el.text and el.text.strip() and tag != "g":
            raise UnsafeSvg("text content not allowed")
        for c in list(el):
            walk(c)

    walk(root)
    for el in root.iter():
        if "id" in el.attrib:
            ids[el.attrib["id"]] = f"{prefix}{re.sub(r'[^A-Za-z0-9_-]', '', el.attrib['id'])}"
            el.attrib["id"] = ids[el.attrib["id"]]
    for el in root.iter():
        for k, v in list(el.attrib.items()):
            if k == "href":
                key = v[1:]
                if key not in ids:
                    raise UnsafeSvg("href to unknown id")
                el.attrib[k] = "#" + ids[key]
            elif "url(#" in v:
                el.attrib[k] = re.sub(r"url\(#([^)]+)\)", lambda m: f"url(#{ids[m.group(1)]})" if m.group(1) in ids else "none", v)
    out = "".join(ET.tostring(c, encoding="unicode") for c in root)
    out = re.sub(rf' xmlns(:\w+)?="{re.escape(NS)}"', "", out)
    return out


def sanitize_layers(layers, scene_idx: int):
    if not isinstance(layers, list) or not 1 <= len(layers) <= 6:
        raise UnsafeSvg("layers must be a list of 1-6 items")
    clean = []
    for i, ly in enumerate(layers):
        if not isinstance(ly, dict):
            raise UnsafeSvg("layer is not an object")
        an = ly.get("anim") if isinstance(ly.get("anim"), dict) else {"kind": "none"}
        kind = str(an.get("kind", "none"))
        if kind not in ("float", "pulse", "spin", "slide_in", "fade_in", "draw_on", "sway", "none"):
            kind = "none"
        def num(k, d, lo, hi):
            try:
                return max(lo, min(hi, float(an.get(k, d))))
            except (TypeError, ValueError):
                return d
        clean.append({"svg": sanitize_layer(ly.get("svg"), f"s{scene_idx}l{i}_"),
                      "talk": bool(ly.get("talk")),
                      "anim": {"kind": kind, "amp": num("amp", 6, 0, 20), "hz": num("hz", 0.6, 0.1, 2.0),
                               "deg": num("deg", 6, 0, 40), "dist": num("dist", 120, 0, 400),
                               "delay": num("delay", 0, 0, 3), "from": str(an.get("from", "left"))[:5]}})
    return clean
