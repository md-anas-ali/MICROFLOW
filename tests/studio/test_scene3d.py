"""Tests of the procedural 3D explainer: contract, auto-fix loop, fallback. The Node dry-run uses a stub THREE here (STUDIO_3D_STUB=1)
unless the real `three` package is installed in video_engine/node_modules, in which case the real one is used."""
import json, os, re, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace

import _bootstrap  # noqa: F401

os.environ["STUDIO_3D_STUB"] = "0" if (Path(__file__).resolve().parents[2] / "video_engine/node_modules/three").exists() else "1"
from studio import modes, pipeline3d as P3, prompts3d, scene3d as S
from studio.common import PipelineError

ROOT = Path(__file__).resolve().parents[2]
WORDS = [{"w": w, "start": i * 0.4, "end": i * 0.4 + 0.35} for i, w in enumerate("ধরো দুই টেরাবাইট খোলসটা সরালেই বেরিয়ে আসে ভেতরের স্তর".split())]
GOOD = re.search(r"```js\n(.*?)```", prompts3d.EXAMPLE, re.S).group(1)
RAW_DIR = {"camera": [{"at": 0, "look": "top_layer", "dist": 4}, {"at": "সরালেই", "look": "cells", "dist": 0.8, "az": 40}],
           "tracks": {"explode": [{"at": 0, "v": 0}, {"at": 4, "v": 1}]},
           "callouts": [{"anchor": "cells", "title": "মেমরি সেল", "sub": "ডেটা জমা থাকে", "n": 1, "from": 4, "to": 7}],
           "counters": [{"value": 494513, "label": "ছবি", "from": 0, "to": 3}]}


def good_program(code=GOOD, d=None):
    d = d or S.normalize_directives(RAW_DIR, WORDS, 4.0)
    return {"kind": "explainer3d", "w": 540, "h": 960, "fps": 30, "durationSec": 4.0, "palette": {"accent": "#38bdf8", "accent2": "#fb923c", "bg": "#06121a"}, "post": {},
            "code": code, "tracks": d["tracks"], "camera": d["camera"], "callouts": d["callouts"], "counters": d["counters"], "requiredAnchors": d["requiredAnchors"], "requiredTracks": d["requiredTracks"]}


class Contract(unittest.TestCase):
    def test_prompt_api_matches_the_toolkit(self):
        kit = (ROOT / "video_engine/src/three3d/kit.mjs").read_text(encoding="utf-8")
        have = set(re.findall(r"\bK\.(\w+)\s*=", kit)) | {"clamp01", "lerp", "ease"}
        doc = set(re.findall(r"\bK\.(\w+)", prompts3d.API_DOC))
        self.assertFalse(doc - have, "documented but missing in kit.mjs")
        self.assertFalse(have - doc, "in kit.mjs but not documented for the model")

    def test_mode_registered(self):
        self.assertEqual(modes.resolve("3d"), "explainer3d")
        self.assertIn("explainer3d", modes.MODES)

    def test_extract_code_handles_fences_and_exports(self):
        raw = "Sure!\n```javascript\nexport default function build(ctx){}\nfunction update(ctx){}\n```\nDone"
        c = S.extract_code(raw)
        self.assertNotIn("export", c); self.assertIn("function update", c)

    def test_word_timing_resolution(self):
        self.assertAlmostEqual(S.resolve_at(2, WORDS, 4.0), 0.8)
        self.assertAlmostEqual(S.resolve_at("সরালেই", WORDS, 4.0), 1.6)
        self.assertAlmostEqual(S.resolve_at(0.5, WORDS, 4.0), 2.0)
        self.assertIsNone(S.resolve_at("nope", WORDS, 4.0))

    def test_directives_are_clamped_and_complete(self):
        d = S.normalize_directives(RAW_DIR, WORDS, 4.0)
        self.assertEqual(d["camera"][0]["t"], 0.0); self.assertGreaterEqual(len(d["camera"]), 2)
        self.assertEqual(set(d["requiredAnchors"]), {"cells", "top_layer"}); self.assertEqual(d["requiredTracks"], ["explode"])
        self.assertTrue(d["counters"][0]["count"])
        bad = S.normalize_directives({"camera": [{"at": 0, "look": "x", "dist": 9999, "el": 500}], "callouts": [{"anchor": "a", "title": "english only", "from": 1}]}, WORDS, 4.0)
        self.assertEqual(bad["camera"][0]["dist"], 40); self.assertEqual(bad["callouts"], [])      # a callout must be Bangla

    def test_offscreen_callout_gets_a_camera_key(self):
        d = S.normalize_directives(RAW_DIR, WORDS, 4.0)
        self.assertTrue(S.fix_offscreen_camera(d, [{"id": "c1", "anchor": "cells", "t": 2.0}]))
        self.assertTrue(any(k["look"] == "cells" and k["t"] <= d["callouts"][0]["from"] for k in d["camera"]))

    def test_script_validator(self):
        v = P3.script_validator(2, 4, 40)
        ok = {"title": "t", "description": "d", "thumbText": "x", "scenes": [{"narration": "এটা কী? দেখো।", "show": "card", "keywords": ["দেখো"]}, {"narration": "ভেতরে তাকাও।", "show": "x"}]}
        self.assertEqual(v(ok)["scenes"][0]["keywords"], ["দেখো"])
        ok["scenes"][1]["narration"] = "ভেতরে 12 টি"
        with self.assertRaises(ValueError): v(ok)


class NodeCheck(unittest.TestCase):
    def setUp(self):
        self.w = Path(tempfile.mkdtemp())

    def test_prompt_example_passes_the_dry_run(self):
        r = S.node_check(good_program(), self.w)
        self.assertTrue(r["ok"], r)

    def test_errors_are_specific(self):
        r = S.node_check(good_program("function build(ctx){ let x = ; }\nfunction update(ctx){}"), self.w)
        self.assertFalse(r["ok"]); self.assertIn("line 1", r["errors"][0])
        r = S.node_check(good_program("function build(ctx){ K.studio(ctx.scene); }\nfunction update(ctx){ const r = Math.random(); }"), self.w)
        self.assertIn("Math.random", " ".join(r["errors"]))
        r = S.node_check(good_program("function build(ctx){\n K.studio(ctx.scene);\n nothingHere.x = 1;\n}\nfunction update(ctx){}"), self.w)
        self.assertIn("line 3", " ".join(r["errors"])); self.assertIn("nothingHere", " ".join(r["errors"]))
        r = S.node_check(good_program("function build(ctx){ K.studio(ctx.scene); ctx.scene.add(new THREE.Mesh()); }\nfunction update(ctx){}"), self.w)
        self.assertIn("never called for", " ".join(r["errors"]))        # anchors the director needs are missing

    def test_fallback_scene_always_passes(self):
        d = S.normalize_directives(RAW_DIR, WORDS, 4.0)
        r = S.node_check(good_program(S.fallback_code(d), d), self.w)
        self.assertTrue(r["ok"], r)
        d0 = S.normalize_directives({}, WORDS, 4.0)
        self.assertTrue(S.node_check(good_program(S.fallback_code(d0), d0), self.w)["ok"])


class FakeFinder:
    """Answers like a model that makes mistakes: each call returns the next scripted answer through the real validator."""
    def __init__(self, answers):
        self.answers, self.prompts = list(answers), []
    def ask(self, task, system, user, *, validate=None, json_mode=True, **kw):
        self.prompts.append(user)
        if not self.answers:
            raise PipelineError("no model answered")
        raw = self.answers.pop(0)
        return (validate(raw) if validate else raw), "fake/model"


def make_pipeline(answers, rounds=4):
    w = Path(tempfile.mkdtemp())
    os.environ["STUDIO_3D_FIX_ROUNDS"] = str(rounds)
    p = P3.Pipeline3D(SimpleNamespace(scenes=1, mode="explainer3d", topic="t", category=""), None, FakeFinder(answers), None, w, w)
    p.n = 1
    p.script_obj = {"scenes": [{"narration": "ধরো দুই টেরাবাইট", "show": "a card", "keywords": [], "numbers": []}]}
    p.vo = [{"dur": 3.6, "lines": [{"speaker": "narrator", "words": WORDS[:4]}]}]
    p.bible = {"subject": "card", "style": {"palette": {}}, "parts": [], "scenes": [{}]}
    p.dir = {0: S.normalize_directives(RAW_DIR, WORDS, 4.0)}
    p.pal = {"accent": "#38bdf8", "bg": "#06121a"}
    return p


class AutoFixLoop(unittest.TestCase):
    def test_error_goes_back_and_the_scene_is_fixed(self):
        broken1 = "```js\n// padding so the answer is not rejected as too short: xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx\nfunction build(ctx){ let x = ; }\nfunction update(ctx){}\nreturn {build, update};\n```"
        broken2 = "```js\n// padding so the answer is not rejected as too short: xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx\nfunction build(ctx){ K.studio(ctx.scene); undefinedThing(); }\nfunction update(ctx){ ctx.T('explode'); }\nreturn {build, update};\n```"
        p = make_pipeline([broken1, broken2, "```js\n" + GOOD + "```"])
        code = p.make_code(0)
        self.assertIsNotNone(code); self.assertIn("function update", code)
        pr = p.f.prompts
        self.assertEqual(len(pr), 3)
        self.assertIn("YOUR PREVIOUS CODE FAILED", pr[1]); self.assertIn("syntax error", pr[1]); self.assertIn("let x = ;", pr[1])      # error + previous code
        self.assertIn("undefinedThing", pr[2])                                                                                       # 2nd error reaches the model too
        self.assertEqual([e.get("ok") for e in p.fixlog[0]], [None, None, True])

    def test_gives_up_after_the_rounds_and_the_fallback_takes_over(self):
        bad = "```js\n// padding so the answer is not rejected as too short: xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx\nfunction build(ctx){ let x = ; }\nfunction update(ctx){}\n```"
        p = make_pipeline([bad] * 3, rounds=2)
        self.assertIsNone(p.make_code(0))
        p.scene_src = {}
        p.use_fallback(0, "syntax")
        self.assertEqual(p.scene_src[0], "procedural")
        self.assertTrue(S.node_check(p.program(0, p.dir[0], p.code[0]), p.work)["ok"])
        self.assertTrue(p.report["limits"])


if __name__ == "__main__":
    unittest.main()
