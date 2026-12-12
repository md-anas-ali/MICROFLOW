package vault

import (
	"context"
	"testing"
)

func newPoolTestAccounts(t *testing.T) *GoogleServiceAccounts {
	t.Helper()
	v, err := New(&dummyStore{}, "MDEyMzQ1Njc4OTAxMjM0NTY3ODkwMTIzNDU2Nzg5MDE=")
	if err != nil {
		t.Fatal(err)
	}
	return NewGoogleServiceAccounts(v.NewAccountVault(&memAccounts{}))
}

func TestPoolAutoAssignOnePerServiceNoDuplicates(t *testing.T) {
	g := newPoolTestAccounts(t)
	ctx := context.Background()
	tok := map[string]string{"accessToken": "a", "refreshToken": "r", "email": "me@x"}
	// 3 channels, 4 services: 3 assigned, 1 stays empty.
	for _, id := range []string{"UC1", "UC2", "UC3"} {
		if err := g.PoolAdd(ctx, tok, []YouTubeChannel{{ID: id, Title: "T" + id}}); err != nil {
			t.Fatal(err)
		}
	}
	done, err := g.PoolAutoAssign(ctx, []string{"s1-aa", "s2-bb", "s3-cc", "s4-dd"})
	if err != nil || len(done) != 3 {
		t.Fatalf("want 3 assigned, got %v err=%v", done, err)
	}
	if _, ok := done["s4-dd"]; ok {
		t.Fatal("4th service must stay empty")
	}
	seen := map[string]bool{}
	for svc := range done {
		id, _ := g.SelectedYouTubeChannel(ctx, svc)
		if id == "" || seen[id] {
			t.Fatalf("service %s channel %q empty or duplicated", svc, id)
		}
		seen[id] = true
	}
	// Re-running assigns nothing new; a Service keeps its channel.
	if again, _ := g.PoolAutoAssign(ctx, []string{"s1-aa", "s2-bb", "s3-cc", "s4-dd"}); len(again) != 0 {
		t.Fatalf("second run must assign nothing, got %v", again)
	}
	// Fewer services than channels: extras stay free.
	g2 := newPoolTestAccounts(t)
	_ = g2.PoolAdd(ctx, tok, []YouTubeChannel{{ID: "A", Title: "a"}, {ID: "B", Title: "b"}})
	d2, _ := g2.PoolAutoAssign(ctx, []string{"only-1"})
	free := 0
	for _, p := range g2.PoolList(ctx) {
		if p.AssignedService == "" {
			free++
		}
	}
	if len(d2) != 1 || free != 1 {
		t.Fatalf("want 1 assigned/1 free, got %v free=%d", d2, free)
	}
	// Disconnecting a Service frees its channel again.
	_ = g2.Disconnect(ctx, "only-1", "youtube")
	for _, p := range g2.PoolList(ctx) {
		if p.AssignedService != "" {
			t.Fatalf("channel should be free after disconnect: %+v", p)
		}
	}
}

func TestGlobalGmailFallbackNotYouTube(t *testing.T) {
	g := newPoolTestAccounts(t)
	ctx := context.Background()
	far := "4102444800" // year 2100: no refresh attempt
	sec := map[string]string{"accessToken": "G", "refreshToken": "r", "expiresAt": far}
	if err := g.Put(ctx, GlobalGoogleID, "gmail", sec); err != nil {
		t.Fatal(err)
	}
	if err := g.Put(ctx, GlobalGoogleID, "youtube", sec); err != nil {
		t.Fatal(err)
	}
	if got, err := g.Resolve(ctx, "svc-1", "gmail"); err != nil || got["accessToken"] != "G" {
		t.Fatalf("gmail should fall back to global: %v %v", got, err)
	}
	if _, err := g.Resolve(ctx, "svc-1", "youtube"); err == nil {
		t.Fatal("youtube must never fall back to a global account")
	}
	own := map[string]string{"accessToken": "OWN", "refreshToken": "r", "expiresAt": far}
	_ = g.Put(ctx, "svc-2", "gmail", own)
	if got, _ := g.Resolve(ctx, "svc-2", "gmail"); got["accessToken"] != "OWN" {
		t.Fatal("a Service's own connection must win over global")
	}
}
