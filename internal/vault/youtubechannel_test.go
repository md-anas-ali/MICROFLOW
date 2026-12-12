package vault

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestVerifyYouTubeChannel(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer tok" || r.URL.Query().Get("mine") != "true" {
			w.WriteHeader(http.StatusUnauthorized)
			return
		}
		w.Write([]byte(`{"items":[{"id":"UC_A","snippet":{"title":"A"}}]}`))
	}))
	defer srv.Close()
	old := youtubeChannelsEndpoint
	youtubeChannelsEndpoint = srv.URL
	defer func() { youtubeChannelsEndpoint = old }()
	ctx := context.Background()

	if err := VerifyYouTubeChannel(ctx, map[string]string{"accessToken": "tok"}); err != nil {
		t.Fatalf("no selection must pass (legacy): %v", err)
	}
	if err := VerifyYouTubeChannel(ctx, map[string]string{"accessToken": "tok", "channelId": "UC_A"}); err != nil {
		t.Fatalf("matching channel must pass: %v", err)
	}
	err := VerifyYouTubeChannel(ctx, map[string]string{"accessToken": "tok", "channelId": "UC_B"})
	if !errors.Is(err, ErrYouTubeChannelMismatch) {
		t.Fatalf("other channel must be refused, got %v", err)
	}
	var apiErr *YouTubeAPIError
	err = VerifyYouTubeChannel(ctx, map[string]string{"accessToken": "bad", "channelId": "UC_A"})
	if !errors.As(err, &apiErr) || apiErr.Status != 401 {
		t.Fatalf("bad token must surface a 401 API error, got %v", err)
	}
}
