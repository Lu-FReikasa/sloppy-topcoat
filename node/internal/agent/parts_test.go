package agent

import (
	"context"
	"net"
	"net/http"
	"path/filepath"
	"runtime"
	"strings"
	"testing"

	"topcoat/node/internal/parts"
	"topcoat/node/internal/protocol"
)

// partsConfig is a tool node that runs as one service with parts (#845): its read proxy listens on
// sock.
func partsConfig(sock string) string {
	return `{"roles":["tools"],"runner":{"type":"none"},"allowed_actions":["capability.invoke"],` +
		`"heartbeat_interval_seconds":10,"idle_ttl_seconds":0,"watcher":{"rules":[]},` +
		`"capabilities":["docker.ps","system.info"],"parts":true,"tools":{"docker_host":"unix://` + sock + `"}}`
}

// unixOnly skips on Windows: parts are containers of a Linux host's stack, reached over unix:///path
// sockets (the config schema allows nothing else), like the proxies they are (#845).
func unixOnly(t *testing.T) {
	t.Helper()
	if runtime.GOOS == "windows" {
		t.Skip("parts are unix:///path sockets of a Linux host's stack")
	}
}

// servePart runs a part of the given kind on a fresh Unix socket until the test ends.
func servePart(t *testing.T, kind string) string {
	t.Helper()
	sock := filepath.Join(t.TempDir(), "p.sock")
	ln, err := net.Listen("unix", sock)
	if err != nil {
		t.Fatal(err)
	}
	srv := &http.Server{Handler: parts.WithStatus(kind, http.NotFoundHandler())}
	go func() { _ = srv.Serve(ln) }()
	t.Cleanup(func() { _ = srv.Shutdown(context.Background()) })
	return sock
}

func TestAPartThatDoesNotRunTurnsItsCapabilitiesOff(t *testing.T) {
	unixOnly(t)
	sock := filepath.Join(t.TempDir(), "gone.sock")
	_, hc, inv := toolsSetup(t, partsConfig(sock))
	if len(inv.Parts) != 1 || inv.Parts[0].Kind != protocol.PartDockerRead || inv.Parts[0].State != protocol.PartMissing {
		t.Fatalf("parts %+v, want the read proxy missing", inv.Parts)
	}
	names := inventoryNames(inv)
	if names["docker.ps"] || !names["system.info"] {
		t.Fatalf("docker.ps must not be offered without its part, system.info must: %v", names)
	}
	res := invokeCap(t, hc, "docker.ps", `{}`)
	if res.OK || res.Error == nil || res.Error.Code != protocol.ErrNotAllowed ||
		!strings.Contains(res.Error.Message, "part docker-read-proxy") {
		t.Fatalf("docker.ps without its part: %+v", res.Error)
	}
	if res := invokeCap(t, hc, "system.info", `{}`); !res.OK {
		t.Fatalf("system.info needs no part: %+v", res.Error)
	}
}

func TestAPartThatAnswersIsReportedAndItsCapabilitiesStay(t *testing.T) {
	unixOnly(t)
	sock := servePart(t, protocol.PartDockerRead)
	_, _, inv := toolsSetup(t, partsConfig(sock))
	if len(inv.Parts) != 1 || inv.Parts[0].State != protocol.PartOK {
		t.Fatalf("parts %+v, want the read proxy ok", inv.Parts)
	}
	if !inventoryNames(inv)["docker.ps"] {
		t.Fatal("docker.ps must be offered while its part answers")
	}
}

func TestANodeWithoutPartsReportsNone(t *testing.T) {
	_, _, inv := toolsSetup(t, toolsConfig(`"docker.ps"`, `"capability.invoke"`))
	if inv.Parts != nil {
		t.Fatalf("parts %+v on a node without config.parts", inv.Parts)
	}
	if !inventoryNames(inv)["docker.ps"] {
		t.Fatal("docker.ps is offered as before")
	}
}

func TestAPartThatStopsSendsAFreshInventoryWithoutItsCapabilities(t *testing.T) {
	unixOnly(t)
	sock := filepath.Join(t.TempDir(), "p.sock")
	ln, err := net.Listen("unix", sock)
	if err != nil {
		t.Fatal(err)
	}
	srv := &http.Server{Handler: parts.WithStatus(protocol.PartDockerRead, http.NotFoundHandler())}
	go func() { _ = srv.Serve(ln) }()
	h, hc, inv := toolsSetup(t, partsConfig(sock))
	if !inventoryNames(inv)["docker.ps"] {
		t.Fatal("docker.ps must be offered while its part answers")
	}
	_ = srv.Shutdown(context.Background()) // the part stops; its socket goes with it
	h.agent.checkParts(context.Background())
	env := hc.waitType(t, protocol.TypeInventory)
	var next protocol.Inventory
	if err := env.DecodeBody(&next); err != nil {
		t.Fatal(err)
	}
	if inventoryNames(next)["docker.ps"] || len(next.Parts) != 1 || next.Parts[0].State != protocol.PartMissing {
		t.Fatalf("after the part stopped: parts %+v, docker.ps offered %v", next.Parts, inventoryNames(next)["docker.ps"])
	}
}
