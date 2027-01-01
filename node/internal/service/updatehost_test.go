package service

import (
	"context"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
)

func TestFileHostReplaceAndRestore(t *testing.T) {
	dir := t.TempDir()
	prog := filepath.Join(dir, "topcoat-node")
	if err := os.WriteFile(prog, []byte("old"), 0o755); err != nil { //nolint:gosec // test
		t.Fatal(err)
	}
	h := &fileHost{program: prog}
	ctx := context.Background()
	read := func() string { b, _ := os.ReadFile(prog); return string(b) }

	if err := h.ReplaceProgram(ctx, []byte("new")); err != nil || read() != "new" {
		t.Fatalf("replace: %v, file %q", err, read())
	}
	if err := h.RestoreProgram(ctx); err != nil || read() != "old" {
		t.Fatalf("restore: %v, file %q", err, read())
	}
	// Restoring twice (nothing kept any more) leaves the file alone.
	if err := h.RestoreProgram(ctx); err != nil || read() != "old" {
		t.Fatalf("second restore: %v, file %q", err, read())
	}
}

func TestFileHostDropsALeftoverFromAnOlderUpdate(t *testing.T) {
	dir := t.TempDir()
	prog := filepath.Join(dir, "topcoat-node")
	_ = os.WriteFile(prog, []byte("current"), 0o755)         //nolint:gosec // test
	_ = os.WriteFile(prog+".prev", []byte("ancient"), 0o755) //nolint:gosec // test
	h := &fileHost{program: prog}
	if err := h.ReplaceProgram(context.Background(), []byte("next")); err != nil {
		t.Fatal(err)
	}
	if err := h.RestoreProgram(context.Background()); err != nil {
		t.Fatal(err)
	}
	if b, _ := os.ReadFile(prog); string(b) != "current" {
		t.Fatalf("restored %q, want the file that was replaced, not the leftover", b)
	}
}

func TestFileHostWithoutAProgramFile(t *testing.T) {
	prog := filepath.Join(t.TempDir(), "topcoat-node")
	h := &fileHost{program: prog}
	if err := h.ReplaceProgram(context.Background(), []byte("new")); err != nil {
		t.Fatal(err)
	}
	if b, _ := os.ReadFile(prog); string(b) != "new" {
		t.Fatalf("file %q", b)
	}
}

// script is a fake program: it records how it was called and ends with the given code.
func script(calls, code string) []byte {
	return []byte("#!/bin/sh\necho \"$@\" >> " + calls + "\necho broken build >&2\nexit " + code + "\n")
}

func needsShell(t *testing.T) {
	t.Helper()
	if runtime.GOOS == "windows" {
		t.Skip("the fake program is a shell script")
	}
}

func TestCheckProgramRunsTheNewUpdaterAndLeavesNothingBehind(t *testing.T) {
	needsShell(t)
	dir := t.TempDir()
	calls := filepath.Join(t.TempDir(), "calls")
	h := newFileHost(filepath.Join(dir, Name), nil, nil)

	if err := h.CheckProgram(context.Background(), script(calls, "0")); err != nil {
		t.Fatal(err)
	}
	if got, _ := os.ReadFile(calls); string(got) != "updater --selftest\n" {
		t.Fatalf("called with %q", got)
	}
	err := h.CheckProgram(context.Background(), script(calls, "3"))
	if err == nil || !strings.Contains(err.Error(), "broken build") {
		t.Fatalf("err = %v, want the program's own message", err)
	}
	if entries, _ := os.ReadDir(dir); len(entries) != 0 {
		t.Fatalf("left behind: %v", entries)
	}
}

// swap replaces the program file the way an installer does: a new file renamed over the old one.
func swap(t *testing.T, path string, data []byte) {
	t.Helper()
	if err := os.WriteFile(path+".tmp", data, 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.Rename(path+".tmp", path); err != nil {
		t.Fatal(err)
	}
}

func TestProgramReplaced(t *testing.T) {
	needsShell(t)
	program := filepath.Join(t.TempDir(), Name)
	calls := filepath.Join(t.TempDir(), "calls")
	swap(t, program, script(calls, "0"))
	h := newFileHost(program, nil, nil)
	ctx := context.Background()

	if h.ProgramReplaced(ctx) {
		t.Fatal("unchanged file reported as replaced")
	}
	swap(t, program, script(calls, "1"))
	for range 2 {
		if h.ProgramReplaced(ctx) {
			t.Fatal("a program whose updater does not start must not take over")
		}
	}
	if got, _ := os.ReadFile(calls); strings.Count(string(got), "\n") != 1 {
		t.Fatalf("a broken file is tested once, not on every poll: %q", got)
	}
	swap(t, program, append(script(calls, "0"), '\n'))
	if !h.ProgramReplaced(ctx) {
		t.Fatal("a working new program was not noticed")
	}
}
