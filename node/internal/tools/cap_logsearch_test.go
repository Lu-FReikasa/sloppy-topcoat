package tools

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// a media server's log in its own format: one playback as several requests of one session
const plexLike = `Dec 01, 2026 16:57:47.928 [1] DEBUG - Content-Length of /media/Films/LA.mkv is 69024143474 (of total: 69024143474).
Dec 01, 2026 16:57:49.189 [1] DEBUG - Content-Length of /media/Films/LA.mkv is 2675 (of total: 69024143474).
Dec 01, 2026 16:57:49.205 [2] DEBUG - Content-Length of /media/Films/LA.mkv is 69024135582 (of total: 69024143474).
Dec 01, 2026 18:12:48.322 [3] DEBUG - Request: [10.0.0.5:1 (WAN)] GET /video/:/transcode/universal/decision?directPlay=1&session=976347e5-d220-45a3-9ac7-457a47406d85 #d4cc
Dec 01, 2026 18:12:48.323 [3] DEBUG - [Req#d4cc/Transcode] Found session GUID of 976347e5-d220-45a3-9ac7-457a47406d85 in session start.
Dec 01, 2026 18:12:48.349 [3] DEBUG - [Req#d4cc/Transcode] Streaming Resource: Reached Decision codes=(MDE=1000,Direct play OK.)
Dec 01, 2026 18:12:51.000 [4] DEBUG - an unrelated line #beef
Dec 01, 2026 18:12:52.072 [4] DEBUG - Request: [10.0.0.5:1 (WAN)] GET /video/:/transcode/universal/decision?directPlay=0&session=976347e5-d220-45a3-9ac7-457a47406d85 #d4ea
Dec 01, 2026 18:12:52.107 [4] DEBUG - [Req#d4ea/Transcode] MDE: La (1998): Direct Play is disabled
Dec 01, 2026 18:12:52.368 [5] DEBUG - [Req#d4f6/Transcode/976347e5-d220-45a3-9ac7-457a47406d85/TPU] Using local file path instead of URL: /media/Films/LA.mkv
`

func plexDir(t *testing.T) string {
	t.Helper()
	root, _ := filesTree(t)
	dir := filepath.Join(root, "plex")
	if err := os.MkdirAll(dir, 0o750); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, "Server.4.log"), []byte(plexLike), 0o600); err != nil {
		t.Fatal(err)
	}
	return dir
}

func TestRelatedFollowsAPlaybackFromItsFileToItsDecisions(t *testing.T) {
	dir := plexDir(t)
	o := Options{ReadRoots: []string{filepath.Dir(dir)}}
	out, err := invoke(t, o, "files.search", mustJSON(map[string]any{"path": dir, "pattern": "Using local file path", "all": []string{"LA.mkv"}, "related": true}))
	if err != nil {
		t.Fatal(err)
	}
	all := mustJSON(out)
	for _, want := range []string{"directPlay=0", "Reached Decision", "MDE: La (1998): Direct Play is disabled", "directPlay=1"} {
		if !strings.Contains(all, want) {
			t.Errorf("related misses %q:\n%s", want, all)
		}
	}
	if strings.Contains(all, "unrelated line") {
		t.Errorf("an unrelated line came along: %s", all)
	}
}

func TestRepeatsAreCollapsedAndTermsMustAllMatch(t *testing.T) {
	dir := plexDir(t)
	o := Options{ReadRoots: []string{filepath.Dir(dir)}}
	out, err := invoke(t, o, "files.search", mustJSON(map[string]any{"path": dir, "pattern": "Content-Length", "all": []string{"LA.mkv"}}))
	if err != nil {
		t.Fatal(err)
	}
	f := out["files"].([]any)[0].(map[string]any)
	shown := f["shown"].([]any)
	if f["matches"].(float64) != 3 || len(shown) != 1 || shown[0].(map[string]any)["repeats"].(float64) != 2 {
		t.Fatalf("repeats not collapsed: %v", f)
	}
	out, _ = invoke(t, o, "files.search", mustJSON(map[string]any{"path": dir, "pattern": "Content-Length", "all": []string{"other.mkv"}}))
	if out["matches"].(float64) != 0 {
		t.Errorf("a line without every term matched: %v", out)
	}
}

func TestSinceUntilUseTheLinesOwnTimeStamps(t *testing.T) {
	dir := plexDir(t)
	loc := time.Local
	time.Local = time.UTC // the lines' stamps have no zone: read them in UTC for the test
	t.Cleanup(func() { time.Local = loc })
	o := Options{ReadRoots: []string{filepath.Dir(dir)}}
	out, err := invoke(t, o, "files.search", mustJSON(map[string]any{"path": dir, "pattern": "decision", "since": "2026-12-01 18:12:50", "until": "2026-12-01 18:13:00"}))
	if err != nil {
		t.Fatal(err)
	}
	all := mustJSON(out)
	if out["matches"].(float64) != 1 || !strings.Contains(all, "directPlay=0") {
		t.Errorf("time window: %s", all)
	}
	out, _ = invoke(t, o, "files.search", mustJSON(map[string]any{"path": dir, "pattern": "LA.mkv", "mode": "counts"}))
	hours := out["per_hour"].(map[string]any)
	if hours["2026-12-01 16:00"].(float64) != 3 || hours["2026-12-01 18:00"].(float64) != 1 {
		t.Errorf("per hour: %v", hours)
	}
	if strings.Contains(mustJSON(out), "Content-Length") {
		t.Error("counts mode returned lines")
	}
}

func TestLineTimeReadsTheUsualFormats(t *testing.T) {
	for _, l := range []string{
		"Dec 01, 2026 18:12:48.322 [1] DEBUG - x",
		"[2026-12-04 10:33:38.908 +01:00] [ERR] x",
		"2026-12-04T09:33:38Z level=info",
		"2026-12-04 10:33:38,123 INFO x",
	} {
		if _, ok := lineTime(l); !ok {
			t.Errorf("no time in %q", l)
		}
	}
	if tm, _ := lineTime("[2026-12-04 10:33:38.908 +01:00] x"); tm.UTC().Hour() != 9 {
		t.Errorf("zone ignored: %v", tm)
	}
}

func TestRelatedIgnoresTheSameShortIDOnAnotherDay(t *testing.T) {
	dir := plexDir(t)
	later := "Dec 03, 2026 19:48:44.414 [9] DEBUG - [Req#d4cc/Transcode] another playback two days later\n"
	f, err := os.OpenFile(filepath.Join(dir, "Server.4.log"), os.O_APPEND|os.O_WRONLY, 0o600)
	if err != nil {
		t.Fatal(err)
	}
	_, _ = f.WriteString(later)
	_ = f.Close()
	o := Options{ReadRoots: []string{filepath.Dir(dir)}}
	out, err := invoke(t, o, "files.search", mustJSON(map[string]any{"path": dir, "pattern": "Using local file path", "related": true}))
	if err != nil {
		t.Fatal(err)
	}
	all := mustJSON(out)
	if strings.Contains(all, "two days later") || !strings.Contains(all, "directPlay=0") {
		t.Errorf("related must stay near the match: %s", all)
	}
}
