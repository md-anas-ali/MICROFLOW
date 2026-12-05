package ha

import (
	"context"
	"errors"
	"math/rand"
	"net"
	"strings"
	"sync"
	"time"

	"github.com/jackc/pgx/v5/pgconn"
)

// ErrClass classifies an error so retry policy is driven by cause, not by
// hope: transient errors are retried with backoff, permanent ones are not
// retried at all, fatal ones stop the loop.
type ErrClass int

const (
	ClassTransient ErrClass = iota // network blip, DB restarting, timeout, too many connections
	ClassPermanent                 // bad credentials, missing privileges, syntax: retrying cannot help
	ClassFatal                     // context cancelled / shutdown
)

func (c ErrClass) String() string {
	return [...]string{"transient", "permanent", "fatal"}[c]
}

// Classify maps an error to its class.
func Classify(err error) ErrClass {
	if err == nil {
		return ClassTransient
	}
	if errors.Is(err, context.Canceled) {
		return ClassFatal
	}
	if errors.Is(err, context.DeadlineExceeded) {
		return ClassTransient
	}
	var pg *pgconn.PgError
	if errors.As(err, &pg) {
		switch {
		case strings.HasPrefix(pg.Code, "08"), // connection exception
			strings.HasPrefix(pg.Code, "57P"),      // admin shutdown / crash recovery
			pg.Code == "53300",                     // too many connections
			pg.Code == "40001", pg.Code == "40P01", // serialization / deadlock
			pg.Code == "55P03", pg.Code == "57014": // lock not available / query cancelled
			return ClassTransient
		case strings.HasPrefix(pg.Code, "28"), // invalid authorization
			strings.HasPrefix(pg.Code, "42"): // syntax / undefined table
			return ClassPermanent
		}
		return ClassTransient
	}
	var ne net.Error
	if errors.As(err, &ne) {
		return ClassTransient
	}
	return ClassTransient
}

// Backoff is exponential backoff with full jitter, bounded.
type Backoff struct {
	Base, Max time.Duration
	n         int
}

// Next returns the next wait and advances.
func (b *Backoff) Next() time.Duration {
	base, max := b.Base, b.Max
	if base <= 0 {
		base = time.Second
	}
	if max < base {
		max = 60 * time.Second
	}
	d := base << uint(b.n)
	if d <= 0 || d > max {
		d = max
	} else {
		b.n++
	}
	// full jitter in [d/2, d]
	return d/2 + time.Duration(rand.Int63n(int64(d/2)+1))
}

// Reset after a success.
func (b *Backoff) Reset() { b.n = 0 }

// Breaker is a small circuit breaker: after Threshold consecutive failures it
// opens for Cooldown, during which Allow() is false (no hammering of a
// database that is down or a peer that is gone). After the cooldown one trial
// call is let through (half-open).
type Breaker struct {
	Threshold int
	Cooldown  time.Duration

	mu       sync.Mutex
	fails    int
	openedAt time.Time
	trial    bool
}

// Allow reports whether a call may proceed.
func (b *Breaker) Allow() bool {
	b.mu.Lock()
	defer b.mu.Unlock()
	if b.fails < b.thr() {
		return true
	}
	if time.Since(b.openedAt) >= b.cool() {
		if !b.trial {
			b.trial = true
			return true
		}
	}
	return false
}

func (b *Breaker) thr() int {
	if b.Threshold <= 0 {
		return 5
	}
	return b.Threshold
}

func (b *Breaker) cool() time.Duration {
	if b.Cooldown <= 0 {
		return 30 * time.Second
	}
	return b.Cooldown
}

// Success closes the breaker.
func (b *Breaker) Success() {
	b.mu.Lock()
	b.fails, b.trial = 0, false
	b.mu.Unlock()
}

// Failure records a failed call.
func (b *Breaker) Failure() {
	b.mu.Lock()
	b.fails++
	b.trial = false
	if b.fails >= b.thr() {
		b.openedAt = time.Now()
	}
	b.mu.Unlock()
}

// Open reports whether the breaker is currently refusing calls.
func (b *Breaker) Open() bool {
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.fails >= b.thr() && time.Since(b.openedAt) < b.cool()
}
