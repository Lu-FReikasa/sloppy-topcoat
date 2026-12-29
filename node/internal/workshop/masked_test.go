package workshop

import (
	"fmt"
	"strings"
	"testing"

	"topcoat/node/internal/tools"
)

// keyFile is a file with a private key in the middle, with the given line end.
func keyFile(eol string) string {
	lines := []string{"NAME = 'x'", "PASSWORD = 'hunter2hunter2'", "KEY = '''", "-----BEGIN PRIVATE KEY-----"}
	for i := range 20 {
		lines = append(lines, fmt.Sprintf("Body%02dAAAA", i))
	}
	lines = append(lines, "-----END PRIVATE KEY-----", "'''", "", "def twice(x):", "    return x * 2", "LAST = 1")
	return strings.Join(lines, eol) + eol
}

func eachLineEnd(t *testing.T, test func(t *testing.T, eol string)) {
	for name, eol := range map[string]string{"LF": "\n", "CRLF": "\r\n"} {
		t.Run(name, func(t *testing.T) { test(t, eol) })
	}
}

// shownFile is the file as repo.read shows it as a whole.
func shownFile(t *testing.T, f *fixture, path string) []string {
	t.Helper()
	got := f.must(t, "repo.read", repoIn{"repo": "demo", "path": path})
	return strings.Split(got["text"].(string), "\n")
}

func TestReadKeepsTheLinesOfTheFile(t *testing.T) {
	eachLineEnd(t, func(t *testing.T, eol string) {
		f := newFixture(t, nil)
		f.must(t, "repo.sync", repoIn{"repo": "demo"})
		dir, _ := f.w.clone("demo")
		text := keyFile(eol)
		write(t, dir, "app/keys.py", text)
		raw := strings.Split(strings.TrimSuffix(text, "\n"), "\n")

		shown := shownFile(t, f, "app/keys.py")
		if len(shown) != len(raw) {
			t.Fatalf("%d lines shown of %d", len(shown), len(raw))
		}
		for i, l := range shown {
			same := i != 1 && (i < 3 || i > 24)
			if same != (l == raw[i]) {
				t.Fatalf("line %d: %q shown as %q", i+1, raw[i], l)
			}
			if i >= 3 && i <= 24 && strings.TrimSuffix(l, "\r") != tools.PrivateKeyMarker {
				t.Fatalf("line %d: %q", i+1, l)
			}
		}
		whole := f.must(t, "repo.read", repoIn{"repo": "demo", "path": "app/keys.py"})
		if whole["masked"].(float64) != 2 {
			t.Fatalf("masked: %v", whole["masked"])
		}
		// every range shows the same lines as the whole file
		for start := 1; start <= len(raw); start++ {
			for _, end := range []int{start, min(start+4, len(raw)), len(raw)} {
				part := f.must(t, "repo.read", repoIn{"repo": "demo", "path": "app/keys.py", "start_line": start, "end_line": end})
				if want := strings.Join(shown[start-1:end], "\n"); part["text"] != want || part["end_line"].(float64) != float64(end) {
					t.Fatalf("lines %d-%d: %q, want %q", start, end, part["text"], want)
				}
			}
		}
	})
}

func TestReadAndSearchKeepProgramCode(t *testing.T) {
	f := newFixture(t, nil)
	f.must(t, "repo.sync", repoIn{"repo": "demo"})
	dir, _ := f.w.clone("demo")
	text := "def login(token: str, name: str):\n    password: str = \"swordfish\"\n"
	write(t, dir, "app/login.py", text)
	write(t, dir, "app/login.txt", text)
	want := strings.TrimSuffix(strings.Replace(text, "swordfish", "«masked:secret_key»", 1), "\n")
	if got := strings.TrimSuffix(strings.Join(shownFile(t, f, "app/login.py"), "\n"), "\n"); got != want {
		t.Errorf("read %q, want %q", got, want)
	}
	if got := strings.Join(shownFile(t, f, "app/login.txt"), "\n"); strings.Contains(got, "token: str,") || strings.Contains(got, "swordfish") {
		t.Errorf("not a program source, read %q", got)
	}
	for i, l := range strings.Split(want, "\n") {
		if got, _ := maskedLine("app/login.py", strings.Split(text, "\n"), i+1); got != l {
			t.Errorf("search %q, want %q", got, l)
		}
	}
}

func TestSearchShowsTheLinesOfTheFile(t *testing.T) {
	eachLineEnd(t, func(t *testing.T, eol string) {
		f := newFixture(t, nil)
		f.must(t, "repo.sync", repoIn{"repo": "demo"})
		dir, _ := f.w.clone("demo")
		write(t, dir, "app/keys.py", keyFile(eol))
		write(t, dir, "app/größe.py", "x = 'AAAA'"+eol)
		write(t, dir, "schlüssel.key", "AAAA"+eol)
		write(t, dir, "app/long.py", "y = '"+strings.Repeat("ü", 400)+"' # AAAA"+eol)
		shown := shownFile(t, f, "app/keys.py")

		got := f.must(t, "repo.search", repoIn{"repo": "demo", "query": "A|hunter|return", "regex": true, "path": "app/keys.py"})
		hits := strings.Split(got["text"].(string), "\n")
		if len(hits) != 20 || got["matches"].(float64) != 20 { // -m 20
			t.Fatalf("hits: %v", got)
		}
		last := 0
		for _, h := range hits {
			var line int
			if _, err := fmt.Sscanf(h, "app/keys.py:%d:", &line); err != nil || line <= last {
				t.Fatalf("hit %q: %v", h, err)
			}
			last = line
			if want := fmt.Sprintf("app/keys.py:%d:%s", line, shown[line-1]); h != want {
				t.Fatalf("hit %q, want %q", h, want)
			}
		}

		other := f.must(t, "repo.search", repoIn{"repo": "demo", "query": "AAAA"})["text"].(string)
		if !strings.Contains(other, "app/größe.py:1:x = 'AAAA'") || strings.Contains(other, ".key") {
			t.Fatalf("names: %q", other)
		}
		if !strings.Contains(other, "app/long.py:1:y = '") || !strings.Contains(other, "ü…") {
			t.Fatalf("long line: %q", other)
		}
	})
}

func TestDiffShowsTheLinesOfTheFile(t *testing.T) {
	for name, change := range map[string]func(raw []string) []string{
		"above the key": func(raw []string) []string { raw[0] = "NAME = 'y'"; return raw },
		"below the key": func(raw []string) []string { raw[25] = "''' # end"; return raw },
		"one key line":  func(raw []string) []string { raw[14] = "Other"; return raw },
		"key moved":     func(raw []string) []string { return append([]string{"# one", "# two"}, raw...) },
		"key start gone": func(raw []string) []string {
			return append(append([]string{}, raw[:3]...), raw[4:]...)
		},
		"key gone": func(raw []string) []string { return append(append([]string{}, raw[:3]...), raw[25:]...) },
		"far below, with a heading": func(raw []string) []string {
			raw[len(raw)-1] = "LAST = 2"
			return raw
		},
		"file gone": func([]string) []string { return nil },
	} {
		t.Run(name, func(t *testing.T) {
			eachLineEnd(t, func(t *testing.T, eol string) {
				f := newFixture(t, nil)
				text := keyFile(eol)
				write(t, f.src, "app/keys.py", text)
				run(t, f.src, "-c", "core.autocrlf=false", "add", "-A")
				run(t, f.src, "commit", "-q", "-m", "keys")
				f.must(t, "repo.sync", repoIn{"repo": "demo"})
				dir, _ := f.w.clone("demo")
				raw := strings.Split(strings.TrimSuffix(text, eol), eol)
				write(t, dir, "app/keys.py", strings.Join(append(change(raw), ""), eol))
				write(t, dir, "app/util.py", "def twice(x):\n    return 2 * x\n")

				got := f.must(t, "repo.diff", repoIn{"repo": "demo"})
				diff := got["diff"].(string)
				if strings.Contains(diff, "Body") || strings.Contains(diff, "hunter2") {
					t.Fatalf("not masked:\n%s", diff)
				}
				if !strings.Contains(diff, "+    return 2 * x") {
					t.Fatalf("the other file is missing:\n%s", diff)
				}
				plain, err := f.w.git(f.ctx, dir, nil, "", "diff", "--cached", "--no-color", "HEAD")
				if err != nil {
					t.Fatal(err)
				}
				if strings.Count(plain, "\n") != strings.Count(diff, "\n") {
					t.Fatalf("the diff has another number of lines:\n%s", diff)
				}
				if got["sha256"] != diffHash(plain) || got["bytes"].(float64) != float64(len(plain)) {
					t.Fatalf("not the hash of the whole change: %v", got)
				}
				holdsKey := strings.Contains(plain, "\n Body") || strings.Contains(plain, "\n-Body") || strings.Contains(plain, "\n+Body")
				if holdsKey && (!strings.Contains(diff, tools.PrivateKeyMarker) || got["masked"].(float64) < 1) {
					t.Fatalf("masked %v:\n%s", got["masked"], diff)
				}
			})
		})
	}
}

func TestReadCutsInTheLastLine(t *testing.T) {
	f := newFixture(t, nil)
	f.must(t, "repo.sync", repoIn{"repo": "demo"})
	dir, _ := f.w.clone("demo")
	write(t, dir, "app/long.py", "a = 1\nb = '"+strings.Repeat("x", 2*readBytes)+"'\n")
	for _, start := range []int{1, 2} {
		got := f.must(t, "repo.read", repoIn{"repo": "demo", "path": "app/long.py", "start_line": start})
		if got["truncated"] != true || got["total_lines"].(float64) != 2 || got["masked"].(float64) != 0 {
			t.Fatalf("from line %d: %v", start, got)
		}
	}
}

func TestDiffLinesLookAsInTheFile(t *testing.T) {
	f := newFixture(t, nil)
	f.must(t, "repo.sync", repoIn{"repo": "demo"})
	dir, _ := f.w.clone("demo")
	write(t, dir, "app/conf.txt", "name: a b\napi_key: one two three\n")
	shown := shownFile(t, f, "app/conf.txt")
	diff := f.must(t, "repo.diff", repoIn{"repo": "demo"})["diff"].(string)
	for _, l := range shown[:2] {
		if !strings.Contains(diff, "\n+"+l+"\n") {
			t.Fatalf("%q is not in\n%s", l, diff)
		}
	}
}

func TestSearchCutsAVeryLongLineBetweenWords(t *testing.T) {
	line := "Bearer " + strings.Repeat("a", searchMaskBytes-30) + " word https://u:" + strings.Repeat("b", 60) + "@h/"
	if text, n := maskedLine("run.log", []string{line}, 1); text != "Bearer «masked:token» word …" || n != 1 {
		t.Fatalf("%q (%d)", text, n)
	}
}

func TestDiffShowsALineAsTheFileDoes(t *testing.T) {
	eachLineEnd(t, func(t *testing.T, eol string) {
		f := newFixture(t, nil)
		file := func(value, last string) string {
			lines := []string{"def f(token: str):", "    return token", "", "password = str("}
			for range 6 {
				lines = append(lines, "    'part'")
			}
			return strings.Join(append(lines, "    '"+value+"'", ")", "x = '"+last+"'"), eol) + eol
		}
		write(t, f.src, "app/part.py", file("horse one", "a"))
		run(t, f.src, "-c", "core.autocrlf=false", "add", "-A")
		run(t, f.src, "commit", "-q", "-m", "part")
		f.must(t, "repo.sync", repoIn{"repo": "demo"})
		dir, _ := f.w.clone("demo")
		before := shownFile(t, f, "app/part.py")
		write(t, dir, "app/part.py", file("horse two", "b"))
		write(t, dir, "app/new.go", "package app\n\nfunc g(token string) string { return token }\n")
		after := shownFile(t, f, "app/part.py")

		got := f.must(t, "repo.diff", repoIn{"repo": "demo"})
		diff := got["diff"].(string)
		for _, want := range []string{"-" + before[10], "+" + after[10], "-" + before[12], "+" + after[12], "+func g(token string) string { return token }"} {
			if !strings.Contains(diff, "\n"+want+"\n") {
				t.Errorf("%q is not in\n%s", want, diff)
			}
		}
		if strings.Contains(diff, "horse") || strings.Contains(strings.Join(before, ""), "horse") {
			t.Errorf("not masked:\n%s", diff)
		}
		found := f.must(t, "repo.search", repoIn{"repo": "demo", "query": "horse"})["text"].(string)
		if !strings.HasSuffix(strings.TrimSuffix(found, "\r"), strings.TrimSuffix(after[10], "\r")) {
			t.Errorf("search shows %q, the file %q", found, after[10])
		}
		if got["masked"].(float64) != 5 { // three lines around the change, one before and one after it
			t.Errorf("masked %v:\n%s", got["masked"], diff)
		}
	})
}
