package tools

import (
	"context"
	"encoding/json"
	"fmt"
	"math/rand"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"testing"
	"time"
)

// partFile has a private key, a value on its own line and a few others, with the given line end.
func partFile(eol string) string {
	lines := []string{"start of the file", "DB_PASSWORD=horse one", "https://jane:horse2@host/ größe"}
	lines = append(lines, "-----BEGIN PRIVATE KEY-----")
	for i := range 20 {
		lines = append(lines, fmt.Sprintf("horseKey%02d", i))
	}
	lines = append(lines, "-----END PRIVATE KEY-----", "run --password", "  horse3", "user: jane", "token ghp_horsehorsehorsehorse0123", "end")
	return strings.Join(lines, eol) + eol
}

func TestFilesReadShowsAPartAsInTheFile(t *testing.T) {
	for _, eol := range []string{"\n", "\r\n"} {
		text := partFile(eol)
		whole, _ := MaskLines(text)
		if strings.Contains(whole, "horse") {
			t.Fatal(whole)
		}
		f := strings.NewReader(text)
		read := func(p filesReadParams) map[string]any {
			out, err := readFilePage(context.Background(), f, int64(len(text)), p)
			if err != nil {
				t.Fatal(err)
			}
			return out
		}
		at := map[int]int{} // where a line starts, and its number
		pos := 0
		for i, l := range strings.SplitAfter(text, "\n") {
			at[pos] = i
			pos += len(l)
		}
		lines := strings.SplitAfter(whole, "\n")
		for from := range len(text) {
			if _, ok := at[from]; !ok && from%7 != 0 {
				continue
			}
			for _, limit := range []int64{1, 7, 40, 200, 4096} {
				out := read(filesReadParams{offset: int64(from), limit: limit})
				got := out["content"].(string)
				if regexp.MustCompile(`horse|Key\d`).MatchString(got) || strings.Contains(got, "\uFFFD") {
					t.Fatalf("%d+%d: %q", from, limit, got)
				}
				if i, ok := at[from]; ok && limit == 4096 && got != strings.Join(lines[i:], "") {
					t.Fatalf("from line %d: %q", i+1, got)
				}
			}
		}
		for n := 1; n < 31; n++ {
			got := read(filesReadParams{tail: &n})["content"].(string)
			if want := strings.TrimSuffix(strings.Join(lines[len(lines)-1-n:], ""), "\n"); got != want {
				t.Fatalf("last %d lines: %q, want %q", n, got, want)
			}
		}
		if out := read(filesReadParams{limit: 4096}); out["masked"].(int) != 5 {
			t.Errorf("masked %v", out["masked"])
		}
		if out := read(filesReadParams{limit: 4096, grep: "horse"}); out["matches"].(int) != 0 {
			t.Errorf("found %v", out)
		}
	}
}

func TestFilesReadPagesALongLine(t *testing.T) {
	var b strings.Builder
	for i := range 6000 {
		fmt.Fprintf(&b, `"k%05d":"größe","token":"horse%d",`, i, i)
	}
	text := b.String()
	whole, _ := MaskLines(text)
	var all strings.Builder
	for from, pages := int64(0), 0; ; pages++ {
		out, err := readFilePage(context.Background(), strings.NewReader(text), int64(len(text)), filesReadParams{offset: from, limit: FilesPageBytes})
		if err != nil || out["output_cut"].(bool) || pages > 20 {
			t.Fatalf("page %d: %v, cut %v", pages, err, out["output_cut"])
		}
		all.WriteString(out["content"].(string))
		next, ok := out["next_offset"].(int64)
		if !ok {
			break
		}
		from = next
	}
	got := all.String()
	if strings.Contains(got, "horse") || len(got) > len(whole)+1000 {
		t.Fatalf("%d bytes, the whole has %d: %.200q", len(got), len(whole), got)
	}
	for i := range 6000 {
		if n := strings.Count(got, fmt.Sprintf(`"k%05d`, i)); n > 1 {
			t.Fatalf("key %d is there %d times", i, n)
		}
	}
	if n := strings.Count(got, `"k`); n < 5990 { // a border can stand in a name
		t.Errorf("%d of 6000 keys", n)
	}
}

// Every text here is searched line by line and compared with the text as a whole.
func TestLinesAreMaskedAsInTheWhole(t *testing.T) {
	begin, end := "-----BEGIN PRIVATE KEY-----", "-----END PRIVATE KEY-----"
	words := []string{
		"password", "token", "user", "=", ":", ":=", "=>", " ", " ", `"`, "'", "(", ")", "[", "]", "{", "}", ",", "|", "\\", "#", "//",
		"--password", "bearer", "basic", "horse123horse456horse789", `"horse3"`, "https://a:horse5@b/", "é", begin, end,
		"-----BEGIN PGP PRIVATE KEY BLOCK-----", "-----END PGP PRIVATE KEY BLOCK-----", "---- BEGIN SSH2 PRIVATE KEY ----", "---- END SSH2 PRIVATE KEY ----",
		"Private-Lines: 1", "Private-MAC: 00", "\n", "\n", "\n", "\r\n",
		`"password"`, "set(", "+", "?", "??", "||", ".or(", "in", "==", "!=", "--password=", "\n+", "\n? ", "\n: ", "\n",
	}
	r := rand.New(rand.NewSource(1)) //nolint:gosec // G404: texts for a test
	for range 3000 {
		text := ""
		for range 3 + r.Intn(40) {
			text += words[r.Intn(len(words))]
		}
		whole, _ := MaskLines(text)
		lines := strings.Split(whole, "\n")
		var m lineMasker
		for i, l := range strings.Split(text, "\n") {
			m.read(strings.TrimSuffix(l, "\r"))
			if got := m.mask(); strings.Count(got, "horse") > strings.Count(lines[i], "horse") {
				t.Fatalf("line %d of %q: %q, want %q", i+1, text, got, lines[i])
			}
			m.done()
		}
		from := r.Intn(len(text) + 1)
		to := from + r.Intn(len(text)-from+1)
		if got, _ := maskPart(text[:from], text[from:to], text[to:]); strings.Count(got, "horse") > strings.Count(whole, "horse") {
			t.Fatalf("%d to %d of %q: %q", from, to, text, got)
		}
		if got, _ := maskPart("", text, ""); got != whole {
			t.Fatalf("%q: %q, want %q", text, got, whole)
		}
	}
}

func TestPartsOfLongLinesTakeLittleTime(t *testing.T) {
	start := time.Now()
	for _, text := range []string{
		"token=" + strings.Repeat("\\", 32<<10), "token=" + strings.Repeat("(", 32<<10), "token=" + strings.Repeat(`"`, 32<<10),
		strings.Repeat("token=x ", 4<<10), strings.Repeat("a=", 16<<10), strings.Repeat(" #", 16<<10), strings.Repeat("-----BEGIN PRIVATE KEY-----", 1200),
	} {
		maskPart(text[:10<<10], text[10<<10:20<<10], text[20<<10:])
		var m lineMasker
		for range 2 {
			m.read(text)
			m.mask()
			m.done()
		}
		MaskOutput(strings.Repeat(text+"\n", 9), 100, 100, "…")
	}
	if d := time.Since(start); d > time.Minute {
		t.Errorf("%s", d)
	}
}

func TestCutLinesKeepsAKeyWhole(t *testing.T) {
	text := partFile("\n")
	lines := strings.SplitAfter(text, "\n")
	for n := range len(lines) {
		want := n
		if n > 3 && n < 25 { // the key has the lines 4 to 25
			want = 3
		}
		if got := CutLines(text, n); got != strings.Join(lines[want:], "") {
			t.Errorf("without %d lines: %.60q", n, got)
		}
	}
	if got := CutLines(text, -3); got != text {
		t.Errorf("%.60q", got)
	}
}

func TestFilesSearchShowsALineAsInTheFile(t *testing.T) {
	text := partFile("\n")
	whole, _ := MaskLines(text)
	lines := strings.Split(whole, "\n")
	for from := 0; from < len(text); from += 5 { // a large file is read from somewhere in it
		q := &lineQuery{re: regexp.MustCompile(".")}
		if from > 0 {
			q.re = regexp.MustCompile("horse|Key|e")
		}
		before, _ := readAround(strings.NewReader(text), int64(from), int64(from))
		res, err := scanFile(context.Background(), strings.NewReader(text[from:]), string(before), int64(from), from > 0, q, 100, 1, 1<<20, false, nil)
		if err != nil {
			t.Fatal(err)
		}
		all := fmt.Sprint(res.hits)
		if regexp.MustCompile(`horse|Key\d`).MatchString(all) {
			t.Fatalf("from %d: %s", from, all)
		}
		if from > 0 {
			continue
		}
		if len(res.hits) != 30 {
			t.Fatalf("%d hits", len(res.hits))
		}
		for _, h := range res.hits {
			if h.Text != lines[h.Line-1] || len(h.After) == 1 && h.After[0] != lines[h.Line] || len(h.Before) == 1 && h.Before[0] != lines[h.Line-2] {
				t.Errorf("line %d: %+v", h.Line, h)
			}
		}
	}
}

func TestFilesSearchReadsTheEndOfALargeFile(t *testing.T) {
	root, err := filepath.EvalSymlinks(t.TempDir()) // on Windows a short name can stand in it
	if err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(root, "app.log")
	key := partFile("\n")
	text := key + strings.Repeat("e", FilesSearchFileBytes-len(key)/2) + "\n"
	if err := os.WriteFile(path, []byte(text), 0o600); err != nil {
		t.Fatal(err)
	}
	raw, _ := json.Marshal(map[string]any{"path": path, "pattern": "horse"})
	out, err := filesSearchCap(Options{ReadRoots: []string{root}}).Invoke(context.Background(), raw)
	if err != nil {
		t.Fatal(err)
	}
	if got, _ := json.Marshal(out); strings.Contains(string(got), "horseKey") || !strings.Contains(string(got), `"matches":0`) {
		t.Fatalf("%.500s", got)
	}
}

func TestMaskOutputMasksBeforeItCuts(t *testing.T) {
	for _, size := range []int{0, 100, 300, 600 << 10} {
		for tail := 1; tail < 400; tail += 3 + size>>13 {
			got := MaskOutput(strings.Repeat("größe\n", size/7)+partFile("\n"), 0, tail, "[cut]\n")
			if strings.Contains(got, "horse") || strings.Contains(got, "Key0") || len(got) > tail+6 || strings.Contains(got, "\uFFFD") {
				t.Fatalf("%d of %d: %q", tail, size, got)
			}
		}
	}
	if got := MaskOutput(strings.Repeat("a", 1<<20)+"\nb", 3, 2, "…"); got != "aaa…\nb" && got != "aaa…b" {
		t.Errorf("%.100q", got)
	}
	if got := MaskOutput("password=x", 100, 0, "…"); got != "password=«masked:password»" {
		t.Errorf("%q", got)
	}
}

func TestMaskJSONMasksTexts(t *testing.T) {
	for in, want := range map[string]string{
		`{"b":1,"a":"<x>"}`:                           `{"b":1,"a":"<x>"}`,
		`{"text":"say \"password: \\\"x\\\"\"\nb"}`:   `{"text":"say \"password: «masked:secret_key»\\\"\"\nb"}`,
		`[{"password":"x","n":12345678901234567890}]`: `[{"n":12345678901234567890,"password":"«masked:secret_key»"}]`,
	} {
		got, _, err := MaskJSON([]byte(in))
		if err != nil || string(got) != want {
			t.Errorf("%s, want %s (%v)", got, want, err)
		}
	}
	if _, _, err := MaskJSON([]byte(`{"a":`)); err == nil {
		t.Error("no error for a document that is cut")
	}
}

func TestMaskKnowsTheFormatsOfPrivateKeys(t *testing.T) {
	body := strings.Repeat("KeyBody+AAAA\n", 20)
	for name, key := range map[string]string{
		"pgp":       "-----BEGIN PGP PRIVATE KEY BLOCK-----\n\n" + body + "=ab12\n-----END PGP PRIVATE KEY BLOCK-----",
		"pgp old":   "-----BEGIN PGP SECRET KEY BLOCK-----\nVersion: 1\n\n" + body + "-----END PGP SECRET KEY BLOCK-----",
		"openssh":   "-----BEGIN OPENSSH PRIVATE KEY-----\n" + body + "-----END OPENSSH PRIVATE KEY-----",
		"ssh2":      "---- BEGIN SSH2 ENCRYPTED PRIVATE KEY ----\nComment: \"x\"\n" + body + "---- END SSH2 ENCRYPTED PRIVATE KEY ----",
		"putty":     "Private-Lines: 20\n" + body + "Private-MAC: 0123456789abcdef",
		"other end": "-----BEGIN PRIVATE KEY-----\nPrivate-MAC: 00\n" + body + "-----END PRIVATE KEY-----",
		"no end":    "Private-Lines: 20\n" + strings.TrimSuffix(body, "\n"),
	} {
		for _, eol := range []string{"\n", "\r\n"} {
			first := "PuTTY-User-Key-File-3: ssh-ed25519\nPublic-Lines: 1\nAAAAC3Nz\n"
			last := "\nafter"
			if name == "no end" {
				last = ""
			}
			text := strings.ReplaceAll(first+key+last, "\n", eol)
			lines := strings.Count(key, "\n") + 1
			want := first + strings.TrimSuffix(strings.Repeat(PrivateKeyMarker+"\n", lines), "\n") + last
			if got, n := MaskLines(text); strings.ReplaceAll(got, "\r", "") != want || n != 1 {
				t.Errorf("%s: %q (%d)", name, got, n)
			}
			if got, _ := Mask(text); strings.Contains(got, "KeyBody") || strings.HasSuffix(got, "after") != (last != "") {
				t.Errorf("%s: %q", name, got)
			}
			var m lineMasker
			var got []string
			for _, l := range strings.Split(strings.ReplaceAll(text, "\r", ""), "\n") {
				m.read(l)
				got = append(got, m.mask())
				m.done()
			}
			if strings.Join(got, "\n") != want {
				t.Errorf("%s, line by line: %q", name, got)
			}
		}
	}
	var m lineMasker // two keys that share a line
	for _, l := range []string{"-----BEGIN PRIVATE KEY-----", "KeyBody", "-----END PRIVATE KEY----- Private-Lines: 1", "KeyBody", "Private-MAC: 00 end"} {
		m.read(l)
		if got := m.mask(); strings.Contains(got, "KeyBody") {
			t.Errorf("%q", got)
		}
		m.done()
	}
	for _, public := range []string{"-----BEGIN PGP PUBLIC KEY BLOCK-----\nabc", "---- BEGIN SSH2 PUBLIC KEY ----\nabc", "-----BEGIN CERTIFICATE-----\nabc"} {
		if got, n := MaskLines(public); got != public || n != 0 {
			t.Errorf("%q", got)
		}
	}
}

func TestALongKeyIsMaskedToItsEnd(t *testing.T) {
	body := strings.Repeat("KeyBody+"+strings.Repeat("A", 56)+"\n", 3000) // about 190 KiB
	file := "first\n-----BEGIN PGP PRIVATE KEY BLOCK-----\n\n" + body + "=ab12\n-----END PGP PRIVATE KEY BLOCK-----\nlast"
	var m lineMasker
	for _, l := range strings.Split(file, "\n") {
		m.read(l)
		if got := m.mask(); strings.Contains(got, "KeyBody") || l == "last" && got != l {
			t.Fatalf("%q", got)
		}
		m.done()
	}
	for from := 1000; from < len(file); from += 7001 {
		to := min(from+5000, len(file))
		before, after := readAround(strings.NewReader(file), int64(from), int64(to))
		got, _ := maskPart(string(before), file[from:to], string(after))
		if strings.Contains(got, "AAAA") {
			t.Fatalf("from %d: %q", from, got[:80])
		}
	}
	public := strings.ReplaceAll(file, "PRIVATE", "PUBLIC")
	before, after := readAround(strings.NewReader(public), 100000, 105000)
	if got, n := maskPart(string(before), public[100000:105000], string(after)); n != 0 || got != public[100000:105000] {
		t.Errorf("%d: %q", n, got[:80])
	}
}

func TestKeysThatShareALine(t *testing.T) {
	const whole = "-----BEGIN PRIVATE KEY-----A-----END PRIVATE KEY----- "
	for _, first := range []string{
		whole + "-----BEGIN PRIVATE KEY-----",
		whole + "Private-Lines: 1 x Private-MAC: 00 -----BEGIN PRIVATE KEY-----",
		"-----BEGIN PRIVATE KEY----- Private-Lines: 1",
	} {
		var m lineMasker
		var got []string
		for _, l := range []string{first, "KeyBody", "Private-MAC: 00", "KeyBody", "-----END PRIVATE KEY-----", "after"} {
			m.read(l)
			got = append(got, m.mask())
			m.done()
		}
		if all := strings.Join(got, "\n"); strings.Contains(all, "KeyBody") || !strings.HasSuffix(all, "\nafter") {
			t.Errorf("%s: %q", first, all)
		}
	}
}

func TestCutLinesKeepsALongKeyWhole(t *testing.T) {
	text := "first\nPrivate-Lines: 50\n" + strings.Repeat(strings.Repeat("KeyBody+", 8)+"\n", 50) + "Private-MAC: 00\nlast\n"
	for _, n := range []int{2, 20, 51} {
		if got := CutLines(text, n); got != strings.TrimPrefix(text, "first\n") {
			t.Errorf("without %d lines: %.40q", n, got)
		}
	}
	if got := CutLines(text, 53); got != "last\n" {
		t.Errorf("%.40q", got)
	}
}
