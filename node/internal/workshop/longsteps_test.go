package workshop

import (
	"context"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
	"time"

	"topcoat/node/internal/protocol"
)

// A clone is held up in these tests by the repository's lock, which it takes for its last step.

func left(t *testing.T, w *Workshop) {
	t.Helper()
	for _, d := range []string{clonesDir, ".runs"} {
		if ents, _ := os.ReadDir(filepath.Join(w.dir, d)); len(ents) != 0 {
			t.Fatalf("%s is not empty: %v", d, ents)
		}
	}
}

func TestAFirstFetchGoesOnAfterItsCallAndIsMadeOnce(t *testing.T) {
	f := newFixture(t, nil)
	unlock := f.w.lock("demo")
	begin := time.Now()
	got := f.must(t, "repo.sync", repoIn{"repo": "demo", "wait_seconds": 1})
	id, _ := got["job_id"].(string)
	if got["running"] != true || len(id) != 24 || time.Since(begin) > 10*time.Second {
		t.Fatalf("start: %v after %s", got, time.Since(begin))
	}
	// the half-made copy is not there for anybody else, and a second click joins the first
	_, err := f.w.clone("demo")
	refused(t, err, "not cloned yet")
	if again := f.must(t, "repo.sync", repoIn{"repo": "demo", "wait_seconds": 1}); again["job_id"] != id {
		t.Fatalf("a second clone began: %v", again)
	}
	unlock()
	done := f.must(t, "repo.sync", repoIn{"repo": "demo", "job_id": id, "wait_seconds": 15})
	if done["running"] != nil || done["branch"] != "main" || done["updated"] != true || done["clean"] != true {
		t.Fatalf("done: %v", done)
	}
	// from now on it is a plain fetch
	if next := f.must(t, "repo.sync", repoIn{"repo": "demo", "wait_seconds": 1}); next["running"] != nil {
		t.Fatalf("fetch: %v", next)
	}
	left(t, f.w)
}

func TestACallThatIsCutOffDoesNotStopTheClone(t *testing.T) {
	bare, url := remoteRepo(t)
	w := localWorkshop(t)
	remote := WithSpec(context.Background(), Spec{URL: url, Branch: "main"})
	unlock := w.lock("app")
	// a hub that does not know the answer "running" gets none
	short, cancel := context.WithTimeout(remote, 300*time.Millisecond)
	defer cancel()
	if out, err := call(t, w, short, "workshop.clone", `{"repo":"app"}`); err == nil {
		t.Fatalf("an unfinished clone was answered: %v", out)
	}
	out := must(t, w, remote, "workshop.clone", `{"repo":"app","wait_seconds":1}`)
	if out["running"] != true || out["created"] != nil {
		t.Fatalf("running: %v", out)
	}
	unlock()
	w.stepsMu.Lock()
	step := w.steps[out["job_id"].(string)]
	w.stepsMu.Unlock()
	<-step.done
	// nobody asked for the result yet: a new call for the same gets it instead of "exists already"
	if out = must(t, w, remote, "workshop.clone", `{"repo":"app","wait_seconds":1}`); out["created"] != true || out["default_branch"] != "main" {
		t.Fatalf("done: %v", out)
	}
	_, err := call(t, w, remote, "workshop.clone", `{"repo":"app","wait_seconds":1}`)
	refused(t, err, "exists already")
	_, err = call(t, w, remote, "workshop.clone", `{"repo":"other","job_id":"`+step.id+`"}`)
	refused(t, err, "start it again")
	if got := gitIn(t, bare, "rev-parse", "main"); got != gitIn(t, filepath.Join(w.dir, ".origin", "app.git"), "rev-parse", "main") {
		t.Fatal("the clone is not the remote")
	}
	left(t, w)
}

func TestAFailedCloneLeavesNothingAndCanBeTriedAgain(t *testing.T) {
	_, url := remoteRepo(t)
	w := localWorkshop(t)
	_, err := call(t, w, WithSpec(context.Background(), Spec{URL: url + "-gone", Branch: "main"}), "repo.sync", `{"repo":"app"}`)
	if err == nil || !strings.Contains(err.Error(), "clone failed") {
		t.Fatalf("a clone of nothing: %v", err)
	}
	left(t, w)
	must(t, w, WithSpec(context.Background(), Spec{URL: url, Branch: "main"}), "repo.sync", `{"repo":"app"}`)
}

func TestARestartRemovesAHalfMadeClone(t *testing.T) {
	w := localWorkshop(t)
	half := filepath.Join(w.dir, clonesDir, "app-1", "objects")
	if err := os.MkdirAll(half, 0o700); err != nil {
		t.Fatal(err)
	}
	dirStatesMu.Lock()
	delete(dirStates, w.dir) // another process
	dirStatesMu.Unlock()
	if _, err := New(Options{Dir: w.dir}); err != nil {
		t.Fatal(err)
	}
	left(t, w)
}

func TestAChangedConfigurationDoesNotStopAClone(t *testing.T) {
	_, url := remoteRepo(t)
	w := localWorkshop(t)
	remote := WithSpec(context.Background(), Spec{URL: url, Branch: "main"})
	unlock := w.lock("app")
	id := must(t, w, remote, "workshop.clone", `{"repo":"app","wait_seconds":1}`)["job_id"].(string)
	// the node makes a new workshop in the same directory when its tools configuration changes
	next, err := New(Options{Dir: w.dir, allowFileURLs: true})
	if err != nil {
		t.Fatal(err)
	}
	if ents, _ := os.ReadDir(filepath.Join(w.dir, clonesDir)); len(ents) != 1 {
		t.Fatalf("the clone on its way is gone: %v", ents)
	}
	unlock()
	if out := must(t, next, remote, "workshop.clone", `{"repo":"app","job_id":"`+id+`","wait_seconds":15}`); out["created"] != true {
		t.Fatalf("done: %v", out)
	}
	left(t, next)
}

func TestACloneIsNotSharedWithAnotherAccess(t *testing.T) {
	a := authFor(Spec{URL: "https://github.com/acme/app", Token: "one"})
	b := authFor(Spec{URL: "https://github.com/acme/app", Token: "two"})
	k := remoteKey("https://github.com/acme/app", a)
	if k == remoteKey("https://github.com/acme/app", b) || k == remoteKey("https://github.com/acme/app", nil) {
		t.Fatal("two accesses have one key")
	}
	if strings.Contains(k, a.value) || k != remoteKey("https://github.com/acme/app", a) {
		t.Fatalf("key: %s", k)
	}
}

func TestACopyOfARemovedRepositoryDoesNotAppear(t *testing.T) {
	w := localWorkshop(t)
	local := WithSpec(context.Background(), Spec{Local: true, Branch: "main"})
	must(t, w, local, "workshop.create", `{"repo":"app"}`)
	unlock := w.lock("app")
	id := must(t, w, local, "repo.sync", `{"repo":"app","wait_seconds":1}`)["job_id"].(string)
	if err := os.RemoveAll(filepath.Join(w.dir, ".origin", "app.git")); err != nil {
		t.Fatal(err)
	}
	w.stepsMu.Lock()
	step := w.steps[id]
	w.stepsMu.Unlock()
	unlock()
	<-step.done
	if step.err == nil {
		t.Fatalf("a copy was made: %v", step.result)
	}
	if _, err := os.Stat(filepath.Join(w.dir, "app")); err == nil {
		t.Fatal("the copy is there")
	}
	left(t, w)
}

func TestAStoppedGitReturnsWhileItsHelperHangs(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("the stand-in for git is a shell script")
	}
	bin := filepath.Join(t.TempDir(), "git")
	// like git's https helper with a server that says nothing: it keeps the error output open
	if err := os.WriteFile(bin, []byte("#!/bin/sh\nsleep 30 &\necho $! > \"$HOME/helper\"\nwait\n"), 0o700); err != nil { //nolint:gosec // G306: a program of the test
		t.Fatal(err)
	}
	w, err := New(Options{Dir: filepath.Join(t.TempDir(), "ws"), GitBin: bin})
	if err != nil {
		t.Fatal(err)
	}
	begin := time.Now()
	_, err = w.gitWithin(context.Background(), 200*time.Millisecond, "", nil, "", "clone")
	if err == nil || !strings.Contains(err.Error(), "did not finish") || time.Since(begin) > 20*time.Second {
		t.Fatalf("%v after %s", err, time.Since(begin))
	}
	// the helper is stopped too: it would wait on, with the credential in its environment
	pid, err := os.ReadFile(filepath.Join(w.home, "helper"))
	if err != nil {
		t.Fatal(err)
	}
	for end := time.Now().Add(5 * time.Second); running(strings.TrimSpace(string(pid))); time.Sleep(20 * time.Millisecond) {
		if time.Now().After(end) {
			t.Fatal("the helper goes on")
		}
	}
}

// running says whether a process works (a dead one that nobody has collected yet does not).
func running(pid string) bool {
	out, err := exec.Command("ps", "-o", "stat=", "-p", pid).Output() //nolint:gosec // G204: a fixed tool and the test's own process
	return err == nil && !strings.HasPrefix(strings.TrimSpace(string(out)), "Z")
}

func TestAResultIsKeptUntilALivingCallGotIt(t *testing.T) {
	w := localWorkshop(t)
	made := 0
	c := longCall{kind: "workshop.clone", repo: "app", key: "k", wait: 1, strict: true, adopt: true}
	ask := func(ctx context.Context) (any, error) {
		return w.long(ctx, c, func(context.Context, *longStep) (any, error) { made++; return made, nil })
	}
	s, err := w.longFor(context.Background(), c, func(context.Context, *longStep) (any, error) { made++; return made, nil })
	if err != nil {
		t.Fatal(err)
	}
	<-s.done
	over, cancel := context.WithCancel(context.Background())
	cancel()
	late := func() { // which of the two ends a call sees first is chance: often enough for both
		c.jobID = s.id
		for range 50 {
			_, _ = ask(over)
		}
		c.jobID = ""
	}
	late()
	if got, err := ask(context.Background()); err != nil || got != 1 {
		t.Fatalf("the result was lost with a call that was over: %v %v", got, err)
	}
	// once somebody has it, a call that is over does not give it out a second time
	late()
	if got, err := ask(context.Background()); err != nil || got != 2 {
		t.Fatalf("an old result was given out again: %v %v", got, err)
	}
}

func TestARestThatCannotBeDeletedDoesNotTurnTheWorkshopOff(t *testing.T) {
	if runtime.GOOS == "windows" || os.Getuid() == 0 {
		t.Skip("needs a folder this account cannot empty")
	}
	dir := filepath.Join(t.TempDir(), "ws")
	stuck := filepath.Join(dir, clonesDir, "app-1")
	if err := os.MkdirAll(filepath.Join(stuck, "objects"), 0o700); err != nil {
		t.Fatal(err)
	}
	if err := os.Chmod(stuck, 0o500); err != nil { //nolint:gosec // G302: a folder of the test
		t.Fatal(err)
	}
	defer os.Chmod(stuck, 0o700) //nolint:errcheck,gosec // so that the test's folder can be deleted
	if _, err := New(Options{Dir: dir}); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(stuck); err != nil {
		t.Fatalf("the test's folder was deleted after all: %v", err)
	}
}

func TestABuildGoesOnWhileTheRepositoryIsUsed(t *testing.T) {
	r := newSlowRunner()
	f := newFixture(t, func(o *Options) {
		o.Runner = r
		o.RunnerConfig = protocol.WorkshopRunner{Type: protocol.WorkshopRunnerDocker, Images: map[string]string{"build-node": "golang:1.27"}}
	})
	write(t, f.src, "node/cmd/topcoat-node/main.go", "package main\n")
	run(t, f.src, "add", "-A")
	run(t, f.src, "commit", "-q", "-m", "node")
	f.must(t, "repo.sync", repoIn{"repo": "demo"})
	got := f.must(t, "repo.build_node", repoIn{"repo": "demo", "version": "1", "wait_seconds": 1})
	if got["running"] != true || got["built"] != nil || got["log"] != "collecting ...\n" {
		t.Fatalf("start: %v", got)
	}
	<-r.started
	// the worktree is free, the same build is joined, another one is refused
	f.must(t, "repo.status", repoIn{"repo": "demo"})
	if again := f.must(t, "repo.build_node", repoIn{"repo": "demo", "version": "1", "wait_seconds": 1}); again["job_id"] != got["job_id"] {
		t.Fatalf("a second build began: %v", again)
	}
	_, err := f.call(t, "repo.build_node", repoIn{"repo": "demo", "version": "2"})
	refused(t, err, "still busy")
	r.release <- Result{ExitCode: 2, Output: "password = hunter2hunter2\n"}
	done := f.must(t, "repo.build_node", repoIn{"repo": "demo", "version": "1", "job_id": got["job_id"], "wait_seconds": 15})
	if done["running"] != nil || done["built"] != false || done["exit_code"].(float64) != 2 {
		t.Fatalf("done: %v", done)
	}
	// a new call builds anew: the worktree may have changed
	if next := f.must(t, "repo.build_node", repoIn{"repo": "demo", "version": "1", "wait_seconds": 1}); next["running"] != true || next["job_id"] == got["job_id"] {
		t.Fatalf("a new build: %v", next)
	}
	<-r.started
	r.release <- Result{ExitCode: 0}
	f.must(t, "repo.build_node", repoIn{"repo": "demo", "version": "1", "wait_seconds": 15})
	left(t, f.w)
}
