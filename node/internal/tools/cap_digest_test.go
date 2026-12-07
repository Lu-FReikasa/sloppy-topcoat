package tools

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"
)

// The fixtures in testdata/digest follow the documented Plex and Jellyfin formats with placeholder
// names; real output is UNVERIFIED on real hardware until the first live run (D133 §9).

var digestNow = mustTime("2026-12-07T12:00:00Z")

// digestFiles copies the fixtures into a released folder and returns options for a node that
// reads them as configured sources.
func digestFiles(t *testing.T, sources ...LogSource) (Options, string) {
	t.Helper()
	root := longTempDir(t)
	for _, name := range []string{"jellyfin.log", "plex.log"} {
		b, err := os.ReadFile(filepath.Join("testdata", "digest", name))
		if err != nil {
			t.Fatal(err)
		}
		dir := filepath.Join(root, strings.TrimSuffix(name, ".log"))
		if err := os.MkdirAll(dir, 0o755); err != nil {
			t.Fatal(err)
		}
		writeLog(t, filepath.Join(dir, "log_20261207.log"), string(b))
	}
	for i := range sources {
		for j, f := range sources[i].Files {
			sources[i].Files[j] = filepath.Join(root, filepath.FromSlash(f))
		}
	}
	return Options{ReadRoots: []string{root}, LogSources: sources, NoSystemd: true, Now: func() time.Time { return digestNow }}, root
}

// longTempDir is a temp folder by its long name: Windows hands out C:\Users\RUNNER~1\…, and a short
// (8.3) name is a form the file checks refuse.
func longTempDir(t *testing.T) string {
	t.Helper()
	dir, err := filepath.EvalSymlinks(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	return dir
}

// writeLog writes a log file whose modification time is the tests' "now" (logs.digest skips files
// that were last written before the window).
func writeLog(t *testing.T, path, text string) {
	t.Helper()
	if err := os.WriteFile(path, []byte(text), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := os.Chtimes(path, digestNow, digestNow); err != nil {
		t.Fatal(err)
	}
}

// invokeLong calls logs.digest with a time budget of a minute: a test that reads the 8 MiB of a
// source takes several seconds under -race on a loaded CI machine.
func invokeLong(t *testing.T, o Options, input string) (map[string]any, error) {
	t.Helper()
	o.digestTime = time.Minute
	c, ok := NewRegistry(o).Get("logs.digest")
	if !ok {
		t.Fatal("logs.digest is not offered")
	}
	ctx, cancel := context.WithTimeout(context.Background(), time.Minute)
	defer cancel()
	raw, err := c.Invoke(ctx, json.RawMessage(input))
	if err != nil {
		return nil, err
	}
	var out map[string]any
	if err := json.Unmarshal(raw, &out); err != nil {
		t.Fatal(err)
	}
	return out, nil
}

// utcLocal reads zone-less stamps (Plex) as UTC for the length of a test.
func utcLocal(t *testing.T) {
	t.Helper()
	old := time.Local
	time.Local = time.UTC
	t.Cleanup(func() { time.Local = old })
}

func source(out map[string]any, name string) map[string]any {
	for _, s := range out["sources"].([]any) {
		if m := s.(map[string]any); m["name"] == name {
			return m
		}
	}
	return nil
}

func templatesOf(s map[string]any) []map[string]any {
	var out []map[string]any
	for _, t := range s["templates"].([]any) {
		out = append(out, t.(map[string]any))
	}
	return out
}

func eventKinds(s map[string]any) []string {
	var out []string
	for _, e := range s["events"].([]any) {
		out = append(out, e.(map[string]any)["kind"].(string))
	}
	return out
}

func TestTemplatesAreStableAndTakeNoValues(t *testing.T) {
	a := templateOf(`Failed to fetch http://10.0.0.5:32400/library/metadata/1234 from 10.0.0.21:5123 after 3 attempts, session 3f2a9c1e-55aa-4b0e-9d1e-0c9f1a2b3c4d took 1500 ms, file "/media/a b.mkv" id 0x7f3a hash 9f86d081884c7d65`)
	b := templateOf(`Failed to fetch http://10.0.0.9:32400/library/metadata/98765 from 10.0.0.22:80 after 12 attempts, session 0c9f1a2b-55aa-4b0e-9d1e-3f2a9c1e3c4d took 20 ms, file "/media/other.mkv" id 0x1 hash 0123456789abcdef`)
	if a != b {
		t.Fatalf("the same kind of line gives one template:\n%s\n%s", a, b)
	}
	for _, v := range []string{"10.0.0.5", "1234", "3f2a9c1e", "1500", "a b.mkv", "0x7f3a", "9f86d081884c7d65"} {
		if strings.Contains(a, v) {
			t.Errorf("template holds the value %q: %s", v, a)
		}
	}
	for _, want := range []string{"<url>", "<ip>", "<uuid>", "<dur>", "<str>", "<hex>", "<n>"} {
		if !strings.Contains(a, want) {
			t.Errorf("template lacks %s: %s", want, a)
		}
	}
	if templateKey("plex", "", levelError, a) != templateKey("plex", "", levelError, b) ||
		templateKey("plex", "", levelError, a) == templateKey("plex", "", levelWarning, a) {
		t.Fatal("the key follows kind, component, level and template")
	}
	// words of hex letters and the mask's markers stay as they are
	if got := templateOf("accessed defaced «masked:secret_key» 42"); got != "accessed defaced «masked:secret_key» <n>" {
		t.Fatalf("%q", got)
	}
	// a path after a key and a quoted word after a space; an apostrophe inside a word is no quote
	if got := templateOf("can't open path=/var/lib/x.db for 'jellyfin'"); got != "can't open path=<path> for <str>" {
		t.Fatalf("%q", got)
	}
}

func TestLogsDigestSummarisesAJellyfinLog(t *testing.T) {
	o, _ := digestFiles(t, LogSource{Name: "jellyfin", Kind: "jellyfin", Files: []string{"jellyfin/log_*.log"}})
	out, err := invoke(t, o, "logs.digest", `{"since":"2026-12-07"}`)
	if err != nil {
		t.Fatal(err)
	}
	s := source(out, "jellyfin")
	if s == nil || s["ok"] != true {
		t.Fatalf("%v", out)
	}
	tot := s["totals"].(map[string]any)
	// the line before the window and the stack-trace lines are not counted; the two events are not either
	if tot["error"] != float64(2) || tot["warning"] != float64(3) || tot["info"] != float64(2) {
		t.Fatalf("totals %v", tot)
	}
	tpls := templatesOf(s)
	if len(tpls) != 2 || s["templates_total"] != float64(2) {
		t.Fatalf("warning and worse: one error and one warning template: %v", tpls)
	}
	e, w := tpls[0], tpls[1]
	if e["level"] != "error" || e["count"] != float64(2) || e["component"] != "MediaBrowser.XbmcMetadata.Savers.MovieNfoSaver" ||
		e["template"] != "Error saving metadata for <path>" {
		t.Fatalf("error template %v", e)
	}
	if e["first"] != "2026-12-07T10:33:38Z" || e["last"] != "2026-12-07T10:40:02Z" || !strings.Contains(e["sample"].(string), "Other Film") {
		t.Fatalf("first, last and the newest sample: %v", e)
	}
	if w["level"] != "warning" || w["count"] != float64(3) || !strings.Contains(w["template"].(string), "<str>") {
		t.Fatalf("warning template %v", w)
	}
	if got := eventKinds(s); strings.Join(got, ",") != "server_start,library_scan_finished" {
		t.Fatalf("events %v", got)
	}
	if sc := s["scanned"].(map[string]any); sc["files"] != float64(1) || sc["from"] != "2026-12-07T08:00:01Z" || s["cut"] != nil {
		t.Fatalf("scanned %v cut %v", sc, s["cut"])
	}
	// min_level=error leaves the warnings out of the templates, not out of the totals
	out, _ = invoke(t, o, "logs.digest", `{"since":"2026-12-07","min_level":"error"}`)
	s = source(out, "jellyfin")
	if tpls := templatesOf(s); len(tpls) != 1 || s["totals"].(map[string]any)["warning"] != float64(3) {
		t.Fatalf("%v", s)
	}
	// info keeps the info lines too; max_templates cuts, templates_total says how many there were
	out, _ = invoke(t, o, "logs.digest", `{"since":"2026-12-07","min_level":"info","max_templates":1}`)
	s = source(out, "jellyfin")
	if tpls := templatesOf(s); len(tpls) != 1 || tpls[0]["level"] != "error" || s["templates_total"] != float64(4) {
		t.Fatalf("%v", s)
	}
}

func TestLogsDigestMasksAPlexTokenBeforeTemplating(t *testing.T) {
	utcLocal(t)
	o, _ := digestFiles(t, LogSource{Name: "plex", Kind: "plex", Files: []string{"plex/log_*.log"}})
	out, err := invoke(t, o, "logs.digest", `{"since":"2026-12-07"}`)
	if err != nil {
		t.Fatal(err)
	}
	b, _ := json.Marshal(out)
	if strings.Contains(string(b), "abcdEFGH1234ijklMNOP") {
		t.Fatalf("the token leaked: %s", b)
	}
	s := source(out, "plex")
	tpls := templatesOf(s)
	if len(tpls) != 2 || tpls[0]["level"] != "error" || tpls[0]["count"] != float64(2) {
		t.Fatalf("two fetch errors of different requests are one template: %v", tpls)
	}
	if tpls[0]["template"] != "[Req#<hex>] Failed to fetch <url>«masked:secret_key» after <n> attempts" {
		t.Fatalf("masked first, then templated: %v", tpls[0]["template"])
	}
	if tpls[1]["component"] != "Transcoder" || tpls[1]["template"] != "Took <dur> to start session <uuid>" {
		t.Fatalf("component and template of the warning: %v", tpls[1])
	}
	if got := eventKinds(s); strings.Join(got, ",") != "server_start,library_scan_finished" {
		t.Fatalf("events %v", got)
	}
	if tot := s["totals"].(map[string]any); tot["debug"] != float64(1) || tot["error"] != float64(2) {
		t.Fatalf("totals %v", tot)
	}
	// the key does not depend on the call
	again, _ := invoke(t, o, "logs.digest", `{"since":"2026-12-07T09:00:00Z"}`)
	if k := templatesOf(source(again, "plex"))[0]["key"]; k != tpls[0]["key"] {
		t.Fatalf("key %v vs %v", k, tpls[0]["key"])
	}
}

func TestLogsDigestReportsContainerRestartsWithTheErrorLine(t *testing.T) {
	f := newFakeDocker(t)
	f.list = `[{"Id":"aaaaaaaaaaaa1111","Names":["/crashy"],"Image":"busybox","State":"restarting","Status":"Restarting (1) 5 seconds ago"},` +
		`{"Id":"bbbbbbbbbbbb2222","Names":["/web"],"Image":"nginx","State":"running","Status":"Up 3 days"}]`
	f.inspect["aaaaaaaaaaaa1111"] = `{"RestartCount":3,"State":{"Running":false,"ExitCode":1,"StartedAt":"2026-12-07T11:58:00.5Z","FinishedAt":"2026-12-07T11:58:01Z"},"Config":{"Tty":false}}`
	f.inspect["crashy"] = f.inspect["aaaaaaaaaaaa1111"]
	f.inspect["bbbbbbbbbbbb2222"] = `{"RestartCount":0,"State":{"Running":true,"StartedAt":"2026-12-04T08:00:00Z","FinishedAt":"0001-01-01T00:00:00Z"},"Config":{"Tty":false}}`
	f.inspect["web"] = f.inspect["bbbbbbbbbbbb2222"]
	f.logs["crashy"] = frames(
		[2]string{"err", "2026-12-07T11:50:00.1Z ERROR cannot open /data/state.db: permission denied\n"},
		[2]string{"err", "2026-12-07T11:54:00.1Z ERROR cannot open /data/state.db: permission denied\n"},
		[2]string{"err", "2026-12-07T11:58:00.6Z ERROR cannot open /data/state.db: permission denied\n"},
	)
	f.logs["web"] = frames(
		[2]string{"out", "2026-12-07T09:00:00Z GET / 200\n"},
		[2]string{"err", "2026-12-07T09:01:00Z panic: runtime error: index out of range [3] with length 3\n"},
		[2]string{"err", "2026-12-06T09:01:00Z ERROR outside the window\n"},
	)
	o := Options{Docker: f.client(), NoSystemd: true, Now: func() time.Time { return digestNow }}
	out, err := invoke(t, o, "logs.digest", `{}`)
	if err != nil {
		t.Fatal(err)
	}
	s := source(out, "containers")
	if s == nil || s["kind"] != "docker" {
		t.Fatalf("without log_sources the containers are a source: %v", out)
	}
	tpls := templatesOf(s)
	if len(tpls) != 2 {
		t.Fatalf("%v", tpls)
	}
	if tpls[0]["component"] != "crashy" || tpls[0]["count"] != float64(3) || tpls[0]["template"] != "ERROR cannot open <path> permission denied" &&
		tpls[0]["template"] != "ERROR cannot open <path>: permission denied" {
		t.Fatalf("the error line with its count: %v", tpls[0])
	}
	if tpls[1]["component"] != "web" || tpls[1]["level"] != "unmarked" || tpls[1]["hint"] != "error word" {
		t.Fatalf("a panic without a level marker is kept with a hint: %v", tpls[1])
	}
	ev := s["events"].([]any)
	if len(ev) != 2 {
		t.Fatalf("%v", ev)
	}
	r := ev[0].(map[string]any)
	if r["kind"] != "restarted" || r["component"] != "crashy" || r["restart_count"] != float64(3) || r["at"] != "2026-12-07T11:58:00Z" {
		t.Fatalf("restart event %v", r)
	}
	if x := ev[1].(map[string]any); x["kind"] != "exited" || x["exit_code"] != float64(1) {
		t.Fatalf("exit event %v", x)
	}
	if sc := s["scanned"].(map[string]any); sc["containers"] != float64(2) {
		t.Fatalf("%v", sc)
	}
}

// journalFake answers the two journalctl calls of logs.digest: the lines of a level and systemd's own.
type journalFake struct {
	mu    sync.Mutex
	calls [][]string
	lines string
	pid1  string
}

func (j *journalFake) Run(_ context.Context, bin string, args ...string) ([]byte, error) {
	j.mu.Lock()
	defer j.mu.Unlock()
	j.calls = append(j.calls, append([]string{bin}, args...))
	for _, a := range args {
		if a == "_PID=1" {
			return []byte(j.pid1), nil
		}
	}
	return []byte(j.lines), nil
}

func journalJSON(at string, prio int, unit, msg string) string {
	m := map[string]string{"__REALTIME_TIMESTAMP": fmt.Sprint(mustTime(at).UnixMicro()), "PRIORITY": fmt.Sprint(prio),
		"_SYSTEMD_UNIT": unit, "SYSLOG_IDENTIFIER": strings.TrimSuffix(unit, ".service"), "MESSAGE": msg}
	if unit == "init.scope" { // systemd's own lines name the unit they are about
		m["UNIT"], m["SYSLOG_IDENTIFIER"] = strings.SplitN(msg, ":", 2)[0], "systemd"
	}
	b, _ := json.Marshal(m)
	return string(b) + "\n"
}

func TestLogsDigestReadsTheJournalWithFixedArguments(t *testing.T) {
	j := &journalFake{
		lines: journalJSON("2026-12-07T11:00:00Z", 3, "backup.service", "rsync error: some files could not be transferred (code 23)") +
			journalJSON("2026-12-07T10:00:00Z", 3, "backup.service", "rsync error: some files could not be transferred (code 24)") +
			journalJSON("2026-12-07T09:00:00Z", 4, "sshd.service", "Failed password for invalid user from 10.0.0.30 port 50022") +
			fmt.Sprintf(`{"__REALTIME_TIMESTAMP":"%d","PRIORITY":"3","SYSLOG_IDENTIFIER":"raw","MESSAGE":[104,105,255]}`, digestNow.Add(-time.Hour).UnixMicro()) + "\n" +
			`{"__REALTIME_TIMESTAMP":"17650`, // cut by the output cap: dropped
		pid1: journalJSON("2026-12-07T11:00:01Z", 4, "init.scope", "backup.service: Failed with result 'exit-code'.") +
			journalJSON("2026-12-07T11:00:05Z", 6, "init.scope", "backup.service: Scheduled restart job, restart counter is at 2.") +
			journalJSON("2026-12-07T11:00:06Z", 6, "init.scope", "Started backup.service."),
	}
	o := Options{Commander: j, Now: func() time.Time { return digestNow },
		LogSources: []LogSource{{Name: "journal", Kind: "journald", Units: []string{"backup.service", "sshd.service"}}}}
	out, err := invoke(t, o, "logs.digest", `{"since":"6h"}`)
	if err != nil {
		t.Fatal(err)
	}
	s := source(out, "journal")
	if s["ok"] != true || s["totals"].(map[string]any)["error"] != float64(3) {
		t.Fatalf("%v", s)
	}
	tpls := templatesOf(s)
	if tpls[0]["component"] != "backup.service" || tpls[0]["count"] != float64(2) {
		t.Fatalf("%v", tpls)
	}
	if got := eventKinds(s); strings.Join(got, ",") != "unit_failed,unit_restart" {
		t.Fatalf("events %v", got)
	}
	if c := s["events"].([]any)[0].(map[string]any)["component"]; c != "backup.service" {
		t.Fatalf("the event names the unit: %v", c)
	}
	main, pid1 := strings.Join(j.calls[0], " "), strings.Join(j.calls[1], " ")
	for _, want := range []string{"-o json", journalFields, "-r", "-p warning", "--since 2026-12-07 06:00:00 UTC", "--until 2026-12-07 12:00:00 UTC", "-u backup.service", "-u sshd.service"} {
		if !strings.Contains(main, want) {
			t.Errorf("journalctl %q lacks %q", main, want)
		}
	}
	for _, want := range []string{"_PID=1", "UNIT=backup.service", "UNIT=sshd.service"} {
		if !strings.Contains(pid1, want) {
			t.Errorf("journalctl %q lacks %q", pid1, want)
		}
	}
	if strings.Contains(pid1, "-p ") {
		t.Errorf("systemd's lines are read at every level: %q", pid1)
	}
	out, _ = invoke(t, o, "logs.digest", `{"min_level":"error"}`)
	if !strings.Contains(strings.Join(j.calls[2], " "), "-p err") || source(out, "journal")["ok"] != true {
		t.Fatalf("%v", j.calls[2])
	}
}

func TestLogSourcesAreCheckedOneByOne(t *testing.T) {
	outside := longTempDir(t)
	o, root := digestFiles(t,
		LogSource{Name: "jellyfin", Kind: "jellyfin", Files: []string{"jellyfin/log_*.log"}},
		LogSource{Name: "outside", Kind: "plex"},
		LogSource{Name: "jellyfin", Kind: "jellyfin", Files: []string{"jellyfin/*.log"}},
		LogSource{Name: "wild", Kind: "plex", Files: []string{"pl*x/log.log"}},
		LogSource{Name: "dots", Kind: "plex", Files: []string{"plex/../plex/log_*.log"}},
		LogSource{Name: "units", Kind: "journald", Units: []string{"-o"}},
		LogSource{Name: "kind", Kind: "syslog"},
		LogSource{Name: "Bad Name", Kind: "plex", Files: []string{"plex/x.log"}},
		LogSource{Name: "nodocker", Kind: "docker"},
	)
	o.LogSources[1].Files = []string{filepath.Join(outside, "*.log")}
	o.LogSources[4].Files = []string{root + string(filepath.Separator) + "plex" + string(filepath.Separator) + ".." + string(filepath.Separator) + "plex" + string(filepath.Separator) + "log_*.log"}
	o.NoSystemd, o.Commander = false, &journalFake{}
	writeLog(t, filepath.Join(outside, "secret.log"), "Dec 07, 2026 09:00:00.300 [1] ERROR - outside\n")
	out, err := invoke(t, o, "logs.digest", `{"since":"2026-12-07"}`)
	if err != nil {
		t.Fatal(err)
	}
	srcs := out["sources"].([]any)
	if len(srcs) != 9 {
		t.Fatalf("%v", srcs)
	}
	if s := srcs[0].(map[string]any); s["ok"] != true {
		t.Fatalf("a good source works next to wrong ones: %v", s)
	}
	for i, want := range []string{"", "not inside a folder released", "used by an earlier source", "only the last part", ". or ..", "not a systemd unit", "kind must be", "the name must be", "Docker"} {
		if i == 0 {
			continue
		}
		s := srcs[i].(map[string]any)
		if s["ok"] != false || !strings.Contains(fmt.Sprint(s["not_offered"]), want) {
			t.Errorf("source %d: want not_offered %q, got %v", i, want, s)
		}
	}
	if strings.Contains(fmt.Sprint(out), "outside") && strings.Contains(fmt.Sprint(out), "ERROR - outside") {
		t.Fatal("a file outside the read roots was read")
	}
	// a link inside the root that points out of it is not followed (the files.read checks)
	if err := os.Symlink(filepath.Join(outside, "secret.log"), filepath.Join(root, "plex", "log_link.log")); err != nil {
		t.Skip("no symlinks here:", err)
	}
	o.LogSources = []LogSource{{Name: "plex", Kind: "plex", Files: []string{filepath.Join(root, "plex", "log_*.log")}}}
	out, _ = invoke(t, o, "logs.digest", `{"since":"2026-12-07"}`)
	if b, _ := json.Marshal(out); strings.Contains(string(b), "outside") {
		t.Fatalf("followed a link out of the root: %s", b)
	}
}

func TestLogsDigestIsOfferedOnlyWithASource(t *testing.T) {
	none := NewRegistry(Options{NoSystemd: true})
	if _, ok := none.Get("logs.digest"); ok {
		t.Fatal("no Docker, no journal, no sources: not offered")
	}
	o, _ := digestFiles(t, LogSource{Name: "plex", Kind: "plex", Files: []string{"plex/*.log"}})
	if _, ok := NewRegistry(o).Get("logs.digest"); !ok {
		t.Fatal("a configured source offers it")
	}
	if _, ok := NewRegistry(Options{NoSystemd: true, Docker: newFakeDocker(t).client()}).Get("logs.digest"); !ok {
		t.Fatal("Docker alone offers it")
	}
}

func TestLogsDigestInputsAreChecked(t *testing.T) {
	o, _ := digestFiles(t, LogSource{Name: "plex", Kind: "plex", Files: []string{"plex/*.log"}})
	for _, bad := range []string{
		`{"min_level":"debug"}`, `{"max_templates":0.5}`, `{"max_templates":51}`, `{"since":"1h","until":"2h"}`,
		`{"source":"nope"}`, `{"path":"/etc"}`, `{"since":"soon"}`,
	} {
		var ie *InputError
		if _, err := invoke(t, o, "logs.digest", bad); !errors.As(err, &ie) {
			t.Errorf("%s: want an input error, got %v", bad, err)
		}
	}
	out, err := invoke(t, o, "logs.digest", `{"source":"plex"}`)
	if err != nil || len(out["sources"].([]any)) != 1 {
		t.Fatalf("%v %v", out, err)
	}
}

func TestLogsDigestStaysUnder32KiB(t *testing.T) {
	utcLocal(t)
	o, root := digestFiles(t, LogSource{Name: "plex", Kind: "plex", Files: []string{"plex/big_*.log"}})
	var b strings.Builder
	for i := 0; i < 600; i++ {
		// distinct words make distinct templates; long words make long samples
		fmt.Fprintf(&b, "Dec 07, 2026 09:%02d:%02d.000 [1] ERROR - failure kind%s in module%s while %s\n",
			i/60, i%60, strings.Repeat(string(rune('a'+i%26)), 1+i%7), strings.Repeat(string(rune('a'+(i/26)%26)), 40), strings.Repeat("x", 200))
	}
	writeLog(t, filepath.Join(root, "plex", "big_1.log"), b.String())
	out, err := invokeLong(t, o, `{"since":"2026-12-07","max_templates":50}`)
	if err != nil {
		t.Fatal(err)
	}
	raw, _ := marshalOutput(out)
	if len(raw) > digestMaxBytes || out["trimmed"] == nil {
		t.Fatalf("%d bytes, trimmed %v", len(raw), out["trimmed"])
	}
	if s := source(out, "plex"); s["templates_total"].(float64) < 100 || len(templatesOf(s)) == 0 {
		t.Fatalf("%v", s["templates_total"])
	}
}

func TestLogsDigestReadsOnlyTheEndOfALargeFile(t *testing.T) {
	utcLocal(t)
	o, root := digestFiles(t, LogSource{Name: "plex", Kind: "plex", Files: []string{"plex/huge.log"}})
	// every line differs (a request number), so none is masked from memory: the worst case of the budget
	var bb strings.Builder
	for i := 0; bb.Len() < digestSourceBytes+200_000; i++ {
		fmt.Fprintf(&bb, "Dec 07, 2026 06:00:00.000 [1] ERROR - early line for request %d user=u%d %s\n", i, i, strings.Repeat("y", 80))
	}
	big := bb.String() + "Dec 07, 2026 11:00:00.000 [1] ERROR - late line\n"
	writeLog(t, filepath.Join(root, "plex", "huge.log"), big)
	start := time.Now()
	out, err := invokeLong(t, o, `{"since":"2026-12-07"}`)
	if err != nil {
		t.Fatal(err)
	}
	t.Logf("8 MiB of distinct error lines in %s", time.Since(start))
	s := source(out, "plex")
	if s["cut"] != "bytes" || s["scanned"].(map[string]any)["bytes"].(float64) > digestSourceBytes+2 {
		t.Fatalf("cut %v scanned %v", s["cut"], s["scanned"])
	}
	if tpls := templatesOf(s); len(tpls) != 2 {
		t.Fatalf("%v", tpls)
	}
	// a window that starts inside what was read is covered: nothing is cut
	out, _ = invokeLong(t, o, `{"since":"2026-12-07T10:00:00Z"}`)
	if s := source(out, "plex"); s["cut"] != nil {
		t.Fatalf("%v", s["cut"])
	}
}

func TestARememberedTemplateStillMasksTheNewestSample(t *testing.T) {
	a := newDigestAcc("docker", levelWarning)
	at := digestNow.Add(-time.Hour)
	a.add(digestLine{at: at, level: levelError, component: "app", msg: "login failed password=hunter1 attempt 1"}, "")
	a.add(digestLine{at: at.Add(time.Minute), level: levelError, component: "app", msg: "login failed password=hunter2 attempt 2"}, "")
	tpls := a.templates()
	if len(tpls) != 1 || tpls[0].Count != 2 {
		t.Fatalf("lines that differ in numbers only are one template: %+v", tpls)
	}
	if b, _ := json.Marshal(tpls); strings.Contains(string(b), "hunter") {
		t.Fatalf("a secret reached the answer: %s", b)
	}
	if !strings.Contains(tpls[0].Sample, "attempt 2") {
		t.Fatalf("the newest line is the sample: %q", tpls[0].Sample)
	}
}
