package workshop

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"unicode/utf8"

	"topcoat/node/internal/tools"
)

// What the workshop shows of a file goes through the masking of package tools. repo.read,
// repo.search and repo.diff show parts of a file; the functions here mask the file those parts
// come from, so a line keeps its number. repo.read and repo.search show a line the same way;
// repo.diff also hides unquoted values in program sources (tools.MaskSource).

const (
	maxSearchFileBytes = 32 << 20 // a hit in a larger file is listed without its text
	searchLineBytes    = 300      // shown of one hit
	searchMaskBytes    = 4 << 10  // looked at of one line, far more than is shown
	textNotShown       = "[text not shown]"
)

// countMasked says how many secrets were replaced between the two versions of the same lines. The
// lines of one private key count once.
func countMasked(before, after []string) int {
	const mark = "«masked:"
	n, inKey := 0, false
	for i, l := range after {
		if l == before[i] {
			inKey = false
			continue
		}
		if !inKey || !strings.HasPrefix(l, tools.PrivateKeyMarker) {
			n += max(1, strings.Count(l, mark)-strings.Count(before[i], mark))
		}
		inKey = strings.HasSuffix(strings.TrimSuffix(l, "\r"), tools.PrivateKeyMarker)
	}
	return n
}

// --- search ---------------------------------------------------------------------------------

type searchHit struct {
	file string
	line int
}

// parseHits reads the output of `git grep -n -z`: file NUL line NUL text. It leaves out files that
// may hold credentials and stops at maxSearchLines; the second value says that there are more.
func parseHits(out string) ([]searchHit, bool) {
	var hits []searchHit
	for l := range strings.Lines(out) {
		if !strings.HasSuffix(l, "\n") {
			break // git's output was cut here
		}
		file, rest, ok := strings.Cut(l, "\x00")
		end := strings.IndexAny(rest, "\x00:") // older versions of git write a colon here
		if !ok || end < 0 || secretName(file) {
			continue
		}
		line, err := strconv.Atoi(rest[:end])
		if err != nil || line < 1 {
			continue
		}
		if len(hits) == maxSearchLines {
			return hits, true
		}
		hits = append(hits, searchHit{file: file, line: line})
	}
	return hits, false
}

// showHits writes the hits as file:line:text and returns the number of masked values.
func showHits(dir string, hits []searchHit) (string, int) {
	var file string // git lists the hits file by file, so one file at a time is in memory
	var lines []string
	shown := make([]string, len(hits))
	masked := 0
	for i, h := range hits {
		if h.file != file {
			file, lines = h.file, searchedFile(dir, h.file)
		}
		text := textNotShown
		if h.line <= len(lines) {
			var n int
			text, n = maskedLine(h.file, lines, h.line)
			masked += n
		}
		shown[i] = h.file + ":" + strconv.Itoa(h.line) + ":" + text
	}
	return strings.Join(shown, "\n"), masked
}

// searchedFile returns the lines of a file with hits, private keys masked; nil when it cannot be
// read (any more) or is too large.
func searchedFile(dir, file string) []string {
	_, abs, err := confine(dir, file, false)
	if err != nil {
		return nil
	}
	st, err := os.Stat(abs)
	if err != nil || !st.Mode().IsRegular() || st.Size() > maxSearchFileBytes {
		return nil
	}
	data, err := os.ReadFile(filepath.Clean(abs))
	if err != nil {
		return nil
	}
	text, _ := tools.MaskKeyBlocks(string(data))
	return strings.Split(text, "\n")
}

// maskedLine masks line number line (1-based) and cuts it. The two lines above it are looked at
// too: a value can stand on the line after its key.
func maskedLine(path string, lines []string, line int) (string, int) {
	var part []string
	for _, l := range lines[max(0, line-3) : line-1] {
		part = append(part, l[max(0, len(l)-searchMaskBytes):])
	}
	own := lines[line-1]
	long := len(own) > searchMaskBytes
	own = own[:min(len(own), searchMaskBytes)]
	text, _ := tools.MaskSource(path, strings.Join(append(part, own), "\n"))
	text = text[strings.LastIndexByte(text, '\n')+1:]
	n := 0
	if text != own || strings.Contains(own, tools.PrivateKeyMarker) {
		n = 1
	}
	if long && len(text) <= searchLineBytes {
		// the last word is cut, so the masking did not see it whole
		text = text[:strings.LastIndexAny(text, " \t")+1] + "…"
	} else if len(text) > searchLineBytes {
		cut := searchLineBytes
		for cut > 0 && !utf8.RuneStart(text[cut]) {
			cut--
		}
		text = text[:cut] + "…"
	}
	return text, n
}

// --- diff -----------------------------------------------------------------------------------

const keyPattern = "-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"

var (
	diffIndexRe = regexp.MustCompile(`^index ([0-9a-f]+)\.\.([0-9a-f]+)`)
	diffHunkRe  = regexp.MustCompile(`^(@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@)`)
)

// maskDiff masks the staged change that git printed as out.
func (w *Workshop) maskDiff(ctx context.Context, dir, out string) (string, int, error) {
	files, err := w.changedKeyFiles(ctx, dir)
	if err != nil {
		return "", 0, err
	}
	text, keys := maskHunks(out, files)
	text, n := maskDiffLines(text)
	return text, keys + n, nil
}

// maskDiffLines masks the lines of a diff without the sign in front of them, as they stand in the
// file: some rules look at the start of a line.
func maskDiffLines(diff string) (string, int) {
	lines := strings.Split(diff, "\n")
	signs := make([]string, len(lines))
	for i, l := range lines {
		if l != "" && strings.ContainsRune("+- ", rune(l[0])) {
			signs[i], lines[i] = l[:1], l[1:]
		}
	}
	text, n := tools.MaskLines(strings.Join(lines, "\n"))
	lines = strings.Split(text, "\n")
	for i := range lines {
		lines[i] = signs[i] + lines[i]
	}
	return strings.Join(lines, "\n"), n
}

// keyFiles holds the lines of files that contain a private key, masked, by the file's object ID.
type keyFiles map[string][]string

// byAbbrev finds a file by the shortened ID of a diff's index line.
func (k keyFiles) byAbbrev(id string) []string {
	for full, lines := range k {
		if strings.HasPrefix(full, id) {
			return lines
		}
	}
	return nil
}

// changedKeyFiles returns the changed files that contain a private key, before and after the
// staged change.
func (w *Workshop) changedKeyFiles(ctx context.Context, dir string) (keyFiles, error) {
	found := map[string]bool{}
	for _, at := range []struct{ arg, prefix string }{{"--cached", ""}, {"HEAD", "HEAD:"}} {
		out, err := w.git(ctx, dir, nil, "", "grep", "-l", "-z", "-E", "-e", keyPattern, at.arg)
		var ge *gitError
		if err != nil && (!errors.As(err, &ge) || ge.exit != 1) { // 1: no such file
			return nil, err
		}
		for _, p := range strings.Split(out, "\x00") {
			found[strings.TrimPrefix(p, at.prefix)] = true
		}
	}
	delete(found, "")
	files := keyFiles{}
	if len(found) == 0 {
		return files, nil
	}
	out, err := w.git(ctx, dir, nil, "", "diff", "--cached", "--raw", "-z", "--no-abbrev", "--no-renames", "--no-ext-diff", "HEAD")
	if err != nil {
		return nil, err
	}
	// :<mode> <mode> <id> <id> <status> NUL <path> NUL
	parts := strings.Split(out, "\x00")
	for i := 0; i+1 < len(parts); i += 2 {
		f := strings.Fields(parts[i])
		if len(f) != 5 || !found[parts[i+1]] {
			continue
		}
		for _, id := range f[2:4] {
			if _, done := files[id]; done || strings.Trim(id, "0") == "" {
				continue
			}
			text, err := w.git(ctx, dir, nil, "", "cat-file", "blob", id)
			if err != nil {
				return nil, err
			}
			text, _ = tools.MaskKeyBlocks(text)
			files[id] = strings.Split(text, "\n")
		}
	}
	return files, nil
}

// maskHunks gives every line of a diff the text it has in files, and returns the number of places
// that changed by it. Lines of other files stay as they are.
func maskHunks(diff string, files keyFiles) (string, int) {
	if len(files) == 0 {
		return diff, 0
	}
	lines := strings.Split(diff, "\n")
	var before, after []string           // the file of this part of the diff, nil when not in files
	var oldLine, newLine, oldN, newN int // the next line of each side and how many the hunk still has
	count, last := 0, -2
	put := func(i int, side []string, line int) bool {
		if side == nil {
			return false
		}
		text := tools.PrivateKeyMarker // beyond what git printed of a very large file
		if line <= len(side) {
			text = side[line-1]
		}
		if lines[i][1:] == text {
			return false
		}
		lines[i] = lines[i][:1] + text
		if last != i-1 {
			count++
		}
		last = i
		return true
	}
	for i, l := range lines {
		if oldN > 0 || newN > 0 {
			switch {
			case strings.HasPrefix(l, "-"):
				put(i, before, oldLine)
				oldLine, oldN = oldLine+1, oldN-1
			case strings.HasPrefix(l, "+"):
				put(i, after, newLine)
				newLine, newN = newLine+1, newN-1
			case strings.HasPrefix(l, " "):
				if !put(i, before, oldLine) { // masked on one side is masked
					put(i, after, newLine)
				}
				oldLine, oldN = oldLine+1, oldN-1
				newLine, newN = newLine+1, newN-1
			}
			continue
		}
		if strings.HasPrefix(l, "diff --git ") {
			before, after = nil, nil
		} else if m := diffIndexRe.FindStringSubmatch(l); m != nil {
			before, after = files.byAbbrev(m[1]), files.byAbbrev(m[2])
		} else if m := diffHunkRe.FindStringSubmatch(l); m != nil {
			oldLine, oldN = hunkRange(m[2], m[3])
			newLine, newN = hunkRange(m[4], m[5])
			if before != nil || after != nil {
				lines[i] = m[1] // without the line git repeats as a heading
			}
		}
	}
	return strings.Join(lines, "\n"), count
}

// hunkRange reads "start,count" of a hunk; the count is left out when it is 1.
func hunkRange(start, count string) (int, int) {
	s, _ := strconv.Atoi(start)
	if count == "" {
		return s, 1
	}
	n, _ := strconv.Atoi(count)
	return s, n
}
