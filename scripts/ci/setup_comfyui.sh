#!/usr/bin/env bash
# Headless ComfyUI + ComfyUI-GGUF (needed for the GGUF FLUX / Wan 2.2 checkpoints). Model weights are NOT downloaded here (scripts/ci/models.py does that).
# usage: scripts/ci/setup_comfyui.sh [install-dir]      env: COMFYUI_REF (tag/branch, default: latest release tag), ENGINE_MODELS_DIR
set -euo pipefail
DIR="${1:-${COMFYUI_DIR:-$HOME/ComfyUI}}"
MODELS="${ENGINE_MODELS_DIR:-$HOME/.cache/microflow-models}"
if [ ! -f "$DIR/main.py" ]; then
  if [ -n "${COMFYUI_REF:-}" ]; then
    REF="$COMFYUI_REF"
  else
    # Avoid piping git ls-remote into `head -1` under `set -o pipefail` (causes SIGPIPE / exit 141).
    REFS="$(git ls-remote --tags --refs --sort=-v:refname https://github.com/comfyanonymous/ComfyUI 'v*')"
    REF="$(printf '%s\n' "$REFS" | sed -n '1s|.*refs/tags/||p')"
  fi
  echo "ComfyUI ref: ${REF:-master}"
  git clone --depth 1 ${REF:+--branch "$REF"} https://github.com/comfyanonymous/ComfyUI "$DIR"
fi
if [ ! -d "$DIR/custom_nodes/ComfyUI-GGUF" ]; then
  git clone --depth 1 https://github.com/city96/ComfyUI-GGUF "$DIR/custom_nodes/ComfyUI-GGUF"
else
  git -C "$DIR/custom_nodes/ComfyUI-GGUF" pull --ff-only 2>/dev/null || true
fi
python3 -m pip install --progress-bar off --prefer-binary --only-binary=sentencepiece -r "$DIR/requirements.txt" -r "$DIR/custom_nodes/ComfyUI-GGUF/requirements.txt"
test -d "$DIR/custom_nodes/ComfyUI-GGUF" || { echo "ERROR: ComfyUI-GGUF missing in custom_nodes/"; exit 1; }
python3 -c "import gguf; print('gguf package OK:', gguf.__file__)" || python3 -m pip install --progress-bar off gguf
python3 -m pip install -q --upgrade 'protobuf>=7.36.1,<8' 2>/dev/null || true
mkdir -p "$MODELS"/{unet,diffusion_models,text_encoders,vae,loras,checkpoints}
cat > "$DIR/extra_model_paths.yaml" <<YAML
microflow:
  base_path: $MODELS
  unet: unet
  diffusion_models: diffusion_models
  text_encoders: text_encoders
  clip: clip
  vae: vae
  loras: loras
  checkpoints: checkpoints
YAML
echo "ENGINE_COMFY_EXTRA_PATHS=$DIR/extra_model_paths.yaml" >> "${GITHUB_ENV:-/dev/null}"
echo "COMFYUI_DIR=$DIR" >> "${GITHUB_ENV:-/dev/null}"
echo "ComfyUI ready at $DIR (models: $MODELS)"
