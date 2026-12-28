package workshop

import (
	"strings"
	"testing"
)

// pushed proposes the change in the worktree of demo and pushes it.
func pushed(t *testing.T, f *fixture, topic string) error {
	t.Helper()
	d := f.must(t, "repo.diff", repoIn{"repo": "demo"})
	_, err := f.call(t, "repo.push", repoIn{"repo": "demo", "message": "Change", "branch": "topcoat/" + topic, "diff_sha256": d["sha256"]})
	return err
}

func TestPushChecksTheChangeAsTheDiffShowsIt(t *testing.T) {
	eachLineEnd(t, func(t *testing.T, eol string) {
		f := newFixture(t, nil)
		text := keyFile(eol)
		write(t, f.src, "app/keys.py", text)
		run(t, f.src, "-c", "core.autocrlf=false", "add", "-A")
		run(t, f.src, "commit", "-q", "-m", "keys")
		f.must(t, "repo.sync", repoIn{"repo": "demo"})
		f.must(t, "repo.start", repoIn{"repo": "demo", "topic": "part"})
		dir, _ := f.w.clone("demo")

		write(t, dir, "app/keys.py", strings.Replace(text, "Body12AAAA", "Other", 1))
		refused(t, pushed(t, f, "part"), "look like secrets")
		if out := gitOut(t, f.src, "branch", "--list", "topcoat/*"); out != "" {
			t.Fatalf("a branch was pushed: %s", out)
		}

		write(t, dir, "app/keys.py", strings.Replace(text, "LAST = 1", "LAST = 2", 1))
		if err := pushed(t, f, "part"); err != nil {
			t.Fatal(err)
		}
	})
}

func TestPushRefusesAChangeThatIsTooLargeToCheck(t *testing.T) {
	f := newFixture(t, nil)
	f.must(t, "repo.sync", repoIn{"repo": "demo"})
	f.must(t, "repo.start", repoIn{"repo": "demo", "topic": "large"})
	dir, _ := f.w.clone("demo")
	write(t, dir, "app/data.txt", strings.Repeat("one line of data\n", gitOutputLimit/17+1))
	refused(t, pushed(t, f, "large"), "too large to be checked")
}
