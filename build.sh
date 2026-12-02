#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

echo "▶ Installing engine dependencies (not bundled in the zip; installed by GitHub Actions)"
# (optional local run)
# (cd video_engine && npm ci)

echo "▶ Patching workflow v92 → v94"
node patch-workflow-v94.js

echo "▶ Creating MICROFLOW-v94-Universal-Studio.zip"
rm -f MICROFLOW-v94-Universal-Studio.zip
zip -r MICROFLOW-v94-Universal-Studio.zip \
  .github \
  video_engine \
  patch-workflow-v94.js \
  build.sh \
  -x 'video_engine/node_modules/*' \
  -x 'video_engine/.remotion/*'

echo "✅ Created:"
ls -lh MICROFLOW-v94-Universal-Studio.zip
ls -lh My_workflow_v94_Universal_Studio.json
