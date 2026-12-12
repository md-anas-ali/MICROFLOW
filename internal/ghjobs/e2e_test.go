package ghjobs

// End-to-end failure scenarios: the REAL gh_render.py (python3) talks to the
// REAL job-registry API (backed by a real PostgreSQL) and to a fake GitHub
// (releases, assets, repository_dispatch, workflow runs) implemented below.
// "Crash" = SIGKILL of the python process; "new host" = a second Service with
// another host id against the same database.

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"testing"
	"time"

	"microflow/internal/store"
)

type fakeAsset struct {
	ID   int
	Name string
	Data []byte
}
type fakeRelease struct {
	ID     int
	Tag    string
	Assets []*fakeAsset
}
type fakeRun struct {
	ID     int
	Title  string
	Status string
}

type fakeGitHub struct {
	mu                 sync.Mutex
	srv                *httptest.Server
	releases           map[string]*fakeRelease
	runs               []*fakeRun
	nextID             int
	dispatches         []string
	cancels            int
	dropDispatchAnswer bool
	onDispatch         func(job string)
}

func newFakeGitHub() *fakeGitHub {
	g := &fakeGitHub{releases: map[string]*fakeRelease{}, nextID: 100}
	g.srv = httptest.NewServer(http.HandlerFunc(g.serve))
	return g
}

func (g *fakeGitHub) id() int { g.nextID++; return g.nextID }

func (g *fakeGitHub) relJSON(r *fakeRelease) map[string]any {
	as := []map[string]any{}
	for _, a := range r.Assets {
		as = append(as, map[string]any{"id": a.ID, "name": a.Name, "state": "uploaded", "updated_at": "t", "url": fmt.Sprintf("%s/assets/%d", g.srv.URL, a.ID)})
	}
	return map[string]any{"id": r.ID, "tag_name": r.Tag, "upload_url": fmt.Sprintf("%s/upload/%d{?name,label}", g.srv.URL, r.ID), "assets": as}
}

func (g *fakeGitHub) serve(w http.ResponseWriter, r *http.Request) {
	g.mu.Lock()
	defer g.mu.Unlock()
	p := r.URL.Path
	js := func(v any) { w.Header().Set("Content-Type", "application/json"); _ = json.NewEncoder(w).Encode(v) }
	switch {
	case p == "/repos/o/r" && r.Method == "GET":
		js(map[string]any{"default_branch": "main"})
	case p == "/repos/o/r/releases" && r.Method == "POST":
		var b map[string]any
		_ = json.NewDecoder(r.Body).Decode(&b)
		tag := b["tag_name"].(string)
		if _, ok := g.releases[tag]; ok {
			w.WriteHeader(422)
			return
		}
		rel := &fakeRelease{ID: g.id(), Tag: tag}
		g.releases[tag] = rel
		w.WriteHeader(201)
		js(g.relJSON(rel))
	case strings.HasPrefix(p, "/repos/o/r/releases/tags/"):
		rel := g.releases[strings.TrimPrefix(p, "/repos/o/r/releases/tags/")]
		if rel == nil {
			w.WriteHeader(404)
			return
		}
		js(g.relJSON(rel))
	case strings.HasPrefix(p, "/upload/") && r.Method == "POST":
		rid, _ := strconv.Atoi(strings.TrimPrefix(p, "/upload/"))
		data, _ := io.ReadAll(r.Body)
		for _, rel := range g.releases {
			if rel.ID == rid {
				rel.Assets = append(rel.Assets, &fakeAsset{ID: g.id(), Name: r.URL.Query().Get("name"), Data: data})
				w.WriteHeader(201)
				js(map[string]any{})
				return
			}
		}
		w.WriteHeader(404)
	case strings.HasPrefix(p, "/assets/"):
		aid, _ := strconv.Atoi(strings.TrimPrefix(p, "/assets/"))
		for _, rel := range g.releases {
			for _, a := range rel.Assets {
				if a.ID == aid {
					_, _ = w.Write(a.Data)
					return
				}
			}
		}
		w.WriteHeader(404)
	case strings.HasPrefix(p, "/repos/o/r/releases/assets/") && r.Method == "DELETE":
		aid, _ := strconv.Atoi(strings.TrimPrefix(p, "/repos/o/r/releases/assets/"))
		for _, rel := range g.releases {
			for i, a := range rel.Assets {
				if a.ID == aid {
					rel.Assets = append(rel.Assets[:i], rel.Assets[i+1:]...)
					break
				}
			}
		}
		w.WriteHeader(204)
	case strings.HasPrefix(p, "/repos/o/r/releases/") && r.Method == "DELETE":
		rid, _ := strconv.Atoi(strings.TrimPrefix(p, "/repos/o/r/releases/"))
		for tag, rel := range g.releases {
			if rel.ID == rid {
				delete(g.releases, tag)
			}
		}
		w.WriteHeader(204)
	case strings.HasPrefix(p, "/repos/o/r/git/refs/tags/") && r.Method == "DELETE":
		w.WriteHeader(204)
	case p == "/repos/o/r/dispatches" && r.Method == "POST":
		var b struct {
			ClientPayload struct {
				JobID string `json:"job_id"`
			} `json:"client_payload"`
		}
		_ = json.NewDecoder(r.Body).Decode(&b)
		job := b.ClientPayload.JobID
		g.dispatches = append(g.dispatches, job)
		g.runs = append(g.runs, &fakeRun{ID: g.id(), Title: "render " + job, Status: "in_progress"})
		if g.onDispatch != nil {
			go g.onDispatch(job)
		}
		if g.dropDispatchAnswer {
			g.dropDispatchAnswer = false
			hj, _ := w.(http.Hijacker)
			c, _, _ := hj.Hijack()
			_ = c.Close() // GitHub got it, the answer is lost
			return
		}
		w.WriteHeader(204)
	case strings.HasSuffix(p, "/runs") && strings.Contains(p, "/workflows/"):
		rs := []map[string]any{}
		for _, x := range g.runs {
			rs = append(rs, map[string]any{"id": x.ID, "display_title": x.Title, "status": x.Status, "html_url": fmt.Sprintf("https://gh/run/%d", x.ID)})
		}
		js(map[string]any{"workflow_runs": rs})
	case strings.HasPrefix(p, "/repos/o/r/actions/runs/") && strings.HasSuffix(p, "/jobs"):
		js(map[string]any{"jobs": []any{}})
	case strings.HasPrefix(p, "/repos/o/r/actions/runs/") && strings.HasSuffix(p, "/cancel"):
		g.cancels++
		w.WriteHeader(202)
	case strings.HasPrefix(p, "/repos/o/r/actions/runs/"):
		rid, _ := strconv.Atoi(strings.TrimPrefix(p, "/repos/o/r/actions/runs/"))
		for _, x := range g.runs {
			if x.ID == rid {
				js(map[string]any{"id": x.ID, "display_title": x.Title, "status": x.Status, "conclusion": "success", "html_url": fmt.Sprintf("https://gh/run/%d", x.ID)})
				return
			}
		}
		w.WriteHeader(404)
	default:
		w.WriteHeader(404)
	}
}

// finish plays the GitHub runner: upload outputs + done.json, complete the run.
func (g *fakeGitHub) finish(job string, ok bool, outPath string) {
	g.mu.Lock()
	defer g.mu.Unlock()
	rel := g.releases["render-"+job]
	if rel == nil {
		return
	}
	outs := []map[string]string{}
	if ok {
		rel.Assets = append(rel.Assets, &fakeAsset{ID: g.id(), Name: "out.bin", Data: []byte("VIDEO-BYTES")})
		outs = append(outs, map[string]string{"name": "out.bin", "path": outPath})
	}
	d, _ := json.Marshal(map[string]any{"ok": ok, "outputs": outs, "steps": []string{"x"}})
	rel.Assets = append(rel.Assets, &fakeAsset{ID: g.id(), Name: "done.json", Data: d})
	for _, r := range g.runs {
		if r.Title == "render "+job {
			r.Status = "completed"
		}
	}
}

func (g *fakeGitHub) dispatchCount() int { g.mu.Lock(); defer g.mu.Unlock(); return len(g.dispatches) }
func (g *fakeGitHub) hasRelease(tag string) bool {
	g.mu.Lock()
	defer g.mu.Unlock()
	return g.releases[tag] != nil
}

type e2e struct {
	t     *testing.T
	st    *store.Store
	gh    *fakeGitHub
	dir   string
	out   string
	hosts map[string]*httptest.Server
}

func newE2E(t *testing.T) *e2e {
	if _, err := exec.LookPath("python3"); err != nil {
		t.Skip("python3 not available")
	}
	e := &e2e{t: t, st: testStore(t), gh: newFakeGitHub(), dir: t.TempDir(), hosts: map[string]*httptest.Server{}}
	t.Cleanup(e.gh.srv.Close)
	e.out = filepath.Join(e.dir, "out.bin")
	return e
}

// host starts a registry API for hostID (its own Service, same database).
func (e *e2e) host(id string, fence Fence) string {
	s := New(e.st, id, "secret", nil, 3)
	s.claimTTL = 2 * time.Second
	if fence != nil {
		s.fence = func() Fence { return fence }
	}
	srv := httptest.NewServer(s.Handler())
	e.t.Cleanup(srv.Close)
	e.hosts[id] = srv
	return srv.URL
}

func (e *e2e) cmd(url, opid string, extra ...string) *exec.Cmd {
	script := filepath.Join(e.dir, "s.py")
	_ = os.WriteFile(script, []byte("print(1)\n"), 0o644)
	args := append([]string{"../../scripts/gh_render/gh_render.py", "--job-id", "tts1-abc123", "--script", script,
		"--output", e.out, "--poll", "1", "--timeout", "40"}, extra...)
	c := exec.Command("python3", args...)
	c.Env = append(os.Environ(), "GITHUB_API_URL="+e.gh.srv.URL, "GITHUB_TOKEN=t", "GITHUB_REPO=o/r", "MICROFLOW_CKPT=0",
		"MICROFLOW_INTERNAL_URL="+url, "MICROFLOW_INTERNAL_TOKEN=secret", "MICROFLOW_OPERATION_ID="+opid)
	c.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}
	return c
}

func (e *e2e) jobFor(opid string) store.GHJob {
	j, _, err := e.st.GHBegin(context.Background(), "op:"+opid, "tts1", "o/r", "", "peek", "", nil)
	if err != nil {
		e.t.Fatal(err)
	}
	return j
}

func exitCode(err error) int {
	if err == nil {
		return 0
	}
	if ee, ok := err.(*exec.ExitError); ok {
		return ee.ExitCode()
	}
	return -1
}

func TestE2E_Normal_OneDispatch_ConfirmedBeforeCleanup(t *testing.T) {
	e := newE2E(t)
	url := e.host("h1", nil)
	e.gh.onDispatch = func(job string) { time.Sleep(1500 * time.Millisecond); e.gh.finish(job, true, e.out) }
	c := e.cmd(url, "opN")
	outb, err := c.CombinedOutput()
	if err != nil {
		t.Fatalf("gh_render: %v\n%s", err, outb)
	}
	if e.gh.dispatchCount() != 1 {
		t.Fatalf("dispatches=%d", e.gh.dispatchCount())
	}
	if b, _ := os.ReadFile(e.out); string(b) != "VIDEO-BYTES" {
		t.Fatalf("output not downloaded: %q", b)
	}
	j := e.jobFor("opN")
	if j.Status != store.GHOutputDownloaded || !j.ReleaseDeleted || e.gh.hasRelease(j.ReleaseTag) {
		t.Fatalf("job=%+v release still there=%v", j, e.gh.hasRelease(j.ReleaseTag))
	}
}

// Host 1 dies (SIGKILL) while the video renders; host 2 re-runs the node.
func TestE2E_HostCrashDuringRender_NewHostWatchesSameRun(t *testing.T) {
	e := newE2E(t)
	e.gh.onDispatch = func(job string) {}
	c1 := e.cmd(e.host("h1", nil), "opR")
	if err := c1.Start(); err != nil {
		t.Fatal(err)
	}
	deadline := time.Now().Add(20 * time.Second)
	for e.gh.dispatchCount() == 0 && time.Now().Before(deadline) {
		time.Sleep(100 * time.Millisecond)
	}
	time.Sleep(1500 * time.Millisecond) // it is now polling the running job
	_ = syscall.Kill(-c1.Process.Pid, syscall.SIGKILL)
	_ = c1.Wait()
	j := e.jobFor("opR")
	if j.Status != store.GHDispatched && j.Status != store.GHRunning {
		t.Fatalf("status after crash %s", j.Status)
	}
	// the renderer on GitHub finishes while NO host is watching
	e.gh.finish(j.AttemptID, true, e.out)
	// host 2 (after the claim lapsed) continues
	out, err := e.cmd(e.host("h2", nil), "opR").CombinedOutput()
	if err != nil {
		t.Fatalf("host 2: %v\n%s", err, out)
	}
	if e.gh.dispatchCount() != 1 {
		t.Fatalf("a SECOND video was dispatched (%d)", e.gh.dispatchCount())
	}
	if e.gh.cancels != 0 {
		t.Fatalf("the running GitHub job was cancelled")
	}
	if b, _ := os.ReadFile(e.out); string(b) != "VIDEO-BYTES" {
		t.Fatalf("output not recovered")
	}
	if j := e.jobFor("opR"); j.Status != store.GHOutputDownloaded {
		t.Fatalf("%s", j.Status)
	}
}

// Dispatch accepted by GitHub but the answer is lost, then the host dies.
func TestE2E_DispatchAnswerLost_VerifiedNotRedispatched(t *testing.T) {
	e := newE2E(t)
	e.gh.dropDispatchAnswer = true
	e.gh.onDispatch = func(job string) { time.Sleep(2 * time.Second); e.gh.finish(job, true, e.out) }
	out, err := e.cmd(e.host("h1", nil), "opU").CombinedOutput()
	if err != nil {
		t.Fatalf("%v\n%s", err, out)
	}
	if e.gh.dispatchCount() != 1 {
		t.Fatalf("dispatch repeated after an unknown answer: %d", e.gh.dispatchCount())
	}
}

// Crash exactly between the outbox write and the dispatch: the registry says
// "unknown", the new host verifies, finds nothing, and dispatches the SAME attempt once.
func TestE2E_CrashAfterOutbox_BeforeDispatch_SingleDispatchLater(t *testing.T) {
	e := newE2E(t)
	h1 := e.host("h1", nil)
	s := New(e.st, "h1", "secret", nil, 3)
	s.claimTTL = time.Second
	r := s.Do(context.Background(), "begin", Request{LogicalKey: "op:opO", Label: "tts1", Repo: "o/r"})
	if p := s.Do(context.Background(), "prepare", Request{JobID: r.JobID, AttemptID: r.AttemptID}); !p.OK {
		t.Fatalf("%+v", p)
	}
	_ = h1
	time.Sleep(2100 * time.Millisecond) // h1's claim lapses (it is dead)
	e.gh.onDispatch = func(job string) { time.Sleep(1500 * time.Millisecond); e.gh.finish(job, true, e.out) }
	out, err := e.cmd(e.host("h2", nil), "opO").CombinedOutput()
	if err != nil {
		t.Fatalf("%v\n%s", err, out)
	}
	if e.gh.dispatchCount() != 1 {
		t.Fatalf("dispatches=%d want exactly 1", e.gh.dispatchCount())
	}
}

// Run fails: explicit failure; the next invocation is attempt 2 of the same job.
func TestE2E_RunFailed_RetryIsNewAttempt(t *testing.T) {
	e := newE2E(t)
	url := e.host("h1", nil)
	e.gh.onDispatch = func(job string) { time.Sleep(1200 * time.Millisecond); e.gh.finish(job, false, "") }
	out, err := e.cmd(url, "opF").CombinedOutput()
	if exitCode(err) != 3 {
		t.Fatalf("exit %d: %s", exitCode(err), out)
	}
	j := e.jobFor("opF")
	if j.Status != store.GHFailed {
		t.Fatalf("%s", j.Status)
	}
	e.gh.onDispatch = func(job string) { time.Sleep(1200 * time.Millisecond); e.gh.finish(job, true, e.out) }
	out, err = e.cmd(url, "opF").CombinedOutput()
	if err != nil {
		t.Fatalf("%v\n%s", err, out)
	}
	if e.gh.dispatchCount() != 2 || !strings.HasSuffix(e.gh.dispatches[1], "-a2") || strings.TrimSuffix(e.gh.dispatches[1], "-a2") != e.gh.dispatches[0] {
		t.Fatalf("dispatches %v", e.gh.dispatches)
	}
}

// An old host (lost leadership) must not dispatch anything.
func TestE2E_FencedHost_ExitsWithoutTouchingGitHub(t *testing.T) {
	e := newE2E(t)
	f := &fakeFence{tok: 1}
	url := e.host("old", f) // f.ok == false
	out, err := e.cmd(url, "opX").CombinedOutput()
	if exitCode(err) != 6 {
		t.Fatalf("exit %d: %s", exitCode(err), out)
	}
	if e.gh.dispatchCount() != 0 {
		t.Fatalf("fenced host dispatched")
	}
}

// SIGTERM (Render stops the host): the GitHub run is NOT cancelled and the release stays.
func TestE2E_HostStop_DoesNotCancelRunOrDeleteRelease(t *testing.T) {
	e := newE2E(t)
	e.gh.onDispatch = func(job string) {}
	c := e.cmd(e.host("h1", nil), "opT")
	if err := c.Start(); err != nil {
		t.Fatal(err)
	}
	for i := 0; i < 200 && e.gh.dispatchCount() == 0; i++ {
		time.Sleep(100 * time.Millisecond)
	}
	time.Sleep(1500 * time.Millisecond)
	_ = syscall.Kill(c.Process.Pid, syscall.SIGTERM)
	_ = c.Wait()
	if e.gh.cancels != 0 {
		t.Fatalf("run cancelled on host stop")
	}
	if !e.gh.hasRelease("render-" + e.jobFor("opT").AttemptID) {
		t.Fatalf("release deleted on host stop")
	}
}

// Without the registry (standalone / MICROFLOW_GH_REGISTRY=0) the original flow still works.
func TestE2E_LegacyMode_StillWorks(t *testing.T) {
	e := newE2E(t)
	e.gh.onDispatch = func(job string) { time.Sleep(1200 * time.Millisecond); e.gh.finish(job, true, e.out) }
	c := e.cmd("", "")
	c.Env = append(c.Env, "MICROFLOW_GH_REGISTRY=0")
	out, err := c.CombinedOutput()
	if err != nil {
		t.Fatalf("%v\n%s", err, out)
	}
	if e.gh.dispatchCount() != 1 {
		t.Fatalf("dispatches %d", e.gh.dispatchCount())
	}
	if b, _ := os.ReadFile(e.out); string(b) != "VIDEO-BYTES" {
		t.Fatalf("output missing")
	}
	if e.gh.hasRelease("render-tts1-abc123") {
		t.Fatalf("legacy cleanup did not delete the release")
	}
}
