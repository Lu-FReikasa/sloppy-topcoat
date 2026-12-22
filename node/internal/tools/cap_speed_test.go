package tools

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"topcoat/node/internal/protocol"
)

// speedLine answers like the speed test behind a line of down/up Mbit/s
func speedLine(t *testing.T, down, up float64) *httptest.Server {
	pace := func(start time.Time, n int, mbit float64) {
		time.Sleep(time.Duration(float64(n)*8/mbit*1e3) - time.Since(start))
	}
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		buf := make([]byte, 16<<10)
		start, done := time.Now(), 0
		if r.URL.Path == "/__up" {
			for {
				k, err := io.ReadFull(r.Body, buf)
				done += k
				pace(start, done, up)
				if err != nil {
					return
				}
			}
		}
		var n int
		_, _ = fmt.Sscanf(r.URL.RawQuery, "bytes=%d", &n)
		for done < n {
			k, err := w.Write(buf[:min(len(buf), n-done)])
			if err != nil {
				return
			}
			done += k
			pace(start, done, down)
		}
	}))
	t.Cleanup(srv.Close)
	return srv
}

// The real plan at a tenth of its size and time: the lines keep their speed.
func TestNetSpeedMeasuresBothDirectionsOfASlowLine(t *testing.T) {
	plan := speedDefault
	plan.downloads = []int{1 << 20, 5 << 20}
	plan.uploadProbe, plan.uploadMax = plan.uploadProbe/10, plan.uploadMax/10
	plan.downloadFor, plan.uploadFor, plan.total = plan.downloadFor/10, plan.uploadFor/10, plan.total/10
	for _, l := range [][2]float64{{2, 1}, {16, 2.4}, {25, 5}, {50, 10}} {
		t.Run(fmt.Sprintf("%v down %v up", l[0], l[1]), func(t *testing.T) {
			srv := speedLine(t, l[0], l[1])
			res, err := netSpeedPlan(Options{SpeedBase: srv.URL, SpeedClient: srv.Client()}, plan).run(context.Background(), json.RawMessage(`{}`))
			if err != nil {
				t.Fatal(err)
			}
			out := res.(map[string]any)
			if out["download_error"] != nil || out["upload_error"] != nil {
				t.Fatalf("an error on a slow line: %v", out)
			}
			for key, want := range map[string]float64{"download_mbit_s": l[0], "upload_mbit_s": l[1]} {
				if got, _ := out[key].(float64); got < want/2 || got > want*1.5 {
					t.Errorf("%s is %v, the line has %v", key, out[key], want)
				}
			}
		})
	}
}

// A node ends a capability call after its tool time limit: the default plan must be through before.
func TestNetSpeedEndsWithinTheDefaultToolTimeLimit(t *testing.T) {
	limit := protocol.DefaultToolTimeoutSeconds * time.Second
	if p := speedDefault; p.total >= limit || p.downloadFor+p.uploadFor*3/2 >= p.total-time.Second {
		t.Fatalf("the plan %+v does not fit into %v", p, limit)
	}
}

func TestSpeedLatencyKeepsTheOrderOfThePings(t *testing.T) {
	pings := []float64{10, 30, 10, 30, 10}
	if median, jitter := speedLatency(pings); median != 10 || jitter != 20 {
		t.Fatalf("median %v, jitter %v", median, jitter)
	}
}

func TestNetSpeedLeavesTheConnectionSetUpOutOfTheLatency(t *testing.T) {
	var pings int
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.RawQuery == "bytes=0" {
			if pings++; pings == 1 {
				time.Sleep(600 * time.Millisecond) // the first one waits for the connection
			}
		}
	}))
	defer srv.Close()
	res, err := netSpeed(Options{SpeedBase: srv.URL, SpeedClient: srv.Client()}).run(context.Background(), json.RawMessage(`{}`))
	if err != nil {
		t.Fatal(err)
	}
	if out := res.(map[string]any); pings != 7 || out["jitter_ms"].(float64) > 100 {
		t.Fatalf("%d pings: %v", pings, out)
	}
}
