package agent

import (
	"context"
	"testing"
	"time"

	"topcoat/node/internal/pressure"
	"topcoat/node/internal/protocol"
	"topcoat/node/internal/providers/fake"
	"topcoat/node/internal/providers/runner"
)

// refusedEvents returns the data of the queued model_load_failed events.
func refusedEvents(t *testing.T, a *Agent) []map[string]any {
	t.Helper()
	var out []map[string]any
	for _, e := range a.queue.Snapshot() {
		var ev protocol.Event
		if err := e.DecodeBody(&ev); err != nil {
			t.Fatal(err)
		}
		if ev.Kind == protocol.EventModelLoadFailed {
			out = append(out, ev.Data)
		}
	}
	return out
}

func shortfall(need, free int64) *runner.MemoryShortfall {
	return &runner.MemoryShortfall{NeedMB: need, FreeMB: free, ReserveMB: 4096, Message: "not enough free RAM"}
}

// #488: a load the memory guard refuses was reported 805 times in 24 hours while nothing changed.
// It is a state: reported once per verdict, with the figures, and again once the model was loaded
// in between or the verdict changed.
func TestARefusedLoadIsReportedOncePerVerdict(t *testing.T) {
	clock := &fakeClock{now: time.Date(2026, 12, 5, 12, 0, 0, 0, time.UTC)}
	h := newHarness(t, downURL(t), t.TempDir(), fake.DefaultProfile(), func(o *Options) { o.Now = clock.Now })
	a := h.agent
	applyTestConfig(t, a, nil)
	load := func() *protocol.Error {
		t.Helper()
		_, perr := execAction(t, a, "models.load", `{"model":"fake-llm-8b-q4"}`)
		return perr
	}

	h.world.LoadFail = shortfall(13615, 15353)
	if perr := load(); perr == nil || perr.Code != protocol.ErrInsufficientMemory {
		t.Fatalf("got %+v", perr)
	}
	evs := refusedEvents(t, a)
	if len(evs) != 1 {
		t.Fatalf("%d events, want 1", len(evs))
	}
	if d := evs[0]; d["model"] != "fake-llm-8b-q4" || d["code"] != protocol.ErrInsufficientMemory ||
		d["need_mb"] != float64(13615) || d["free_mb"] != float64(15353) || d["reserve_mb"] != float64(4096) {
		t.Fatalf("event data %v", d)
	}

	// the same verdict with a little more or less free RAM: logged, no event
	for _, free := range []int64{15300, 15400, 15353} {
		clock.Advance(2 * time.Minute)
		h.world.LoadFail = shortfall(13615, free)
		if perr := load(); perr == nil {
			t.Fatal("the load should fail")
		}
	}
	if n := len(refusedEvents(t, a)); n != 1 {
		t.Fatalf("%d events after repeats of the same verdict, want 1", n)
	}

	// another need (another context, a measured repack) is a new verdict
	h.world.LoadFail = shortfall(19000, 15353)
	_ = load()
	if n := len(refusedEvents(t, a)); n != 2 {
		t.Fatalf("%d events after a new verdict, want 2", n)
	}

	// the same verdict hours later is reported again, so the page still shows it
	clock.Advance(refusalRepeat)
	_ = load()
	if n := len(refusedEvents(t, a)); n != 3 {
		t.Fatalf("%d events after %v, want 3", n, refusalRepeat)
	}

	// loaded in between: the next refusal is news again
	h.world.LoadFail = nil
	if perr := load(); perr != nil {
		t.Fatal(perr)
	}
	if _, perr := execAction(t, a, "models.unload", `{"model":"fake-llm-8b-q4"}`); perr != nil {
		t.Fatal(perr)
	}
	h.world.LoadFail = shortfall(19000, 15353)
	_ = load()
	if n := len(refusedEvents(t, a)); n != 4 {
		t.Fatalf("%d events after a load in between, want 4", n)
	}
}

// Other load failures are reported every time, as before.
func TestOtherLoadFailuresAreReportedEachTime(t *testing.T) {
	h := newHarness(t, downURL(t), t.TempDir(), fake.DefaultProfile())
	a := h.agent
	applyTestConfig(t, a, nil)
	h.world.LoadFail = context.DeadlineExceeded
	for range 2 {
		_, _ = execAction(t, a, "models.load", `{"model":"fake-llm-8b-q4"}`)
	}
	if n := len(refusedEvents(t, a)); n != 2 {
		t.Fatalf("%d events, want 2", n)
	}
}

// A resident the node reloads itself (node mode) and the memory guard refuses: one
// model_load_failed with the figures and the reload's reason, the retry delay grows, and no
// event error per try.
func TestARefusedAutomaticReloadBacksOffAndReportsOnce(t *testing.T) {
	clock := &fakeClock{now: time.Date(2026, 12, 5, 12, 0, 0, 0, time.UTC)}
	h := newHarness(t, downURL(t), t.TempDir(), pressureProfile(), func(o *Options) { o.Now = clock.Now })
	a := h.agent
	applyTestConfig(t, a, nil)
	h.world.LoadFail = shortfall(13615, 15353)
	r, perr := a.runner()
	if perr != nil {
		t.Fatal(perr)
	}
	act := pressure.Action{Kind: pressure.Reload, Model: "fake-llm-8b-q4", Reason: pressure.ReasonResident}
	for range 3 {
		a.reloadModel(context.Background(), r, act, protocol.Pressure{})
		clock.Advance(time.Minute)
	}
	evs := refusedEvents(t, a)
	if len(evs) != 1 || evs[0]["reason"] != pressure.ReasonResident || evs[0]["need_mb"] != float64(13615) {
		t.Fatalf("events %v", evs)
	}
	for _, k := range queuedKinds(t, a) {
		if k == protocol.EventError+":" {
			t.Fatalf("a refused reload is no error event: %v", queuedKinds(t, a))
		}
	}
	// three failures in a row: the next delay is the fourth step (30 min)
	if d := a.press.ReloadFailed(act.Model, clock.Now(), pressure.Shortfall{}); d != pressure.RetryMaxAfterFailure {
		t.Fatalf("delay after the fourth failure = %v, want %v", d, pressure.RetryMaxAfterFailure)
	}
}
