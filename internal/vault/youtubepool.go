package vault

// Global Google account + YouTube channel pool.
//
//   - Gmail/Sheets: one Global account (rows under GlobalGoogleID) is used by
//     every Service that has no connection of its own.
//   - YouTube: a token reaches ONE channel (the one picked in Google's
//     chooser), so each channel is added to a Global pool once. Auto-assign
//     then gives every Service without a YouTube connection one free channel
//     (copying that channel's token into the Service's OWN row, so isolation
//     and the pre-upload channel check work exactly as for a manual connect).
//     Extra channels stay unassigned; extra Services stay empty.

import (
	"context"
	"errors"
	"strings"
)

const (
	// GlobalGoogleID / GooglePoolID are OAuth-state/row "Service IDs" for the
	// Global account and channel pool. Real Service IDs always contain "-".
	GlobalGoogleID = "__global"
	GooglePoolID   = "__pool"

	poolIndexKey = "pool:youtube:index"
	poolAssigned = "assignedService"
)

func poolEntryKey(channelID string) string { return "pool:youtube:" + channelID }

// PoolEntry is the non-secret view of one pooled channel.
type PoolEntry struct {
	ChannelID       string `json:"channelId"`
	Title           string `json:"title"`
	Email           string `json:"email,omitempty"`
	AssignedService string `json:"assignedService,omitempty"`
}

func (g *GoogleServiceAccounts) poolIDs(ctx context.Context) []string {
	idx, err := g.accounts.Resolve(ctx, poolIndexKey)
	if err != nil || idx["ids"] == "" {
		return nil
	}
	return strings.Split(idx["ids"], ",")
}

func (g *GoogleServiceAccounts) putPoolIDs(ctx context.Context, ids []string) error {
	return g.accounts.Put(ctx, poolIndexKey, map[string]string{"ids": strings.Join(ids, ",")})
}

func (g *GoogleServiceAccounts) serviceHasYouTube(ctx context.Context, msvcID string) bool {
	_, exists, _ := g.accounts.Status(ctx, tenantServiceAccountKey(msvcID, "youtube"))
	return exists
}

// PoolAdd stores every channel Google reported for this token (same token
// copied per channel). Re-adding a channel replaces its token, keeping its
// assignment.
func (g *GoogleServiceAccounts) PoolAdd(ctx context.Context, secrets map[string]string, chans []YouTubeChannel) error {
	if len(chans) == 0 {
		return errors.New("no YouTube channel is accessible with this Google login")
	}
	g.poolMu.Lock()
	defer g.poolMu.Unlock()
	ids := g.poolIDs(ctx)
	have := map[string]bool{}
	for _, id := range ids {
		have[id] = true
	}
	for _, ch := range chans {
		entry := map[string]string{}
		for k, v := range secrets {
			entry[k] = v
		}
		entry[YouTubeChannelIDKey] = ch.ID
		entry[YouTubeChannelTitleKey] = ch.Title
		if old, err := g.accounts.Resolve(ctx, poolEntryKey(ch.ID)); err == nil && old[poolAssigned] != "" {
			entry[poolAssigned] = old[poolAssigned]
		}
		if err := g.accounts.Put(ctx, poolEntryKey(ch.ID), entry); err != nil {
			return err
		}
		if !have[ch.ID] {
			ids = append(ids, ch.ID)
			have[ch.ID] = true
		}
	}
	return g.putPoolIDs(ctx, ids)
}

// PoolList returns the pool (no secrets). An assignment whose Service no
// longer has a YouTube connection is reported as free.
func (g *GoogleServiceAccounts) PoolList(ctx context.Context) []PoolEntry {
	g.poolMu.Lock()
	defer g.poolMu.Unlock()
	return g.poolListLocked(ctx)
}

func (g *GoogleServiceAccounts) poolListLocked(ctx context.Context) []PoolEntry {
	out := []PoolEntry{}
	for _, id := range g.poolIDs(ctx) {
		e, err := g.accounts.Resolve(ctx, poolEntryKey(id))
		if err != nil {
			continue
		}
		p := PoolEntry{ChannelID: id, Title: e[YouTubeChannelTitleKey], Email: e["email"], AssignedService: e[poolAssigned]}
		if p.AssignedService != "" && !g.serviceHasYouTube(ctx, p.AssignedService) {
			p.AssignedService = ""
		}
		out = append(out, p)
	}
	return out
}

// PoolRemove deletes a channel from the pool. A Service already assigned that
// channel keeps its own copy until it is disconnected.
func (g *GoogleServiceAccounts) PoolRemove(ctx context.Context, channelID string) error {
	g.poolMu.Lock()
	defer g.poolMu.Unlock()
	var keep []string
	for _, id := range g.poolIDs(ctx) {
		if id != channelID {
			keep = append(keep, id)
		}
	}
	if err := g.putPoolIDs(ctx, keep); err != nil {
		return err
	}
	return g.accounts.Delete(ctx, poolEntryKey(channelID))
}

// PoolAutoAssign gives each listed Service (in the given order) that has no
// YouTube connection one free pooled channel. Returns Service ID -> channel
// title for the new assignments.
func (g *GoogleServiceAccounts) PoolAutoAssign(ctx context.Context, serviceIDs []string) (map[string]string, error) {
	g.poolMu.Lock()
	defer g.poolMu.Unlock()
	done := map[string]string{}
	free := []PoolEntry{}
	for _, p := range g.poolListLocked(ctx) {
		if p.AssignedService == "" {
			free = append(free, p)
		}
	}
	for _, msvc := range serviceIDs {
		if len(free) == 0 {
			break
		}
		if msvc == GlobalGoogleID || msvc == GooglePoolID || g.serviceHasYouTube(ctx, msvc) {
			continue
		}
		p := free[0]
		secrets, err := g.accounts.Resolve(ctx, poolEntryKey(p.ChannelID))
		if err != nil {
			free = free[1:]
			continue
		}
		delete(secrets, poolAssigned)
		if err := g.accounts.Put(ctx, tenantServiceAccountKey(msvc, "youtube"), secrets); err != nil {
			return done, err
		}
		secrets[poolAssigned] = msvc
		if err := g.accounts.Put(ctx, poolEntryKey(p.ChannelID), secrets); err != nil {
			return done, err
		}
		done[msvc] = p.Title
		free = free[1:]
	}
	return done, nil
}
