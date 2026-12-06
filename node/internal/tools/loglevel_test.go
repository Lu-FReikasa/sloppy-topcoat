package tools

import (
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestLineLevelReadsTheUsualMarkers(t *testing.T) {
	for line, want := range map[string]int{
		"[2026-12-06 10:00:00.000 +01:00] [ERR] [12] MediaBrowser.Providers: probe failed":                 levelError,
		"[2026-12-06 10:00:00.000 +01:00] [WRN] [7] Tmdb: no TmdbId for an error-free item":                levelWarning,
		"[2026-12-06 10:00:00.000 +01:00] [FTL] [1] Main: unhandled":                                       levelCritical,
		"[2026-12-06 10:00:00.000 +01:00] [INF] [3] Startup: 0 errors":                                     levelInfo,
		"Dec 01, 2026 18:12:48.322 [0x7f12] ERROR - Transcoder: exited with code 1":                        levelError,
		"Dec 01, 2026 18:12:48.322 [0x7f12] WARN - slow request":                                           levelWarning,
		"Dec 01, 2026 18:12:48.322 [0x7f12] DEBUG - Request: GET /error/page":                              levelDebug,
		"2026-12-06 10:00:00,123 - backup.run - WARNING - retrying":                                        levelWarning,
		"2026-12-06 10:00:00,123 - backup.run - CRITICAL - disk gone":                                      levelCritical,
		`t=2026-12-06T10:00:00Z lvl=eror msg="query failed"`:                                               levelError,
		`time="2026-12-06T10:00:00Z" level=warning msg="ERROR in the message text"`:                        levelWarning,
		`{"msg":"failed to renew","ts":1733479200,"level":"error"}`:                                        levelError,
		`{"severity":"WARNING","message":"ok"}`:                                                            levelWarning,
		"2026-12-06T10:00:00Z [error] 42#42: *1 connect() failed":                                          levelError,
		"   at System.IO.FileStream.ValidateHandle(SafeFileHandle handle)":                                 levelUnmarked,
		"2026-12-06 10:00:00 the job finished without an error":                                            levelUnmarked,
		"2026-12-06 10:00:00 errors=0 warnings=3":                                                          levelUnmarked,
		strings.Repeat("x", levelHead) + " ERROR far into the message is part of the message, not a level": levelUnmarked,
	} {
		if got := lineLevel(line); got != want {
			t.Errorf("%q: level %s, want %s", line, levelNames[got], levelNames[want])
		}
	}
}

// a Jellyfin-like day (#530, live U5): a few errors under many warnings of one plug-in
func jellyfinDir(t *testing.T) string {
	t.Helper()
	root, _ := filesTree(t)
	dir := filepath.Join(root, "jellyfin")
	if err := os.MkdirAll(dir, 0o750); err != nil {
		t.Fatal(err)
	}
	var b strings.Builder
	for i := range 40 {
		fmt.Fprintf(&b, "[2026-12-06 10:%02d:00.000 +01:00] [WRN] [7] Tmdb: no TmdbId for item %d, an error-free warning\n", i, i)
		if i%10 == 0 {
			fmt.Fprintf(&b, "[2026-12-06 10:%02d:30.000 +01:00] [ERR] [12] ProbeProvider: ffprobe failed for item %d\n", i, i)
			b.WriteString("   at MediaBrowser.Probe.Run()\n")
		}
		fmt.Fprintf(&b, "[2026-12-06 10:%02d:40.000 +01:00] [INF] [3] Scan: item %d done\n", i, i)
	}
	b.WriteString("[2026-12-06 10:59:00.000 +01:00] [FTL] [1] Main: database locked\n")
	if err := os.WriteFile(filepath.Join(dir, "log_20261206.log"), []byte(b.String()), 0o600); err != nil {
		t.Fatal(err)
	}
	return dir
}

func TestFilesSearchLevelKeepsErrorsAndCountsTheRest(t *testing.T) {
	dir := jellyfinDir(t)
	o := Options{ReadRoots: []string{filepath.Dir(dir)}}
	// level alone, no pattern: the errors and the fatal line, not the warnings that say "error"
	out, err := invoke(t, o, "files.search", mustJSON(map[string]any{"path": dir, "level": "error", "max_matches": 50}))
	if err != nil {
		t.Fatal(err)
	}
	if out["matches"] != float64(5) {
		t.Fatalf("want 4 errors + 1 fatal: %v", out)
	}
	if s := mustJSON(out["files"]); strings.Contains(s, "[WRN]") || strings.Contains(s, "[INF]") || strings.Contains(s, "   at ") {
		t.Fatalf("a line below error came along: %s", s)
	}
	lv := out["levels"].(map[string]any)
	if lv["warning"] != float64(40) || lv["error"] != float64(4) || lv["critical"] != float64(1) || lv["info"] != float64(40) || lv["unmarked"] != float64(4) {
		t.Fatalf("levels: %v", lv)
	}
	if out["level"] != "error and worse" {
		t.Fatalf("%v", out["level"])
	}
	// a text search for "error" hits the warnings that say it; with level they drop out
	out, _ = invoke(t, o, "files.search", mustJSON(map[string]any{"path": dir, "pattern": "error"}))
	if out["matches"] != float64(40) {
		t.Fatalf("plain text: %v", out["matches"])
	}
	out, _ = invoke(t, o, "files.search", mustJSON(map[string]any{"path": dir, "pattern": "item", "level": "warning", "mode": "counts"}))
	if out["matches"] != float64(44) {
		t.Fatalf("warning and worse with a pattern: %v", out)
	}
	// nothing of that level: a note says why, and the counts still show what is there
	out, _ = invoke(t, o, "files.search", mustJSON(map[string]any{"path": dir, "pattern": "Scan:", "level": "error"}))
	if out["matches"] != float64(0) || !strings.Contains(fmt.Sprint(out["note"]), "no line of this level") || out["levels"].(map[string]any)["info"] != float64(40) {
		t.Fatalf("%v", out)
	}
}

func TestFilesSearchLevelNoteWhenNoLineHasAMarker(t *testing.T) {
	dir := searchTree(t)
	o := Options{ReadRoots: []string{filepath.Dir(dir)}}
	out, err := invoke(t, o, "files.search", mustJSON(map[string]any{"path": dir, "pattern": "directPlay", "level": "error"}))
	if err != nil {
		t.Fatal(err)
	}
	if out["matches"] != float64(0) || !strings.Contains(fmt.Sprint(out["note"]), "no line here carries a level marker") {
		t.Fatalf("%v", out)
	}
}

func TestSearchLevelInputs(t *testing.T) {
	dir := jellyfinDir(t)
	o := Options{ReadRoots: []string{filepath.Dir(dir)}}
	for _, bad := range []map[string]any{
		{"path": dir},
		{"path": dir, "level": "debug"},
		{"path": dir, "level": "error", "pattern": "  "},
		{"path": dir, "level": ""},
	} {
		var ie *InputError
		if _, err := invoke(t, o, "files.search", mustJSON(bad)); !errors.As(err, &ie) {
			t.Errorf("files.search %v: want an input error, got %v", bad, err)
		}
	}
	h, _ := healthHost(t)
	for _, bad := range []string{`{"level":"info"}`, `{"level":"error","pattern":"  "}`, `{"level":7}`} {
		var ie *InputError
		if _, err := invoke(t, h, "logs.search", bad); !errors.As(err, &ie) {
			t.Errorf("logs.search %s: want an input error, got %v", bad, err)
		}
	}
}

func TestLogsSearchLevelFiltersContainersAndAsksTheJournalForThePriority(t *testing.T) {
	o, _ := healthHost(t)
	cmd := o.Commander.(*fakeCommander)
	out, err := invoke(t, o, "logs.search", `{"level":"error","since":"2h"}`)
	if err != nil {
		t.Fatal(err)
	}
	if args := strings.Join(cmd.calls[len(cmd.calls)-1], " "); !strings.Contains(args, "-p err") {
		t.Fatalf("journalctl %q lacks -p err", args)
	}
	// the containers: only "ERROR connect …" carries a marker; the journal's lines all count, as
	// journalctl -p err returned them (the fake ignores -p)
	counts := out["counts"].(map[string]any)
	if counts["container web"] != float64(1) || counts["container db"] != nil || out["total_matches"] != float64(4) {
		t.Fatalf("%v", out)
	}
	if strings.Contains(fmt.Sprint(out), "pa55w0rd") {
		t.Fatal("not masked")
	}
	lv := out["levels"].(map[string]any)
	if lv["error"] != float64(4) || lv["unmarked"] != float64(4) {
		t.Fatalf("levels: %v", lv)
	}
	// without a level the journal is not narrowed, and the matches are still counted per level
	out, _ = invoke(t, o, "logs.search", `{"pattern":"error","since":"2h"}`)
	if args := strings.Join(cmd.calls[len(cmd.calls)-1], " "); strings.Contains(args, "-p ") {
		t.Fatalf("journalctl %q has -p without a level", args)
	}
	if out["level"] != nil || out["levels"].(map[string]any)["error"] != float64(1) {
		t.Fatalf("%v", out)
	}
}
