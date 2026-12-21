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
    # ---- FLUX.1 schnell (Apache-2.0)
    "flux_unet_gguf_q4": ("city96/FLUX.1-schnell-gguf", "flux1-schnell-Q4_K_S.gguf", "unet", "flux1-schnell-Q4_K_S.gguf", 6.8),
    "flux_unet_fp8": ("black-forest-labs/FLUX.1-schnell", "flux1-schnell.safetensors", "diffusion_models", "flux1-schnell.safetensors", 23.8),
    "flux_vae": ("black-forest-labs/FLUX.1-schnell", "ae.safetensors", "vae", "ae.safetensors", 0.34),
    "flux_clip_l": ("comfyanonymous/flux_text_encoders", "clip_l.safetensors", "text_encoders", "clip_l.safetensors", 0.25),
    "flux_t5_fp8": ("comfyanonymous/flux_text_encoders", "t5xxl_fp8_e4m3fn.safetensors", "text_encoders", "t5xxl_fp8_e4m3fn.safetensors", 4.9),
    # ---- Z-Image-Turbo (Apache-2.0): default keyframe model (IMAGE_MODEL=flux switches back)
    "zimage_unet": ("Comfy-Org/z_image_turbo", "split_files/diffusion_models/z_image_turbo_bf16.safetensors", "diffusion_models", "z_image_turbo_bf16.safetensors", 11.5),
    "zimage_text": ("Comfy-Org/z_image_turbo", "split_files/text_encoders/qwen_3_4b_fp8_mixed.safetensors", "text_encoders", "qwen_3_4b_fp8_mixed.safetensors", 7.5),
    "zimage_vae": ("Comfy-Org/z_image_turbo", "split_files/vae/ae.safetensors", "vae", "ae.safetensors", 0.34),
    # ---- Wan 2.2 shared (Apache-2.0)
    "wan_umt5_fp8": (WAN_REPACK, "split_files/text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors", "text_encoders", "umt5_xxl_fp8_e4m3fn_scaled.safetensors", 6.7),
    "wan_vae_21": (WAN_REPACK, "split_files/vae/wan_2.1_vae.safetensors", "vae", "wan_2.1_vae.safetensors", 0.25),
    "wan_vae_22": (WAN_REPACK, "split_files/vae/wan2.2_vae.safetensors", "vae", "wan2.2_vae.safetensors", 1.4),
    # ---- Wan 2.2 TI2V-5B (single model, 720p portrait 704x1280, 24 fps, 121 frames = 5 s)
    "wan_5b_gguf_q4": (QS_5B, "Wan2.2-TI2V-5B-Q4_K_M.gguf", "unet", "Wan2.2-TI2V-5B-Q4_K_M.gguf", 3.4),
    "wan_5b_fp16": (WAN_REPACK, "split_files/diffusion_models/wan2.2_ti2v_5B_fp16.safetensors", "diffusion_models", "wan2.2_ti2v_5B_fp16.safetensors", 10.0),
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
}

# bundles = what one pipeline stage needs on disk
BUNDLES: dict[str, list[str]] = {
    "flux_gguf": ["flux_unet_gguf_q4", "flux_vae", "flux_clip_l", "flux_t5_fp8"],
    "flux_fp8": ["flux_unet_fp8", "flux_vae", "flux_clip_l", "flux_t5_fp8"],
    "zimage": ["zimage_unet", "zimage_text", "zimage_vae"],
    "wan_5b": ["wan_5b_gguf_q4", "wan_vae_22", "wan_umt5_fp8"],
    "wan_5b_fp16": ["wan_5b_fp16", "wan_vae_22", "wan_umt5_fp8"],
    "wan_a14b_gguf": ["wan_a14b_high_gguf_q4", "wan_a14b_low_gguf_q4", "wan_lightning_high", "wan_lightning_low", "wan_vae_21", "wan_umt5_fp8"],
    "wan_t2v_gguf": ["wan_t2v_high_gguf_q4", "wan_t2v_low_gguf_q4", "wan_t2v_lightning_high", "wan_t2v_lightning_low", "wan_vae_21", "wan_umt5_fp8"],
    "wan_t2v_fp8": ["wan_t2v_high_fp8", "wan_t2v_low_fp8", "wan_t2v_lightning_high", "wan_t2v_lightning_low", "wan_vae_21", "wan_umt5_fp8"],
    "wan_a14b_fp8": ["wan_a14b_high_fp8", "wan_a14b_low_fp8", "wan_lightning_high", "wan_lightning_low", "wan_vae_21", "wan_umt5_fp8"],
}

# whole-repo snapshots for library-loaded models
SNAPSHOTS: dict[str, tuple[str, float, str]] = {
    "kokoro": ("hexgrad/Kokoro-82M", 0.35, "Apache-2.0"),
    "qwen3tts_0_6b": ("Qwen/Qwen3-TTS-12Hz-0.6B-Base", 2.5, "Apache-2.0"),
    "qwen3tts_1_7b": ("Qwen/Qwen3-TTS-12Hz-1.7B-Base", 5.0, "Apache-2.0"),
    "qwen3tts_tokenizer": ("Qwen/Qwen3-TTS-Tokenizer-12Hz", 0.7, "Apache-2.0"),
    "tangoflux": ("declare-lab/TangoFlux", 5.5, "NON-COMMERCIAL research only (Stability AI Community + WavCaps licences)"),
    "tangoflux_t5": ("google/flan-t5-large", 3.1, "Apache-2.0"),
    "whisper_small": ("Systran/faster-whisper-small", 0.5, "MIT"),
    "whisper_base": ("Systran/faster-whisper-base", 0.3, "MIT"),
    "whisper_tiny": ("Systran/faster-whisper-tiny", 0.15, "MIT"),
}

# Ollama tags (Qwen2.5 1.5B / 7B are Apache-2.0; the 3B uses the more restrictive Qwen research licence, so it is never picked automatically)
OLLAMA_MODELS = {"cpu": "qwen2.5:1.5b", "gpu": "qwen2.5:7b"}

COMFY_GGUF_NODE = "https://github.com/city96/ComfyUI-GGUF"


def bundle_size_gb(name: str) -> float:
    return round(sum(FILES[k][4] for k in BUNDLES[name]), 1)
