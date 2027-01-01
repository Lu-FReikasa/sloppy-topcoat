package protocol_test

import (
	"fmt"
	"testing"

	"topcoat/node/internal/protocol"
)

func TestANodeWithPartsRestartsOnlyNamedContainers(t *testing.T) {
	base := `{"roles":["tools"],"runner":{"type":"none"},"allowed_actions":["capability.execute"],"heartbeat_interval_seconds":10,` +
		`"idle_ttl_seconds":0,"watcher":{"rules":[]},"capabilities":["docker.restart"],%s"tools":{"docker_write_host":"unix:///run/topcoat-rs/docker.sock","restart_containers":[%s]}}`
	if _, err := protocol.ParseNodeConfig([]byte(fmt.Sprintf(base, `"parts":true,`, `"web"`))); err != nil {
		t.Fatalf("a name: %v", err)
	}
	for _, bad := range []string{`"app-*"`, `"topcoat-node"`, `"topcoat\\-node"`, `" web"`} {
		if _, err := protocol.ParseNodeConfig([]byte(fmt.Sprintf(base, `"parts":true,`, bad))); err == nil {
			t.Errorf("%s passed on a node with parts", bad)
		}
	}
	// nodes without parts keep their patterns (systemd hosts, docs/INSTALL-NODE.md)
	if _, err := protocol.ParseNodeConfig([]byte(fmt.Sprintf(base, ``, `"app-*"`))); err != nil {
		t.Fatalf("a pattern without parts: %v", err)
	}
}

// A scan root reads names and sizes only, so a whole drive is allowed where a read root is not (D161).
func TestValidScanRootAllowsAWholeDrive(t *testing.T) {
	for _, r := range []string{"/", `D:\`, "C:/", "/mnt/user", `E:\Data`} {
		if err := protocol.ValidScanRoot(r); err != nil {
			t.Errorf("%q: %v", r, err)
		}
	}
	for _, r := range []string{"", "data", `\\server\share`, `\\?\C:\`, "/a/../b", "D:"} {
		if protocol.ValidScanRoot(r) == nil {
			t.Errorf("%q was accepted", r)
		}
	}
	if protocol.ValidReadRoot(`D:\`) == nil || protocol.ValidReadRoot("/") == nil {
		t.Error("a read root must still name a folder")
	}
}
