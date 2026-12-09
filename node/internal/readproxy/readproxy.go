// Package readproxy is the read door to the Docker daemon: a tiny HTTP proxy that forwards only
// the GET requests the node's docker.* capabilities send (list containers, inspect one, read its
// logs, one stats snapshot) and answers 403 to everything else. The list and inspect answers pass on only the fields
// the node's capabilities read (a positive list, #386): the environment, the command line, the
// entrypoint and the health-check command, which can all carry configuration secrets, never leave.
//
// Like the restart proxy it listens on a Unix socket only (no TCP port, not even on the loopback:
// every local user, container and web page can reach a loopback port), created for one user.
// Nothing of the client's request is passed on but the checked path and query.
package readproxy

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"net"
	"net/http"
	"net/url"
	"regexp"
	"strconv"
	"strings"
	"time"

	"topcoat/node/internal/parts"
	"topcoat/node/internal/protocol"
	"topcoat/node/internal/restartproxy"
	"topcoat/node/internal/secretkey"
)

// version is the optional API version prefix (/v1.45/) clients send.
const version = `(?:/v[0-9]{1,2}\.[0-9]{1,3})?`

// container follows the rules of the node's own capability input (a name or an id).
const container = `([A-Za-z0-9][A-Za-z0-9_.\-]{0,127})`

var (
	listPath    = regexp.MustCompile(`^` + version + `/containers/json$`)
	inspectPath = regexp.MustCompile(`^` + version + `/containers/` + container + `/json$`)
	logsPath    = regexp.MustCompile(`^` + version + `/containers/` + container + `/logs$`)
	statsPath   = regexp.MustCompile(`^` + version + `/containers/` + container + `/stats$`)
)

// maxBody caps one answer passed back (the node itself reads at most 4 MiB).
const maxBody = 8 << 20

// kind is what an allowed request reads.
type kind int

const (
	kindList kind = iota
	kindInspect
	kindLogs
	kindStats
)

var (
	flagValue = regexp.MustCompile(`^(0|1|true|false)$`)
	timeValue = regexp.MustCompile(`^[0-9]{1,12}(\.[0-9]{1,9})?$`)
	tailValue = regexp.MustCompile(`^([0-9]{1,6}|all)$`)
	// a stats stream never ends: only the one snapshot (stream=false) is allowed, and it must be asked for
	noStream = regexp.MustCompile(`^(0|false)$`)
)

// queries are the query parameters each kind may carry, with the shape of their value. follow
// (a log stream that never ends) and filters (free-form JSON) are not among them.
var queries = map[kind]map[string]*regexp.Regexp{
	kindList:    {"all": flagValue},
	kindInspect: {},
	kindLogs: {"stdout": flagValue, "stderr": flagValue, "timestamps": flagValue,
		"tail": tailValue, "since": timeValue, "until": timeValue},
	kindStats: {"stream": noStream, "one-shot": flagValue},
}

// Handler returns the proxy for an upstream Docker endpoint: a unix socket path (unix:///...) or
// a loopback address (tcp://127.0.0.1:2375, used by the tests).
func Handler(upstream string, logger *slog.Logger) (http.Handler, error) {
	u, err := url.Parse(upstream)
	if err != nil {
		return nil, fmt.Errorf("upstream %q: %w", upstream, err)
	}
	var tr *http.Transport
	base := ""
	switch u.Scheme {
	case "unix":
		if u.Path == "" {
			return nil, fmt.Errorf("upstream %q: no socket path", upstream)
		}
		tr = &http.Transport{DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
			var d net.Dialer
			return d.DialContext(ctx, "unix", u.Path)
		}, MaxIdleConns: 2, IdleConnTimeout: 30 * time.Second}
		base = "http://docker"
	case "tcp":
		tr = &http.Transport{MaxIdleConns: 2, IdleConnTimeout: 30 * time.Second}
		base = "http://" + u.Host
	default:
		return nil, fmt.Errorf("upstream %q: use unix:///path or tcp://host:port", upstream)
	}
	client := &http.Client{Transport: tr, Timeout: 2 * time.Minute,
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	if logger == nil {
		logger = slog.New(slog.NewTextHandler(io.Discard, nil))
	}
	return &proxy{client: client, base: base, log: logger}, nil
}

type proxy struct {
	client *http.Client
	base   string
	log    *slog.Logger
}

// check returns the kind, the unversioned upstream path and the upstream query of an allowed
// request, or why it is not allowed.
func check(r *http.Request) (k kind, p string, q url.Values, err error) {
	if r.Method != http.MethodGet {
		return 0, "", nil, fmt.Errorf("method %s is not allowed", r.Method)
	}
	// the raw path must be the plain one: no escapes, no dot segments, no double slashes
	if r.URL.RawPath != "" || strings.Contains(r.URL.Path, "%") {
		return 0, "", nil, errors.New("escaped paths are not allowed")
	}
	if r.ContentLength != 0 || len(r.TransferEncoding) > 0 {
		return 0, "", nil, errors.New("a read carries no body")
	}
	switch path := r.URL.Path; {
	case listPath.MatchString(path):
		k, p = kindList, "/containers/json"
	case inspectPath.MatchString(path):
		k, p = kindInspect, "/containers/"+inspectPath.FindStringSubmatch(path)[1]+"/json"
	case logsPath.MatchString(path):
		k, p = kindLogs, "/containers/"+logsPath.FindStringSubmatch(path)[1]+"/logs"
	case statsPath.MatchString(path):
		k, p = kindStats, "/containers/"+statsPath.FindStringSubmatch(path)[1]+"/stats"
	default:
		return 0, "", nil, errors.New("only GET of /containers/json, /containers/<name>/json, /containers/<name>/logs and /containers/<name>/stats is allowed")
	}
	vals, perr := url.ParseQuery(r.URL.RawQuery)
	if perr != nil {
		return 0, "", nil, errors.New("bad query")
	}
	q = url.Values{}
	allowed := queries[k]
	for name, v := range vals {
		re, ok := allowed[name]
		if !ok || len(v) != 1 {
			return 0, "", nil, fmt.Errorf("query parameter %q is not allowed", name)
		}
		if !re.MatchString(v[0]) {
			return 0, "", nil, fmt.Errorf("query parameter %q has a value that is not allowed", name)
		}
		q.Set(name, v[0])
	}
	if k == kindStats && q.Get("stream") == "" {
		return 0, "", nil, errors.New("stats need stream=false: a stream never ends")
	}
	return k, p, q, nil
}

func (p *proxy) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	k, path, q, err := check(r)
	if err != nil {
		p.log.Warn("refused", "method", r.Method, "path", r.URL.Path, "reason", err.Error())
		http.Error(w, "forbidden: "+err.Error(), http.StatusForbidden)
		return
	}
	// a fresh request: nothing of the client's headers is passed on; the unversioned path is used
	// so the daemon's default API version applies
	target := p.base + path
	if len(q) > 0 {
		target += "?" + q.Encode()
	}
	// target is the fixed upstream plus a path and a query that check() built from vetted parts
	req, err := http.NewRequestWithContext(r.Context(), http.MethodGet, target, nil) //nolint:gosec // see above
	if err != nil {
		http.Error(w, "bad request", http.StatusBadRequest)
		return
	}
	resp, err := p.client.Do(req) //nolint:gosec // the request is the one built above
	if err != nil {
		p.log.Error("docker unreachable", "err", err)
		http.Error(w, "the Docker daemon is not reachable", http.StatusBadGateway)
		return
	}
	defer resp.Body.Close() //nolint:errcheck // read-only
	body, err := io.ReadAll(io.LimitReader(resp.Body, maxBody+1))
	if err != nil {
		http.Error(w, "the Docker daemon's answer broke off", http.StatusBadGateway)
		return
	}
	if len(body) > maxBody {
		if k == kindInspect || k == kindList || k == kindStats {
			// a cut JSON answer cannot be cleaned; it is not passed on at all
			http.Error(w, "the Docker daemon's answer is too long", http.StatusBadGateway)
			return
		}
		body = body[:maxBody]
	}
	if (k == kindInspect || k == kindList || k == kindStats) && resp.StatusCode == http.StatusOK {
		spec := inspectFields
		switch k {
		case kindList:
			spec = listFields
		case kindStats:
			spec = statsFields
		}
		clean, err := keepOnly(body, spec)
		if err != nil {
			p.log.Error("answer not understood", "err", err)
			http.Error(w, "the Docker daemon answered something unexpected", http.StatusBadGateway)
			return
		}
		body = clean
	}
	if ct := resp.Header.Get("Content-Type"); ct != "" {
		w.Header().Set("Content-Type", ct)
	}
	w.Header().Set("Content-Length", strconv.Itoa(len(body)))
	w.WriteHeader(resp.StatusCode)
	_, _ = w.Write(body)
}

// fields is a positive list of JSON object keys: nil keeps the value as the daemon wrote it, a
// nested fields keeps only those keys of an object (or of every object in an array). "*" stands for
// every key of a map (a network name) whose values are then filtered by its spec.
type fields map[string]fields

// keep is the marker for "pass this value on whole".
var keep fields

// labels is the marker for a label map: every label passes, but the value of a label whose key
// names a secret (com.example.api-token, a basic-auth user list) is replaced.
var labels = fields{"\x00labels": nil}

// maskedLabel replaces the value of a secret-named label.
const maskedLabel = "«masked:label»"

// inspectFields are what docker.inspect, docker.ps (detail), compose.* and inventory.snapshot read
// from /containers/<name>/json. Not on the list, among others: Config.Env, Config.Cmd,
// Config.Entrypoint, Config.Healthcheck, Path, Args, HostConfig apart from the restart policy.
var inspectFields = fields{
	"Id": keep, "Name": keep, "Created": keep, "Image": keep, "RestartCount": keep,
	"Config":          {"Image": keep, "Tty": keep, "Labels": labels},
	"State":           keep, // status, exit code, health with the output (not the command) of its checks
	"HostConfig":      {"RestartPolicy": keep},
	"Mounts":          {"Type": keep, "Name": keep, "Source": keep, "Destination": keep, "RW": keep, "Mode": keep},
	"NetworkSettings": {"Networks": {"*": {"IPAddress": keep}}},
}

// listFields are what the node reads from /containers/json (every element of the array).
var listFields = fields{
	"Id": keep, "Names": keep, "Image": keep, "State": keep, "Status": keep, "Created": keep,
	"Labels": labels, "Ports": keep,
}

// cpuFields are the CPU counters docker.stats turns into a percentage, as `docker stats` does.
var cpuFields = fields{"cpu_usage": {"total_usage": keep, "percpu_usage": keep}, "system_cpu_usage": keep, "online_cpus": keep}

// statsFields are what docker.stats reads from /containers/<name>/stats?stream=false (#390): CPU and
// memory counters, network and block I/O totals, the process count. Not on the list, among others:
// per-device block statistics and the rest of the cgroup's memory statistics.
var statsFields = fields{
	"name": keep, "id": keep, "read": keep, "preread": keep,
	"cpu_stats": cpuFields, "precpu_stats": cpuFields,
	"memory_stats": {"usage": keep, "limit": keep, "stats": {"inactive_file": keep, "total_inactive_file": keep}},
	"networks":     {"*": {"rx_bytes": keep, "tx_bytes": keep}},
	"blkio_stats":  {"io_service_bytes_recursive": {"op": keep, "value": keep}},
	"pids_stats":   {"current": keep},
}

// keepOnly returns the answer with only the listed fields. An answer of another shape than the
// spec expects (an object where a list is, a key that differs from a listed one only in case) is
// refused rather than passed on: nothing unlisted can come through an unexpected shape.
func keepOnly(body []byte, spec fields) ([]byte, error) {
	var v any
	if err := json.Unmarshal(body, &v); err != nil {
		return nil, err
	}
	switch v.(type) {
	case map[string]any:
		if isList(spec) {
			return nil, errors.New("an object where a list was expected")
		}
	case []any:
		if !isList(spec) {
			return nil, errors.New("a list where an object was expected")
		}
	default:
		return nil, fmt.Errorf("unexpected %T", v)
	}
	out, err := filterValue(v, spec, "")
	if err != nil {
		return nil, err
	}
	return json.Marshal(out)
}

// isList says whether a spec belongs to a list answer (/containers/json).
func isList(spec fields) bool {
	_, ok := spec["Names"]
	return ok
}

func filterValue(v any, spec fields, at string) (any, error) {
	if spec == nil || v == nil {
		return v, nil
	}
	if _, ok := spec["\x00labels"]; ok {
		m, isMap := v.(map[string]any)
		if !isMap {
			return nil, fmt.Errorf("unexpected %T at %s", v, at)
		}
		out := make(map[string]any, len(m))
		for k, e := range m {
			if secretkey.Is(k) {
				e = maskedLabel
			}
			out[k] = e
		}
		return out, nil
	}
	switch x := v.(type) {
	case []any:
		out := make([]any, 0, len(x))
		for i, e := range x {
			f, err := filterValue(e, spec, fmt.Sprintf("%s[%d]", at, i))
			if err != nil {
				return nil, err
			}
			out = append(out, f)
		}
		return out, nil
	case map[string]any:
		out := map[string]any{}
		if each, ok := spec["*"]; ok {
			for k, e := range x {
				f, err := filterValue(e, each, at+"."+k)
				if err != nil {
					return nil, err
				}
				out[k] = f
			}
			return out, nil
		}
		for k, e := range x {
			sub, listed := spec[k]
			if !listed {
				// Go decoders match keys case-insensitively: a near twin of a listed key is refused
				for name := range spec {
					if strings.EqualFold(name, k) {
						return nil, fmt.Errorf("unexpected key %q at %s", k, at)
					}
				}
				continue
			}
			f, err := filterValue(e, sub, at+"."+k)
			if err != nil {
				return nil, err
			}
			out[k] = f
		}
		return out, nil
	}
	return nil, fmt.Errorf("unexpected %T at %s", v, at)
}

// SystemdListen is the listen value for a socket that systemd opened and passed on.
const SystemdListen = restartproxy.SystemdListen

// Serve listens on listen ("unix:///path/to.sock", created 0600, or 0660 for socketGroup >= 0, or
// "systemd") and serves until
// ctx ends. A TCP address is refused.
func Serve(ctx context.Context, listen, upstream string, logger *slog.Logger, socketGroup int) error {
	h, err := Handler(upstream, logger)
	if err != nil {
		return err
	}
	// a part of a node's stack says what it is and which version runs (#845)
	h = parts.WithStatus(protocol.PartDockerRead, h)
	ln, err := restartproxy.ListenShared(listen, socketGroup)
	if err != nil {
		return err
	}
	return restartproxy.ServeOn(ctx, ln, h)
}
