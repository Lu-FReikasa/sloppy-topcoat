package hf

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"testing"
	"time"
)

type fakeHub struct {
	content  []byte
	sha      string
	cutAt    int  // first GET stops after this many bytes (0 = no cut)
	noRange  bool // ignore Range headers
	extra    int  // bytes sent after the content (a body longer than the declared size)
	gets     int
	ranges   []string
	noLFS    bool
	metaCode int
	// hang: these GETs (1-based) send cutAt bytes and then nothing until the client goes;
	// trickle: these GETs send one byte every 5 ms after cutAt
	hang, trickle map[int]bool
}

func (f *fakeHub) handler(t *testing.T) http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("POST /api/models/org/repo/paths-info/main", func(w http.ResponseWriter, r *http.Request) {
		if f.metaCode != 0 {
			w.WriteHeader(f.metaCode)
			return
		}
		_ = r.ParseForm()
		p := r.PostForm.Get("paths")
		lfs := fmt.Sprintf(`,"lfs":{"oid":%q,"size":%d,"pointerSize":134}`, f.sha, len(f.content))
		if f.noLFS {
			lfs = ""
		}
		fmt.Fprintf(w, `[{"type":"file","oid":"abc","size":%d,"path":%q%s}]`, len(f.content), p, lfs)
	})
	mux.HandleFunc("GET /org/repo/resolve/main/sub/model.gguf", func(w http.ResponseWriter, r *http.Request) {
		http.Redirect(w, r, "/cdn/model.gguf", http.StatusFound)
	})
	mux.HandleFunc("GET /cdn/model.gguf", func(w http.ResponseWriter, r *http.Request) {
		f.gets++
		f.ranges = append(f.ranges, r.Header.Get("Range"))
		start := 0
		if rg := r.Header.Get("Range"); rg != "" && !f.noRange {
			start, _ = strconv.Atoi(strings.TrimSuffix(strings.TrimPrefix(rg, "bytes="), "-"))
			w.Header().Set("Content-Range", fmt.Sprintf("bytes %d-%d/%d", start, len(f.content)-1, len(f.content)))
			w.WriteHeader(http.StatusPartialContent)
		}
		body := f.content[start:]
		if f.hang[f.gets] || f.trickle[f.gets] {
			w.Header().Set("Content-Length", strconv.Itoa(len(body)))
			_, _ = w.Write(body[:f.cutAt])
			w.(http.Flusher).Flush()
			for i := f.cutAt; f.trickle[f.gets] && i < len(body); i++ {
				select {
				case <-r.Context().Done():
					return
				case <-time.After(5 * time.Millisecond):
				}
				_, _ = w.Write(body[i : i+1])
				w.(http.Flusher).Flush()
			}
			<-r.Context().Done()
			return
		}
		if f.gets == 1 && f.cutAt > 0 {
			w.Header().Set("Content-Length", strconv.Itoa(len(body)))
			_, _ = w.Write(body[:f.cutAt])
			// Abort the connection mid-body.
			if hj, ok := w.(http.Hijacker); ok {
				c, _, _ := hj.Hijack()
				_ = c.Close()
			}
			return
		}
		_, _ = w.Write(body)
		if f.extra > 0 {
			_, _ = w.Write(make([]byte, f.extra))
		}
	})
	return mux
}

func newHub(t *testing.T, content []byte) (*fakeHub, *Client) {
	t.Helper()
	s := sha256.Sum256(content)
	f := &fakeHub{content: content, sha: hex.EncodeToString(s[:])}
	srv := httptest.NewServer(f.handler(t))
	t.Cleanup(srv.Close)
	return f, &Client{BaseURL: srv.URL, HTTP: srv.Client()}
}

var src = Source{Repo: "org/repo", File: "sub/model.gguf"}

func TestDownloadResumesAndVerifies(t *testing.T) {
	content := []byte(strings.Repeat("gguf-data-", 50000))
	f, c := newHub(t, content)
	f.cutAt = 12345
	c.Stall = StallPolicy{MinBytesPerSec: 1, Window: time.Hour, NoByte: time.Hour, Tries: 0}
	dest := filepath.Join(t.TempDir(), "m.gguf")

	_, err := c.Download(context.Background(), src, dest, nil)
	if err == nil || !strings.Contains(err.Error(), "(resumable)") {
		t.Fatalf("expected interrupted download to fail resumable, got %v", err)
	}
	if st, err := os.Stat(dest + ".part"); err != nil || st.Size() != 12345 {
		t.Fatalf("part file: %v", err)
	}
	var last [2]int64
	info, err := c.Download(context.Background(), src, dest, func(d, total int64) { last = [2]int64{d, total} })
	if err != nil {
		t.Fatal(err)
	}
	if f.ranges[1] != "bytes=12345-" {
		t.Fatalf("ranges %v", f.ranges)
	}
	if info.Size != int64(len(content)) || last != [2]int64{info.Size, info.Size} {
		t.Fatalf("info %+v progress %v", info, last)
	}
	b, _ := os.ReadFile(dest)
	if string(b) != string(content) {
		t.Fatal("content differs")
	}
	if _, err := os.Stat(dest + ".part"); !os.IsNotExist(err) {
		t.Fatal("part file left")
	}
	// the model-runner part (#845) reads the models volume through the node's group, nobody else
	if st, err := os.Stat(dest); runtime.GOOS != "windows" && (err != nil || st.Mode().Perm() != 0o640) {
		t.Fatalf("mode of the finished model: %v %v", st.Mode(), err)
	}
}

// fastStall is a stall policy for tests: tenths of a second instead of minutes. It must still
// let a healthy connection through on a slow CI runner (Windows) that pauses for a while before
// the first byte or between writes; 1 MiB/s over 150 ms and 80 ms without a byte made the
// resumed connection stall again there (3 GETs, ledger #586). The trickle (about 200 bytes/s)
// and the hang stay far below these limits.
func fastStall(tries int) StallPolicy {
	return StallPolicy{MinBytesPerSec: 16 << 10, Window: 300 * time.Millisecond, NoByte: 400 * time.Millisecond, Tries: tries, Backoff: time.Millisecond}
}

func TestDownloadResumesOnAFreshConnection(t *testing.T) {
	content := []byte(strings.Repeat("gguf-data-", 50000))
	for name, set := range map[string]func(f *fakeHub){
		"cut":     func(f *fakeHub) {},
		"no byte": func(f *fakeHub) { f.hang = map[int]bool{1: true} },
		"slow":    func(f *fakeHub) { f.trickle = map[int]bool{1: true} },
	} {
		t.Run(name, func(t *testing.T) {
			f, c := newHub(t, content)
			f.cutAt = 12345
			set(f)
			c.Stall = fastStall(2)
			dest := filepath.Join(t.TempDir(), "m.gguf")
			if _, err := c.Download(context.Background(), src, dest, nil); err != nil {
				t.Fatal(err)
			}
			if f.gets != 2 || f.ranges[0] != "" || !strings.HasPrefix(f.ranges[1], "bytes=") {
				t.Fatalf("gets %d ranges %v", f.gets, f.ranges)
			}
			if b, _ := os.ReadFile(dest); string(b) != string(content) {
				t.Fatal("content differs")
			}
		})
	}
}

func TestDownloadGivesUpResumable(t *testing.T) {
	content := []byte(strings.Repeat("z", 100000))
	f, c := newHub(t, content)
	f.cutAt = 1000
	f.hang = map[int]bool{1: true, 2: true, 3: true}
	c.Stall = fastStall(1)
	dest := filepath.Join(t.TempDir(), "m.gguf")
	_, err := c.Download(context.Background(), src, dest, nil)
	if !errors.Is(err, ErrStalled) || !strings.Contains(err.Error(), "(resumable)") {
		t.Fatalf("got %v", err)
	}
	if f.gets != 2 {
		t.Fatalf("gets %d, want 1 + 1 retry", f.gets)
	}
	if st, err := os.Stat(dest + ".part"); err != nil || st.Size() != 2000 {
		t.Fatalf("part file kept with both attempts' bytes: %v %v", st, err)
	}
}

func TestDownloadCancelKeepsPart(t *testing.T) {
	content := []byte(strings.Repeat("c", 100000))
	f, c := newHub(t, content)
	f.cutAt = 777
	f.hang = map[int]bool{1: true}
	c.Stall = StallPolicy{MinBytesPerSec: 1, Window: time.Hour, NoByte: time.Hour, Tries: 3, Backoff: time.Hour}
	dest := filepath.Join(t.TempDir(), "m.gguf")
	stop := errors.New("cancelled by the person")
	ctx, cancel := context.WithCancelCause(context.Background())
	time.AfterFunc(100*time.Millisecond, func() { cancel(stop) })
	start := time.Now()
	_, err := c.Download(ctx, src, dest, nil)
	if !errors.Is(err, stop) || time.Since(start) > 5*time.Second {
		t.Fatalf("got %v after %s", err, time.Since(start))
	}
	if st, err := os.Stat(dest + ".part"); err != nil || st.Size() != 777 {
		t.Fatalf("part file: %v %v", st, err)
	}
}

func TestDownloadRestartsWhenRangeIgnored(t *testing.T) {
	content := []byte(strings.Repeat("x", 100000))
	f, c := newHub(t, content)
	f.noRange = true
	dest := filepath.Join(t.TempDir(), "m.gguf")
	if err := os.WriteFile(dest+".part", content[:500], 0o644); err != nil {
		t.Fatal(err)
	}
	if _, err := c.Download(context.Background(), src, dest, nil); err != nil {
		t.Fatal(err)
	}
	b, _ := os.ReadFile(dest)
	if len(b) != len(content) {
		t.Fatalf("size %d", len(b))
	}
}

func TestDownloadChecksumMismatch(t *testing.T) {
	f, c := newHub(t, []byte("real content"))
	f.sha = strings.Repeat("0", 64)
	dest := filepath.Join(t.TempDir(), "m.gguf")
	_, err := c.Download(context.Background(), src, dest, nil)
	if !errors.Is(err, ErrChecksum) {
		t.Fatalf("got %v", err)
	}
	for _, p := range []string{dest, dest + ".part"} {
		if _, err := os.Stat(p); !os.IsNotExist(err) {
			t.Fatalf("%s exists", p)
		}
	}
}

func TestDownloadStopsAtTheDeclaredSize(t *testing.T) {
	content := []byte(strings.Repeat("y", 3000))
	for _, resume := range []bool{false, true} {
		t.Run(fmt.Sprintf("resume=%v", resume), func(t *testing.T) {
			f, c := newHub(t, content)
			f.extra = 8 << 20
			dest := filepath.Join(t.TempDir(), "m.gguf")
			if resume {
				if err := os.WriteFile(dest+".part", content[:1000], 0o644); err != nil {
					t.Fatal(err)
				}
			}
			_, err := c.Download(context.Background(), src, dest, nil)
			if !errors.Is(err, ErrTooLarge) {
				t.Fatalf("got %v", err)
			}
			for _, p := range []string{dest, dest + ".part"} {
				if _, err := os.Stat(p); !os.IsNotExist(err) {
					t.Fatalf("%s exists", p)
				}
			}
			if resume && f.ranges[0] != "bytes=1000-" {
				t.Fatalf("ranges %v", f.ranges)
			}
		})
	}
}

func TestDownloadRefusesUnverifiable(t *testing.T) {
	f, c := newHub(t, []byte("x"))
	f.noLFS = true
	if _, err := c.Download(context.Background(), src, filepath.Join(t.TempDir(), "m"), nil); err == nil || !strings.Contains(err.Error(), "no SHA-256") {
		t.Fatalf("got %v", err)
	}
	f.noLFS = false
	f.metaCode = 401
	if _, err := c.Download(context.Background(), src, filepath.Join(t.TempDir(), "m"), nil); err == nil || !strings.Contains(err.Error(), "HTTP 401") {
		t.Fatalf("got %v", err)
	}
}

func TestSourceValidate(t *testing.T) {
	ok := []Source{
		{Repo: "Qwen/Qwen2.5-1.5B-Instruct-GGUF", File: "qwen2.5-1.5b-instruct-q4_k_m.gguf"},
		{Repo: "a/b", File: "Q4_K_M/model.gguf", Revision: "v1.0"},
	}
	for _, s := range ok {
		if err := s.Validate(); err != nil {
			t.Errorf("%+v: %v", s, err)
		}
	}
	bad := []Source{
		{Repo: "nope", File: "a.gguf"},
		{Repo: "a/b", File: "../a.gguf"},
		{Repo: "a/b", File: "a.bin"},
		{Repo: "a/b", File: "/abs.gguf"},
		{Repo: "a/b", File: "m-00002-of-00002.gguf"},
		{Repo: "a/b", File: "m-00001-of-00001.gguf"},
		{Repo: "a/b", File: "a.gguf", Revision: "a b"},
		{Repo: "a/../b", File: "a.gguf"},
	}
	for _, s := range bad {
		if err := s.Validate(); err == nil {
			t.Errorf("accepted %+v", s)
		}
	}
}

func TestSplitParts(t *testing.T) {
	if err := (&Source{Repo: "a/b", File: "Q4/m-00001-of-00003.gguf"}).Validate(); err != nil {
		t.Fatalf("the first part of a split GGUF is a valid download: %v", err)
	}
	got := SplitParts("Q4/m-00001-of-00003.gguf")
	want := []string{"Q4/m-00001-of-00003.gguf", "Q4/m-00002-of-00003.gguf", "Q4/m-00003-of-00003.gguf"}
	if fmt.Sprint(got) != fmt.Sprint(want) {
		t.Fatalf("%v", got)
	}
	for _, f := range []string{"m.gguf", "m-00002-of-00003.gguf", "m-00001-of-00001.gguf"} {
		if SplitParts(f) != nil {
			t.Errorf("%s is not the first part of a split GGUF", f)
		}
	}
}

func TestThrottle(t *testing.T) {
	now := time.Unix(0, 0)
	var calls []int64
	p := Throttle(func(d, _ int64) { calls = append(calls, d) }, 2*time.Second, func() time.Time { return now })
	p(1, 10)
	p(2, 10)
	now = now.Add(3 * time.Second)
	p(3, 10)
	p(10, 10)
	if fmt.Sprint(calls) != "[1 3 10]" {
		t.Fatalf("%v", calls)
	}
}

// gitHub serves one small file kept in git (no LFS entry): its oid is the git blob id.
func gitHub(t *testing.T, content []byte, oid string) *Client {
	t.Helper()
	mux := http.NewServeMux()
	mux.HandleFunc("POST /api/models/org/repo/paths-info/main", func(w http.ResponseWriter, r *http.Request) {
		_ = r.ParseForm()
		fmt.Fprintf(w, `[{"type":"file","oid":%q,"size":%d,"path":%q}]`, oid, len(content), r.PostForm.Get("paths"))
	})
	mux.HandleFunc("GET /org/repo/resolve/main/v.onnx.json", func(w http.ResponseWriter, _ *http.Request) {
		_, _ = w.Write(content)
	})
	srv := httptest.NewServer(mux)
	t.Cleanup(srv.Close)
	return &Client{BaseURL: srv.URL, HTTP: srv.Client()}
}

func TestDownloadGitBlobOnlyWhenAllowed(t *testing.T) {
	content := []byte(`{"phoneme_id_map":{}}`)
	oid := "146f85f70a8f13261cde9c6f2412abbd36b3dfb8" // printf '%s' <content> | git hash-object --stdin
	c := gitHub(t, content, oid)
	s := Source{Repo: "org/repo", File: "v.onnx.json"}
	dest := filepath.Join(t.TempDir(), "v.onnx.json")
	if _, err := c.Download(context.Background(), s, dest, nil); err == nil || !strings.Contains(err.Error(), "no SHA-256") {
		t.Fatalf("without AllowGitBlob: %v", err)
	}
	s.AllowGitBlob = true
	info, err := c.Download(context.Background(), s, dest, nil)
	if err != nil || info.GitSHA1 != oid {
		t.Fatalf("%+v %v", info, err)
	}
	if b, _ := os.ReadFile(dest); string(b) != string(content) {
		t.Fatalf("%q", b)
	}
	// a wrong blob id fails the check and leaves no file
	c = gitHub(t, content, strings.Repeat("0", 40))
	dest2 := filepath.Join(t.TempDir(), "v.onnx.json")
	if _, err := c.Download(context.Background(), s, dest2, nil); !errors.Is(err, ErrChecksum) {
		t.Fatalf("got %v", err)
	}
	if _, err := os.Stat(dest2 + ".part"); !os.IsNotExist(err) {
		t.Fatal("partial file kept")
	}
}

func TestSourceValidateFile(t *testing.T) {
	ok := Source{Repo: "rhasspy/piper-voices", File: "de/de_DE/thorsten/medium/de_DE-thorsten-medium.onnx", Revision: "a60bfb135881"}
	if err := ok.ValidateFile(".onnx"); err != nil {
		t.Fatal(err)
	}
	for _, s := range []Source{
		{Repo: "a/b", File: "ggml-base.bin"},  // wrong extension for .onnx
		{Repo: "a/b", File: "x/../ggml.onnx"}, // escapes
		{Repo: "a/b", File: ".onnx"},          // extension only
		{Repo: "a/b", File: "v.onnx", Revision: "a/b"},
	} {
		if err := s.ValidateFile(".onnx"); err == nil {
			t.Errorf("accepted %+v", s)
		}
	}
}
