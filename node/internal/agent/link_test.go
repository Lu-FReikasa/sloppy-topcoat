package agent

import (
	"context"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/coder/websocket"
)

// A hub that stops answering (the connection died while the machine slept and a firewall drops
// what the node writes) must not keep the node waiting: the missing pong closes the session.
func TestCheckLinkDropsASessionWithoutPong(t *testing.T) {
	for _, tc := range []struct {
		name     string
		answers  bool
		wantDrop bool
	}{{"answering hub", true, false}, {"silent hub", false, true}} {
		t.Run(tc.name, func(t *testing.T) {
			release := make(chan struct{})
			srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				c, err := websocket.Accept(w, r, nil)
				if err != nil {
					return
				}
				defer c.CloseNow()
				if tc.answers {
					go func() { _, _, _ = c.Read(context.Background()) }() // a reader answers pings
				}
				<-release
			}))
			defer srv.Close()
			defer close(release)
			ctx := context.Background()
			// resp.Body is the hijacked connection owned by conn (as in session.go).
			conn, _, err := websocket.Dial(ctx, "ws"+strings.TrimPrefix(srv.URL, "http"), nil) //nolint:bodyclose // see above
			if err != nil {
				t.Fatal(err)
			}
			defer conn.CloseNow()
			readErr := make(chan error, 1)
			go func() { _, _, err := conn.Read(ctx); readErr <- err }() // the session's read loop
			a := &Agent{log: slog.New(slog.NewTextHandler(io.Discard, nil)), opts: Options{PongTimeout: 200 * time.Millisecond}}
			a.checkLink(ctx, &session{conn: conn, done: make(chan struct{})})
			select {
			case <-readErr:
				if !tc.wantDrop {
					t.Fatal("an answering hub lost its session")
				}
			case <-time.After(time.Second):
				if tc.wantDrop {
					t.Fatal("the session without a pong stayed open")
				}
			}
		})
	}
}
