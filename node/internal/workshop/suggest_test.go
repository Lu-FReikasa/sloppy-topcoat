package workshop

import (
	"fmt"
	"strings"
	"testing"
	"time"
)

// A path that is not a file names the closest files of the worktree, never a secret one (#396).
func TestReadOfAMissingFileNamesTheClosestFiles(t *testing.T) {
	f := newFixture(t, nil)
	f.must(t, "repo.sync", repoIn{"repo": "demo"})
	for asked, want := range map[string]string{
		"main.py":       "app/main.py", // the right name in the wrong directory
		"app/mian.py":   "app/main.py", // a typo
		"app/utils.py":  "app/util.py",
		"src/config.py": "config.py",
	} {
		_, err := f.call(t, "repo.read", repoIn{"repo": "demo", "path": asked})
		refused(t, err, "is not a file of this repository")
		_, list, ok := strings.Cut(err.Error(), "the closest files: ")
		if !ok || !strings.HasPrefix(list, want) {
			t.Errorf("%s: want %s first, got %v", asked, want, err)
		}
	}
	_, err := f.call(t, "repo.read", repoIn{"repo": "demo", "path": "zzz/nothing-like-it.txt"})
	refused(t, err, "no file has a similar name")
}

func TestClosestPathsLeaveOutSecretsAndAreBounded(t *testing.T) {
	files := []string{"a/x1.go", "a/x2.go", "a/x3.go", "a/x4.go", "a/x5.go", "a/x6.go", "a/x7.go", "a/x8.go", "a/x9.go"}
	if got := closestPaths(files, "a/x0.go"); len(got) != maxPathSuggestions {
		t.Fatalf("%v", got)
	}
	f := newFixture(t, nil)
	f.must(t, "repo.sync", repoIn{"repo": "demo"})
	for _, asked := range []string{"deploy/server.pem", "app/.env", ".env.local"} {
		_, err := f.call(t, "repo.read", repoIn{"repo": "demo", "path": asked})
		if err != nil && (strings.Contains(err.Error(), "server.key") || strings.Contains(err.Error(), ".env,") || strings.HasSuffix(strings.SplitN(err.Error(), " (", 2)[0], ".env")) {
			t.Errorf("%s: a secret file was named: %v", asked, err)
		}
	}
}

// A long asked path whose stem is in every name of a large worktree stays quick: before the PR #404
// review every file's whole path was compared with the whole asked path (3 s for 60,000 files).
func TestClosestPathsStayQuickOnALargeWorktree(t *testing.T) {
	files := make([]string, 0, 20000)
	for i := range 20000 {
		files = append(files, fmt.Sprintf("pkg%03d/sub/dir/some_module_file_%05d.go", i%500, i))
	}
	asked := strings.Repeat("a/", 240) + "some_module.go" // 494 bytes; the schema allows 512
	start := time.Now()
	if got := closestPaths(files, asked); len(got) != maxPathSuggestions {
		t.Fatalf("%v", got)
	}
	if d := time.Since(start); d > 5*time.Second {
		t.Errorf("took %v", d)
	}
}
