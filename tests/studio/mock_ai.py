"""Offline mock of free AI providers for tests. Port A: always HTTP 429 (simulates an exhausted free quota).
Port B: a working OpenRouter-style provider (zero-price ':free' vision model)."""
import json, sys, threading
from http.server import BaseHTTPRequestHandler, HTTPServer

TEXTS = ["আপনি কি জানেন পৃথিবীর সবচেয়ে বড় প্রাণী কোনটি এবং সে কত বড় হয় আজ আমরা সেটাই দেখব",
         "নীল তিমি পৃথিবীর সবচেয়ে বড় প্রাণী এবং তার হৃদয় একটি ছোট গাড়ির মতো বড় হয়ে থাকে",
         "এই তিমি প্রতিদিন কয়েক টন খুব ছোট চিংড়ি জাতীয় প্রাণী খেয়ে বেঁচে থাকে সমুদ্রের গভীরে",
         "তাহলে বলুন তো আপনার মতে সমুদ্রে আর কোন প্রাণী আমাদের অবাক করে দিতে পারে মন্তব্যে জানান"]
STATE = {"qc_fail_once": set(), "calls": []}
SVG = ('{"layers":[{"svg":"<g><defs><radialGradient id=\\"g\\"><stop offset=\\"0\\" stop-color=\\"#f59e0b\\"/><stop offset=\\"1\\" stop-color=\\"#ec4899\\"/></radialGradient></defs>'
       '<circle cx=\\"0\\" cy=\\"-10\\" r=\\"85\\" fill=\\"url(#g)\\"/><rect x=\\"-120\\" y=\\"85\\" width=\\"240\\" height=\\"26\\" rx=\\"13\\" fill=\\"#38bdf8\\"/></g>",'
       '"anim":{"kind":"float","amp":7,"hz":0.6}},{"svg":"<g><circle cx=\\"-110\\" cy=\\"-120\\" r=\\"14\\" fill=\\"#ffffff\\" fill-opacity=\\"0.6\\"/></g>","anim":{"kind":"pulse","amp":8,"hz":0.8}}]}')

def answer(sysm, user, n_images):
    STATE["calls"].append(("img" if n_images else "txt", user[:40]))
    if n_images:
        bad = any(t[:25] in user for t in TEXTS[2:3]) and "fail3" not in STATE["qc_fail_once"]
        if bad:
            STATE["qc_fail_once"].add("fail3")
            return json.dumps({"pass": False, "score": 3, "issues": [{"type": "off_style", "severity": "major", "detail": "colours differ from palette"}], "fix_hint": "use palette accent colours only"})
        return json.dumps({"pass": True, "score": 9, "issues": [], "fix_hint": ""})
    if "Research the topic" in user:
        return json.dumps({"angle": "blue whale", "facts": [{"claim": "Blue whale is the largest animal", "confidence": "high", "why_sure": "any encyclopedia"}] * 4, "avoid": [], "visual_ideas": []})
    if "-scene YouTube Shorts script" in user:
        return json.dumps({"title": "পৃথিবীর সবচেয়ে বড় প্রাণী", "description": "নীল তিমি নিয়ে ছোট তথ্য।", "tags": ["তিমি", "বিজ্ঞান"], "thumbText": "সবচেয়ে বড় প্রাণী",
                           "scenes": [{"text": t, "say": t, "keywords": [t.split()[3]], "fact_ref": "blue whale"} for t in TEXTS]})
    if "You are the art director" in user:
        sc = [{"scene": 1, "intent": "hook", "shot": "shark-like sea animal", "visual": "shark", "camera": "push_in", "emotion": "surprised", "character_pose": {"show": False}, "sfx_cue": "whoosh", "on_screen": "জানেন কি", "cards": []},
              {"scene": 2, "intent": "size", "shot": "big circle vs small car", "visual": "custom", "camera": "pan_right", "emotion": "happy", "character_pose": {"show": True, "x": -250, "y": 480, "scale": 0.6}, "sfx_cue": "pop", "on_screen": "", "cards": [{"title": "ওজন", "value": "অনেক টন", "color": "#f59e0b", "meter": 0.9}]},
              {"scene": 3, "intent": "food", "shot": "tiny shrimp swarm", "visual": "custom", "camera": "pull_out", "emotion": "thinking", "character_pose": {"show": False}, "sfx_cue": "tick", "on_screen": "", "cards": []},
              {"scene": 4, "intent": "question", "shot": "guide asks", "visual": "character", "camera": "static", "emotion": "happy", "character_pose": {"show": True}, "sfx_cue": "ding", "on_screen": "", "cards": []}]
        return json.dumps({"style": {"name": "ocean flat", "palette": {"bg_top": "#06202e", "bg_bottom": "#0c3b52", "accent": "#38bdf8", "accent2": "#f59e0b", "ink": "#e2f3f9", "light": "#67e8f9"}, "mood": "calm", "line_style": "flat", "theme": "dark"},
                           "character": {"name": "রিয়া", "role": "guide", "skin": "#b9794a", "shirt": "#0ea5e9", "personality": "curious", "appears_in": [2, 4]}, "scenes": sc})
    if "Draw the artwork" in user:
        return SVG
    return "{}"

class H(BaseHTTPRequestHandler):
    mode = "ok"
    def log_message(self, *a): pass
    def _send(self, code, obj):
        b = json.dumps(obj).encode(); self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        if self.mode == "429" and self.path.endswith("/models"):
            return self._send(200, {"data": [{"id": "llama-3.3-70b-versatile"}]})
        if self.path.endswith("/models"):
            return self._send(200, {"data": [{"id": "meta/test-model:free", "pricing": {"prompt": "0", "completion": "0", "image": "0"}, "architecture": {"input_modalities": ["text", "image"]}},
                                              {"id": "paid/model", "pricing": {"prompt": "0.001", "completion": "0.002"}, "architecture": {"input_modalities": ["text"]}}]})
        self._send(404, {})
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0)); body = json.loads(self.rfile.read(n) or b"{}")
        if self.mode == "429": return self._send(429, {"error": "quota"})
        msgs = body.get("messages", [])
        user = msgs[-1]["content"]; imgs = 0
        if isinstance(user, list): imgs = sum(1 for p in user if p.get("type") == "image_url"); user = "".join(p.get("text", "") for p in user)
        self._send(200, {"choices": [{"message": {"content": answer(msgs[0]["content"], user, imgs)}}]})

def serve(port, mode):
    h = type("HH", (H,), {"mode": mode}); s = HTTPServer(("127.0.0.1", port), h)
    threading.Thread(target=s.serve_forever, daemon=True).start(); return s
if __name__ == "__main__":
    serve(18081, "429"); serve(18082, "ok"); print("mock up", flush=True)
    threading.Event().wait()
