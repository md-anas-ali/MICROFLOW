package api

// Per-Service YouTube channel selection endpoints (see
// vault/youtubechannel.go for the model and its YouTube API limits).

import (
	"encoding/json"
	"errors"
	"log"
	"net/http"

	"microflow/internal/vault"
)

type youtubeChannelsView struct {
	Channels      []vault.YouTubeChannel `json:"channels"`
	SelectedID    string                 `json:"selectedId,omitempty"`
	SelectedTitle string                 `json:"selectedTitle,omitempty"`
}

func (s *Server) youtubeChannelsFor(r *http.Request, msvc string) (youtubeChannelsView, int, error) {
	chans, err := s.googleAccounts.YouTubeChannels(r.Context(), msvc)
	if err != nil {
		if errors.Is(err, vault.ErrYouTubeNotConnected) {
			return youtubeChannelsView{}, http.StatusBadRequest, err
		}
		if errors.Is(err, vault.ErrGoogleReauthRequired) {
			return youtubeChannelsView{}, http.StatusBadRequest, errors.New("Google connection expired. Please reconnect.")
		}
		log.Printf("youtube channels list failed for service=%q: %v", msvc, err)
		return youtubeChannelsView{}, http.StatusBadGateway, errors.New("could not list YouTube channels from Google")
	}
	view := youtubeChannelsView{Channels: chans}
	if view.Channels == nil {
		view.Channels = []vault.YouTubeChannel{}
	}
	view.SelectedID, view.SelectedTitle = s.googleAccounts.SelectedYouTubeChannel(r.Context(), msvc)
	// Nothing selected yet and Google reports exactly one channel: that is the
	// only channel this Service's token can upload to, so select it.
	if view.SelectedID == "" && len(chans) == 1 {
		if err := s.googleAccounts.SelectYouTubeChannel(r.Context(), msvc, chans[0]); err == nil {
			view.SelectedID, view.SelectedTitle = chans[0].ID, chans[0].Title
		}
	}
	return view, http.StatusOK, nil
}

// GET /api/services/{msvc}/google/youtube/channels
func (s *Server) handleYouTubeChannels(w http.ResponseWriter, r *http.Request) {
	if s.googleAccounts == nil {
		writeErr(w, http.StatusInternalServerError, errGoogleOAuthNotConfigured)
		return
	}
	msvc := r.PathValue("msvc")
	if !s.requireService(w, r, msvc) {
		return
	}
	view, status, err := s.youtubeChannelsFor(r, msvc)
	if err != nil {
		writeErr(w, status, err)
		return
	}
	writeJSON(w, http.StatusOK, view)
}

// POST /api/services/{msvc}/google/youtube/channel  {"channelId":"UC..."}
// Only a channel Google currently lists for THIS Service's token can be saved.
func (s *Server) handleYouTubeChannelSelect(w http.ResponseWriter, r *http.Request) {
	if s.googleAccounts == nil {
		writeErr(w, http.StatusInternalServerError, errGoogleOAuthNotConfigured)
		return
	}
	msvc := r.PathValue("msvc")
	if !s.requireService(w, r, msvc) {
		return
	}
	var body struct {
		ChannelID string `json:"channelId"`
	}
	if err := json.NewDecoder(http.MaxBytesReader(w, r.Body, 4096)).Decode(&body); err != nil || body.ChannelID == "" {
		writeErr(w, http.StatusBadRequest, errors.New("channelId is required"))
		return
	}
	chans, err := s.googleAccounts.YouTubeChannels(r.Context(), msvc)
	if err != nil {
		writeErr(w, http.StatusBadRequest, errors.New("could not verify channels with Google: "+err.Error()))
		return
	}
	for _, c := range chans {
		if c.ID == body.ChannelID {
			if err := s.googleAccounts.SelectYouTubeChannel(r.Context(), msvc, c); err != nil {
				writeErr(w, http.StatusInternalServerError, errors.New("failed to save the channel selection"))
				return
			}
			writeJSON(w, http.StatusOK, youtubeChannelsView{Channels: chans, SelectedID: c.ID, SelectedTitle: c.Title})
			return
		}
	}
	writeErr(w, http.StatusBadRequest, errors.New("that channel is not accessible with this Service's YouTube connection -- reconnect YouTube and choose that channel in Google's chooser"))
}
