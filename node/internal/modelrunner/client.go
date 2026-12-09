package modelrunner

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"strconv"
	"strings"
	"sync"
	"time"

	"topcoat/node/internal/proc"
	"topcoat/node/internal/providers/sysinfo"
)

// Client is the node's side of the model-runner part: it starts llama-server there and reaches it
// through the part's socket. The llama.cpp runner uses its Starter, FreePort and HTTP clients in
// place of local processes and loopback ports ("remote mode").
type Client struct {
	path string
	http *http.Client
	// PollInterval is how often a started process is asked for its state and log (default 250 ms).
	PollInterval time.Duration
}

// NewClient returns a client for the part listening on socket (unix:///path).
func NewClient(socket string) (*Client, error) {
	u, err := url.Parse(socket)
	if err != nil || u.Scheme != "unix" || u.Path == "" || u.Host != "" {
		return nil, fmt.Errorf("runner.part %q is not a unix:///path socket", socket)
	}
	c := &Client{path: u.Path, PollInterval: 250 * time.Millisecond}
	c.http = &http.Client{Transport: c.transport(0)}
	return c, nil
}

func (c *Client) transport(header time.Duration) *http.Transport {
	return &http.Transport{
		Proxy: nil,
		DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
			var d net.Dialer
			return d.DialContext(ctx, "unix", c.path)
		},
		MaxIdleConnsPerHost:   4,
		IdleConnTimeout:       90 * time.Second,
		ResponseHeaderTimeout: header,
	}
}

func (c *Client) call(ctx context.Context, method, path string, in, out any) error {
	var body io.Reader
	if in != nil {
		raw, err := json.Marshal(in)
		if err != nil {
			return err
		}
		body = bytes.NewReader(raw)
	}
	ctx, cancel := context.WithTimeout(ctx, 30*time.Second)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, method, "http://model-runner"+path, body)
	if err != nil {
		return err
	}
	if in != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	resp, err := c.http.Do(req)
	if err != nil {
		return fmt.Errorf("model runner part: %w", err)
	}
	defer func() { _ = resp.Body.Close() }()
	raw, _ := io.ReadAll(io.LimitReader(resp.Body, 1<<20))
	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("model runner part: %s %s: %s", method, path, strings.TrimSpace(string(raw)))
	}
	if out != nil {
		return json.Unmarshal(raw, out)
	}
	return nil
}

// Reset kills every server the part runs: the node's runner starts with none.
func (c *Client) Reset(ctx context.Context) error {
	return c.call(ctx, http.MethodPost, "/reset", struct{}{}, nil)
}

// FreePort asks the part for a free port in its own network namespace.
func (c *Client) FreePort() (int, error) {
	var out struct {
		Port int `json:"port"`
	}
	if err := c.call(context.Background(), http.MethodPost, "/port", struct{}{}, &out); err != nil {
		return 0, err
	}
	return out.Port, nil
}

// Status is the part's memory limit and use.
func (c *Client) Status(ctx context.Context) (Status, error) {
	var st Status
	err := c.call(ctx, http.MethodGet, "/status", nil, &st)
	return st, err
}

// HTTPClient reaches the servers of the part: a request to http://127.0.0.1:<port>/<path> goes to
// the part's relay instead. header bounds the wait for the answer's headers (0 = none).
func (c *Client) HTTPClient(timeout, header time.Duration) *http.Client {
	return &http.Client{Timeout: timeout, Transport: relay{inner: c.transport(header)}}
}

type relay struct{ inner http.RoundTripper }

func (r relay) RoundTrip(req *http.Request) (*http.Response, error) {
	host, port, err := net.SplitHostPort(req.URL.Host)
	if err != nil || host != "127.0.0.1" {
		return nil, fmt.Errorf("model runner part: only 127.0.0.1 servers are relayed, not %q", req.URL.Host)
	}
	out := req.Clone(req.Context())
	out.URL = &url.URL{Scheme: "http", Host: "model-runner", Path: "/http/" + port + req.URL.Path}
	out.Host = "model-runner"
	return r.inner.RoundTrip(out)
}

// Starter starts llama-server in the part. The API key file the node wrote is read here and its
// key sent along: the part cannot read the node's data folder.
func (c *Client) Starter() proc.Starter {
	return func(ctx context.Context, bin string, args []string, _ string, out io.Writer) (proc.Process, error) {
		key := ""
		for i, a := range args {
			if a == "--api-key-file" && i+1 < len(args) {
				raw, err := os.ReadFile(args[i+1])
				if err != nil {
					return nil, err
				}
				key = strings.TrimSpace(string(raw))
			}
		}
		var res struct {
			ID  int `json:"id"`
			PID int `json:"pid"`
		}
		if err := c.call(ctx, http.MethodPost, "/start", StartRequest{Bin: bin, Args: args, Key: key}, &res); err != nil {
			return nil, err
		}
		p := &remote{c: c, id: res.ID, pid: res.PID, out: out, done: make(chan struct{})}
		go p.watch()
		return p, nil
	}
}

// remote is a llama-server process in the part.
type remote struct {
	c    *Client
	id   int
	pid  int
	out  io.Writer
	done chan struct{}

	pollMu sync.Mutex // one poll at a time; guards next and failed
	next   int64
	failed int

	mu  sync.Mutex
	err error
	rss int64
}

// failAfter is how many polls in a row may fail before the process counts as gone (the part
// stopped or was replaced).
const failAfter = 20

func (p *remote) watch() {
	tick := time.NewTicker(p.c.PollInterval)
	defer tick.Stop()
	for range tick.C {
		if p.poll() {
			return
		}
	}
}

// Sync reads the output the part holds now: the runner parses the log right after the server is
// ready, and the poll loop may be a tick behind.
func (p *remote) Sync() { p.poll() }

// poll asks the part once; true when the process is gone.
func (p *remote) poll() bool {
	p.pollMu.Lock()
	defer p.pollMu.Unlock()
	select {
	case <-p.done:
		return true
	default:
	}
	var st ProcState
	err := p.c.call(context.Background(), http.MethodGet, "/proc/"+strconv.Itoa(p.id)+"?log="+strconv.FormatInt(p.next, 10), nil, &st)
	if err != nil {
		p.failed++
		if p.failed >= failAfter {
			p.finish(fmt.Errorf("the model runner part no longer answers: %w", err))
			return true
		}
		return false
	}
	p.failed = 0
	if st.Log != "" && p.out != nil {
		_, _ = io.WriteString(p.out, st.Log)
	}
	p.next = st.Next
	p.mu.Lock()
	p.rss = st.RSSMB
	p.mu.Unlock()
	if !st.Running {
		p.finish(errors.New(st.Error))
		return true
	}
	return false
}

func (p *remote) finish(err error) {
	p.mu.Lock()
	p.err = err
	p.mu.Unlock()
	close(p.done)
}

func (p *remote) PID() int              { return p.pid }
func (p *remote) Done() <-chan struct{} { return p.done }
func (p *remote) Err() error {
	select {
	case <-p.done:
		p.mu.Lock()
		defer p.mu.Unlock()
		return p.err
	default:
		return nil
	}
}

func (p *remote) RSSMB() int64 {
	p.mu.Lock()
	defer p.mu.Unlock()
	return p.rss
}

func (p *remote) op(name string, body any) error {
	select {
	case <-p.done:
		return nil
	default:
	}
	return p.c.call(context.Background(), http.MethodPost, "/proc/"+strconv.Itoa(p.id)+"/"+name, body, nil)
}

func (p *remote) Stop(timeout time.Duration) error {
	if err := p.op("stop", map[string]int{"timeout_ms": int(timeout / time.Millisecond)}); err != nil {
		return err
	}
	select {
	case <-p.done:
	case <-time.After(timeout + 5*time.Second):
		return errors.New("llama-server in the model runner part did not stop")
	}
	return nil
}

func (p *remote) Kill() error    { return p.op("kill", struct{}{}) }
func (p *remote) Suspend() error { return p.op("suspend", struct{}{}) }
func (p *remote) Resume() error  { return p.op("resume", struct{}{}) }

// SysInfo reports the part's memory limit and use as the machine's RAM: the memory guard and the
// fill sizing must plan with what the part's container may use. Everything else comes from inner.
type SysInfo struct {
	Inner sysinfo.Provider
	C     *Client
}

// Info implements sysinfo.Provider.
func (s SysInfo) Info(ctx context.Context) (sysinfo.Info, error) {
	info, err := s.Inner.Info(ctx)
	st, serr := s.C.Status(ctx)
	if serr != nil {
		return info, errors.Join(err, serr)
	}
	if st.MemoryLimitMB > 0 {
		info.RAMTotalMB, info.RAMUsedMB = st.MemoryLimitMB, st.MemoryUsedMB
	}
	return info, err
}
