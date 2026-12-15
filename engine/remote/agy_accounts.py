#!/usr/bin/env python3
"""Manage the Google accounts the Antigravity runner switches between.

  python3 engine/remote/agy_accounts.py add  NAME     sign in with Google (browser) and save that account
  python3 engine/remote/agy_accounts.py list          show saved accounts and whether each login still works
  python3 engine/remote/agy_accounts.py export        print the AGY_ACCOUNTS value (one JSON line) for the secret
  python3 engine/remote/agy_accounts.py remove NAME

Run it on Linux (a Linux PC, WSL, GitHub Codespaces or Docker). There agy keeps its login in a plain file; on Windows
and macOS it uses the system keyring, which this script cannot copy. Every account lives in its own folder
(~/.agy-accounts/NAME/) so the logins never mix. The official, unmodified `agy` does the Google sign-in.

Put the exported value in:  GitHub repository secret AGY_ACCOUNTS  (manual runs)
                       and  MacroFlow environment variable AGY_ACCOUNTS  (runs started by MacroFlow).
Treat it like a password: it is a login for those Google accounts.
"""
import base64, json, os, re, shutil, subprocess, sys
from pathlib import Path

ROOT = Path(os.environ.get("AGY_ACCOUNTS_DIR", Path.home() / ".agy-accounts"))
TOKEN = Path(".gemini/antigravity-cli/antigravity-oauth-token")
MAX_CHARS = 40000  # the encrypted dispatch payload is capped at 60000 chars; a GitHub secret at 48 KB


def home_of(name):
    return ROOT / name


def agy_env(home):
    env = {k: v for k, v in os.environ.items() if k not in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "DBUS_SESSION_BUS_ADDRESS")}
    env["HOME"] = str(home)  # own session per account; no keyring session bus, so agy falls back to the token file
    return env


def valid_name(name):
    if not re.fullmatch(r"[A-Za-z0-9_.\-]{1,40}", name or ""):
        sys.exit("NAME: 1-40 letters, digits, _ . - (for example: main, second, backup1)")
    return name


def need_linux():
    if not sys.platform.startswith("linux"):
        sys.exit("Run this on Linux (Linux PC, WSL, GitHub Codespaces or Docker). On Windows/macOS agy keeps the login in the "
                 "system keyring, and this script cannot copy it.")
    if not shutil.which("agy"):
        sys.exit("agy is not installed. Install: curl -fsSL https://antigravity.google/cli/install.sh | bash")


def cmd_add(name):
    need_linux()
    home = home_of(valid_name(name))
    token = home / TOKEN
    token.parent.mkdir(parents=True, exist_ok=True)
    print(f"Signing in account '{name}'. agy will print a Google link: open it, choose the account, paste the code back.\n"
          "When you are signed in, type /exit to leave agy.\n")
    subprocess.run(["agy"], env=agy_env(home))
    if not token.exists():
        sys.exit("No login file was written. If agy said it saved the login to the keyring, run this where no desktop keyring "
                 "exists (plain Linux server, Codespaces, Docker, or WSL without gnome-keyring), then try again.")
    os.chmod(token, 0o600)
    print(f"Saved account '{name}'. Next: `export` and put the value in the AGY_ACCOUNTS secret.")


def names():
    return sorted(p.name for p in ROOT.iterdir() if (p / TOKEN).is_file()) if ROOT.is_dir() else []


def login_ok(name):
    try:
        r = subprocess.run(["agy", "models"], env=agy_env(home_of(name)), stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, timeout=60)
        return r.returncode == 0 and bool((r.stdout or "").strip())
    except Exception:  # noqa: BLE001
        return False


def cmd_list():
    found = names()
    if not found:
        print("no accounts yet: run `add NAME`")
    for n in found:
        state = "login ok" if shutil.which("agy") and login_ok(n) else "login NOT working (run `add` again)"
        print(f"{n}: {state}")


def cmd_export():
    found = names()
    if not found:
        sys.exit("no accounts yet: run `add NAME`")
    out = {n: base64.b64encode((home_of(n) / TOKEN).read_bytes()).decode() for n in found}
    text = json.dumps(out, separators=(",", ":"))
    if len(text) > MAX_CHARS:
        print(f"WARNING: {len(text)} chars is too big for one secret/dispatch (limit about {MAX_CHARS}). "
              "Export fewer accounts.", file=sys.stderr)
    print(f"{len(found)} account(s), {len(text)} chars. Copy the next line into the AGY_ACCOUNTS secret:", file=sys.stderr)
    print(text)


def cmd_remove(name):
    home = home_of(valid_name(name))
    if home.is_dir():
        shutil.rmtree(home)
        print(f"removed '{name}' (also remove it from the AGY_ACCOUNTS secret by exporting again)")
    else:
        print("no such account")


def main(argv):
    if not argv or argv[0] not in ("add", "list", "export", "remove") or (argv[0] in ("add", "remove") and len(argv) != 2):
        print(__doc__)
        return 2
    {"add": lambda: cmd_add(argv[1]), "remove": lambda: cmd_remove(argv[1]), "list": cmd_list, "export": cmd_export}[argv[0]]()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
