"""End-to-end run of the library pipeline with a FAKE local model server and a FAKE renderer (no Chromium, no real LLM).
It proves the orchestration: stages -> voices -> storyboard -> scene programs -> audio -> QC repair -> final files."""
import http.server, json, os, shutil, subprocess, tempfile, threading, types, unittest
from pathlib import Path

import _bootstrap  # noqa: F401
from studio import library_pipeline as LP
from studio.finder import Finder

N = 3
SCRIPT = {"title": "পরীক্ষা শিরোনাম", "description": "একটি বিবরণ।", "tags": ["বাংলা"], "thumbText": "পরীক্ষা",
          "cast": [{"id": "c1", "name": "রহিম", "role": "farmer", "tags": ["old", "man", "village"]}, {"id": "c2", "name": "মিনা", "role": "girl", "tags": ["girl", "child"]}],
          "scenes": [{"narration": "এক গ্রামে এক বুড়ো কৃষক থাকতেন যিনি রোজ ভোরে মাঠে যেতেন",
                      "dialogue": [{"speaker": "c1", "text": "আজ আকাশটা কী সুন্দর", "emotion": "happy"}, {"speaker": "c2", "text": "দাদু আমিও যাব", "emotion": "laughing"}], "keywords": ["গ্রামে"]}
                     for _ in range(N)]}
BOARD = {"style": {"palette": {"accent": "#d2691e"}, "mood": "warm"},
         "scenes": [{"scene": i + 1, "intent": "x", "setting": "rural_day", "camera": {"move": "push_in", "zoom": 1.2},
                     "actors": [{"id": "c1", "x": 0.3, "y": 0.62, "h": 0.42, "emotion": "happy"}, {"id": "c2", "x": 0.7, "y": 0.66, "h": 0.3, "emotion": "laughing"}],
                     "props": ["plant"], "sfx_plan": [{"cue": "birds", "at": 0.1}, {"cue": "footsteps", "at": 0.4}], "ambient": "wind", "on_screen": "ভোর"} for i in range(N)]}
# the "model" forgets character c2 and invents a non-existent doodle: the pipeline must repair both
PROGRAM = {"background": {"kind": "rural_day"}, "camera": {"move": "push_in", "zoom": 1.2},
           "layers": [{"type": "peep", "character": "grandpa", "emotion": "happy", "x": 0.3, "y": 0.62, "h": 0.42, "anim": "float", "actor": "c1"},
                      {"type": "asset", "lib": "open_doodles", "id": "does_not_exist", "x": 0.7, "y": 0.6, "h": 0.3},
                      {"type": "asset", "lib": "open_doodles", "id": "plant", "x": 0.8, "y": 0.66, "h": 0.3, "anim": "sway"}]}
CALLS = []


class Fake(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        prompt = body["messages"][1]["content"]
        CALLS.append(prompt[:40])
        if "Collect the facts" in prompt: out = {"angle": "a", "facts": [{"claim": "c%d" % i, "confidence": "high", "why_sure": "w"} for i in range(4)]}
        elif "Write the script" in prompt: out = SCRIPT
        elif "Plan the whole video" in prompt: out = BOARD
        else: out = PROGRAM
        raw = json.dumps({"choices": [{"message": {"content": json.dumps(out, ensure_ascii=False)}}]}).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)


def fake_render(self, idxs, info):
    """Stands in for Remotion: a coloured video with a bright caption band, then the real mux step."""
    for i in idxs:
        d = info[i]["dur"]; anim = self.work / f"anim_{i}.mp4"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"testsrc2=s=270x480:d={d}:r=30", "-vf", "drawbox=y=380:w=270:h=50:color=white@0.9:t=fill,noise=alls=40:allf=t", "-pix_fmt", "yuv420p", str(anim)], check=True)
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(anim), "-i", str(self.work / f"audio_{i}.wav"), "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-c:a", "aac", "-ar", "48000",
                        "-vf", "scale=1080:1920", "-t", f"{d:.3f}", str(self.work / f"seg_{i}.mp4")], check=True)


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg needed")
class E2E(unittest.TestCase):
    def test_full_run(self):
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 18095), Fake); threading.Thread(target=srv.serve_forever, daemon=True).start()
        tmp = Path(tempfile.mkdtemp()); work, out = tmp / "w", tmp / "o"; work.mkdir(); out.mkdir()
        os.environ.update(STUDIO_FAKE_TTS="1", STUDIO_LOCAL_MODELS="0", STUDIO_BACKUP_PROVIDERS="google")
        for k in ("GEMINI_API_KEY", "GROQ_API_KEY"): os.environ.pop(k, None)
        rfp = LP.import_rfp(work, N)
        rfp.fetch_bgm = lambda cat: (_ for _ in ()).throw(RuntimeError("offline"))
        f = Finder(); f.set_runner("http://127.0.0.1:18095/v1", "fake", qwen=True, timeout=30, max_tokens=900)
        args = types.SimpleNamespace(topic="কৃষক", scenes=N, mode="storybook", category="", out=str(out))
        LP.Pipeline.render = fake_render
        p = LP.Pipeline(args, rfp, f, None, work, out)
        self.assertEqual(p.run(), 0)
        for name in ("final.mp4", "thumb.jpg", "studio_meta.json", "qc_report.json", "plan.json"):
            self.assertTrue((out / name).exists(), name)
        rep = json.loads((out / "qc_report.json").read_text()); meta = json.loads((out / "studio_meta.json").read_text())
        self.assertTrue(rep["ok"]); self.assertEqual(len(rep["scenes"]), N)
        self.assertTrue(all(s["pass"] for s in rep["scenes"]), rep["scenes"])
        # every scene program got BOTH characters (the missing one was put back) and the invented doodle was dropped
        for i in range(N):
            prog = json.loads((work / f"program_{i}.json").read_text())
            self.assertEqual({l["actor"] for l in prog["layers"] if l.get("actor")}, {"c1", "c2"})
            self.assertFalse(any(l.get("id") == "does_not_exist" for l in prog["layers"]))
            self.assertTrue(all(l.get("svg", "x").startswith(("<svg", "x")) for l in prog["layers"]))
            self.assertTrue(prog["subs"] and prog["env"]); self.assertTrue(prog["filters"]["paper"])
        self.assertIn("Credits:", meta["description"]); self.assertEqual(meta["video_mode"], "storybook")
        # per-character voices were used for 3 different speakers
        self.assertGreaterEqual(len(rep["voices"]), 3)
        dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(out / "final.mp4")], capture_output=True, text=True).stdout)
        self.assertGreater(dur, 3)
        srv.shutdown()


if __name__ == "__main__":
    unittest.main()
