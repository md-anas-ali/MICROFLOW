#!/usr/bin/env python3
"""Runner side of the encrypted key bundle.

MacroFlow packs its API keys, encrypts them with AES-256 (openssl, pbkdf2) using MF_BUNDLE_KEY, and sends only the
ciphertext in the repository_dispatch payload. MF_BUNDLE_KEY itself is a GitHub repository secret that never travels.
This script decrypts, masks every value in the log, writes a 0600 file, and prints only a count.
"""
import json, os, re, subprocess, sys


def main() -> int:
    enc, key, dest = os.environ.get("MF_BUNDLE_ENC", "").strip(), os.environ.get("MF_BUNDLE_KEY", ""), os.environ.get("MF_BUNDLE_FILE", "")
    if not enc:
        print("no encrypted bundle sent (manual run: repository secrets are used)")
        return 0
    if not key or not dest:
        print("::error::MF_BUNDLE_KEY repository secret or destination is missing")
        return 1
    r = subprocess.run(["openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-md", "sha256", "-base64", "-A", "-pass", "env:MF_BUNDLE_KEY"],
                       input=enc.encode(), capture_output=True, env={**os.environ, "MF_BUNDLE_KEY": key})
    if r.returncode != 0:
        print("::error::could not decrypt the key bundle (is MF_BUNDLE_KEY the same on MacroFlow and in GitHub secrets?)")
        return 1
    try:
        values = json.loads(r.stdout.decode("utf-8"))["vars"]
        assert isinstance(values, dict)
    except Exception:  # noqa: BLE001 - never echo the plaintext
        print("::error::bundle content is invalid")
        return 1
    pieces = set()
    for v in values.values():
        if isinstance(v, str) and len(v.strip()) >= 8:
            pieces.add(v.strip())
            for line in v.splitlines():
                if len(line.strip()) >= 8:
                    pieces.add(line.strip())
            if not v.lstrip().startswith(("{", "[")):       # multi-key value "k1,k2,k3": mask every key on its own
                for part in re.split(r"[,;\s]+", v):
                    if len(part.strip("\"'")) >= 8:
                        pieces.add(part.strip("\"'"))
    for p in sorted(pieces, key=len, reverse=True):
        print(f"::add-mask::{p}", flush=True)
    fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(values, f)
    print(f"decrypted bundle: {len(values)} values (masked, not printed)")
    return 0


def load_into_environ(path: str) -> int:
    """Used by engine/cli.py: read the private file, delete it, export values that are not already set."""
    from pathlib import Path
    p = Path(path)
    if not path or not p.exists():
        return 0
    try:
        values = json.loads(p.read_text(encoding="utf-8"))
    finally:
        p.unlink(missing_ok=True)
    n = 0
    for k, v in values.items():
        if isinstance(v, str) and v and not os.environ.get(k):
            os.environ[k] = v
            n += 1
    return n


if __name__ == "__main__":
    sys.exit(main())
