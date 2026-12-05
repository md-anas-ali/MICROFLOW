package ha

import (
	"context"
	"errors"
	"fmt"
	"log"
	"math/rand"
	"net/http"
	"sort"
	"sync"
	"time"

	"microflow/internal/store"
)

// Backend is the database surface the HA layer needs (implemented by
// *store.Store; tests wrap it to inject database outages).
type Backend interface {
	HARegisterHost(ctx context.Context, me store.HASelf) (store.HAHost, error)
	HAHeartbeat(ctx context.Context, hostID, health, role string, detail map[string]any) error
	HAListHosts(ctx context.Context) ([]store.HAHost, error)
	HAUpsertDiscovered(ctx context.Context, d store.HADiscovered) (string, error)
	HAMarkHostStatus(ctx context.Context, hostID, hostStatus, health, failure string) error
	HAGetLease(ctx context.Context) (store.HALease, error)
	HATryAcquire(ctx context.Context, holderID, hostID string, ttl time.Duration) (store.HALease, bool, error)
	HARenew(ctx context.Context, holderID string, token int64, ttl time.Duration) (store.HALease, bool, error)
	HARelease(ctx context.Context, holderID string, token int64, handoverTo string) (bool, error)
	HAVerifyFence(ctx context.Context, token int64) (bool, error)
	HARequestHandover(ctx context.Context, hostID string) error
	HAClearHandover(ctx context.Context) error
	HAMarkLeader(ctx context.Context, hostID string) error
	HALogEvent(ctx context.Context, hostID, kind, detail string)
	HAPing(ctx context.Context) error
}

var _ Backend = (*store.Store)(nil)

// Roles.
const (
	RoleStarting = "starting"
	RoleStandby  = "standby"
	RoleLeader   = "leader"
	RoleDemoted  = "demoted"
)

// ErrNotLeader: this process does not (or no longer) hold valid leadership.
var ErrNotLeader = errors.New("ha: this host is not the active leader")

// Hooks connect the HA layer to the application.
type Hooks struct {
	// IsIdle reports "no execution is running or queued": the safe moment for a
	// voluntary hand-over (failback). nil = never idle (failback postponed).
	IsIdle func() bool
	Logf   func(format string, args ...any)
}

// Manager is the lightweight per-host HA agent.
type Manager struct {
	cfg   Config
	be    Backend
	hooks Hooks

	mu            sync.Mutex
	checks        []Check
	role          string
	registered    bool
	dbOK          bool
	dbErr         string
	lastSelf      SelfHealth
	lease         store.HALease
	leaseSeen     time.Time
	lead          *Leadership
	engineReady   bool
	discovery     DiscoveryResult
	criticalCount int
	lastHandover  time.Time
	transitions   int
	probeFails    map[string]int
	startedAt     time.Time
	idleFn        func() bool
}

// New creates the agent. Nothing runs until Start / WaitForLeadership.
func New(cfg Config, be Backend, hooks Hooks) *Manager {
	cfg.normalize()
	return &Manager{cfg: cfg, be: be, hooks: hooks, role: RoleStarting, probeFails: map[string]int{}, startedAt: time.Now()}
}

// Config returns the effective (normalised) configuration.
func (m *Manager) Config() Config { return m.cfg }

// AddCheck registers an extra internal health check.
func (m *Manager) AddCheck(c Check) {
	m.mu.Lock()
	m.checks = append(m.checks, c)
	m.mu.Unlock()
}

func (m *Manager) logf(format string, a ...any) {
	if m.hooks.Logf != nil {
		m.hooks.Logf(format, a...)
		return
	}
	log.Printf("ha: "+format, a...)
}

func (m *Manager) setRole(r string) {
	m.mu.Lock()
	m.role = r
	m.mu.Unlock()
}

// Role returns the current role.
func (m *Manager) Role() string {
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.role
}

func (m *Manager) noteDB(ok bool, err error) {
	m.mu.Lock()
	m.dbOK = ok
	if err != nil {
		m.dbErr = short(err)
	} else {
		m.dbErr = ""
	}
	m.mu.Unlock()
}

func (m *Manager) event(ctx context.Context, kind, detail string) {
	ectx, cancel := context.WithTimeout(ctx, 3*time.Second)
	defer cancel()
	m.be.HALogEvent(ectx, m.cfg.HostID, kind, detail)
	m.logf("%s: %s", kind, detail)
}

func (m *Manager) self() store.HASelf {
	return store.HASelf{
		HostID: m.cfg.HostID, HostName: m.cfg.HostName, HostURL: m.cfg.HostURL,
		RenderServiceID: m.cfg.RenderServiceID, DefaultPriority: m.cfg.DefaultPriority,
		Detail: map[string]any{"incarnation": m.cfg.Incarnation, "started_at": m.startedAt.UTC().Format(time.RFC3339)},
	}
}

// register records this host in the database, retrying (with backoff and a
// jittered pause) through a database that is still starting or briefly down.
// A host that cannot register never contends for leadership.
func (m *Manager) register(ctx context.Context) error {
	bo := Backoff{Base: time.Second, Max: 30 * time.Second}
	for {
		rctx, cancel := context.WithTimeout(ctx, 10*time.Second)
		h, err := m.be.HARegisterHost(rctx, m.self())
		cancel()
		if err == nil {
			m.mu.Lock()
			m.registered = true
			m.mu.Unlock()
			m.noteDB(true, nil)
			m.event(ctx, "host_registered", fmt.Sprintf("%s priority=%d url=%q", h.HostID, h.Priority, h.HostURL))
			return nil
		}
		m.noteDB(false, err)
		if Classify(err) == ClassFatal || ctx.Err() != nil {
			return ctx.Err()
		}
		if Classify(err) == ClassPermanent {
			m.logf("registration failed permanently (%v); retrying slowly, no leadership will be attempted", err)
		}
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-time.After(bo.Next()):
		}
	}
}

// Start registers the host and launches the single background loop
// (heartbeat, discovery, peer probing, stale-host sweep). It is the only
// background goroutine a STANDBY host runs besides the election loop.
func (m *Manager) Start(ctx context.Context) error {
	m.setRole(RoleStandby)
	if err := m.register(ctx); err != nil {
		return err
	}
	go m.loop(ctx)
	return nil
}

func (m *Manager) loop(ctx context.Context) {
	hb := time.NewTicker(m.cfg.HeartbeatEvery)
	defer hb.Stop()
	disc := time.NewTimer(5 * time.Second)
	defer disc.Stop()
	probe := time.NewTimer(30*time.Second + time.Duration(rand.Int63n(int64(30*time.Second))))
	defer probe.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-hb.C:
			m.heartbeat(ctx)
		case <-disc.C:
			m.discoverAndSweep(ctx)
			disc.Reset(m.cfg.DiscoveryEvery)
		case <-probe.C:
			m.probePeers(ctx)
			probe.Reset(m.cfg.PeerProbeEvery)
		}
	}
}

func (m *Manager) heartbeat(ctx context.Context) {
	role := m.Role()
	sh := m.selfCheck(ctx, role == RoleLeader)
	m.mu.Lock()
	m.lastSelf = sh
	if sh.Critical {
		m.criticalCount++
	} else {
		m.criticalCount = 0
	}
	m.mu.Unlock()
	if !sh.DBOK {
		m.noteDB(false, errors.New("ping failed"))
		return // cannot record anything; never interpreted as a host failure
	}
	m.noteDB(true, nil)
	hctx, cancel := context.WithTimeout(ctx, 6*time.Second)
	defer cancel()
	storeRole := RoleStandby
	if role == RoleLeader {
		storeRole = RoleLeader
	}
	detail := map[string]any{"incarnation": m.cfg.Incarnation, "rss_mb": sh.RSSMB, "goroutines": sh.Goroutines, "reasons": sh.Reasons}
	err := m.be.HAHeartbeat(hctx, m.cfg.HostID, sh.Status, storeRole, detail)
	if err != nil {
		// Registry row vanished (operator cleanup): register again.
		if _, rerr := m.be.HARegisterHost(hctx, m.self()); rerr != nil {
			m.logf("heartbeat failed: %v", err)
		}
	}
}

func (m *Manager) discoverAndSweep(ctx context.Context) {
	dctx, cancel := context.WithTimeout(ctx, 40*time.Second)
	defer cancel()
	res := m.Discover(dctx)
	m.mu.Lock()
	m.discovery = res
	m.mu.Unlock()
	if res.Enabled && !res.OK {
		m.logf("%s", res.Message)
	}
	m.sweepStale(dctx)
}

// sweepStale downgrades hosts whose heartbeat stopped. Only ever based on the
// DATABASE heartbeat age (not on an HTTP probe): a probe failure alone is a
// network blip, a long-silent heartbeat is evidence.
func (m *Manager) sweepStale(ctx context.Context) {
	hosts, err := m.be.HAListHosts(ctx)
	if err != nil {
		return
	}
	for _, h := range hosts {
		if h.HostID == m.cfg.HostID || !h.Verified || h.HostStatus == "removed" {
			continue
		}
		switch {
		case h.HeartbeatAge > m.cfg.RemovedAfter:
			_ = m.be.HAMarkHostStatus(ctx, h.HostID, "removed", HealthUnhealthy, "no heartbeat for "+h.HeartbeatAge.Round(time.Minute).String())
			m.event(ctx, "host_removed", h.HostID)
		case h.HeartbeatAge > m.cfg.OfflineAfter && h.HostStatus != "offline":
			_ = m.be.HAMarkHostStatus(ctx, h.HostID, "offline", HealthUnhealthy, "no heartbeat for "+h.HeartbeatAge.Round(time.Second).String())
			m.event(ctx, "host_offline", h.HostID)
		case h.HeartbeatAge > m.cfg.HostStaleAfter && h.HealthStatus == HealthHealthy:
			_ = m.be.HAMarkHostStatus(ctx, h.HostID, "", HealthUnhealthy, "heartbeat stale "+h.HeartbeatAge.Round(time.Second).String())
		}
	}
}

// probePeers does a slow, cheap HTTP GET of every other host's /readyz. It
// serves two purposes: it keeps free-tier standbys from being put to sleep,
// and it records WHY a silent host is silent. A failed probe never changes a
// host's health by itself while its database heartbeat is fresh.
func (m *Manager) probePeers(ctx context.Context) {
	hosts, err := m.be.HAListHosts(ctx)
	if err != nil {
		return
	}
	client := &http.Client{Timeout: 10 * time.Second}
	for _, h := range hosts {
		if h.HostID == m.cfg.HostID || h.HostURL == "" || h.HostStatus == "removed" {
			continue
		}
		req, _ := http.NewRequestWithContext(ctx, http.MethodGet, h.HostURL+"/readyz", nil)
		resp, perr := client.Do(req)
		ok := perr == nil
		if resp != nil {
			resp.Body.Close()
			ok = resp.StatusCode < 500 || resp.StatusCode == http.StatusServiceUnavailable
		}
		m.mu.Lock()
		if ok {
			m.probeFails[h.HostID] = 0
		} else {
			m.probeFails[h.HostID]++
		}
		n := m.probeFails[h.HostID]
		m.mu.Unlock()
		if !ok && n >= 3 && (h.HeartbeatAge < 0 || h.HeartbeatAge > m.cfg.HostStaleAfter) {
			_ = m.be.HAMarkHostStatus(ctx, h.HostID, "", HealthUnhealthy, fmt.Sprintf("probe failed %d times and heartbeat is stale", n))
		}
	}
}

// eligible reports whether a registry row may be counted as a usable host.
func (m *Manager) eligible(h store.HAHost) bool {
	if !h.Verified || h.HealthStatus == HealthUnhealthy {
		return false
	}
	switch h.HostStatus {
	case "removed", "offline", "discovered", "suspended", "draining":
		return false
	}
	return h.HeartbeatAge >= 0 && h.HeartbeatAge <= m.cfg.HostStaleAfter
}

// rank is the number of OTHER eligible hosts that sort before this one by
// (priority, host_id): 0 = most preferred. Hosts that are not even listed yet
// rank last. It only orders the contest; the database decides the winner.
func (m *Manager) rank(hosts []store.HAHost) int {
	var mine *store.HAHost
	for i := range hosts {
		if hosts[i].HostID == m.cfg.HostID {
			mine = &hosts[i]
		}
	}
	r := 0
	for _, h := range hosts {
		if h.HostID == m.cfg.HostID || !m.eligible(h) {
			continue
		}
		if mine == nil || h.Priority < mine.Priority || (h.Priority == mine.Priority && h.HostID < mine.HostID) {
			r++
		}
	}
	return r
}

func jitter(d time.Duration) time.Duration {
	if d <= 0 {
		return 0
	}
	return d - d/5 + time.Duration(rand.Int63n(int64(d/5)*2+1))
}

type observation struct {
	renewed   *time.Time
	expiredN  int
	firstFree time.Time
}

// WaitForLeadership is the standby loop: it returns only when THIS host has
// atomically won the lease, or when ctx ends. A host that merely started is
// never active: it must win here first.
func (m *Manager) WaitForLeadership(ctx context.Context) (*Leadership, error) {
	m.setRole(RoleStandby)
	var obs observation
	bo := Backoff{Base: m.cfg.ObserveEvery, Max: 30 * time.Second}
	first := true
	for {
		wait := jitter(m.cfg.ObserveEvery)
		if first {
			wait, first = 0, false
		}
		select {
		case <-ctx.Done():
			return nil, ctx.Err()
		case <-time.After(wait):
		}

		sh := m.selfCheck(ctx, false)
		m.mu.Lock()
		m.lastSelf = sh
		m.mu.Unlock()
		if !sh.DBOK {
			// Database trouble: stay put, claim nothing, accuse nobody.
			m.noteDB(false, errors.New("database unreachable"))
			obs = observation{}
			select {
			case <-ctx.Done():
				return nil, ctx.Err()
			case <-time.After(bo.Next()):
			}
			continue
		}
		m.noteDB(true, nil)
		bo.Reset()

		qctx, cancel := context.WithTimeout(ctx, 8*time.Second)
		lease, err := m.be.HAGetLease(qctx)
		cancel()
		if err != nil {
			m.noteDB(false, err)
			obs = observation{}
			continue
		}
		m.mu.Lock()
		m.lease, m.leaseSeen = lease, time.Now()
		m.mu.Unlock()

		if !lease.Free() {
			obs = observation{}
			m.maybeRequestFailback(ctx, lease, sh)
			continue
		}
		if sh.Status == HealthUnhealthy || sh.Critical {
			continue // not fit to lead; do not contend
		}

		// The lease is free. Decide whether the evidence justifies acting.
		now := time.Now()
		if obs.firstFree.IsZero() {
			obs.firstFree = now
		}
		failover := false
		if lease.HolderID != "" { // expired, not released: a leader went silent
			failover = true
			if obs.renewed != nil && lease.RenewedAt != nil && obs.renewed.Equal(*lease.RenewedAt) {
				obs.expiredN++
			} else {
				obs.expiredN = 1
				obs.firstFree = now
			}
			obs.renewed = lease.RenewedAt
			if obs.expiredN < m.cfg.FailoverConfirmations {
				continue
			}
		}
		if lease.HandoverTo != "" && lease.HandoverTo != m.cfg.HostID && now.Sub(obs.firstFree) < m.cfg.HandoverGrace {
			continue // a named successor gets a head start
		}
		lctx, lcancel := context.WithTimeout(ctx, 8*time.Second)
		hosts, _ := m.be.HAListHosts(lctx)
		lcancel()
		if lease.HandoverTo != m.cfg.HostID { // the named target skips the rank queue
			if now.Sub(obs.firstFree) < time.Duration(m.rank(hosts))*m.cfg.RankDelay {
				continue
			}
		}

		actx, acancel := context.WithTimeout(ctx, 8*time.Second)
		got, ok, aerr := m.be.HATryAcquire(actx, m.cfg.Incarnation, m.cfg.HostID, m.cfg.LeaseTTL)
		acancel()
		if aerr != nil {
			m.noteDB(false, aerr)
			continue
		}
		if !ok {
			obs = observation{} // someone else won atomically; keep waiting
			continue
		}
		return m.becameLeader(ctx, got, failover, lease), nil
	}
}

func (m *Manager) becameLeader(ctx context.Context, got store.HALease, failover bool, prev store.HALease) *Leadership {
	l := newLeadership(m, got)
	m.mu.Lock()
	m.role = RoleLeader
	m.lead = l
	m.transitions++
	m.lease = got
	m.mu.Unlock()
	mctx, cancel := context.WithTimeout(ctx, 5*time.Second)
	_ = m.be.HAMarkLeader(mctx, m.cfg.HostID)
	cancel()
	kind := "leader_elected"
	detail := fmt.Sprintf("host=%s token=%d", m.cfg.HostID, got.FencingToken)
	if failover && prev.HolderHost != "" && prev.HolderHost != m.cfg.HostID {
		kind = "failover"
		detail += " previous=" + prev.HolderHost + " (lease expired, confirmed)"
	}
	m.event(ctx, kind, detail)
	return l
}

// maybeRequestFailback asks the current leader to hand over to THIS host when
// this host is the more preferred one and has been continuously healthy for
// the stability window. It only ever posts a request; the leader decides when
// it is safe (idle). Rate limited, so Primary flapping cannot cause a loop.
func (m *Manager) maybeRequestFailback(ctx context.Context, lease store.HALease, sh SelfHealth) {
	if lease.HolderHost == "" || lease.HolderHost == m.cfg.HostID || lease.HandoverTo != "" {
		return
	}
	if sh.Status != HealthHealthy || time.Since(m.lastHandover) < 10*time.Minute {
		return
	}
	lctx, cancel := context.WithTimeout(ctx, 8*time.Second)
	defer cancel()
	hosts, err := m.be.HAListHosts(lctx)
	if err != nil {
		return
	}
	var me, holder *store.HAHost
	for i := range hosts {
		switch hosts[i].HostID {
		case m.cfg.HostID:
			me = &hosts[i]
		case lease.HolderHost:
			holder = &hosts[i]
		}
	}
	if me == nil || holder == nil || me.Priority >= holder.Priority || me.ConsecutiveFailures > 0 {
		return
	}
	if me.FirstHealthyAt == nil || lease.DBNow.Sub(*me.FirstHealthyAt) < m.cfg.StabilityWindow {
		return
	}
	if lease.AcquiredAt != nil && lease.DBNow.Sub(*lease.AcquiredAt) < m.cfg.MinSwitchInterval {
		return
	}
	if err := m.be.HARequestHandover(lctx, m.cfg.HostID); err == nil {
		m.lastHandover = time.Now()
		m.event(ctx, "failback_requested", fmt.Sprintf("preferred host %s (priority %d) healthy for %s asks %s (priority %d) to hand over when idle",
			me.HostID, me.Priority, lease.DBNow.Sub(*me.FirstHealthyAt).Round(time.Second), holder.HostID, holder.Priority))
	}
}

// bestPeer picks the most preferred eligible, healthy host other than this one.
func (m *Manager) bestPeer(ctx context.Context) string {
	hosts, err := m.be.HAListHosts(ctx)
	if err != nil {
		return ""
	}
	var c []store.HAHost
	for _, h := range hosts {
		if h.HostID != m.cfg.HostID && m.eligible(h) && h.HealthStatus == HealthHealthy {
			c = append(c, h)
		}
	}
	sort.Slice(c, func(i, j int) bool {
		if c[i].Priority != c[j].Priority {
			return c[i].Priority < c[j].Priority
		}
		return c[i].HostID < c[j].HostID
	})
	if len(c) == 0 {
		return ""
	}
	return c[0].HostID
}

// SetIdle installs the "nothing is running" probe used to pick a safe moment
// for a voluntary hand-over. It can be set after New (the engine is built
// only once leadership is won).
func (m *Manager) SetIdle(f func() bool) {
	m.mu.Lock()
	m.idleFn = f
	m.mu.Unlock()
}

func (m *Manager) isIdle() bool {
	m.mu.Lock()
	f := m.idleFn
	m.mu.Unlock()
	if f == nil {
		f = m.hooks.IsIdle
	}
	return f != nil && f()
}

// SetEngineReady is called by the application once the workflow engine and
// HTTP server are fully up; readiness of a leader depends on it.
func (m *Manager) SetEngineReady(v bool) {
	m.mu.Lock()
	m.engineReady = v
	m.mu.Unlock()
}

// Transitions counts leadership gains by this process.
func (m *Manager) Transitions() int {
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.transitions
}
