// Package modelrunner is the model-runner part of a node's stack (D132 amendment, #845): llama-server
// runs in a container of its own that holds no host data (no network, no host mounts, the models and
// the llama.cpp runtime read-only), and the node drives it over a Unix socket. A fault in a
// downloaded model file then reaches neither the host reads nor the node's key.
//
// The part accepts only named requests: a free port, the start of llama-server from the runtime
// volume with the options the node builds (an allow-list, model paths inside the models volumes),
// the state, log, stop, kill, suspend and resume of a process it started, a reset, and the
// inference paths the node's gateway uses, relayed to a server it started. Nothing else passes.
//
// The node writes the runtime and the models into the shared volumes; a node that is taken over
// could place another program there and have the part run it. That gains it nothing: the part has
// no network, no host data and no socket but its own.
//
// UNVERIFIED on real hardware: the part in its container on a host (the stack of P5); the logic is
// tested against fake servers.
package modelrunner

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"net"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"

	"topcoat/node/internal/parts"
	"topcoat/node/internal/proc"
	"topcoat/node/internal/protocol"
	"topcoat/node/internal/restartproxy"
)

// MaxProcesses bounds the servers one part runs at a time (a node loads a few models at most).
const MaxProcesses = 8

// logKeep is how much of a server's output the part keeps for the node to read (the node parses
// the buffer sizes and the context from it).
const logKeep = 256 << 10

// RelayPaths are the only paths of a llama-server the part passes on, with their method: the
// readiness check and the paths of the node's gateway (agent/proxy.go).
var RelayPaths = map[string]string{
	"/health":              http.MethodGet,
	"/v1/models":           http.MethodGet,
	"/v1/chat/completions": http.MethodPost,
	"/v1/completions":      http.MethodPost,
	"/v1/embeddings":       http.MethodPost,
}

// Options configure the part.
type Options struct {
	// RuntimeRoot is the llama.cpp runtime volume (<node data>/runtime, read-only here).
	RuntimeRoot string
	// ModelRoots are the models volumes (<node data>/models and runner.model_dirs, read-only).
	ModelRoots []string
	// KeyDir is where the part writes the API key file of each start (a tmpfs).
	KeyDir string
	// Start starts a process (proc.Start; tests use a fake).
	Start  proc.Starter
	Logger *slog.Logger
	// Memory reads the part's memory limit and use (default: cgroup v2, then /proc/meminfo).
	Memory func() (limitMB, usedMB int64)
}

// Server is the part.
type Server struct {
	opts  Options
	log   *slog.Logger
	mu    sync.Mutex
	next  int
	procs map[int]*process
	ports map[int]time.Time // handed out by /port, not used by a start yet
	// starting has the ports of starts past the checks whose process is not in procs yet:
	// MaxProcesses holds for concurrent starts too.
	starting map[int]struct{}
	listen   func() (net.Listener, error) // on a free port the system picks (tests use a fake)
}

type process struct {
	id   int
	port int
	p    proc.Process
	out  *logBuffer
	key  string // file
}

// New returns the part.
func New(opts Options) (*Server, error) {
	if opts.RuntimeRoot == "" || len(opts.ModelRoots) == 0 || opts.KeyDir == "" {
		return nil, errors.New("model runner: runtime root, model roots and key dir are required")
	}
	if opts.Start == nil {
		opts.Start = proc.Start
	}
	if opts.Logger == nil {
		opts.Logger = slog.New(slog.NewTextHandler(io.Discard, nil))
	}
	if opts.Memory == nil {
		opts.Memory = memory
	}
	return &Server{opts: opts, log: opts.Logger, procs: map[int]*process{}, ports: map[int]time.Time{},
		starting: map[int]struct{}{},
		listen:   func() (net.Listener, error) { return net.Listen("tcp", "127.0.0.1:0") }}, nil
}

// Handler is the part's HTTP API (served on its Unix socket only), with the status path of parts.
func (s *Server) Handler() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /status", s.status)
	mux.HandleFunc("POST /port", s.port)
	mux.HandleFunc("POST /start", s.start)
	mux.HandleFunc("GET /proc/{id}", s.state)
	mux.HandleFunc("POST /proc/{id}/{op}", s.op)
	mux.HandleFunc("POST /reset", s.reset)
	mux.HandleFunc("/http/{port}/", s.relay)
	return parts.WithStatus(protocol.PartModelRunner, plainPaths(mux))
}

// plainPaths refuses escaped paths and dot segments before the mux sees them.
func plainPaths(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.RawPath != "" || strings.Contains(r.URL.Path, "%") || strings.Contains(r.URL.Path, "/..") ||
			strings.Contains(r.URL.Path, "/./") || strings.Contains(r.URL.Path, "//") {
			http.Error(w, "forbidden: escaped or dotted path", http.StatusForbidden)
			return
		}
		next.ServeHTTP(w, r)
	})
}

// Status is GET /status: what the node's memory fitting must use instead of the host's figures.
type Status struct {
	MemoryLimitMB int64 `json:"memory_limit_mb"`
	MemoryUsedMB  int64 `json:"memory_used_mb"`
	Processes     int   `json:"processes"`
}

func (s *Server) status(w http.ResponseWriter, _ *http.Request) {
	limit, used := s.opts.Memory()
	s.mu.Lock()
	n := len(s.procs)
	s.mu.Unlock()
	writeJSON(w, Status{MemoryLimitMB: limit, MemoryUsedMB: used, Processes: n})
}

func (s *Server) port(w http.ResponseWriter, _ *http.Request) {
	port, err := s.newPort()
	if err != nil {
		http.Error(w, err.Error(), http.StatusInternalServerError)
		return
	}
	writeJSON(w, map[string]int{"port": port})
}

// newPort picks a free port no other start holds. The system only knows the ports something listens
// on: it may name one again that was handed out a moment ago, or that a llama-server which is still
// starting has not bound yet.
func (s *Server) newPort() (int, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	now := time.Now()
	for p, at := range s.ports {
		if now.Sub(at) > time.Minute {
			delete(s.ports, p)
		}
	}
	for {
		ln, err := s.listen()
		if err != nil {
			return 0, err
		}
		// open until a port is found, so that the system does not name this one again
		defer func() { _ = ln.Close() }()
		port := ln.Addr().(*net.TCPAddr).Port
		if !s.held(port) {
			s.ports[port] = now
			return port, nil
		}
	}
}

// held says whether a start has the port: one still to come, one in flight or a server. The caller
// holds s.mu.
func (s *Server) held(port int) bool {
	if _, ok := s.ports[port]; ok {
		return true
	}
	if _, ok := s.starting[port]; ok {
		return true
	}
	for _, p := range s.procs {
		if p.port == port {
			return true
		}
	}
	return false
}

// StartRequest is POST /start.
type StartRequest struct {
	// Bin is llama-server inside the runtime volume.
	Bin  string   `json:"bin"`
	Args []string `json:"args"`
	// Key is the API key of this start; the part writes it to its own key file.
	Key string `json:"key"`
}

var keyRe = regexp.MustCompile(`^[A-Za-z0-9_-]{16,128}$`)

func (s *Server) start(w http.ResponseWriter, r *http.Request) {
	var req StartRequest
	if err := decode(r, &req); err != nil {
		http.Error(w, err.Error(), http.StatusBadRequest)
		return
	}
	bin, err := s.checkBin(req.Bin)
	if err != nil {
		s.refuse(w, "start", err)
		return
	}
	if !keyRe.MatchString(req.Key) {
		s.refuse(w, "start", errors.New("the key must be 16-128 letters, digits, - or _"))
		return
	}
	keyFile := filepath.Join(s.opts.KeyDir, "key-"+strconv.FormatInt(time.Now().UnixNano(), 36))
	args, port, err := s.checkArgs(req.Args, keyFile)
	if err != nil {
		s.refuse(w, "start", err)
		return
	}
	s.mu.Lock()
	if len(s.procs)+len(s.starting) >= MaxProcesses {
		s.mu.Unlock()
		s.refuse(w, "start", fmt.Errorf("the part runs %d servers already", MaxProcesses))
		return
	}
	if _, ok := s.ports[port]; !ok {
		s.mu.Unlock()
		s.refuse(w, "start", errors.New("the port was not handed out by this part (POST /port)"))
		return
	}
	delete(s.ports, port)
	s.next++
	id := s.next
	s.starting[port] = struct{}{}
	s.mu.Unlock()
	started := false
	defer func() {
		s.mu.Lock()
		delete(s.starting, port)
		s.mu.Unlock()
		if !started {
			_ = os.Remove(keyFile)
		}
	}()
	if err := writeNew(keyFile, req.Key); err != nil {
		http.Error(w, "write the key file: "+err.Error(), http.StatusInternalServerError)
		return
	}
	out := &logBuffer{}
	p, err := s.opts.Start(r.Context(), bin, args, filepath.Dir(bin), out)
	if err != nil {
		http.Error(w, "start llama-server: "+err.Error(), http.StatusInternalServerError)
		return
	}
	started = true
	pr := &process{id: id, port: port, p: p, out: out, key: keyFile}
	s.mu.Lock()
	s.procs[id] = pr
	s.mu.Unlock()
	go func() {
		<-p.Done()
		_ = os.Remove(keyFile) // llama-server reads it at start; gone with the process at the latest
	}()
	s.log.Info("llama-server started", "id", id, "port", port, "pid", p.PID())
	writeJSON(w, map[string]int{"id": id, "pid": p.PID()})
}

// writeNew writes a new key file (0600) and never one that exists: two starts never share or
// overwrite a key.
func writeNew(path, key string) error {
	f, err := os.OpenFile(path, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o600) //nolint:gosec // a name the part builds in its own key dir
	if err != nil {
		return err
	}
	if _, err := f.WriteString(key); err != nil {
		_ = f.Close()
		return err
	}
	return f.Close()
}

// checkBin accepts only llama-server inside the runtime volume (after resolving links).
func (s *Server) checkBin(bin string) (string, error) {
	if base := filepath.Base(bin); base != "llama-server" {
		return "", fmt.Errorf("only llama-server runs here, not %q", base)
	}
	real, err := inside(bin, []string{s.opts.RuntimeRoot})
	if err != nil {
		return "", err
	}
	fi, err := os.Stat(real)
	if err != nil || !fi.Mode().IsRegular() {
		return "", errors.New("llama-server is not a regular file in the runtime volume")
	}
	return real, nil
}

// inside resolves path and returns it when it lies inside one of the roots (resolved too).
func inside(path string, roots []string) (string, error) {
	if !filepath.IsAbs(path) {
		return "", fmt.Errorf("%q is not an absolute path", path)
	}
	real, err := filepath.EvalSymlinks(path)
	if err != nil {
		return "", fmt.Errorf("%q: %w", path, err)
	}
	for _, root := range roots {
		r, err := filepath.EvalSymlinks(root)
		if err != nil {
			continue
		}
		if rel, err := filepath.Rel(r, real); err == nil && rel != "." && !strings.HasPrefix(rel, "..") && !filepath.IsAbs(rel) {
			return real, nil
		}
	}
	return "", fmt.Errorf("%q is outside the volumes this part may read", path)
}

// flag kinds of the llama-server options the node builds (runner.serverArgs)
const (
	fNone = iota
	fInt
	fModel
	fHost
	fPort
	fKeyFile
	fName
	fChoice
)

type flagSpec struct {
	kind    int
	choices []string
}

var (
	nameRe   = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9._:+-]{0,199}$`)
	deviceRe = regexp.MustCompile(`^(none|[A-Za-z0-9]{1,32}(,[A-Za-z0-9]{1,32}){0,7})$`)
)

var flags = map[string]flagSpec{
	"-m":                    {kind: fModel},
	"--mmproj":              {kind: fModel},
	"--host":                {kind: fHost},
	"--port":                {kind: fPort},
	"--alias":               {kind: fName},
	"--no-webui":            {kind: fNone},
	"--api-key-file":        {kind: fKeyFile},
	"--cors-origins":        {kind: fChoice, choices: []string{"localhost"}},
	"--no-cors-credentials": {kind: fNone},
	"-np":                   {kind: fInt},
	"-c":                    {kind: fInt},
	"-lv":                   {kind: fInt},
	"--embeddings":          {kind: fNone},
	"-b":                    {kind: fInt},
	"-ub":                   {kind: fInt},
	"--jinja":               {kind: fNone},
	"--no-jinja":            {kind: fNone},
	"-t":                    {kind: fInt},
	"--device":              {kind: fChoice}, // checked by deviceRe
	"-ngl":                  {kind: fChoice}, // a number or all
	"--fit":                 {kind: fChoice, choices: []string{"on", "off"}},
	"--fit-target":          {kind: fInt},
	"--n-cpu-moe":           {kind: fInt},
	"--no-host":             {kind: fNone},
}

// checkArgs checks every option against the allow-list, each at most once, and puts the part's own
// key file in place of the node's. It returns the port the server will listen on.
func (s *Server) checkArgs(args []string, keyFile string) ([]string, int, error) {
	out := make([]string, 0, len(args))
	seen := map[string]bool{}
	port, host, model := 0, false, false
	for i := 0; i < len(args); i++ {
		name := args[i]
		spec, ok := flags[name]
		if !ok {
			return nil, 0, fmt.Errorf("option %q is not allowed", name)
		}
		if seen[name] {
			return nil, 0, fmt.Errorf("option %q twice", name)
		}
		seen[name] = true
		out = append(out, name)
		if spec.kind == fNone {
			continue
		}
		if i+1 >= len(args) {
			return nil, 0, fmt.Errorf("option %q needs a value", name)
		}
		i++
		v := args[i]
		switch spec.kind {
		case fInt:
			n, err := strconv.Atoi(v)
			if err != nil || n < 0 || n > 1<<24 {
				return nil, 0, fmt.Errorf("option %q needs a number", name)
			}
		case fModel:
			real, err := inside(v, s.opts.ModelRoots)
			if err != nil {
				return nil, 0, fmt.Errorf("option %q: %w", name, err)
			}
			if fi, err := os.Stat(real); err != nil || !fi.Mode().IsRegular() {
				return nil, 0, fmt.Errorf("option %q: not a regular file", name)
			}
			v, model = real, model || name == "-m"
		case fHost:
			if v != "127.0.0.1" {
				return nil, 0, errors.New("llama-server listens on 127.0.0.1 only")
			}
			host = true
		case fPort:
			n, err := strconv.Atoi(v)
			if err != nil || n < 1024 || n > 65535 {
				return nil, 0, errors.New("option --port needs a port number")
			}
			port = n
		case fKeyFile:
			v = keyFile
		case fName:
			if !nameRe.MatchString(v) {
				return nil, 0, fmt.Errorf("option %q has a value that is not allowed", name)
			}
		case fChoice:
			okv := false
			switch name {
			case "--device":
				okv = deviceRe.MatchString(v)
			case "-ngl":
				n, err := strconv.Atoi(v)
				okv = v == "all" || (err == nil && n >= 0 && n <= 10000)
			default:
				for _, c := range spec.choices {
					okv = okv || v == c
				}
			}
			if !okv {
				return nil, 0, fmt.Errorf("option %q has a value that is not allowed", name)
			}
		}
		out = append(out, v)
	}
	switch {
	case !model:
		return nil, 0, errors.New("-m (the model file) is required")
	case !host || port == 0:
		return nil, 0, errors.New("--host 127.0.0.1 and --port are required")
	case !seen["--api-key-file"]:
		return nil, 0, errors.New("--api-key-file is required")
	}
	return out, port, nil
}

func (s *Server) lookup(w http.ResponseWriter, r *http.Request) *process {
	id, err := strconv.Atoi(r.PathValue("id"))
	s.mu.Lock()
	p := s.procs[id]
	s.mu.Unlock()
	if err != nil || p == nil {
		http.Error(w, "no such process", http.StatusNotFound)
		return nil
	}
	return p
}

// ProcState is GET /proc/{id}?log=<offset>.
type ProcState struct {
	Running bool   `json:"running"`
	Error   string `json:"error,omitempty"`
	RSSMB   int64  `json:"rss_mb"`
	Log     string `json:"log"`
	Next    int64  `json:"next"`
}

func (s *Server) state(w http.ResponseWriter, r *http.Request) {
	p := s.lookup(w, r)
	if p == nil {
		return
	}
	from, _ := strconv.ParseInt(r.URL.Query().Get("log"), 10, 64)
	st := ProcState{Running: true, RSSMB: p.p.RSSMB()}
	select {
	case <-p.p.Done():
		st.Running = false
		if err := p.p.Err(); err != nil {
			st.Error = err.Error()
		} else {
			st.Error = "exited"
		}
		s.mu.Lock()
		delete(s.procs, p.id) // the node has seen the end; the log is read in the same answer
		s.mu.Unlock()
	default:
	}
	st.Log, st.Next = p.out.since(from)
	writeJSON(w, st)
}

func (s *Server) op(w http.ResponseWriter, r *http.Request) {
	p := s.lookup(w, r)
	if p == nil {
		return
	}
	var err error
	switch r.PathValue("op") {
	case "stop":
		var body struct {
			TimeoutMS int `json:"timeout_ms"`
		}
		if derr := decode(r, &body); derr != nil {
			http.Error(w, derr.Error(), http.StatusBadRequest)
			return
		}
		t := time.Duration(min(max(body.TimeoutMS, 0), 20_000)) * time.Millisecond // within the node's 30 s call
		err = p.p.Stop(t)
	case "kill":
		err = p.p.Kill()
	case "suspend":
		err = p.p.Suspend()
	case "resume":
		err = p.p.Resume()
	default:
		http.Error(w, "unknown operation", http.StatusNotFound)
		return
	}
	if err != nil {
		http.Error(w, err.Error(), http.StatusInternalServerError)
		return
	}
	writeJSON(w, map[string]bool{"ok": true})
}

// reset kills every server: a node that starts fresh owns none (its runner starts empty).
func (s *Server) reset(w http.ResponseWriter, _ *http.Request) {
	s.KillAll()
	writeJSON(w, map[string]bool{"ok": true})
}

// KillAll kills every server the part started.
func (s *Server) KillAll() {
	s.mu.Lock()
	ps := make([]*process, 0, len(s.procs))
	for _, p := range s.procs {
		ps = append(ps, p)
	}
	s.procs = map[int]*process{}
	s.mu.Unlock()
	for _, p := range ps {
		_ = p.p.Kill()
	}
}

// relay passes one inference request to a server the part started: only the paths of RelayPaths
// with their method, to 127.0.0.1 and the port of a running process.
func (s *Server) relay(w http.ResponseWriter, r *http.Request) {
	port, err := strconv.Atoi(r.PathValue("port"))
	if err != nil {
		http.Error(w, "bad port", http.StatusBadRequest)
		return
	}
	path := strings.TrimPrefix(r.URL.Path, "/http/"+r.PathValue("port"))
	if m, ok := RelayPaths[path]; !ok || m != r.Method {
		http.Error(w, "forbidden: "+r.Method+" "+path+" is not relayed", http.StatusForbidden)
		return
	}
	s.mu.Lock()
	known := false
	for _, p := range s.procs {
		known = known || p.port == port
	}
	s.mu.Unlock()
	if !known {
		http.Error(w, "no server of this part listens on that port", http.StatusNotFound)
		return
	}
	target := &url.URL{Scheme: "http", Host: "127.0.0.1:" + strconv.Itoa(port)}
	rp := &httputil.ReverseProxy{
		Rewrite: func(pr *httputil.ProxyRequest) {
			pr.Out.URL.Scheme, pr.Out.URL.Host, pr.Out.Host = target.Scheme, target.Host, target.Host
			pr.Out.URL.Path, pr.Out.URL.RawPath, pr.Out.URL.RawQuery = path, "", ""
		},
		Transport:     &http.Transport{Proxy: nil, DisableCompression: true},
		FlushInterval: -1, // streamed answers (SSE) go through at once
	}
	rp.ServeHTTP(w, r)
}

func (s *Server) refuse(w http.ResponseWriter, what string, err error) {
	s.log.Warn("refused", "request", what, "reason", err.Error())
	http.Error(w, "forbidden: "+err.Error(), http.StatusForbidden)
}

func decode(r *http.Request, v any) error {
	dec := json.NewDecoder(io.LimitReader(r.Body, 64<<10))
	dec.DisallowUnknownFields()
	if err := dec.Decode(v); err != nil {
		return fmt.Errorf("bad request body: %w", err)
	}
	return nil
}

func writeJSON(w http.ResponseWriter, v any) {
	w.Header().Set("Content-Type", "application/json")
	_ = json.NewEncoder(w).Encode(v)
}

// logBuffer keeps the last logKeep bytes of a server's output and the total written.
type logBuffer struct {
	mu    sync.Mutex
	buf   []byte
	total int64
}

func (b *logBuffer) Write(p []byte) (int, error) {
	b.mu.Lock()
	defer b.mu.Unlock()
	b.buf = append(b.buf, p...)
	if over := len(b.buf) - logKeep; over > 0 {
		b.buf = b.buf[over:]
	}
	b.total += int64(len(p))
	return len(p), nil
}

// since returns what was written from offset on (as far as it is still kept) and the new offset.
func (b *logBuffer) since(from int64) (string, int64) {
	b.mu.Lock()
	defer b.mu.Unlock()
	start := b.total - int64(len(b.buf))
	from = max(from, start)
	if from >= b.total {
		return "", b.total
	}
	return string(b.buf[from-start:]), b.total
}

// Serve runs the part on listen (unix:///path, 0660 for socketGroup) until ctx ends; it kills its
// servers when it stops.
func Serve(ctx context.Context, listen string, socketGroup int, s *Server) error {
	ln, err := restartproxy.ListenShared(listen, socketGroup)
	if err != nil {
		return err
	}
	defer s.KillAll()
	return restartproxy.ServeOn(ctx, ln, s.Handler())
}
