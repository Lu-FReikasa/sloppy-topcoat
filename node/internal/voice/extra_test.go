package voice

import (
	"context"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"topcoat/node/internal/hf"
)

// fakeWorker answers as extra/worker.py does; reply builds the answer to one text (nil = none).
type fakeWorker struct {
	starts, stops int
	asks          []extraAsk
	reply         func(extraAsk) *extraAnswer
}

func (f *fakeWorker) start() (*extraPipe, error) {
	f.starts++
	r, w := io.Pipe()
	answers := make(chan extraAnswer, 8)
	answers <- extraAnswer{Ready: true}
	go func() {
		defer close(answers)
		dec := json.NewDecoder(r)
		for {
			var a extraAsk
			if dec.Decode(&a) != nil {
				return
			}
			f.asks = append(f.asks, a)
			if ans := f.reply(a); ans != nil {
				answers <- *ans
			}
		}
	}()
	return &extraPipe{in: w, answers: answers, stop: func() { f.stops++; _ = w.Close() },
		stderr: func() string { return "boom" }}, nil
}

func echo(a extraAsk) *extraAnswer {
	return &extraAnswer{ID: a.ID, WAV: base64.StdEncoding.EncodeToString([]byte(a.Text))}
}

func installedExtra(t *testing.T, engine string, f *fakeWorker) *Extra {
	t.Helper()
	x, err := NewExtra(engine, t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	for _, d := range []string{x.envDir(), x.modelDir()} {
		if err := os.MkdirAll(d, 0o750); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(d, extraMarker), nil, 0o600); err != nil {
			t.Fatal(err)
		}
	}
	x.proc.start = f.start
	return x
}

func TestExtraPinsAreComplete(t *testing.T) {
	pins := readExtraPins()
	for name, e := range pins.Engines {
		if len(e.Voices) == 0 || len(e.Files) == 0 || len(e.Revision) != 40 {
			t.Errorf("%s: incomplete pins", name)
		}
		for _, v := range e.Voices {
			if !nameRe.MatchString(v.Name) || !strings.HasPrefix(v.Name, name+"-") {
				t.Errorf("%s: voice name %q", name, v.Name)
			}
		}
		for _, f := range e.Files {
			if len(f.SHA256) != 64 || !filepath.IsLocal(filepath.FromSlash(f.Path)) {
				t.Errorf("%s: file %q", name, f.Path)
			}
		}
		if !strings.Contains(string(extraAsset(name+".txt")), "--hash=sha256:") {
			t.Errorf("%s: the lock file has no hashes", name)
		}
	}
	if _, err := NewExtra("nope", t.TempDir()); !errors.Is(err, ErrUnknownEngine) {
		t.Errorf("unknown engine: %v", err)
	}
}

func TestExtraSpeaksWithOneProcess(t *testing.T) {
	f := &fakeWorker{reply: echo}
	x := installedExtra(t, "tinyvoca", f)
	for _, text := range []string{"eins\nzwei", "drei"} {
		wav, err := x.Speak(context.Background(), text, "tinyvoca-f01-fast")
		if err != nil || string(wav) != strings.ReplaceAll(text, "\n", " ") {
			t.Fatalf("got %q, %v", wav, err)
		}
	}
	if f.starts != 1 || f.asks[0].Speaker != "f01" || f.asks[0].Speed != 1.15 {
		t.Errorf("starts %d, asks %+v", f.starts, f.asks)
	}
	x.Close()
	if f.stops != 1 {
		t.Errorf("stops %d", f.stops)
	}
}

func TestExtraErrorOfOneTextKeepsTheProcess(t *testing.T) {
	f := &fakeWorker{reply: func(a extraAsk) *extraAnswer {
		if a.Text == "bad" {
			return &extraAnswer{ID: a.ID, Error: "ValueError: no"}
		}
		return echo(a)
	}}
	x := installedExtra(t, "pokka", f)
	if _, err := x.Speak(context.Background(), "bad", "pokka-de"); !errors.Is(err, ErrWorker) {
		t.Fatalf("got %v", err)
	}
	if _, err := x.Speak(context.Background(), "good", "pokka-de"); err != nil || f.starts != 1 {
		t.Fatalf("err %v, starts %d", err, f.starts)
	}
}

func TestExtraSkipsTheAnswerOfACallerThatWentAway(t *testing.T) {
	late := make(chan struct{})
	f := &fakeWorker{}
	f.reply = func(a extraAsk) *extraAnswer {
		if a.Text == "slow" {
			<-late
		}
		return echo(a)
	}
	x := installedExtra(t, "pokka", f)
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Millisecond)
	defer cancel()
	if _, err := x.Speak(ctx, "slow", "pokka-de"); !errors.Is(err, context.DeadlineExceeded) {
		t.Fatalf("got %v", err)
	}
	close(late)
	wav, err := x.Speak(context.Background(), "next", "pokka-de")
	if err != nil || string(wav) != "next" || f.starts != 1 {
		t.Fatalf("got %q, %v, starts %d", wav, err, f.starts)
	}
}

func TestExtraStartsAgainAfterACrashAndStopsWhenIdle(t *testing.T) {
	f := &fakeWorker{reply: echo}
	x := installedExtra(t, "pokka", f)
	x.IdleAfter = 10 * time.Millisecond
	x.proc.start = func() (*extraPipe, error) {
		p, _ := f.start()
		if f.starts == 1 { // the first one dies while it loads
			dead := make(chan extraAnswer)
			close(dead)
			p.answers = dead
		}
		return p, nil
	}
	if _, err := x.Speak(context.Background(), "a", "pokka-de"); !errors.Is(err, ErrWorker) || !strings.Contains(err.Error(), "boom") {
		t.Fatalf("got %v", err)
	}
	if _, err := x.Speak(context.Background(), "a", "pokka-de"); err != nil {
		t.Fatal(err)
	}
	for range 200 {
		x.proc.mu.Lock()
		gone := x.proc.pipe == nil
		x.proc.mu.Unlock()
		if gone {
			return
		}
		time.Sleep(5 * time.Millisecond)
	}
	t.Error("the idle process was not stopped")
}

func TestExtraInstall(t *testing.T) {
	body := []byte("model")
	sum := sha256.Sum256(body)
	hits := 0
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) { hits++; _, _ = w.Write(body) }))
	defer srv.Close()
	x, err := NewExtra("pokka", t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	x.BaseURL = srv.URL
	x.pins.Files = []extraFile{{Path: "a/b.bin", Size: 5, SHA256: strings.Repeat("0", 64)}}
	if err := x.fetchModel(context.Background()); !errors.Is(err, hf.ErrChecksum) || marked(x.modelDir()) {
		t.Fatalf("a wrong file was taken: %v", err)
	}
	x.pins.Files[0].SHA256 = hex.EncodeToString(sum[:])
	if err := x.fetchModel(context.Background()); err != nil {
		t.Fatal(err)
	}
	if err := x.fetchModel(context.Background()); err != nil || hits != 2 {
		t.Fatalf("err %v, %d downloads", err, hits)
	}
	told := 0
	Speakers{x}.SetChanged(func() { told++ })
	x.Uv.BaseURL = srv.URL // no real uv there: the packages fail
	if err := x.Install(context.Background()); err == nil || told != 1 {
		t.Errorf("a failed installation: %v, told %d times", err, told)
	}
	if len(x.Voices()) != 0 {
		t.Error("voices offered without the packages")
	}
	if _, err := x.Speak(context.Background(), "a", "pokka-de"); !errors.Is(err, ErrNotInstalled) {
		t.Errorf("got %v", err)
	}
}

func TestSpeakersKeepPiperAsDefault(t *testing.T) {
	f := &fakeWorker{reply: echo}
	x := installedExtra(t, "tinyvoca", f)
	s := Speakers{FakeSpeaker{}, x}
	if v := s.Voices(); v[0] != "fake-voice" || !slices.Contains(v, "tinyvoca-f01") {
		t.Fatalf("voices %v", v)
	}
	if _, err := s.Speak(context.Background(), "a", ""); err != nil || f.starts != 0 {
		t.Fatalf("default voice: %v, starts %d", err, f.starts)
	}
	if wav, err := s.Speak(context.Background(), "a", "tinyvoca-f01"); err != nil || string(wav) != "a" {
		t.Fatalf("got %q, %v", wav, err)
	}
	if _, err := s.Speak(context.Background(), "a", "gone"); !errors.Is(err, ErrUnknownModel) {
		t.Errorf("got %v", err)
	}
	s.Close()
}

func TestExtraEndsAWorkerThatHangsThoughItsCallersLeave(t *testing.T) {
	f := &fakeWorker{reply: func(extraAsk) *extraAnswer { return nil }}
	x := installedExtra(t, "pokka", f)
	leave := func() error {
		ctx, cancel := context.WithTimeout(context.Background(), 20*time.Millisecond)
		defer cancel()
		_, err := x.Speak(ctx, "a", "pokka-de")
		return err
	}
	if err := leave(); !errors.Is(err, context.DeadlineExceeded) {
		t.Fatalf("got %v", err)
	}
	due := x.proc.due
	if err := leave(); !errors.Is(err, context.DeadlineExceeded) || !x.proc.due.Equal(due) {
		t.Fatalf("a second text gave the hanging worker more time: %v", err)
	}
	x.proc.due = time.Now().Add(-time.Second) // the minute is over
	if err := leave(); !errors.Is(err, ErrWorker) || f.stops != 1 {
		t.Fatalf("got %v, stops %d", err, f.stops)
	}
	next := &fakeWorker{reply: echo}
	x.proc.start = next.start
	if _, err := x.Speak(context.Background(), "a", "pokka-de"); err != nil || next.starts != 1 {
		t.Fatalf("got %v, starts %d", err, next.starts)
	}
}

func TestExtraKeepsAWorkerWhoseLateAnswerNobodyRead(t *testing.T) {
	f := &fakeWorker{reply: echo}
	x := installedExtra(t, "pokka", f)
	if _, err := x.Speak(context.Background(), "a", "pokka-de"); err != nil {
		t.Fatal(err)
	}
	answers := make(chan extraAnswer, 2) // the answer to a caller that left, and the next one
	answers <- extraAnswer{ID: 1}
	answers <- *echo(extraAsk{ID: 2, Text: "b"})
	x.proc.pipe.answers = answers
	x.proc.owes, x.proc.due = true, time.Now().Add(-time.Minute)
	if wav, err := x.Speak(context.Background(), "b", "pokka-de"); err != nil || string(wav) != "b" || f.stops != 0 {
		t.Fatalf("got %q, %v, stops %d", wav, err, f.stops)
	}
}

func TestExtraGivesALoadingWorkerNoTextsOfCallersThatLeft(t *testing.T) {
	f := &fakeWorker{reply: echo}
	x := installedExtra(t, "pokka", f)
	asks := make(chan extraAsk, 8) // what lies in the pipe while the model loads
	loaded := make(chan struct{})
	x.proc.start = func() (*extraPipe, error) {
		r, w := io.Pipe()
		answers := make(chan extraAnswer, 8)
		go func() {
			dec := json.NewDecoder(r)
			for {
				var a extraAsk
				if dec.Decode(&a) != nil {
					close(asks)
					return
				}
				asks <- a
			}
		}()
		go func() {
			defer close(answers)
			<-loaded
			answers <- extraAnswer{Ready: true}
			for a := range asks {
				f.asks = append(f.asks, a)
				answers <- *echo(a)
			}
		}()
		return &extraPipe{in: w, answers: answers, stop: func() { _ = w.Close() }, stderr: func() string { return "" }}, nil
	}
	for range 3 {
		ctx, cancel := context.WithTimeout(context.Background(), 20*time.Millisecond)
		if _, err := x.Speak(ctx, "left", "pokka-de"); !errors.Is(err, context.DeadlineExceeded) {
			t.Errorf("got %v", err)
		}
		cancel()
	}
	close(loaded)
	if wav, err := x.Speak(context.Background(), "now", "pokka-de"); err != nil || string(wav) != "now" {
		t.Fatalf("got %q, %v", wav, err)
	}
	if len(f.asks) != 1 {
		t.Errorf("the worker also spoke texts nobody waited for: %+v", f.asks)
	}
}

func TestExtraClosedWhileItStartsLeavesNoProcess(t *testing.T) {
	f := &fakeWorker{reply: echo}
	x := installedExtra(t, "pokka", f)
	x.proc.start = func() (*extraPipe, error) {
		p, err := f.start()
		x.Close() // a new config arrives right now
		return p, err
	}
	for range 2 {
		if _, err := x.Speak(context.Background(), "a", "pokka-de"); !errors.Is(err, ErrWorker) {
			t.Fatalf("got %v", err)
		}
	}
	if f.starts != 1 || f.stops != 1 {
		t.Errorf("starts %d, stops %d", f.starts, f.stops)
	}
}

func TestExtraInstallationsOfOldAndNewConfigDoNotOverlap(t *testing.T) {
	body := []byte("model")
	sum := sha256.Sum256(body)
	asked := make(chan struct{}, 2)
	var hang atomic.Bool
	hang.Store(true)
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		asked <- struct{}{}
		if hang.Load() {
			<-r.Context().Done()
			return
		}
		_, _ = w.Write(body)
	}))
	defer srv.Close()
	dir := t.TempDir()
	engine := func() *Extra {
		x, err := NewExtra("pokka", dir)
		if err != nil {
			t.Fatal(err)
		}
		x.BaseURL, x.Uv.BaseURL = srv.URL, srv.URL
		x.pins.Files = []extraFile{{Path: "a.bin", Size: 5, SHA256: hex.EncodeToString(sum[:])}}
		if err := os.MkdirAll(x.envDir(), 0o750); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(x.envDir(), extraMarker), nil, 0o600); err != nil {
			t.Fatal(err)
		}
		return x
	}
	old, next := engine(), engine()
	first, second := make(chan error, 1), make(chan error, 1)
	go func() { first <- old.Install(context.Background()) }()
	<-asked
	go func() { second <- next.Install(context.Background()) }()
	select {
	case <-asked:
		t.Fatal("both installations write the same folder")
	case <-time.After(50 * time.Millisecond):
	}
	hang.Store(false)
	old.Close()
	if err := <-first; !errors.Is(err, context.Canceled) {
		t.Errorf("the old installation: %v", err)
	}
	if err := <-second; err != nil || !next.Installed() {
		t.Errorf("the new installation: %v", err)
	}
}
