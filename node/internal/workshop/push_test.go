package workshop

import (
	"os"
	"path/filepath"
	"strconv"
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

func TestPushReadsEveryChangedFile(t *testing.T) {
	value := "PASSWORD=hunter2hunter2\n"
	filler := strings.Repeat("one line of text\n", 12)
	key := filler + keyFile("\n") + filler
	wide := "\xff\xfe" + strings.Join(strings.Split(value, ""), "\x00") + "\x00"
	for i, c := range []struct {
		attributes, path, before, after string
		moved, refused                  bool
	}{
		{attributes: "*.txt -diff\n", path: "a.txt", after: filler + value, refused: true},
		{attributes: "*.txt -diff\n", path: "a.txt", before: key, after: strings.Replace(key, "Body12AAAA", "Other", 1), refused: true},
		{path: "a.dat", after: "\x00\n" + value, refused: true},
		{path: "a.txt", after: wide, refused: true},
		{path: "a.txt", before: key, after: strings.Replace(key, "Body12AAAA", "Other", 1), moved: true, refused: true},
		{path: "a.txt", before: key, after: key, moved: true},
		{path: "a.png", after: "\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"},
	} {
		t.Run(strconv.Itoa(i+1), func(t *testing.T) {
			f := newFixture(t, nil)
			write(t, f.src, "notes.txt", "x\n")
			if c.before != "" {
				write(t, f.src, c.path, c.before)
			}
			run(t, f.src, "add", "-A")
			run(t, f.src, "commit", "-q", "-m", "before")
			f.must(t, "repo.sync", repoIn{"repo": "demo"})
			f.must(t, "repo.start", repoIn{"repo": "demo", "topic": "every"})
			dir, _ := f.w.clone("demo")
			if c.attributes != "" {
				write(t, dir, ".gitattributes", c.attributes)
			}
			path := c.path
			if c.moved {
				path = "moved.txt"
				if err := os.Remove(filepath.Join(dir, c.path)); err != nil {
					t.Fatal(err)
				}
			}
			write(t, dir, path, c.after)
			err := pushed(t, f, "every")
			if !c.refused {
				if err != nil {
					t.Fatal(err)
				}
				return
			}
			refused(t, err, "look like secrets")
			if strings.Contains(err.Error(), "hunter2") {
				t.Fatal("the refusal repeats the value")
			}
		})
	}
}
