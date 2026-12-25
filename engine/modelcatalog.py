"""ONE catalogue of every model the 3D pipeline can use: where it comes from, where ComfyUI expects it, how big it is, which licence it has.

Used by engine/render/hardware.py (which bundle fits this machine) and scripts/ci/models.py (downloads, cache keys, release mirroring).
Repos / file names were checked against the Hugging Face repositories when this file was written; if an upstream rename ever breaks a
download, this is the only place to change.

`dest` is the sub-folder of ENGINE_MODELS_DIR; scripts/ci/setup_comfyui.sh writes an extra_model_paths.yaml so ComfyUI reads that tree.
`hf_snapshot` entries are whole repositories that a Python library (transformers / kokoro / qwen_tts / tangoflux / faster-whisper) loads
itself through the shared HF cache (HF_HOME = ENGINE_MODELS_DIR/hf).
"""
from __future__ import annotations

WAN_REPACK = "Comfy-Org/Wan_2.2_ComfyUI_Repackaged"
QS_A14B = "QuantStack/Wan2.2-I2V-A14B-GGUF"
QS_5B = "QuantStack/Wan2.2-TI2V-5B-GGUF"
QS_T2V = "QuantStack/Wan2.2-T2V-A14B-GGUF"      # file names below follow the I2V repo layout; NOT checked against the repo - verify on first download

# file entries: (repo, path-in-repo, dest folder, local file name, size GB)
FILES: dict[str, tuple[str, str, str, str, float]] = {
    # ---- Wan 2.2 shared (Apache-2.0)
    "wan_umt5_fp8": (WAN_REPACK, "split_files/text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors", "text_encoders", "umt5_xxl_fp8_e4m3fn_scaled.safetensors", 6.7),
    "wan_vae_21": (WAN_REPACK, "split_files/vae/wan_2.1_vae.safetensors", "vae", "wan_2.1_vae.safetensors", 0.25),
    "wan_vae_22": (WAN_REPACK, "split_files/vae/wan2.2_vae.safetensors", "vae", "wan2.2_vae.safetensors", 1.4),
    # ---- Wan 2.2 I2V-A14B (two experts: high-noise then low-noise) + 4-step Lightning (lightx2v) LoRAs
    "wan_a14b_high_gguf_q4": (QS_A14B, "HighNoise/Wan2.2-I2V-A14B-HighNoise-Q4_K_M.gguf", "unet", "Wan2.2-I2V-A14B-HighNoise-Q4_K_M.gguf", 9.7),
    "wan_a14b_low_gguf_q4": (QS_A14B, "LowNoise/Wan2.2-I2V-A14B-LowNoise-Q4_K_M.gguf", "unet", "Wan2.2-I2V-A14B-LowNoise-Q4_K_M.gguf", 9.7),
    "wan_a14b_high_fp8": (WAN_REPACK, "split_files/diffusion_models/wan2.2_i2v_high_noise_14B_fp8_scaled.safetensors", "diffusion_models", "wan2.2_i2v_high_noise_14B_fp8_scaled.safetensors", 14.3),
    "wan_a14b_low_fp8": (WAN_REPACK, "split_files/diffusion_models/wan2.2_i2v_low_noise_14B_fp8_scaled.safetensors", "diffusion_models", "wan2.2_i2v_low_noise_14B_fp8_scaled.safetensors", 14.3),
    "wan_lightning_high": (WAN_REPACK, "split_files/loras/wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors", "loras", "wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors", 1.2),
    "wan_lightning_low": (WAN_REPACK, "split_files/loras/wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors", "loras", "wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors", 1.2),
    # ---- Wan 2.2 T2V-A14B (text -> video; two experts) + T2V 4-step Lightning LoRAs v1.1
    "wan_t2v_high_gguf_q4": (QS_T2V, "HighNoise/Wan2.2-T2V-A14B-HighNoise-Q4_K_M.gguf", "unet", "Wan2.2-T2V-A14B-HighNoise-Q4_K_M.gguf", 9.7),
    "wan_t2v_low_gguf_q4": (QS_T2V, "LowNoise/Wan2.2-T2V-A14B-LowNoise-Q4_K_M.gguf", "unet", "Wan2.2-T2V-A14B-LowNoise-Q4_K_M.gguf", 9.7),
    "wan_t2v_high_fp8": (WAN_REPACK, "split_files/diffusion_models/wan2.2_t2v_high_noise_14B_fp8_scaled.safetensors", "diffusion_models", "wan2.2_t2v_high_noise_14B_fp8_scaled.safetensors", 14.3),
    "wan_t2v_low_fp8": (WAN_REPACK, "split_files/diffusion_models/wan2.2_t2v_low_noise_14B_fp8_scaled.safetensors", "diffusion_models", "wan2.2_t2v_low_noise_14B_fp8_scaled.safetensors", 14.3),
    "wan_t2v_lightning_high": (WAN_REPACK, "split_files/loras/wan2.2_t2v_lightx2v_4steps_lora_v1.1_high_noise.safetensors", "loras", "wan2.2_t2v_lightx2v_4steps_lora_v1.1_high_noise.safetensors", 1.2),
    "wan_t2v_lightning_low": (WAN_REPACK, "split_files/loras/wan2.2_t2v_lightx2v_4steps_lora_v1.1_low_noise.safetensors", "loras", "wan2.2_t2v_lightx2v_4steps_lora_v1.1_low_noise.safetensors", 1.2),
    # ---- "best" quality: FLUX.1 schnell keyframe -> Wan 2.2 TI2V-5B image-to-video (both Apache-2.0)
    "flux_schnell_q4": ("city96/FLUX.1-schnell-gguf", "flux1-schnell-Q4_K_S.gguf", "unet", "flux1-schnell-Q4_K_S.gguf", 6.8),
    "flux_t5_fp8": ("comfyanonymous/flux_text_encoders", "t5xxl_fp8_e4m3fn.safetensors", "text_encoders", "t5xxl_fp8_e4m3fn.safetensors", 4.9),
    "flux_clip_l": ("comfyanonymous/flux_text_encoders", "clip_l.safetensors", "text_encoders", "clip_l.safetensors", 0.25),
    "flux_ae": ("Comfy-Org/Lumina_Image_2.0_Repackaged", "split_files/vae/ae.safetensors", "vae", "ae.safetensors", 0.34),
    "wan_5b_gguf_q4": (QS_5B, "Wan2.2-TI2V-5B-Q4_K_M.gguf", "unet", "Wan2.2-TI2V-5B-Q4_K_M.gguf", 3.4),
    # ---- Wan 2.1 T2V 1.3B GGUF Q4_K_M (free Colab T4 16GB VRAM)
    "wan_13b_unet_gguf": ("samuelchristlie/Wan2.1-T2V-1.3B-GGUF", "Wan2.1-T2V-1.3B-Q4_K_M.gguf", "unet", "Wan2.1-T2V-1.3B-Q4_K_M.gguf", 1.0),
    "wan_13b_umt5_gguf": ("Comfy-Org/Wan_2.2_ComfyUI_Repackaged", "split_files/text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors", "text_encoders", "umt5_xxl_fp8_e4m3fn_scaled.safetensors", 6.7),
    "wan_13b_vae": ("Comfy-Org/Wan-2.1", "split_files/vae/wan_2.1_vae.safetensors", "vae", "wan_2.1_vae.safetensors", 0.25),
}

WAN_13B_GGUF_REPOS: list[str] = [
    "samuelchristlie/Wan2.1-T2V-1.3B-GGUF",
    "calcuis/wan-1.3b-gguf",
    "off-grid-ai/Wan2.1-T2V-1.3B-GGUF",
]

def is_wan_13b_t2v(name: str) -> bool:
    """True only for the Wan 1.3B text-to-video diffusion GGUF (never the umt5 text encoder, VACE or Fun variants)."""
    n = name.rsplit("/", 1)[-1].lower()
    return n.endswith(".gguf") and all(k in n for k in ("wan", "t2v", "1.3b", "q4_k_m"))


# bundles = what one pipeline stage needs on disk
BUNDLES: dict[str, list[str]] = {
    "flux_schnell_gguf": ["flux_schnell_q4", "flux_t5_fp8", "flux_clip_l", "flux_ae"],
    "wan_5b_gguf": ["wan_5b_gguf_q4", "wan_umt5_fp8", "wan_vae_22"],
    "wan_13b_gguf": ["wan_13b_unet_gguf", "wan_13b_umt5_gguf", "wan_13b_vae"],
}

# whole-repo snapshots for library-loaded models
SNAPSHOTS: dict[str, tuple[str, float, str]] = {
    "whisper_tiny": ("Systran/faster-whisper-tiny", 0.15, "MIT"),
}

# Ollama tags (Qwen2.5 1.5B / 7B are Apache-2.0; the 3B uses the more restrictive Qwen research licence, so it is never picked automatically)
OLLAMA_MODELS = {"cpu": "qwen2.5:1.5b", "gpu": "qwen2.5:7b"}

COMFY_GGUF_NODE = "https://github.com/city96/ComfyUI-GGUF"


def bundle_size_gb(name: str) -> float:
    return round(sum(FILES[k][4] for k in BUNDLES[name]), 1)
