package agent

import (
	"context"
	"encoding/json"
	"errors"
	"strings"
	"sync"
	"testing"
	"time"

	"topcoat/node/internal/protocol"
	"topcoat/node/internal/providers/fake"
	"topcoat/node/internal/providers/runner"
)

// pressureConfig keeps fake-llm-8b-q4 resident; short timings for the test.
const pressureConfig = `{"roles":["gpu"],"runner":{"type":"fake"},` +
	`"allowed_actions":["models.list","models.load","models.unload"],` +
	`"heartbeat_interval_seconds":10,"idle_ttl_seconds":0,` +
	`"watcher":{"grace_seconds":0,"cooldown_seconds":0,"rules":[{"process":"game.exe"}]},"capabilities":[],` +
	`"residents":[{"model":"fake-llm-8b-q4","priority":80}],` +
	`"pressure":{"sustain_seconds":1,"reload_after_seconds":1,"min_off_seconds":0}}`

func pressureProfile() fake.Profile {
	p := fake.DefaultProfile()
	p.GPUs[0].VRAMTotalMB = 12288 // 12 GB: a 6 GB foreign allocation does not fit next to the model
	return p
}

func heartbeatState(t *testing.T, e protocol.Envelope) (protocol.Heartbeat, bool) {
	t.Helper()
	if e.Type != protocol.TypeHeartbeat {
		return protocol.Heartbeat{}, false
	}
	var hb protocol.Heartbeat
	if err := e.DecodeBody(&hb); err != nil {
		t.Fatal(err)
	}
	return hb, true
}

// The integration test from the E1-06 brief: a foreign 6 GB allocation makes
// the resident model yield within sustain + unload time; when it is gone the
// model is loaded again after reload_after_seconds.
func TestPressureYieldsAndReloadsResident(t *testing.T) {
	hub := newFakeHub(t)
	h := newHarness(t, hub.srv.URL, t.TempDir(), pressureProfile(), func(o *Options) {
		o.PressurePoll = 50 * time.Millisecond
	})
	h.start(t)
	hc := hub.accept(t)
	hc.handshake(t, pressureConfig)

	loaded := hc.waitEvent(t, protocol.EventModelLoaded) // the resident comes on its own
	if loaded["model"] != "fake-llm-8b-q4" || loaded["reason"] != "resident" {
		t.Fatalf("model_loaded %v", loaded)
	}

	if err := h.world.SetOther(0, fake.Other{ForeignVRAMMB: 6000, ForeignUtil: 95}); err != nil {
		t.Fatal(err)
	}
	start := time.Now()
	unloaded := hc.waitEvent(t, protocol.EventModelUnloaded)
	if unloaded["model"] != "fake-llm-8b-q4" || unloaded["reason"] != "vram_pressure" {
		t.Fatalf("model_unloaded %v", unloaded)
	}
	if took := time.Since(start); took > 3*time.Second {
		t.Fatalf("yield took %v (sustain is 1 s)", took)
	}
	env := hc.waitFor(t, "heartbeat yielded", func(e protocol.Envelope) bool {
		hb, ok := heartbeatState(t, e)
		return ok && hb.State == protocol.StateYielded
	})
	hb, _ := heartbeatState(t, env)
	if g := hb.GPUs[0]; g.ForeignVRAMUsedMB == nil || *g.ForeignVRAMUsedMB < 6000 || g.ForeignGPUUtil == nil || *g.ForeignGPUUtil != 95 {
		t.Fatalf("foreign usage in heartbeat: %+v", g)
	}
	// the heartbeat also carries the utilization of the whole GPU (at least the other program's share)
	if g := hb.GPUs[0]; g.GPUUtil == nil || *g.GPUUtil < 95 || *g.GPUUtil > 100 {
		t.Fatalf("gpu_util in heartbeat: %+v", g)
	}
	if names := loadedNames(t, h.world); len(names) != 0 {
		t.Fatalf("still loaded: %v", names)
	}

	// The other program uses the GPU a lot even after freeing memory: no reload yet.
	if err := h.world.SetOther(0, fake.Other{ForeignUtil: 95}); err != nil {
		t.Fatal(err)
	}
	time.Sleep(1500 * time.Millisecond)
	if names := loadedNames(t, h.world); len(names) != 0 {
		t.Fatalf("reloaded while the GPU is busy: %v", names)
	}
	if err := h.world.SetOther(0, fake.Other{}); err != nil {
		t.Fatal(err)
	}
	reloaded := hc.waitEvent(t, protocol.EventModelLoaded)
	if reloaded["model"] != "fake-llm-8b-q4" || reloaded["reason"] != "pressure_cleared" {
		t.Fatalf("model_loaded %v", reloaded)
	}
	hc.waitFor(t, "heartbeat available", func(e protocol.Envelope) bool {
		hb, ok := heartbeatState(t, e)
		return ok && hb.State == protocol.StateAvailable
	})
}

// A watcher rule vetoes reloads while the game runs, even with free VRAM.
func TestRuleVetoesReload(t *testing.T) {
	hub := newFakeHub(t)
	h := newHarness(t, hub.srv.URL, t.TempDir(), fake.DefaultProfile(), func(o *Options) {
		o.PressurePoll = 50 * time.Millisecond
	})
	h.start(t)
	hc := hub.accept(t)
	hc.handshake(t, pressureConfig)
	hc.waitEvent(t, protocol.EventModelLoaded)

	h.watcher.Start("game.exe")
	if data := hc.waitEvent(t, protocol.EventModelUnloaded); data["reason"] != "game" {
		t.Fatalf("unload reason %v", data)
	}
	time.Sleep(1500 * time.Millisecond) // reload_after is 1 s: a reload would have happened
	if names := loadedNames(t, h.world); len(names) != 0 {
		t.Fatalf("reloaded during the game: %v", names)
	}
	h.watcher.Stop("game.exe")
	if data := hc.waitEvent(t, protocol.EventModelLoaded); data["reason"] != "resident" {
		t.Fatalf("reload reason %v", data)
	}
}

// Residents with auto_reload are exempt from the idle TTL.
func TestResidentsAreExemptFromIdleUnload(t *testing.T) {
	var mu sync.Mutex
	now := time.Date(2026, 1, 1, 12, 0, 0, 0, time.UTC)
	h := newHarness(t, downURL(t), t.TempDir(), fake.DefaultProfile(), func(o *Options) {
		o.Now = func() time.Time { mu.Lock(); defer mu.Unlock(); return now }
	})
	cfg := `{"roles":["gpu"],"runner":{"type":"fake"},"allowed_actions":[],"heartbeat_interval_seconds":10,` +
		`"idle_ttl_seconds":60,"watcher":{"rules":[]},"capabilities":[],` +
		`"residents":[{"model":"fake-llm-8b-q4"},{"model":"fake-llm-3b-q8","auto_reload":false}]}`
	c, err := protocol.ParseNodeConfig([]byte(cfg))
	if err != nil {
		t.Fatal(err)
	}
	h.agent.applyConfig(c, "hash")
	ctx := context.Background()
	for _, m := range []string{"fake-llm-8b-q4", "fake-llm-3b-q8"} {
		if _, err := h.world.Runner().Load(ctx, m, runner.LoadOptions{}); err != nil {
			t.Fatal(err)
		}
	}
	h.agent.checkIdle(ctx) // first seen: idle timers start
	mu.Lock()
	now = now.Add(2 * time.Minute)
	mu.Unlock()
	h.agent.checkIdle(ctx)
	names := loadedNames(t, h.world)
	if len(names) != 1 || names[0] != "fake-llm-8b-q4" {
		t.Fatalf("loaded after idle check: %v", names)
	}
}

// Manual loads lift the flap guard; manual unloads are reported to the controller.
func TestManualActionsReachTheController(t *testing.T) {
	hub := newFakeHub(t)
	h := newHarness(t, hub.srv.URL, t.TempDir(), fake.DefaultProfile())
	h.start(t)
	hc := hub.accept(t)
	cfg := `{"roles":["gpu"],"runner":{"type":"fake"},"allowed_actions":["models.load","models.unload"],` +
		`"heartbeat_interval_seconds":10,"idle_ttl_seconds":0,"watcher":{"rules":[]},"capabilities":[],` +
		`"residents":[{"model":"fake-llm-3b-q8"}]}`
	hc.handshake(t, cfg)
	now := time.Now()
	for i := 0; i < 3; i++ {
		h.agent.press.Yielded("fake-llm-3b-q8", now)
	}
	res := hc.action(t, "models.load", `{"model":"fake-llm-3b-q8"}`)
	if !res.OK {
		t.Fatalf("load: %+v", res)
	}
	if res := hc.action(t, "models.unload", `{"model":"fake-llm-3b-q8"}`); !res.OK {
		t.Fatalf("unload: %+v", res)
	}
	if h.agent.press.Active(now) {
		t.Fatal("nothing should wait for a reload after a manual unload")
	}
	b, _ := json.Marshal(res)
	t.Logf("%s", b)
}

// Test 1 on node-amd: LM Studio got 4.8 GB of VRAM plus 7.7 GB of shared memory
// while 4.6 GB stayed free. The unmet-demand signal yields our resident.
func TestUnmetDemandYieldsResident(t *testing.T) {
	hub := newFakeHub(t)
	h := newHarness(t, hub.srv.URL, t.TempDir(), fake.DefaultProfile(), func(o *Options) {
		o.PressurePoll = 50 * time.Millisecond
	})
	h.start(t)
	hc := hub.accept(t)
	hc.handshake(t, pressureConfig)
	hc.waitEvent(t, protocol.EventModelLoaded)

	if err := h.world.SetOther(0, fake.Other{ForeignVRAMMB: 4844, ForeignSharedMB: 7743}); err != nil {
		t.Fatal(err)
	}
	unloaded := hc.waitEvent(t, protocol.EventModelUnloaded)
	if unloaded["reason"] != "vram_pressure" || unloaded["signal"] != "unmet_demand" {
		t.Fatalf("model_unloaded %v", unloaded)
	}
	env := hc.waitFor(t, "heartbeat yielded", func(e protocol.Envelope) bool {
		hb, ok := heartbeatState(t, e)
		return ok && hb.State == protocol.StateYielded
	})
	hb, _ := heartbeatState(t, env)
	if g := hb.GPUs[0]; g.ForeignSharedMaxMB == nil || *g.ForeignSharedMaxMB != 7743 {
		t.Fatalf("heartbeat gpu %+v", g)
	}
	// 10 GB of VRAM are free now, but LM Studio still waits in shared memory.
	time.Sleep(1500 * time.Millisecond)
	if names := loadedNames(t, h.world); len(names) != 0 {
		t.Fatalf("reloaded while another program waits for VRAM: %v", names)
	}
	if err := h.world.SetOther(0, fake.Other{}); err != nil {
		t.Fatal(err)
	}
	if data := hc.waitEvent(t, protocol.EventModelLoaded); data["reason"] != "pressure_cleared" {
		t.Fatalf("model_loaded %v", data)
	}
}

// In hub mode (D129) the node loads no resident by itself: it tells the hub that one could be
// loaded (reload_ready) and loads it when the hub sends models.load.
func TestHubModeAsksInsteadOfReloading(t *testing.T) {
	h, hc := startHubMode(t)
	first := hc.waitEvent(t, protocol.EventReloadReady)
	if first["model"] != "fake-llm-8b-q4" || first["since"] == nil || first["free_mb"] == nil {
		t.Fatalf("reload_ready %v", first)
	}
	again := hc.waitEvent(t, protocol.EventReloadReady) // no answer: it asks again
	if again["since"] != first["since"] {
		t.Fatalf("since moved from %v to %v without a break", first["since"], again["since"])
	}
	if names := loadedNames(t, h.world); len(names) != 0 {
		t.Fatalf("loaded without the hub: %v", names)
	}

	if res := hc.action(t, "models.load", `{"model":"fake-llm-8b-q4"}`); !res.OK {
		t.Fatalf("models.load: %+v", res)
	}
	if names := loadedNames(t, h.world); len(names) != 1 || names[0] != "fake-llm-8b-q4" {
		t.Fatalf("loaded %v", names)
	}
	// the hub's load answers the ask: model_loaded says why, as when the node reloads by itself
	if loaded := hc.waitEvent(t, protocol.EventModelLoaded); loaded["reason"] != "resident" {
		t.Fatalf("model_loaded %v", loaded)
	}
}

// An ask the hub never answered ends when the node reloads the model itself (the hub took hub
// mode back): a person's models.load afterwards is a manual load again, without a reason.
func TestUnansweredAskEndsWithTheNodesOwnReload(t *testing.T) {
	h, hc := startHubMode(t)
	hc.waitEvent(t, protocol.EventReloadReady)
	hc.send(t, protocol.TypeConfig, configBody(t, pressureConfig)) // reload_by back to node
	if loaded := hc.waitEvent(t, protocol.EventModelLoaded); loaded["reason"] != "resident" {
		t.Fatalf("model_loaded %v", loaded)
	}
	if res := hc.action(t, "models.unload", `{"model":"fake-llm-8b-q4"}`); !res.OK {
		t.Fatalf("models.unload: %+v", res)
	}
	if res := hc.action(t, "models.load", `{"model":"fake-llm-8b-q4"}`); !res.OK {
		t.Fatalf("models.load: %+v", res)
	}
	if names := loadedNames(t, h.world); len(names) != 1 {
		t.Fatalf("loaded %v", names)
	}
	if loaded := hc.waitEvent(t, protocol.EventModelLoaded); loaded["reason"] != nil {
		t.Fatalf("a person's load reported as automatic: %v", loaded)
	}
}

// When the hub's load of a resident fails, the node waits as after a failed automatic load
// (RetryAfterFailure) before it asks again, instead of every reload_after_seconds.
func TestHubModeWaitsAfterAFailedLoad(t *testing.T) {
	h, hc := startHubMode(t)
	hc.waitEvent(t, protocol.EventReloadReady)
	h.world.LoadFail = errors.New("out of memory")
	if res := hc.action(t, "models.load", `{"model":"fake-llm-8b-q4"}`); res.OK {
		t.Fatal("models.load should fail")
	}
	if n := countEvents(hc, protocol.EventReloadReady, 2500*time.Millisecond); n != 0 {
		t.Fatalf("asked %d times right after a failed load (reload_after is 1 s)", n)
	}
}

// startHubMode starts a node with a resident in hub mode and checks hello.features.
func startHubMode(t *testing.T) (*harness, *hubConn) {
	t.Helper()
	hub := newFakeHub(t)
	h := newHarness(t, hub.srv.URL, t.TempDir(), pressureProfile(), func(o *Options) {
		o.PressurePoll = 50 * time.Millisecond
	})
	h.start(t)
	hc := hub.accept(t)
	env := hc.next(t)
	if env.Type != protocol.TypeHello {
		t.Fatalf("first message %s, want hello", env.Type)
	}
	var hello protocol.Hello
	if err := env.DecodeBody(&hello); err != nil {
		t.Fatal(err)
	}
	if len(hello.Features) != 1 || hello.Features[0] != protocol.FeatureHubReload {
		t.Fatalf("hello features %v", hello.Features)
	}
	cfg := strings.Replace(pressureConfig, `"min_off_seconds":0`, `"min_off_seconds":0,"reload_by":"hub"`, 1)
	hc.send(t, protocol.TypeConfig, configBody(t, cfg))
	if env := hc.next(t); env.Type != protocol.TypeInventory {
		t.Fatalf("got %s, want inventory", env.Type)
	}
	return h, hc
}

// Seen live on a node without residents: the only model, loaded on demand, was yielded for VRAM
// pressure. With nothing loaded and no resident to reload the loop stopped sampling, so the
// episode never saw the pressure end and the node stayed "yielded" (the hub refused every model
// there). The episode must end on the first sample without pressure, also with nothing loaded.
func TestYieldOfTheOnlyOnDemandModelEndsWhenTheMemoryIsBack(t *testing.T) {
	hub := newFakeHub(t)
	h := newHarness(t, hub.srv.URL, t.TempDir(), pressureProfile(), func(o *Options) {
		o.PressurePoll = 50 * time.Millisecond
	})
	h.start(t)
	hc := hub.accept(t)
	cfg := `{"roles":["gpu"],"runner":{"type":"fake"},` +
		`"allowed_actions":["models.list","models.load","models.unload"],` +
		`"heartbeat_interval_seconds":10,"idle_ttl_seconds":0,"watcher":{"rules":[]},"capabilities":[],` +
		`"pressure":{"sustain_seconds":1,"reload_after_seconds":1,"min_off_seconds":0}}`
	hc.handshake(t, cfg)
	if res := hc.action(t, "models.load", `{"model":"fake-llm-8b-q4"}`); !res.OK {
		t.Fatalf("load: %+v", res)
	}
	time.Sleep(300 * time.Millisecond) // a few samples with the model: the foreign baseline is set
	if err := h.world.SetOther(0, fake.Other{ForeignVRAMMB: 6000, ForeignUtil: 95}); err != nil {
		t.Fatal(err)
	}
	if unloaded := hc.waitEvent(t, protocol.EventModelUnloaded); unloaded["reason"] != "vram_pressure" {
		t.Fatalf("model_unloaded %v", unloaded)
	}
	hc.waitFor(t, "heartbeat yielded", func(e protocol.Envelope) bool {
		hb, ok := heartbeatState(t, e)
		return ok && hb.State == protocol.StateYielded
	})
	if c, _, _ := h.agent.config(); h.agent.isIdle(c) {
		t.Fatal("a node in a pressure episode is not idle: its polls must not back off")
	}

	// The other program frees its memory: free VRAM is far above the target again.
	if err := h.world.SetOther(0, fake.Other{}); err != nil {
		t.Fatal(err)
	}
	start := time.Now()
	eventually(t, "the yield ends", func() bool { return !h.agent.press.Active(time.Now()) })
	if took := time.Since(start); took > time.Second {
		t.Fatalf("the yield ended after %v (the poll is 50 ms)", took)
	}
	eventually(t, "the node reports it", func() bool {
		h.agent.mu.Lock()
		defer h.agent.mu.Unlock()
		return !h.agent.yieldedState
	})
	if got := h.agent.refreshState(context.Background()); got != protocol.StateAvailable {
		t.Fatalf("state %s", got)
	}
	if names := loadedNames(t, h.world); len(names) != 0 {
		t.Fatalf("a model nobody keeps resident came back: %v", names)
	}
}
