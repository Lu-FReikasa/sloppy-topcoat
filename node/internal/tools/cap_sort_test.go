package tools

import (
	"context"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
)

func sortSetup(t *testing.T) (o Options, down, lib string) {
	t.Helper()
	down, lib = t.TempDir(), t.TempDir()
	o = Options{SortAreas: []SortArea{{Name: "complete", Path: down, Downloads: true}, {Name: "films", Path: lib}},
		StatFS: func(string) (FSStat, error) { return FSStat{AvailBytes: 1 << 40}, nil }}
	return o, down, lib
}

func put(t *testing.T, root, rel, body string) {
	t.Helper()
	p := filepath.Join(root, rel)
	if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(p, []byte(body), 0o644); err != nil {
		t.Fatal(err)
	}
}

func lastJob(t *testing.T) sortJob {
	t.Helper()
	sortJobs.wg.Wait()
	return sortJobList()[0]
}

func read(t *testing.T, p string) string {
	t.Helper()
	b, err := os.ReadFile(p)
	if err != nil {
		t.Fatal(err)
	}
	return string(b)
}

func TestSortPlaceCopiesAndNeverOverwrites(t *testing.T) {
	o, down, lib := sortSetup(t)
	put(t, down, "Some.Film.1958/film.mkv", "new film")
	put(t, lib, "Classics/TAKEN.mkv", "other")
	place := func(name string) error {
		_, err := o.sortPlace(context.Background(), sortPlaceInput{"complete", "Some.Film.1958/film.mkv", "films", "Classics", name})
		return err
	}
	if err := place("TAKEN.mkv"); err == nil {
		t.Fatal("an existing file must refuse")
	}
	if err := place("FILM.mkv"); err != nil {
		t.Fatal(err)
	}
	if j := lastJob(t); j.State != "done" {
		t.Fatalf("job: %+v", j)
	}
	if read(t, filepath.Join(lib, "Classics/FILM.mkv")) != "new film" || read(t, filepath.Join(down, "Some.Film.1958/film.mkv")) != "new film" {
		t.Fatal("copy and original must both be there")
	}
	if read(t, filepath.Join(lib, "Classics/TAKEN.mkv")) != "other" {
		t.Fatal("overwritten")
	}
}

func TestSortRefusesPathsOutside(t *testing.T) {
	o, down, lib := sortSetup(t)
	put(t, down, "a.mkv", "x")
	outside := t.TempDir()
	put(t, outside, "secret.mkv", "s")
	if err := os.Symlink(outside, filepath.Join(down, "link")); err != nil {
		t.Skip("no symlinks here")
	}
	if err := os.Symlink(outside, filepath.Join(lib, "out")); err != nil {
		t.Fatal(err)
	}
	for _, in := range []sortPlaceInput{
		{"complete", "../a.mkv", "films", "", "b.mkv"},
		{"complete", "/etc/passwd", "films", "", "b.mkv"},
		{"complete", "link/secret.mkv", "films", "", "b.mkv"},
		{"complete", "a.mkv", "films", "out", "b.mkv"},
		{"complete", "a.mkv", "films", "out/new", "b.mkv"},
		{"complete", "a.mkv", "films", "", "../b.mkv"},
		{"complete", "a.mkv", "films", "", ".hidden.mkv"},
		{"complete", "a.mkv", "films", "", "b.sh"},
		{"films", "a.mkv", "complete", "", "b.mkv"},
	} {
		if _, err := o.sortPlace(context.Background(), in); err == nil {
			sortJobs.wg.Wait()
			t.Errorf("%+v was accepted", in)
		}
	}
	if des, _ := os.ReadDir(outside); len(des) != 1 {
		t.Fatalf("something was written outside: %v", des)
	}
}

func TestSortScanAndQuarantine(t *testing.T) {
	o, down, lib := sortSetup(t)
	put(t, down, "Show S01/e1.mkv", "episode one")
	put(t, down, "New Film/film.mkv", "nobody has this")
	put(t, down, "Almost/x.mkv", "same size A")
	put(t, lib, "Show/e1.mkv", "episode one")
	put(t, lib, "Almost/x.mkv", "same size B")
	out, err := o.sortScan(context.Background(), "complete")
	if err != nil {
		t.Fatal(err)
	}
	states := map[string]string{}
	for _, e := range out.(map[string]any)["entries"].([]sortEntry) {
		states[e.Name] = e.State
	}
	if states["Show S01"] != "in_library" || states["New Film"] != "not_in_library" || states["Almost"] != "not_in_library" {
		t.Fatal(states)
	}

	// a same-size file that differs stays where it is
	if _, err := o.sortQuarantine(context.Background(), sortQuarantineInput{"complete", "Almost/x.mkv", "films", "Almost/x.mkv"}); err != nil {
		t.Fatal(err)
	}
	if j := lastJob(t); j.State != "failed" || read(t, filepath.Join(down, "Almost/x.mkv")) != "same size A" {
		t.Fatalf("%+v", j)
	}
	if _, err := o.sortQuarantine(context.Background(), sortQuarantineInput{"complete", "Show S01/e1.mkv", "films", "Show/e1.mkv"}); err != nil {
		t.Fatal(err)
	}
	j := lastJob(t)
	if j.State != "done" || !strings.HasPrefix(j.To, "complete/"+quarantineDir+"/") {
		t.Fatalf("%+v", j)
	}
	if read(t, filepath.Join(down, strings.TrimPrefix(j.To, "complete/"))) != "episode one" {
		t.Fatal("the file is not in the quarantine")
	}
}

// With MKVToolNix and ffmpeg installed: the real binaries on a generated file.
func TestTracksWithMKVToolNix(t *testing.T) {
	merge, err1 := exec.LookPath("mkvmerge")
	edit, err2 := exec.LookPath("mkvpropedit")
	ffmpeg, err3 := exec.LookPath("ffmpeg")
	if err1 != nil || err2 != nil || err3 != nil {
		t.Skip("needs mkvmerge, mkvpropedit and ffmpeg")
	}
	o, _, lib := sortSetup(t)
	o.Mkv = MKVToolNix{Mkvmerge: merge, Mkvpropedit: edit}
	put(t, lib, "s.srt", "1\n00:00:00,100 --> 00:00:00,900\nA\n")
	file := filepath.Join(lib, "a.mkv")
	gen := exec.Command(ffmpeg, "-v", "error", "-f", "lavfi", "-i", "testsrc=size=64x64:rate=5", "-f", "lavfi", "-i", "sine",
		"-f", "lavfi", "-i", "sine=f=880", "-i", filepath.Join(lib, "s.srt"), "-map", "0", "-map", "1", "-map", "2", "-map", "3",
		"-t", "1", "-c:v", "mpeg4", "-c:a", "aac", "-c:s", "srt", file)
	if b, err := gen.CombinedOutput(); err != nil {
		t.Fatalf("%v: %s", err, b)
	}
	reg := NewRegistry(o)
	call := func(name, in string) map[string]any {
		t.Helper()
		out, err := invoke(t, o, name, in)
		if err != nil {
			t.Fatalf("%s: %v", name, err)
		}
		return out
	}
	if _, ok := reg.Get("tracks.remux"); !ok {
		t.Fatal("not offered")
	}
	call("tracks.edit", `{"area":"films","path":"a.mkv","edits":[{"id":2,"name":"Deutsch","language":"ger","default":true}]}`)
	// drop the first audio track, put the subtitle before the audio
	call("tracks.remux", `{"area":"films","path":"a.mkv","keep":[0,3,2]}`)
	j := lastJob(t)
	if j.State != "done" {
		t.Fatalf("%+v", j)
	}
	got, err := o.mkvTracks(context.Background(), file)
	if err != nil {
		t.Fatal(err)
	}
	if len(got) != 3 || got[1].Type != "subtitles" || got[2].Name != "Deutsch" {
		t.Fatalf("%+v", got)
	}
	if m, _ := filepath.Glob(filepath.Join(lib, quarantineDir, "*", "a.mkv")); len(m) != 1 {
		t.Fatal("the original is not in the quarantine")
	}
}
