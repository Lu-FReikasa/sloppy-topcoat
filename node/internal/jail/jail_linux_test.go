package jail

import (
	"encoding/json"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
)

// TestMain lets the test binary enter a jail as a child of the test.
func TestMain(m *testing.M) {
	if raw := os.Getenv("JAIL_TEST_SPEC"); raw != "" {
		var s Spec
		if err := json.Unmarshal([]byte(raw), &s); err != nil {
			panic(err)
		}
		err := Enter(s, []string{"/bin/sh", "-c", os.Getenv("JAIL_TEST_SCRIPT")}, []string{"PATH=/usr/bin:/bin"})
		os.Stderr.WriteString(err.Error())
		os.Exit(1)
	}
	os.Exit(m.Run())
}

func TestEnterShowsOnlyWhatIsReleased(t *testing.T) {
	if os.Geteuid() != 0 {
		t.Skip("needs root")
	}
	base, err := filepath.EvalSymlinks(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	for _, d := range []string{"data", "media/films", "hidden"} {
		if err := os.MkdirAll(filepath.Join(base, d), 0o755); err != nil {
			t.Fatal(err)
		}
	}
	for _, d := range []string{"data", "media", "media/films", "hidden"} {
		if err := os.Chmod(filepath.Join(base, d), 0o777); err != nil {
			t.Fatal(err)
		}
	}
	s := Spec{UID: 10001, GID: 100, Data: base + "/data", Read: []string{base + "/media"}, Write: []string{base + "/media/films"}}
	raw, _ := json.Marshal(s)
	script := strings.ReplaceAll(`id -u; id -g
touch B/data/d && echo data-written
touch B/media/films/f && echo films-written
touch B/media/m 2>/dev/null || echo media-read-only
test -e B/hidden || echo hidden-absent
test -e /etc/shadow || echo shadow-absent
test -e /root || echo root-absent
touch /usr/x 2>/dev/null || echo usr-read-only
mount -t tmpfs x /mnt 2>/dev/null || echo no-mounting
grep NoNewPrivs /proc/self/status`, "B", base)
	cmd := exec.Command(os.Args[0])
	cmd.Env = append(os.Environ(), "JAIL_TEST_SPEC="+string(raw), "JAIL_TEST_SCRIPT="+script)
	out, err := cmd.CombinedOutput()
	if err != nil {
		t.Fatalf("%v\n%s", err, out)
	}
	want := "10001\n100\ndata-written\nfilms-written\nmedia-read-only\nhidden-absent\nshadow-absent\nroot-absent\nusr-read-only\nno-mounting\nNoNewPrivs:\t1\n"
	if string(out) != want {
		t.Fatalf("got\n%q\nwant\n%q", out, want)
	}
	// the host is unchanged, and what was written is there
	if _, err := os.Stat(base + "/media/films/f"); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(base+"/media/m", nil, 0o644); err != nil {
		t.Fatal(err)
	}
}
