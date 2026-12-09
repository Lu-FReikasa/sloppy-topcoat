// Package parts is the node's side of "one service per host" (D132 amendment, #845): the containers
// of the node's stack that do one privileged job each (the Docker read proxy, the Docker restart
// proxy) answer one status request on their Unix socket, and the node reports what it found as
// inventory.parts. A capability whose part does not answer is not offered.
//
// The status request is GET StatusPath without a query or a body; the answer is
// {"kind": "<kind>", "version": "<version>"}. It reveals nothing a member of the socket's group
// could not learn by running the same image.
package parts

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"net"
	"net/http"
	"net/url"
	"slices"
	"strings"
	"sync"
	"syscall"
	"time"

	"topcoat/node/internal/protocol"
	"topcoat/node/internal/version"
)

// StatusPath is the one path a part answers about itself. It never reaches Docker.
const StatusPath = "/_topcoat/part"

// probeTimeout bounds one status request: a part on a Unix socket answers at once or not at all.
const probeTimeout = 2 * time.Second

// Status is the answer of a part to the status request.
type Status struct {
	Kind    string `json:"kind"`
	Version string `json:"version"`
}

// WithStatus answers the status request for a part of the given kind and passes every other
// request to next. Only the exact path with GET, no query and no body is answered; anything else
// on that path goes to next, which refuses it like any unknown path.
func WithStatus(kind string, next http.Handler) http.Handler {
	body, _ := json.Marshal(Status{Kind: kind, Version: version.Version})
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == StatusPath && r.URL.RawPath == "" && r.Method == http.MethodGet &&
			r.URL.RawQuery == "" && r.ContentLength == 0 && len(r.TransferEncoding) == 0 {
			w.Header().Set("Content-Type", "application/json")
			_, _ = w.Write(body)
			return
		}
		next.ServeHTTP(w, r)
	})
}

// Spec is one part the node's config names.
type Spec struct {
	Name   string
	Kind   string
	Socket string // unix:///path
}

// Specs lists the parts of a config: none unless config.parts is on; then one per configured socket.
func Specs(cfg *protocol.NodeConfig) []Spec {
	if cfg == nil || !cfg.Parts {
		return nil
	}
	var out []Spec
	if cfg.Tools != nil && cfg.Tools.DockerHost != "" {
		out = append(out, Spec{Name: protocol.PartDockerRead, Kind: protocol.PartDockerRead, Socket: cfg.Tools.DockerHost})
	}
	if cfg.Tools != nil && cfg.Tools.DockerWriteHost != "" {
		out = append(out, Spec{Name: protocol.PartDockerRestart, Kind: protocol.PartDockerRestart, Socket: cfg.Tools.DockerWriteHost})
	}
	if cfg.Runner.Part != "" {
		out = append(out, Spec{Name: protocol.PartModelRunner, Kind: protocol.PartModelRunner, Socket: cfg.Runner.Part})
	}
	return out
}

// needs maps a capability to the kind of part it cannot work without. Capabilities that only read
// Docker for one section of a bigger answer (inventory.snapshot, health.check, logs.digest) stay
// offered: they say per section what they could not read.
var needs = map[string]string{
	"docker.ps":        protocol.PartDockerRead,
	"docker.inspect":   protocol.PartDockerRead,
	"docker.logs":      protocol.PartDockerRead,
	"docker.stats":     protocol.PartDockerRead,
	"compose.projects": protocol.PartDockerRead,
	"compose.logs":     protocol.PartDockerRead,
	"docker.restart":   protocol.PartDockerRestart,
	"compose.restart":  protocol.PartDockerRestart,
}

// Probe asks the part behind socket for its status. A missing socket and a socket the node may not
// open are two states (#387), and a part of another version is wrong_version.
func Probe(ctx context.Context, s Spec) protocol.PartInfo {
	info := protocol.PartInfo{Name: s.Name, Kind: s.Kind}
	path, err := socketPath(s.Socket)
	if err != nil {
		info.State, info.Detail = protocol.PartError, clip(err.Error())
		return info
	}
	ctx, cancel := context.WithTimeout(ctx, probeTimeout)
	defer cancel()
	client := &http.Client{Transport: &http.Transport{
		DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
			var d net.Dialer
			return d.DialContext(ctx, "unix", path)
		},
		DisableKeepAlives: true,
	}, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, "http://part"+StatusPath, nil)
	if err != nil {
		info.State, info.Detail = protocol.PartError, clip(err.Error())
		return info
	}
	resp, err := client.Do(req)
	switch {
	case err == nil:
	case errors.Is(err, fs.ErrNotExist) || errors.Is(err, syscall.ECONNREFUSED):
		// no socket, or a socket file nobody listens on (the part stopped): it does not run
		info.State, info.Detail = protocol.PartMissing, clip("no part listens on "+path)
		return info
	case errors.Is(err, fs.ErrPermission):
		info.State, info.Detail = protocol.PartDenied, clip("permission denied on "+path+": the node is not in the socket's group")
		return info
	default:
		info.State, info.Detail = protocol.PartError, clip(err.Error())
		return info
	}
	defer func() { _ = resp.Body.Close() }()
	raw, _ := io.ReadAll(io.LimitReader(resp.Body, 4096))
	var st Status
	if resp.StatusCode != http.StatusOK || json.Unmarshal(raw, &st) != nil {
		// an older part (before #845) refuses the path: it runs, but cannot say what it is
		info.State, info.Detail = protocol.PartWrongVersion, clip(fmt.Sprintf("the part does not answer the status request (HTTP %d): it is older than the node", resp.StatusCode))
		return info
	}
	info.Version = clip50(st.Version)
	switch {
	case st.Kind != s.Kind:
		info.State, info.Detail = protocol.PartError, clip(fmt.Sprintf("the socket belongs to a %q, not a %q", clip50(st.Kind), s.Kind))
	case st.Version != version.Version:
		info.State, info.Detail = protocol.PartWrongVersion, clip("the node runs "+version.Version+": update the stack")
	default:
		info.State = protocol.PartOK
	}
	return info
}

func socketPath(socket string) (string, error) {
	u, err := url.Parse(socket)
	if err != nil || u.Scheme != "unix" || u.Path == "" || u.Host != "" {
		return "", fmt.Errorf("%q is not a unix:///path socket", socket)
	}
	return u.Path, nil
}

func clip(s string) string {
	s = strings.ToValidUTF8(strings.Join(strings.Fields(s), " "), "")
	if len(s) > 300 {
		s = s[:300]
	}
	return strings.ToValidUTF8(s, "")
}

func clip50(s string) string {
	s = clip(s)
	if len(s) > 50 {
		s = strings.ToValidUTF8(s[:50], "")
	}
	return s
}

// Monitor keeps the last state of the parts of the current config.
type Monitor struct {
	mu    sync.Mutex
	specs []Spec
	last  []protocol.PartInfo
	probe func(context.Context, Spec) protocol.PartInfo
}

// NewMonitor returns a monitor that probes with Probe.
func NewMonitor() *Monitor { return &Monitor{probe: Probe} }

// SetProbe replaces the probe (tests).
func (m *Monitor) SetProbe(p func(context.Context, Spec) protocol.PartInfo) {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.probe = p
}

// Configure sets the parts of a new config; it forgets the last states when the parts changed.
func (m *Monitor) Configure(specs []Spec) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if slices.Equal(specs, m.specs) {
		return
	}
	m.specs, m.last = specs, nil
}

// Check probes every part and reports whether a state, version or detail changed since the last
// check (the first check of a config counts as a change when it has parts).
func (m *Monitor) Check(ctx context.Context) ([]protocol.PartInfo, bool) {
	m.mu.Lock()
	specs, probe := m.specs, m.probe
	m.mu.Unlock()
	if len(specs) == 0 {
		return nil, false
	}
	out := make([]protocol.PartInfo, 0, len(specs))
	for _, s := range specs {
		out = append(out, probe(ctx, s))
	}
	m.mu.Lock()
	defer m.mu.Unlock()
	if !slices.Equal(specs, m.specs) {
		return m.last, false // the config changed while probing: the next check counts
	}
	changed := m.last == nil || !slices.Equal(out, m.last)
	m.last = out
	return out, changed
}

// Last is the result of the last check (nil before the first).
func (m *Monitor) Last() []protocol.PartInfo {
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.last
}

// Missing returns the part a capability needs when that part did not answer at the last check, and
// a short reason; "" when the capability needs no part, the part answered, or nothing is checked yet.
// A part of another version (wrong_version, also an older proxy that refuses the status path) still
// serves its requests: the node keeps using it and only reports it (D132 amendment, rule 4).
func (m *Monitor) Missing(capability string) (part, reason string) {
	kind, ok := needs[capability]
	if !ok {
		return "", ""
	}
	m.mu.Lock()
	defer m.mu.Unlock()
	for _, p := range m.last {
		if p.Kind == kind && p.State != protocol.PartOK && p.State != protocol.PartWrongVersion {
			reason = p.State
			if p.Detail != "" {
				reason += ": " + p.Detail
			}
			return p.Name, reason
		}
	}
	return "", ""
}
