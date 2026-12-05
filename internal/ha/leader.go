package ha

import (
	"context"
	"fmt"
	"sync"
	"time"

	"microflow/internal/store"
)

// Leadership is a held lease. Its watchdog is the self-fencing mechanism: if
// the lease cannot be renewed within (TTL - SafetyMargin) of the last
// successful renewal, this process declares itself NOT the leader and the
// application must stop executing - long before any other host is allowed to
// take the lease (it needs the lease to be expired on the database clock AND
// several consecutive confirmations).
type Leadership struct {
	m      *Manager
	Token  int64
	Holder string

	mu            sync.Mutex
	lastRenew     time.Time // local monotonic time at which the last successful renewal STARTED
	lost          chan struct{}
	lostOnce      sync.Once
	reason        string
	watchdog      *time.Timer
	released      bool
	handoverSince time.Time
}

func newLeadership(m *Manager, l store.HALease) *Leadership {
	return &Leadership{m: m, Token: l.FencingToken, Holder: m.cfg.Incarnation, lastRenew: time.Now(), lost: make(chan struct{})}
}

// Lost is closed when leadership is lost for any reason.
func (l *Leadership) Lost() <-chan struct{} { return l.lost }

// Reason says why leadership ended ("" while held).
func (l *Leadership) Reason() string {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.reason
}

func (l *Leadership) lose(reason string) {
	l.lostOnce.Do(func() {
		l.mu.Lock()
		l.reason = reason
		if l.watchdog != nil {
			l.watchdog.Stop()
		}
		l.mu.Unlock()
		l.m.setRole(RoleDemoted)
		l.m.SetEngineReady(false)
		l.m.logf("LEADERSHIP ENDED (token %d): %s", l.Token, reason)
		close(l.lost)
	})
}

// Valid is the cheap LOCAL check (no database round trip): not lost and the
// last renewal is recent enough that the lease cannot have been taken over.
func (l *Leadership) Valid() bool {
	select {
	case <-l.lost:
		return false
	default:
	}
	l.mu.Lock()
	defer l.mu.Unlock()
	return time.Since(l.lastRenew) < l.m.cfg.LeaseTTL-l.m.cfg.SafetyMargin
}

// Verify is the full fencing check used before externally visible actions
// (starting a run, dispatching a GitHub job): the local check AND the database
// confirms this exact token is still the current epoch with a live lease. It
// fails closed on any error.
func (l *Leadership) Verify(ctx context.Context) error {
	if !l.Valid() {
		return fmt.Errorf("%w (local lease window elapsed or leadership lost)", ErrNotLeader)
	}
	vctx, cancel := context.WithTimeout(ctx, 6*time.Second)
	defer cancel()
	ok, err := l.m.be.HAVerifyFence(vctx, l.Token)
	if err != nil {
		return fmt.Errorf("%w: fencing check could not be completed: %v", ErrNotLeader, err)
	}
	if !ok {
		return fmt.Errorf("%w: fencing token %d is no longer current", ErrNotLeader, l.Token)
	}
	return nil
}

// Run keeps the lease alive until ctx ends or leadership is lost. It returns
// immediately; everything runs in one goroutine plus the watchdog timer.
func (l *Leadership) Run(ctx context.Context) {
	cfg := l.m.cfg
	l.mu.Lock()
	l.watchdog = time.AfterFunc(cfg.LeaseTTL-cfg.SafetyMargin, func() {
		l.lose(fmt.Sprintf("self-fencing: lease not renewed within %s (database unreachable or too slow); stopping so that no second host can overlap", cfg.LeaseTTL-cfg.SafetyMargin))
	})
	l.mu.Unlock()
	go func() {
		t := time.NewTicker(cfg.RenewEvery)
		defer t.Stop()
		for {
			select {
			case <-ctx.Done():
				return
			case <-l.lost:
				return
			case <-t.C:
			}
			l.renewOnce(ctx)
		}
	}()
}

func (l *Leadership) renewOnce(ctx context.Context) {
	cfg := l.m.cfg
	start := time.Now()
	rctx, cancel := context.WithTimeout(ctx, cfg.RenewTimeout)
	lease, ok, err := l.m.be.HARenew(rctx, l.Holder, l.Token, cfg.LeaseTTL)
	cancel()
	if err != nil {
		l.m.noteDB(false, err)
		l.m.logf("lease renewal failed (%s): %v - watchdog will stop this host if it persists", Classify(err), err)
		return
	}
	l.m.noteDB(true, nil)
	if !ok {
		l.lose(fmt.Sprintf("lease is held by %q (token %d, mine was %d)", lease.HolderHost, lease.FencingToken, l.Token))
		return
	}
	l.mu.Lock()
	l.lastRenew = start
	if l.watchdog != nil {
		l.watchdog.Reset(cfg.LeaseTTL - cfg.SafetyMargin - time.Since(start))
	}
	l.mu.Unlock()
	l.handlePolicies(ctx, lease)
}

// handlePolicies applies the two voluntary hand-over rules. Both are gated on
// the application being idle and on a healthy successor existing; neither is
// ever forced.
func (l *Leadership) handlePolicies(ctx context.Context, lease store.HALease) {
	m := l.m
	idle := m.isIdle()

	// 1) Failback: a more preferred host asked for leadership.
	if lease.HandoverTo != "" && lease.HandoverTo != m.cfg.HostID {
		l.mu.Lock()
		if l.handoverSince.IsZero() {
			l.handoverSince = time.Now()
		}
		waited := time.Since(l.handoverSince)
		l.mu.Unlock()
		if idle {
			l.handOver(ctx, lease.HandoverTo, "failback to preferred host at an idle moment")
			return
		}
		if waited > m.cfg.HandoverMaxDefer {
			cctx, cancel := context.WithTimeout(ctx, 5*time.Second)
			_ = m.be.HAClearHandover(cctx)
			cancel()
			l.mu.Lock()
			l.handoverSince = time.Time{}
			l.mu.Unlock()
			m.logf("failback postponed: never idle for %s; request withdrawn, staying leader (running work is not interrupted)", waited.Round(time.Minute))
		}
	} else {
		l.mu.Lock()
		l.handoverSince = time.Time{}
		l.mu.Unlock()
	}

	// 2) Sustained critical internal problem and a healthy peer is available.
	m.mu.Lock()
	crit := m.criticalCount
	m.mu.Unlock()
	if crit >= m.cfg.CriticalChecks {
		cctx, cancel := context.WithTimeout(ctx, 6*time.Second)
		peer := m.bestPeer(cctx)
		cancel()
		if peer != "" {
			l.handOver(ctx, peer, fmt.Sprintf("critical internal health for %d consecutive checks", crit))
		}
	}
}

func (l *Leadership) handOver(ctx context.Context, to, why string) {
	rctx, cancel := context.WithTimeout(ctx, 8*time.Second)
	defer cancel()
	ok, err := l.m.be.HARelease(rctx, l.Holder, l.Token, to)
	if err != nil || !ok {
		l.m.logf("hand-over to %s not done (ok=%v err=%v)", to, ok, err)
		return
	}
	l.mu.Lock()
	l.released = true
	l.mu.Unlock()
	l.m.event(ctx, "handover", fmt.Sprintf("%s -> %s: %s", l.m.cfg.HostID, to, why))
	l.lose("handed over to " + to + ": " + why)
}

// Release gives the lease up immediately so another host can take over
// without waiting for expiry. Call it AFTER the engine has stopped. Safe to
// call more than once.
func (l *Leadership) Release(ctx context.Context) {
	l.mu.Lock()
	if l.released {
		l.mu.Unlock()
		return
	}
	l.released = true
	l.mu.Unlock()
	rctx, cancel := context.WithTimeout(ctx, 6*time.Second)
	defer cancel()
	if ok, err := l.m.be.HARelease(rctx, l.Holder, l.Token, ""); err != nil {
		l.m.logf("lease release failed (%v); it will expire on its own", err)
	} else if ok {
		l.m.event(ctx, "lease_released", fmt.Sprintf("token %d", l.Token))
	}
	l.lose("released")
}
