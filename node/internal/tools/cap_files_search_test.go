package tools

import (
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
	"time"
)

func searchTree(t *testing.T) string {
	t.Helper()
	root, _ := filesTree(t)
	dir := filepath.Join(root, "Logs")
	if err := os.MkdirAll(dir, 0o750); err != nil {
		t.Fatal(err)
	}
	var older strings.Builder
	for i := range 3000 {
		fmt.Fprintf(&older, "line %d nothing\n", i)
	}
	older.WriteString("18:12:52 decision?directPlay=0&directStream=0 path=/library/metadata/86771\n")
	write := func(name, content string, age time.Duration) {
		p := filepath.Join(dir, name)
		if err := os.WriteFile(p, []byte(content), 0o600); err != nil {
			t.Fatal(err)
		}
		mt := time.Now().Add(-age)
		if err := os.Chtimes(p, mt, mt); err != nil {
			t.Fatal(err)
		}
	}
	write("Server.1.log", older.String(), 2*time.Hour)
	write("Server.log", "a\n18:13:00 decision?directPlay=1 path=/library/metadata/86771\nafter\npassword=hunter2 directPlay\n", time.Minute)
	write("other.txt", "directPlay in another file\n", time.Minute)
	write("id_rsa.log", "directPlay secret\n", time.Minute)
	return dir
}

func TestFilesSearchFindsInRotatedLogsNewestFirst(t *testing.T) {
	dir := searchTree(t)
	o := Options{ReadRoots: []string{filepath.Dir(dir)}}
	out, err := invoke(t, o, "files.search", mustJSON(map[string]any{"path": dir, "name": "server*.log*", "pattern": "directPlay=", "context": 1}))
	if err != nil {
		t.Fatal(err)
	}
	files := out["files"].([]any)
	if len(files) != 2 {
		t.Fatalf("want the two server logs, got %d: %v", len(files), files)
	}
	first := files[0].(map[string]any)
	if !strings.HasSuffix(first["path"].(string), "Server.log") {
		t.Errorf("the newest file must come first: %v", first["path"])
	}
	second := files[1].(map[string]any)
	shown := second["shown"].([]any)
	if second["matches"].(float64) != 1 || len(shown) != 1 {
		t.Fatalf("rotated log: %v", second)
	}
	hit := shown[0].(map[string]any)
	if hit["line"].(float64) != 3001 || !strings.Contains(hit["text"].(string), "directPlay=0") {
		t.Errorf("hit = %v", hit)
	}
	if b := hit["before"].([]any); len(b) != 1 || b[0] != "line 2999 nothing" {
		t.Errorf("context before = %v", hit["before"])
	}
	if out["secret_names_skipped"].(float64) != 0 {
		// id_rsa.log does not match the glob; it must not be counted either
		t.Errorf("skipped = %v", out["secret_names_skipped"])
	}
}

func TestFilesSearchMasksAndSkipsSecrets(t *testing.T) {
	dir := searchTree(t)
	o := Options{ReadRoots: []string{filepath.Dir(dir)}}
	out, err := invoke(t, o, "files.search", mustJSON(map[string]any{"path": dir, "pattern": "hunter2"}))
	if err != nil {
		t.Fatal(err)
	}
	if out["matches"].(float64) != 0 {
		t.Errorf("a search for a secret value confirmed it: %v", out)
	}
	out, err = invoke(t, o, "files.search", mustJSON(map[string]any{"path": dir, "pattern": "directPlay"}))
	if err != nil {
		t.Fatal(err)
	}
	all := mustJSON(out)
	if strings.Contains(all, "hunter2") || strings.Contains(all, "id_rsa") {
		t.Errorf("a secret or a secret-named file came through: %s", all)
	}
	if out["secret_names_skipped"].(float64) != 1 {
		t.Errorf("skipped = %v", out["secret_names_skipped"])
	}
}

func TestFilesSearchRefusesOutsideAndBadInput(t *testing.T) {
	dir := searchTree(t)
	o := Options{ReadRoots: []string{dir}}
	for _, in := range []string{
		mustJSON(map[string]any{"path": filepath.Dir(dir), "pattern": "x"}),
		mustJSON(map[string]any{"path": dir, "pattern": "(", "regex": true}),
		mustJSON(map[string]any{"path": dir, "pattern": "x", "name": "["}),
		mustJSON(map[string]any{"path": dir, "pattern": "x", "context": 9}),
	} {
		if _, err := invoke(t, o, "files.search", in); err == nil {
			t.Errorf("accepted %s", in)
		}
	}
}

func TestFilesSearchSharesTheShownLinesOverTheFiles(t *testing.T) {
	dir := searchTree(t)
	o := Options{ReadRoots: []string{filepath.Dir(dir)}}
	out, err := invoke(t, o, "files.search", mustJSON(map[string]any{"path": dir, "name": "server*", "pattern": "decision|line 1", "regex": true, "max_matches": 4}))
	if err != nil {
		t.Fatal(err)
	}
	files := out["files"].([]any)
	newest, older := files[0].(map[string]any), files[1].(map[string]any)
	if len(newest["shown"].([]any)) != 1 || len(older["shown"].([]any)) != 2 || older["shown"].([]any)[0].(map[string]any)["repeats"] == nil {
		t.Fatalf("the busy older log must share: newest %v, older %d shown of %v", newest["shown"], len(older["shown"].([]any)), older["matches"])
	}
}

func TestFilesSearchReadsARegexWrittenWithoutTheSwitch(t *testing.T) {
	dir := searchTree(t)
	o := Options{ReadRoots: []string{filepath.Dir(dir)}}
	out, err := invoke(t, o, "files.search", mustJSON(map[string]any{"path": dir, "name": "server*", "pattern": `directPlay=0|nothing\.here`}))
	if err != nil {
		t.Fatal(err)
	}
	if out["matches"].(float64) != 1 || out["pattern_read_as"] == nil {
		t.Errorf("a regex without regex=true: %v", out)
	}
	for _, plain := range []string{"LA.mkv", "a+b", "Plex Media Server"} {
		if looksLikeRegex(plain) {
			t.Errorf("%q read as a regex", plain)
		}
	}
}

func TestFileErrorsNameTheReleasedFoldersAndTheLikelyPath(t *testing.T) {
	root, _ := filesTree(t)
	o := Options{ReadRoots: []string{root}}
	_, err := invoke(t, o, "files.list", pathArg("/host/share/logs/sub"))
	if err == nil || !strings.Contains(err.Error(), "Released folders on this node: "+root) || !strings.Contains(err.Error(), "Probably meant: "+filepath.Join(root, "sub")) {
		t.Fatalf("%v", err)
	}
	if runtime.GOOS != "windows" {
		// /host/logs/sub is the share form of the folder itself (N3): read, not refused
		out, err := invoke(t, o, "files.list", pathArg("/host/logs/sub"))
		if err != nil || out["path"] != filepath.Join(root, "sub") {
			t.Fatalf("%v %v", out, err)
		}
	}
}

func TestFilesSearchListsOnlyFilesWithMatchesAndSeesEscapedDots(t *testing.T) {
	if !looksLikeRegex(`LA\.mkv`) || !looksLikeRegex(`a|b`) {
		t.Error("an escaped dot or an alternation is a regex")
	}
	dir := searchTree(t)
	o := Options{ReadRoots: []string{filepath.Dir(dir)}}
	out, err := invoke(t, o, "files.search", mustJSON(map[string]any{"path": dir, "pattern": "metadata/86771"}))
	if err != nil {
		t.Fatal(err)
	}
	if len(out["files"].([]any)) != 2 || out["files_searched"].(float64) != 3 || out["files_without_match"].(float64) != 1 {
		t.Errorf("files = %v searched %v without %v", len(out["files"].([]any)), out["files_searched"], out["files_without_match"])
	}
}
