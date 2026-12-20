#!/usr/bin/env bash
# gpu_infra/bootstrap.sh
# =====================
# Runs INSIDE the cloud GPU node (started by gpu_infra/dispatcher.py).
#
#   1. detect VRAM dynamically (nvidia-smi, torch.cuda fallback) - no GPU names
#   2. install + register an EPHEMERAL GitHub Actions runner (takes exactly one job)
#   3. wait for the job to finish (or for the max-lifetime watchdog)
#   4. shut the node down immediately, on success, error, or signal
#
# Required env (set by the dispatcher):
#   REPO_URL RUNNER_TOKEN RUNNER_LABELS
# Optional env:
#   MIN_VRAM_GB (default 0)  MAX_LIFETIME_MIN (default 330)  PROVIDER  RUN_ID
set -uo pipefail

: "${REPO_URL:?}" "${RUNNER_TOKEN:?}" "${RUNNER_LABELS:?}"
MIN_VRAM_GB="${MIN_VRAM_GB:-0}"
MAX_LIFETIME_MIN="${MAX_LIFETIME_MIN:-330}"
PROVIDER="${PROVIDER:-generic}"
RUN_ID="${RUN_ID:-manual}"
RUNNER_DIR="${RUNNER_DIR:-/opt/actions-runner}"
FLAG="${GPU_SHUTDOWN_FLAG:-/tmp/gpu_shutdown_requested}"   # workflow's last step touches this
SUDO=""; [ "$(id -u)" -ne 0 ] && command -v sudo >/dev/null && SUDO="sudo"

log() { echo "[bootstrap $(date -u +%H:%M:%S)] $*"; }

# --------------------------------------------------------------------------- #
# guaranteed shutdown  (runs on EXIT no matter what)
# --------------------------------------------------------------------------- #
SHUTTING_DOWN=0
shutdown_self() {
  [ "$SHUTTING_DOWN" -eq 1 ] && return; SHUTTING_DOWN=1
  log "shutting down node (provider=$PROVIDER) to stop credit burn"
  [ -n "${RUNNER_PID:-}" ] && kill "$RUNNER_PID" 2>/dev/null
  sync
  case "$PROVIDER" in
    runpod)  command -v runpodctl >/dev/null && [ -n "${RUNPOD_POD_ID:-}" ] && runpodctl remove pod "$RUNPOD_POD_ID" ;;
    vastai)  command -v vastai >/dev/null && [ -n "${CONTAINER_ID:-}" ] && \
             vastai destroy instance "$CONTAINER_ID" --api-key "${CONTAINER_API_KEY:-}" ;;
  esac
  # VM-style hosts (Paperspace / Saturn / Lightning etc.). Harmless inside plain containers.
  if [ -d /run/systemd/system ]; then $SUDO shutdown -h now 2>/dev/null || $SUDO poweroff 2>/dev/null; fi
  # NOTE: the workflow's `finalize` job calls `dispatcher.py terminate` as the authoritative
  # teardown, so providers that cannot self-delete (Kaggle, Modal, HF Spaces...) are covered.
  exit 0
}
trap shutdown_self EXIT INT TERM

# --------------------------------------------------------------------------- #
# watchdog: absolute max lifetime, in case the runner never connects / job hangs
# --------------------------------------------------------------------------- #
( sleep $((MAX_LIFETIME_MIN * 60)); echo "[bootstrap] max lifetime reached"; kill -TERM $$ ) &
WATCHDOG_PID=$!

# --------------------------------------------------------------------------- #
# 1. VRAM detection (hardware agnostic)
# --------------------------------------------------------------------------- #
detect_vram_mb() {
  local mb=""
  if command -v nvidia-smi >/dev/null 2>&1; then
    mb=$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits 2>/dev/null | sort -nr | head -1 | tr -d ' ')
  fi
  if [ -z "$mb" ] && command -v python3 >/dev/null 2>&1; then
    mb=$(python3 - <<'PY' 2>/dev/null
try:
    import torch
    if torch.cuda.is_available():
        print(max(torch.cuda.get_device_properties(i).total_memory
                  for i in range(torch.cuda.device_count())) // (1024 * 1024))
except Exception:
    pass
PY
)
  fi
  echo "${mb:-0}"
}

# --------------------------------------------------------------------------- #
# 2. base tools
# --------------------------------------------------------------------------- #
install_base() {
  if command -v apt-get >/dev/null 2>&1; then
    export DEBIAN_FRONTEND=noninteractive
    $SUDO apt-get update -qq
    $SUDO apt-get install -y -qq curl git jq ca-certificates tar python3 python3-pip ffmpeg \
      libicu-dev >/dev/null 2>&1 || log "apt install had warnings"
  fi
  for t in curl tar; do command -v "$t" >/dev/null || { log "missing $t"; exit 1; }; done
}
install_base

VRAM_MB=$(detect_vram_mb)
log "detected max VRAM: ${VRAM_MB} MB"
if [ "$VRAM_MB" -le 0 ]; then log "ERROR: no CUDA GPU visible"; exit 1; fi
if [ "$VRAM_MB" -lt $((MIN_VRAM_GB * 1024)) ]; then
  log "ERROR: ${VRAM_MB} MB < required ${MIN_VRAM_GB} GB; exiting so the dispatcher rotates to the next account"
  exit 1
fi

# --------------------------------------------------------------------------- #
# 3. install + register the ephemeral runner
# --------------------------------------------------------------------------- #
case "$(uname -m)" in
  x86_64) ARCH=x64 ;; aarch64|arm64) ARCH=arm64 ;; *) log "unsupported arch"; exit 1 ;;
esac
VER=$(curl -fsSL https://api.github.com/repos/actions/runner/releases/latest | grep -m1 '"tag_name"' | sed -E 's/.*"v([^"]+)".*/\1/')
[ -z "$VER" ] && { log "could not resolve runner version"; exit 1; }
log "installing actions runner v$VER ($ARCH)"
$SUDO mkdir -p "$RUNNER_DIR" && $SUDO chown "$(id -u)":"$(id -g)" "$RUNNER_DIR"
cd "$RUNNER_DIR" || exit 1
curl -fsSL -o runner.tgz "https://github.com/actions/runner/releases/download/v${VER}/actions-runner-linux-${ARCH}-${VER}.tar.gz" || exit 1
tar xzf runner.tgz && rm -f runner.tgz
[ -x ./bin/installdependencies.sh ] && $SUDO ./bin/installdependencies.sh >/dev/null 2>&1

# Variables the job will see (the runner loads ./.env into every job's environment).
cat > .env <<EOF
T2V_VRAM_MB=${VRAM_MB}
GPU_PROVIDER=${PROVIDER}
GPU_SHUTDOWN_FLAG=${FLAG}
EOF

export RUNNER_ALLOW_RUNASROOT=1
./config.sh --unattended --ephemeral --replace --disableupdate \
  --url "$REPO_URL" --token "$RUNNER_TOKEN" \
  --labels "$RUNNER_LABELS" --name "gpu-${RUN_ID}-$(hostname | cut -c1-20)" || { log "runner config failed"; exit 1; }

# --------------------------------------------------------------------------- #
# 4. run the job, then die
# --------------------------------------------------------------------------- #
rm -f "$FLAG"
./run.sh &
RUNNER_PID=$!
log "runner started (pid $RUNNER_PID); waiting for one job"

while kill -0 "$RUNNER_PID" 2>/dev/null; do
  if [ -f "$FLAG" ]; then
    log "shutdown requested by workflow; giving the runner 45s to report the job result"
    for _ in $(seq 1 45); do kill -0 "$RUNNER_PID" 2>/dev/null || break; sleep 1; done
    break
  fi
  sleep 5
done

kill "$WATCHDOG_PID" 2>/dev/null
log "runner finished"
exit 0     # EXIT trap -> shutdown_self
