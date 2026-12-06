import json, os, subprocess, sys, tempfile, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts")); sys.path.insert(0, str(ROOT))
from tests.studio import mock_ai
from studio import common, finder as F, svgsafe, sfx, bundle


class Redaction(unittest.TestCase):
    def test_secrets_never_logged(self):
        common.add_secret("super-secret-value-123")
        s = common.redact("url?key=abcdef123456&x=1 Bearer abcdefghijklmnop1234 super-secret-value-123 AIzaSyA1234567890abcdefghij")
        for bad in ("abcdef123456", "abcdefghijklmnop1234", "super-secret-value-123", "AIzaSyA1234567890abcdefghij"):
            self.assertNotIn(bad, s)


class FreeGuard(unittest.TestCase):
    def test_refusals(self):
        g = F.Finder.free_guard
        self.assertTrue(g("openrouter", "meta/llama:paid"))
        self.assertTrue(g("openrouter", "openrouter/auto"))
        self.assertTrue(g("google", "gemini-2.5-pro"))
        self.assertTrue(g("mistral", "mistral-small-latest"))
        self.assertIsNone(g("openrouter", "meta/llama-3.3-70b-instruct:free"))
        self.assertIsNone(g("groq", "llama-3.3-70b-versatile"))


class Fallback(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.a = mock_ai.serve(18091, "429"); cls.b = mock_ai.serve(18092, "ok")
        os.environ.update(GROQ_API_KEY="k-groq-12345678", OPENROUTER_API_KEY="k-or-12345678",
                          STUDIO_BASE_GROQ="http://127.0.0.1:18091/v1", STUDIO_BASE_OPENROUTER="http://127.0.0.1:18092/v1")
    @classmethod
    def tearDownClass(cls):
        cls.a.shutdown(); cls.b.shutdown()

    def test_rate_limited_provider_falls_through_and_paid_model_is_never_used(self):
        f = F.Finder()
        obj, who = f.ask("t", "sys", "Research the topic x", json_mode=True)
        self.assertEqual(who, "openrouter/meta/test-model:free")
        self.assertNotIn("paid/model", [c.model for c in f.discover("openrouter")])
        self.assertTrue(any(h["provider"] == "groq" and not h["ok"] for h in f.history))

    def test_invalid_answer_moves_to_next_model_and_budget_is_enforced(self):
        f = F.Finder()
        def reject(o): raise ValueError("bad")
        with self.assertRaises(common.PipelineError):
            f.ask("t", "sys", "Research the topic x", validate=reject, max_attempts=5)
        f2 = F.Finder(); f2.max_calls = 0
        with self.assertRaises(common.PipelineError):
            f2.ask("t", "sys", "x")

    def test_vision_queue_only_has_vision_models(self):
        f = F.Finder()
        self.assertTrue(all(c.vision for c in f.queue(need_vision=True)))


class Svg(unittest.TestCase):
    def test_malicious_svg_blocked(self):
        for bad in ('<g><script>1</script></g>', '<g><image href="http://x/a.png"/></g>', '<g><text>x</text></g>',
                    '<g onclick="x()"><circle r="2"/></g>', '<!DOCTYPE a [<!ENTITY b "c">]><g/>', '<g><use href="http://e/x.svg#a"/></g>',
                    '<g><circle r="3" fill="url(http://evil)"/></g>'):
            with self.assertRaises(svgsafe.UnsafeSvg): svgsafe.sanitize_layer(bad, "p_")

    def test_ids_are_namespaced(self):
        out = svgsafe.sanitize_layer('<g><defs><linearGradient id="a"><stop offset="0" stop-color="#fff"/></linearGradient></defs><rect width="5" height="5" fill="url(#a)"/></g>', "s1l0_")
        self.assertIn('id="s1l0_a"', out); self.assertIn("url(#s1l0_a)", out)


class Sfx(unittest.TestCase):
    def test_all_cues_render(self):
        with tempfile.TemporaryDirectory() as d:
            for c in sfx.CUES: self.assertTrue(sfx.write_cue(c, Path(d) / f"{c}.wav", 0.5).stat().st_size > 1000)


class Bundle(unittest.TestCase):
    def test_encrypted_bundle_round_trip_and_wrong_key_fails(self):
        payload = json.dumps({"vars": {"GROQ_API_KEY": "gsk_testvalue_12345678"}}).encode()
        enc = subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-md", "sha256", "-base64", "-A", "-pass", "env:MF_BUNDLE_KEY"],
                             input=payload, capture_output=True, env={**os.environ, "MF_BUNDLE_KEY": "right-key"}).stdout.decode()
        self.assertNotIn("gsk_", enc)
        with tempfile.TemporaryDirectory() as d:
            dest = str(Path(d) / "b.json")
            ok = subprocess.run([sys.executable, str(ROOT / "scripts/studio/bundle.py")], capture_output=True, text=True,
                                env={**os.environ, "MF_BUNDLE_ENC": enc, "MF_BUNDLE_KEY": "right-key", "MF_BUNDLE_FILE": dest})
            self.assertEqual(ok.returncode, 0); shown = "\n".join(l for l in (ok.stdout + ok.stderr).splitlines() if not l.startswith("::add-mask::"))   # add-mask lines are consumed by Actions
            self.assertNotIn("gsk_testvalue_12345678", shown)
            self.assertEqual(oct(os.stat(dest).st_mode & 0o777), "0o600")
            bad = subprocess.run([sys.executable, str(ROOT / "scripts/studio/bundle.py")], capture_output=True, text=True,
                                 env={**os.environ, "MF_BUNDLE_ENC": enc, "MF_BUNDLE_KEY": "wrong", "MF_BUNDLE_FILE": dest + "2"})
            self.assertNotEqual(bad.returncode, 0)


if __name__ == "__main__":
    unittest.main()
