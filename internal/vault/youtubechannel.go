package vault

// Per-Service YouTube channel selection.
//
// A YouTube OAuth token is bound to ONE channel: the one the person picked on
// Google's account/channel chooser while connecting (the YouTube Data API has
// no way to upload to a different channel with the same token). So "one Gmail
// -> many channels" is done by connecting each MicroFlow Service separately
// and picking a different channel in Google's chooser; MicroFlow then stores
// that Service's channel ID next to its own (already Service-isolated) token
// row and refuses to upload if the token no longer reaches that channel.
//
// The selection lives in the SAME encrypted row as the Service's YouTube
// token (svc:<msvc>:youtube), so it survives restarts/reconnects/DB
// export-import, and can never be read by another Service.

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"strings"
	"sync"
	"time"
)

const (
	// YouTubeChannelIDKey / YouTubeChannelTitleKey are the secret-map keys
	// holding a Service's selected channel.
	YouTubeChannelIDKey    = "channelId"
	YouTubeChannelTitleKey = "channelTitle"
)

// youtubeChannelsEndpoint is a var only so tests can point it at httptest.
var youtubeChannelsEndpoint = "https://www.googleapis.com/youtube/v3/channels"

// YouTubeChannel is one channel reachable with a connected token.
type YouTubeChannel struct {
	ID    string `json:"id"`
	Title string `json:"title"`
}

// YouTubeAPIError carries Google's HTTP status so callers can tell a
// permanent auth/permission failure from a transient one.
type YouTubeAPIError struct {
	Status int
	Body   string
}

func (e *YouTubeAPIError) Error() string {
	return fmt.Sprintf("youtube channels.list: status %d: %s", e.Status, e.Body)
}

var youtubeHTTP = &http.Client{Timeout: 20 * time.Second}

// ListYouTubeChannels returns the channels YouTube reports for this access
// token (channels.list?mine=true, 1 quota unit per page). It is exactly what
// Google allows: normally the single channel the token was authorised for.
func ListYouTubeChannels(ctx context.Context, accessToken string) ([]YouTubeChannel, error) {
	var out []YouTubeChannel
	pageToken := ""
	for page := 0; page < 5; page++ {
		q := url.Values{"part": {"id,snippet"}, "mine": {"true"}, "maxResults": {"50"}}
		if pageToken != "" {
			q.Set("pageToken", pageToken)
		}
		req, err := http.NewRequestWithContext(ctx, "GET", youtubeChannelsEndpoint+"?"+q.Encode(), nil)
		if err != nil {
			return nil, err
		}
		req.Header.Set("Authorization", "Bearer "+accessToken)
		resp, err := youtubeHTTP.Do(req)
		if err != nil {
			return nil, fmt.Errorf("youtube channels.list: %w", err)
		}
		body, _ := io.ReadAll(io.LimitReader(resp.Body, 1<<20))
		resp.Body.Close()
		if resp.StatusCode >= 300 {
			msg := string(body)
			if len(msg) > 300 {
				msg = msg[:300]
			}
			return nil, &YouTubeAPIError{Status: resp.StatusCode, Body: msg}
		}
		var parsed struct {
			NextPageToken string `json:"nextPageToken"`
			Items         []struct {
				ID      string `json:"id"`
				Snippet struct {
					Title string `json:"title"`
				} `json:"snippet"`
			} `json:"items"`
		}
		if err := json.Unmarshal(body, &parsed); err != nil {
			return nil, fmt.Errorf("youtube channels.list: bad response: %w", err)
		}
		for _, it := range parsed.Items {
			if it.ID != "" {
				out = append(out, YouTubeChannel{ID: it.ID, Title: it.Snippet.Title})
			}
		}
		if parsed.NextPageToken == "" {
			break
		}
		pageToken = parsed.NextPageToken
	}
	return out, nil
}

// VerifyYouTubeChannel checks, before an upload, that the token in creds still
// reaches the Service's selected channel. No stored selection -> nil
// (pre-existing behaviour for connections made before this feature).
func VerifyYouTubeChannel(ctx context.Context, creds map[string]string) error {
	want := strings.TrimSpace(creds[YouTubeChannelIDKey])
	if want == "" {
		return nil
	}
	chans, err := ListYouTubeChannels(ctx, creds["accessToken"])
	if err != nil {
		return err
	}
	for _, c := range chans {
		if c.ID == want {
			return nil
		}
	}
	name := creds[YouTubeChannelTitleKey]
	if name == "" {
		name = want
	}
	return fmt.Errorf("%w: selected YouTube channel %q (%s) is not accessible with this Service's YouTube connection -- reconnect YouTube and pick that channel", ErrYouTubeChannelMismatch, name, want)
}

// ErrYouTubeChannelMismatch marks a permanent "wrong/inaccessible channel".
var ErrYouTubeChannelMismatch = errors.New("youtube channel mismatch")

// ErrYouTubeNotConnected: this Service has no YouTube connection of its own.
var ErrYouTubeNotConnected = errors.New("YouTube is not connected for this Service")

// SelectedYouTubeChannel returns the stored selection of one Service (no
// network, no token refresh). Empty id = nothing selected.
func (g *GoogleServiceAccounts) SelectedYouTubeChannel(ctx context.Context, msvcID string) (id, title string) {
	secrets, err := g.accounts.Resolve(ctx, tenantServiceAccountKey(msvcID, "youtube"))
	if err != nil {
		return "", ""
	}
	return secrets[YouTubeChannelIDKey], secrets[YouTubeChannelTitleKey]
}

// YouTubeChannels lists the live channels for THIS Service's own YouTube
// connection (never another Service's, never the legacy fallback).
func (g *GoogleServiceAccounts) YouTubeChannels(ctx context.Context, msvcID string) ([]YouTubeChannel, error) {
	key := tenantServiceAccountKey(msvcID, "youtube")
	if _, exists, err := g.accounts.Status(ctx, key); err != nil {
		return nil, err
	} else if !exists {
		return nil, ErrYouTubeNotConnected
	}
	secrets, err := g.resolverFor(msvcID, "youtube").Resolve(ctx)
	if err != nil {
		return nil, err
	}
	return ListYouTubeChannels(ctx, secrets["accessToken"])
}

// SelectYouTubeChannel stores ch as this Service's channel, merging into its
// existing row under the same lock the token refresher uses so a concurrent
// refresh can't overwrite it (or be overwritten).
func (g *GoogleServiceAccounts) SelectYouTubeChannel(ctx context.Context, msvcID string, ch YouTubeChannel) error {
	if strings.TrimSpace(ch.ID) == "" {
		return errors.New("vault: empty youtube channel id")
	}
	r := g.resolverFor(msvcID, "youtube")
	muAny, _ := r.eng.refreshMu.LoadOrStore("account/"+r.account, &sync.Mutex{})
	mu := muAny.(*sync.Mutex)
	mu.Lock()
	defer mu.Unlock()
	secrets, err := g.accounts.Resolve(ctx, r.account)
	if err != nil {
		return ErrYouTubeNotConnected
	}
	secrets[YouTubeChannelIDKey] = ch.ID
	secrets[YouTubeChannelTitleKey] = ch.Title
	return g.accounts.Put(ctx, r.account, secrets)
}
