package protocol_test

import (
	"fmt"
	"testing"

	"topcoat/node/internal/protocol"
)

func TestReadRootsConfig(t *testing.T) {
	base := `{"roles":["tools"],"runner":{"type":"none"},"allowed_actions":[],"heartbeat_interval_seconds":10,
		"idle_ttl_seconds":0,"watcher":{"rules":[]},"capabilities":[],"tools":%s}`
	c, err := protocol.ParseNodeConfig([]byte(fmt.Sprintf(base, `{"read_roots":["/var/log/topcoat","C:\\ProgramData\\Topcoat\\logs"]}`)))
	if err != nil {
		t.Fatal(err)
	}
	if len(c.Tools.ReadRoots) != 2 {
		t.Fatalf("%+v", c.Tools)
	}
	other, _ := protocol.ParseNodeConfig([]byte(fmt.Sprintf(base, `{"read_roots":["/var/log/topcoat"]}`)))
	if c.Tools.Equal(other.Tools) || !c.Tools.Equal(c.Tools) {
		t.Fatal("a changed read_roots must count as a config change")
	}
	for _, bad := range []string{
		`{"read_roots":["relative/dir"]}`, `{"read_roots":["/"]}`, `{"read_roots":["C:\\"]}`, `{"read_roots":["C:/"]}`,
		`{"read_roots":["//server/share"]}`, `{"read_roots":["\\\\server\\share"]}`, `{"read_roots":["\\\\?\\C:\\x"]}`,
		`{"read_roots":["/var/../etc"]}`, `{"read_roots":["C:\\a\\..\\b"]}`, `{"read_roots":["C:\\a:stream"]}`,
		`{"read_roots":[""]}`, `{"read_roots":"/var/log"}`,
	} {
		if _, err := protocol.ParseNodeConfig([]byte(fmt.Sprintf(base, bad))); err == nil {
			t.Errorf("accepted %s", bad)
		}
	}
}

// #755: a media database is an entry of its own, no read root needed; its path is checked like one.
func TestMediaDatabasesConfig(t *testing.T) {
	base := `{"roles":["tools"],"runner":{"type":"none"},"allowed_actions":[],"heartbeat_interval_seconds":10,
		"idle_ttl_seconds":0,"watcher":{"rules":[]},"capabilities":[],"tools":%s}`
	c, err := protocol.ParseNodeConfig([]byte(fmt.Sprintf(base, `{"media_databases":{"plex":"/media-db/plex/com.plexapp.plugins.library.db"}}`)))
	if err != nil {
		t.Fatal(err)
	}
	if c.Tools.MediaDatabases["plex"] == "" || len(c.Tools.ReadRoots) != 0 {
		t.Fatalf("%+v", c.Tools)
	}
	for _, bad := range []string{
		`{"media_databases":{"plex":"relative.db"}}`, `{"media_databases":{"plex":"/"}}`,
		`{"media_databases":{"plex":"//server/share/x.db"}}`, `{"media_databases":{"plex":"/a/../b.db"}}`,
		`{"media_databases":{"plex":"/a/x.db?mode=rw"}}`, `{"media_databases":{"plex":"/a/x%41.db"}}`,
		`{"media_databases":{"plex":"C:\\db\\x.db"}}`, `{"media_databases":{"emby":"/a/x.db"}}`,
	} {
		if _, err := protocol.ParseNodeConfig([]byte(fmt.Sprintf(base, bad))); err == nil {
			t.Errorf("accepted %s", bad)
		}
	}
}
