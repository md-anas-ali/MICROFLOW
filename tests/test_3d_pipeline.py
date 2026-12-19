import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine import config, runtime  # noqa: E402
from engine.render import hardware  # noqa: E402
from engine.visual import comfy, director  # noqa: E402


# ------------------------------------------------------------------ config + hardware
def test_defaults_keep_old_behaviour(monkeypatch):
    for k in ("LLM_BACKEND", "VIDEO_BACKEND", "TTS_BACKEND", "SFX_BACKEND", "ENABLE_AI_BROWSER"):
        monkeypatch.delenv(k, raising=False)
    assert config.llm_backend() == "gateway" and config.gateway_strict() and not config.uses_ollama()
    assert (config.video_backend(), config.tts_backend(), config.sfx_backend()) == ("auto", "auto", "auto")
    assert not config.ai_browser_enabled()


def test_ollama_backend_disables_gateway(monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "ollama")
    assert config.uses_ollama() and not config.gateway_enabled() and not config.gateway_strict()
    monkeypatch.setenv("LLM_BACKEND", "bogus")
    assert config.llm_backend() == "gateway"


@pytest.mark.parametrize("vram,tier,wan", [(0, "cpu", "none"), (8000, "gpu_lo", "5b"), (16000, "gpu_mid", "a14b-gguf"), (24000, "gpu_hi", "a14b-fp8")])
def test_tiers(monkeypatch, vram, tier, wan):
    monkeypatch.setenv("ENGINE_VRAM_MB", str(vram))
    monkeypatch.delenv("ENGINE_HW_TIER", raising=False)
    p = hardware.plan_models(hardware.detect_ml())
    assert p["tier"] == tier and p["wan"] == wan and p["wan_capable"] == (vram >= 6000)


def test_cpu_plan_never_picks_non_apache_qwen(monkeypatch):
    monkeypatch.setenv("ENGINE_VRAM_MB", "0")
    assert hardware.plan_models(hardware.detect_ml(), dry_run=True)["llm"] == "qwen2.5:1.5b"


# ------------------------------------------------------------------ workflows
def test_all_graphs_consistent():
    gs = [comfy.flux_graph("p", 1, 704, 1280), comfy.flux_graph("p", 1, 704, 1280, gguf=False), comfy.wan5b_graph("i.png", "m", 1, 704, 1280, 121),
          comfy.wana14b_graph("i.png", "m", 1, 480, 832, 81), comfy.wana14b_graph("i.png", "m", 1, 480, 832, 81, gguf=False, lightning=False)]
    for g in gs:
        assert comfy.validate_graph(g) == []
    bad = comfy.flux_graph("p", 1, 64, 64)
    bad["7"]["inputs"]["model"] = ["99", 0]
    assert comfy.validate_graph(bad)


def test_lightning_graph_uses_two_experts_and_four_steps():
    g = comfy.wana14b_graph("i.png", "m", 1, 480, 832, 81)
    ks = [n["inputs"] for n in g.values() if n["class_type"] == "KSamplerAdvanced"]
    assert [k["steps"] for k in ks] == [4, 4] and ks[0]["end_at_step"] == ks[1]["start_at_step"] == 2
    assert ks[0]["return_with_leftover_noise"] == "enable" and ks[1]["add_noise"] == "disable"
    assert sum(n["class_type"] == "LoraLoaderModelOnly" for n in g.values()) == 2
    assert g["1"]["class_type"] == "UnetLoaderGGUF"


def test_wan5b_frames_are_4k_plus_1():
    assert (comfy.video_geometry({"wan": "5b", "tier": "gpu_lo"})["frames"] - 1) % 4 == 0
    assert (comfy.video_geometry({"wan": "a14b-gguf", "tier": "gpu_mid"})["frames"] - 1) % 4 == 0


# ------------------------------------------------------------------ browser (pure parts)
def test_ssrf_guard():
    from engine.browser.driver import clean_url, is_public_url
    for u in ("http://127.0.0.1/", "http://localhost:8188", "http://169.254.169.254/", "http://10.1.2.3/", "file:///etc/passwd", "ftp://x.com", "javascript:alert(1)"):
        assert not is_public_url(u), u
    assert is_public_url("https://8.8.8.8/")
    assert clean_url("https://a.com/p?utm_source=x&id=3#f") == "https://a.com/p?id=3"


def test_distill_strips_noise():
    pytest.importorskip("bs4")
    from engine.browser.agent import distill
    d = distill("<title>T</title><nav>menu</nav><main><h1>Heart</h1><p>Beats.</p><script>x()</script><a href='/a?utm_x=1'>More</a></main>", "https://e.com")
    assert "menu" not in d["markdown"] and "x()" not in d["markdown"] and "Beats" in d["markdown"] and d["links"][0]["href"] == "https://e.com/a"


def test_agent_ignores_injected_actions():
    pytest.importorskip("bs4")
    from engine.browser.agent import ACTIONS
    assert set(ACTIONS) == {"search", "goto", "click", "fill", "extract", "done"}        # no eval / script / shell action exists


def test_research_cache_roundtrip(tmp_path):
    from engine.evolution.memory import Memory
    m = Memory(tmp_path / "m.json")
    m.remember_research("Heart", {"angle": "a", "facts": [{"claim": f"c{i}", "source": "u"} for i in range(4)], "sources": ["u"]})
    assert m.recall_research(" heart ")["facts"][0]["claim"] == "c0"
    assert "cookie" not in json.dumps(m.data).lower()


# ------------------------------------------------------------------ scene prompts, captions, ducking
def test_scene_prompt_validator_and_fallback():
    from engine.story import scene_prompts as sp
    v = sp.validator(2, [5.0, 6.0])
    out = v({"scenes": [{"keyframe_prompt": "x" * 30, "motion_prompt": "slow dolly in", "sfx": [{"cue": "whoosh", "at": 99}, {"cue": "nope", "at": 1}]},
                        {"keyframe_prompt": "y" * 30, "motion_prompt": "orbit left"}]})
    assert out[0]["sfx"] == [{"cue": "whoosh", "at": 4.7, "description": "whoosh"}]
    with pytest.raises(ValueError):
        v({"scenes": [{"keyframe_prompt": "x"}]})
    assert len(sp.fallback({"scenes": [{"narration": "a"}, {"narration": "b", "show": "heart"}]}, "zack_3d", [5, 5])) == 2


def test_captions_group_and_files(tmp_path):
    from engine.audio import captions as c
    words = [{"w": w, "start": i * 0.3, "end": i * 0.3 + 0.25} for i, w in enumerate("The heart beats a hundred thousand times. Every day!".split())]
    ch = c.group(words)
    assert all(len(x["words"]) <= 3 for x in ch) and all(a["end"] <= b["start"] + 1e-6 for a, b in zip(ch, ch[1:]))
    srt = c.write_srt(ch, tmp_path / "a.srt").read_text()
    assert "-->" in srt and srt.startswith("1\n")
    ass = c.write_ass(ch, tmp_path / "a.ass", 1080, 1920).read_text()
    assert "PlayResX: 1080" in ass and "\\kf" in ass


def test_sfx_ducking_dips_under_voice():
    from engine.audio import soundscape as ss
    sr = ss.SR
    v = np.zeros(sr * 3, dtype=np.float32)
    v[sr // 2: 2 * sr] = 0.5 * np.sin(2 * np.pi * 200 * np.arange(int(1.5 * sr)) / sr)
    g = ss.duck_gain(v, len(v))
    assert g[sr] < 0.7 and g[int(2.9 * sr)] > 0.98


def test_tangoflux_requires_license_ack(monkeypatch):
    from engine.audio import sfx
    monkeypatch.delenv("TANGOFLUX_NONCOMMERCIAL_OK", raising=False)
    ok, why = sfx.tango_available()
    assert not ok and "non-commercial" in why
    assert sfx.prepare({"whoosh": ""})["backend"] == "synth"


def test_tts_chain(monkeypatch):
    from engine import languages
    from engine.audio import voice
    monkeypatch.delenv("ENGINE_TTS_ORDER", raising=False)
    monkeypatch.delenv("TTS_BACKEND", raising=False)
    assert voice.tts_chain(languages.get("en")) == ["kokoro", "edge"]
    assert voice.tts_chain(languages.get("bn")) == ["edge"]                      # Bangla: no open model supports it
    monkeypatch.setenv("TTS_BACKEND", "edge")
    assert voice.tts_chain(languages.get("en")) == ["edge"]


def test_runtime_stage_always_releases():
    calls = []
    runtime.register_unloader("t", lambda: calls.append(1))
    with pytest.raises(RuntimeError):
        with runtime.stage("boom"):
            raise RuntimeError("x")
    runtime.unregister_unloader("t")
    assert len(calls) >= 2                                                    # once before the stage, once after the failure


# ------------------------------------------------------------------ end to end against a fake ComfyUI
@pytest.mark.skipif(subprocess.run(["which", "ffmpeg"], capture_output=True).returncode != 0, reason="needs ffmpeg")
def test_prerender_ai3d_against_fake_comfy(tmp_path, monkeypatch):
    from fake_comfy import FakeComfy
    from engine import languages
    from engine.visual import dispatch
    fake = FakeComfy(tmp_path)
    monkeypatch.setenv("COMFYUI_URL", fake.url)
    monkeypatch.setenv("ENGINE_MODELS_DIR", str(tmp_path / "models"))
    monkeypatch.setattr(comfy, "have_models", lambda plan, root=None: [])
    monkeypatch.setenv("AI3D_MAX_CLIPS", "2")
    plan = hardware.plan_models({"tier": "gpu_lo", "vram_mb": 8000}, dry_run=True)
    assert plan["wan"] == "5b"
    studio = dispatch.VisualStudio(None, {"limits": []}, languages.get("en"), tmp_path, "heart")
    prompts = [{"keyframe_prompt": "a glowing 3D heart " * 3, "motion_prompt": "slow dolly in", "sfx": []}] * 2
    try:
        failed = studio.prerender_ai3d([0, 1], prompts, [2.0, 3.5], plan, dry_run=True)
    finally:
        fake.close()
    assert failed == [] and set(studio.ai3d) == {0, 1}
    kinds = [{n["class_type"] for n in g.values()} for g in fake.graphs]
    assert sum("SaveImage" in k for k in kinds) == 2 and sum("SaveVideo" in k for k in kinds) >= 2          # 2 keyframes, >= 2 clips
    clip_graph = next(g for g in fake.graphs if any(n["class_type"] == "SaveVideo" for n in g.values()))
    assert clip_graph["7"]["inputs"]["image"] == "uploaded.png" and fake.freed >= 1
    # the clips turn into exactly-timed frames for the compositor
    from engine.visual import motion
    out = tmp_path / "frames_0"
    n = motion.render_ai3d(studio.ai3d[0]["clips"], 0, 2.0, 24, 360, 640, tmp_path, out)
    assert n == 48


def test_missing_gguf_node_is_reported(tmp_path, monkeypatch):
    from fake_comfy import FakeComfy
    fake = FakeComfy(tmp_path, nodes={"UNETLoader", "KSampler"})
    monkeypatch.setenv("COMFYUI_URL", fake.url)
    try:
        assert "UnetLoaderGGUF" in comfy.missing_nodes(comfy.flux_graph("p", 1, 64, 64))
    finally:
        fake.close()
