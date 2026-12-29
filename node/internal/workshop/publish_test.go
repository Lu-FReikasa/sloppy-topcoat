package workshop

import (
	"context"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
)

const sampleValue = "PASSWORD=hunter2hunter2\n"

// publishFixture is a local copy of a remote repository and a work folder that pushes to it.
func publishFixture(t *testing.T) (w *Workshop, remote context.Context, bare, work string) { //nolint:revive // the order of use
	t.Helper()
	w = localWorkshop(t)
	bare, url := remoteRepo(t)
	remote = WithSpec(context.Background(), Spec{URL: url, Branch: "main"})
	must(t, w, remote, "workshop.clone", `{"repo":"app"}`)
	origin, _ := w.localOrigin("app")
	work = filepath.Join(t.TempDir(), "work")
	gitIn(t, filepath.Dir(work), "clone", "-q", origin, work)
	gitIn(t, work, "checkout", "-q", "-b", "topcoat/try")
	return w, remote, bare, work
}

func commitIn(t *testing.T, dir, path, text, msg string) {
	t.Helper()
	if err := os.WriteFile(filepath.Join(dir, path), []byte(text), 0o600); err != nil {
		t.Fatal(err)
	}
	gitIn(t, dir, "add", "-A")
	gitIn(t, dir, "commit", "-q", "-m", msg)
}

const publishTry = `{"repo":"app","branch":"topcoat/try"}`

func TestPublishReadsEveryCommitTheRemoteDoesNotHave(t *testing.T) {
	for name, c := range map[string]struct {
		commits [][3]string // path, text, message
		refused string
	}{
		"nothing found":    {commits: [][3]string{{"a.txt", "one\n", "One"}, {"a.txt", "two\n", "Two"}}},
		"the last change":  {commits: [][3]string{{"a.txt", sampleValue, "One"}}, refused: "the change contains"},
		"an older change":  {commits: [][3]string{{"a.txt", sampleValue, "One"}, {"a.txt", "two\n", "Two"}}, refused: "the change contains"},
		"a message":        {commits: [][3]string{{"a.txt", "one\n", "One\n\n" + sampleValue}, {"a.txt", "two\n", "Two"}}, refused: "the commit message contains"},
		"a file of bytes":  {commits: [][3]string{{"a.dat", "\x00\n" + sampleValue, "One"}}, refused: "the change contains"},
		"a picture's data": {commits: [][3]string{{"a.png", "\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR", "One"}}},
	} {
		t.Run(name, func(t *testing.T) {
			w, remote, bare, work := publishFixture(t)
			var first string
			for i, f := range c.commits {
				commitIn(t, work, f[0], f[1], f[2])
				if i == 0 {
					first = gitIn(t, work, "rev-parse", "--short=12", "HEAD")
				}
			}
			gitIn(t, work, "push", "-q", "origin", "HEAD")
			_, err := call(t, w, remote, "workshop.publish", publishTry)
			there := gitIn(t, bare, "branch", "--list", "topcoat/*") != ""
			if entries, _ := os.ReadDir(filepath.Join(w.dir, ".merge")); len(entries) != 0 {
				t.Fatalf("a worktree was left behind: %v", entries)
			}
			if c.refused == "" {
				if err != nil || !there {
					t.Fatalf("published: %v, %v", there, err)
				}
				return
			}
			refused(t, err, c.refused)
			if there || !strings.Contains(err.Error(), "commit "+first) || strings.Contains(err.Error(), "hunter2") {
				t.Fatalf("published: %v, %v", there, err)
			}
		})
	}
}

func TestPublishLeavesOutWhatTheRemoteHas(t *testing.T) {
	w, remote, bare, work := publishFixture(t)
	// the remote goes on with a commit of its own, taken over by pull and merged into the work branch
	theirs := filepath.Join(t.TempDir(), "theirs")
	gitIn(t, filepath.Dir(theirs), "clone", "-q", bare, theirs)
	commitIn(t, theirs, "sample.txt", sampleValue, "Sample")
	gitIn(t, theirs, "push", "-q", "origin", "HEAD:main")
	must(t, w, remote, "workshop.pull", `{"repo":"app","branch":"main"}`)
	commitIn(t, work, "a.txt", "one\n", "One")
	gitIn(t, work, "push", "-q", "origin", "HEAD")
	must(t, w, context.Background(), "workshop.merge", `{"repo":"app","branch":"main","into":"topcoat/try"}`)
	must(t, w, remote, "workshop.publish", publishTry)

	// a merge that adds something of its own is read
	gitIn(t, work, "pull", "-q", "origin", "topcoat/try")
	gitIn(t, work, "checkout", "-q", "-b", "side", "HEAD~1")
	commitIn(t, work, "b.txt", "b\n", "Side")
	gitIn(t, work, "checkout", "-q", "topcoat/try")
	gitIn(t, work, "merge", "-q", "--no-ff", "--no-commit", "side")
	commitIn(t, work, "c.txt", strings.Replace(sampleValue, "2h", "3h", 1), "Merge")
	gitIn(t, work, "push", "-q", "origin", "HEAD")
	_, err := call(t, w, remote, "workshop.publish", publishTry)
	refused(t, err, "the change contains")
}

func TestPublishOfAMergeOfWhatTheRemoteHas(t *testing.T) {
	for name, c := range map[string]struct{ main, try string }{ // new files the two branches have on the remote
		"a finding on each side": {main: sampleValue, try: sampleValue},
		"more than git prints":   {main: strings.Repeat("one line of data\n", gitOutputLimit/17+1), try: "one\n"},
	} {
		t.Run(name, func(t *testing.T) {
			w, remote, bare, _ := publishFixture(t)
			theirs := filepath.Join(t.TempDir(), "theirs")
			gitIn(t, filepath.Dir(theirs), "clone", "-q", bare, theirs)
			gitIn(t, theirs, "checkout", "-q", "-b", "topcoat/try")
			commitIn(t, theirs, "try.txt", c.try, "Try")
			gitIn(t, theirs, "checkout", "-q", "main")
			commitIn(t, theirs, "main.txt", c.main, "Main")
			gitIn(t, theirs, "push", "-q", "origin", "main", "topcoat/try")
			must(t, w, remote, "workshop.pull", `{"repo":"app","branch":"main"}`)
			must(t, w, remote, "workshop.pull", publishTry)
			must(t, w, context.Background(), "workshop.merge", `{"repo":"app","branch":"main","into":"topcoat/try"}`)
			must(t, w, remote, "workshop.publish", publishTry)
		})
	}
}

func TestPublishAsksTheRemoteItGoesTo(t *testing.T) {
	w, remote, _, work := publishFixture(t)
	commitIn(t, work, "a.txt", "one\n", "One")
	gitIn(t, work, "push", "-q", "origin", "HEAD")
	must(t, w, remote, "workshop.publish", publishTry)
	// a commit that only the first remote has
	origin, _ := w.localOrigin("app")
	commitIn(t, work, "a.txt", sampleValue, "Two")
	gitIn(t, work, "push", "-q", "origin", "HEAD")
	gitIn(t, origin, "update-ref", "refs/published/topcoat/try", "refs/heads/topcoat/try")
	_, url := remoteRepo(t)
	_, err := call(t, w, WithSpec(context.Background(), Spec{URL: url, Branch: "main"}), "workshop.publish", publishTry)
	refused(t, err, "the change contains")
}

func TestCheckMessage(t *testing.T) {
	for _, msg := range []string{
		"jwt: fix the test of a header", "Secretary: a refused hand-on ends as failed", "Revert \"token: added new providers\"",
		"The test in jwt_test.go:85 waits", "This reverts commit cf63ff2186852ee1aac4a802b0ff6a93f6e08891.",
	} {
		if err := checkMessage(msg); err != nil {
			t.Errorf("%q: %v", msg, err)
		}
	}
	for _, msg := range []string{
		"token: horse", "password: correct horse battery staple", "client_secret: correct horse battery", "db.pass:1234",
		"token: use abc123def456 for it", "jwt: fix it, password=hunter2", "jwt: fix it\n\n" + sampleValue,
		"One\n" + strings.Repeat("a line of words\n", gitOutputLimit/16+1),
	} {
		if checkMessage(msg) == nil {
			t.Errorf("%.60q passed", msg)
		}
	}
}

func TestPublishReadsANewRepositoryFromItsFirstCommit(t *testing.T) {
	w := localWorkshop(t)
	must(t, w, context.Background(), "workshop.create", `{"repo":"app"}`)
	bare := filepath.Join(t.TempDir(), "empty.git")
	gitIn(t, filepath.Dir(bare), "init", "-q", "--bare", bare)
	remote := WithSpec(context.Background(), Spec{URL: "file:///" + filepath.ToSlash(bare), Branch: "main"})
	must(t, w, remote, "workshop.publish", `{"repo":"app","branch":"main"}`)
	origin, _ := w.localOrigin("app")
	work := filepath.Join(t.TempDir(), "work")
	gitIn(t, filepath.Dir(work), "init", "-q", "-b", "topcoat/try", work)
	commitIn(t, work, "a.txt", sampleValue, "First")
	gitIn(t, work, "push", "-q", origin, "HEAD:refs/heads/topcoat/try")
	_, err := call(t, w, remote, "workshop.publish", publishTry)
	refused(t, err, "the change contains")
}

func TestPublishOfALongHistoryGoesOnWithTheNextCall(t *testing.T) {
	w, remote, bare, work := publishFixture(t)
	for i := range 3 {
		commitIn(t, work, "a.txt", strconv.Itoa(i)+"\n", "One")
	}
	gitIn(t, work, "push", "-q", "origin", "HEAD")
	for range 2 { // no time beyond the reserve: one commit each
		short, cancel := context.WithTimeout(remote, publishReserve)
		_, err := call(t, w, short, "workshop.publish", publishTry)
		cancel()
		refused(t, err, "publish again to go on")
	}
	if gitIn(t, bare, "branch", "--list", "topcoat/*") != "" {
		t.Fatal("published before every commit was checked")
	}
	short, cancel := context.WithTimeout(remote, publishReserve)
	defer cancel()
	must(t, w, short, "workshop.publish", publishTry)
}

func TestTheDiffCountsWhatThePushCheckFinds(t *testing.T) {
	f := newFixture(t, nil)
	f.must(t, "repo.sync", repoIn{"repo": "demo"})
	f.must(t, "repo.start", repoIn{"repo": "demo", "topic": "count"})
	dir, _ := f.w.clone("demo")
	write(t, dir, "a.dat", "\x00\n")
	if d := f.must(t, "repo.diff", repoIn{"repo": "demo"}); d["masked"] != 0.0 || d["truncated"] != false {
		t.Fatalf("%v", d)
	}
	write(t, dir, "a.dat", "\x00\n"+sampleValue)
	if d := f.must(t, "repo.diff", repoIn{"repo": "demo"}); d["masked"] == 0.0 || d["truncated"] != false {
		t.Fatalf("%v", d)
	}
	write(t, dir, ".gitattributes", "*.dat diff\n") // printed with its lines
	write(t, dir, "a.dat", strings.ReplaceAll(sampleValue, "", "\x00"))
	if d := f.must(t, "repo.diff", repoIn{"repo": "demo"}); d["masked"] == 0.0 {
		t.Fatalf("%v", d)
	}
	write(t, dir, ".gitattributes", "")
	write(t, dir, "a.dat", "\x00\n"+strings.Repeat("one line of data\n", gitOutputLimit/17+1))
	if d := f.must(t, "repo.diff", repoIn{"repo": "demo"}); d["masked"] != 0.0 || d["truncated"] != true {
		t.Fatalf("%v", d)
	}
}

func TestACommitMessageIsReadToo(t *testing.T) {
	message := "One\n\n" + sampleValue
	f := newFixture(t, nil)
	f.must(t, "repo.sync", repoIn{"repo": "demo"})
	f.must(t, "repo.start", repoIn{"repo": "demo", "topic": "note"})
	dir, _ := f.w.clone("demo")
	write(t, dir, "a.txt", "one\n")
	d := f.must(t, "repo.diff", repoIn{"repo": "demo"})
	_, err := f.call(t, "repo.push", repoIn{"repo": "demo", "message": message, "branch": "topcoat/note", "diff_sha256": d["sha256"]})
	refused(t, err, "the commit message contains")

	w := localWorkshop(t)
	must(t, w, context.Background(), "workshop.create", `{"repo":"app"}`)
	must(t, w, localCtx("main"), "repo.sync", `{"repo":"app"}`)
	must(t, w, localCtx("main"), "repo.start", `{"repo":"app","topic":"note"}`)
	dir, _ = w.clone("app")
	write(t, dir, "a.txt", "one\n")
	_, err = call(t, w, localCtx("main"), "repo.commit", `{"repo":"app","message":"One: PASSWORD=hunter2hunter2"}`)
	refused(t, err, "the commit message contains")
	must(t, w, localCtx("main"), "repo.commit", `{"repo":"app","message":"Read the password from the settings"}`)
}
