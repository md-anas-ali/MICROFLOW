#!/usr/bin/env python3
"""Drive the official `agy` Google sign-in through a pseudo-terminal, for the MacroFlow dashboard.

agy's sign-in is an interactive screen (menu -> Google link -> "paste the code"). This helper runs the unmodified `agy`
in a PTY inside its own private HOME, and talks to MacroFlow with one JSON object per line:

  stdout  {"event":"url","url":"https://accounts.google.com/..."}   the link the person must open
          {"event":"done"}                                           login file written
          {"event":"error","message":"..."}                          failed (message has the last screen text, no secrets)
  stdin   {"code":"4/0A..."}                                         the code Google showed the person

Usage: agy_login.py --home DIR [--agy PATH] [--timeout 600]
The login ends up in DIR/.gemini/antigravity-cli/antigravity-oauth-token (plain file; no keyring is used).
"""
import argparse, fcntl, json, os, pty, re, select, signal, struct, sys, termios, time

ANSI = re.compile(r"\x1b\[[0-9;?<>=]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]|\r")
URL = re.compile(r"https://[A-Za-z0-9.\-]*google[A-Za-z0-9.\-]*/[^\s\"'<>\x00-\x1f]+")
TOKEN_REL = os.path.join(".gemini", "antigravity-cli", "antigravity-oauth-token")


def emit(**kw):
    sys.stdout.write(json.dumps(kw) + "\n")
    sys.stdout.flush()


def tail(text, n=1200):
    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    return re.sub(r"[\w.+\-]+@[\w\-]+\.[\w.\-]+", "<email>", text[-n:])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--home", required=True)
    ap.add_argument("--agy", default="agy")
    ap.add_argument("--timeout", type=int, default=600)
    a = ap.parse_args()
    token = os.path.join(a.home, TOKEN_REL)
    os.makedirs(os.path.dirname(token), mode=0o700, exist_ok=True)

    env = {k: v for k, v in os.environ.items() if k not in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "DBUS_SESSION_BUS_ADDRESS")}
    env.update(HOME=a.home, TERM="xterm-256color", NO_COLOR="1",
               # agy treats an SSH session as "headless": it prints the Google link instead of opening a browser
               SSH_CONNECTION="127.0.0.1 22 127.0.0.1 22", SSH_TTY="/dev/pts/0", BROWSER="true")
    pid, fd = pty.fork()
    if pid == 0:
        try:
            os.execvpe(a.agy, [a.agy], env)
        except OSError as e:
            os.write(2, f"cannot start agy: {e}\n".encode())
            os._exit(127)
    # very wide screen so the long Google link is never broken across lines
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 4000, 0, 0))

    screen, sent_menu, url_sent, code_sent = "", False, False, False
    last_data = time.time()
    retried, retry_deadline = False, 0
    deadline, url_deadline = time.time() + a.timeout, time.time() + 90
    stdin_buf, exited = "", False

    def finish(ok, msg=""):
        try:
            os.write(fd, b"\x03\x03")
        except OSError:
            pass
        time.sleep(0.3)
        try:
            os.kill(pid, signal.SIGTERM)
            os.waitpid(pid, 0)
        except (OSError, ChildProcessError):
            pass
        emit(event="done") if ok else emit(event="error", message=msg)
        sys.exit(0 if ok else 1)

    while time.time() < deadline:
        if os.path.exists(token) and os.path.getsize(token) > 0 and (code_sent or url_sent):
            time.sleep(1.0)  # let agy finish writing the file
            finish(True)
        if not url_sent and time.time() > url_deadline:
            finish(False, "no Google sign-in link appeared. Screen: " + tail(screen))
        try:
            r, _, _ = select.select([fd, sys.stdin], [], [], 0.5)
        except (ValueError, OSError):
            r = []
        if fd in r:
            try:
                data = os.read(fd, 65536)
            except OSError:
                data = b""
            if not data:
                exited = True
            else:
                last_data = time.time()
                screen = (screen + ANSI.sub("", data.decode("utf-8", "replace")))[-20000:]
                if not sent_menu and re.search(r"login method|Google OAuth", screen, re.I):
                    sent_menu = True
                    time.sleep(0.4)
                    os.write(fd, b"\r")  # first entry of the menu is "Google OAuth"
        if not url_sent:
            # The Google link arrives in several chunks. Emitting the first match sent a CUT link (no response_type)
            # -> "Error 400: invalid_request / Required parameter is missing: response_type". So wait until the
            # link is complete: the "paste the code" prompt appeared after it, or the screen was quiet for 1.2 s.
            cands = [m for m in URL.finditer(screen) if "oauth" in m.group(0) or "accounts.google" in m.group(0)]
            if cands:
                m = cands[-1]
                complete = re.search(r"paste|authori[sz]ation code|enter the code", screen[m.end():], re.I) \
                    or time.time() - last_data > 1.2
                if complete:
                    url = m.group(0).rstrip(".,;)")
                    if "response_type=" not in url or "client_id=" not in url:
                        finish(False, "agy printed an incomplete Google link (missing response_type/client_id). "
                                      "Update agy (the installer fetches the newest one) and try again. Link: " + url[:300])
                    url_sent = True
                    emit(event="url", url=url)
        if url_sent and re.search(r"Verification links expire|Other plan options|Use a Gemini Enterprise plan", screen, re.I):
            # agy shows "1. Other plan options / 2. Retry / 3. Sign out" when Google says the account is not verified /
            # not on an eligible plan. The sign-in can also finish in the browser with no code to paste, so do NOT
            # require code_sent here. First press "Retry" once (the person may have just verified); if the same
            # screen comes back, fail fast with the real reason instead of waiting 10 minutes.
            if not retried:
                retried = True
                time.sleep(1.0)
                os.write(fd, b"\x1b[B")   # arrow down: 1 -> 2 (Retry)
                time.sleep(0.3)
                os.write(fd, b"\r")
                screen, last_data = "", time.time()
                retry_deadline = time.time() + 20
                continue
            if time.time() > retry_deadline and time.time() - last_data > 1.5:
                links = []
                for u in URL.findall(screen):
                    u = u.rstrip(".,;)")
                    if u not in links and "auth_success" not in u and "response_type=" not in u:
                        links.append(u)
                msg = ("[agy_login v3] Google signed the account in, but Antigravity says this account is not verified or "
                       "not on an eligible plan (Retry did not help). Open antigravity.google in a browser with THIS Google "
                       "account, accept the terms / pick a plan / finish verification, then press Sign in with Google again. ")
                if links:
                    msg += "Verification link: " + links[-1] + " "
                finish(False, msg + "| Screen: " + tail(screen, 500))
        if sys.stdin in r and not code_sent:
            line = sys.stdin.readline()
            if not line:  # MacroFlow closed the pipe: cancelled
                finish(False, "cancelled")
            try:
                code = str(json.loads(line).get("code", "")).strip()
            except ValueError:
                code = ""
            if code and url_sent:
                code_sent = True
                os.write(fd, code.encode() + b"\r")
        if exited:
            if os.path.exists(token) and os.path.getsize(token) > 0:
                finish(True)
            finish(False, "agy closed before sign-in finished. Screen: " + tail(screen))
    finish(False, "[agy_login v3] timed out. Screen: " + tail(screen))


if __name__ == "__main__":
    main()
