package workshop

import (
	"strings"
	"testing"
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
