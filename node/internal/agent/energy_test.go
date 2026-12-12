package agent

import (
	"strings"
	"testing"
	"time"

	"topcoat/node/internal/protocol"
	"topcoat/node/internal/providers/fake"
)

// sleepConfig allows node.sleep and sets the power section.
func sleepConfig(power string) string {
	cfg := strings.Replace(proxyConfig, `"models.proxy"`, `"models.proxy","node.sleep"`, 1)
	return strings.Replace(cfg, `"capabilities":[]`, `"power":`+power+`,"capabilities":[]`, 1)
}

func energySetup(t *testing.T, cfg string, mods ...func(*Options)) (*harness, *hubConn) {
	t.Helper()
	return energySetupWorld(t, cfg, nil, mods...)
}

// energySetupWorld is energySetup with prepare run on the fake world before the node starts, so
// the world is in that state when the config arrives.
func energySetupWorld(t *testing.T, cfg string, prepare func(*fake.World), mods ...func(*Options)) (*harness, *hubConn) {
	t.Helper()
	hub := newFakeHub(t)
	h := newHarness(t, hub.srv.URL, t.TempDir(), fake.DefaultProfile(), append(mods, func(o *Options) {
		o.SleepCheck = 20 * time.Millisecond
		o.SleepDelay = 30 * time.Millisecond
	})...)
	h.world.StreamDelay = 20 * time.Millisecond
	if prepare != nil {
		prepare(h.world)
	}
	h.start(t)
	hc := hub.accept(t)
	hc.handshake(t, cfg)
	return h, hc
}

func waitSlept(t *testing.T, h *harness, n int) {
	t.Helper()
	deadline := time.Now().Add(3 * time.Second)
	for h.world.Slept() < n {
		if time.Now().After(deadline) {
			t.Fatalf("the machine did not go to sleep (%d)", h.world.Slept())
		}
		time.Sleep(10 * time.Millisecond)
	}
}

// staysAwake watches the node for d and fails if it decides to sleep. It looks for the sleeping
// event, which the node sends when it decides; Slept only counts once the delay before the
// machine goes down has passed, which is longer than d.
func staysAwake(t *testing.T, h *harness, hc *hubConn, d time.Duration, why string) {
	t.Helper()
	isSleeping := func(env protocol.Envelope) (map[string]any, bool) {
		var ev protocol.Event
		ok := env.Type == protocol.TypeEvent && env.DecodeBody(&ev) == nil && ev.Kind == protocol.EventSleeping
		return ev.Data, ok
	}
	for _, env := range hc.stash { // what an earlier action() set aside
		if data, ok := isSleeping(env); ok {
			t.Fatalf("the node decided to sleep %s: %v", why, data)
		}
	}
	deadline := time.After(d)
	for {
		select {
		case env := <-hc.msgs:
			if data, ok := isSleeping(env); ok {
				t.Fatalf("the node decided to sleep %s: %v", why, data)
			}
		case <-deadline:
			if n := h.world.Slept(); n != 0 {
				t.Fatalf("the machine slept %s (%d)", why, n)
			}
			return
		}
	}
}

func TestTheInventoryListsThePhysicalNetworkInterfacesForWakeOnLAN(t *testing.T) {
	hub := newFakeHub(t)
	h := newHarness(t, hub.srv.URL, t.TempDir(), fake.DefaultProfile())
	h.start(t)
	hc := hub.accept(t)
	env := hc.next(t) // hello
	_ = env
	hc.send(t, protocol.TypeConfig, configBody(t, testConfig))
	inv := hc.next(t)
	var body protocol.Inventory
	if err := inv.DecodeBody(&body); err != nil || inv.Type != protocol.TypeInventory {
		t.Fatalf("%s %v", inv.Type, err)
	}
	n := body.Hardware.Network
	if len(n) != 2 || n[0].MAC != "02:00:00:00:00:01" || n[0].Kind != "ethernet" {
		t.Fatalf("%+v", n)
	}
}

func TestNodeSleepIsNotAllowedByDefaultAndSleepsOnRequest(t *testing.T) {
	h, hc := energySetup(t, sleepConfig(`{"profile":"balanced"}`))
	if res := hc.action(t, "models.load", `{"model":"fake-llm-3b-q8"}`); !res.OK {
		t.Fatalf("load: %+v", res.Error)
	}
	res := hc.action(t, "node.sleep", `{}`)
	if !res.OK {
		t.Fatalf("sleep: %+v", res.Error)
	}
	if d := hc.waitEvent(t, protocol.EventSleeping); d["reason"] != "action" {
		t.Fatalf("%v", d)
	}
	waitSlept(t, h, 1)
	if n := loadedNames(t, h.world); len(n) != 0 {
		t.Fatalf("the models must be unloaded before the machine sleeps: %v", n)
	}
}

func TestNodeSleepNeedsThePermission(t *testing.T) {
	h, hc := energySetup(t, proxyConfig) // node.sleep is not in allowed_actions
	if res := hc.action(t, "node.sleep", `{}`); res.OK || res.Error.Code != protocol.ErrNotAllowed {
		t.Fatalf("%+v", res)
	}
	time.Sleep(100 * time.Millisecond)
	if h.world.Slept() != 0 {
		t.Fatal("slept without permission")
	}
}

func TestNodeSleepRefusesWhileAnAnswerIsBeingGenerated(t *testing.T) {
	h, hc := energySetup(t, sleepConfig(`{}`))
	if res := hc.action(t, "models.load", `{"model":"fake-llm-3b-q8"}`); !res.OK {
		t.Fatalf("load: %+v", res.Error)
	}
	body := strings.Replace(string(chatBody(true)), "Hallo Welt", strings.Repeat("wort ", 100), 1)
	hc.send(t, protocol.TypeProxyRequest, proxyReq(streamID, "/v1/chat/completions", "POST", []byte(body)))
	hc.waitFor(t, "first chunk", func(e protocol.Envelope) bool { return e.Type == protocol.TypeProxyChunk })
	res := hc.action(t, "node.sleep", `{}`)
	if res.OK || res.Error.Code != protocol.ErrBusy || !strings.Contains(res.Error.Message, "answer") {
		t.Fatalf("%+v %+v", res, res.Error)
	}
	if h.world.Slept() != 0 {
		t.Fatal("slept during an answer")
	}
}

func TestTheMachineSleepsByItselfAfterTheIdleTime(t *testing.T) {
	h, hc := energySetup(t, sleepConfig(`{"sleep_after_idle_seconds":1}`))
	h.world.SetInputIdle(time.Hour, true)
	d := hc.waitEvent(t, protocol.EventSleeping)
	if d["reason"] != "idle" {
		t.Fatalf("%v", d)
	}
	waitSlept(t, h, 1)
}

func TestTheMachineDoesNotSleepWhileSomeoneIsThere(t *testing.T) {
	// Someone is at the machine before the node gets its config. Set only after the handshake,
	// the input would still be unknown (= nobody there) while the config is applied, and a
	// handshake slower than the idle time (a busy CI runner) would already count as idle (#72).
	h, hc := energySetupWorld(t, sleepConfig(`{"sleep_after_idle_seconds":1}`), func(w *fake.World) {
		w.SetInputIdle(0, true) // someone types
	})
	staysAwake(t, h, hc, 1500*time.Millisecond, "while somebody was at the machine")

	// When the person leaves, the machine sleeps: the check above was not vacuous.
	h.world.SetInputIdle(time.Hour, true)
	if d := hc.waitEvent(t, protocol.EventSleeping); d["reason"] != "idle" {
		t.Fatalf("%v", d)
	}
	waitSlept(t, h, 1)
}

// A loaded model keeps the machine awake only while it is used (plan step 1.7): a house model is
// a resident that is never unloaded for idleness, so "nothing loaded" would never come.
func TestALoadedResidentUnusedForTheIdleTimeLetsTheMachineSleep(t *testing.T) {
	cfg := strings.Replace(sleepConfig(`{"sleep_after_idle_seconds":2}`), `"capabilities":[]`,
		`"residents":[{"model":"fake-llm-3b-q8","priority":50,"auto_reload":true}],"capabilities":[]`, 1)
	h, hc := energySetup(t, cfg)
	h.world.SetInputIdle(time.Hour, true)
	if res := hc.action(t, "models.load", `{"model":"fake-llm-3b-q8"}`); !res.OK {
		t.Fatalf("load: %+v", res.Error)
	}
	time.Sleep(1200 * time.Millisecond) // just loaded = just used: not yet
	if h.world.Slept() != 0 {
		t.Fatal("slept right after a load")
	}
	d := hc.waitEvent(t, protocol.EventSleeping)
	if d["reason"] != "idle" {
		t.Fatalf("%v", d)
	}
	waitSlept(t, h, 1)
	if loaded, _ := h.world.Runner().Loaded(t.Context()); len(loaded) != 0 {
		t.Fatalf("models must be unloaded before the sleep: %v", loaded)
	}
}

func TestOnlyAConfiguredIdleTimeMakesTheMachineSleep(t *testing.T) {
	h, _ := energySetup(t, sleepConfig(`{"profile":"saver"}`)) // no sleep_after_idle_seconds
	h.world.SetInputIdle(time.Hour, true)
	time.Sleep(400 * time.Millisecond)
	if h.world.Slept() != 0 {
		t.Fatal("the machine must never sleep by itself unless asked to")
	}
}

func TestPollingBacksOffWhileIdleAndNeverWithThePerformanceProfile(t *testing.T) {
	// balanced (the default): x3 while nothing is loaded, 1x with a model
	h, hc := energySetup(t, proxyConfig, func(o *Options) { o.YieldPoll = 0 })
	if got := h.agent.yieldPoll(); got != 15*time.Second {
		t.Fatalf("idle balanced poll %v, want 15s (5 s x3)", got)
	}
	if res := hc.action(t, "models.load", `{"model":"fake-llm-3b-q8"}`); !res.OK {
		t.Fatalf("load: %+v", res.Error)
	}
	if got := h.agent.yieldPoll(); got != 5*time.Second {
		t.Fatalf("with a model loaded the node looks at the normal rate: %v", got)
	}

	h2, _ := energySetup(t, sleepConfig(`{"profile":"performance"}`), func(o *Options) { o.YieldPoll = 0 })
	if got := h2.agent.yieldPoll(); got != 5*time.Second {
		t.Fatalf("performance never backs off: %v", got)
	}
	h3, _ := energySetup(t, sleepConfig(`{"profile":"saver"}`), func(o *Options) { o.YieldPoll, o.HeartbeatInterval = 0, 0 })
	if got := h3.agent.yieldPoll(); got != 30*time.Second {
		t.Fatalf("saver x6: %v", got)
	}
	if got := h3.agent.heartbeatInterval(); got != 30*time.Second { // 10 s x3 while idle
		t.Fatalf("saver heartbeat %v", got)
	}
}

// A hold on the whole machine (a second node's workshop test on it) keeps it awake: the idle
// sleep waits and node.sleep refuses, naming the hold. Released, the machine sleeps.
func TestAHoldOnTheMachineKeepsItAwake(t *testing.T) {
	h, hc := energySetupWorld(t, sleepConfig(`{"sleep_after_idle_seconds":1}`), func(w *fake.World) {
		w.SetInputIdle(time.Hour, true)
		w.SetSleepHold("topcoat-node: workshop run")
	})
	if res := hc.action(t, "node.sleep", `{}`); res.OK || res.Error.Code != protocol.ErrBusy ||
		!strings.Contains(res.Error.Message, "workshop run") {
		t.Fatalf("%+v %+v", res, res.Error)
	}
	staysAwake(t, h, hc, 1500*time.Millisecond, "while the machine was held awake")
	h.world.SetSleepHold("")
	if d := hc.waitEvent(t, protocol.EventSleeping); d["reason"] != "idle" {
		t.Fatalf("%v", d)
	}
	waitSlept(t, h, 1)
}
