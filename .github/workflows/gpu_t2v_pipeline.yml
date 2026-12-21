name: GPU Text-to-Video Pipeline

# ---------------------------------------------------------------------------
# Required repository secret
#   GPU_RUNNER_PAT      Fine-grained PAT for THIS repo, "Administration: read & write"
#                       (used to mint runner registration tokens and list runners)
# Optional provider secrets (any subset; several accounts = comma separated)
#   MODAL_TOKENS, HF_TOKENS / HF_TOKEN, KAGGLE_KEYS, LIGHTNING_API_KEYS,
#   SATURN_API_TOKENS, PAPERSPACE_API_KEYS, CUSTOM_GPU_WAKE_WEBHOOKS
#   (formats: docs/FREE_GPU_SETUP.md). GPU is mandatory: with no usable provider the run fails.
# Optional repository variable
#   T2V_COMMAND         your Text-to-Video command (or pass it as the run input)
# ---------------------------------------------------------------------------

on:
  workflow_dispatch:
    inputs:
      prompt:
        description: "Text prompt for video generation"
        required: false
        default: ""
      t2v_command:
        description: "Shell command that runs your T2V generation (overrides vars.T2V_COMMAND)"
        required: false
        default: ""
      min_vram_gb:
        description: "Minimum GPU memory (GB) the node must expose"
        required: false
        default: "16"

concurrency:
  group: gpu-t2v-${{ github.ref }}
  cancel-in-progress: false

permissions:
  contents: write          # create/update GitHub Releases (model cache + outputs)

env:
  MODEL_TAG: model-cache-v1
  OUTPUT_TAG: t2v-outputs-latest

jobs:
  # ------------------------------------------------------------------------
  # JOB 1 - wake the highest-priority free cloud GPU (no CPU fallback)
  # ------------------------------------------------------------------------
  prepare_and_dispatch:
    runs-on: ubuntu-latest
    timeout-minutes: 60
    outputs:
      runs_on: ${{ steps.wake.outputs.runs_on }}
      use_gpu: ${{ steps.wake.outputs.use_gpu }}
    steps:
      - uses: actions/checkout@v4

      - uses: actions/setup-python@v5
        with:
          python-version: "3.11"

      - name: Wake a free GPU (fails if none can be had - no CPU fallback)
        id: wake
        env:
          GH_TOKEN: ${{ secrets.GPU_RUNNER_PAT }}
          MODAL_TOKENS: ${{ secrets.MODAL_TOKENS }}
          HF_TOKENS: ${{ secrets.HF_TOKENS }}
          HF_TOKEN: ${{ secrets.HF_TOKEN }}
          KAGGLE_KEYS: ${{ secrets.KAGGLE_KEYS }}
          LIGHTNING_API_KEYS: ${{ secrets.LIGHTNING_API_KEYS }}
          SATURN_API_TOKENS: ${{ secrets.SATURN_API_TOKENS }}
          PAPERSPACE_API_KEYS: ${{ secrets.PAPERSPACE_API_KEYS }}
          CUSTOM_GPU_WAKE_WEBHOOKS: ${{ secrets.CUSTOM_GPU_WAKE_WEBHOOKS }}
          HF_SPACE_HARDWARE: ${{ vars.HF_SPACE_HARDWARE }}
          MODAL_GPU: ${{ vars.MODAL_GPU }}
          LIGHTNING_MACHINE: ${{ vars.LIGHTNING_MACHINE }}
        run: python scripts/wake_gpu_pool.py

  # ------------------------------------------------------------------------
  # JOB 2 - runs ON the cloud GPU (ephemeral self-hosted runner)
  # ------------------------------------------------------------------------
  gpu_local_t2v:
    needs: prepare_and_dispatch
    if: needs.prepare_and_dispatch.result == 'success'
    runs-on: ${{ fromJSON(needs.prepare_and_dispatch.outputs.runs_on) }}
    timeout-minutes: 300
    env:
      GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
      T2V_MODEL_DIR: ${{ github.workspace }}/.t2v_models
      T2V_OUTPUT_DIR: ${{ github.workspace }}/.t2v_outputs
      HF_HOME: ${{ github.workspace }}/.t2v_models/hf          # HF-format weights land in the cache dir
      TORCH_HOME: ${{ github.workspace }}/.t2v_models/torch
    steps:
      - uses: actions/checkout@v4

      - name: Restore cached models from GitHub Release (${{ env.MODEL_TAG }})
        run: |
          mkdir -p "$T2V_MODEL_DIR" "$T2V_OUTPUT_DIR"
          python3 gpu_infra/release_sync.py restore --tag "$MODEL_TAG" --dest "$T2V_MODEL_DIR"

      - name: Detect VRAM and choose a profile (no GPU names)
        run: |
          MB=$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits 2>/dev/null | sort -nr | head -1 | tr -d ' ' || true)
          if [ -z "${MB:-}" ]; then
            MB=$(python3 -c "import torch;print(max(torch.cuda.get_device_properties(i).total_memory for i in range(torch.cuda.device_count()))//(1024*1024))" 2>/dev/null || echo 0)
          fi
          MB=${MB:-0}
          # Profiles are purely memory-based. Tune thresholds to your pipeline.
          if   [ "$MB" -eq 0 ];     then PROFILE=cpu     # no GPU: CPU fallback
          elif [ "$MB" -lt 12288 ]; then PROFILE=low     # offload everything, low resolution
          elif [ "$MB" -lt 24576 ]; then PROFILE=mid     # partial offload
          else                           PROFILE=high    # full-GPU, highest quality
          fi
          [ "$PROFILE" = cpu ] && echo "::warning::No GPU visible - running on CPU"
          echo "T2V_VRAM_MB=$MB"      >> "$GITHUB_ENV"
          echo "T2V_PROFILE=$PROFILE" >> "$GITHUB_ENV"
          echo "VRAM: ${MB} MB -> profile '$PROFILE'"

      - name: Run Text-to-Video generation
        env:
          T2V_PROMPT: ${{ inputs.prompt }}
          T2V_COMMAND: ${{ inputs.t2v_command || vars.T2V_COMMAND }}
        run: |
          # =====================================================================
          # >>> PLUG IN YOUR EXISTING T2V EXECUTION COMMAND HERE <<<
          #
          # Set it via the `t2v_command` run input, the repo variable T2V_COMMAND,
          # or replace the block below with a literal command, e.g.
          #     python3 -m engine <your-existing-args> --prompt "$T2V_PROMPT"
          #
          # Variables available to your command:
          #   T2V_PROMPT       prompt text from the workflow input
          #   T2V_VRAM_MB      detected VRAM in MB
          #   T2V_PROFILE      low | mid | high  (memory-based)
          #   T2V_MODEL_DIR    put / download model weights here  -> cached to model-cache-v1
          #   T2V_OUTPUT_DIR   write videos + checkpoints here    -> uploaded to t2v-outputs-latest
          #   HF_HOME, TORCH_HOME already point inside T2V_MODEL_DIR, so Hugging Face /
          #   torch downloads are cached automatically.
          # =====================================================================
          if [ -z "${T2V_COMMAND:-}" ]; then
            echo "::error::No T2V command configured. Set the t2v_command input or the T2V_COMMAND repo variable."
            exit 1
          fi
          bash -euo pipefail -c "$T2V_COMMAND"

      - name: Upload NEW model weights to ${{ env.MODEL_TAG }}
        if: always()
        run: python3 gpu_infra/release_sync.py push-models --tag "$MODEL_TAG" --src "$T2V_MODEL_DIR"

      - name: Upload clips / checkpoints to ${{ env.OUTPUT_TAG }}
        if: always()
        run: python3 gpu_infra/release_sync.py push-outputs --tag "$OUTPUT_TAG" --src "$T2V_OUTPUT_DIR" --run-id "${{ github.run_id }}"

      - name: Request node self-shutdown (success OR failure)
        if: always()
        run: touch "${GPU_SHUTDOWN_FLAG:-/tmp/gpu_shutdown_requested}"

  # ------------------------------------------------------------------------
  # JOB 3 - verify uploads (woken runners are --ephemeral and shut themselves down)
  # ------------------------------------------------------------------------
  finalize:
    needs: [prepare_and_dispatch, gpu_local_t2v]
    if: always()
    runs-on: ubuntu-latest
    timeout-minutes: 20
    steps:
      - uses: actions/checkout@v4

      - uses: actions/setup-python@v5
        with:
          python-version: "3.11"

      - name: Verify release assets
        if: needs.gpu_local_t2v.result == 'success'
        env:
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
        run: |
          python3 gpu_infra/release_sync.py verify --tag "$OUTPUT_TAG" --run-id "${{ github.run_id }}" --min-assets 1
          python3 gpu_infra/release_sync.py verify --tag "$MODEL_TAG" --min-assets 0
