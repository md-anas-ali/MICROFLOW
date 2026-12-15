package api

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"
)

// fakeAgyEnv is an in-memory EnvResolver + globalEnvExtras (what *vault.EnvVault provides in production).
type fakeAgyEnv struct {
	mu sync.Mutex
	m  map[string]string
}

func (f *fakeAgyEnv) PutGlobal(_ context.Context, k, v string, _ bool) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.m[k] = v
	return nil
}
func (f *fakeAgyEnv) DeleteGlobal(_ context.Context, k string) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	delete(f.m, k)
	return nil
}
func (f *fakeAgyEnv) GetGlobal(_ context.Context, k string) (string, bool, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	v, ok := f.m[k]
	return v, ok, nil
}
func (f *fakeAgyEnv) DeleteAllGlobal(context.Context) (int, error) { return 0, nil }
func (f *fakeAgyEnv) PutService(context.Context, string, string, string, bool) error { return nil }
func (f *fakeAgyEnv) DeleteService(context.Context, string, string) error            { return nil }
func (f *fakeAgyEnv) GetService(context.Context, string, string) (string, bool, error) {
	return "", false, nil
}
func (f *fakeAgyEnv) DeleteAllService(context.Context, string) (int, error) { return 0, nil }

const fakeAgyScript = `#!/usr/bin/env python3
import sys, os
print("Select login method:\n> 1. Google OAuth\n  2. Use a Google Cloud project", flush=True)
sys.stdin.readline()
print("https://accounts.google.com/o/oauth2/v2/auth?client_id=abc&state=zz\nPaste the authorization code here and press Enter:", flush=True)
code = sys.stdin.readline().strip()
if code == "4/0Agood":
    p = os.path.join(os.environ["HOME"], ".gemini/antigravity-cli/antigravity-oauth-token")
    open(p, "w").write('{"refresh_token":"R-TEST"}')
import time; time.sleep(30)
`

func agyCall(t *testing.T, h http.Handler, method, path, body string) (int, map[string]any) {
	t.Helper()
	req := httptest.NewRequest(method, path, strings.NewReader(body))
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	out := map[string]any{}
	_ = json.Unmarshal(rec.Body.Bytes(), &out)
	return rec.Code, out
}

func agyWait(t *testing.T, h http.Handler, want string) map[string]any {
	t.Helper()
	for i := 0; i < 80; i++ {
		_, v := agyCall(t, h, "GET", "/api/agy/login/status", "")
		if v["state"] == want {
			return v
		}
		if v["state"] == "error" {
			t.Fatalf("login failed: %v", v["error"])
		}
		time.Sleep(250 * time.Millisecond)
	}
	t.Fatalf("timed out waiting for state %q", want)
	return nil
}

func TestAgyLoginFlow(t *testing.T) {
	if _, err := exec.LookPath("python3"); err != nil {
		t.Skip("python3 not available")
	}
	dir := t.TempDir()
	fake := filepath.Join(dir, "agy")
	if err := os.WriteFile(fake, []byte(fakeAgyScript), 0o755); err != nil {
		t.Fatal(err)
	}
	t.Setenv("MICROFLOW_AGY_PATH", fake)
	t.Setenv("MICROFLOW_AGY_LOGIN_PATH", filepath.Join("..", "..", "scripts", "agy_login", "agy_login.py"))
	t.Setenv("MICROFLOW_SCRATCH_DIR", dir)
	agySess = &agySession{state: "idle"}

	env := &fakeAgyEnv{m: map[string]string{}}
	mux := http.NewServeMux()
	s := &Server{mux: mux, envVault: env}
	s.routesAgy()

	if c, _ := agyCall(t, mux, "POST", "/api/agy/login/start", `{"name":"bad name!"}`); c != 400 {
		t.Fatalf("bad name should be 400, got %d", c)
	}
	if c, _ := agyCall(t, mux, "POST", "/api/agy/login/start", `{"name":"main"}`); c != 200 {
		t.Fatalf("start: %d", c)
	}
	if c, _ := agyCall(t, mux, "POST", "/api/agy/login/start", `{"name":"other"}`); c != 409 {
		t.Fatalf("second parallel sign-in should be 409, got %d", c)
	}
	v := agyWait(t, mux, "waiting_code")
	if !strings.HasPrefix(v["url"].(string), "https://accounts.google.com/") {
		t.Fatalf("no google link: %v", v)
	}
	if c, _ := agyCall(t, mux, "POST", "/api/agy/login/code", `{"code":"4/0A good"}`); c != 400 {
		t.Fatalf("code with a space should be 400, got %d", c)
	}
	if c, _ := agyCall(t, mux, "POST", "/api/agy/login/code", `{"code":"4/0Agood"}`); c != 200 {
		t.Fatalf("code: %d", c)
	}
	agyWait(t, mux, "done")

	// stored encrypted-at-rest by the real vault; here: the JSON map with the base64 login file
	var saved map[string]string
	if err := json.Unmarshal([]byte(env.m[agyEnvKey]), &saved); err != nil {
		t.Fatal(err)
	}
	raw, _ := base64.StdEncoding.DecodeString(saved["main"])
	if string(raw) != `{"refresh_token":"R-TEST"}` {
		t.Fatalf("stored token wrong: %q", raw)
	}
	// the list never returns tokens
	rec := httptest.NewRecorder()
	mux.ServeHTTP(rec, httptest.NewRequest("GET", "/api/agy/accounts", nil))
	if strings.Contains(rec.Body.String(), "R-TEST") || strings.Contains(rec.Body.String(), saved["main"]) || !strings.Contains(rec.Body.String(), `"main"`) {
		t.Fatalf("list must show names only: %s", rec.Body.String())
	}
	// the private HOME of the sign-in is gone
	left, _ := filepath.Glob(filepath.Join(dir, "agylogin-*"))
	if len(left) != 0 {
		t.Fatalf("login folder left on disk: %v", left)
	}
	// wrong code -> error is reported, nothing saved
	agyCall(t, mux, "POST", "/api/agy/login/start", `{"name":"second"}`)
	agyWait(t, mux, "waiting_code")
	agyCall(t, mux, "POST", "/api/agy/login/cancel", "")
	if _, ok := func() (string, bool) { var m map[string]string; _ = json.Unmarshal([]byte(env.m[agyEnvKey]), &m); v, ok := m["second"]; return v, ok }(); ok {
		t.Fatal("cancelled sign-in must not save an account")
	}
	// delete
	if c, _ := agyCall(t, mux, "DELETE", "/api/agy/accounts/main", ""); c != 200 {
		t.Fatalf("delete: %d", c)
	}
	if _, still := env.m[agyEnvKey]; still {
		t.Fatal("AGY_ACCOUNTS should be removed when the last account is deleted")
	}
}
