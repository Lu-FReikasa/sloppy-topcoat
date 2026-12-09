package tools

import (
	"context"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"slices"
	"strings"
	"testing"
	"time"

	"topcoat/node/internal/protocol"
)

const (
	relID   = "11111111-1111-4111-8111-111111111111"
	relTask = "22222222-2222-4222-8222-222222222222"
	otherID = "33333333-3333-4333-8333-333333333333"
)

func TestReleaseDenyIsTheProtoFile(t *testing.T) {
	b, err := os.ReadFile(filepath.Join("..", "..", "..", "proto", "files", "release-deny.json"))
	if err != nil {
		t.Fatal(err)
	}
	var f struct {
		Dirs  []string `json:"dir_names"`
		Globs []string `json:"file_globs"`
		Linux []string `json:"never_linux"`
	}
	if err := json.Unmarshal(b, &f); err != nil {
		t.Fatal(err)
	}
	if !slices.Equal(f.Dirs, releaseDenyDirs) || !slices.Equal(f.Globs, releaseDenyGlobs) || !slices.Equal(f.Linux, releaseNeverLinux) {
		t.Fatal("node/internal/tools/release.go and proto/files/release-deny.json differ")
	}
}

type clock struct{ t time.Time }

func (c *clock) now() time.Time { return c.t }

func testRelease(path string, exp time.Time) protocol.TempReadRoot {
	return protocol.TempReadRoot{ID: relID, Path: path, Task: relTask, ExpiresAt: exp, MaxReads: 200, MaxBytes: 20 << 20}
}

func TestReleaseLedgerLifetime(t *testing.T) {
	c := &clock{t: time.Date(2026, 12, 7, 18, 0, 0, 0, time.UTC)}
	l := NewReleaseLedger(c.now)
	r := testRelease("/srv/logs", c.t.Add(30*time.Minute))
	// the first config after a start: the node cannot account for what was read, so it ends
	l.Apply([]protocol.TempReadRoot{r})
	if _, err := l.Begin(relID, relTask); err == nil {
		t.Fatal("a release found at start must end")
	}
	// gone from the config, then pushed again: a new release, live
	l.Apply(nil)
	l.Apply([]protocol.TempReadRoot{r})
	if _, err := l.Begin(relID, relTask); err != nil {
		t.Fatal(err)
	}
	if _, err := l.Begin(relID, otherID); err == nil || !strings.Contains(err.Error(), "another task") {
		t.Fatalf("another task: %v", err)
	}
	if _, err := l.Begin(otherID, relTask); err == nil {
		t.Fatal("an unknown release")
	}
	// a later push cannot widen it
	wide := r
	wide.Path, wide.ExpiresAt = "/", c.t.Add(10*time.Hour)
	l.Apply([]protocol.TempReadRoot{wide})
	if got, _ := l.Begin(relID, relTask); got.Path != "/srv/logs" {
		t.Fatalf("widened to %q", got.Path)
	}
	// the hub's expiry, by the node's clock
	c.t = c.t.Add(31 * time.Minute)
	if _, err := l.Begin(relID, relTask); err == nil {
		t.Fatal("expired")
	}
}

func TestReleaseLedgerCapsTwoHoursByTheNodesClock(t *testing.T) {
	c := &clock{t: time.Date(2026, 12, 7, 18, 0, 0, 0, time.UTC)}
	l := NewReleaseLedger(c.now)
	l.Apply(nil)
	// a hub clock far ahead (or a wrong expiry): the node still ends it 2 h after it saw it
	l.Apply([]protocol.TempReadRoot{testRelease("/srv/logs", c.t.Add(24*time.Hour))})
	c.t = c.t.Add(119 * time.Minute)
	if _, err := l.Begin(relID, relTask); err != nil {
		t.Fatal(err)
	}
	c.t = c.t.Add(2 * time.Minute)
	if _, err := l.Begin(relID, relTask); err == nil {
		t.Fatal("past 2 h")
	}
	l.Apply([]protocol.TempReadRoot{testRelease("/srv/logs", c.t.Add(time.Hour))})
	l.End(relID)
	if _, err := l.Begin(relID, relTask); err == nil {
		t.Fatal("ended")
	}
}

// releaseTree is a released folder with a log, a denied store, a hard-linked file and a neighbor
// folder that is a lasting read root but not part of the release.
func releaseTree(t *testing.T) (rel, lasting string) {
	t.Helper()
	base, err := filepath.EvalSymlinks(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	rel, lasting = filepath.Join(base, "game", "logs"), filepath.Join(base, "lasting")
	for p, c := range map[string]string{
		filepath.Join(rel, "crash.log"):                         "boom\n",
		filepath.Join(rel, "twice.log"):                         "twice\n",
		filepath.Join(rel, "big.log"):                           strings.Repeat("x", 4096) + "\n",
		filepath.Join(rel, "cache.sqlite"):                      "SQLite format 3",
		filepath.Join(rel, "Local Storage", "leveldb", "a.log"): "token\n",
		filepath.Join(lasting, "other.log"):                     "other\n",
	} {
		if err := os.MkdirAll(filepath.Dir(p), 0o750); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(p, []byte(c), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	if err := os.Link(filepath.Join(rel, "twice.log"), filepath.Join(rel, "linked.log")); err != nil {
		t.Skip("no hard links here:", err)
	}
	return rel, lasting
}

// releaseOpts switches releases on with a fixed volume and a Windows and profiles folder on a drive
// the test's temporary folders are not on, so the tests read the same on a Windows runner (whose
// temporary folder lies inside a profile) as on Linux.
func releaseOpts(o Options) Options {
	o.ReleasesOn = true
	o.FixedVolume = func(string) bool { return true }
	o.SystemRoot = `Q:\Windows`
	o.ProfilesDir = func() string { return `Q:\Users` }
	return o
}

func releaseCtx(t *testing.T, l *ReleaseLedger, id, task string) context.Context {
	t.Helper()
	r, err := l.Begin(id, task)
	if err != nil {
		t.Fatal(err)
	}
	return WithRelease(WithPersonURL(context.Background()), l, r)
}

func TestFilesUnderARelease(t *testing.T) {
	rel, lasting := releaseTree(t)
	l := NewReleaseLedger(nil)
	l.Apply(nil)
	r := testRelease(rel, time.Now().Add(30*time.Minute))
	r.MaxReads = 4
	l.Apply([]protocol.TempReadRoot{r})
	o := releaseOpts(Options{ReadRoots: []string{lasting}})
	ctx := releaseCtx(t, l, relID, relTask)

	out, err := invokeAs(ctx, t, o, "files.read", mustJSON(map[string]any{"path": filepath.Join(rel, "crash.log")}))
	if err != nil || !strings.Contains(out["content"].(string), "boom") {
		t.Fatalf("%v %v", out, err)
	}
	// only the released folder: the lasting roots are not part of a release
	if _, err := invokeAs(ctx, t, o, "files.read", mustJSON(map[string]any{"path": filepath.Join(lasting, "other.log")})); err == nil {
		t.Fatal("a lasting root read under a release")
	}
	// the deny list: a store by name, a folder below the release, hidden in a listing
	if _, err := invokeAs(ctx, t, o, "files.read", mustJSON(map[string]any{"path": filepath.Join(rel, "cache.sqlite")})); err == nil {
		t.Fatal("a denied file was read")
	}
	list, err := invokeAs(ctx, t, o, "files.list", mustJSON(map[string]any{"path": rel}))
	if err != nil {
		t.Fatal(err)
	}
	for _, e := range list["entries"].([]any) {
		if n := e.(map[string]any)["name"]; n == "Local Storage" || n == "cache.sqlite" {
			t.Fatalf("listed %v", n)
		}
	}
	// a file with a second name is refused (the other name may be a secret)
	if _, err := invokeAs(ctx, t, o, "files.read", mustJSON(map[string]any{"path": filepath.Join(rel, "linked.log")})); err == nil || !strings.Contains(err.Error(), "hard link") {
		t.Fatalf("hard link: %v", err)
	}
	// reads counted on the node: read, list, (refused hard link counted nothing), search opens
	// the folder and big.log ... past the cap of 4
	_, _ = invokeAs(ctx, t, o, "files.search", mustJSON(map[string]any{"path": rel, "pattern": "x", "name": "big.log"}))
	if reads, _ := l.Used(relID); reads > 4 {
		t.Fatalf("%d reads counted past the cap", reads)
	}
	if _, err := invokeAs(ctx, t, o, "files.read", mustJSON(map[string]any{"path": filepath.Join(rel, "crash.log")})); err == nil || !strings.Contains(err.Error(), "caps") {
		t.Fatalf("past the cap: %v", err)
	}
}

func TestReleaseByteCap(t *testing.T) {
	rel, _ := releaseTree(t)
	l := NewReleaseLedger(nil)
	l.Apply(nil)
	r := testRelease(rel, time.Now().Add(30*time.Minute))
	r.MaxBytes = 3000 // big.log is 4097 bytes
	l.Apply([]protocol.TempReadRoot{r})
	ctx := releaseCtx(t, l, relID, relTask)
	o := releaseOpts(Options{})
	if _, err := invokeAs(ctx, t, o, "files.read", mustJSON(map[string]any{"path": filepath.Join(rel, "big.log")})); err == nil || !strings.Contains(err.Error(), "caps") {
		t.Fatalf("over the byte cap: %v", err)
	}
	if _, err := invokeAs(ctx, t, o, "files.read", mustJSON(map[string]any{"path": filepath.Join(rel, "crash.log")})); err != nil {
		t.Fatal(err)
	}
	if _, b := l.Used(relID); b != 5 {
		t.Fatalf("bytes counted %d", b)
	}
}

func TestReleaseNotTakenWhereOff(t *testing.T) {
	rel, _ := releaseTree(t)
	l := NewReleaseLedger(nil)
	l.Apply(nil)
	l.Apply([]protocol.TempReadRoot{testRelease(rel, time.Now().Add(time.Hour))})
	o := Options{ReadRoots: []string{rel}} // a node without releases (Linux for now)
	if _, err := invokeAs(releaseCtx(t, l, relID, relTask), t, o, "files.read", mustJSON(map[string]any{"path": filepath.Join(rel, "crash.log")})); err == nil {
		t.Fatal("a release was read on a node that takes none")
	}
}

func TestReleaseRootsNeverReleased(t *testing.T) {
	// the POSIX rules (a Windows node always takes the Windows ones)
	if runtime.GOOS != "windows" {
		linux := Options{ReleasesOn: true, evalRoot: func(p string) string { return p }}
		for _, p := range []string{"/", "/proc", "/proc/1", "/sys/kernel", "/dev", "/home/someone", "/etc/ssl", "/var/lib/topcoat-node/logs", "/srv/app/.ssh", "/srv/app/Local Storage"} {
			if linux.releaseRootRefused(p) == nil {
				t.Errorf("released %s", p)
			}
		}
		if err := linux.releaseRootRefused("/srv/game/logs"); err != nil {
			t.Fatal(err)
		}
	}
	win := Options{ReleasesOn: true, winRules: true, SystemRoot: `C:\Windows`, ProfilesDir: func() string { return `C:\Users` },
		FixedVolume: func(p string) bool { return strings.EqualFold(p[:1], "C") }, evalRoot: func(p string) string { return p }}
	for _, p := range []string{`C:\`, `C:\Windows\Logs`, `c:\windows`, `D:\Games\logs`, `C:\Users`, `C:\Program Files\Game\Cookies`} {
		if win.releaseRootRefused(p) == nil {
			t.Errorf("released %s", p)
		}
	}
	if err := win.releaseRootRefused(`C:\Users\someone\AppData\Local\Game`); err == nil || !strings.Contains(err.Error(), "desktop helper") {
		t.Errorf("profile folder: %v", err)
	}
	if err := win.releaseRootRefused(`C:\SteamLibrary\steamapps\common\Some Game\bin\x64`); err != nil {
		t.Fatal(err)
	}
	// where Windows keeps the profiles is unknown: fail closed
	win.ProfilesDir = func() string { return "" }
	if win.releaseRootRefused(`C:\SteamLibrary\steamapps\common\Some Game`) == nil {
		t.Fatal("released without knowing the profiles folder")
	}
	// a link: the resolved place counts too
	win.ProfilesDir = func() string { return `C:\Users` }
	win.evalRoot = func(string) string { return `C:\Users\someone\Documents` }
	if win.releaseRootRefused(`C:\Games\link`) == nil {
		t.Fatal("a link into a profile was released")
	}
}

func TestReleaseDenyPersonLengthens(t *testing.T) {
	if releaseDenied("notes", nil) || !releaseDenied("notes", []string{"Notes"}) || !releaseDenied("Bitwarden", nil) || !releaseDenied("x.KDBX", nil) {
		t.Fatal("deny names")
	}
}

// TestReleaseNeverReachesTheNodesOwnFolders: the node's data, install folder and connectors file
// are closed to every release, as the released folder and as a place below a released parent.
func TestReleaseNeverReachesTheNodesOwnFolders(t *testing.T) {
	rel, _ := releaseTree(t)
	own := filepath.Join(rel, "topcoat-node")
	if err := os.MkdirAll(own, 0o750); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(own, "node.log"), []byte("own\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	o := releaseOpts(Options{NodeDirs: []string{own}})
	if o.releaseRootRefused(own) == nil || o.releaseRootRefused(filepath.Join(own, "logs")) == nil {
		t.Fatal("the node's own folder was released")
	}
	l := NewReleaseLedger(nil)
	l.Apply(nil)
	l.Apply([]protocol.TempReadRoot{testRelease(rel, time.Now().Add(30*time.Minute))})
	ctx := releaseCtx(t, l, relID, relTask)
	if _, err := invokeAs(ctx, t, o, "files.read", mustJSON(map[string]any{"path": filepath.Join(own, "node.log")})); err == nil {
		t.Fatal("a file of the node's own folder was read under a release of its parent")
	}
	if _, err := invokeAs(ctx, t, o, "files.read", mustJSON(map[string]any{"path": filepath.Join(rel, "crash.log")})); err != nil {
		t.Fatal(err)
	}
}

// TestReleaseRootWithALinkRefused: a released folder reached through a link (on Windows also a
// junction, which EvalSymlinks no longer follows) is refused, wherever the link leads.
func TestReleaseRootWithALinkRefused(t *testing.T) {
	rel, _ := releaseTree(t)
	link := filepath.Join(filepath.Dir(rel), "via")
	if err := os.Symlink(rel, link); err != nil {
		t.Skip("no symlinks here:", err)
	}
	o := releaseOpts(Options{})
	if o.releaseRootRefused(rel) != nil {
		t.Fatal("the folder itself must be releasable")
	}
	if o.releaseRootRefused(link) == nil || o.releaseRootRefused(filepath.Join(link, "sub")) == nil {
		t.Fatal("a folder reached through a link was released")
	}
}

func TestReleaseDenySystemLeftovers(t *testing.T) {
	for _, n := range []string{"Windows.old", "$Recycle.Bin", "System Volume Information"} {
		if !releaseDenied(n, nil) {
			t.Errorf("%s not denied", n)
		}
	}
}

// A read outside any folder on a node that takes one-off releases names the way to one (live
// D137: the model never learnt that files.release exists from the refusal); without releases, or
// under a release already, the refusal stays as it was.
func TestRefusalNamesTheReleaseWay(t *testing.T) {
	rel, lasting := releaseTree(t)
	in := mustJSON(map[string]any{"path": filepath.Join(rel, "crash.log")})
	if _, err := invoke(t, releaseOpts(Options{}), "files.read", in); err == nil || !strings.Contains(err.Error(), "files.release") {
		t.Fatalf("release-only node: %v", err)
	}
	if _, err := invoke(t, releaseOpts(Options{ReadRoots: []string{lasting}}), "files.read", in); err == nil || !strings.Contains(err.Error(), "files.release") {
		t.Fatalf("outside the lasting roots: %v", err)
	}
	if _, err := invoke(t, Options{ReadRoots: []string{lasting}}, "files.read", in); err == nil || strings.Contains(err.Error(), "files.release") {
		t.Fatalf("a node without releases names them: %v", err)
	}
}

// TestRefusalsSayWhatTheyAre: a link is called a link, and each refusal of a released folder
// names its own reason (live D137: "not a regular file", "does not exist" and one sentence for
// every refused folder became "the path leads nowhere" and "no folder is released" in answers).
func TestRefusalsSayWhatTheyAre(t *testing.T) {
	rel, _ := releaseTree(t)
	outside := filepath.Join(filepath.Dir(rel), "outside")
	if err := os.MkdirAll(outside, 0o750); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(outside, "hosts"), []byte("x\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(outside, filepath.Join(rel, "aussen")); err != nil {
		t.Skip("no symlinks here:", err)
	}
	l := NewReleaseLedger(nil)
	l.Apply(nil)
	l.Apply([]protocol.TempReadRoot{testRelease(rel, time.Now().Add(30*time.Minute))})
	ctx := releaseCtx(t, l, relID, relTask)
	o := releaseOpts(Options{})
	for _, c := range []struct{ capability, path string }{
		{"files.list", filepath.Join(rel, "aussen")},
		{"files.read", filepath.Join(rel, "aussen", "hosts")},
	} {
		_, err := invokeAs(ctx, t, o, c.capability, mustJSON(map[string]any{"path": c.path}))
		if err == nil || !strings.Contains(err.Error(), "link") || strings.Contains(err.Error(), "does not exist") {
			t.Errorf("%s %s: %v", c.capability, c.path, err)
		}
	}
	// a missing file behind a link that leads out is still called a link (dangling target side)
	if _, err := invokeAs(ctx, t, o, "files.read", mustJSON(map[string]any{"path": filepath.Join(rel, "aussen", "missing.log")})); err == nil || !strings.Contains(err.Error(), "link") {
		t.Errorf("missing behind an outward link: %v", err)
	}
	// a link that stays inside the released folder is followed: a missing file behind it is missing
	if err := os.MkdirAll(filepath.Join(rel, "sub"), 0o750); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(filepath.Join(rel, "sub"), filepath.Join(rel, "innen")); err != nil {
		t.Fatal(err)
	}
	if _, err := invokeAs(ctx, t, o, "files.read", mustJSON(map[string]any{"path": filepath.Join(rel, "innen", "missing.log")})); err == nil || strings.Contains(err.Error(), "link") || !strings.Contains(err.Error(), "does not exist") {
		t.Errorf("missing behind an inner link: %v", err)
	}
	// the released folder itself still reads
	if _, err := invokeAs(ctx, t, o, "files.read", mustJSON(map[string]any{"path": filepath.Join(rel, "crash.log")})); err != nil {
		t.Fatal(err)
	}
	// a released folder reached through a link names the link and the way out
	err := o.releaseRootRefused(filepath.Join(rel, "aussen"))
	if err == nil || !strings.Contains(err.Error(), "link") || !strings.Contains(err.Error(), "aussen") || !strings.Contains(err.Error(), "never released this way") {
		t.Errorf("link root: %v", err)
	}
	win := Options{ReleasesOn: true, winRules: true, SystemRoot: `C:\Windows`, ProfilesDir: func() string { return `C:\Users` },
		FixedVolume: func(p string) bool { return strings.EqualFold(p[:1], "C") }, evalRoot: func(p string) string { return p }}
	for p, want := range map[string]string{
		`C:\`:                           "whole drive",
		`C:\Windows\Logs`:               "Windows folder",
		`D:\Games\logs`:                 "local fixed drive",
		`C:\Program Files\Game\Cookies`: `"Cookies"`,
	} {
		if err := win.releaseRootRefused(p); err == nil || !strings.Contains(err.Error(), want) {
			t.Errorf("%s: want %q in %v", p, want, err)
		}
	}
}

// TestReleaseCheckSaysWhatAReadWouldSay: files.list check_release runs the release rules on a
// folder before any card (D137: a card was offered for a junction the node then refused), and
// reads and lists nothing.
func TestReleaseCheckSaysWhatAReadWouldSay(t *testing.T) {
	rel, _ := releaseTree(t)
	link := filepath.Join(filepath.Dir(rel), "via")
	if err := os.Symlink(rel, link); err != nil {
		t.Skip("no symlinks here:", err)
	}
	o := releaseOpts(Options{})
	check := func(path string) map[string]any {
		t.Helper()
		out, err := invoke(t, o, "files.list", mustJSON(map[string]any{"path": path, "check_release": true}))
		if err != nil {
			t.Fatalf("%s: %v", path, err)
		}
		return out
	}
	if out := check(rel); out["releasable"] != true || out["entries"] != nil {
		t.Fatalf("plain folder: %v", out)
	}
	if out := check(link); out["releasable"] != false || !strings.Contains(fmt.Sprint(out["reason"]), "link") {
		t.Fatalf("link: %v", out)
	}
	if out := check(filepath.Join(rel, "Local Storage")); out["releasable"] != false {
		t.Fatalf("deny list: %v", out)
	}
	if out := check("relative/logs"); out["releasable"] != false {
		t.Fatalf("relative: %v", out)
	}
	// a node that takes no releases neither offers nor answers it
	plain := Options{ReadRoots: []string{rel}}
	if _, err := invoke(t, plain, "files.list", mustJSON(map[string]any{"path": rel, "check_release": true})); err == nil {
		t.Fatal("check_release answered on a node without releases")
	}
}
