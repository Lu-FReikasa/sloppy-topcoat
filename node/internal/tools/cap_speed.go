package tools

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/json"
	"fmt"
	"io"
	"math"
	"net/http"
	"slices"
	"time"
)

// net.speed (2026-12-19, issue 2.75, Lu's go-ahead; decision D148): the internet speed of this host's
// line, measured against a fixed public speed test (Cloudflare's speed.cloudflare.com: plain HTTP
// endpoints, no program to install, no license to accept). The caller chooses no host and sends no
// data of the person: download and upload carry random bytes. It exists only where the node's
// environment switches it on (TOPCOAT_SPEEDTEST=cloudflare); one run moves about 60 MB and takes
// at most about 20 seconds.

const speedCloudflare = "https://speed.cloudflare.com"

// speedPlan is what one run transfers and how long each part may take. A slow line must not lose a
// measurement to the clock: a download that is not through in its time is measured over what came, and
// the large upload is only as large as the first small one says the line can carry.
type speedPlan struct {
	pings       int           // answers counted; one more is sent first and dropped (it sets the connection up)
	downloads   []int         // in order; a fast line gets the larger one too
	downloadFor time.Duration // for all downloads together
	uploadProbe int
	uploadMax   int
	uploadFor   time.Duration
	total       time.Duration
}

// speedDefault ends before the 20 s a node gives one call by default (DefaultToolTimeoutSeconds): pings,
// 8 s of downloads, the small upload (at most 2.5 s when a large one follows) and 5 s for the large one.
var speedDefault = speedPlan{
	pings:       6,
	downloads:   []int{10 << 20, 50 << 20},
	downloadFor: 8 * time.Second,
	uploadProbe: 512 << 10,
	uploadMax:   10 << 20,
	uploadFor:   5 * time.Second,
	total:       19 * time.Second,
}

func (o Options) speedBase() string {
	if o.SpeedBase != "" {
		return o.SpeedBase
	}
	return speedCloudflare
}

func (o Options) speedClient() *http.Client {
	if o.SpeedClient != nil {
		return o.SpeedClient
	}
	// HTTP/2 as browsers use it: Cloudflare answers the plain Go HTTP/1.1 client with 429 (#sheets-ug)
	tr := http.DefaultTransport.(*http.Transport).Clone()
	tr.ForceAttemptHTTP2 = true
	return &http.Client{Transport: tr, Timeout: 25 * time.Second}
}

func speedMbit(n int64, d time.Duration) float64 {
	if d <= 0 {
		return 0
	}
	return float64(int(float64(n)*8/d.Seconds()/1e6*10)) / 10
}

// speedLatency is the median of the pings and their jitter: the mean change from one to the next, in
// the order they were measured.
func speedLatency(pings []float64) (median, jitter float64) {
	for i := 1; i < len(pings); i++ {
		jitter += math.Abs(pings[i] - pings[i-1])
	}
	jitter /= float64(max(1, len(pings)-1))
	sorted := slices.Sorted(slices.Values(pings))
	return sorted[len(sorted)/2], jitter
}

func netSpeed(o Options) fn { return netSpeedPlan(o, speedDefault) }

func netSpeedPlan(o Options, plan speedPlan) fn {
	return fn{
		name:   "net.speed",
		desc:   "Measure the internet speed of this host's line against Cloudflare's public speed test: latency and jitter (ms), download and upload (Mbit/s). About 60 MB of traffic and up to 20 seconds; run it once per question, not in a loop.",
		schema: `{"type":"object","additionalProperties":false,"properties":{}}`,
		run: func(ctx context.Context, raw json.RawMessage) (any, error) {
			var in struct{}
			if err := decodeInput(raw, &in); err != nil {
				return nil, err
			}
			ctx, cancel := context.WithTimeout(ctx, plan.total)
			defer cancel()
			c, base := o.speedClient(), o.speedBase()
			get := func(ctx context.Context, n int) (int64, time.Duration, time.Duration, error) {
				req, err := http.NewRequestWithContext(ctx, http.MethodGet, fmt.Sprintf("%s/__down?bytes=%d", base, n), nil)
				if err != nil {
					return 0, 0, 0, err
				}
				start := time.Now()
				resp, err := c.Do(req)
				if err != nil {
					return 0, 0, 0, err
				}
				defer resp.Body.Close() //nolint:errcheck // read-only
				first := time.Since(start)
				if resp.StatusCode != http.StatusOK {
					return 0, 0, 0, fmt.Errorf("the speed test answered %d", resp.StatusCode)
				}
				got, err := io.Copy(io.Discard, resp.Body)
				return got, first, time.Since(start), err
			}
			var pings []float64
			for i := 0; i <= plan.pings; i++ {
				if _, first, _, err := get(ctx, 0); err == nil {
					pings = append(pings, float64(first.Microseconds())/1000)
				}
			}
			if len(pings) == 0 {
				return nil, inputErr("the speed test (%s) cannot be reached from this host", base)
			}
			if len(pings) > 1 {
				pings = pings[1:] // it carried the connection set-up too
			}
			latency, jitter := speedLatency(pings)
			out := map[string]any{
				"provider": "cloudflare", "latency_ms": float64(int(latency*10)) / 10,
				"jitter_ms": float64(int(jitter*10)) / 10,
			}
			best := 0.0
			dctx, stop := context.WithTimeout(ctx, plan.downloadFor)
			defer stop()
			for _, n := range plan.downloads {
				got, _, took, err := get(dctx, n)
				cut := err != nil && dctx.Err() != nil && ctx.Err() == nil // our own time was up, not the line
				m := speedMbit(got, took)
				if err == nil || cut {
					best = max(best, m)
				}
				if err != nil && (!cut || best == 0) {
					out["download_error"] = err.Error()
				}
				if err != nil {
					break // no time left, or a line that fails
				}
			}
			if best > 0 { // nothing measured is no speed of 0
				out["download_mbit_s"] = best
			}
			body := make([]byte, plan.uploadMax)
			_, _ = rand.Read(body)
			put := func(n int) (time.Duration, error) {
				req, err := http.NewRequestWithContext(ctx, http.MethodPost, base+"/__up", bytes.NewReader(body[:n]))
				if err != nil {
					return 0, err
				}
				start := time.Now()
				resp, err := c.Do(req)
				if err != nil {
					return 0, err
				}
				_, _ = io.Copy(io.Discard, resp.Body)
				_ = resp.Body.Close()
				if resp.StatusCode != http.StatusOK { // a refused upload ends early and would look like a fast line
					return 0, fmt.Errorf("the speed test answered %d", resp.StatusCode)
				}
				return time.Since(start), nil
			}
			took, err := put(plan.uploadProbe)
			if err == nil {
				up := speedMbit(int64(plan.uploadProbe), took)
				n := int(min(float64(plan.uploadMax), float64(plan.uploadProbe)*plan.uploadFor.Seconds()/max(took.Seconds(), 1e-6)))
				if n >= 2*plan.uploadProbe { // else the first one took long enough to be the measurement
					if took, err = put(n); err == nil {
						up = max(up, speedMbit(int64(n), took))
					}
				}
				if up > 0 {
					out["upload_mbit_s"] = up
				}
			}
			if err != nil {
				out["upload_error"] = err.Error()
			}
			out["measured_at"] = time.Now().UTC().Format(time.RFC3339)
			return out, nil
		},
	}
}
