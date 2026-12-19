#!/usr/bin/env bash
# Reclaim disk on a GitHub-hosted runner (~25-30 GB) before / after the heavy model stages. Safe to run twice; never fails the job.
set -u
before=$(df -BG --output=avail / | tail -1 | tr -dc '0-9')
if [ "${1:-}" != "--light" ]; then
  sudo rm -rf /usr/share/dotnet /usr/local/lib/android /opt/ghc /opt/hostedtoolcache/CodeQL /usr/local/share/boost /usr/share/swift /usr/local/.ghcup 2>/dev/null
  sudo apt-get clean >/dev/null 2>&1
  docker system prune -af >/dev/null 2>&1 || true
fi
sudo rm -rf "${RUNNER_TEMP:-/tmp}"/engine_work/b_* "${RUNNER_TEMP:-/tmp}"/engine_work/frames_* 2>/dev/null
pip cache purge >/dev/null 2>&1 || true
rm -rf ~/.cache/pip ~/.npm/_cacache 2>/dev/null
after=$(df -BG --output=avail / | tail -1 | tr -dc '0-9')
echo "disk: ${before}G -> ${after}G free"
exit 0
