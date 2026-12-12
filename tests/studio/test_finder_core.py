import http.server, json, threading, time, unittest

import _bootstrap  # noqa: F401
from studio import svgsafe
from studio.common import PipelineError, redact, add_secret
from studio.finder import Finder

SEEN = []


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        b = json.loads(self.rfile.read(int(self.headers["Content-Length"]))); SEEN.append(b)
        raw = json.dumps({"choices": [{"message": {"content": "<think>x</think>{\"ok\": 1}"}}]}).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)


class FinderLocal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 18096), H); threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def test_qwen_gets_no_think_and_gemma_does_not(self):
        f = Finder(); f.providers = []
        for qwen in (True, False):
            SEEN.clear(); f.set_runner("http://127.0.0.1:18096/v1", "m", qwen=qwen, timeout=10, max_tokens=500)
            obj, who = f.ask("t", "s", "hello", runner_ok=True)
            self.assertEqual(obj, {"ok": 1}); self.assertTrue(who.startswith("runner/"))
            self.assertEqual("/no_think" in SEEN[0]["messages"][1]["content"], qwen)
            self.assertEqual(SEEN[0]["max_tokens"], 500)

    def test_deadline_stops_local_use_then_no_backup_means_clear_error(self):
        f = Finder(); f.providers = []
        f.set_runner("http://127.0.0.1:18096/v1", "m", qwen=True, timeout=10, stage_minutes=0.0005)
        time.sleep(0.1)
        with self.assertRaises(PipelineError):
            f.ask("t", "s", "hello", runner_ok=True, max_attempts=2)

    def test_clear_runner(self):
        f = Finder(); f.providers = []; f.set_runner("http://127.0.0.1:18096/v1", "m", qwen=True); f.clear_runner()
        with self.assertRaises(PipelineError):
            f.ask("t", "s", "hello", runner_ok=True, max_attempts=2)

    def test_backup_providers_are_restricted(self):
        import os
        os.environ["STUDIO_BACKUP_PROVIDERS"] = "google,groq"
        try:
            self.assertEqual(Finder().providers, ["google", "groq"])
        finally:
            del os.environ["STUDIO_BACKUP_PROVIDERS"]

    def test_free_guard_refuses_paid_looking_models(self):
        for m in ("gpt-4-pro", "gemini-latest", "auto"):
            self.assertIsNotNone(Finder.free_guard("groq", m))
        self.assertIsNone(Finder.free_guard("groq", "llama-3.3-70b-versatile"))


class Svg(unittest.TestCase):
    def test_hostile_svg_is_rejected(self):
        for bad in ("<g><script>1</script></g>", '<g><image href="http://x/y.png"/></g>', '<g onclick="x()"><circle r="3"/></g>', '<g><circle r="3" style="fill:red"/></g>', "<g><text>hi</text></g>"):
            with self.assertRaises(svgsafe.UnsafeSvg): svgsafe.sanitize_layer(bad, "p")

    def test_safe_svg_passes(self):
        self.assertIn("circle", svgsafe.sanitize_layer('<g><circle cx="1" cy="2" r="3" fill="#ff0000"/></g>', "p"))


class Redact(unittest.TestCase):
    def test_secret_values_never_print(self):
        add_secret("sk-supersecretvalue123"); self.assertNotIn("supersecret", redact("key=sk-supersecretvalue123 ok"))


class DispatchEmbed(unittest.TestCase):
    def test_dispatch_py_stays_embeddable_in_the_workflow_node(self):
        from pathlib import Path
        src = (Path(__file__).resolve().parents[2] / "scripts" / "studio" / "dispatch.py").read_text()
        for bad in ("{{", "}}", "'''", "$"):
            self.assertNotIn(bad, src)
        self.assertIn("video_mode", src)


if __name__ == "__main__":
    unittest.main()
