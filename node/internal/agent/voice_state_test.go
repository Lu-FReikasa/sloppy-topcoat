package agent

import (
	"context"
	"errors"
	"sync"
	"testing"
	"time"

	"topcoat/node/internal/protocol"
	"topcoat/node/internal/providers/capability"
	"topcoat/node/internal/providers/fake"
	"topcoat/node/internal/providers/gpu"
	"topcoat/node/internal/providers/runner"
	"topcoat/node/internal/voice"
)

// warmDialoguer is a fakeDialoguer with a warm worker, as voice.Speech has.
type warmDialoguer struct {
	fakeDialoguer
	onGPU   bool
	state   voice.DialogueState
	warmed  []string // model/voice of each Warm
	take    func(context.Context)
	changed func()
	closed  bool
	wmu     sync.Mutex
}

func (w *warmDialoguer) Close() {
	w.wmu.Lock()
	defer w.wmu.Unlock()
	w.closed = true
}

func (w *warmDialoguer) isClosed() bool {
	w.wmu.Lock()
	defer w.wmu.Unlock()
	return w.closed
}

func (w *warmDialoguer) Warm(ctx context.Context, model, v string) error {
	w.wmu.Lock()
	w.warmed = append(w.warmed, model+"/"+v)
	take, changed := w.take, w.changed
	w.state = voice.DialogueState{State: voice.StateWarm, Model: model, Voice: v,
		Since: time.Date(2026, 1, 1, 12, 0, 0, 0, time.UTC), WarmUntil: time.Date(2026, 1, 1, 12, 5, 0, 0, time.UTC)}
	w.wmu.Unlock()
	if take != nil && w.onGPU {
		take(ctx)
	}
	if changed != nil {
		changed()
	}
	return nil
}

func (w *warmDialoguer) State() voice.DialogueState {
	w.wmu.Lock()
	defer w.wmu.Unlock()
	if w.state.State == "" {
		return voice.DialogueState{State: voice.StateOff}
	}
	return w.state
}
func (w *warmDialoguer) HoldsGPU() bool  { return w.onGPU && w.State().State != voice.StateOff }
func (w *warmDialoguer) OnGPU() bool     { return w.onGPU }
func (w *warmDialoguer) Installed() bool { return true }
func (w *warmDialoguer) SetHooks(take func(context.Context), changed func()) {
	w.wmu.Lock()
	defer w.wmu.Unlock()
	w.take, w.changed = take, changed
}

func (w *warmDialoguer) warmedNow() []string {
	w.wmu.Lock()
	defer w.wmu.Unlock()
	return append([]string(nil), w.warmed...)
}

// noGPU is a GPU provider whose driver does not answer (NVML after a driver update).
type noGPU struct{}

func (noGPU) GPUs(context.Context) ([]gpu.GPU, error) {
	return nil, errors.New("nvml: driver/library version mismatch")
}

func warmSetup(t *testing.T, w *warmDialoguer, mods ...func(*Options)) (*harness, *hubConn, protocol.Inventory) {
	t.Helper()
	return toolsSetup(t, toolsConfig(`"voice.dialogue"`, `"capability.invoke"`), append([]func(*Options){func(o *Options) {
		o.NewCapabilities = func(*protocol.ToolsConfig) *capability.Registry {
			reg := fake.NewToolsRegistry()
			if err := voice.RegisterDialogue(reg, w); err != nil {
				t.Fatal(err)
			}
			return reg
		}
	}}, mods...)...)
}

func TestTheInventoryShowsTheDialogueAndAWarmUpLoadsIt(t *testing.T) {
	w := &warmDialoguer{}
	_, hc, inv := warmSetup(t, w)
	d := inv.Voice
	if d == nil || d.Dialogue == nil || d.Dialogue.State != protocol.DialogueStateOff || !d.Dialogue.Installed ||
		len(d.Dialogue.Models) != 1 || d.Dialogue.Voices[0] != "mira" || d.Transcribe != nil {
		t.Fatalf("voice %+v", d)
	}
	if inv.Hardware.GPUProblem != nil {
		t.Fatalf("a GPU problem without one: %+v", inv.Hardware.GPUProblem)
	}
	hc.send(t, protocol.TypeDialogueWarm, protocol.DialogueWarm{Model: "Haru-4B-Q8_0", Voice: "mira"})
	// the state change sends the inventory again: the Maschinen page shows the warm worker
	env := hc.waitFor(t, "inventory with the warm worker", func(e protocol.Envelope) bool {
		var inv protocol.Inventory
		return e.Type == protocol.TypeInventory && e.DecodeBody(&inv) == nil &&
			inv.Voice != nil && inv.Voice.Dialogue.State == protocol.DialogueStateWarm
	})
	var again protocol.Inventory
	_ = env.DecodeBody(&again)
	if got := again.Voice.Dialogue; got.Model != "Haru-4B-Q8_0" || got.Voice != "mira" || got.WarmUntil != "2026-01-01T12:05:00.000Z" {
		t.Fatalf("warm dialogue %+v", got)
	}
	if got := w.warmedNow(); len(got) != 1 || got[0] != "Haru-4B-Q8_0/mira" {
		t.Fatalf("warmed %v", got)
	}
}

func TestAWorkerOnTheGPUTakesTheCardFromTheModelLoads(t *testing.T) {
	w := &warmDialoguer{onGPU: true}
	h, hc, _ := warmSetup(t, w)
	if _, err := h.world.Runner().Load(context.Background(), fake.DefaultProfile().Models[0].Name, runner.LoadOptions{}); err != nil {
		t.Fatal(err)
	}
	hc.send(t, protocol.TypeDialogueWarm, protocol.DialogueWarm{})
	ev := hc.waitEvent(t, protocol.EventModelUnloaded)
	if ev["reason"] != "voice" {
		t.Fatalf("unloaded %v", ev)
	}
	loaded, _ := h.world.Runner().Loaded(context.Background())
	if len(loaded) != 0 {
		t.Fatalf("still loaded: %+v", loaded)
	}
}

func TestADialogueOnAMissingGPUIsRefusedAndTheInventorySaysWhy(t *testing.T) {
	w := &warmDialoguer{onGPU: true}
	_, hc, inv := warmSetup(t, w, func(o *Options) { o.GPU = noGPU{} })
	p := inv.Hardware.GPUProblem
	if p == nil || p.Code != protocol.GPUDetectionFailed || p.Message == "" {
		t.Fatalf("gpu problem %+v", p)
	}
	openDialogue(t, hc, `{}`)
	frames, end := dialogueMessages(t, hc, dialogueStream)
	if len(frames) != 0 || end.Error == nil || end.Error.Code != protocol.ErrGPUMissing {
		t.Fatalf("frames %d end %+v", len(frames), end)
	}
	hc.send(t, protocol.TypeDialogueWarm, protocol.DialogueWarm{})
	time.Sleep(100 * time.Millisecond)
	if got := w.warmedNow(); len(got) != 0 {
		t.Fatalf("warmed without a GPU: %v", got)
	}
}

// A resident the voice took the card from must not leave the node "yielded": that state refuses
// every dialogue_open and model request as busy, so the warm worker could never be talked to.
func TestAfterTheVoiceTookTheCardTheNodeStillTalks(t *testing.T) {
	w := &warmDialoguer{onGPU: true}
	cfg := `{"roles":["gpu"],"runner":{"type":"fake"},"allowed_actions":["capability.invoke"],` +
		`"heartbeat_interval_seconds":10,"idle_ttl_seconds":0,"watcher":{"rules":[]},"capabilities":["voice.dialogue"],` +
		`"residents":[{"model":"fake-llm-8b-q4"}]}`
	h, hc, _ := toolsSetup(t, cfg, func(o *Options) {
		o.NewCapabilities = func(*protocol.ToolsConfig) *capability.Registry {
			reg := fake.NewToolsRegistry()
			if err := voice.RegisterDialogue(reg, w); err != nil {
				t.Fatal(err)
			}
			return reg
		}
	})
	if _, err := h.world.Runner().Load(context.Background(), "fake-llm-8b-q4", runner.LoadOptions{}); err != nil {
		t.Fatal(err)
	}
	hc.send(t, protocol.TypeDialogueWarm, protocol.DialogueWarm{})
	if ev := hc.waitEvent(t, protocol.EventModelUnloaded); ev["reason"] != "voice" {
		t.Fatalf("unloaded %v", ev)
	}
	if h.agent.press.Active(h.agent.opts.Now()) {
		t.Fatal("the node counts as yielded after giving its card to the voice")
	}
	openDialogue(t, hc, `{}`)
	env := hc.waitFor(t, "the first frame or the end", func(e protocol.Envelope) bool {
		return e.Type == protocol.TypeDialogueFrame || e.Type == protocol.TypeDialogueEnd
	})
	if env.Type != protocol.TypeDialogueFrame {
		t.Fatalf("the dialogue did not start: %s", env.Body)
	}
}

// A new tools config makes a new dialogue engine: the old one is closed, so its warm worker does
// not hold the card unseen next to the new engine's.
func TestANewToolsConfigClosesTheOldDialogueEngine(t *testing.T) {
	var mu sync.Mutex
	var made []*warmDialoguer
	h, _, _ := toolsSetup(t, toolsConfig(`"voice.dialogue"`, `"capability.invoke"`), func(o *Options) {
		o.NewCapabilities = func(*protocol.ToolsConfig) *capability.Registry {
			w := &warmDialoguer{}
			mu.Lock()
			made = append(made, w)
			mu.Unlock()
			reg := fake.NewToolsRegistry()
			if err := voice.RegisterDialogue(reg, w); err != nil {
				t.Fatal(err)
			}
			return reg
		}
	})
	cfg, err := protocol.ParseNodeConfig([]byte(`{"roles":["tools"],"runner":{"type":"none"},"allowed_actions":["capability.invoke"],` +
		`"heartbeat_interval_seconds":10,"idle_ttl_seconds":0,"watcher":{"rules":[]},"capabilities":["voice.dialogue"],` +
		`"tools":{"voice":{"dialogue":{"enabled":true,"warm_ttl_seconds":60}}}}`))
	if err != nil {
		t.Fatal(err)
	}
	h.agent.applyConfig(cfg, "other")
	eventually(t, "the old engine was not closed", func() bool {
		mu.Lock()
		defer mu.Unlock()
		return len(made) == 2 && made[0].isClosed() && !made[1].isClosed()
	})
}
