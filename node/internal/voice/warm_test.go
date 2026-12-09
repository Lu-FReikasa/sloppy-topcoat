package voice

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"slices"
	"sync"
	"testing"
	"time"

	"topcoat/node/internal/llamacpp"
)

// fakeWorkers plays speech.cpp's worker for a Speech: every launch is a scripted worker that
// answers add_voice, starts each conversation with one frame and ends it on hang_up.
type fakeWorkers struct {
	mu       sync.Mutex
	launched []string // model/voice of each launch
	got      []map[string]any
	stdins   []bool // whether each worker's stdin was closed
}

func (f *fakeWorkers) launch(t *testing.T) func(ctx context.Context, model, voice string) (*worker, error) {
	return func(ctx context.Context, model, voice string) (*worker, error) {
		f.mu.Lock()
		f.launched = append(f.launched, model+"/"+voice)
		n := len(f.stdins)
		f.stdins = append(f.stdins, false)
		f.mu.Unlock()
		// The worker records each message in the reply callback, before it answers, so a test
		// that saw the answer also sees the message (#637).
		w, r, got := scriptedWorker(t, readyLine, func(in map[string]any) []string {
			f.mu.Lock()
			f.got = append(f.got, in)
			f.mu.Unlock()
			id, _ := in["id"].(string)
			switch in["type"] {
			case "add_voice":
				return []string{`{"type":"end","id":"` + id + `"}`}
			case "dialogue":
				b, _ := json.Marshal(map[string]any{"type": "chunk", "id": id, "seq": 0, "pcm": base64.StdEncoding.EncodeToString([]byte{0, 0})})
				return []string{string(b)}
			case "hang_up":
				return []string{`{"type":"end","id":"` + id + `","frames":1}`}
			}
			return nil
		})
		go func() {
			for range got { // keep the worker's buffered channel from filling up
			}
		}()
		k, err := startWorker(ctx, closeNote{w, func() { f.mu.Lock(); f.stdins[n] = true; f.mu.Unlock() }}, r, nil)
		return k, err
	}
}

func (f *fakeWorkers) sent(kind string) []map[string]any {
	f.mu.Lock()
	defer f.mu.Unlock()
	var out []map[string]any
	for _, in := range f.got {
		if in["type"] == kind {
			out = append(out, in)
		}
	}
	return out
}

func (f *fakeWorkers) stopped(i int) bool {
	f.mu.Lock()
	defer f.mu.Unlock()
	return i < len(f.stdins) && f.stdins[i]
}

// closeNote notes when the worker's stdin is closed (the worker then exits).
type closeNote struct {
	w interface {
		Write([]byte) (int, error)
		Close() error
	}
	note func()
}

func (c closeNote) Write(b []byte) (int, error) { return c.w.Write(b) }
func (c closeNote) Close() error                { c.note(); return c.w.Close() }

func speechWith(t *testing.T, f *fakeWorkers, ttl time.Duration) (*Speech, *int) {
	t.Helper()
	dir := t.TempDir()
	for _, d := range []string{KindDialogue, "dialogue-voices"} {
		if err := os.MkdirAll(filepath.Join(dir, "voice-models", d), 0o750); err != nil {
			t.Fatal(err)
		}
	}
	for _, name := range []string{"dialogue/haru.gguf", "dialogue/other.gguf", "dialogue-voices/mira.wav", "dialogue-voices/thorsten.wav"} {
		if err := os.WriteFile(filepath.Join(dir, "voice-models", name), []byte("x"), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	took := 0
	s := &Speech{DataDir: dir, Backend: llamacpp.BackendVulkan, Device: "auto", WarmTTL: ttl,
		TakeGPU: func(context.Context) { took++ }, launch: f.launch(t)}
	return s, &took
}

func talk(t *testing.T, s *Speech, model string, opts DialogueOptions) {
	t.Helper()
	d, err := s.Open(context.Background(), model, 24000, opts)
	if err != nil {
		t.Fatal(err)
	}
	<-d.Frames()
	if s.State().State != StateTalking {
		t.Fatalf("state while talking: %+v", s.State())
	}
	if err := d.HangUp(); err != nil {
		t.Fatal(err)
	}
	for range d.Frames() {
	}
	if end := d.Wait(); end.Err != nil {
		t.Fatalf("end %+v", end)
	}
}

func eventually(t *testing.T, what string, ok func() bool) {
	t.Helper()
	for deadline := time.Now().Add(5 * time.Second); time.Now().Before(deadline); time.Sleep(5 * time.Millisecond) {
		if ok() {
			return
		}
	}
	t.Fatal(what)
}

func TestTheNextConversationRunsOnTheWarmWorkerWithItsVoiceAddedAtRunTime(t *testing.T) {
	f := &fakeWorkers{}
	s, took := speechWith(t, f, time.Minute)
	talk(t, s, "haru", DialogueOptions{Voice: "mira"})
	eventually(t, "not warm after the conversation", func() bool { return s.State().State == StateWarm })
	st := s.State()
	if st.Model != "haru" || st.Voice != "mira" || st.WarmUntil.Sub(st.Since) != time.Minute || !s.HoldsGPU() {
		t.Fatalf("warm state %+v", st)
	}
	talk(t, s, "haru", DialogueOptions{Voice: "thorsten"})
	talk(t, s, "haru", DialogueOptions{Voice: "mira"}) // added already: no second add_voice
	if !slices.Equal(f.launched, []string{"haru/mira"}) || *took != 1 {
		t.Fatalf("launched %v, GPU taken %d times", f.launched, *took)
	}
	added := f.sent("add_voice")
	if len(added) != 1 || added[0]["name"] != "thorsten" || filepath.Base(added[0]["path"].(string)) != "thorsten.wav" {
		t.Fatalf("add_voice %v", added)
	}
	ids := []string{}
	for _, in := range f.sent("dialogue") {
		ids = append(ids, in["id"].(string))
	}
	if len(ids) != 3 || ids[0] == ids[1] || ids[1] == ids[2] {
		t.Fatalf("conversation ids %v", ids)
	}
	if f.stopped(0) {
		t.Fatal("the warm worker was stopped")
	}
}

func TestWithoutAWarmTimeTheWorkerStopsAfterEachConversation(t *testing.T) {
	f := &fakeWorkers{}
	s, _ := speechWith(t, f, 0)
	talk(t, s, "haru", DialogueOptions{})
	eventually(t, "the worker was not stopped", func() bool { return f.stopped(0) && s.State().State == StateOff })
	if s.State().State != StateOff || s.HoldsGPU() {
		t.Fatalf("state %+v", s.State())
	}
	talk(t, s, "haru", DialogueOptions{})
	if len(f.launched) != 2 {
		t.Fatalf("launched %v", f.launched)
	}
	if err := s.Warm(context.Background(), "haru", ""); err != nil || len(f.launched) != 2 {
		t.Fatalf("a warm-up without a warm time loaded a worker: %v %v", err, f.launched)
	}
}

func TestAWarmWorkerStopsWhenItsTimeIsUp(t *testing.T) {
	f := &fakeWorkers{}
	s, _ := speechWith(t, f, 50*time.Millisecond)
	changed := make(chan string, 16)
	s.Changed = func() { changed <- s.State().State }
	if err := s.Warm(context.Background(), "haru", "mira"); err != nil {
		t.Fatal(err)
	}
	if got := s.State(); got.State != StateWarm || got.Voice != "mira" {
		t.Fatalf("after Warm %+v", got)
	}
	// the state is off before the worker is stopped and the change is told (cool: state, stop,
	// then Changed): wait for the told "off", not for the state, or the last change can be
	// missing when the test reads the channel (seen on the Windows runner, #586)
	var seen []string
	deadline := time.After(5 * time.Second)
	for len(seen) == 0 || seen[len(seen)-1] != StateOff {
		select {
		case st := <-changed:
			seen = append(seen, st)
		case <-deadline:
			t.Fatalf("the warm worker was not stopped; changes %v", seen)
		}
	}
	if !f.stopped(0) || s.State().State != StateOff {
		t.Fatalf("stopped %v, state %+v", f.stopped(0), s.State())
	}
	if !slices.Equal(seen, []string{StateLoading, StateWarm, StateOff}) {
		t.Fatalf("changes %v", seen)
	}
}

func TestAWarmUpIsUsedByTheConversationAndAnotherModelReplacesIt(t *testing.T) {
	f := &fakeWorkers{}
	s, took := speechWith(t, f, time.Minute)
	if err := s.Warm(context.Background(), "haru", "mira"); err != nil {
		t.Fatal(err)
	}
	talk(t, s, "haru", DialogueOptions{Voice: "mira"})
	if len(f.launched) != 1 || len(f.sent("add_voice")) != 0 {
		t.Fatalf("launched %v, add_voice %v", f.launched, f.sent("add_voice"))
	}
	talk(t, s, "other", DialogueOptions{})
	if !slices.Equal(f.launched, []string{"haru/mira", "other/"}) || !f.stopped(0) || *took != 2 {
		t.Fatalf("launched %v, first stopped %v, GPU taken %d", f.launched, f.stopped(0), *took)
	}
}

func TestOneConversationAtATimeAndNoWarmUpDuringIt(t *testing.T) {
	f := &fakeWorkers{}
	s, _ := speechWith(t, f, time.Minute)
	d, err := s.Open(context.Background(), "haru", 24000, DialogueOptions{})
	if err != nil {
		t.Fatal(err)
	}
	if _, err := s.Open(context.Background(), "haru", 24000, DialogueOptions{}); !errors.Is(err, ErrBusy) {
		t.Fatalf("second conversation: %v", err)
	}
	if err := s.Warm(context.Background(), "haru", ""); !errors.Is(err, ErrBusy) {
		t.Fatalf("warm-up during a conversation: %v", err)
	}
	d.Cancel()
	_ = d.Wait()
}

// A new tools config makes a new engine; the old one's warm worker must go at once (the new engine
// cannot see it: it would start a second model on the card), and a conversation still running on
// the old engine leaves no warm worker behind.
func TestAClosedEngineKeepsNoWorkerWarm(t *testing.T) {
	f := &fakeWorkers{}
	s, _ := speechWith(t, f, time.Minute)
	if err := s.Warm(context.Background(), "haru", ""); err != nil {
		t.Fatal(err)
	}
	d, err := s.Open(context.Background(), "haru", 24000, DialogueOptions{})
	if err != nil {
		t.Fatal(err)
	}
	<-d.Frames()
	s.Close()
	if err := d.HangUp(); err != nil {
		t.Fatal(err)
	}
	for range d.Frames() {
	}
	_ = d.Wait()
	eventually(t, "the worker was kept after Close", func() bool { return f.stopped(0) && s.State().State == StateOff })
	if err := s.Warm(context.Background(), "haru", ""); err != nil || len(f.launched) != 1 || s.HoldsGPU() {
		t.Fatalf("a closed engine warmed up: %v launched %v", err, f.launched)
	}
}

func TestClosingAnEngineStopsItsWarmWorker(t *testing.T) {
	f := &fakeWorkers{}
	s, _ := speechWith(t, f, time.Minute)
	if err := s.Warm(context.Background(), "haru", ""); err != nil {
		t.Fatal(err)
	}
	s.Close()
	if !f.stopped(0) || s.State().State != StateOff || s.HoldsGPU() {
		t.Fatalf("after Close: stopped %v state %+v", f.stopped(0), s.State())
	}
}
