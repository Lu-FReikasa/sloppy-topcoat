package tools

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"sort"
	"time"
)

// net.speed (2026-12-19, issue 2.75, Lu's go-ahead; decision D148): the internet speed of this host's
// line, measured against a fixed public speed test (Cloudflare's speed.cloudflare.com: plain HTTP
// endpoints, no program to install, no license to accept). The caller chooses no host and sends no
// data of the person: download and upload carry random bytes. It exists only where the node's
// environment switches it on (TOPCOAT_SPEEDTEST=cloudflare); one run moves about 60 MB and takes
// at most about 30 seconds.

const (
	speedCloudflare   = "https://speed.cloudflare.com"
	speedPings        = 6
	speedUploadBytes  = 10 << 20
	speedTotalSeconds = 30
)

// speedDownloads are the download sizes in order; a fast line gets the larger one too
var speedDownloads = []int{10 << 20, 50 << 20}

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

func netSpeed(o Options) fn {
	return fn{
		name:   "net.speed",
		desc:   "Measure the internet speed of this host's line against Cloudflare's public speed test: latency and jitter (ms), download and upload (Mbit/s). About 60 MB of traffic and up to 30 seconds; run it once per question, not in a loop.",
		schema: `{"type":"object","additionalProperties":false,"properties":{}}`,
		run: func(ctx context.Context, raw json.RawMessage) (any, error) {
			var in struct{}
			if err := decodeInput(raw, &in); err != nil {
				return nil, err
			}
			ctx, cancel := context.WithTimeout(ctx, speedTotalSeconds*time.Second)
			defer cancel()
			c, base := o.speedClient(), o.speedBase()
			get := func(n int) (int64, time.Duration, time.Duration, error) {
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
			for i := 0; i < speedPings; i++ {
				if _, first, _, err := get(0); err == nil {
					pings = append(pings, float64(first.Microseconds())/1000)
				}
			}
			if len(pings) == 0 {
				return nil, inputErr("the speed test (%s) cannot be reached from this host", base)
			}
			sort.Float64s(pings)
			jitter := 0.0
			for i := 1; i < len(pings); i++ {
				jitter += pings[i] - pings[i-1]
			}
			jitter /= float64(max(1, len(pings)-1))
			out := map[string]any{
				"provider": "cloudflare", "latency_ms": float64(int(pings[len(pings)/2]*10)) / 10,
				"jitter_ms": float64(int(jitter*10)) / 10,
			}
			best := 0.0
			for _, n := range speedDownloads {
				got, _, took, err := get(n)
				if err != nil {
					out["download_error"] = err.Error()
					break
				}
				if m := speedMbit(got, took); m > best {
					best = m
				}
				if took > 8*time.Second {
					break // a slow line: the larger download would only take the time
				}
			}
			if best > 0 { // nothing measured is no speed of 0
				out["download_mbit_s"] = best
			}
			body := make([]byte, speedUploadBytes)
			_, _ = rand.Read(body)
			req, err := http.NewRequestWithContext(ctx, http.MethodPost, base+"/__up", bytes.NewReader(body))
			if err == nil {
				start := time.Now()
				resp, err := c.Do(req)
				if err == nil {
					_, _ = io.Copy(io.Discard, resp.Body)
					_ = resp.Body.Close()
					if resp.StatusCode == http.StatusOK {
						out["upload_mbit_s"] = speedMbit(speedUploadBytes, time.Since(start))
					} else { // a refused upload ends early and would look like a fast line
						out["upload_error"] = fmt.Sprintf("the speed test answered %d", resp.StatusCode)
					}
				} else {
					out["upload_error"] = err.Error()
				}
			}
			out["measured_at"] = time.Now().UTC().Format(time.RFC3339)
			return out, nil
		},
	}
}
