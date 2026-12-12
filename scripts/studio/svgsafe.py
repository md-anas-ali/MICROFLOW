"""Sanitizer for AI-written SVG. AI art is untrusted input: only an allow-list of shapes/attributes survives.
No scripts, styles, images, text, external references. Only two harmless filter primitives (blur, drop shadow) are allowed
so the art can have soft glows and shadows. Ids are namespaced per layer so gradients of different layers can never collide.

Error messages are written for the MODEL: they say what is wrong and where, so the pipeline can send them back and the
model can fix its own code."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", NS)
TAGS = {"g", "path", "circle", "ellipse", "rect", "line", "polyline", "polygon", "defs", "lineargradient",
        "radialgradient", "stop", "clippath", "mask", "use", "filter", "fegaussianblur", "fedropshadow", "pattern"}
# SVG is case-sensitive for these names; the checker works on lower-case, so write the canonical spelling back
CANON_TAG = {"lineargradient": "linearGradient", "radialgradient": "radialGradient", "clippath": "clipPath",
             "fegaussianblur": "feGaussianBlur", "fedropshadow": "feDropShadow"}
CANON_ATTR = {"gradientunits": "gradientUnits", "gradienttransform": "gradientTransform", "stddeviation": "stdDeviation",
              "patternunits": "patternUnits", "patterntransform": "patternTransform", "spreadmethod": "spreadMethod",
              "clippathunits": "clipPathUnits", "maskunits": "maskUnits"}
ATTRS = {"id", "d", "cx", "cy", "r", "rx", "ry", "x", "y", "x1", "y1", "x2", "y2", "width", "height", "points",
         "fill", "stroke", "stroke-width", "stroke-linecap", "stroke-linejoin", "stroke-opacity", "fill-opacity",
         "opacity", "transform", "offset", "stop-color", "stop-opacity", "gradientunits", "gradienttransform",
         "fx", "fy", "clip-path", "mask", "href", "fill-rule", "clip-rule", "stroke-dasharray", "stroke-miterlimit",
         "stroke-dashoffset", "spreadmethod", "stddeviation", "dx", "dy", "flood-color", "flood-opacity", "filter",
         "patternunits", "patterntransform", "clippathunits", "maskunits", "r", "fr"}
MAX_BYTES, MAX_NODES = 40_000, 700
_NUM = re.compile(r"^[\s0-9eE+\-.,%a-zA-Z()#_/ :]*$")
_PATH = re.compile(r"^[MmLlHhVvCcSsQqTtAaZz0-9eE+\-.,\s]*$")
_BAD_VALUE = re.compile(r"(javascript:|data:|http:|https:|<|>|url\s*\(\s*[^#\s)])", re.I)


class UnsafeSvg(ValueError):
    pass


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


_TAG_RE = re.compile(r"<(/?)([A-Za-z][A-Za-z0-9:_-]*)([^<>]*?)(/?)>")


def autoclose(markup: str) -> str:
    """Cheap repair of the commonest slip of a small/CPU model: forgotten or stray closing tags, bare '&'.
    Never adds anything that was not asked for; the result still goes through the strict checker."""
    out, stack, pos = [], [], 0
    s = re.sub(r"&(?!(?:amp|lt|gt|quot|apos|#\d+);)", "&amp;", markup)
    for m in _TAG_RE.finditer(s):
        out.append(s[pos:m.start()]); pos = m.end()
        closing, name, rest, selfc = m.group(1), m.group(2), m.group(3), m.group(4)
        if selfc or rest.rstrip().endswith("/"):
            out.append(m.group(0)); continue
        if not closing:
            stack.append(name); out.append(m.group(0)); continue
        if name in stack:                                   # close everything opened after it, then it
            while stack and stack[-1] != name:
                out.append(f"</{stack.pop()}>")
            stack.pop(); out.append(m.group(0))
        # else: a stray closing tag -> dropped
    out.append(s[pos:])
    out.extend(f"</{n}>" for n in reversed(stack))
    return "".join(out)


def _parse(s: str):
    try:
        return ET.fromstring(f'<g xmlns="{NS}">{s}</g>'), None
    except ET.ParseError as e:
        line_col = getattr(e, "position", (1, 0))
        col = max(0, line_col[1] - len('<g xmlns="%s">' % NS)) if line_col[0] == 1 else 0
        near = s[max(0, col - 40):col + 40].replace("\n", " ")
        return None, f"not well-formed XML ({str(e).split(':')[0]}) near: ...{near}..."


def sanitize_layer(markup: str, prefix: str, max_bytes: int | None = None) -> str:
    """Return safe inner SVG markup for one layer, ids prefixed with `prefix`. Raises UnsafeSvg."""
    s = str(markup or "").strip()
    if not s:
        raise UnsafeSvg("empty svg")
    if len(s.encode("utf-8")) > (max_bytes or MAX_BYTES):
        raise UnsafeSvg(f"svg too large (limit {(max_bytes or MAX_BYTES) // 1000} KB): use fewer, simpler shapes")
    if re.search(r"<!|<\?", s):
        raise UnsafeSvg("doctype/entity/processing instruction not allowed")
    s = re.sub(r"^\s*<svg[^>]*>|</svg>\s*$", "", s, flags=re.I)
    s = re.sub(r"\sxmlns(:\w+)?=\"[^\"]*\"", "", s)
    root, err = _parse(s)
    if root is None:
        root, err2 = _parse(autoclose(s))                 # one lenient attempt before telling the model to redo it
        if root is None:
            raise UnsafeSvg(err)
    ids: dict[str, str] = {}
    count = 0

    def walk(el):
        nonlocal count
        count += 1
        if count > MAX_NODES:
            raise UnsafeSvg(f"too many elements (limit {MAX_NODES}): draw fewer, simpler shapes")
        tag = _local(el.tag)
        if tag not in TAGS and el is not root:
            raise UnsafeSvg(f"element <{tag}> is not allowed (allowed: g path circle ellipse rect line polyline polygon defs linearGradient radialGradient stop clipPath mask use filter feGaussianBlur feDropShadow pattern; no text, image, style, script, animate)")
        if el is not root and tag in CANON_TAG:
            el.tag = f"{{{NS}}}{CANON_TAG[tag]}"
        for k in list(el.attrib):
            kn = _local(k)
            if kn not in ATTRS:
                raise UnsafeSvg(f"attribute '{kn}' is not allowed on <{tag}> (no style/class/on* attributes; use fill, stroke, opacity, transform)")
            v = el.attrib.pop(k)
            if kn == "d":
                if not _PATH.match(v) or _BAD_VALUE.search(v):
                    raise UnsafeSvg("path data 'd' has characters that are not path commands/numbers")
            elif kn == "points":
                if not _PATH.match(v):
                    raise UnsafeSvg("'points' must contain numbers only")
            elif _BAD_VALUE.search(v) or not _NUM.match(v):
                raise UnsafeSvg(f"unsafe or invalid value in {kn}")
            if kn == "href":
                if not v.startswith("#"):
                    raise UnsafeSvg("external href is not allowed (only href=\"#id\")")
            el.attrib[CANON_ATTR.get(kn, kn)] = v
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
                    raise UnsafeSvg(f"href points to an id that does not exist ({key})")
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
