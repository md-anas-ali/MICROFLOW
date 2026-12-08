import json, os, tempfile, unittest
from pathlib import Path

import _bootstrap  # noqa: F401
from studio import assetlib, casting, library_pipeline as LP, modes, scene_program as SP, sfx
from studio.assetlib import Library

PAL = modes.MODES["storybook"]["palette"]


class Assets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lib = Library()

    def test_catalog_has_all_libraries(self):
        libs = {i["lib"] for i in self.lib.items}
        self.assertTrue({"open_peeps", "open_doodles", "humaaans", "lucide"} <= libs)

    def test_every_vendored_file_resolves_and_is_safe(self):
        for it in self.lib.items:
            if it["lib"] == "open_peeps":
                layer = {"type": "peep", "character": it["character"], "emotion": it["emotion"]}
            elif it["lib"] == "lucide":
                layer = {"type": "icon", "name": it["id"]}
            else:
                layer = {"type": "asset", "lib": it["lib"], "id": it["id"], "variant": "a"}
            r = self.lib.resolve(layer)
            self.assertTrue(r["svg"].lower().startswith("<svg"), it["id"])

    def test_modes_use_the_requested_libraries(self):
        self.assertTrue({"open_peeps", "open_doodles"} <= set(self.lib.libs_for("storybook")))
        self.assertTrue({"humaaans", "lucide"} <= set(self.lib.libs_for("modern")))

    def test_dropin_pack_is_loaded_and_unsafe_files_rejected(self):
        d = Path(tempfile.mkdtemp()); (d / "dropin" / "ill").mkdir(parents=True)
        (d / "catalog.json").write_text(json.dumps({"libs": {}, "items": []}))
        (d / "dropin" / "ill" / "ok.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><circle r="3"/></svg>')
        (d / "dropin" / "ill" / "bad.svg").write_text('<svg viewBox="0 0 1 1"><script>alert(1)</script></svg>')
        lib = Library(d)
        self.assertEqual([i["id"] for i in lib.items], ["ill/ok"])

    def test_credits_include_humaaans_when_used(self):
        lib = Library()
        lib.resolve({"type": "asset", "lib": "humaaans", "id": "standing3", "variant": "a"})
        self.assertTrue(any("Humaaans" in c for c in lib.credit_lines()))


class Program(unittest.TestCase):
    def setUp(self):
        self.lib = Library()

    def norm(self, layers, mode="storybook"):
        return SP.normalize({"layers": layers}, mode=mode, lib=self.lib, dur=6.0, actors=["c1"], palette=PAL, scene_idx=0)

    def test_unknown_ids_and_unsafe_svg_are_dropped_not_fatal(self):
        out = self.norm([{"type": "peep", "character": "nobody"}, {"type": "icon", "name": "sun", "x": 5, "h": 9},
                         {"type": "svg", "markup": "<g><script>x</script></g>"}, {"type": "svg", "markup": '<g><circle r="5" fill="#ff0000"/></g>'}])
        self.assertEqual([l["type"] for l in out["layers"]], ["icon", "svg"])
        self.assertLessEqual(out["layers"][0]["x"], 1.0)
        self.assertLessEqual(out["layers"][0]["h"], 0.9)
        self.assertEqual(len(out["dropped"]), 2)

    def test_no_usable_layer_raises(self):
        with self.assertRaises(ValueError):
            self.norm([{"type": "peep", "character": "nobody"}])

    def test_asset_from_wrong_mode_library_is_rejected(self):
        out = self.norm([{"type": "asset", "lib": "humaaans", "id": "standing3"}, {"type": "icon", "name": "sun"}], mode="storybook")
        self.assertEqual([l["type"] for l in out["layers"]], ["icon"])

    def test_map_keeps_time_and_destination_separate(self):
        out = self.norm([{"type": "map", "from": [90, 24], "to": [-0.1, 51.5], "to_": 1, "from_": 0, "x": .5, "y": .5, "h": .4}], mode="modern")
        L = out["layers"][0]
        self.assertEqual(L["dest"], [-0.1, 51.5]); self.assertIsInstance(L["to"], float)

    def test_fallback_program_is_a_real_picture(self):
        for mode in ("storybook", "modern"):
            p = SP.fallback_program(mode=mode, lib=self.lib, actors_cast=[{"id": "c1", "peep": "farmer"}, {"id": "c2", "peep": "girl"}], palette=PAL, dur=5)
            self.assertEqual(len(p["layers"]), 2)


class Casting(unittest.TestCase):
    def test_every_character_gets_a_different_voice_profile(self):
        v = casting.cast_voices([{"id": "c1", "tags": ["old", "man"]}, {"id": "c2", "tags": ["old", "man"]}, {"id": "c3", "tags": ["girl"]}, {"id": "c4", "tags": ["woman"]}])
        prof = [(x["voice"], x["pitch"], x["rate"]) for x in v.values()]
        self.assertEqual(len(prof), len(set(prof)))
        self.assertTrue(all(x["voice"].startswith("bn-") for x in v.values()))

    def test_scene_voice_timeline_and_subtitles(self):
        os.environ["STUDIO_FAKE_TTS"] = "1"
        d = Path(tempfile.mkdtemp())
        voices = casting.cast_voices([{"id": "c1", "tags": ["man"]}])
        lines = [{"speaker": "narrator", "text": "এক দুই তিন চার পাঁচ ছয় সাত আট"}, {"speaker": "c1", "text": "আমি এখানে আছি"}]
        r = casting.make_scene_voice(lines, voices, d / "v.wav", d / "l.mp3")
        self.assertEqual(len(r["lines"]), 2)
        self.assertLess(r["lines"][0]["end"], r["lines"][1]["start"])
        subs = casting.subtitle_chunks(r["lines"])
        self.assertTrue(all(len(s["words"]) <= 6 for s in subs))
        self.assertTrue(all(a["end"] <= b["start"] + 1e-6 for a, b in zip(subs, subs[1:])))
        self.assertAlmostEqual(r["dur"], r["lines"][-1]["end"] + casting.GAP, delta=0.05)


class Validators(unittest.TestCase):
    def good(self):
        sc = lambda: {"narration": "এক গ্রামে এক বুড়ো থাকতেন", "dialogue": [{"speaker": "c1", "text": "আমি এখানে আছি", "emotion": "happy"}], "keywords": ["গ্রামে"]}
        return {"title": "শিরোনাম", "description": "বিবরণ", "thumbText": "থাম্ব", "tags": ["a"], "cast": [{"id": "x", "name": "রহিম", "tags": ["old", "man"]}], "scenes": [sc(), sc()]}

    def test_script_ok(self):
        o = LP.script_validator(2, 4, 40)(self.good())
        self.assertEqual(o["cast"][0]["id"], "c1")

    def test_script_rejects_digits_english_and_wrong_count(self):
        v = LP.script_validator(2, 4, 40)
        g = self.good(); g["scenes"][0]["narration"] = "১২ সালে 5 জন"
        with self.assertRaises(ValueError): v(g)
        g = self.good(); g["scenes"][0]["narration"] = "english only"
        with self.assertRaises(ValueError): v(g)
        g = self.good(); g["scenes"].pop()
        with self.assertRaises(ValueError): v(g)

    def test_board_clamps_and_filters(self):
        v = LP.board_validator(1, ["c1"], "storybook")
        o = v({"style": {"palette": {"accent": "red", "ink": "#112233"}}, "scenes": [{"setting": "moon", "camera": {"move": "zoom", "zoom": 9},
               "actors": [{"id": "c1", "x": 4}, {"id": "zz"}], "sfx_plan": [{"cue": "thunder", "at": 3}, {"cue": "laser"}], "ambient": "rain"}]})
        s = o["scenes"][0]
        self.assertEqual(o["style"]["palette"]["ink"], "#112233"); self.assertEqual(o["style"]["palette"]["accent"], PAL["accent"])
        self.assertEqual((s["setting"], s["camera"]["move"], s["camera"]["zoom"]), ("rural_day", "push_in", 1.35))
        self.assertEqual([a["id"] for a in s["actors"]], ["c1"]); self.assertLessEqual(s["actors"][0]["x"], 0.88)
        self.assertEqual([p["cue"] for p in s["sfx_plan"]], ["thunder"]); self.assertEqual(s["ambient"], "rain")

    def test_mode_aliases(self):
        self.assertEqual(modes.resolve("1"), "storybook"); self.assertEqual(modes.resolve("Modern Motion Mode"), "modern"); self.assertEqual(modes.resolve(""), "storybook")


class Sfx(unittest.TestCase):
    def test_audio_mix_has_voice_sfx_and_ambient(self):
        import numpy as np
        from studio import audio_mix
        os.environ["STUDIO_FAKE_TTS"] = "1"
        d = Path(tempfile.mkdtemp())
        casting.make_scene_voice([{"speaker": "narrator", "text": "এক দুই তিন চার"}], casting.cast_voices([]), d / "v.wav", d / "l.mp3")
        r = audio_mix.mix_scene(d / "v.wav", 4.0, [{"cue": "thunder", "at": 1.0, "gain": .6}, {"cue": "nope", "at": 0}], "rain", d / "m.wav")
        self.assertEqual(r["cues"], ["rain", "thunder"]); self.assertLessEqual(r["peak"], 1.0)


if __name__ == "__main__":
    unittest.main()
