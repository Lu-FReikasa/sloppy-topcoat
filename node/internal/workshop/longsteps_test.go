package workshop

import (
	"context"
	"os"
	"path/filepath"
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
	if _, err := New(Options{Dir: w.dir}); err != nil {
		t.Fatal(err)
	}
	left(t, w)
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
