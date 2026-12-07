package agent

import (
	"context"
	"errors"
	"fmt"
	"strings"
	"sync"
	"testing"
	"time"

	"topcoat/node/internal/protocol"
	"topcoat/node/internal/providers/fake"
	"topcoat/node/internal/voice"
)

// fakeVoiceModels is a VoiceModelDownloader: the real one's naming, its own refusals.
type fakeVoiceModels struct {
	mu      sync.Mutex
	real    voice.Downloader
	checks  error
	fails   error
	release chan struct{} // Download waits for it when set
	hold    bool          // Download waits until its context ends (a cancel)
	got     []voice.DownloadRequest
}

func (f *fakeVoiceModels) Name(req *voice.DownloadRequest) (string, error) { return f.real.Name(req) }

func (f *fakeVoiceModels) Check(context.Context, voice.DownloadRequest, string) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.checks
}

func (f *fakeVoiceModels) set(checks, fails error) {
	f.mu.Lock()
	f.checks, f.fails = checks, fails
	f.mu.Unlock()
}

func (f *fakeVoiceModels) Download(ctx context.Context, req voice.DownloadRequest, _ string) (int64, error) {
	if f.release != nil {
		<-f.release
	}
	f.mu.Lock()
	hold := f.hold
	f.mu.Unlock()
	if hold {
		if req.Progress != nil {
			req.Progress(3, 10)
		}
		<-ctx.Done()
		return 0, fmt.Errorf("download: %w (resumable)", context.Cause(ctx))
	}
	f.mu.Lock()
	f.got = append(f.got, req)
	fails := f.fails
	f.mu.Unlock()
	if req.Progress != nil {
		req.Progress(5, 10)
	}
	if fails != nil {
		return 0, fails
	}
	return 10, nil
}

func voiceArgs(kind, repo, file string) string {
	return fmt.Sprintf(`{"source":{"type":"huggingface","repo":%q,"file":%q},"target_kind":%q}`, repo, file, kind)
}

func TestVoiceModelDownloadOverSession(t *testing.T) {
	hub := newFakeHub(t)
	vm := &fakeVoiceModels{release: make(chan struct{})}
	h := newHarness(t, hub.srv.URL, t.TempDir(), fake.DefaultProfile(), func(o *Options) { o.VoiceModels = vm })
	h.start(t)
	hc := hub.accept(t)
	hc.handshake(t, bgConfig)

	res := hc.action(t, "models.download", voiceArgs("tts", voice.PiperVoicesRepo, "de/de_DE/thorsten/medium/de_DE-thorsten-medium.onnx"))
	if !res.OK {
		t.Fatalf("%+v", res.Error)
	}
	if r := res.Result.(map[string]any); r["model"] != "de_DE-thorsten-medium" || r["kind"] != "tts" {
		t.Fatalf("%v", r)
	}
	// the same voice again while it downloads is busy; a whisper model of that name is not
	if res := hc.action(t, "models.download", voiceArgs("tts", "a/b", "de_DE-thorsten-medium.onnx")); res.OK || res.Error.Code != protocol.ErrBusy {
		t.Fatalf("%+v", res)
	}
	if res := hc.action(t, "models.download", voiceArgs("stt", "a/b", "de_DE-thorsten-medium.bin")); !res.OK {
		t.Fatalf("a whisper model of the voice's name: %+v", res.Error)
	}
	close(vm.release)
	done := map[string]bool{}
	for len(done) < 2 {
		d := hc.waitEvent(t, protocol.EventDownloadProgress)
		if d["model"] != "de_DE-thorsten-medium" || (d["kind"] != "tts" && d["kind"] != "stt") {
			t.Fatalf("%v", d)
		}
		if d["status"] == "done" {
			if d["downloaded_bytes"].(float64) != 10 {
				t.Fatalf("%v", d)
			}
			done[d["kind"].(string)] = true
		}
	}
	hc.waitType(t, protocol.TypeInventory)
	vm.mu.Lock()
	revs := map[string]string{}
	for _, g := range vm.got {
		revs[g.Kind] = g.Revision
	}
	if len(vm.got) != 2 || revs["tts"] != voice.PiperVoicesRevision || revs["stt"] != "main" {
		t.Fatalf("%+v", vm.got)
	}
	vm.mu.Unlock()

	// a failed download is reported with its error
	vm.set(nil, errors.New("SHA-256 mismatch"))
	if res := hc.action(t, "models.download", voiceArgs("stt", "ggerganov/whisper.cpp", "ggml-base.bin")); !res.OK {
		t.Fatalf("%+v", res.Error)
	}
	for {
		d := hc.waitEvent(t, protocol.EventDownloadProgress)
		if d["status"] == "failed" {
			if d["kind"] != "stt" || d["model"] != "ggml-base" || d["error"] != "SHA-256 mismatch" {
				t.Fatalf("%v", d)
			}
			break
		}
	}
}

func TestVoiceModelDownloadRefusals(t *testing.T) {
	hub := newFakeHub(t)
	vm := &fakeVoiceModels{}
	h := newHarness(t, hub.srv.URL, t.TempDir(), fake.DefaultProfile(), func(o *Options) { o.VoiceModels = vm })
	h.start(t)
	hc := hub.accept(t)
	hc.handshake(t, bgConfig)

	for _, c := range []struct {
		args string
		code string
	}{
		{`{"source":{"type":"huggingface","repo":"a/b","file":"x.bin"},"target_kind":"image"}`, protocol.ErrInvalidArgs},
		{`{"source":{"type":"huggingface","repo":"a/b","file":"x.bin"},"target_kind":7}`, protocol.ErrInvalidArgs},
		{voiceArgs("stt", "a/b", "x.gguf"), protocol.ErrInvalidArgs},
		{voiceArgs("tts", "a/b", "../x.onnx"), protocol.ErrInvalidArgs},
	} {
		if res := hc.action(t, "models.download", c.args); res.OK || res.Error.Code != c.code {
			t.Errorf("%s: %+v", c.args, res)
		}
	}
	vm.set(fmt.Errorf("%w: needs 60 MB", voice.ErrInsufficientDisk), nil)
	if res := hc.action(t, "models.download", voiceArgs("stt", "a/b", "x.bin")); res.OK || res.Error.Code != protocol.ErrInsufficientDisk {
		t.Fatalf("%+v", res)
	}
	vm.set(fmt.Errorf("stt model x %w", voice.ErrModelExists), nil)
	if res := hc.action(t, "models.download", voiceArgs("stt", "a/b", "x.bin")); res.OK || res.Error.Code != protocol.ErrInvalidArgs {
		t.Fatalf("%+v", res)
	}
	// a check that could not be made does not block
	vm.set(errors.New("hugging face unreachable"), nil)
	if res := hc.action(t, "models.download", voiceArgs("stt", "a/b", "x.bin")); !res.OK {
		t.Fatalf("%+v", res.Error)
	}
}

func TestVoiceModelDownloadWithoutDownloader(t *testing.T) {
	hub := newFakeHub(t)
	h := newHarness(t, hub.srv.URL, t.TempDir(), fake.DefaultProfile())
	h.start(t)
	hc := hub.accept(t)
	hc.handshake(t, bgConfig)
	if res := hc.action(t, "models.download", voiceArgs("stt", "a/b", "x.bin")); res.OK || res.Error.Code != protocol.ErrNotImplemented {
		t.Fatalf("%+v", res)
	}
}

func TestCancelDownloadOverSession(t *testing.T) {
	hub := newFakeHub(t)
	vm := &fakeVoiceModels{hold: true}
	h := newHarness(t, hub.srv.URL, t.TempDir(), fake.DefaultProfile(), func(o *Options) { o.VoiceModels = vm })
	h.start(t)
	hc := hub.accept(t)
	hc.handshake(t, strings.Replace(bgConfig, `"models.delete",`, `"models.delete","models.cancel_download",`, 1))

	// nothing runs: the refusal says so
	if res := hc.action(t, "models.cancel_download", `{"model":"ggml-base","kind":"stt"}`); res.OK || res.Error.Code != protocol.ErrInvalidArgs || !strings.Contains(res.Error.Message, "none is") {
		t.Fatalf("%+v", res)
	}
	if res := hc.action(t, "models.download", voiceArgs("dialogue", "org/voice", "haru-q4.gguf")); !res.OK {
		t.Fatalf("%+v", res.Error)
	}
	if d := hc.waitEvent(t, protocol.EventDownloadProgress); d["status"] != "running" {
		t.Fatalf("%v", d)
	}
	// a second start is busy and points at the cancel
	if res := hc.action(t, "models.download", voiceArgs("dialogue", "org/voice", "haru-q4.gguf")); res.OK || res.Error.Code != protocol.ErrBusy || !strings.Contains(res.Error.Message, "models.cancel_download") {
		t.Fatalf("%+v", res)
	}
	// the wrong kind names what runs
	if res := hc.action(t, "models.cancel_download", `{"model":"haru-q4"}`); res.OK || !strings.Contains(res.Error.Message, "running: dialogue:haru-q4") {
		t.Fatalf("%+v", res)
	}
	if res := hc.action(t, "models.cancel_download", `{"model":"haru-q4","kind":"image"}`); res.OK || res.Error.Code != protocol.ErrInvalidArgs {
		t.Fatalf("%+v", res)
	}
	res := hc.action(t, "models.cancel_download", `{"model":"haru-q4","kind":"dialogue"}`)
	if !res.OK || res.Result.(map[string]any)["cancelled"] != true {
		t.Fatalf("%+v", res)
	}
	for {
		d := hc.waitEvent(t, protocol.EventDownloadProgress)
		if d["status"] == "running" {
			continue
		}
		if d["status"] != "cancelled" || d["kind"] != "dialogue" || d["model"] != "haru-q4" || d["error"] != nil {
			t.Fatalf("%v", d)
		}
		break
	}
	// the name is free again: a new start resumes (the fake finishes it this time)
	vm.mu.Lock()
	vm.hold = false
	vm.mu.Unlock()
	if res := hc.action(t, "models.download", voiceArgs("dialogue", "org/voice", "haru-q4.gguf")); !res.OK {
		t.Fatalf("after cancel: %+v", res.Error)
	}
	for {
		if d := hc.waitEvent(t, protocol.EventDownloadProgress); d["status"] == "done" {
			break
		}
	}
}

func TestRateMeter(t *testing.T) {
	var m rateMeter
	t0 := time.Unix(100, 0)
	if m.add(t0, 0) != 0 {
		t.Fatal("first sample has no speed")
	}
	if got := m.add(t0.Add(2*time.Second), 2<<20); got != 1<<20 {
		t.Fatalf("got %d", got)
	}
	// smoothed: half the old, half the new rate
	if got := m.add(t0.Add(4*time.Second), 2<<20); got != 1<<19 {
		t.Fatalf("got %d", got)
	}
	// a restart from zero resets
	if got := m.add(t0.Add(6*time.Second), 0); got != 0 {
		t.Fatalf("got %d", got)
	}
}

// A download frees only its own reservation: a release that comes after a new download of the
// same name reserved it again must neither free nor cancel the new one (#523).
func TestReleasingADownloadLeavesALaterOneOfTheSameNameAlone(t *testing.T) {
	a := &Agent{downloads: map[string]*runningDownload{}, baseCtx: context.Background()}
	ctx1, release1, ok := a.reserveDownload("m")
	if !ok {
		t.Fatal("first reserve refused")
	}
	if _, _, ok := a.reserveDownload("m"); ok {
		t.Fatal("a second reserve of a running download must be refused")
	}
	release1()
	if ctx1.Err() == nil {
		t.Fatal("release must end the download's context")
	}
	ctx2, release2, ok := a.reserveDownload("m")
	if !ok {
		t.Fatal("the name must be free after the release")
	}
	release1() // late (second) release of the first download
	if ctx2.Err() != nil {
		t.Fatal("the first download's release cancelled the second one")
	}
	if _, _, ok := a.reserveDownload("m"); ok {
		t.Fatal("the first download's release freed the second one's name")
	}
	release2()
	if len(a.downloads) != 0 {
		t.Fatalf("left: %v", a.downloads)
	}
}
