// Package restartproxy is the write door to the Docker daemon: a tiny HTTP proxy that forwards
// exactly one request shape, POST /containers/<name>/restart[?t=N], and answers 403 to everything
// else (create, exec, stop, kill, start, images, GET, ...). It replaces the generic socket proxy
// for the write path: that image can only allow whole groups of endpoints (its restart switch also
// lets stop and kill through, found on real hardware). The check here is a
// whitelist on method, path and query, nothing is copied from the client request but that.
//
// It listens on a Unix socket only (no TCP port, not even on the loopback: every local user,
// container and web page can reach a loopback port), and it keeps its own list of the containers
// it may restart, a second check after the node's restart list.
//
// Before it forwards a restart it looks the name up itself (GET /containers/<name>/json, never a
// client's request) and restarts the container that has exactly that name, by its full ID.
package restartproxy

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
	"os"
	"path"
	"regexp"
	"strconv"
	"strings"
	"time"

	"topcoat/node/internal/parts"
	"topcoat/node/internal/protocol"
)

// restartPath is the one allowed path; an API version prefix (/v1.45/) is accepted because clients
// send it, the container reference follows the rules of the node's own capability input.
var restartPath = regexp.MustCompile(`^(?:/v[0-9]{1,2}\.[0-9]{1,3})?/containers/([A-Za-z0-9][A-Za-z0-9_.\-]{0,127})/restart$`)

// maxTimeout bounds the stop timeout a client may ask for (seconds).
const maxTimeout = 300

// Handler returns the proxy for an upstream Docker endpoint: a unix socket path (unix:///...) or
// a loopback address (tcp://127.0.0.1:2375, used by the tests). allow is the proxy's own restart
// list (glob patterns as in the node's config.tools.restart_containers); it must not be empty.
func Handler(upstream string, allow []string, logger *slog.Logger) (http.Handler, error) {
	patterns, err := cleanList(allow)
	if err != nil {
		return nil, err
	}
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
		}}
		base = "http://docker"
	case "tcp":
		tr = &http.Transport{}
		base = "http://" + u.Host
	default:
		return nil, fmt.Errorf("upstream %q: use unix:///path or tcp://host:port", upstream)
	}
	client := &http.Client{Transport: tr, Timeout: 10 * time.Minute,
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	if logger == nil {
		logger = slog.New(slog.NewTextHandler(io.Discard, nil))
	}
	return &proxy{client: client, base: base, log: logger, allow: patterns}, nil
}

// cleanList checks the restart list: at least one pattern, each a valid glob.
func cleanList(allow []string) ([]string, error) {
	var out []string
	for _, p := range allow {
		p = strings.TrimSpace(p)
		if p == "" {
			continue
		}
		if _, err := path.Match(p, ""); err != nil {
			return nil, fmt.Errorf("restart list: bad pattern %q", p)
		}
		out = append(out, p)
	}
	if len(out) == 0 {
		return nil, errors.New("restart list is empty: name the containers this proxy may restart (--allow)")
	}
	return out, nil
}

// CheckNames is the stricter list of the restart part of a node's stack (#392, --names-only): every
// entry an explicit container name, none of Topcoat's own containers.
func CheckNames(allow []string) error {
	list, err := cleanList(allow)
	if err != nil {
		return err
	}
	for _, n := range list {
		if err := protocol.CheckStackRestartName(n); err != nil {
			return fmt.Errorf("restart list: %w", err)
		}
	}
	return nil
}

func listed(name string, patterns []string) bool {
	for _, p := range patterns {
		if ok, err := path.Match(p, name); err == nil && ok {
			return true
		}
	}
	return false
}

type proxy struct {
	client *http.Client
	base   string
	log    *slog.Logger
	allow  []string
}

// check returns the container and the upstream query of an allowed request, or why it is not.
func check(r *http.Request) (container string, q url.Values, err error) {
	if r.Method != http.MethodPost {
		return "", nil, fmt.Errorf("method %s is not allowed", r.Method)
	}
	// the raw path must be the plain one: no escapes, no dot segments, no double slashes
	if r.URL.RawPath != "" || strings.Contains(r.URL.Path, "%") {
		return "", nil, errors.New("escaped paths are not allowed")
	}
	m := restartPath.FindStringSubmatch(r.URL.Path)
	if m == nil {
		return "", nil, errors.New("only POST /containers/<name>/restart is allowed")
	}
	if r.ContentLength > 0 {
		return "", nil, errors.New("a restart carries no body")
	}
	vals, perr := url.ParseQuery(r.URL.RawQuery)
	if perr != nil {
		return "", nil, errors.New("bad query")
	}
	q = url.Values{}
	for k, v := range vals {
		if k != "t" || len(v) != 1 {
			return "", nil, fmt.Errorf("query parameter %q is not allowed", k)
		}
		n, err := strconv.Atoi(v[0])
		if err != nil || n < 0 || n > maxTimeout {
			return "", nil, fmt.Errorf("t must be 0..%d", maxTimeout)
		}
		q.Set("t", strconv.Itoa(n))
	}
	return m[1], q, nil
}

func (p *proxy) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	container, q, err := check(r)
	if err == nil && !listed(container, p.allow) {
		err = fmt.Errorf("container %q is not on this proxy's restart list", container)
	}
	if err != nil {
		p.log.Warn("refused", "method", r.Method, "path", r.URL.Path, "reason", err.Error())
		http.Error(w, "forbidden: "+err.Error(), http.StatusForbidden)
		return
	}
	// the container that has exactly this name, by its full ID: the restart then reaches that one
	// container and no other, whatever else the daemon would match the reference to
	id, status, err := p.resolve(r.Context(), container)
	if err != nil {
		p.log.Warn("refused", "container", container, "reason", err.Error())
		http.Error(w, err.Error(), status)
		return
	}
	// a fresh request: nothing of the client's headers or body is passed on; the unversioned path
	// is used so the daemon's default API version applies
	target := p.base + "/containers/" + id + "/restart"
	if len(q) > 0 {
		target += "?" + q.Encode()
	}
	// target is the fixed upstream plus a container name and a number that check() vetted
	req, err := http.NewRequestWithContext(r.Context(), http.MethodPost, target, nil) //nolint:gosec // see above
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
	defer resp.Body.Close() //nolint:errcheck // only the status and a short message are passed back
	body, _ := io.ReadAll(io.LimitReader(resp.Body, 4<<10))
	p.log.Info("restart forwarded", "container", container, "id", id[:12], "status", resp.StatusCode)
	w.WriteHeader(resp.StatusCode)
	_, _ = w.Write(body)
}

// fullID is a container ID as the daemon reports it in an inspect answer.
var fullID = regexp.MustCompile(`^[0-9a-f]{64}$`)

// resolve asks the daemon for the container named name and returns its full ID. Only a container
// whose own name is name counts: an answer for any other container (the daemon also matches IDs)
// is "no container of that name", 404. status is the HTTP status to answer with on an error.
func (p *proxy) resolve(ctx context.Context, name string) (id string, status int, err error) {
	// name is one restartPath matched: no slash, no query, no escapes
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, p.base+"/containers/"+name+"/json", nil) //nolint:gosec // see above
	if err != nil {
		return "", http.StatusBadRequest, errors.New("bad request")
	}
	resp, err := p.client.Do(req) //nolint:gosec // the request is the one built above
	if err != nil {
		p.log.Error("docker unreachable", "err", err)
		return "", http.StatusBadGateway, errors.New("the Docker daemon is not reachable")
	}
	defer resp.Body.Close() //nolint:errcheck // read below, nothing to report on close
	noSuch := fmt.Errorf("no container is named %q", name)
	if resp.StatusCode == http.StatusNotFound {
		return "", http.StatusNotFound, noSuch
	}
	if resp.StatusCode != http.StatusOK {
		return "", http.StatusBadGateway, fmt.Errorf("the Docker daemon answered %d to the look-up of %q", resp.StatusCode, name)
	}
	var in struct {
		ID   string `json:"Id"`
		Name string `json:"Name"`
	}
	if err := json.NewDecoder(io.LimitReader(resp.Body, 1<<20)).Decode(&in); err != nil {
		return "", http.StatusBadGateway, errors.New("the Docker daemon answered something unexpected")
	}
	if in.Name != "/"+name {
		return "", http.StatusNotFound, noSuch
	}
	if !fullID.MatchString(in.ID) {
		return "", http.StatusBadGateway, errors.New("the Docker daemon answered something unexpected")
	}
	return in.ID, 0, nil
}

// SystemdListen is the listen value for a socket that systemd opened and passed on (socket
// activation): the socket unit decides its owner and mode.
const SystemdListen = "systemd"

// Serve listens on listen and serves until ctx ends. listen is "unix:///path/to.sock" (created
// with mode 0600, owned by this process's user) or "systemd" (the one socket systemd passed on,
// see docs/INSTALL-NODE.md). A TCP address is refused.
func Serve(ctx context.Context, listen, upstream string, allow []string, logger *slog.Logger, socketGroup int) error {
	h, err := Handler(upstream, allow, logger)
	if err != nil {
		return err
	}
	// a part of a node's stack says what it is and which version runs (#845)
	h = parts.WithStatus(protocol.PartDockerRestart, h)
	ln, err := ListenShared(listen, socketGroup)
	if err != nil {
		return err
	}
	return ServeOn(ctx, ln, h)
}

// ListenShared opens the proxy's socket (see Serve); the Docker read proxy (package readproxy)
// listens the same way. socketGroup >= 0 makes a unix:// socket 0660 and gives it
// to that group (a numeric GID), so a node running as another user in that group can connect.
// This is for hosts without systemd (two containers sharing a volume, #387); with systemd the
// .socket unit sets the owner. A negative socketGroup keeps the socket 0600 for the proxy's user.
func ListenShared(listen string, socketGroup int) (net.Listener, error) {
	if listen == SystemdListen {
		if socketGroup >= 0 {
			return nil, errors.New("--socket-group applies to a unix:// socket; with systemd its .socket unit sets SocketGroup")
		}
		return systemdListener()
	}
	sock, ok := strings.CutPrefix(listen, "unix://")
	if !ok || !strings.HasPrefix(sock, "/") {
		return nil, fmt.Errorf("listen %q: the proxy listens on a Unix socket only (unix:///path/to.sock or %q), no TCP port", listen, SystemdListen)
	}
	_ = os.Remove(sock) // a socket left by an earlier run
	// the socket is created with no access for others: the umask is set around the bind, so it is
	// never reachable before the chmod below
	ln, err := listenPrivate(sock)
	if err != nil {
		return nil, err
	}
	if err := os.Chmod(sock, 0o600); err != nil {
		_ = ln.Close()
		return nil, err
	}
	if socketGroup >= 0 {
		// the group first, then the group's right: never readable by a group it was not meant for
		if err := os.Chown(sock, -1, socketGroup); err != nil {
			_ = ln.Close()
			return nil, fmt.Errorf("give the socket to group %d: %w", socketGroup, err)
		}
		if err := os.Chmod(sock, 0o660); err != nil { //nolint:gosec // group access for one named group (#387), never for others
			_ = ln.Close()
			return nil, err
		}
	}
	return ln, nil
}

// systemdListener takes the one socket systemd passed (LISTEN_FDS=1 for this process, fd 3).
func systemdListener() (net.Listener, error) {
	if os.Getenv("LISTEN_PID") != strconv.Itoa(os.Getpid()) || os.Getenv("LISTEN_FDS") != "1" {
		return nil, errors.New("listen systemd: no socket was passed on (start it through its .socket unit)")
	}
	f := os.NewFile(3, "systemd-socket")
	defer f.Close() //nolint:errcheck // FileListener holds its own copy
	ln, err := net.FileListener(f)
	if err != nil {
		return nil, fmt.Errorf("listen systemd: %w", err)
	}
	if ln.Addr().Network() != "unix" {
		_ = ln.Close()
		return nil, errors.New("listen systemd: the passed socket is not a Unix socket")
	}
	return ln, nil
}

// ServeOn serves h on ln until ctx ends.
func ServeOn(ctx context.Context, ln net.Listener, h http.Handler) error {
	srv := &http.Server{Handler: h, ReadHeaderTimeout: 10 * time.Second, MaxHeaderBytes: 16 << 10}
	go func() {
		<-ctx.Done()
		sctx, cancel := context.WithTimeout(context.WithoutCancel(ctx), 5*time.Second)
		defer cancel()
		_ = srv.Shutdown(sctx)
	}()
	if err := srv.Serve(ln); err != nil && !errors.Is(err, http.ErrServerClosed) {
		return err
	}
	return nil
}
