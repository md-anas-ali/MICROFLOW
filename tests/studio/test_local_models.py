import hashlib, json, os, stat, sys, tempfile, textwrap, unittest
from pathlib import Path

import _bootstrap  # noqa: F401
from studio import local_models as LM


def make_release(tmp: Path, name: str, data: bytes, part: int):
    """A fake release directory: parts + manifest, exactly like upload_models.sh writes."""
    rel = tmp / "release"; rel.mkdir()
    parts = []
    for i in range(0, len(data), part):
        chunk = data[i:i + part]; pn = f"{name}.part{i // part:03d}"
        (rel / pn).write_bytes(chunk)
        parts.append({"name": pn, "bytes": len(chunk), "sha256": hashlib.sha256(chunk).hexdigest()})
    (rel / f"{name}.manifest.json").write_text(json.dumps({"file": name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(), "parts": parts}))
    return rel


class FetchMerge(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.data = os.urandom(50_000)
        self.spec = LM.ModelSpec("t", "t", "t.gguf", "x/y", 1, 40_000, 60_000, True, 512, 60)
        self.rel = make_release(self.tmp, "t.gguf", self.data, 12_000)
        self.work = self.tmp / "work"; self.work.mkdir()
        os.environ["STUDIO_MODEL_HF_FALLBACK"] = "0"

    def fetch(self, name, out):
        src = self.rel / name
        if not src.exists():
            raise LM.ModelUnavailable("missing " + name)
        out.write_bytes(src.read_bytes())

    def test_merge_is_exact_and_parts_are_deleted(self):
        p = LM.fetch_model(self.spec, self.work, self.fetch)
        self.assertEqual(p.read_bytes(), self.data)
        self.assertEqual([f.name for f in self.work.iterdir()], ["t.gguf"])      # no part / manifest / tmp left behind

    def test_corrupt_part_is_detected(self):
        bad = self.rel / "t.gguf.part001"; bad.write_bytes(b"x" * bad.stat().st_size)
        with self.assertRaises(LM.ModelUnavailable):
            LM.fetch_model(self.spec, self.work, self.fetch)
        self.assertFalse((self.work / "t.gguf").exists())

    def test_missing_release_without_fallback(self):
        (self.rel / "t.gguf.manifest.json").unlink()
        with self.assertRaises(LM.ModelUnavailable):
            LM.fetch_model(self.spec, self.work, self.fetch)

    def test_part_size_limit_under_2gib(self):
        self.assertLess(LM.PART_BYTES, 2 * 1024 ** 3)


FAKE_SERVER = textwrap.dedent("""\
    #!/usr/bin/env python3
    import sys, json, http.server
    port = int(sys.argv[sys.argv.index("--port") + 1])
    if "--cache-ram" in sys.argv and "REJECT_CACHE_RAM" in __import__("os").environ: sys.exit(2)
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            self.send_response(200); self.end_headers(); self.wfile.write(b'{"status":"ok"}')
    http.server.HTTPServer(("127.0.0.1", port), H).serve_forever()
""")


class ServerLifecycle(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.server = self.tmp / "llama-server"; self.server.write_text(FAKE_SERVER); self.server.chmod(0o755)
        self.model = self.tmp / "m.gguf"; self.model.write_bytes(b"0" * 10)
        self.spec = LM.ModelSpec("t", "t-label", "m.gguf", "x/y", 1, 1, 100, True, 256, 30)

    def test_start_then_stop_frees_port(self):
        r = LM.start_server(self.spec, self.model, self.server, port=18091)
        self.assertFalse(LM._port_free(18091))
        LM.stop_server(r, wait_s=10)
        self.assertTrue(LM._port_free(18091))

    def test_old_llama_without_cache_ram_flag_still_starts(self):
        os.environ["REJECT_CACHE_RAM"] = "1"
        try:
            r = LM.start_server(self.spec, self.model, self.server, port=18092)
            LM.stop_server(r, wait_s=10)
        finally:
            del os.environ["REJECT_CACHE_RAM"]

    def test_models_load_strictly_one_at_a_time(self):
        m = LM.Manager(self.tmp)
        m.server = self.server
        LM.SPECS["a"] = LM.ModelSpec("a", "a", "m.gguf", "x/y", 1, 1, 100, True, 256, 30)
        LM.SPECS["b"] = LM.ModelSpec("b", "b", "m.gguf", "x/y", 1, 1, 100, False, 256, 30)
        LM.fetch_model = lambda spec, work, fetch=None: self.model                       # noqa: E731  (file already there)
        LM.PORT = 18093
        seen = []
        orig = LM.start_server
        LM.start_server = lambda spec, model, server, port=18093: (seen.append(("start", spec.key, LM._port_free(18093))), orig(spec, model, server, port))[1]
        try:
            with m.session("a") as ra:
                self.assertIsNotNone(ra)
            with m.session("b") as rb:
                self.assertIsNotNone(rb)
        finally:
            LM.start_server = orig
        # when "b" started, the port of "a" was already free again -> never two models in RAM together
        self.assertEqual([x[2] for x in seen], [True, True])

    def test_ram_guard_skips_a_model_that_does_not_fit(self):
        m = LM.Manager(self.tmp)
        big = LM.SPECS["qwen14"]
        orig = LM.mem_total_gb
        LM.mem_total_gb = lambda: 7.0
        try:
            self.assertIn("RAM", m.usable("qwen14") or "")
            with m.session("qwen14") as r:
                self.assertIsNone(r)                                                # backup providers take over
        finally:
            LM.mem_total_gb = orig

    def test_specs_are_the_three_requested_q4_k_m_models(self):
        self.assertEqual(LM.SPECS["gemma"].filename, "gemma-3-12b-it-Q4_K_M.gguf")
        self.assertEqual(LM.SPECS["qwen14"].filename, "Qwen3-14B-Q4_K_M.gguf")
        self.assertEqual(LM.SPECS["qwen8"].filename, "Qwen3-8B-Q4_K_M.gguf")


if __name__ == "__main__":
    unittest.main()
