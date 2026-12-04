package tools

import (
	"os"
	"path/filepath"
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
		`\\.\Media\notes.txt`:           "absolute",
		`\\?\Media\notes.txt`:           "absolute",
		`\\host`:                        "without a share name",
	}
	for typed, want := range cases {
		_, err := readFile(t, o, pathArg(typed))
		wantRefused(t, err, typed)
		if !strings.Contains(err.Error(), want) {
			t.Errorf("%s: want %q in %v", typed, want, err)
		}
	}
	// a link inside a released folder that leads out of it is not found by a relative path
	if err := os.Symlink(filepath.Join(filepath.Dir(filepath.Dir(media)), "private"), filepath.Join(media, "out")); err != nil {
		t.Fatal(err)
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

func TestAnAbsolutePathIsUsedAsGiven(t *testing.T) {
	media, logs := typedTree(t)
	out, err := invoke(t, filesOpts(media, logs), "files.list", pathArg(media))
	if err != nil || out["path_read_as"] != nil {
		t.Fatalf("%v %v", out, err)
	}
}
