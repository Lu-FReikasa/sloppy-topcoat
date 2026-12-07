package tools

import (
	"context"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func logDir(t *testing.T, files map[string]string) (string, Options) {
	t.Helper()
	root, _ := filesTree(t)
	dir := filepath.Join(root, "logs")
	if err := os.MkdirAll(dir, 0o750); err != nil {
		t.Fatal(err)
	}
	age := time.Duration(len(files)) * time.Hour
	names := make([]string, 0, len(files))
	for n := range files {
		names = append(names, n)
	}
	// the files get their age from their name's order: a.log is the oldest
	for _, n := range sortedStrings(names) {
		p := filepath.Join(dir, n)
		if err := os.WriteFile(p, []byte(files[n]), 0o600); err != nil {
			t.Fatal(err)
		}
		mt := time.Now().Add(-age)
		if err := os.Chtimes(p, mt, mt); err != nil {
			t.Fatal(err)
		}
		age -= time.Hour
	}
	return dir, Options{ReadRoots: []string{root}}
}

func sortedStrings(s []string) []string {
	out := append([]string(nil), s...)
	for i := range out {
		for j := i + 1; j < len(out); j++ {
			if out[j] < out[i] {
				out[i], out[j] = out[j], out[i]
			}
		}
	}
	return out
}

// related follows the shown (newest) matches, not the oldest ones of a busy log
func TestRelatedFollowsTheShownMatches(t *testing.T) {
	var b strings.Builder
	for i := range 60 {
		fmt.Fprintf(&b, "2026-12-01 10:%02d:00 Using local file path /media/a.mkv [Req#a%03d]\n", i, i)
		fmt.Fprintf(&b, "2026-12-01 10:%02d:01 [Req#a%03d] old decision\n", i, i)
	}
	b.WriteString("2026-12-01 18:00:00 Using local file path /media/a.mkv [Req#beef]\n")
	b.WriteString("2026-12-01 18:00:01 [Req#beef] the decision that matters\n")
	dir, o := logDir(t, map[string]string{"server.log": b.String()})
	out, err := invoke(t, o, "files.search", mustJSON(map[string]any{"path": dir, "pattern": "Using local file path", "related": true, "max_matches": 1}))
	if err != nil {
		t.Fatal(err)
	}
	all := mustJSON(out)
	if !strings.Contains(all, "the decision that matters") {
		t.Errorf("related misses the shown match's request: %s", all)
	}
	if strings.Contains(all, "old decision") {
		t.Errorf("related follows matches that are not shown: %s", all)
	}
}

// repeats a shown line collapsed are not listed again as related lines
func TestRelatedLeavesOutCollapsedRepeats(t *testing.T) {
	log := "2026-12-01 10:00:00 [Req#d4cc] Content-Length is 1\n" +
		"2026-12-01 10:00:01 [Req#d4cc] Content-Length is 2\n" +
		"2026-12-01 10:00:02 [Req#d4cc] Content-Length is 3\n" +
		"2026-12-01 10:00:03 [Req#d4cc] decision\n"
	dir, o := logDir(t, map[string]string{"server.log": log})
	out, err := invoke(t, o, "files.search", mustJSON(map[string]any{"path": dir, "pattern": "Content-Length", "related": true}))
	if err != nil {
		t.Fatal(err)
	}
	f := out["files"].([]any)[0].(map[string]any)
	rel, _ := f["related"].([]any)
	if len(rel) != 1 || !strings.Contains(mustJSON(rel), "decision") {
		t.Errorf("want only the decision as related, got %s", mustJSON(f))
	}
}

// a file larger than the per-file budget is read from its end, where the newest lines are, and the
// offsets point at the lines
func TestFilesSearchReadsTheEndOfAHugeFile(t *testing.T) {
	if testing.Short() {
		t.Skip("writes 65 MiB")
	}
	root, _ := filesTree(t)
	p := filepath.Join(root, "huge.log")
	f, err := os.Create(p)
	if err != nil {
		t.Fatal(err)
	}
	line := strings.Repeat("x", 1023) + "\n"
	chunk := strings.Repeat(line, 1024)
	_, _ = f.WriteString("old needle\n")
	for range 65 {
		_, _ = f.WriteString(chunk)
	}
	_, _ = f.WriteString("new needle\n")
	_ = f.Close()
	// 64 MiB take longer than invoke's 5 s under -race: a call of its own, with room to finish
	o := Options{ReadRoots: []string{root}, searchTime: 2 * time.Minute}
	c, _ := NewRegistry(o).Get("files.search")
	ctx, cancel := context.WithTimeout(WithPersonURL(context.Background()), 2*time.Minute)
	defer cancel()
	raw, err := c.Invoke(ctx, json.RawMessage(mustJSON(map[string]any{"path": p, "pattern": "needle"})))
	if err != nil {
		t.Fatal(err)
	}
	var out map[string]any
	if err := json.Unmarshal(raw, &out); err != nil {
		t.Fatal(err)
	}
	sf := out["files"].([]any)[0].(map[string]any)
	all := mustJSON(sf)
	if !strings.Contains(all, "new needle") || strings.Contains(all, "old needle") || sf["from_byte"] == nil {
		t.Fatalf("want the end of the file: %s", all)
	}
	hit := sf["shown"].([]any)[0].(map[string]any)
	off := int64(hit["offset"].(float64))
	b := make([]byte, 10)
	rf, _ := os.Open(p)
	defer rf.Close()
	if _, err := rf.ReadAt(b, off); err != nil || string(b) != "new needle" {
		t.Errorf("offset %d points at %q", off, b)
	}
}

// since=today means the node's day, like the lines' zone-less stamps
func TestSinceTodayIsTheLocalDay(t *testing.T) {
	loc := time.Local
	time.Local = time.FixedZone("UTC+1", 3600)
	t.Cleanup(func() { time.Local = loc })
	dir, o := logDir(t, map[string]string{"server.log": "2026-12-03 23:30:00 needle yesterday\n2026-12-04 00:30:00 needle after midnight\n"})
	o.Now = func() time.Time { return time.Date(2026, 12, 4, 8, 0, 0, 0, time.Local) }
	out, err := invoke(t, o, "files.search", mustJSON(map[string]any{"path": dir, "pattern": "needle", "since": "today"}))
	if err != nil {
		t.Fatal(err)
	}
	all := mustJSON(out)
	if out["matches"].(float64) != 1 || !strings.Contains(all, "after midnight") {
		t.Errorf("since=today: %s", all)
	}
	got, _, _ := parseWhenIn("2026-12-04 07:30", o.now(), time.Local)
	if got.UTC().Hour() != 6 {
		t.Errorf("a zone-less time must be local: %v", got)
	}
}

// the time budget ends a search with what it found and an until to go on with
func TestFilesSearchStopsAtItsTimeBudgetAndSaysWhereToGoOn(t *testing.T) {
	loc := time.Local
	time.Local = time.UTC
	t.Cleanup(func() { time.Local = loc })
	files := map[string]string{
		"a.log": "2026-12-01 08:00:00 needle oldest\n",
		"b.log": "2026-12-02 08:00:00 needle older\n",
		"c.log": "2026-12-03 08:00:00 needle newest\n2026-12-03 09:00:00 more\n",
	}
	dir, o := logDir(t, files)
	// the budget ends right after the first file; a 50 ms budget with an 80 ms sleep ran out before
	// the first file on a slow Windows runner (CI on #564's base)
	o.searchAfterFile = func(endBudget func()) { endBudget() }
	out, err := invoke(t, o, "files.search", mustJSON(map[string]any{"path": dir, "pattern": "needle"}))
	if err != nil {
		t.Fatal(err)
	}
	all := mustJSON(out)
	if out["cut"] != "time" || out["files_searched"].(float64) != 1 || !strings.Contains(all, "needle newest") || strings.Contains(all, "needle older") {
		t.Fatalf("time cut: %s", all)
	}
	next, _ := out["next"].(string)
	if !strings.HasPrefix(next, "until=2026-12-03T08:00:00Z") {
		t.Fatalf("next: %q", next)
	}
	// the next call with that until skips the newest file unread and goes on with the older ones
	o.searchAfterFile = nil
	until := strings.Fields(strings.TrimPrefix(next, "until="))[0]
	out, err = invoke(t, o, "files.search", mustJSON(map[string]any{"path": dir, "pattern": "needle", "until": until}))
	if err != nil {
		t.Fatal(err)
	}
	all = mustJSON(out)
	if after, _ := out["files_after_until"].(float64); after != 1 || strings.Contains(all, "needle newest") {
		t.Errorf("the newest file was read again: %s", all)
	}
	if out["cut"] != nil || !strings.Contains(all, "needle older") || !strings.Contains(all, "needle oldest") {
		t.Errorf("the next call: %s", all)
	}
}

// a time stamp followed by a number is not read as a zone
func TestLineTimeTakesNoNumberForAZone(t *testing.T) {
	loc := time.Local
	time.Local = time.UTC
	t.Cleanup(func() { time.Local = loc })
	tm, ok := lineTime("2026-12-04 10:33:38 -1234 bytes left")
	if !ok || tm.Hour() != 10 || tm.Minute() != 33 {
		t.Errorf("got %v", tm)
	}
	if tm, _ := lineTime("2026-12-04T10:33:38+0100 x"); tm.UTC().Hour() != 9 {
		t.Errorf("a compact zone: %v", tm)
	}
}

// looking for the first stamps of the files (until) stops with the time budget too: a large
// folder whose files all start after until must not run into the hub's timeout
func TestFilesSearchUntilLookupStopsAtTheTimeBudget(t *testing.T) {
	files := map[string]string{}
	for i := range 20 {
		files[fmt.Sprintf("f%02d.log", i)] = "2026-12-03 08:00:00 needle\n"
	}
	dir, o := logDir(t, files)
	// a budget that is over before the call starts: a budget of 1ns raced the context's timer, which
	// fires on its own goroutine, and Windows' coarse clock often had not moved past it yet, so the
	// first stamp was read before the cut (CI on #564)
	o.searchTime = -1
	out, err := invoke(t, o, "files.search", mustJSON(map[string]any{"path": dir, "pattern": "needle", "until": "2026-12-01T00:00:00Z"}))
	if err != nil {
		t.Fatal(err)
	}
	next, _ := out["next"].(string)
	if out["cut"] != "time" || out["files_searched"].(float64) != 0 || !strings.Contains(next, "start before until") {
		t.Errorf("want a time cut while looking for files: %s", mustJSON(out))
	}
	if n, _ := out["files_after_until"].(float64); n != 0 {
		t.Errorf("first stamps were read after the budget ended: %s", mustJSON(out))
	}
}
