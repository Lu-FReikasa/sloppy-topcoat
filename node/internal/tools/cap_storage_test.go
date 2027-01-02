package tools

import (
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func sized(t *testing.T, path string, size int64) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		t.Fatal(err)
	}
	f, err := os.Create(path)
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	if err := f.Truncate(size); err != nil {
		t.Fatal(err)
	}
}

type scanAnswer struct {
	State            string
	Size, Files      int64
	Entries, Largest []storageEntry
	FilesSeen        int64 `json:"files_seen"`
}

func scanCall(t *testing.T, o Options, in map[string]any) (scanAnswer, error) {
	t.Helper()
	raw, _ := json.Marshal(in)
	out, err := storageScanCap(o).Invoke(context.Background(), raw)
	var a scanAnswer
	if err == nil {
		if err := json.Unmarshal(out, &a); err != nil {
			t.Fatal(err)
		}
	}
	return a, err
}

func TestStorageScanSumsFoldersAndNeverFollowsALink(t *testing.T) {
	root, outside := t.TempDir(), t.TempDir()
	sized(t, filepath.Join(root, "films", "old", "big.mkv"), 40<<20)
	sized(t, filepath.Join(root, "films", "small.nfo"), 100)
	sized(t, filepath.Join(root, ".ssh", "key"), 5)
	sized(t, filepath.Join(outside, "elsewhere.bin"), 90<<20)
	if err := os.Symlink(outside, filepath.Join(root, "link")); err != nil {
		t.Skip("no symlinks here: ", err)
	}
	o := Options{ScanRoots: []string{root}, storageWait: time.Minute}
	a, err := scanCall(t, o, map[string]any{"path": root})
	if err != nil {
		t.Fatal(err)
	}
	// the link counts as an entry of no size; what it points to is not part of the folder
	if a.State != "done" || a.Size != 40<<20+105 || a.Files != 4 {
		t.Fatalf("totals: %+v", a)
	}
	if a.Entries[0].Name != "films" || a.Entries[0].Size != 40<<20+100 {
		t.Fatalf("largest folder first: %+v", a.Entries)
	}
	if len(a.Largest) != 1 || a.Largest[0].Name != filepath.Join("films", "old", "big.mkv") {
		t.Fatalf("largest files: %+v", a.Largest)
	}
}

func TestStorageScanStaysInsideTheChosenFolders(t *testing.T) {
	root := t.TempDir()
	sized(t, filepath.Join(root, "a", "f"), 1)
	o := Options{ScanRoots: []string{filepath.Join(root, "a")}, storageWait: time.Minute}
	for _, path := range []string{root, filepath.Join(root, "ab"), filepath.Join(root, "a") + "/../.."} {
		if _, err := scanCall(t, o, map[string]any{"path": path}); err == nil {
			t.Errorf("%s was read", path)
		}
	}
	_, err := scanCall(t, o, map[string]any{"path": filepath.Join(root, "a", "gone")})
	if err == nil || !strings.Contains(err.Error(), "refresh") {
		t.Errorf("a folder the scan does not hold: %v", err)
	}
}

func TestStorageScanGoesOnWhenTheCallStopsWaiting(t *testing.T) {
	root := t.TempDir()
	for i := range 200 {
		sized(t, filepath.Join(root, strings.Repeat("d", 1+i%20), "f"+string(rune('a'+i%26))), 1)
	}
	c := storageScanCap(Options{ScanRoots: []string{root}, storageWait: time.Nanosecond})
	raw, _ := json.Marshal(map[string]any{"path": root})
	for range 1000 {
		out, err := c.Invoke(context.Background(), raw)
		if err != nil {
			t.Fatal(err)
		}
		if strings.Contains(string(out), `"state":"done"`) {
			return
		}
		time.Sleep(5 * time.Millisecond)
	}
	t.Fatal("the scan never finished")
}

type dupAnswer struct {
	State     string
	Redundant int64 `json:"redundant_size"`
	Groups    []dupGroup
	Stopped   bool
}

func TestStorageDuplicatesComparesContentNotNamesOrSizes(t *testing.T) {
	root := t.TempDir()
	write := func(name string, last byte) {
		t.Helper()
		b := make([]byte, 3<<20)
		b[len(b)-1] = last // differs only behind the head that is compared first
		p := filepath.Join(root, name)
		if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(p, b, 0o644); err != nil {
			t.Fatal(err)
		}
	}
	write("a/film.mkv", 1)
	write("b/copy.mkv", 1)
	write("b/other.mkv", 2)
	// a further name of the same file frees nothing
	if err := os.Link(filepath.Join(root, "a", "film.mkv"), filepath.Join(root, "a", "hard.mkv")); err != nil {
		t.Skip("no hard links here: ", err)
	}
	o := Options{ScanRoots: []string{root}, storageWait: time.Minute}
	raw, _ := json.Marshal(map[string]any{"path": root, "duplicates": true, "min_size": 1 << 20})
	out, err := storageScanCap(o).Invoke(context.Background(), raw)
	if err != nil {
		t.Fatal(err)
	}
	var a dupAnswer
	if err := json.Unmarshal(out, &a); err != nil {
		t.Fatal(err)
	}
	if a.State != "done" || a.Stopped || a.Redundant != 3<<20 || len(a.Groups) != 1 {
		t.Fatalf("answer: %s", out)
	}
	g := a.Groups[0]
	if len(g.Files) != 2 || g.Files[0].Path != filepath.Join("a", "film.mkv") || g.Files[1].Path != filepath.Join("b", "copy.mkv") {
		t.Fatalf("group: %+v", g)
	}
}
