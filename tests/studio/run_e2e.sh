#!/bin/sh
# Offline end-to-end test: mock free providers (one always rate-limited), fake TTS, real render/QC/mix.
set -e
cd "$(dirname "$0")/../.."
export MICROFLOW_FONT_DIR="${MICROFLOW_FONT_DIR:-$PWD/.fonts}"
python3 tests/studio/mock_ai.py & MOCK=$!
trap 'kill $MOCK 2>/dev/null' EXIT
sleep 1
export GROQ_API_KEY=test-key-groq-123456 OPENROUTER_API_KEY=test-key-openrouter-123456
export STUDIO_BASE_GROQ=http://127.0.0.1:18081/v1 STUDIO_BASE_OPENROUTER=http://127.0.0.1:18082/v1
export STUDIO_FAKE_TTS=1 MICROFLOW_HD=0 MICROFLOW_FPS=24 STUDIO_WORDS_MIN=40 STUDIO_WORDS_MAX=120
export MF_WORK_DIR=/tmp/studio_e2e_work
python3 scripts/studio/studio.py --topic "নীল তিমি" --scenes 4 --out /tmp/studio_e2e_out
