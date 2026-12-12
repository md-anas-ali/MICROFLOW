#!/usr/bin/env python3
"""Unpack the env_bundle dispatch input into a private file, masking every value first.

Rules for this public repo:
- The raw bundle is masked before anything else is printed.
- Every value is masked, and multi-line values (service-account JSON) are masked line by line.
- Values go into a 0600 file, not GITHUB_ENV, so no later step or third-party action inherits them.
- Only counts are printed. The runner reads the file, deletes it, and scrubs the variables.
"""
import base64
import json
import os
import re
import sys


def emit(line: str) -> None:
    print(line, flush=True)


def main() -> int:
    raw = os.environ.get("MF_BUNDLE", "").strip()
    dest = os.environ.get("MF_BUNDLE_FILE", "").strip()
    if not raw or not dest:
        print("::error::env_bundle is missing; the Render trigger must send it")
        return 1

    # 1) mask the raw bundle before anything else touches it
    emit(f"::add-mask::{raw}")

    try:
        obj = json.loads(base64.b64decode(raw, validate=True).decode("utf-8"))
        values = obj["vars"]
        if not isinstance(values, dict):
            raise ValueError("vars is not an object")
    except Exception:  # noqa: BLE001 - never print the parser's input
        print("::error::env_bundle could not be decoded")
        return 1

    # 2) mask every value. Whole values are always masked. Pieces are masked too: lines,
    #    "\\n"-escaped lines (a PEM key inside JSON is one line with escapes), and every
    #    string leaf of a JSON-valued secret. Pieces shorter than 8 characters are skipped so
    #    that braces and common words are not masked across all logs.
    pieces = set()
    for v in values.values():
        if not isinstance(v, str) or not v.strip():
            continue
        pieces.add(v.strip())
        if not v.lstrip().startswith(("{", "[")):           # multi-key value "k1,k2,k3": mask every key on its own
            for part in re.split(r"[,;\s]+", v):
                if len(part.strip("\"'")) >= 8:
                    pieces.add(part.strip("\"'"))
        for_split = [v, v.replace("\\n", "\n")]
        for block in for_split:
            for line in block.splitlines():
                for part in line.split("\\n"):
                    if len(part.strip()) >= 8:
                        pieces.add(part.strip())
        try:
            parsed = json.loads(v)
        except Exception:  # noqa: BLE001 - not JSON: nothing more to mask
            parsed = None
        stack = [parsed] if parsed is not None else []
        while stack:
            node = stack.pop()
            if isinstance(node, dict):
                stack.extend(node.values())
            elif isinstance(node, list):
                stack.extend(node)
            elif isinstance(node, str):
                for line in node.splitlines():
                    for part in line.split("\\n"):
                        if len(part.strip()) >= 8:
                            pieces.add(part.strip())
    for piece in sorted(pieces, key=len, reverse=True):
        emit(f"::add-mask::{piece}")

    # 3) write to a private file; the runner deletes it after reading
    fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(values, f)
    print(f"env bundle unpacked: {len(values)} values (contents masked, not printed)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
