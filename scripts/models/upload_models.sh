#!/usr/bin/env bash
# Put the ONE last-resort studio model (Qwen3-4B, GGUF Q4_K_M, ~2.5 GB) into your GitHub Release as <2 GiB parts + a SHA-256 manifest.
# Streams (never needs 2x disk).
#   ./upload_models.sh [qwen4] [owner/repo] [tag]          needs: gh (logged in), curl, sha256sum, python3
# (the old names qwen14 / gemma / qwen8 are accepted and mean the same single model)
# Used by .github/workflows/upload-models.yml (runs on GitHub, no big download on your own internet) and also runnable locally.
set -euo pipefail
KEY="${1:-qwen4}"; REPO="${2:-${GITHUB_REPOSITORY:?owner/repo}}"; TAG="${3:-models-v1}"
case "$KEY" in
  qwen4|qwen14|gemma|qwen8|qwen|all) KEY=qwen4; HF="Qwen/Qwen3-4B-GGUF"; FILE="Qwen3-4B-Q4_K_M.gguf" ;;   # script + storyboard + all SVG/animation code
  *) echo "unknown model $KEY (the only model is qwen4 = Qwen3-4B Q4_K_M)"; exit 2 ;;
esac
PART=1900000000   # bytes; GitHub's limit is 2 GiB = 2147483648 per file
W="$(mktemp -d)"; cd "$W"
gh release view "$TAG" -R "$REPO" >/dev/null 2>&1 || gh release create "$TAG" -R "$REPO" -t "Local model: Qwen3-4B ($TAG)" -n "Qwen3-4B GGUF Q4_K_M split in <2 GiB parts for the MicroFlow studio pipeline (Qwen3 is Apache-2.0)."
echo "streaming $HF/$FILE -> parts of $PART bytes"
curl -fL --retry 5 --retry-delay 5 "https://huggingface.co/$HF/resolve/main/$FILE" | tee >(sha256sum | cut -d' ' -f1 > whole.sha) | split -b "$PART" -d -a 3 - "$FILE.part"
python3 - "$FILE" <<'PY'
import hashlib, json, os, sys, glob
f = sys.argv[1]; parts = []
for p in sorted(glob.glob(f + ".part*")):
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for c in iter(lambda: fh.read(1 << 22), b""): h.update(c)
    parts.append({"name": p, "bytes": os.path.getsize(p), "sha256": h.hexdigest()})
whole = open("whole.sha").read().strip()
assert parts and sum(p["bytes"] for p in parts) > 2_000_000_000, "download looks truncated (Qwen3-4B Q4_K_M is ~2.5 GB)"
assert all(p["bytes"] < 2 * 1024 ** 3 for p in parts)
json.dump({"file": f, "bytes": sum(p["bytes"] for p in parts), "sha256": whole, "parts": parts}, open(f + ".manifest.json", "w"), indent=1)
print(f"{len(parts)} part(s), {sum(p['bytes'] for p in parts)/1e9:.2f} GB")
PY
gh release upload "$TAG" -R "$REPO" --clobber "$FILE".part* "$FILE.manifest.json"
echo "done: $KEY uploaded to $REPO@$TAG"
rm -rf "$W"
