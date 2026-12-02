#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
node patch-workflow-v94.js
rm -f MICROFLOW-v94-Universal-Studio.zip
zip -r MICROFLOW-v94-Universal-Studio.zip .github video_engine patch-workflow-v94.js build.sh -x 'video_engine/node_modules/*' -x 'video_engine/out/*' -x 'video_engine/public/*'
echo "OK"
ls -lh MICROFLOW-v94-Universal-Studio.zip My_workflow_v94_Universal_Studio.json
