import json, os, tempfile, unittest
from pathlib import Path

import _bootstrap  # noqa: F401
from studio import casting, library_pipeline as LP, modes, sfx

PAL = modes.MODES["storybook"]["palette"]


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
        self.assertEqual(modes.resolve("1"), "storybook"); self.assertEqual(modes.resolve("Modern Motion Mode"), "modern"); self.assertEqual(modes.resolve(""), "explainer3d"); self.assertEqual(modes.resolve("3D"), "explainer3d")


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
