package api

// "Antigravity accounts" page: add Google accounts for the Antigravity CLI (agy) from the dashboard.
//
// The sign-in itself is done by the official, unmodified `agy`, driven through a pseudo-terminal by
// scripts/agy_login/agy_login.py (python3 is already in the image): the dashboard shows Google's link, the person signs
// in and pastes the code Google shows, and the resulting login file is stored ENCRYPTED in Global Environment as
// AGY_ACCOUNTS (JSON {"name": "<base64 login file>"}). dispatch.py forwards that value, encrypted, to the GitHub runner,
// which switches between the accounts by itself when one runs out of quota.
//
// Nothing here ever returns a login token over HTTP: lists show names only.

import (
	"bufio"
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
	"sync"
	"time"
)

const (
	agyEnvKey        = "AGY_ACCOUNTS"
	agyMaxChars      = 40000 // dispatch payload is capped at 60000 chars after AES + base64
	agyLoginTimeout  = 12 * time.Minute
	agyInstallTimeout = 4 * time.Minute
)

var agyNameRe = regexp.MustCompile(`^[A-Za-z0-9_.\-]{1,40}$`)

// agyAccountsMu serialises read-modify-write of the AGY_ACCOUNTS Global value.
var agyAccountsMu sync.Mutex

// agySession is the ONE sign-in that may run at a time (the helper owns a private HOME and a PTY).
type agySession struct {
	mu     sync.Mutex
	state  string // idle | installing | starting | waiting_code | finishing | done | error
	name   string
	url    string
	errMsg string
	home   string
	stdin  io.WriteCloser
	cmd    *exec.Cmd
	cancel context.CancelFunc
	seq    int
}

var agySess = &agySession{state: "idle"}

type agyStatusView struct {
	State string `json:"state"`
	Name  string `json:"name,omitempty"`
	URL   string `json:"url,omitempty"`
	Error string `json:"error,omitempty"`
}

func (a *agySession) view() agyStatusView {
	return agyStatusView{State: a.state, Name: a.name, URL: a.url, Error: a.errMsg}
}

func (a *agySession) busy() bool {
	switch a.state {
	case "installing", "starting", "waiting_code", "finishing":
		return true
	}
	return false
}

func (s *Server) routesAgy() {
	s.mux.HandleFunc("GET /api/agy/accounts", s.handleAgyList)
	s.mux.HandleFunc("DELETE /api/agy/accounts/{name}", s.handleAgyDelete)
	s.mux.HandleFunc("POST /api/agy/login/start", s.handleAgyStart)
	s.mux.HandleFunc("GET /api/agy/login/status", s.handleAgyStatus)
	s.mux.HandleFunc("POST /api/agy/login/code", s.handleAgyCode)
	s.mux.HandleFunc("POST /api/agy/login/cancel", s.handleAgyCancel)
}

// ---- storage (Global Environment, encrypted by the vault) ----

func (s *Server) agyStore() (globalEnvExtras, error) {
	x, ok := s.envVault.(globalEnvExtras)
	if !ok || s.envVault == nil {
		return nil, errors.New("Global Environment is not enabled on this server")
	}
	return x, nil
}

func (s *Server) agyLoad(ctx context.Context) (map[string]string, error) {
	x, err := s.agyStore()
	if err != nil {
		return nil, err
	}
	raw, found, err := x.GetGlobal(ctx, agyEnvKey)
	if err != nil {
		return nil, errors.New("failed to read saved accounts")
	}
	out := map[string]string{}
	if found && strings.TrimSpace(raw) != "" {
		if err := json.Unmarshal([]byte(raw), &out); err != nil {
			return nil, errors.New("AGY_ACCOUNTS in Global Environment is not valid JSON: fix or delete it there")
		}
	}
	return out, nil
}

func (s *Server) agySave(ctx context.Context, m map[string]string) error {
	if len(m) == 0 {
		return s.envVault.DeleteGlobal(ctx, agyEnvKey)
	}
	b, err := json.Marshal(m)
	if err != nil {
		return err
	}
	if len(b) > agyMaxChars {
		return fmt.Errorf("too many accounts: the saved logins would be %d characters, the limit is %d. Remove one first", len(b), agyMaxChars)
	}
	return s.envVault.PutGlobal(ctx, agyEnvKey, string(b), true)
}

// ---- handlers ----

func (s *Server) handleAgyList(w http.ResponseWriter, r *http.Request) {
	agyAccountsMu.Lock()
	m, err := s.agyLoad(r.Context())
	agyAccountsMu.Unlock()
	if err != nil {
		writeErr(w, http.StatusInternalServerError, err)
		return
	}
	names := make([]string, 0, len(m))
	for n := range m {
		names = append(names, n)
	}
	sort.Strings(names)
	agySess.mu.Lock()
	st := agySess.view()
	agySess.mu.Unlock()
	writeJSON(w, http.StatusOK, map[string]any{"accounts": names, "installed": agyBinary() != "", "login": st})
}

func (s *Server) handleAgyDelete(w http.ResponseWriter, r *http.Request) {
	name := r.PathValue("name")
	if !agyNameRe.MatchString(name) {
		writeErr(w, http.StatusBadRequest, errors.New("invalid account name"))
		return
	}
	agyAccountsMu.Lock()
	defer agyAccountsMu.Unlock()
	m, err := s.agyLoad(r.Context())
	if err != nil {
		writeErr(w, http.StatusInternalServerError, err)
		return
	}
	if _, ok := m[name]; !ok {
		writeErr(w, http.StatusNotFound, errors.New("no such account"))
		return
	}
	delete(m, name)
	if err := s.agySave(r.Context(), m); err != nil {
		writeErr(w, http.StatusInternalServerError, err)
		return
	}
	writeJSON(w, http.StatusOK, map[string]string{"status": "ok"})
}

func (s *Server) handleAgyStatus(w http.ResponseWriter, r *http.Request) {
	agySess.mu.Lock()
	v := agySess.view()
	agySess.mu.Unlock()
	writeJSON(w, http.StatusOK, v)
}

func (s *Server) handleAgyStart(w http.ResponseWriter, r *http.Request) {
	if _, err := s.agyStore(); err != nil {
		writeErr(w, http.StatusInternalServerError, err)
		return
	}
	var req struct {
		Name string `json:"name"`
	}
	body, _ := readBody(r, 4096)
	if err := json.Unmarshal(body, &req); err != nil || !agyNameRe.MatchString(strings.TrimSpace(req.Name)) {
		writeErr(w, http.StatusBadRequest, errors.New("name: 1-40 letters, digits, _ . - (for example main, second, backup1)"))
		return
	}
	name := strings.TrimSpace(req.Name)

	agySess.mu.Lock()
	if agySess.busy() {
		agySess.mu.Unlock()
		writeErr(w, http.StatusConflict, errors.New("another Antigravity sign-in is in progress: finish or cancel it first"))
		return
	}
	ctx, cancel := context.WithTimeout(context.Background(), agyLoginTimeout)
	agySess.seq++
	seq := agySess.seq
	agySess.state, agySess.name, agySess.url, agySess.errMsg = "installing", name, "", ""
	agySess.cancel = cancel
	v := agySess.view()
	agySess.mu.Unlock()

	go s.runAgyLogin(ctx, cancel, seq, name)
	writeJSON(w, http.StatusOK, v)
}

func (s *Server) handleAgyCode(w http.ResponseWriter, r *http.Request) {
	var req struct {
		Code string `json:"code"`
	}
	body, _ := readBody(r, 4096)
	_ = json.Unmarshal(body, &req)
	code := strings.TrimSpace(req.Code)
	if code == "" || len(code) > 512 || strings.ContainsAny(code, " \t\r\n\x00") {
		writeErr(w, http.StatusBadRequest, errors.New("paste the code Google showed (one line, no spaces)"))
		return
	}
	agySess.mu.Lock()
	defer agySess.mu.Unlock()
	if agySess.state != "waiting_code" || agySess.stdin == nil {
		writeErr(w, http.StatusConflict, errors.New("no sign-in is waiting for a code"))
		return
	}
	line, _ := json.Marshal(map[string]string{"code": code})
	if _, err := agySess.stdin.Write(append(line, '\n')); err != nil {
		writeErr(w, http.StatusInternalServerError, errors.New("could not send the code; cancel and try again"))
		return
	}
	agySess.state = "finishing"
	writeJSON(w, http.StatusOK, agySess.view())
}

func (s *Server) handleAgyCancel(w http.ResponseWriter, r *http.Request) {
	agySess.mu.Lock()
	if agySess.cancel != nil {
		agySess.cancel()
	}
	if agySess.stdin != nil {
		_ = agySess.stdin.Close()
	}
	if agySess.busy() {
		agySess.state, agySess.errMsg, agySess.url = "idle", "", ""
	}
	v := agySess.view()
	agySess.mu.Unlock()
	writeJSON(w, http.StatusOK, v)
}

// ---- the sign-in worker ----

func (a *agySession) set(seq int, f func()) bool {
	a.mu.Lock()
	defer a.mu.Unlock()
	if a.seq != seq {
		return false // a newer sign-in replaced this one
	}
	f()
	return true
}

func (s *Server) runAgyLogin(ctx context.Context, cancel context.CancelFunc, seq int, name string) {
	defer cancel()
	fail := func(msg string) {
		agySess.set(seq, func() {
			if agySess.state != "idle" { // idle = cancelled by the person: stay silent
				agySess.state, agySess.errMsg = "error", msg
			}
			agySess.stdin, agySess.cmd = nil, nil
		})
	}

	bin, err := agyEnsureInstalled(ctx)
	if err != nil {
		fail(err.Error())
		return
	}
	helper := agyHelperPath()
	if helper == "" {
		fail("login helper not found (scripts/agy_login/agy_login.py is missing from this image)")
		return
	}
	home, err := os.MkdirTemp(agyScratch(), "agylogin-")
	if err != nil {
		fail("cannot create a private folder for the sign-in")
		return
	}
	defer os.RemoveAll(home) // never leave a login file behind on the server disk

	py := os.Getenv("MICROFLOW_PYTHON_PATH")
	if py == "" {
		py = "python3"
	}
	cmd := exec.CommandContext(ctx, py, helper, "--home", home, "--agy", bin, "--timeout", "660")
	stdin, err := cmd.StdinPipe()
	if err != nil {
		fail("cannot start the sign-in helper")
		return
	}
	stdout, err := cmd.StdoutPipe()
	if err != nil {
		fail("cannot start the sign-in helper")
		return
	}
	var stderr strings.Builder
	cmd.Stderr = &limitedWriter{w: &stderr, max: 2000}
	if err := cmd.Start(); err != nil {
		fail("cannot start the sign-in helper: " + err.Error())
		return
	}
	if !agySess.set(seq, func() { agySess.state, agySess.stdin, agySess.cmd, agySess.home = "starting", stdin, cmd, home }) {
		_ = cmd.Process.Kill()
		_ = cmd.Wait()
		return
	}

	succeeded, helperErr := false, ""
	sc := bufio.NewScanner(stdout)
	sc.Buffer(make([]byte, 64*1024), 256*1024)
	for sc.Scan() {
		var ev struct {
			Event   string `json:"event"`
			URL     string `json:"url"`
			Message string `json:"message"`
		}
		if json.Unmarshal(sc.Bytes(), &ev) != nil {
			continue
		}
		switch ev.Event {
		case "url":
			if strings.HasPrefix(ev.URL, "https://") {
				agySess.set(seq, func() { agySess.state, agySess.url = "waiting_code", ev.URL })
			}
		case "done":
			succeeded = true
		case "error":
			helperErr = ev.Message
		}
	}
	_ = stdin.Close()
	_ = cmd.Wait()

	if !succeeded {
		if helperErr == "" {
			helperErr = strings.TrimSpace(stderr.String())
		}
		if helperErr == "" {
			helperErr = "the sign-in helper stopped without a result"
		}
		if len(helperErr) > 700 {
			helperErr = helperErr[len(helperErr)-700:]
		}
		fail(helperErr)
		return
	}

	tok, err := os.ReadFile(filepath.Join(home, ".gemini", "antigravity-cli", "antigravity-oauth-token"))
	if err != nil || len(tok) == 0 {
		fail("sign-in finished but agy did not write a login file")
		return
	}
	b64 := base64.StdEncoding.EncodeToString(tok)

	agyAccountsMu.Lock()
	saveErr := func() error {
		m, err := s.agyLoad(ctx)
		if err != nil {
			return err
		}
		m[name] = b64
		return s.agySave(ctx, m)
	}()
	agyAccountsMu.Unlock()
	if saveErr != nil {
		log.Printf("agy accounts: saving %q failed: %v", name, saveErr)
		fail(saveErr.Error())
		return
	}
	agySess.set(seq, func() {
		agySess.state, agySess.url, agySess.errMsg = "done", "", ""
		agySess.stdin, agySess.cmd = nil, nil
	})
}

// ---- agy + helper location / install ----

func agyScratch() string {
	if d := os.Getenv("MICROFLOW_SCRATCH_DIR"); d != "" {
		_ = os.MkdirAll(d, 0o700)
		return d
	}
	return os.TempDir()
}

func agyInstallDir() string { return filepath.Join(agyScratch(), "agy-cli") }

func agyBinary() string {
	if p := os.Getenv("MICROFLOW_AGY_PATH"); p != "" {
		if _, err := os.Stat(p); err == nil {
			return p
		}
	}
	if p, err := exec.LookPath("agy"); err == nil {
		return p
	}
	p := filepath.Join(agyInstallDir(), "bin", "agy")
	if _, err := os.Stat(p); err == nil {
		return p
	}
	return ""
}

func agyHelperPath() string {
	for _, p := range []string{os.Getenv("MICROFLOW_AGY_LOGIN_PATH"), "/usr/local/bin/agy-login", "scripts/agy_login/agy_login.py"} {
		if p == "" {
			continue
		}
		if _, err := os.Stat(p); err == nil {
			return p
		}
	}
	return ""
}

// agyEnsureInstalled installs the official CLI on first use (it is not baked into the image, and a free host may restart
// with an empty /tmp, in which case it simply installs again on the next click).
func agyEnsureInstalled(ctx context.Context) (string, error) {
	if p := agyBinary(); p != "" {
		return p, nil
	}
	dir := agyInstallDir()
	if err := os.MkdirAll(filepath.Join(dir, "home"), 0o700); err != nil {
		return "", errors.New("cannot create a folder to install agy")
	}
	ictx, cancel := context.WithTimeout(ctx, agyInstallTimeout)
	defer cancel()
	cmd := exec.CommandContext(ictx, "bash", "-c",
		`curl -fsSL https://antigravity.google/cli/install.sh | bash -s -- --dir "$AGY_DIR/bin"`)
	cmd.Env = append(os.Environ(), "AGY_DIR="+dir, "HOME="+filepath.Join(dir, "home"))
	var out strings.Builder
	lw := &limitedWriter{w: &out, max: 2000} // one writer for both streams: it is mutex-guarded
	cmd.Stdout, cmd.Stderr = lw, lw
	if err := cmd.Run(); err != nil {
		tail := strings.TrimSpace(out.String())
		if len(tail) > 400 {
			tail = tail[len(tail)-400:]
		}
		return "", fmt.Errorf("could not install the Antigravity CLI (needs curl, bash and internet): %v %s", err, tail)
	}
	if p := agyBinary(); p != "" {
		return p, nil
	}
	return "", errors.New("the Antigravity installer ran but agy was not found afterwards")
}

// limitedWriter keeps only the first max bytes (stderr of helpers can be long).
type limitedWriter struct {
	w   *strings.Builder
	max int
	mu  sync.Mutex
}

func (l *limitedWriter) Write(p []byte) (int, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	if room := l.max - l.w.Len(); room > 0 {
		if len(p) > room {
			l.w.Write(p[:room])
		} else {
			l.w.Write(p)
		}
	}
	return len(p), nil
}
