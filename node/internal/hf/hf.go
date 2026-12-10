// Package hf downloads files from Hugging Face (GGUF models, voice models):
// resumable (HTTP Range on a .part file) and verified against the SHA-256 that
// Hugging Face publishes for LFS files, or, for a small file kept in git itself
// (a Piper voice's .onnx.json), against its git blob id when the caller allows it.
//
// UNVERIFIED against the real huggingface.co (the development sandbox cannot
// reach it); tests run against an httptest server that mimics the two
// endpoints used:
//
//	POST {base}/api/models/{repo}/paths-info/{revision}  (form: paths=<file>)
//	     -> [{"type":"file","path":..,"size":..,"lfs":{"oid":"<sha256>","size":..}}]
//	GET  {base}/{repo}/resolve/{revision}/{file}          (302 to the CDN, Range supported)
package hf

import (
	"context"
	"crypto/sha1" //nolint:gosec // git blob ids are SHA-1; only for small files kept in git
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"hash"
	"io"
	"net/http"
	"net/url"
	"os"
	"regexp"
	"strconv"
	"strings"
	"sync/atomic"
	"time"
)

// DefaultBaseURL is the Hugging Face hub.
const DefaultBaseURL = "https://huggingface.co"

var (
	repoRe     = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9._-]{0,95}/[A-Za-z0-9][A-Za-z0-9._-]{0,95}$`)
	pathRe     = regexp.MustCompile(`^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*$`)
	revisionRe = regexp.MustCompile(`^[A-Za-z0-9._-]{1,100}$`)
	splitRe    = regexp.MustCompile(`-(\d{5})-of-(\d{5})\.gguf$`)
	sha256Re   = regexp.MustCompile(`^[0-9a-f]{64}$`)
	sha1Re     = regexp.MustCompile(`^[0-9a-f]{40}$`)
)

// MaxGitFileBytes is the largest file that may be verified by its git blob id (AllowGitBlob).
const MaxGitFileBytes = 1 << 20

// Source identifies one file on Hugging Face.
type Source struct {
	Repo     string
	File     string
	Revision string // default "main"
	// AllowGitBlob lets a file that is not in LFS be verified by its git blob id (SHA-1 of
	// "blob <size>\x00" + content) instead of a SHA-256, for files up to MaxGitFileBytes.
	// Never set from the wire: a caller sets it for the small config files it knows.
	AllowGitBlob bool
}

// Validate checks the source for safe, supported values of a GGUF model.
func (s *Source) Validate() error {
	if err := s.ValidateFile(".gguf"); err != nil {
		return err
	}
	if m := splitRe.FindStringSubmatch(s.File); m != nil {
		n, _ := strconv.Atoi(m[2])
		switch {
		case m[1] != "00001":
			return fmt.Errorf("file %q is a later part of a split GGUF; name the first part (-00001-of-%s.gguf)", s.File, m[2])
		case n < 2 || n > MaxSplitParts:
			return fmt.Errorf("file %q: a split GGUF must have 2..%d parts", s.File, MaxSplitParts)
		}
	}
	return nil
}

// MaxSplitParts is the most parts a split GGUF download may have.
const MaxSplitParts = 64

// SplitParts lists the files of a split GGUF named by its first part
// (model-00001-of-00003.gguf -> model-00001-of-00003.gguf, model-00002-of-00003.gguf, …);
// nil for a file that is not the first part of a split GGUF.
func SplitParts(file string) []string {
	m := splitRe.FindStringSubmatch(file)
	if m == nil || m[1] != "00001" {
		return nil
	}
	n, _ := strconv.Atoi(m[2])
	if n < 2 || n > MaxSplitParts {
		return nil
	}
	prefix := file[:len(file)-len(m[0])]
	out := make([]string, n)
	for i := range out {
		out[i] = fmt.Sprintf("%s-%05d-of-%s.gguf", prefix, i+1, m[2])
	}
	return out
}

// ValidateFile checks repo, revision and that the file is a path inside the repo ending in
// one of exts (lower case, e.g. ".bin").
func (s *Source) ValidateFile(exts ...string) error {
	if s.Revision == "" {
		s.Revision = "main"
	}
	switch {
	case !repoRe.MatchString(s.Repo):
		return fmt.Errorf("repo %q must look like owner/name", s.Repo)
	case !pathRe.MatchString(s.File) || strings.Contains(s.File, ".."):
		return fmt.Errorf("file %q must be a path inside the repo", s.File)
	case !hasExt(s.File, exts):
		return fmt.Errorf("file %q must be a %s file", s.File, strings.Join(exts, " or "))
	case !revisionRe.MatchString(s.Revision):
		return fmt.Errorf("revision %q is invalid", s.Revision)
	}
	return nil
}

func hasExt(file string, exts []string) bool {
	for _, e := range exts {
		if len(file) > len(e) && strings.HasSuffix(file, e) {
			return true
		}
	}
	return false
}

// FileInfo is what Hugging Face reports about a file. Exactly one of SHA256 (LFS) and
// GitSHA1 (a small file kept in git, only with Source.AllowGitBlob) is set.
type FileInfo struct {
	Size    int64
	SHA256  string
	GitSHA1 string
}

// Progress is called with downloaded and total bytes.
type Progress func(done, total int64)

// Client talks to Hugging Face.
type Client struct {
	BaseURL string
	HTTP    *http.Client
	// Token is an optional access token (gated repos); read from HF_TOKEN by callers.
	Token string
	// Stall decides when a download that crawls or stands still is dropped and resumed on a
	// fresh connection; the zero value means DefaultStall.
	Stall StallPolicy
}

// StallPolicy is the floor below which a running download is dropped and resumed with a Range
// request on a new connection (a slow CDN edge or a dead connection that never errors).
type StallPolicy struct {
	MinBytesPerSec int64         // average over Window below this is a stall
	Window         time.Duration // how long the average is taken over
	NoByte         time.Duration // no byte at all for this long is a stall
	Tries          int           // fresh connections after the first (stalls and read errors)
	Backoff        time.Duration // wait before the first retry; doubles each time
}

// DefaultStall drops a connection under 256 KiB/s over 2 minutes or no byte for 60 s, then up to 5 fresh
// connections, waiting 5 s, 10 s, 20 s ... in between.
var DefaultStall = StallPolicy{
	MinBytesPerSec: 256 << 10,
	Window:         2 * time.Minute,
	NoByte:         60 * time.Second,
	Tries:          5,
	Backoff:        5 * time.Second,
}

func (c *Client) stall() StallPolicy {
	if c.Stall == (StallPolicy{}) {
		return DefaultStall
	}
	return c.Stall
}

// ErrStalled reports a connection that was dropped because it was too slow or stood still.
var ErrStalled = errors.New("download stalled")

// errResumable marks an error after which the download can go on from the .part file.
type errResumable struct{ err error }

func (e errResumable) Error() string { return e.err.Error() + " (resumable)" }
func (e errResumable) Unwrap() error { return e.err }

func (c *Client) base() string {
	if c.BaseURL == "" {
		return DefaultBaseURL
	}
	return strings.TrimRight(c.BaseURL, "/")
}

func (c *Client) http() *http.Client {
	if c.HTTP != nil {
		return c.HTTP
	}
	return http.DefaultClient
}

func (c *Client) auth(r *http.Request) {
	if c.Token != "" {
		r.Header.Set("Authorization", "Bearer "+c.Token)
	}
	r.Header.Set("User-Agent", "topcoat-node")
}

// Info fetches size and SHA-256 of an LFS file.
func (c *Client) Info(ctx context.Context, src Source) (FileInfo, error) {
	u := fmt.Sprintf("%s/api/models/%s/paths-info/%s", c.base(), src.Repo, url.PathEscape(src.Revision))
	form := url.Values{"paths": {src.File}}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, u, strings.NewReader(form.Encode()))
	if err != nil {
		return FileInfo{}, err
	}
	req.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	c.auth(req)
	resp, err := c.http().Do(req)
	if err != nil {
		return FileInfo{}, fmt.Errorf("hugging face metadata: %w", err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return FileInfo{}, fmt.Errorf("hugging face metadata for %s: HTTP %d (repo, revision or access wrong?)", src.Repo, resp.StatusCode)
	}
	var entries []struct {
		Type string `json:"type"`
		Path string `json:"path"`
		OID  string `json:"oid"`
		Size int64  `json:"size"`
		LFS  *struct {
			OID  string `json:"oid"`
			Size int64  `json:"size"`
		} `json:"lfs"`
	}
	if err := json.NewDecoder(io.LimitReader(resp.Body, 1<<20)).Decode(&entries); err != nil {
		return FileInfo{}, fmt.Errorf("hugging face metadata: %w", err)
	}
	for _, e := range entries {
		if e.Path != src.File {
			continue
		}
		if e.LFS != nil && sha256Re.MatchString(e.LFS.OID) {
			return FileInfo{Size: e.LFS.Size, SHA256: e.LFS.OID}, nil
		}
		if e.LFS == nil && src.AllowGitBlob && sha1Re.MatchString(e.OID) && e.Size >= 0 && e.Size <= MaxGitFileBytes {
			return FileInfo{Size: e.Size, GitSHA1: e.OID}, nil
		}
		return FileInfo{}, fmt.Errorf("%s has no SHA-256 (not an LFS file); refusing to download unverified", src.File)
	}
	return FileInfo{}, fmt.Errorf("file %s not found in %s@%s", src.File, src.Repo, src.Revision)
}

// ErrChecksum reports a SHA-256 mismatch after the download.
var ErrChecksum = errors.New("SHA-256 mismatch")

// ErrTooLarge reports a response body longer than the size the file's metadata declared.
var ErrTooLarge = errors.New("more data than the declared size")

// Download fetches src into dest (via dest+".part"), resuming a previous
// partial download, and verifies the SHA-256. progress is throttled by the
// caller.
// The caller validates src (Validate or ValidateFile); Download checks repo, path and
// revision again.
func (c *Client) Download(ctx context.Context, src Source, dest string, progress Progress) (FileInfo, error) {
	if err := src.ValidateFile(""); err != nil {
		return FileInfo{}, err
	}
	info, err := c.Info(ctx, src)
	if err != nil {
		return FileInfo{}, err
	}
	part := dest + ".part"
	h, want := newHash(info)
	var have int64
	if f, err := os.Open(part); err == nil {
		have, err = io.Copy(h, f)
		_ = f.Close()
		if err != nil {
			return info, err
		}
	}
	if have > info.Size {
		_ = os.Remove(part)
		h, _ = newHash(info)
		have = 0
	}
	if have < info.Size {
		if err := c.fetchRetrying(ctx, src, part, &have, &h, info, progress); err != nil {
			return info, err
		}
	}
	if got := hex.EncodeToString(h.Sum(nil)); got != want {
		_ = os.Remove(part)
		return info, fmt.Errorf("%w for %s (got %s, expected %s); partial file removed", ErrChecksum, src.File, got, want)
	}
	// group-readable: the model-runner part (#845) reads the models volume through the node's group
	if err := os.Chmod(part, 0o640); err != nil { //nolint:gosec // the node's group only (#845), never others
		return info, err
	}
	if err := os.Rename(part, dest); err != nil {
		return info, err
	}
	if progress != nil {
		progress(info.Size, info.Size)
	}
	return info, nil
}

// newHash returns the hash the file is verified with and the expected hex digest. A git blob
// id hashes a "blob <size>\x00" header before the content.
func newHash(info FileInfo) (hash.Hash, string) {
	if info.SHA256 != "" {
		return sha256.New(), info.SHA256
	}
	h := sha1.New() //nolint:gosec // git blob id, see Source.AllowGitBlob
	fmt.Fprintf(h, "blob %d\x00", info.Size)
	return h, info.GitSHA1
}

// fetchRetrying runs fetch and, after a stall or a read error, resumes on a fresh connection
// with a Range request, a few times with a growing pause. A cancelled ctx ends it at once; the
// .part file stays for a later resume either way.
func (c *Client) fetchRetrying(ctx context.Context, src Source, part string, have *int64, h *hash.Hash, info FileInfo, progress Progress) error {
	pol := c.stall()
	wait := pol.Backoff
	for try := 0; ; try++ {
		err := c.fetch(ctx, src, part, have, h, info, progress, pol)
		var res errResumable
		if err == nil || ctx.Err() != nil || !errors.As(err, &res) || try >= pol.Tries {
			if err != nil && ctx.Err() != nil {
				return fmt.Errorf("download %s: %w (resumable)", src.File, context.Cause(ctx))
			}
			return err
		}
		t := time.NewTimer(wait)
		select {
		case <-ctx.Done():
			t.Stop()
			return fmt.Errorf("download %s: %w (resumable)", src.File, context.Cause(ctx))
		case <-t.C:
		}
		wait *= 2
	}
}

// watch cancels the attempt (cause ErrStalled) when no byte came for pol.NoByte, or when fewer
// than pol.MinBytesPerSec arrived on average over a whole pol.Window. It returns when ctx ends.
func watch(ctx context.Context, cancel context.CancelCauseFunc, got *atomic.Int64, pol StallPolicy) {
	tick := min(pol.NoByte, pol.Window) / 8
	if tick <= 0 {
		tick = time.Second
	}
	t := time.NewTicker(tick)
	defer t.Stop()
	start := time.Now()
	lastByte, lastSeen := start, got.Load()
	winStart, winBytes := start, lastSeen
	for {
		select {
		case <-ctx.Done():
			return
		case now := <-t.C:
			n := got.Load()
			if n != lastSeen {
				lastByte, lastSeen = now, n
			}
			if pol.NoByte > 0 && now.Sub(lastByte) >= pol.NoByte {
				cancel(fmt.Errorf("%w: no data for %s", ErrStalled, pol.NoByte))
				return
			}
			if el := now.Sub(winStart); pol.Window > 0 && el >= pol.Window {
				rate := float64(n-winBytes) / el.Seconds()
				if rate < float64(pol.MinBytesPerSec) {
					cancel(fmt.Errorf("%w: %.0f KiB/s over %s, below %d KiB/s", ErrStalled, rate/1024, pol.Window, pol.MinBytesPerSec/1024))
					return
				}
				winStart, winBytes = now, n
			}
		}
	}
}

func (c *Client) fetch(parent context.Context, src Source, part string, have *int64, h *hash.Hash, info FileInfo, progress Progress, pol StallPolicy) error {
	size := info.Size
	ctx, cancel := context.WithCancelCause(parent)
	defer cancel(nil)
	var got atomic.Int64
	go watch(ctx, cancel, &got, pol)
	stalled := func(err error) error {
		if cause := context.Cause(ctx); parent.Err() == nil && errors.Is(cause, ErrStalled) {
			return errResumable{fmt.Errorf("download %s: %w", src.File, cause)}
		}
		return err
	}
	u := fmt.Sprintf("%s/%s/resolve/%s/%s", c.base(), src.Repo, url.PathEscape(src.Revision), src.File)
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, u, nil)
	if err != nil {
		return err
	}
	c.auth(req)
	if *have > 0 {
		req.Header.Set("Range", "bytes="+strconv.FormatInt(*have, 10)+"-")
	}
	resp, err := c.http().Do(req)
	if err != nil {
		return stalled(errResumable{fmt.Errorf("download %s: %w", src.File, err)})
	}
	defer resp.Body.Close()
	flags := os.O_CREATE | os.O_WRONLY
	switch {
	case resp.StatusCode == http.StatusPartialContent && *have > 0:
		flags |= os.O_APPEND
	case resp.StatusCode == http.StatusOK:
		// Server ignored the range: start over.
		flags |= os.O_TRUNC
		*h, _ = newHash(info)
		*have = 0
	case resp.StatusCode >= 500 || resp.StatusCode == http.StatusTooManyRequests:
		// a busy or broken edge: another connection may land elsewhere
		return errResumable{fmt.Errorf("download %s: HTTP %d", src.File, resp.StatusCode)}
	default:
		return fmt.Errorf("download %s: HTTP %d", src.File, resp.StatusCode)
	}
	f, err := os.OpenFile(part, flags, 0o600)
	if err != nil {
		return err
	}
	defer f.Close()
	// Read at most one byte past the declared size, so an endpoint that sends more can't fill
	// the drive before the checksum is compared.
	body := io.LimitReader(resp.Body, size-*have+1)
	buf := make([]byte, 1<<20)
	for {
		n, rerr := body.Read(buf)
		if n > 0 {
			if _, err := f.Write(buf[:n]); err != nil {
				return err
			}
			_, _ = (*h).Write(buf[:n])
			*have += int64(n)
			got.Add(int64(n))
			if *have > size {
				_ = f.Close()
				_ = os.Remove(part)
				return fmt.Errorf("download %s: %w (%d bytes); partial file removed", src.File, ErrTooLarge, size)
			}
			if progress != nil {
				progress(*have, size)
			}
		}
		if errors.Is(rerr, io.EOF) {
			break
		}
		if rerr != nil {
			return stalled(errResumable{fmt.Errorf("download %s: %w", src.File, rerr)})
		}
	}
	return f.Close()
}

// Throttle wraps p so that it is called at most every interval, plus always
// for the final call (done == total).
func Throttle(p Progress, interval time.Duration, now func() time.Time) Progress {
	var last time.Time
	return func(done, total int64) {
		t := now()
		if done < total && !last.IsZero() && t.Sub(last) < interval {
			return
		}
		last = t
		p(done, total)
	}
}
