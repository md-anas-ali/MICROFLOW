package scheduler

import (
	"context"
	"errors"
	"sync/atomic"
	"testing"
	"time"
)

// While the Guard refuses (HA: not the verified leader) the job is HELD, not
// run and not dropped; as soon as the guard passes it runs.
func TestGuardHoldsJobUntilLeaderVerified(t *testing.T) {
	s := New(func(ctx context.Context, wf, node string) {})
	var allow atomic.Bool
	s.SetHooks(Hooks{Guard: func(ctx context.Context) error {
		if allow.Load() {
			return nil
		}
		return errors.New("not leader")
	}})
	var ran atomic.Int32
	done := make(chan struct{})
	go func() {
		_ = s.RunSync(context.Background(), "wf1", "manual", func(context.Context) { ran.Add(1) })
		close(done)
	}()
	time.Sleep(1200 * time.Millisecond)
	if ran.Load() != 0 {
		t.Fatalf("job ran although the guard refused")
	}
	allow.Store(true)
	select {
	case <-done:
	case <-time.After(6 * time.Second):
		t.Fatalf("job never ran after the guard allowed it")
	}
	if ran.Load() != 1 {
		t.Fatalf("ran=%d", ran.Load())
	}
}
