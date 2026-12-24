package agent

import (
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
	"time"
	"unicode/utf8"

	"topcoat/node/internal/protocol"
	"topcoat/node/internal/providers/capability"
	"topcoat/node/internal/providers/fake"
	"topcoat/node/internal/tools"
)

func toolsConfig(caps string, actions string) string {
	return `{"roles":["tools"],"runner":{"type":"none"},"allowed_actions":[` + actions + `],` +
		`"heartbeat_interval_seconds":10,"idle_ttl_seconds":0,"watcher":{"rules":[]},"capabilities":[` + caps + `]}`
}

// toolsSetup starts a node with the fake capability registry and returns its inventory too.
func toolsSetup(t *testing.T, cfg string, mods ...func(*Options)) (*harness, *hubConn, protocol.Inventory) {
	t.Helper()
	hub := newFakeHub(t)
	h := newHarness(t, hub.srv.URL, t.TempDir(), fake.DefaultProfile(), append([]func(*Options){func(o *Options) {
		o.NewCapabilities = func(*protocol.ToolsConfig) *capability.Registry { return fake.NewToolsRegistry() }
	}}, mods...)...)
	h.start(t)
	hc := hub.accept(t)
	if env := hc.next(t); env.Type != protocol.TypeHello {
		t.Fatalf("first message %s", env.Type)
	}
	hc.send(t, protocol.TypeConfig, configBody(t, cfg))
	env := hc.next(t)
	if env.Type != protocol.TypeInventory {
		t.Fatalf("got %s, want inventory", env.Type)
	}
	var inv protocol.Inventory
	if err := env.DecodeBody(&inv); err != nil {
		t.Fatal(err)
	}
	hc.waitType(t, protocol.TypeHeartbeat)
	return h, hc, inv
}

func invokeCap(t *testing.T, hc *hubConn, name, input string) protocol.ActionResult {
	t.Helper()
	return hc.action(t, "capability.invoke", `{"capability":"`+name+`","input":`+input+`}`)
}

func inventoryNames(inv protocol.Inventory) map[string]bool {
	names := map[string]bool{}
	for _, c := range inv.Capabilities {
		names[c.Name] = true
	}
	return names
}

// baseCapabilities is what every node offers whatever its config says: the read capabilities of
// E2-04 plus system.memory and compose.logs (E3-11), the collecting health.check, logs.search and
// logs.digest (its default sources are the containers and the journal, D133),
// and inventory.snapshot. None of them needs a released directory, a target or a connectors file
// (compose.file does: it is offered only with tools.compose_roots, #394).
var baseCapabilities = []string{
	"system.info", "system.memory", "disk.usage",
	"docker.ps", "docker.inspect", "docker.logs", "docker.stats",
	"compose.projects", "compose.logs",
	"journal.logs", "service.status", "service.failed",
	"health.check", "logs.search", "logs.digest",
	"inventory.snapshot",
}

// wantCapabilities fails the test unless the inventory offers exactly the base set plus extra:
// a capability that appears without its precondition is as much a failure as one that is missing.
func wantCapabilities(t *testing.T, inv protocol.Inventory, extra ...string) {
	t.Helper()
	want := slices.Concat(baseCapabilities, extra)
	slices.Sort(want)
	var got []string
	for _, c := range inv.Capabilities {
		got = append(got, c.Name)
	}
	slices.Sort(got)
	if !slices.Equal(got, want) {
		var missing, unexpected []string
		for _, n := range want {
			if !slices.Contains(got, n) {
				missing = append(missing, n)
			}
		}
		for _, n := range got {
			if !slices.Contains(want, n) {
				unexpected = append(unexpected, n)
			}
		}
		t.Fatalf("inventory differs: missing %v, unexpected %v (got %v)", missing, unexpected, got)
	}
}

func TestTheInventoryListsWhatTheNodeOffers(t *testing.T) {
	_, _, inv := toolsSetup(t, toolsConfig(`"docker.ps"`, `"capability.invoke"`))
	// on top of the base set the fake node has a fake Uptime Kuma (E2-04c), releases a notes
	// folder (tools.docs_roots, E2-03), has a fake SearXNG and may fetch pages (web.search /
	// web.images, web.fetch / web.image), watches one gateway and one name (net.check) and releases
	// a compose root (compose.file)
	wantCapabilities(t, inv, "compose.file", "kuma.monitors", "docs.list", "docs.read",
		"web.search", "web.images", "web.fetch", "web.image", "net.check")
	for _, c := range inv.Capabilities {
		if !c.ReadOnly || c.Description == "" || !strings.Contains(string(c.InputSchema), `"type":"object"`) {
			t.Errorf("%+v", c)
		}
	}
	if inv.Runner.Type != "fake" && inv.Runner.Type != "none" {
		t.Fatalf("runner %+v", inv.Runner)
	}
}

// Without a released directory (tools.docs_roots, the default) and without a connectors file a
// node offers only the base set: no docs.*, no files.*, no web.*, no connector capability.
func TestTheInventoryOffersNoKnowledgeFilesWithoutAReleasedDirectory(t *testing.T) {
	_, _, inv := toolsSetup(t, toolsConfig(`"docker.ps"`, `"capability.invoke"`), func(o *Options) {
		o.NewCapabilities = func(*protocol.ToolsConfig) *capability.Registry {
			return tools.NewRegistry(tools.Options{})
		}
	})
	wantCapabilities(t, inv)
}

// With docs_roots the node offers docs.list and docs.read, and only those two are added.
func TestTheInventoryOffersKnowledgeFilesWithAReleasedDirectory(t *testing.T) {
	dir := t.TempDir()
	_, _, inv := toolsSetup(t, toolsConfig(`"docs.list","docs.read"`, `"capability.invoke"`), func(o *Options) {
		o.NewCapabilities = func(*protocol.ToolsConfig) *capability.Registry {
			return tools.NewRegistry(tools.Options{DocsRoots: []string{dir}})
		}
	})
	wantCapabilities(t, inv, "docs.list", "docs.read")
}

func TestACapabilityRunsOnlyWhenTheNodeSwitchedItOn(t *testing.T) {
	_, hc, _ := toolsSetup(t, toolsConfig(`"docker.ps","disk.usage"`, `"capability.invoke"`))
	res := invokeCap(t, hc, "docker.ps", `{}`)
	if !res.OK {
		t.Fatalf("%+v", res.Error)
	}
	var body struct {
		Capability string
		Output     struct{ Containers []map[string]any }
		Bytes      int
		DurationMS int64 `json:"duration_ms"`
	}
	raw, _ := json.Marshal(res.Result)
	if err := json.Unmarshal(raw, &body); err != nil {
		t.Fatal(err)
	}
	if body.Capability != "docker.ps" || len(body.Output.Containers) != 3 || body.Bytes == 0 {
		t.Fatalf("%s", raw)
	}
	// offered by the build, but not switched on in the config
	if res := invokeCap(t, hc, "journal.logs", `{"unit":"app.service"}`); res.OK || res.Error.Code != protocol.ErrNotAllowed {
		t.Fatalf("%+v", res)
	}
	if res := invokeCap(t, hc, "shell.exec", `{"cmd":"id"}`); res.OK || res.Error.Code != protocol.ErrNotAllowed {
		t.Fatalf("%+v", res)
	}
}

func TestCapabilityInvokeNeedsTheActionPermissionToo(t *testing.T) {
	_, hc, _ := toolsSetup(t, toolsConfig(`"docker.ps"`, `"models.list"`))
	if res := invokeCap(t, hc, "docker.ps", `{}`); res.OK || res.Error.Code != protocol.ErrNotAllowed {
		t.Fatalf("%+v", res)
	}
}

func TestBadInputAndFailuresHaveTheirOwnCodes(t *testing.T) {
	_, hc, _ := toolsSetup(t, toolsConfig(`"docker.logs","service.status","system.info"`, `"capability.invoke"`))
	if res := invokeCap(t, hc, "docker.logs", `{"container":"../etc"}`); res.OK || res.Error.Code != protocol.ErrInvalidArgs {
		t.Fatalf("%+v", res)
	}
	if res := hc.action(t, "capability.invoke", `{"input":{}}`); res.OK || res.Error.Code != protocol.ErrInvalidArgs {
		t.Fatalf("missing capability: %+v", res)
	}
	if res := hc.action(t, "capability.invoke", `{"capability":"system.info","input":{},"sudo":true}`); res.OK || res.Error.Code != protocol.ErrInvalidArgs {
		t.Fatalf("unknown arg: %+v", res)
	}
	// the secret in the fake container's log never leaves the node
	res := invokeCap(t, hc, "docker.logs", `{"container":"site-worker-1"}`)
	if !res.OK {
		t.Fatalf("%+v", res.Error)
	}
	raw, _ := json.Marshal(res.Result)
	if strings.Contains(string(raw), "demo-password") || !strings.Contains(string(raw), "masked:url_credentials") {
		t.Fatalf("%s", raw)
	}
}

type slowCap struct{ block chan struct{} }

func (slowCap) Name() string                 { return "test.slow" }
func (slowCap) InputSchema() json.RawMessage { return json.RawMessage(`{"type":"object"}`) }
func (slowCap) Info() capability.Info        { return capability.Info{Description: "blocks", ReadOnly: true} }
func (s slowCap) Invoke(ctx context.Context, _ json.RawMessage) (json.RawMessage, error) {
	select {
	case <-s.block:
		return json.RawMessage(`{}`), nil
	case <-ctx.Done():
		return nil, ctx.Err()
	}
}

type mutatingCap struct{}

func (mutatingCap) Name() string                 { return "test.restart" }
func (mutatingCap) InputSchema() json.RawMessage { return json.RawMessage(`{"type":"object"}`) }
func (mutatingCap) Invoke(context.Context, json.RawMessage) (json.RawMessage, error) {
	panic("a capability that is not read-only must never run through capability.invoke")
}

func TestCallsAreTimeLimitedBoundedInNumberAndReadOnly(t *testing.T) {
	block := make(chan struct{})
	reg := capability.NewRegistry()
	for _, c := range []capability.Capability{slowCap{block}, mutatingCap{}} {
		if err := reg.Register(c); err != nil {
			t.Fatal(err)
		}
	}
	cfg := `{"roles":["tools"],"runner":{"type":"none"},"allowed_actions":["capability.invoke"],` +
		`"heartbeat_interval_seconds":10,"idle_ttl_seconds":0,"watcher":{"rules":[]},"tools":{"timeout_seconds":1},"capabilities":["test.slow","test.restart"]}`
	_, hc, _ := toolsSetup(t, cfg, func(o *Options) {
		o.NewCapabilities = func(*protocol.ToolsConfig) *capability.Registry { return reg }
	})
	// not read-only: refused, never run
	if res := invokeCap(t, hc, "test.restart", `{}`); res.OK || res.Error.Code != protocol.ErrNotAllowed || !strings.Contains(res.Error.Message, "confirmation") {
		t.Fatalf("%+v", res)
	}
	// time limit
	start := time.Now()
	if res := invokeCap(t, hc, "test.slow", `{}`); res.OK || res.Error.Code != protocol.ErrTimeout {
		t.Fatalf("%+v", res)
	}
	if d := time.Since(start); d > 5*time.Second {
		t.Fatalf("took %s", d)
	}
	close(block)
}

type panickyCap struct{}

func (panickyCap) Name() string                 { return "test.panic" }
func (panickyCap) InputSchema() json.RawMessage { return json.RawMessage(`{"type":"object"}`) }
func (panickyCap) Info() capability.Info {
	return capability.Info{Description: "panics", ReadOnly: true}
}
func (panickyCap) Invoke(_ context.Context, input json.RawMessage) (json.RawMessage, error) {
	lines := strings.Split("a\nb\nc", "\n")
	first := len(input) // a slice bound from the input, as in the repo.read panic of #308
	return json.Marshal(lines[first:1])
}

// A capability that panics fails its own call; the node keeps running and answers the next one.
func TestAPanickingCapabilityFailsItsCallNotTheNode(t *testing.T) {
	reg := capability.NewRegistry()
	for _, c := range []capability.Capability{panickyCap{}, slowCap{make(chan struct{})}} {
		if err := reg.Register(c); err != nil {
			t.Fatal(err)
		}
	}
	_, hc, _ := toolsSetup(t, toolsConfig(`"test.panic","test.slow"`, `"capability.invoke"`), func(o *Options) {
		o.NewCapabilities = func(*protocol.ToolsConfig) *capability.Registry { return reg }
	})
	for range maxConcurrentCapabilities + 1 { // the slot of a panicked call is given back too
		res := invokeCap(t, hc, "test.panic", `{}`)
		if res.OK || res.Error.Code != protocol.ErrCapabilityFailed || !strings.Contains(res.Error.Message, "internal error") {
			t.Fatalf("%+v", res)
		}
		if strings.Contains(res.Error.Message, "goroutine") || strings.Contains(res.Error.Message, "slice bounds") {
			t.Fatalf("the hub got the panic's details: %q", res.Error.Message)
		}
	}
	if res := hc.action(t, "capability.invoke", `{"capability":"nope","input":{}}`); res.OK || res.Error.Code != protocol.ErrNotAllowed {
		t.Fatalf("the node should still answer: %+v", res)
	}
}

// A web input with private data is refused with its own code, and neither the node's log nor the
// answer holds what was refused (E3-04).
func TestAWebInputWithPrivateDataIsRefusedWithItsOwnCodeAndNotLogged(t *testing.T) {
	h, hc, _ := toolsSetup(t, toolsConfig(`"web.search","web.fetch"`, `"capability.invoke"`))
	for name, input := range map[string]string{
		"web.search": `{"query":"password of alpha 10.77.0.3 hunter2hunter2"}`,
		"web.fetch":  `{"url":"http://10.77.0.3/admin?token=ghp_abcdefghijklmnopqrstuvwxyz0123456789"}`,
	} {
		res := invokeCap(t, hc, name, input)
		if res.OK || res.Error.Code != protocol.ErrPrivateData {
			t.Fatalf("%s: %+v", name, res)
		}
		if strings.Contains(res.Error.Message, "10.77.0.3") || strings.Contains(res.Error.Message, "hunter2") {
			t.Fatalf("the refusal repeats the value: %s", res.Error.Message)
		}
	}
	if res := invokeCap(t, hc, "web.search", `{"query":"llama.cpp kv cache size"}`); !res.OK {
		t.Fatalf("a public query must pass: %+v", res)
	}
	logs := h.logs.String()
	for _, secret := range []string{"10.77.0.3", "hunter2hunter2", "ghp_abcdefghijklmnopqrstuvwxyz"} {
		if strings.Contains(logs, secret) {
			t.Fatalf("the node log holds %q", secret)
		}
	}
	if !strings.Contains(logs, "refused a web input with private data") {
		t.Fatalf("the refusal is not in the log:\n%s", logs)
	}
}

// restartCap is a state-changing capability for the tests of capability.execute.
type restartCap struct{ ran *int }

func (restartCap) Name() string                 { return "test.restart" }
func (restartCap) InputSchema() json.RawMessage { return json.RawMessage(`{"type":"object"}`) }
func (restartCap) Info() capability.Info {
	return capability.Info{Description: "restarts", ReadOnly: false}
}
func (r restartCap) Invoke(context.Context, json.RawMessage) (json.RawMessage, error) {
	*r.ran++
	return json.RawMessage(`{"restarted":true}`), nil
}

const (
	testProposal = "0b9f3a42-7c1d-4e55-9a10-3f6c2d8e1b77"
	testHash     = "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"
)

func executeSetup(t *testing.T, actions string, ran *int) *hubConn {
	t.Helper()
	reg := capability.NewRegistry()
	_ = reg.Register(restartCap{ran})
	_ = reg.Register(slowCap{make(chan struct{})})
	cfg := `{"roles":["tools"],"runner":{"type":"none"},"allowed_actions":[` + actions + `],` +
		`"heartbeat_interval_seconds":10,"idle_ttl_seconds":0,"watcher":{"rules":[]},"capabilities":["test.restart","test.slow"]}`
	_, hc, _ := toolsSetup(t, cfg, func(o *Options) {
		o.NewCapabilities = func(*protocol.ToolsConfig) *capability.Registry { return reg }
	})
	return hc
}

func TestACapabilityThatChangesStateRunsOnlyThroughExecuteWithAConfirmedProposal(t *testing.T) {
	ran := 0
	hc := executeSetup(t, `"capability.invoke","capability.execute"`, &ran)
	exec := func(extra string) protocol.ActionResult {
		return hc.action(t, "capability.execute", `{"capability":"test.restart","input":{}`+extra+`}`)
	}
	// invoke never runs it
	if res := invokeCap(t, hc, "test.restart", `{}`); res.OK || ran != 0 {
		t.Fatalf("invoke ran a state-changing capability: %+v", res)
	}
	// execute without the proposal's id and hash, or with malformed ones, does not run
	for _, extra := range []string{``, `,"proposal":"` + testProposal + `"`, `,"hash":"` + testHash + `"`,
		`,"proposal":"nope","hash":"` + testHash + `"`, `,"proposal":"` + testProposal + `","hash":"abc"`} {
		if res := exec(extra); res.OK || res.Error.Code != protocol.ErrInvalidArgs || ran != 0 {
			t.Fatalf("%q: ran=%d %+v", extra, ran, res)
		}
	}
	// no extra argument can be smuggled in
	if res := exec(`,"proposal":"` + testProposal + `","hash":"` + testHash + `","sudo":true`); res.OK || ran != 0 {
		t.Fatalf("%+v", res)
	}
	// a read-only capability is not run by execute
	if res := hc.action(t, "capability.execute", `{"capability":"test.slow","input":{},"proposal":"`+testProposal+`","hash":"`+testHash+`"}`); res.OK || res.Error.Code != protocol.ErrNotAllowed {
		t.Fatalf("%+v", res)
	}
	// the confirmed one runs, once
	res := exec(`,"proposal":"` + testProposal + `","hash":"` + testHash + `"`)
	if !res.OK || ran != 1 {
		t.Fatalf("ran=%d %+v", ran, res)
	}
}

func TestExecuteIsRefusedWhereTheConfigDoesNotAllowIt(t *testing.T) {
	ran := 0
	hc := executeSetup(t, `"capability.invoke"`, &ran)
	res := hc.action(t, "capability.execute", `{"capability":"test.restart","input":{},"proposal":"`+testProposal+`","hash":"`+testHash+`"}`)
	if res.OK || res.Error.Code != protocol.ErrNotAllowed || ran != 0 {
		t.Fatalf("ran=%d %+v", ran, res)
	}
}

// A tools config that changes while the session runs changes what the node offers; the hub must
// hear about it without a service restart (found on real hardware: docker.restart only showed up
// after the node service was restarted).
func TestAChangedToolsConfigIsFollowedByANewInventory(t *testing.T) {
	_, hc, inv := toolsSetup(t, toolsConfig(`"docker.ps"`, `"capability.invoke"`), func(o *Options) {
		o.NewCapabilities = func(c *protocol.ToolsConfig) *capability.Registry {
			reg := fake.NewToolsRegistry()
			if c != nil && len(c.RestartContainers) > 0 {
				_ = reg.Register(restartCap{new(int)})
			}
			return reg
		}
	})
	if inventoryNames(inv)["test.restart"] {
		t.Fatal("offered before it was configured")
	}
	cfg := strings.Replace(toolsConfig(`"docker.ps"`, `"capability.invoke"`), `"capabilities":`, `"tools":{"restart_containers":["web"]},"capabilities":`, 1)
	hc.send(t, protocol.TypeConfig, configBody(t, cfg))
	env := hc.waitType(t, protocol.TypeInventory)
	var got protocol.Inventory
	if err := env.DecodeBody(&got); err != nil {
		t.Fatal(err)
	}
	if !inventoryNames(got)["test.restart"] {
		t.Fatalf("the new capability is not in the inventory that followed the config: %v", inventoryNames(got))
	}
}

// manageCap is a management capability of the workshop (D76) for the tests of workshop.manage.
type manageCap struct{ ran *int }

func (manageCap) Name() string                 { return "workshop.create" }
func (manageCap) InputSchema() json.RawMessage { return json.RawMessage(`{"type":"object"}`) }
func (manageCap) Info() capability.Info {
	return capability.Info{Description: "creates", Manage: true}
}
func (m manageCap) Invoke(context.Context, json.RawMessage) (json.RawMessage, error) {
	*m.ran++
	return json.RawMessage(`{"created":true}`), nil
}

func TestTheWorkshopsManagementStepsRunOnlyThroughWorkshopManage(t *testing.T) {
	ran, managed := 0, 0
	reg := capability.NewRegistry()
	_ = reg.Register(restartCap{&ran})
	_ = reg.Register(manageCap{&managed})
	cfg := `{"roles":["dev"],"runner":{"type":"none"},"allowed_actions":["capability.invoke","capability.execute","workshop.manage"],` +
		`"heartbeat_interval_seconds":10,"idle_ttl_seconds":0,"watcher":{"rules":[]},"capabilities":["test.restart","workshop.create"]}`
	_, hc, _ := toolsSetup(t, cfg, func(o *Options) {
		o.NewCapabilities = func(*protocol.ToolsConfig) *capability.Registry { return reg }
	})
	// an assistant's calls never reach a management step: neither invoke nor a confirmed execute
	if res := invokeCap(t, hc, "workshop.create", `{}`); res.OK || res.Error.Code != protocol.ErrNotAllowed {
		t.Fatalf("invoke: %+v", res)
	}
	if res := hc.action(t, "capability.execute", `{"capability":"workshop.create","input":{},"proposal":"`+testProposal+`","hash":"`+testHash+`"}`); res.OK || managed != 0 {
		t.Fatalf("execute: %+v", res)
	}
	// workshop.manage runs it, and nothing else
	if res := hc.action(t, "workshop.manage", `{"capability":"test.restart","input":{}}`); res.OK || ran != 0 {
		t.Fatalf("manage ran another capability: %+v", res)
	}
	if res := hc.action(t, "workshop.manage", `{"capability":"workshop.create","input":{},"sudo":true}`); res.OK || managed != 0 {
		t.Fatalf("an extra argument: %+v", res)
	}
	if res := hc.action(t, "workshop.manage", `{"capability":"workshop.create","input":{}}`); !res.OK || managed != 1 {
		t.Fatalf("managed=%d %+v", managed, res)
	}
}

func TestWorkshopManageNeedsTheActionPermission(t *testing.T) {
	managed := 0
	reg := capability.NewRegistry()
	_ = reg.Register(manageCap{&managed})
	cfg := `{"roles":["dev"],"runner":{"type":"none"},"allowed_actions":["capability.invoke"],` +
		`"heartbeat_interval_seconds":10,"idle_ttl_seconds":0,"watcher":{"rules":[]},"capabilities":["workshop.create"]}`
	_, hc, _ := toolsSetup(t, cfg, func(o *Options) {
		o.NewCapabilities = func(*protocol.ToolsConfig) *capability.Registry { return reg }
	})
	if res := hc.action(t, "workshop.manage", `{"capability":"workshop.create","input":{}}`); res.OK || res.Error.Code != protocol.ErrNotAllowed || managed != 0 {
		t.Fatalf("%+v", res)
	}
}

func TestOnlyTheHubCanVouchForAWebURLAndOnlyForTheURLCapabilities(t *testing.T) {
	_, hc, inv := toolsSetup(t, toolsConfig(`"web.search","web.fetch","docker.ps"`, `"capability.invoke","capability.execute"`))
	for _, c := range inv.Capabilities {
		if c.URLOrigin != (c.Name == "web.fetch" || c.Name == "web.image") {
			t.Errorf("%s announces url_origin %v", c.Name, c.URLOrigin)
		}
	}
	const made = `{"url":"https://example.org/?d=c2VjcmV0"}`
	// a model's call: the URL came from no search of this node
	if res := invokeCap(t, hc, "web.fetch", made); res.OK || res.Error.Code != protocol.ErrInvalidArgs || !strings.Contains(res.Error.Message, "did not come from a search") {
		t.Fatalf("%+v", res)
	}
	// the hub vouches: the origin rule is passed (the fake node then cannot reach the page)
	res := hc.action(t, "capability.invoke", `{"capability":"web.fetch","input":`+made+`,"url_origin":"person"}`)
	if res.Error != nil && strings.Contains(res.Error.Message, "did not come from a search") {
		t.Fatalf("%+v", res)
	}
	for args, want := range map[string]string{
		`{"capability":"web.fetch","input":` + made + `,"url_origin":"model"}`:        `url_origin must be "person"`,
		`{"capability":"docker.ps","input":{},"url_origin":"person"}`:                 "takes no url_origin",
		`{"capability":"web.fetch","input":` + made + `,"url_origin":"person","x":1}`: "x",
	} {
		res := hc.action(t, "capability.invoke", args)
		if res.OK || res.Error.Code != protocol.ErrInvalidArgs || !strings.Contains(res.Error.Message, want) {
			t.Fatalf("%s: %+v", args, res)
		}
	}
	// no other action takes it
	res = hc.action(t, "capability.execute", `{"capability":"web.fetch","input":`+made+`,"proposal":"`+testProposal+`","hash":"`+testHash+`","url_origin":"person"}`)
	if res.OK || res.Error.Code != protocol.ErrInvalidArgs {
		t.Fatalf("%+v", res)
	}
}

// TestCapabilityInvokeUnderAFolderRelease: the hub names a one-off folder release (D137) and the
// task that calls; the node checks both against config.tools.temp_read_roots.
func TestCapabilityInvokeUnderAFolderRelease(t *testing.T) {
	// resolved: a Windows runner's temporary folder holds an 8.3 name, which files.* refuse
	dir, err := filepath.EvalSymlinks(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, "crash.log"), []byte("boom\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	const id, task, other = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222", "33333333-3333-4333-8333-333333333333"
	caps := `"files.read","docker.ps"`
	_, hc, inv := toolsSetup(t, toolsConfig(caps, `"capability.invoke","capability.execute"`), func(o *Options) {
		o.Releases = tools.NewReleaseLedger(nil)
		o.NewCapabilities = func(*protocol.ToolsConfig) *capability.Registry {
			// a Windows and profiles folder elsewhere: a Windows runner's temporary folder lies in a profile
			reg := tools.NewRegistry(tools.Options{ReleasesOn: true, FixedVolume: func(string) bool { return true },
				SystemRoot: `Q:\Windows`, ProfilesDir: func() string { return `Q:\Users` }})
			ps, _ := fake.NewToolsRegistry().Get("docker.ps")
			_ = reg.Register(ps)
			return reg
		}
	})
	for _, c := range inv.Capabilities {
		if c.Release != tools.ReleaseCapabilities[c.Name] {
			t.Errorf("%s announces release %v", c.Name, c.Release)
		}
	}
	exp := time.Now().Add(30 * time.Minute).UTC().Format(time.RFC3339)
	rel, _ := json.Marshal(dir)
	cfg := strings.Replace(toolsConfig(caps, `"capability.invoke","capability.execute"`), `"capabilities":`,
		`"tools":{"temp_read_roots":[{"id":"`+id+`","path":`+string(rel)+`,"task":"`+task+`","expires_at":"`+exp+`","max_reads":5,"max_bytes":1000}]},"capabilities":`, 1)
	hc.send(t, protocol.TypeConfig, configBody(t, cfg))
	read := `{"capability":"files.read","input":{"path":` + mustQuote(filepath.Join(dir, "crash.log")) + `}`
	res := hc.action(t, "capability.invoke", read+`,"release":{"id":"`+id+`","task":"`+task+`"}}`)
	if !res.OK {
		t.Fatalf("%+v", res.Error)
	}
	for args, want := range map[string]string{
		read + `,"release":{"id":"` + id + `","task":"` + other + `"}}`:                             "another task",
		read + `,"release":{"id":"` + other + `","task":"` + task + `"}}`:                           "ended",
		`{"capability":"docker.ps","input":{},"release":{"id":"` + id + `","task":"` + task + `"}}`: "takes no release",
		read + `,"release":{"id":"` + id + `"}}`:                                                    "release must hold",
		read + `,"release":{"id":"` + id + `","task":"` + task + `","path":"/"}}`:                   "release must hold",
	} {
		res := hc.action(t, "capability.invoke", args)
		if res.OK || !strings.Contains(res.Error.Message, want) {
			t.Fatalf("%s: %+v", args, res)
		}
	}
	// without a release, files.read reads nothing: there is no lasting root
	if res := hc.action(t, "capability.invoke", read+`}`); res.OK {
		t.Fatalf("read without a release: %+v", res)
	}
	// no other action takes it
	res = hc.action(t, "capability.execute", `{"capability":"files.read","input":{},"proposal":"`+testProposal+`","hash":"`+testHash+`","release":{"id":"`+id+`","task":"`+task+`"}}`)
	if res.OK || res.Error.Code != protocol.ErrInvalidArgs {
		t.Fatalf("%+v", res)
	}
}

func mustQuote(s string) string {
	b, _ := json.Marshal(s)
	return string(b)
}

// The log keeps a short input, the start of a long one, and of media only the size.
func TestTheLoggedInputIsBounded(t *testing.T) {
	for name, input := range map[string]string{
		"voice.transcribe": `{"audio_base64":"UklGRcontent"}`,
		"voice.speak":      `{"text":"content"}`,
	} {
		if got := loggedInput(name, json.RawMessage(input)); strings.Contains(got, "content") || !strings.Contains(got, "bytes") {
			t.Errorf("%s: %s", name, got)
		}
	}
	if got := loggedInput("system.info", json.RawMessage(`{"a":1}`)); got != `{"a":1}` {
		t.Errorf("a short input is logged as it is: %s", got)
	}
	if got := loggedInput("system.info", json.RawMessage(strings.Repeat("x", 1<<20))); len(got) > maxLoggedInput+50 {
		t.Errorf("a long input is cut: %d bytes", len(got))
	}
	// the cut falls into the middle of a two-byte letter
	if got := loggedInput("system.info", json.RawMessage("x"+strings.Repeat("ä", maxLoggedInput))); !utf8.ValidString(got) {
		t.Errorf("the cut left half a letter: %q", got[len(got)-40:])
	}
}

type mediaCap struct{}

func (mediaCap) Name() string                 { return "voice.transcribe" }
func (mediaCap) InputSchema() json.RawMessage { return json.RawMessage(`{"type":"object"}`) }
func (mediaCap) Info() capability.Info {
	return capability.Info{Description: "takes media", ReadOnly: true}
}
func (mediaCap) Invoke(context.Context, json.RawMessage) (json.RawMessage, error) {
	return json.RawMessage(`{"ok":true}`), nil
}

// A real call writes the bounded form into the node's log.
func TestACallLogsOnlyTheSizeOfMedia(t *testing.T) {
	reg := capability.NewRegistry()
	if err := reg.Register(mediaCap{}); err != nil {
		t.Fatal(err)
	}
	h, hc, _ := toolsSetup(t, toolsConfig(`"voice.transcribe"`, `"capability.invoke"`), func(o *Options) {
		o.NewCapabilities = func(*protocol.ToolsConfig) *capability.Registry { return reg }
	})
	if res := invokeCap(t, hc, "voice.transcribe", `{"audio_base64":"UklGRcontent"}`); !res.OK {
		t.Fatalf("%+v", res)
	}
	logs := h.logs.String()
	if strings.Contains(logs, "UklGRcontent") || !strings.Contains(logs, "(31 bytes)") {
		t.Fatalf("want the size of the input and not its content:\n%s", logs)
	}
}
