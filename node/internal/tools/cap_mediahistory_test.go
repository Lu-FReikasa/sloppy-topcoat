package tools

import (
	"bufio"
	"context"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
	"time"
)

// The fixture databases are built here with the sqlite3 shell, with placeholder names only and
// with the secret columns the real servers have (password hashes, tokens), so the tests prove
// those never leave.

const plexFixture = `
CREATE TABLE accounts (id INTEGER PRIMARY KEY, name TEXT, hashed_password TEXT, salt TEXT, created_at INTEGER,
  default_audio_language TEXT, default_subtitle_language TEXT, auto_select_subtitle INTEGER, auto_select_audio INTEGER);
CREATE TABLE devices (id INTEGER PRIMARY KEY, identifier TEXT, name TEXT, platform TEXT, created_at INTEGER, updated_at INTEGER);
CREATE TABLE metadata_item_views (id INTEGER PRIMARY KEY, account_id INTEGER, guid TEXT, metadata_type INTEGER,
  grandparent_title TEXT, parent_index INTEGER, "index" INTEGER, title TEXT, viewed_at INTEGER, device_id INTEGER);
INSERT INTO accounts VALUES (1,'alice','placeholder-hash-1','placeholder-salt-1',1700000000,'de','en',1,1),
                            (2,'bob','placeholder-hash-2','placeholder-salt-2',1700000000,'en','',0,1);
INSERT INTO devices VALUES (1,'placeholder-device-uuid-1','Living room TV','tvOS',1700000000,1764835200),
                           (2,'placeholder-device-uuid-2','Phone','Android',1700000000,1764748800);
INSERT INTO metadata_item_views VALUES
  (1,1,'g1',4,'Example Show',2,5,'An Episode',1764835200,1),
  (2,2,'g2',1,NULL,NULL,NULL,'A Film token=0123456789abcdef0123456789abcdef',1764748800,2),
  (3,1,'g3',1,NULL,NULL,NULL,'Old Film',1700000000,2);
`

const jellyfinFixture = `
CREATE TABLE Users (Id TEXT PRIMARY KEY, Username TEXT, Password TEXT, EasyPassword TEXT, SubtitleMode INTEGER,
  SubtitleLanguagePreference TEXT, AudioLanguagePreference TEXT, PlayDefaultAudioTrack INTEGER, LastActivityDate TEXT);
CREATE TABLE Devices (Id INTEGER PRIMARY KEY, UserId TEXT, AccessToken TEXT, DeviceName TEXT);
CREATE TABLE ActivityLogs (Id INTEGER PRIMARY KEY, Name TEXT, Overview TEXT, ShortOverview TEXT, Type TEXT,
  UserId TEXT, ItemId TEXT, DateCreated TEXT, LogSeverity INTEGER);
INSERT INTO Users VALUES ('AAAA-1','alice','$PBKDF2$placeholder-hash','',2,'ger','eng',1,'2026-12-04 10:00:00');
INSERT INTO Devices VALUES (1,'AAAA-1','placeholder0access0token0000000000000000','Phone');
INSERT INTO ActivityLogs VALUES
  (1,'alice is playing An Episode','Played with api_key=placeholderkey123456789012345678901234567890','Phone','VideoPlayback','AAAA-1','i1','2026-12-04 09:00:00.1234567',2),
  (2,'alice signed in','','','AuthenticationSucceeded','AAAA-1',NULL,'2026-12-01 08:00:00',2);
`

func needSQLite(t *testing.T) string {
	t.Helper()
	p, err := exec.LookPath("sqlite3")
	if err != nil {
		t.Skip("sqlite3 is not installed")
	}
	return p
}

func makeDB(t *testing.T, path, sql string) {
	t.Helper()
	cmd := exec.Command(needSQLite(t), path)
	cmd.Stdin = strings.NewReader(sql)
	if out, err := cmd.CombinedOutput(); err != nil {
		t.Fatalf("fixture: %v %s", err, out)
	}
}

func mediaHost(t *testing.T) (Options, string) {
	t.Helper()
	bin := needSQLite(t)
	root := t.TempDir()
	makeDB(t, filepath.Join(root, "com.plexapp.plugins.library.db"), plexFixture)
	makeDB(t, filepath.Join(root, "jellyfin.db"), jellyfinFixture)
	return Options{
		ReadRoots: []string{root},
		MediaDatabases: map[string]string{
			"plex":     filepath.Join(root, "com.plexapp.plugins.library.db"),
			"jellyfin": filepath.Join(root, "jellyfin.db"),
		},
		MediaSQL: SQLite3{Path: bin},
		Now:      func() time.Time { return time.Date(2026, 12, 4, 12, 0, 0, 0, time.UTC) },
	}, root
}

func rowsOf(t *testing.T, out map[string]any) []map[string]any {
	t.Helper()
	raw, _ := out["rows"].([]any)
	rows := make([]map[string]any, len(raw))
	for i, r := range raw {
		rows[i] = r.(map[string]any)
	}
	return rows
}

func TestMediaHistoryPlexViewsShowWhoPlayedWhatWhere(t *testing.T) {
	o, _ := mediaHost(t)
	out, err := invoke(t, o, "media.history", `{"source":"plex","kind":"views"}`)
	if err != nil {
		t.Fatal(err)
	}
	rows := rowsOf(t, out)
	if len(rows) != 3 {
		t.Fatalf("%v", out)
	}
	first := rows[0] // newest first
	want := map[string]any{"account": "alice", "device": "Living room TV", "platform": "tvOS", "show": "Example Show",
		"season": float64(2), "episode": float64(5), "title": "An Episode", "type": "episode", "viewed_at": "2025-12-04 08:00:00"}
	for k, v := range want {
		if first[k] != v {
			t.Errorf("%s = %v, want %v", k, first[k], v)
		}
	}
	all := mustJSON(out)
	if strings.Contains(all, "0123456789abcdef0123456789abcdef") || out["masked"].(float64) < 1 {
		t.Errorf("a token-shaped value in a title was not masked: %s", all)
	}
	for _, secret := range []string{"placeholder-hash", "placeholder-salt", "placeholder-device-uuid"} {
		if strings.Contains(all, secret) {
			t.Errorf("%s left the node: %s", secret, all)
		}
	}
}

func TestMediaHistoryFilters(t *testing.T) {
	o, _ := mediaHost(t)
	for _, c := range []struct {
		in   string
		want []string
	}{
		{`{"source":"plex","kind":"views","account":"BOB"}`, []string{"A Film"}},
		{`{"source":"plex","kind":"views","title":"show"}`, []string{"An Episode"}},
		{`{"source":"plex","kind":"views","since":"2025-12-04"}`, []string{"An Episode"}},
		{`{"source":"plex","kind":"views","until":"2025-12-04"}`, []string{"A Film", "Old Film"}}, // #754
		{`{"source":"plex","kind":"views","since":"2025-11-01","until":"2025-12-04"}`, []string{"A Film"}},
		{`{"source":"plex","kind":"views","limit":1}`, []string{"An Episode"}},
		// the caller's text is a literal, never SQL
		{`{"source":"plex","kind":"views","title":"x' OR 1=1 --"}`, nil},
		{`{"source":"plex","kind":"views","account":"alice' OR '1'='1"}`, nil},
		{`{"source":"plex","kind":"views","title":"%"}`, nil},
	} {
		out, err := invoke(t, o, "media.history", c.in)
		if err != nil {
			t.Fatalf("%s: %v", c.in, err)
		}
		var got []string
		for _, r := range rowsOf(t, out) {
			got = append(got, strings.SplitN(r["title"].(string), " token", 2)[0])
		}
		if strings.Join(got, "|") != strings.Join(c.want, "|") {
			t.Errorf("%s: %v, want %v", c.in, got, c.want)
		}
	}
	out, err := invoke(t, o, "media.history", `{"source":"plex","kind":"views","since":"2025-12-04","until":"2025-12-10T12:00:00Z"}`)
	if err != nil || out["since"] != "2025-12-04T00:00:00Z" || out["until"] != "2025-12-10T12:00:00Z" {
		t.Errorf("the answer does not echo the resolved window: %v %v", out, err)
	}
	for _, in := range []string{
		`{"source":"plex","kind":"views","since":"2025-12-04","until":"2025-12-01"}`, // until before since
		`{"source":"plex","kind":"accounts","until":"2025-12-04"}`,                   // no time column
	} {
		if _, err := invoke(t, o, "media.history", in); err == nil {
			t.Errorf("%s: want an input error", in)
		}
	}
	out, err = invoke(t, o, "media.history", `{"source":"plex","kind":"views","limit":1}`)
	if err != nil || out["more"] == nil {
		t.Errorf("a full page does not say there may be more: %v %v", out, err)
	}
}

func TestMediaHistoryPlexAccountsAndDevices(t *testing.T) {
	o, _ := mediaHost(t)
	out, err := invoke(t, o, "media.history", `{"source":"plex","kind":"accounts"}`)
	if err != nil {
		t.Fatal(err)
	}
	a := rowsOf(t, out)[0]
	if a["account"] != "alice" || a["subtitle_language"] != "en" || a["auto_select_subtitle"] != float64(1) {
		t.Fatalf("%v", a)
	}
	if s := mustJSON(out); strings.Contains(s, "placeholder-hash") || strings.Contains(s, "placeholder-salt") {
		t.Fatalf("password data left the node: %s", s)
	}
	out, err = invoke(t, o, "media.history", `{"source":"plex","kind":"devices"}`)
	if err != nil {
		t.Fatal(err)
	}
	d := rowsOf(t, out)[0]
	if d["device"] != "Living room TV" || d["platform"] != "tvOS" || d["last_seen"] != "2025-12-04 08:00:00" {
		t.Fatalf("%v", d)
	}
}

func TestMediaHistoryJellyfinActivityAndUsers(t *testing.T) {
	o, _ := mediaHost(t)
	out, err := invoke(t, o, "media.history", `{"source":"jellyfin","kind":"activity","since":"2026-12-03"}`)
	if err != nil {
		t.Fatal(err)
	}
	rows := rowsOf(t, out)
	if len(rows) != 1 || rows[0]["user"] != "alice" || rows[0]["type"] != "VideoPlayback" {
		t.Fatalf("%v", out)
	}
	if s := mustJSON(out); strings.Contains(s, "placeholderkey") {
		t.Fatalf("an API key in an overview was not masked: %s", s)
	}
	out, err = invoke(t, o, "media.history", `{"source":"jellyfin","kind":"users"}`)
	if err != nil {
		t.Fatal(err)
	}
	u := rowsOf(t, out)[0]
	if u["user"] != "alice" || u["subtitle_language"] != "ger" || u["subtitle_mode"] != float64(2) {
		t.Fatalf("%v", u)
	}
	s := mustJSON(out)
	for _, secret := range []string{"PBKDF2", "placeholder-hash", "access0token"} {
		if strings.Contains(s, secret) {
			t.Fatalf("%s left the node: %s", secret, s)
		}
	}
	if !strings.Contains(s, "remember_audio") { // a listed column this database lacks is named
		t.Fatalf("missing columns are not named: %s", s)
	}
}

func TestMediaHistoryRefusesWhatItCannotDo(t *testing.T) {
	o, root := mediaHost(t)
	for in, says := range map[string]string{
		`{"source":"plex","kind":"activity"}`:                   "not one of accounts, devices, views",
		`{"source":"jellyfin","kind":"users","title":"x"}`:      "title is not a filter",
		`{"source":"plex","kind":"views","account":"a\u0000b"}`: "control character",
		`{"source":"plex","kind":"views","sql":"SELECT 1"}`:     "",
		`{"source":"emby","kind":"views"}`:                      "",
		`{"source":"plex","kind":"views","limit":500}`:          "",
	} {
		if _, err := invoke(t, o, "media.history", in); err == nil || !strings.Contains(err.Error(), says) {
			t.Errorf("%s: %v", in, err)
		}
	}
	// a configured path that is not exact is refused (#755): relative, unclean, missing
	for _, bad := range []string{"jellyfin.db", root + "/./jellyfin.db", root + "/nothing.db", root} {
		o.MediaDatabases["jellyfin"] = bad
		if _, err := invoke(t, o, "media.history", `{"source":"jellyfin","kind":"users"}`); err == nil || !strings.Contains(err.Error(), "configured jellyfin database") {
			t.Fatalf("%s: %v", bad, err)
		}
	}
	delete(o.MediaDatabases, "jellyfin")
	if _, err := invoke(t, o, "media.history", `{"source":"jellyfin","kind":"users"}`); err == nil || !strings.Contains(err.Error(), "no jellyfin database is configured") {
		t.Fatalf("%v", err)
	}
	// another server version: a table without the columns the query needs
	makeDB(t, filepath.Join(root, "old.db"), `CREATE TABLE metadata_item_views (id INTEGER, title TEXT);`)
	o.MediaDatabases["plex"] = filepath.Join(root, "old.db")
	if _, err := invoke(t, o, "media.history", `{"source":"plex","kind":"views"}`); err == nil || !strings.Contains(err.Error(), "no column metadata_item_views.viewed_at") {
		t.Fatalf("%v", err)
	}
}

func TestMediaHistoryIsOfferedOnlyWithADatabaseAndSQLite(t *testing.T) {
	root := t.TempDir()
	for _, o := range []Options{
		{ReadRoots: []string{root}},
		{ReadRoots: []string{root}, MediaSQL: SQLite3{Path: "sqlite3"}},
		{ReadRoots: []string{root}, MediaDatabases: map[string]string{"plex": root + "/x.db"}},
	} {
		if _, ok := NewRegistry(o).Get("media.history"); ok {
			t.Errorf("offered with %+v", o)
		}
	}
	if _, ok := NewRegistry(Options{ReadRoots: []string{root}, MediaSQL: SQLite3{Path: "sqlite3"}, MediaDatabases: map[string]string{"plex": root + "/x.db"}}).Get("media.history"); !ok {
		t.Error("not offered with a database and sqlite3")
	}
	// #755: the database is an entry of its own; no read root is needed, and none is opened
	r := NewRegistry(Options{MediaSQL: SQLite3{Path: "sqlite3"}, MediaDatabases: map[string]string{"plex": root + "/x.db"}})
	if _, ok := r.Get("media.history"); !ok {
		t.Error("not offered without read roots")
	}
	for _, c := range []string{"files.list", "files.read", "files.search"} {
		if _, ok := r.Get(c); ok {
			t.Errorf("%s is offered by a media database alone", c)
		}
	}
}

// The servers keep their databases in WAL mode and write while the node reads. Rows still in the
// write-ahead log (not yet checkpointed) must be seen: the file is opened read-only WITH its WAL.
// Run as a user other than root, the folder is also made read-only, as on a :ro bind mount.
func TestMediaHistoryReadsRowsStillInTheWriteAheadLog(t *testing.T) {
	o, root := mediaHost(t)
	db := filepath.Join(root, "wal.db")
	makeDB(t, db, plexFixture+"PRAGMA journal_mode=WAL;")
	// a writer that stays open, like the running server: its rows sit in wal.db-wal
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	w := exec.CommandContext(ctx, needSQLite(t), db)
	stdin, _ := w.StdinPipe()
	stdout, _ := w.StdoutPipe()
	if err := w.Start(); err != nil {
		t.Fatal(err)
	}
	defer func() { _ = stdin.Close(); _ = w.Wait() }()
	_, _ = stdin.Write([]byte("PRAGMA wal_autocheckpoint=0;\nINSERT INTO metadata_item_views VALUES (9,1,'g9',1,NULL,NULL,NULL,'Fresh Film',1764849600,1);\n.print ready\n"))
	rd := bufio.NewReader(stdout)
	for {
		line, err := rd.ReadString('\n')
		if err != nil {
			t.Fatalf("writer: %v", err)
		}
		if strings.TrimSpace(line) == "ready" {
			break
		}
	}
	if _, err := os.Stat(db + "-wal"); err != nil {
		t.Fatalf("no WAL file: %v", err)
	}
	if os.Getuid() != 0 {
		if err := os.Chmod(root, 0o555); err != nil {
			t.Fatal(err)
		}
		defer os.Chmod(root, 0o755) //nolint:errcheck // cleanup
	}
	o.MediaDatabases["plex"] = db
	out, err := invoke(t, o, "media.history", `{"source":"plex","kind":"views","limit":1}`)
	if err != nil {
		t.Fatal(err)
	}
	if rows := rowsOf(t, out); len(rows) != 1 || rows[0]["title"] != "Fresh Film" || out["note"] != nil {
		t.Fatalf("the newest row in the WAL was not read: %v", out)
	}
}

// A WAL database in a read-only folder whose server is not running has no -shm file, and SQLite
// cannot create one: the node opens it once more as unchanging (nothing is writing it then) and
// says so. Only a user other than root sees the read-only folder.
func TestMediaHistoryFallsBackWhenTheFolderIsReadOnlyWithoutShm(t *testing.T) {
	if os.Getuid() == 0 {
		t.Skip("root ignores the folder's permissions")
	}
	o, root := mediaHost(t)
	db := filepath.Join(root, "closed.db")
	makeDB(t, db, plexFixture+"PRAGMA journal_mode=WAL;")
	if _, err := os.Stat(db + "-shm"); err == nil {
		t.Fatal("the -shm file is still there")
	}
	if err := os.Chmod(root, 0o555); err != nil {
		t.Fatal(err)
	}
	defer os.Chmod(root, 0o755) //nolint:errcheck // cleanup
	o.MediaDatabases["plex"] = db
	out, err := invoke(t, o, "media.history", `{"source":"plex","kind":"views"}`)
	if err != nil {
		t.Fatal(err)
	}
	if len(rowsOf(t, out)) != 3 || !strings.Contains(fmt.Sprint(out["note"]), "without its write-ahead log") {
		t.Fatalf("%v", out)
	}
}

// A stopped server leaves its WAL database without -wal and -shm. A read-only connection would
// create both in the server's folder when that folder is writable (as on a 0777 share), owned by
// the node's account; the node opens such a database as unchanging instead and creates nothing.
func TestMediaHistoryCreatesNoFileNextToAStoppedServersDatabase(t *testing.T) {
	o, root := mediaHost(t)
	db := filepath.Join(root, "stopped.db")
	makeDB(t, db, plexFixture+"PRAGMA journal_mode=WAL;")
	for _, sfx := range []string{"-wal", "-shm"} {
		if _, err := os.Lstat(db + sfx); err == nil {
			t.Fatalf("the fixture left %s behind", sfx)
		}
	}
	o.MediaDatabases["plex"] = db
	out, err := invoke(t, o, "media.history", `{"source":"plex","kind":"views"}`)
	if err != nil {
		t.Fatal(err)
	}
	if len(rowsOf(t, out)) != 3 || !strings.Contains(fmt.Sprint(out["note"]), "without its write-ahead log") {
		t.Fatalf("%v", out)
	}
	for _, sfx := range []string{"-wal", "-shm"} {
		if _, err := os.Lstat(db + sfx); err == nil {
			t.Errorf("media.history created %s next to the database", sfx)
		}
	}
	// a database in rollback-journal mode is read normally, without the note
	out, err = invoke(t, o, "media.history", `{"source":"jellyfin","kind":"users"}`)
	if err != nil || out["note"] != nil {
		t.Fatalf("%v %v", out, err)
	}
}

// A file name with URI characters is still the file, not a query string that adds open options.
// (The config refuses ?, # and %; the node escapes them anyway.)
func TestMediaHistoryEscapesTheDatabasePathInTheURI(t *testing.T) {
	o, root := mediaHost(t)
	odd := filepath.Join(root, "odd?immutable=0#x%41.db")
	makeDB(t, odd, plexFixture)
	o.MediaDatabases["plex"] = odd
	out, err := invoke(t, o, "media.history", `{"source":"plex","kind":"devices"}`)
	if err != nil || len(rowsOf(t, out)) != 2 {
		t.Fatalf("%v %v", out, err)
	}
}

// #755: the database is no read root, so its path must be exact: a link in it (to the file or
// to a folder on the way) could point the fixed queries at another file.
func TestMediaHistoryRefusesALinkInTheDatabasePath(t *testing.T) {
	o, root := mediaHost(t)
	link := filepath.Join(root, "plex.db")
	if err := os.Symlink(filepath.Join(root, "com.plexapp.plugins.library.db"), link); err != nil {
		t.Skip("no symlinks here")
	}
	dir := filepath.Join(t.TempDir(), "dir")
	if err := os.Symlink(root, dir); err != nil {
		t.Fatal(err)
	}
	for _, p := range []string{link, filepath.Join(dir, "com.plexapp.plugins.library.db")} {
		o.MediaDatabases["plex"] = p
		if _, err := invoke(t, o, "media.history", `{"source":"plex","kind":"devices"}`); err == nil || !strings.Contains(err.Error(), "through a link") {
			t.Errorf("%s: %v", p, err)
		}
	}
}

// #755: a database outside every read root is read (its folder is no read root), and files.*
// still cannot see it.
func TestMediaHistoryReadsADatabaseOutsideTheReadRoots(t *testing.T) {
	o, _ := mediaHost(t)
	dbDir := t.TempDir()
	db := filepath.Join(dbDir, "com.plexapp.plugins.library.db")
	makeDB(t, db, plexFixture)
	o.MediaDatabases["plex"] = db
	out, err := invoke(t, o, "media.history", `{"source":"plex","kind":"devices"}`)
	if err != nil || len(rowsOf(t, out)) != 2 {
		t.Fatalf("%v %v", out, err)
	}
	if _, err := invoke(t, o, "files.read", `{"path":`+strconv.Quote(db)+`}`); err == nil {
		t.Error("files.read reads the media database")
	}
	if _, err := invoke(t, o, "files.list", `{"path":`+strconv.Quote(dbDir)+`}`); err == nil {
		t.Error("files.list lists the media database's folder")
	}
}

func TestMediaHistoryCutsLongTextOnACharacterBoundary(t *testing.T) {
	s := strings.Repeat("a", 499) + "ü"
	if got := cutText(s, 500); got != strings.Repeat("a", 499)+"…" {
		t.Fatalf("%q", got)
	}
	if got := cutText("short", 500); got != "short" {
		t.Fatalf("%q", got)
	}
}
