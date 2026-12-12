package ghjobs

import (
	"context"
	"fmt"
	"os"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"microflow/internal/store"
)

func testStore(t *testing.T) *store.Store {
	t.Helper()
	url := os.Getenv("MICROFLOW_TEST_DATABASE_URL")
	if url == "" {
		t.Skip("MICROFLOW_TEST_DATABASE_URL not set")
	}
	st, err := store.Open(context.Background(), url)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(st.Close)
	if err := st.ApplyHASchema(context.Background()); err != nil {
		t.Fatal(err)
	}
	if err := st.TestResetHA(context.Background()); err != nil {
		t.Fatal(err)
	}
	return st
}

type fakeFence struct {
	tok int64
	ok  atomic.Bool
}

func (f *fakeFence) Token() int64 { return f.tok }
func (f *fakeFence) Verify(ctx context.Context) error {
	if !f.ok.Load() {
		return fmt.Errorf("not leader")
	}
	return nil
}

func host(st *store.Store, id string, f *fakeFence) *Service {
	s := New(st, id, "tok", func() Fence {
		if f == nil {
			return nil
		}
		return f
	}, 3)
	if f == nil {
		s.fence = nil
	}
	return s
}

var ctx = context.Background()

func begin(t *testing.T, s *Service, key string) Response {
	t.Helper()
	r := s.Do(ctx, "begin", Request{LogicalKey: key, Label: "tts1", Repo: "o/r", ExecutionID: "ex1"})
	if !r.OK {
		t.Fatalf("begin: %+v", r)
	}
	return r
}

// Crash right after dispatch (outbox written, GitHub answer lost): the next
// host must NOT dispatch again; it is told to verify the existing run.
func TestCrashAfterDispatch_NextHostVerifiesNeverRedispatches(t *testing.T) {
	st := testStore(t)
	lease, ok, err := st.HATryAcquire(ctx, "h1~1", "h1", time.Minute)
	if err != nil || !ok {
		t.Fatal(err)
	}
	f1 := &fakeFence{tok: lease.FencingToken}
	f1.ok.Store(true)
	h1 := host(st, "h1", f1)
	r := begin(t, h1, "op:A")
	if r.Action != "dispatch" {
		t.Fatalf("first call: %s", r.Action)
	}
	if p := h1.Do(ctx, "prepare", Request{JobID: r.JobID, AttemptID: r.AttemptID}); !p.OK {
		t.Fatalf("prepare: %+v", p)
	}
	// --- host 1 dies here: the repository_dispatch request may or may not have left ---
	time.Sleep(10 * time.Millisecond)
	st.GHUnclaim(ctx, r.JobID, "h1") // its claim lapses
	h2 := host(st, "h2", nil)
	r2 := begin(t, h2, "op:A")
	if r2.Action != "verify" || r2.JobID != r.JobID || r2.AttemptID != r.AttemptID {
		t.Fatalf("host 2 got %+v, want verify of the same job/attempt", r2)
	}
	// verification found the run on GitHub -> record it, continue monitoring
	if d := h2.Do(ctx, "dispatched", Request{JobID: r.JobID, AttemptID: r.AttemptID, RunID: 4242, RunURL: "u"}); !d.OK {
		t.Fatalf("%+v", d)
	}
	st.GHUnclaim(ctx, r.JobID, "h2")
	h3 := host(st, "h3", nil)
	r3 := begin(t, h3, "op:A")
	if r3.Action != "monitor" || r3.RunID != 4242 {
		t.Fatalf("host 3: %+v", r3)
	}
	// a second prepare for the same attempt is impossible
	if p := h3.Do(ctx, "prepare", Request{JobID: r.JobID, AttemptID: r.AttemptID}); p.OK {
		t.Fatalf("a job already dispatched could be dispatched again")
	}
}

// Host1 -> Host2 -> Host3 keep following the SAME run, then download once.
func TestHostChain_SameRun_OutputRecovered(t *testing.T) {
	st := testStore(t)
	h1 := host(st, "h1", nil)
	r := begin(t, h1, "op:B")
	h1.Do(ctx, "prepare", Request{JobID: r.JobID, AttemptID: r.AttemptID})
	h1.Do(ctx, "dispatched", Request{JobID: r.JobID, AttemptID: r.AttemptID})
	h1.Do(ctx, "run", Request{JobID: r.JobID, RunID: 99, RunURL: "run-url", Progress: map[string]any{"phase": "render"}})
	st.GHUnclaim(ctx, r.JobID, "h1")

	h2 := host(st, "h2", nil)
	r2 := begin(t, h2, "op:B")
	if r2.Action != "monitor" || r2.RunID != 99 || r2.JobID != r.JobID {
		t.Fatalf("h2: %+v", r2)
	}
	h2.Do(ctx, "complete", Request{JobID: r.JobID, Outputs: []map[string]any{{"name": "a.mp3", "path": "/tmp/a.mp3"}}})
	st.GHUnclaim(ctx, r.JobID, "h2") // h2 dies after "complete", before download

	h3 := host(st, "h3", nil)
	r3 := begin(t, h3, "op:B")
	if r3.Action != "download" || len(r3.Outputs) != 1 || r3.RunID != 99 {
		t.Fatalf("h3: %+v", r3)
	}
	if got := h3.Do(ctx, "downloaded", Request{JobID: r.JobID}); !got.OK {
		t.Fatalf("%+v", got)
	}
	h3.Do(ctx, "released", Request{JobID: r.JobID})
	r4 := begin(t, h3, "op:B")
	if r4.Action != "done" || !r4.ReleaseDeleted {
		t.Fatalf("after confirmed download: %+v", r4)
	}
	ev, _ := st.GHJobEvents(ctx, r.JobID)
	t.Logf("audit trail: %v", ev)
	// release deletion is only recorded AFTER the download was confirmed
	j, _ := st.GHGet(ctx, r.JobID)
	if j.DownloadedAt == nil || j.OutputStatus != "downloaded" {
		t.Fatalf("%+v", j)
	}
}

// Two hosts try to recover the same logical job at once: only one may work on it.
func TestConcurrentRecovery_OneClaimant(t *testing.T) {
	st := testStore(t)
	h0 := host(st, "h0", nil)
	r := begin(t, h0, "op:C")
	h0.Do(ctx, "prepare", Request{JobID: r.JobID, AttemptID: r.AttemptID})
	h0.Do(ctx, "dispatched", Request{JobID: r.JobID, AttemptID: r.AttemptID, RunID: 5})
	h0.Do(ctx, "unclaim", Request{JobID: r.JobID})
	var wg sync.WaitGroup
	var monitors, waiters atomic.Int32
	for i := 0; i < 10; i++ {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			resp := host(st, fmt.Sprintf("hx%d", i), nil).Do(ctx, "begin", Request{LogicalKey: "op:C", Label: "tts1"})
			switch resp.Action {
			case "monitor":
				monitors.Add(1)
			case "wait":
				waiters.Add(1)
			default:
				t.Errorf("unexpected %+v", resp)
			}
		}(i)
	}
	wg.Wait()
	if monitors.Load() != 1 || waiters.Load() != 9 {
		t.Fatalf("monitors=%d waiters=%d", monitors.Load(), waiters.Load())
	}
}

// Parallel first-time begin: exactly one logical job, exactly one dispatchable attempt.
func TestParallelBegin_SingleLogicalJob(t *testing.T) {
	st := testStore(t)
	var wg sync.WaitGroup
	ids := make(chan string, 10)
	var disp atomic.Int32
	for i := 0; i < 10; i++ {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			s := host(st, fmt.Sprintf("p%d", i), nil)
			r := s.Do(ctx, "begin", Request{LogicalKey: "op:D", Label: "tts1"})
			ids <- r.JobID
			if r.Action == "dispatch" {
				if p := s.Do(ctx, "prepare", Request{JobID: r.JobID, AttemptID: r.AttemptID}); p.OK {
					disp.Add(1)
				}
			}
		}(i)
	}
	wg.Wait()
	close(ids)
	first := ""
	for id := range ids {
		if first == "" {
			first = id
		}
		if id != first {
			t.Fatalf("two logical ids for one key: %s %s", first, id)
		}
	}
	if disp.Load() != 1 {
		t.Fatalf("%d dispatches prepared", disp.Load())
	}
}

// Remote run failed: the logical job id is permanent, the attempt id changes.
func TestFailedRun_NewAttemptSameJobID_Capped(t *testing.T) {
	st := testStore(t)
	h := host(st, "h", nil)
	r := begin(t, h, "op:E")
	for n := 1; n <= 3; n++ {
		if r.Attempt != n || r.JobID == "" {
			t.Fatalf("attempt %d: %+v", n, r)
		}
		h.Do(ctx, "prepare", Request{JobID: r.JobID, AttemptID: r.AttemptID})
		h.Do(ctx, "dispatched", Request{JobID: r.JobID, AttemptID: r.AttemptID})
		h.Do(ctx, "fail", Request{JobID: r.JobID, Reason: "remote job failed"})
		next := h.Do(ctx, "begin", Request{LogicalKey: "op:E", Label: "tts1"})
		if n == 3 {
			if next.Action != "failed" {
				t.Fatalf("attempt cap not enforced: %+v", next)
			}
			return
		}
		if next.JobID != r.JobID || next.AttemptID == r.AttemptID || next.ReleaseTag == r.ReleaseTag {
			t.Fatalf("attempt %d -> %+v", n, next)
		}
		r = next
	}
}

// Stale host (old fencing token) cannot start a dispatch.
func TestFencedHostCannotPrepareDispatch(t *testing.T) {
	st := testStore(t)
	f := &fakeFence{tok: 1}
	f.ok.Store(false)
	h := host(st, "old", f)
	r := begin(t, h, "op:F")
	p := h.Do(ctx, "prepare", Request{JobID: r.JobID, AttemptID: r.AttemptID})
	if p.OK || !p.Fenced {
		t.Fatalf("%+v", p)
	}
	j, _ := st.GHGet(ctx, r.JobID)
	if j.Status != store.GHCreated {
		t.Fatalf("status moved to %s", j.Status)
	}
}

// Definite GitHub rejection returns the job to CREATED (nothing was started).
func TestDispatchRejected_BackToCreated(t *testing.T) {
	st := testStore(t)
	h := host(st, "h", nil)
	r := begin(t, h, "op:G")
	h.Do(ctx, "prepare", Request{JobID: r.JobID, AttemptID: r.AttemptID})
	if x := h.Do(ctx, "dispatch_rejected", Request{JobID: r.JobID, AttemptID: r.AttemptID, Reason: "HTTP 422"}); !x.OK {
		t.Fatalf("%+v", x)
	}
	if p := h.Do(ctx, "prepare", Request{JobID: r.JobID, AttemptID: r.AttemptID}); !p.OK {
		t.Fatalf("retry of the same attempt: %+v", p)
	}
}

func TestAPIRequiresTokenAndLoopback(t *testing.T) {
	st := testStore(t)
	s := host(st, "h", nil)
	h := s.Handler()
	for _, tc := range []struct {
		remote, auth string
		want         int
	}{{"127.0.0.1:5555", "Bearer tok", 200}, {"127.0.0.1:5555", "Bearer bad", 401}, {"10.0.0.5:1", "Bearer tok", 403}} {
		rec := newRec()
		req := newReq("/internal/gh/begin", `{"logical_key":"op:H","label":"x"}`)
		req.RemoteAddr = tc.remote
		req.Header.Set("Authorization", tc.auth)
		h.ServeHTTP(rec, req)
		if rec.Code != tc.want {
			t.Fatalf("%v -> %d want %d", tc, rec.Code, tc.want)
		}
	}
}
