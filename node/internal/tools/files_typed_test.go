package tools

import (
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
)

// typedTree is two released folders as on an Unraid host: <base>/user/Media and <base>/user/Logs.
func typedTree(t *testing.T) (media, logs string) {
	t.Helper()
	base, err := filepath.EvalSymlinks(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	media, logs = filepath.Join(base, "user", "Media"), filepath.Join(base, "user", "Logs")
	for _, p := range []string{
		filepath.Join(media, "FILME", "Weihnachten", "film.mkv"),
		filepath.Join(media, "notes.txt"),
		filepath.Join(logs, "notes.txt"),
		filepath.Join(media, ".ssh", "id_rsa"),
		filepath.Join(base, "private", "diary.txt"),
	} {
		if err := os.MkdirAll(filepath.Dir(p), 0o750); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(p, []byte("text\n"), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	return media, logs
}

func TestARelativePathIsReadInTheOneFolderThatHoldsIt(t *testing.T) {
	media, logs := typedTree(t)
	o := filesOpts(media, logs)
	for _, typed := range []string{"FILME/Weihnachten", `FILME\Weihnachten`, "Media/FILME/Weihnachten", "./FILME/Weihnachten"} {
		out, err := invoke(t, o, "files.list", pathArg(typed))
		if err != nil {
			t.Fatalf("%s: %v", typed, err)
		}
		want := filepath.Join(media, "FILME", "Weihnachten")
		if out["path"] != want || !strings.Contains(out["path_read_as"].(string), want) {
			t.Errorf("%s: %v", typed, out)
		}
	}
	out, err := readFile(t, o, pathArg("FILME/Weihnachten/film.mkv"))
	if err != nil || out["path_read_as"] == nil {
		t.Fatalf("files.read of a relative path: %v %v", out, err)
	}
}

func TestARelativePathInSeveralFoldersNamesThem(t *testing.T) {
	media, logs := typedTree(t)
	_, err := readFile(t, filesOpts(media, logs), pathArg("notes.txt"))
	wantRefused(t, err, "ambiguous")
	if !strings.Contains(err.Error(), filepath.Join(media, "notes.txt")) || !strings.Contains(err.Error(), filepath.Join(logs, "notes.txt")) {
		t.Errorf("the candidates are not named: %v", err)
	}
}

func TestATypedPathStaysInsideTheReleasedFolders(t *testing.T) {
	media, logs := typedTree(t)
	o := filesOpts(media, logs)
	cases := map[string]string{
		"../private/diary.txt":          "'..'",
		"FILME/../../private/diary.txt": "'..'",
		"private/diary.txt":             "Released folders on this node",
		".ssh/id_rsa":                   "secret",
		`\\host\Media\..\..\private`:    "'..'",
		`\\host\Media\.ssh\id_rsa`:      "secret",
		`\\host\Backups\x`:              `no released folder is called "Backups"`,
		`\\host`:                        "without a share name",
	}
	device := "absolute" // device paths keep the form check's refusal
	if runtime.GOOS == "windows" {
		device = "UNC and device paths"
	}
	cases[`\\.\Media\notes.txt`], cases[`\\?\Media\notes.txt`] = device, device
	for typed, want := range cases {
		_, err := readFile(t, o, pathArg(typed))
		wantRefused(t, err, typed)
		if !strings.Contains(err.Error(), want) {
			t.Errorf("%s: want %q in %v", typed, want, err)
		}
	}
	// a link inside a released folder that leads out of it is not found by a relative path
	if err := os.Symlink(filepath.Join(filepath.Dir(filepath.Dir(media)), "private"), filepath.Join(media, "out")); err != nil {
		t.Skipf("no symlinks here: %v", err)
	}
	if _, err := readFile(t, o, pathArg("out/diary.txt")); err == nil || strings.Contains(err.Error(), "do not read") {
		t.Errorf("a link out of the folder was followed: %v", err)
	}
}

func TestAShareMapsToTheReleasedFolderOfThatName(t *testing.T) {
	media, logs := typedTree(t)
	o := filesOpts(media, logs)
	for _, typed := range []string{`\\unraid-host\Media\FILME\Weihnachten`, `\unraid-host\Media\FILME\Weihnachten`, `\\unraid-host\media\FILME\Weihnachten`} {
		out, err := invoke(t, o, "files.list", pathArg(typed))
		if err != nil {
			t.Fatalf("%s: %v", typed, err)
		}
		if out["path"] != filepath.Join(media, "FILME", "Weihnachten") || !strings.Contains(out["path_read_as"].(string), "share path") {
			t.Errorf("%s: %v", typed, out)
		}
	}
	// two released folders of that name: both are named
	other := filepath.Join(filepath.Dir(filepath.Dir(media)), "disk1", "Media")
	if err := os.MkdirAll(other, 0o750); err != nil {
		t.Fatal(err)
	}
	_, err := invoke(t, filesOpts(media, other), "files.list", pathArg(`\\host\Media`))
	wantRefused(t, err, "two shares")
	if !strings.Contains(err.Error(), media) || !strings.Contains(err.Error(), other) {
		t.Errorf("the candidates are not named: %v", err)
	}
}

func TestAShareWithSlashesMapsLikeTheSharePath(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("the /host/Share form is a POSIX path")
	}
	media, logs := typedTree(t)
	o := filesOpts(media, logs)
	for _, typed := range []string{"/unraid-host/Media/FILME/Weihnachten", "/unraid-host/media/FILME/Weihnachten/"} {
		out, err := invoke(t, o, "files.list", pathArg(typed))
		if err != nil {
			t.Fatalf("%s: %v", typed, err)
		}
		if out["path"] != filepath.Join(media, "FILME", "Weihnachten") || !strings.Contains(out["path_read_as"].(string), "share path") {
			t.Errorf("%s: %v", typed, out)
		}
	}
	// a secret below the share stays refused, and ".." is not walked out
	_, err := invoke(t, o, "files.read", pathArg("/unraid-host/Media/.ssh/id_rsa"))
	wantRefused(t, err, "a secret through the share form")
	_, err = invoke(t, o, "files.list", pathArg("/unraid-host/Media/../../private"))
	wantRefused(t, err, "'..' through the share form")
	// a first part that is a directory of this host is a real path, not a share: used as given
	base := filepath.Dir(filepath.Dir(media))
	// a link inside the share that leads out of it stays refused after the mapping
	if os.Symlink(filepath.Join(base, "private"), filepath.Join(media, "out")) == nil {
		_, err = invoke(t, o, "files.read", pathArg("/unraid-host/Media/out/diary.txt"))
		wantRefused(t, err, "a link out of the share through the share form")
	}
	if _, err := invoke(t, o, "files.list", pathArg(filepath.Join(base, "private"))); err == nil {
		t.Error("a folder outside the released ones was listed")
	}
	// a second part that names no released folder: the path is used as given (and refused)
	_, err = invoke(t, o, "files.list", pathArg("/unraid-host/Other/x"))
	wantRefused(t, err, "an unknown share")
	// two released folders of that name: both are named
	other := filepath.Join(base, "disk1", "Media")
	if err := os.MkdirAll(other, 0o750); err != nil {
		t.Fatal(err)
	}
	_, err = invoke(t, filesOpts(media, other), "files.list", pathArg("/unraid-host/Media"))
	wantRefused(t, err, "two shares")
	if err == nil || !strings.Contains(err.Error(), other) {
		t.Errorf("the candidates are not named: %v", err)
	}
}

func TestAnAbsolutePathIsUsedAsGiven(t *testing.T) {
	media, logs := typedTree(t)
	out, err := invoke(t, filesOpts(media, logs), "files.list", pathArg(media))
	if err != nil || out["path_read_as"] != nil {
		t.Fatalf("%v %v", out, err)
	}
}

func TestSearchAndProbeSayHowATypedPathWasRead(t *testing.T) {
	media, logs := typedTree(t)
	o := filesOpts(media, logs)
	o.Media = fakeProber{"film.mkv": probeOriginal}
	out, err := invoke(t, o, "files.search", mustJSON(map[string]any{"path": `\\unraid-host\Media\FILME\Weihnachten`, "pattern": "text"}))
	if err != nil || !strings.Contains(fmt.Sprint(out["path_read_as"]), "share path") {
		t.Fatalf("files.search: %v %v", out, err)
	}
	out, err = invoke(t, o, "media.probe", pathArg("FILME/Weihnachten/film.mkv"))
	if err != nil {
		t.Fatal(err)
	}
	if f := out["files"].([]any)[0].(map[string]any); !strings.Contains(fmt.Sprint(f["path_read_as"]), "relative path") {
		t.Errorf("media.probe: %v", f)
	}
}

// On Windows a relative path is not even probed in a form the file reader refuses: reserved device
// names, streams, trailing dots. Each is refused like a path that no released folder holds.
func TestATypedPathInARefusedWindowsFormIsNotProbed(t *testing.T) {
	if runtime.GOOS != "windows" {
		t.Skip("Windows forms; the string rules are tested in files_path_test.go")
	}
	media, logs := typedTree(t)
	o := filesOpts(media, logs)
	for _, typed := range []string{"COM1", `FILME\NUL`, "notes.txt::$DATA", "FILME.", `\\host\Media\notes.txt:x`} {
		if _, err := readFile(t, o, pathArg(typed)); err == nil {
			t.Errorf("%s was accepted", typed)
		}
	}
}
