package workshop

import (
	"os"
	"path/filepath"
	"slices"
	"testing"
)

const (
	firstNode  = "3f0c2a4e-8a51-4b7e-9a0e-1f2d3c4b5a60"
	secondNode = "3f0c2a4e-8a51-4b7e-9a0e-1f2d3c4b5a61"
)

func startAs(t *testing.T, dir, nodeID string) *Workshop {
	t.Helper()
	w, err := New(Options{Dir: dir, NodeID: nodeID, allowFileURLs: true})
	if err != nil {
		t.Fatal(err)
	}
	return w
}

func writeIn(t *testing.T, parts ...string) string {
	t.Helper()
	p := filepath.Join(parts...)
	if err := os.MkdirAll(filepath.Dir(p), 0o700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(p, []byte("x\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	return p
}

func there(p string) bool {
	_, err := os.Stat(p)
	return err == nil
}

func TestCopiesGoWithTheirPairing(t *testing.T) {
	dir := localWorkshop(t).dir
	w := startAs(t, dir, firstNode)
	must(t, w, localCtx("main"), "workshop.create", `{"repo":"app"}`)
	must(t, w, localCtx("main"), "repo.sync", `{"repo":"app"}`)
	work := writeIn(t, dir, "app", "uncommitted.txt")
	build := writeIn(t, dir, "out", "app", "1", "app.bin")
	foreign := writeIn(t, dir, "mine", "notes.txt")
	gitIn(t, filepath.Dir(foreign), "init", "-q")

	if w := startAs(t, dir, firstNode); len(w.Deleted) != 0 || !there(work) {
		t.Fatalf("the same pairing lost its copies: %v", w.Deleted)
	}
	w = startAs(t, dir, secondNode)
	if !slices.Equal(w.Deleted, []string{"app"}) || there(filepath.Join(dir, "app")) || there(filepath.Join(dir, goneDir)) {
		t.Fatalf("deleted %v", w.Deleted)
	}
	if !there(build) || !there(foreign) || !there(filepath.Join(dir, ".origin", "app.git")) {
		t.Fatal("more than the copies went")
	}
	must(t, w, localCtx("main"), "repo.sync", `{"repo":"app"}`)
	if !there(filepath.Join(dir, "app", ".git")) || there(work) {
		t.Fatal("a local repository starts with a fresh copy from its origin")
	}
	if w := startAs(t, dir, secondNode); len(w.Deleted) != 0 || !there(filepath.Join(dir, "app")) {
		t.Fatal("the new pairing keeps its own copies")
	}
}

// A workshop from before the file existed: the pairing that runs keeps its copies.
func TestCopiesWithoutAnOwnerAreKept(t *testing.T) {
	w := localWorkshop(t)
	must(t, w, localCtx("main"), "workshop.create", `{"repo":"app"}`)
	must(t, w, localCtx("main"), "repo.sync", `{"repo":"app"}`)
	if w := startAs(t, w.dir, firstNode); len(w.Deleted) != 0 || !there(filepath.Join(w.dir, "app", ".git")) {
		t.Fatalf("deleted %v", w.Deleted)
	}
	// SetOwner does not take over a directory that has an owner
	if known, err := SetOwner(w.dir, secondNode); err != nil || !known {
		t.Fatal(known, err)
	}
	if owner, err := readOwner(w.dir); err != nil || owner != firstNode {
		t.Fatal(owner, err)
	}
}

// makeCopy makes a folder that looks like a clone of the workshop.
func makeCopy(t *testing.T, path string) {
	t.Helper()
	cfg := writeIn(t, path, ".git", "config")
	if err := os.WriteFile(cfg, []byte("[user]\n\temail = "+cloneEmail+"\n"), 0o600); err != nil {
		t.Fatal(err)
	}
}

func TestOnlyTheWorkshopsOwnFoldersAreCopies(t *testing.T) {
	dir, elsewhere := t.TempDir(), t.TempDir()
	if _, err := SetOwner(dir, firstNode); err != nil {
		t.Fatal(err)
	}
	makeCopy(t, filepath.Join(dir, "app"))
	makeCopy(t, filepath.Join(elsewhere, "moved"))
	writeIn(t, dir, "worktree", ".git") // a worktree or submodule of a person: .git is a file
	writeIn(t, dir, "notes.txt")
	outside := writeIn(t, elsewhere, "moved", "work.txt")
	inCopy := writeIn(t, elsewhere, "linked", "keep.txt")
	want := []string{"app"}
	if os.Symlink(filepath.Join(elsewhere, "moved"), filepath.Join(dir, "moved")) == nil { // Windows may refuse links
		want = append(want, "moved")
		if err := os.Symlink(filepath.Dir(inCopy), filepath.Join(dir, "app", "linked")); err != nil {
			t.Fatal(err)
		}
	}
	// an earlier start stopped after it had moved a copy aside
	makeCopy(t, filepath.Join(dir, goneDir, "half"))

	w := startAs(t, dir, secondNode)
	if !slices.Equal(w.Deleted, want) || there(filepath.Join(dir, "app")) || there(filepath.Join(dir, "moved")) || there(filepath.Join(dir, goneDir)) {
		t.Fatalf("deleted %v, want %v", w.Deleted, want)
	}
	for _, p := range []string{outside, inCopy, filepath.Join(dir, "worktree", ".git"), filepath.Join(dir, "notes.txt")} {
		if !there(p) {
			t.Errorf("%s went too", p)
		}
	}
}

// A repository may be called like the folder of the kept builds; then nothing is deleted.
func TestACopyThatHoldsTheBuildsIsNotDeleted(t *testing.T) {
	dir := t.TempDir()
	if _, err := SetOwner(dir, firstNode); err != nil {
		t.Fatal(err)
	}
	makeCopy(t, filepath.Join(dir, "app"))
	makeCopy(t, filepath.Join(dir, outDirName))
	build := writeIn(t, dir, outDirName, "app", "1", "app.bin")
	if _, err := New(Options{Dir: dir, NodeID: secondNode}); err == nil || !there(build) || !there(filepath.Join(dir, "app")) {
		t.Fatalf("%v, build kept: %v", err, there(build))
	}
}

func TestAForeignOwnerFileDeletesNothing(t *testing.T) {
	dir := t.TempDir()
	makeCopy(t, filepath.Join(dir, "app"))
	writeIn(t, dir, ownerFile)
	if _, err := New(Options{Dir: dir, NodeID: firstNode}); err == nil || !there(filepath.Join(dir, "app")) {
		t.Fatal(err)
	}
}

// A workshop that cannot tell whose copies it holds stays off.
func TestAnUnreadableOwnerKeepsTheWorkshopOff(t *testing.T) {
	w := localWorkshop(t)
	if err := os.Mkdir(filepath.Join(w.dir, ownerFile), 0o700); err != nil { // cannot be read as a file
		t.Fatal(err)
	}
	if _, err := New(Options{Dir: w.dir, NodeID: firstNode}); err == nil {
		t.Fatal("the workshop started without knowing whose copies it holds")
	}
}
