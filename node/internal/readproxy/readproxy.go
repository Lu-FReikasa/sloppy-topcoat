// Package readproxy is the read door to the Docker daemon: a tiny HTTP proxy that forwards only
// the GET requests the node's docker.* capabilities send (list containers, inspect one, read its
// logs) and answers 403 to everything else. The inspect answer is passed on without the
// container's environment (Config.Env), the part of it that carries configuration secrets.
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

	"topcoat/node/internal/restartproxy"
)

// version is the optional API version prefix (/v1.45/) clients send.
const version = `(?:/v[0-9]{1,2}\.[0-9]{1,3})?`

// container follows the rules of the node's own capability input (a name or an id).
const container = `([A-Za-z0-9][A-Za-z0-9_.\-]{0,127})`

var (
	listPath    = regexp.MustCompile(`^` + version + `/containers/json$`)
	inspectPath = regexp.MustCompile(`^` + version + `/containers/` + container + `/json$`)
	logsPath    = regexp.MustCompile(`^` + version + `/containers/` + container + `/logs$`)
)

// maxBody caps one answer passed back (the node itself reads at most 4 MiB).
const maxBody = 8 << 20

// kind is what an allowed request reads.
type kind int

const (
	kindList kind = iota
	kindInspect
	kindLogs
)

var (
	flagValue = regexp.MustCompile(`^(0|1|true|false)$`)
	timeValue = regexp.MustCompile(`^[0-9]{1,12}(\.[0-9]{1,9})?$`)
	tailValue = regexp.MustCompile(`^([0-9]{1,6}|all)$`)
)

// queries are the query parameters each kind may carry, with the shape of their value. follow
// (a log stream that never ends) and filters (free-form JSON) are not among them.
var queries = map[kind]map[string]*regexp.Regexp{
	kindList:    {"all": flagValue},
	kindInspect: {},
	kindLogs: {"stdout": flagValue, "stderr": flagValue, "timestamps": flagValue,
		"tail": tailValue, "since": timeValue, "until": timeValue},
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
	default:
		return 0, "", nil, errors.New("only GET of /containers/json, /containers/<name>/json and /containers/<name>/logs is allowed")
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
		if k == kindInspect {
			// a cut inspect answer cannot be cleaned; it is not passed on at all
			http.Error(w, "the Docker daemon's answer is too long", http.StatusBadGateway)
			return
		}
		body = body[:maxBody]
	}
	if k == kindInspect && resp.StatusCode == http.StatusOK {
		clean, err := withoutEnv(body)
		if err != nil {
			p.log.Error("inspect answer not understood", "err", err)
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

// withoutEnv returns an inspect answer without Config.Env. Every other field is passed on as the
// daemon wrote it; an answer that is not a JSON object with an object (or null) Config is refused
// rather than passed on, so an unexpected shape can never carry the environment through.
func withoutEnv(body []byte) ([]byte, error) {
	var top map[string]json.RawMessage
	if err := json.Unmarshal(body, &top); err != nil {
		return nil, err
	}
	if top == nil {
		return nil, errors.New("not a JSON object")
	}
	for key := range top {
		// JSON object keys are matched case-insensitively by Go decoders: no second "config"
		if strings.EqualFold(key, "Config") && key != "Config" {
			return nil, fmt.Errorf("unexpected key %q", key)
		}
	}
	if raw, ok := top["Config"]; ok && string(raw) != "null" {
		var cfg map[string]json.RawMessage
		if err := json.Unmarshal(raw, &cfg); err != nil {
			return nil, fmt.Errorf("the Config field: %w", err)
		}
		for key := range cfg {
			if strings.EqualFold(key, "Env") {
				delete(cfg, key)
			}
		}
		clean, err := json.Marshal(cfg)
		if err != nil {
			return nil, err
		}
		top["Config"] = clean
	}
	return json.Marshal(top)
}

// SystemdListen is the listen value for a socket that systemd opened and passed on.
const SystemdListen = restartproxy.SystemdListen

// Serve listens on listen ("unix:///path/to.sock", created 0600, or "systemd") and serves until
// ctx ends. A TCP address is refused.
func Serve(ctx context.Context, listen, upstream string, logger *slog.Logger) error {
	h, err := Handler(upstream, logger)
	if err != nil {
		return err
	}
	ln, err := restartproxy.Listen(listen)
	if err != nil {
		return err
	}
	return restartproxy.ServeOn(ctx, ln, h)
}
