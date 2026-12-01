package protocol_test

import (
	"fmt"
	"testing"

	"topcoat/node/internal/protocol"
)

func TestDesktopDenyConfig(t *testing.T) {
	base := `{"roles":["tools"],"runner":{"type":"none"},"allowed_actions":[],"heartbeat_interval_seconds":10,
		"idle_ttl_seconds":0,"watcher":{"rules":[]},"capabilities":[],"tools":%s}`
	c, err := protocol.ParseNodeConfig([]byte(fmt.Sprintf(base, `{"desktop_deny":["notes.exe","My Diary (x64).EXE"]}`)))
	if err != nil {
		t.Fatal(err)
	}
	if len(c.Tools.DesktopDeny) != 2 {
		t.Fatalf("%+v", c.Tools)
	}
	other, _ := protocol.ParseNodeConfig([]byte(fmt.Sprintf(base, `{"desktop_deny":["notes.exe"]}`)))
	if c.Tools.Equal(other.Tools) {
		t.Fatal("a changed desktop_deny must count as a config change")
	}
	for _, bad := range []string{
		`{"desktop_deny":["C:\\Tools\\notes.exe"]}`, `{"desktop_deny":["notes"]}`, `{"desktop_deny":[""]}`,
		`{"desktop_deny":["../x.exe"]}`, `{"desktop_deny":"notes.exe"}`,
	} {
		if _, err := protocol.ParseNodeConfig([]byte(fmt.Sprintf(base, bad))); err == nil {
			t.Errorf("accepted %s", bad)
		}
	}
}
