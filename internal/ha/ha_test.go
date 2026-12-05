package ha

// Failure-simulation tests against a REAL PostgreSQL (set
// MICROFLOW_TEST_DATABASE_URL to a scratch database; they are skipped
// otherwise). Every scenario checks the same invariants:
//   - never two hosts that both believe they are leader at the same instant
//     (sampled every 40ms from each host's own local view),
//   - the fencing token only grows,
//   - recovery behaviour is the intended one.

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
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
	ctx := context.Background()
	st, err := store.Open(ctx, url)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(st.Close)
	if err := st.ApplyHASchema(ctx); err != nil {
		t.Fatal(err)
	}
	if err := st.ApplyHASchema(ctx); err != nil { // idempotent
		t.Fatalf("second migration run: %v", err)
	}
	if err := st.TestResetHA(ctx); err != nil {
		t.Fatal(err)
	}
	return st
}

func testCfg(id string, prio int) Config {
	c := Config{
		Enabled: true, HostID: id, HostName: id, DefaultPriority: prio, Incarnation: id + "~" + randHex(3),
		LeaseTTL: 3 * time.Second, RenewEvery: 400 * time.Millisecond, SafetyMargin: 1 * time.Second,
		HeartbeatEvery: 300 * time.Millisecond, ObserveEvery: 150 * time.Millisecond, RenewTimeout: 900 * time.Millisecond,
		FailoverConfirmations: 2, RankDelay: 250 * time.Millisecond, HostStaleAfter: 2 * time.Second,
		OfflineAfter: 6 * time.Second, RemovedAfter: time.Hour, StabilityWindow: 1500 * time.Millisecond,
		MinSwitchInterval: 2500 * time.Millisecond, HandoverMaxDefer: 5 * time.Second, HandoverGrace: 400 * time.Millisecond,
		PeerProbeEvery: time.Hour, DiscoveryEvery: time.Hour, CriticalChecks: 2, MemCriticalMB: 0, MaxGoroutines: 0,
	}
	c.normalize()
	return c
}

// flaky wraps a Backend so a test can cut a host (or everybody) off from the DB.
type flaky struct {
	Backend
	down *atomic.Bool
}

var errDown = errors.New("simulated: database unreachable")

func (f flaky) chk() error {
	if f.down != nil && f.down.Load() {
		return errDown
	}
	return nil
}
func (f flaky) HARegisterHost(c context.Context, m store.HASelf) (store.HAHost, error) {
	if e := f.chk(); e != nil {
		return store.HAHost{}, e
	}
	return f.Backend.HARegisterHost(c, m)
}
func (f flaky) HAHeartbeat(c context.Context, a, b, d string, e map[string]any) error {
	if x := f.chk(); x != nil {
		return x
	}
	return f.Backend.HAHeartbeat(c, a, b, d, e)
}
func (f flaky) HAListHosts(c context.Context) ([]store.HAHost, error) {
	if e := f.chk(); e != nil {
		return nil, e
	}
	return f.Backend.HAListHosts(c)
}
func (f flaky) HAGetLease(c context.Context) (store.HALease, error) {
	if e := f.chk(); e != nil {
		return store.HALease{}, e
	}
	return f.Backend.HAGetLease(c)
}
func (f flaky) HATryAcquire(c context.Context, a, b string, d time.Duration) (store.HALease, bool, error) {
	if e := f.chk(); e != nil {
		return store.HALease{}, false, e
	}
	return f.Backend.HATryAcquire(c, a, b, d)
}
func (f flaky) HARenew(c context.Context, a string, t int64, d time.Duration) (store.HALease, bool, error) {
	if e := f.chk(); e != nil {
		return store.HALease{}, false, e
	}
	return f.Backend.HARenew(c, a, t, d)
}
func (f flaky) HARelease(c context.Context, a string, t int64, h string) (bool, error) {
	if e := f.chk(); e != nil {
		return false, e
	}
	return f.Backend.HARelease(c, a, t, h)
}
func (f flaky) HAVerifyFence(c context.Context, t int64) (bool, error) {
	if e := f.chk(); e != nil {
		return false, e
	}
	return f.Backend.HAVerifyFence(c, t)
}
func (f flaky) HAPing(c context.Context) error {
	if e := f.chk(); e != nil {
		return e
	}
	return f.Backend.HAPing(c)
}
func (f flaky) HARequestHandover(c context.Context, h string) error {
	if e := f.chk(); e != nil {
		return e
	}
	return f.Backend.HARequestHandover(c, h)
}
func (f flaky) HAClearHandover(c context.Context) error {
	if e := f.chk(); e != nil {
		return e
	}
	return f.Backend.HAClearHandover(c)
}
func (f flaky) HAMarkLeader(c context.Context, h string) error {
	if e := f.chk(); e != nil {
		return e
	}
	return f.Backend.HAMarkLeader(c, h)
}

// host is one simulated MicroFlow process.
type host struct {
	id      string
	mgr     *Manager
	cancel  context.CancelFunc
	idle    atomic.Bool
	mu      sync.Mutex
	lead    *Leadership
	wonAt   []time.Time
	lostAt  time.Time
	lostWhy string
}

func (h *host) leader() *Leadership {
	h.mu.Lock()
	defer h.mu.Unlock()
	return h.lead
}

func (h *host) believesLeader() bool {
	l := h.leader()
	return l != nil && l.Valid()
}

func startHost(t *testing.T, be Backend, id string, prio int, tweak func(*Config)) *host {
	t.Helper()
	cfg := testCfg(id, prio)
	if tweak != nil {
		tweak(&cfg)
		cfg.normalize()
	}
	h := &host{id: id}
	h.idle.Store(true)
	h.mgr = New(cfg, be, Hooks{IsIdle: func() bool { return h.idle.Load() }, Logf: func(f string, a ...any) { t.Logf("[%s] "+f, append([]any{id}, a...)...) }})
	ctx, cancel := context.WithCancel(context.Background())
	h.cancel = cancel
	t.Cleanup(cancel)
	if err := h.mgr.Start(ctx); err != nil {
		t.Fatalf("start %s: %v", id, err)
	}
	go func() {
		l, err := h.mgr.WaitForLeadership(ctx)
		if err != nil {
			return
		}
		h.mu.Lock()
		h.lead = l
		h.wonAt = append(h.wonAt, time.Now())
		h.mu.Unlock()
		l.Run(ctx)
		select {
		case <-l.Lost():
			h.mu.Lock()
			h.lostAt, h.lostWhy = time.Now(), l.Reason()
			h.mu.Unlock()
		case <-ctx.Done():
		}
	}()
	return h
}

// crash = the process vanishes: no release, no goodbye.
func (h *host) crash() { h.cancel() }

// splitBrainWatch samples every 40ms and records any instant at which more
// than one host believes it is leader.
type splitBrainWatch struct {
	mu         sync.Mutex
	violations []string
	stop       chan struct{}
	maxToken   int64
	tokenDrop  bool
}

func watch(t *testing.T, st *store.Store, hosts ...*host) *splitBrainWatch {
	w := &splitBrainWatch{stop: make(chan struct{})}
	go func() {
		tk := time.NewTicker(40 * time.Millisecond)
		defer tk.Stop()
		for {
			select {
			case <-w.stop:
				return
			case <-tk.C:
			}
			n := 0
			var who []string
			for _, h := range hosts {
				if h.believesLeader() {
					n++
					who = append(who, h.id)
				}
			}
			if n > 1 {
				w.mu.Lock()
				w.violations = append(w.violations, fmt.Sprintf("%v all believe they lead", who))
				w.mu.Unlock()
			}
			if l, err := st.HAGetLease(context.Background()); err == nil {
				w.mu.Lock()
				if l.FencingToken < w.maxToken {
					w.tokenDrop = true
				}
				if l.FencingToken > w.maxToken {
					w.maxToken = l.FencingToken
				}
				w.mu.Unlock()
			}
		}
	}()
	t.Cleanup(func() { close(w.stop) })
	return w
}

func (w *splitBrainWatch) check(t *testing.T) {
	t.Helper()
	w.mu.Lock()
	defer w.mu.Unlock()
	if len(w.violations) > 0 {
		t.Fatalf("SPLIT BRAIN: %d violation(s), first: %s", len(w.violations), w.violations[0])
	}
	if w.tokenDrop {
		t.Fatalf("fencing token decreased")
	}
}

func waitFor(t *testing.T, d time.Duration, what string, f func() bool) {
	t.Helper()
	dl := time.Now().Add(d)
	for time.Now().Before(dl) {
		if f() {
			return
		}
		time.Sleep(40 * time.Millisecond)
	}
	t.Fatalf("timeout after %s waiting for: %s", d, what)
}

func leaderOf(hosts ...*host) *host {
	for _, h := range hosts {
		if h.believesLeader() {
			return h
		}
	}
	return nil
}

// 1. Primary healthy: it leads, the backup stays standby, nothing switches.
func TestScenario01_PrimaryNormal_NoUnnecessarySwitching(t *testing.T) {
	st := testStore(t)
	a := startHost(t, st, "host-a", 10, nil)
	waitFor(t, 5*time.Second, "A leads", a.believesLeader)
	b := startHost(t, st, "host-b", 20, nil)
	w := watch(t, st, a, b)
	time.Sleep(6 * time.Second) // two full lease TTLs
	w.check(t)
	if !a.believesLeader() || b.believesLeader() {
		t.Fatalf("expected A to lead and B to stand by")
	}
	if got := a.mgr.Transitions(); got != 1 {
		t.Fatalf("A became leader %d times, want 1", got)
	}
	if b.mgr.Role() != RoleStandby {
		t.Fatalf("B role %s", b.mgr.Role())
	}
	l, _ := st.HAGetLease(context.Background())
	if l.FencingToken != 1 {
		t.Fatalf("token = %d, want 1 (no switch happened)", l.FencingToken)
	}
}

// 2 + 3 + 10. Primary dies hard (kill / OOM / restart loop): the backup takes
// over only after the lease expired AND repeated confirmations; the token grows.
func TestScenario02_PrimaryCrash_FailoverAfterConfirmation(t *testing.T) {
	st := testStore(t)
	a := startHost(t, st, "host-a", 10, nil)
	waitFor(t, 5*time.Second, "A leads", a.believesLeader)
	b := startHost(t, st, "host-b", 20, nil)
	w := watch(t, st, a, b)
	time.Sleep(time.Second)
	crashed := time.Now()
	a.crash()
	waitFor(t, 15*time.Second, "B takes over", b.believesLeader)
	took := time.Since(crashed)
	if took < 2*time.Second {
		t.Fatalf("B took over after only %s: too fast to be evidence-based (lease TTL 3s)", took)
	}
	t.Logf("failover took %s", took.Round(10*time.Millisecond))
	l, _ := st.HAGetLease(context.Background())
	if l.FencingToken != 2 {
		t.Fatalf("token = %d, want 2", l.FencingToken)
	}
	w.check(t)
}

// 3b. OOM-restart loop: the same host crashes repeatedly. Each crash costs one
// real failover; the survivors never ping-pong in between.
func TestScenario10_RepeatedCrashes_NoThrashing(t *testing.T) {
	st := testStore(t)
	b := startHost(t, st, "host-b", 20, nil)
	waitFor(t, 5*time.Second, "B leads", b.believesLeader)
	crashes := 0
	var cur *host
	for i := 0; i < 3; i++ {
		cur = startHost(t, st, "host-a", 10, nil) // same stable host id, new incarnation
		time.Sleep(1200 * time.Millisecond)
		if cur.believesLeader() {
			t.Fatalf("restarted primary seized leadership immediately (would be unnecessary switching)")
		}
		cur.crash()
		crashes++
	}
	if !b.believesLeader() {
		t.Fatalf("B lost leadership although it was healthy all along")
	}
	if b.mgr.Transitions() != 1 {
		t.Fatalf("B transitions=%d want 1", b.mgr.Transitions())
	}
}

// 4. Network cut between the LEADER and the database (the DB itself is fine):
// the leader must stop itself BEFORE the other host may take over.
func TestScenario04_LeaderNetworkCut_SelfFenceBeforeTakeover(t *testing.T) {
	st := testStore(t)
	var down atomic.Bool
	a := startHost(t, flaky{Backend: st, down: &down}, "host-a", 10, nil)
	waitFor(t, 5*time.Second, "A leads", a.believesLeader)
	b := startHost(t, st, "host-b", 20, nil)
	w := watch(t, st, a, b)
	time.Sleep(700 * time.Millisecond)
	down.Store(true)
	waitFor(t, 15*time.Second, "B takes over", b.believesLeader)
	a.mu.Lock()
	lostAt := a.lostAt
	a.mu.Unlock()
	if lostAt.IsZero() {
		t.Fatalf("A never fenced itself")
	}
	b.mu.Lock()
	won := b.wonAt[0]
	b.mu.Unlock()
	if !lostAt.Before(won) {
		t.Fatalf("A stopped at %v but B started at %v: overlap", lostAt, won)
	}
	t.Logf("A self-fenced %s before B took over (%s)", won.Sub(lostAt).Round(time.Millisecond), a.lostWhy)
	w.check(t)
	// A comes back with the old token: it must not be able to act.
	down.Store(false)
	if err := a.leader().Verify(context.Background()); err == nil {
		t.Fatalf("stale leader passed the fencing check")
	}
}

// 5 + 11. The DATABASE is down for everybody for longer than the lease.
// Nobody may declare themselves leader during the outage, nobody accuses the
// other host, and exactly one leader emerges afterwards.
func TestScenario05_DatabaseOutage_NoSplitBrain_RecoversAfter(t *testing.T) {
	st := testStore(t)
	var down atomic.Bool
	fa := flaky{Backend: st, down: &down}
	a := startHost(t, fa, "host-a", 10, nil)
	waitFor(t, 5*time.Second, "A leads", a.believesLeader)
	b := startHost(t, flaky{Backend: st, down: &down}, "host-b", 20, nil)
	w := watch(t, st, a, b)
	time.Sleep(700 * time.Millisecond)
	down.Store(true)
	time.Sleep(5 * time.Second) // > lease TTL
	if a.believesLeader() {
		t.Fatalf("A still believes it leads after a >TTL database outage (must have stopped)")
	}
	if b.believesLeader() {
		t.Fatalf("B claimed leadership while the database was down")
	}
	// hosts are not blamed for the outage
	hs, _ := st.HAListHosts(context.Background())
	for _, h := range hs {
		if h.HealthStatus == HealthUnhealthy {
			t.Fatalf("host %s was marked unhealthy because of a DATABASE outage", h.HostID)
		}
	}
	down.Store(false)
	waitFor(t, 20*time.Second, "one host leads after recovery", func() bool { return leaderOf(a, b) != nil })
	time.Sleep(time.Second)
	w.check(t)
}

// 7. Two hosts race for the same free lease: the database picks exactly one.
func TestScenario07_SimultaneousElection_ExactlyOneWinner(t *testing.T) {
	st := testStore(t)
	ctx := context.Background()
	for round := 0; round < 25; round++ {
		var wins atomic.Int32
		var wg sync.WaitGroup
		start := make(chan struct{})
		for i := 0; i < 8; i++ {
			wg.Add(1)
			go func(i int) {
				defer wg.Done()
				<-start
				_, ok, err := st.HATryAcquire(ctx, fmt.Sprintf("inc-%d-%d", round, i), fmt.Sprintf("h%d", i), 800*time.Millisecond)
				if err != nil {
					t.Error(err)
				}
				if ok {
					wins.Add(1)
				}
			}(i)
		}
		close(start)
		wg.Wait()
		if wins.Load() != 1 {
			t.Fatalf("round %d: %d winners", round, wins.Load())
		}
		time.Sleep(900 * time.Millisecond) // let the lease expire for the next round
	}
}

// 8 + 12. Old leader returns while a new leader exists: it cannot renew, its
// fence fails, and it cannot start a GitHub dispatch with its old token.
func TestScenario12_StaleHostReturns_IsFenced(t *testing.T) {
	st := testStore(t)
	ctx := context.Background()
	t1, ok, _ := st.HATryAcquire(ctx, "old~1", "old", time.Second)
	if !ok {
		t.Fatal("first acquire")
	}
	time.Sleep(1200 * time.Millisecond)
	t2, ok, _ := st.HATryAcquire(ctx, "new~1", "new", 10*time.Second)
	if !ok || t2.FencingToken <= t1.FencingToken {
		t.Fatalf("takeover failed or token not increased: %+v %+v", t1, t2)
	}
	if _, ok, _ := st.HARenew(ctx, "old~1", t1.FencingToken, 10*time.Second); ok {
		t.Fatalf("old leader renewed a lease it no longer owns")
	}
	if ok, _ := st.HAVerifyFence(ctx, t1.FencingToken); ok {
		t.Fatalf("old token still verifies")
	}
	if ok, _ := st.HAVerifyFence(ctx, t2.FencingToken); !ok {
		t.Fatalf("current token does not verify")
	}
	j, _, err := st.GHBegin(ctx, "op:fence-test", "tts1", "o/r", "exec1", "old", "", nil)
	if err != nil {
		t.Fatal(err)
	}
	if err := st.GHPrepareDispatch(ctx, j.JobID, j.AttemptID, "old", t1.FencingToken, nil); !errors.Is(err, store.ErrGHJobFenced) {
		t.Fatalf("stale host was allowed to prepare a dispatch: %v", err)
	}
	if err := st.GHPrepareDispatch(ctx, j.JobID, j.AttemptID, "new", t2.FencingToken, nil); err != nil {
		t.Fatalf("current leader refused: %v", err)
	}
}

// 13. Render rolling deploy: the old instance releases on SIGTERM, the new one
// takes over at once (no waiting for expiry, no confirmation rounds).
func TestScenario13_RollingDeploy_GracefulHandover(t *testing.T) {
	st := testStore(t)
	a := startHost(t, st, "host-a", 10, nil)
	waitFor(t, 5*time.Second, "A leads", a.believesLeader)
	b := startHost(t, st, "host-b", 20, nil)
	w := watch(t, st, a, b)
	time.Sleep(600 * time.Millisecond)
	t0 := time.Now()
	a.leader().Release(context.Background())
	a.cancel()
	waitFor(t, 6*time.Second, "B takes over", b.believesLeader)
	if d := time.Since(t0); d > 2500*time.Millisecond {
		t.Fatalf("graceful hand-over took %s; should be well below the lease TTL", d)
	}
	w.check(t)
}

// 9. Scheduler guard semantics: a leader whose fence failed cannot start work.
func TestScenario09_GuardRefusesAfterLeadershipLost(t *testing.T) {
	st := testStore(t)
	a := startHost(t, st, "host-a", 10, nil)
	waitFor(t, 5*time.Second, "A leads", a.believesLeader)
	l := a.leader()
	if err := l.Verify(context.Background()); err != nil {
		t.Fatalf("leader refused: %v", err)
	}
	// someone steals the lease row (simulates an expired + taken-over lease)
	_, _ = st.HARelease(context.Background(), l.Holder, l.Token, "")
	if _, ok, _ := st.HATryAcquire(context.Background(), "usurper~1", "usurper", 10*time.Second); !ok {
		t.Fatal("usurper could not acquire a released lease")
	}
	if err := l.Verify(context.Background()); !errors.Is(err, ErrNotLeader) {
		t.Fatalf("Verify after takeover = %v, want ErrNotLeader", err)
	}
}

// 14. All backups unavailable: the leader just keeps leading; a critical
// self-check with NO healthy peer never causes a pointless hand-over.
func TestScenario14_NoBackups_LeaderStaysEvenWhenCritical(t *testing.T) {
	st := testStore(t)
	var crit atomic.Bool
	a := startHost(t, st, "host-a", 10, nil)
	a.mgr.AddCheck(Check{Name: "engine", Critical: true, LeaderOnly: true, Fn: func(context.Context) error {
		if crit.Load() {
			return errors.New("simulated scheduler stall")
		}
		return nil
	}})
	waitFor(t, 5*time.Second, "A leads", a.believesLeader)
	crit.Store(true)
	time.Sleep(3 * time.Second)
	if !a.believesLeader() {
		t.Fatalf("leader gave up although no healthy peer exists")
	}
}

// 14b. With a healthy peer, a sustained critical problem hands leadership over.
func TestScenario14b_CriticalWithHealthyPeer_HandsOver(t *testing.T) {
	st := testStore(t)
	var crit atomic.Bool
	a := startHost(t, st, "host-a", 10, nil)
	a.mgr.AddCheck(Check{Name: "engine", Critical: true, LeaderOnly: true, Fn: func(context.Context) error {
		if crit.Load() {
			return errors.New("simulated scheduler stall")
		}
		return nil
	}})
	waitFor(t, 5*time.Second, "A leads", a.believesLeader)
	b := startHost(t, st, "host-b", 20, nil)
	w := watch(t, st, a, b)
	waitFor(t, 5*time.Second, "B healthy in registry", func() bool {
		hs, _ := st.HAListHosts(context.Background())
		for _, h := range hs {
			if h.HostID == "host-b" && h.HealthStatus == HealthHealthy {
				return true
			}
		}
		return false
	})
	crit.Store(true)
	waitFor(t, 15*time.Second, "B takes over", b.believesLeader)
	w.check(t)
}

// 15. Old registry rows (ghost host, unverified discovered host) neither block
// nor delay an election and are never activated.
func TestScenario15_StaleAndUnknownRegistryEntriesIgnored(t *testing.T) {
	st := testStore(t)
	ctx := context.Background()
	if _, err := st.HARegisterHost(ctx, store.HASelf{HostID: "ghost", DefaultPriority: 1}); err != nil {
		t.Fatal(err)
	}
	if _, err := st.HAUpsertDiscovered(ctx, store.HADiscovered{RenderServiceID: "srv-unknown", Name: "mystery", URL: "http://x.invalid"}); err != nil {
		t.Fatal(err)
	}
	hs, _ := st.HAListHosts(ctx)
	for _, h := range hs {
		if h.HostID == "render:srv-unknown" && (h.Verified || h.HostStatus != "discovered") {
			t.Fatalf("discovered host must be unverified: %+v", h)
		}
	}
	time.Sleep(2300 * time.Millisecond) // ghost heartbeat goes stale
	t0 := time.Now()
	b := startHost(t, st, "host-b", 50, nil)
	waitFor(t, 6*time.Second, "B leads despite ghost priority 1", b.believesLeader)
	if time.Since(t0) > 4*time.Second {
		t.Fatalf("B waited %s behind a ghost host", time.Since(t0))
	}
	l, _ := st.HAGetLease(ctx)
	if l.HolderHost != "host-b" {
		t.Fatalf("holder = %q", l.HolderHost)
	}
}

// 6 + failback + loop prevention. The primary returns: no immediate switch;
// after the stability window it asks; the leader hands over only when idle.
func TestScenario06_PrimaryReturns_FailbackOnlyWhenStableAndIdle(t *testing.T) {
	st := testStore(t)
	ctx := context.Background()
	b := startHost(t, st, "host-b", 20, nil)
	waitFor(t, 5*time.Second, "B leads", b.believesLeader)
	b.idle.Store(false) // B is busy running a workflow
	a := startHost(t, st, "host-a", 10, nil)
	w := watch(t, st, a, b)
	time.Sleep(1 * time.Second)
	if a.believesLeader() {
		t.Fatalf("primary seized leadership the moment it came back")
	}
	// stability + min-switch pass, B is busy: a request appears, but B keeps working
	waitFor(t, 10*time.Second, "failback request posted", func() bool {
		l, _ := st.HAGetLease(ctx)
		return l.HandoverTo == "host-a"
	})
	time.Sleep(2 * time.Second)
	if !b.believesLeader() || a.believesLeader() {
		t.Fatalf("running leader was interrupted although it was not idle")
	}
	b.idle.Store(true) // workflow finished
	waitFor(t, 10*time.Second, "A becomes leader", a.believesLeader)
	w.check(t)
	// no ping-pong right after: B must not ask for leadership back inside MinSwitchInterval
	time.Sleep(2 * time.Second)
	if !a.believesLeader() {
		t.Fatalf("leadership bounced back")
	}
}

// Failback cannot loop: even a lower-priority host that is healthy never
// requests leadership from a MORE preferred leader.
func TestFailbackNeverRequestedTowardsLessPreferredHost(t *testing.T) {
	st := testStore(t)
	a := startHost(t, st, "host-a", 10, nil)
	waitFor(t, 5*time.Second, "A leads", a.believesLeader)
	b := startHost(t, st, "host-b", 20, nil)
	time.Sleep(5 * time.Second)
	l, _ := st.HAGetLease(context.Background())
	if l.HandoverTo != "" {
		t.Fatalf("less preferred standby requested a hand-over: %q", l.HandoverTo)
	}
	_ = b
}

// Discovery: honest about what it can and cannot do.
func TestDiscovery_NoKey_IsHonest(t *testing.T) {
	st := testStore(t)
	m := New(testCfg("host-a", 10), st, Hooks{})
	r := m.Discover(context.Background())
	if r.Enabled || r.OK || r.Found != 0 || r.Message == "" {
		t.Fatalf("discovery without a key must report disabled, got %+v", r)
	}
}

func TestDiscovery_RenderAPI_RegistersUnverified(t *testing.T) {
	st := testStore(t)
	mux := http.NewServeMux()
	mux.HandleFunc("/v1/services", func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer k" {
			w.WriteHeader(401)
			return
		}
		fmt.Fprint(w, `[
		 {"cursor":"c1","service":{"id":"srv-a","name":"mf-a","type":"web_service","repo":"https://github.com/o/r","serviceDetails":{"url":"https://mf-a.onrender.com"}}},
		 {"cursor":"c2","service":{"id":"srv-b","name":"mf-b","type":"web_service","repo":"https://github.com/o/r.git","suspended":"not_suspended","serviceDetails":{"url":"https://mf-b.onrender.com"}}},
		 {"cursor":"c3","service":{"id":"srv-c","name":"other","type":"web_service","repo":"https://github.com/x/y","serviceDetails":{"url":"https://other.onrender.com"}}},
		 {"cursor":"c4","service":{"id":"srv-d","name":"mf-cron","type":"cron_job","repo":"https://github.com/o/r"}}]`)
	})
	srv := httptest.NewServer(mux)
	defer srv.Close()
	cfg := testCfg("srv-a", 10)
	cfg.RenderServiceID, cfg.RenderAPIKey, cfg.RenderAPIURL = "srv-a", "k", srv.URL+"/v1"
	m := New(cfg, st, Hooks{})
	r := m.Discover(context.Background())
	if !r.OK || r.Found != 1 {
		t.Fatalf("discovery = %+v (want exactly srv-b: same repo, web service, not self)", r)
	}
	hs, _ := st.HAListHosts(context.Background())
	var found bool
	for _, h := range hs {
		if h.RenderServiceID == "srv-b" {
			found = true
			if h.Verified || h.HostURL != "https://mf-b.onrender.com" {
				t.Fatalf("discovered row wrong: %+v", h)
			}
		}
		if h.RenderServiceID == "srv-c" || h.RenderServiceID == "srv-d" {
			t.Fatalf("foreign/non-web service registered: %+v", h)
		}
	}
	if !found {
		t.Fatalf("srv-b not registered")
	}
	// wrong key: reported as failure, never as success
	cfg.RenderAPIKey = "bad"
	r = New(cfg, st, Hooks{}).Discover(context.Background())
	if r.OK || !r.Enabled {
		t.Fatalf("rejected key must not look like success: %+v", r)
	}
}

func TestRegisterKeepsOperatorPriority(t *testing.T) {
	st := testStore(t)
	ctx := context.Background()
	h, _ := st.HARegisterHost(ctx, store.HASelf{HostID: "x", DefaultPriority: 30})
	if h.Priority != 30 {
		t.Fatalf("priority %d", h.Priority)
	}
	_ = st.HASetPriority(ctx, "x", 5)
	h, _ = st.HARegisterHost(ctx, store.HASelf{HostID: "x", DefaultPriority: 99})
	if h.Priority != 5 {
		t.Fatalf("re-registration overwrote the operator's priority: %d", h.Priority)
	}
	h2, _ := st.HARegisterHost(ctx, store.HASelf{HostID: "y"})
	if h2.Priority <= 5 {
		t.Fatalf("auto priority should be after existing hosts, got %d", h2.Priority)
	}
}

func TestClassifyAndBreaker(t *testing.T) {
	if Classify(context.Canceled) != ClassFatal || Classify(context.DeadlineExceeded) != ClassTransient {
		t.Fatal("classification of context errors")
	}
	b := &Breaker{Threshold: 3, Cooldown: 200 * time.Millisecond}
	for i := 0; i < 3; i++ {
		b.Failure()
	}
	if b.Allow() {
		t.Fatal("breaker should be open")
	}
	time.Sleep(250 * time.Millisecond)
	if !b.Allow() {
		t.Fatal("half-open trial should be allowed")
	}
	if b.Allow() {
		t.Fatal("only one trial at a time")
	}
	b.Success()
	if !b.Allow() {
		t.Fatal("closed after success")
	}
	bo := Backoff{Base: 10 * time.Millisecond, Max: 80 * time.Millisecond}
	var last time.Duration
	for i := 0; i < 10; i++ {
		last = bo.Next()
		if last > 80*time.Millisecond {
			t.Fatalf("backoff exceeded max: %s", last)
		}
	}
}

func TestReadyzReflectsRole(t *testing.T) {
	st := testStore(t)
	a := startHost(t, st, "host-a", 10, nil)
	waitFor(t, 5*time.Second, "A leads", a.believesLeader)
	rec := httptest.NewRecorder()
	a.mgr.HTTPHandler(nil).ServeHTTP(rec, httptest.NewRequest("GET", "/readyz", nil))
	if rec.Code != 503 { // leader is not ready until the engine says so
		t.Fatalf("leader without engine ready: %d", rec.Code)
	}
	a.mgr.SetEngineReady(true)
	rec = httptest.NewRecorder()
	a.mgr.HTTPHandler(nil).ServeHTTP(rec, httptest.NewRequest("GET", "/readyz", nil))
	if rec.Code != 200 {
		t.Fatalf("ready leader: %d %s", rec.Code, rec.Body.String())
	}
	rec = httptest.NewRecorder()
	a.mgr.HTTPHandler(nil).ServeHTTP(rec, httptest.NewRequest("GET", "/livez", nil))
	if rec.Code != 200 {
		t.Fatalf("livez %d", rec.Code)
	}
}
