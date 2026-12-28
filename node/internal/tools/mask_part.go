package tools

import (
	"bytes"
	"encoding/json"
	"io"
	"regexp"
	"strings"
	"unicode/utf8"
)

// Masking of a part of a file or of an output: a secret is known by what stands before it (its name,
// the first line of a key), so the text around the part is looked at too.

const (
	// partBefore and partAfter are how much of a file is looked at around a part of it. Most private
	// keys are smaller; where the text before the part is all body of a key, it is up to keyBefore.
	partBefore = 32 << 10
	partAfter  = 4 << 10
	keyBefore  = 1 << 20
	// linesBefore is how many lines before a line can belong to it.
	linesBefore = 20
	lineBefore  = 4 << 10 // looked at of each, its end
	// maxKeyLines ends a private key that has no last line. Lines that look like its body do not count.
	maxKeyLines = 400
)

// readAround returns the text of a file around the part from start to end. It begins at a line, if
// there is one in reach.
func readAround(f io.ReaderAt, start, end int64) (before, after []byte) {
	for reach := int64(partBefore); start > 0; reach *= 2 {
		from := max(0, start-reach)
		before = make([]byte, start-from)
		n, _ := f.ReadAt(before, from)
		before = before[:n]
		if from > 0 && reach < keyBefore && allKeyBody(before[min(lineBefore, n):]) {
			continue // the first line of the key stands further up
		}
		if i := bytes.IndexByte(before, '\n'); from > 0 && i >= 0 {
			before = before[i+1:]
		}
		break
	}
	after = make([]byte, partAfter)
	n, _ := f.ReadAt(after, end)
	after = after[:n]
	if i := bytes.IndexByte(after, '\n'); i >= 0 {
		after = after[:i]
	}
	return before, after
}

// keyBody is a line of the body of a key.
var keyBody = regexp.MustCompile(`^\s*[A-Za-z0-9+/=]{40,}\s*$`)

// allKeyBody says that the whole lines in text are all body of a key.
func allKeyBody(text []byte) bool {
	lines := bytes.Split(text, []byte("\n"))
	if len(lines) < 3 {
		return false
	}
	for _, l := range lines[1 : len(lines)-1] { // the first and the last one can be cut
		if !keyBody.Match(l) {
			return false
		}
	}
	return true
}

// maskPart masks part, which stands between before and after in its file, and returns it with the
// number of masked values. A private key keeps its lines.
func maskPart(before, part, after string) (string, int) {
	if part == "" {
		return "", 0
	}
	raw := strings.Split(before+part+after, "\n")
	text, _ := MaskLines(before + part + after)
	masked := strings.Split(text, "\n")
	if len(masked) != len(raw) { // no rule takes or adds a line
		return Mask(part)
	}
	start, end := len(before), len(before)+len(part)
	var out []string
	n, inKey, at := 0, false, 0 // at is where the line starts
	for i, l := range raw {
		from, to := max(start-at, 0), min(end-at, len(l))
		at += len(l) + 1
		if from > len(l) {
			continue
		}
		shown := cutMasked(l, masked[i], from, to)
		out = append(out, shown)
		key := strings.Contains(shown, PrivateKeyMarker)
		if c := strings.Count(shown, "«masked:") - strings.Count(l[from:to], "«masked:"); c > 0 && (!key || !inKey) {
			n += c
		}
		inKey = key
		if at > end {
			break
		}
	}
	return strings.Join(out, "\n"), n
}

// cutMasked returns the part from..to of the line raw, which is shown as masked. What both have at
// the start and at the end is cut, a masked value between them is shown as a whole.
func cutMasked(raw, masked string, from, to int) string {
	if raw == masked || from == to {
		return raw[from:to]
	}
	if from == 0 && to == len(raw) {
		return masked
	}
	head := 0
	for head < min(len(raw), len(masked)) && raw[head] == masked[head] {
		head++
	}
	for head > 0 && head < len(raw) && !utf8.RuneStart(raw[head]) {
		head--
	}
	tail := 0
	for tail < min(len(raw), len(masked))-head && raw[len(raw)-1-tail] == masked[len(masked)-1-tail] {
		tail++
	}
	for tail > 0 && !utf8.RuneStart(raw[len(raw)-tail]) {
		tail--
	}
	var b strings.Builder
	if from < head {
		b.WriteString(raw[from:min(to, head)])
	}
	if to > head && from < len(raw)-tail {
		b.WriteString(masked[head : len(masked)-tail])
	}
	if to > len(raw)-tail {
		b.WriteString(raw[max(from, len(raw)-tail):to])
	}
	return b.String()
}

// keyStops are the last lines of keyKinds for a file that is read line by line.
var keyStops = func() (stops [len(keyKinds)]*regexp.Regexp) {
	for i, k := range keyKinds {
		stops[i] = regexp.MustCompile(k.stop)
	}
	return stops
}()

// openKey returns the last line of the private key that starts in line and does not end in it.
func openKey(line string) *regexp.Regexp {
	keys := PrivateKey.FindAllStringIndex(line, -1)
	if keys == nil {
		return nil
	}
	last := line[keys[len(keys)-1][0]:]
	for i, k := range keyKinds {
		if strings.HasPrefix(last, k.first) {
			if keyStops[i].MatchString(last) {
				return nil
			}
			return keyStops[i]
		}
	}
	return nil
}

// valueOpen says that the value of a secret in line can stand in the next one.
func valueOpen(line string) bool {
	line = strings.TrimRight(line, " \t")
	return line != "" && (strings.IndexByte("=:(|+&?,\\", line[len(line)-1]) >= 0 ||
		strings.HasPrefix(line[strings.LastIndexAny(line, " \t")+1:], "--")) && secretKey(line)
}

// lineMasker masks the lines of a file one by one, each as it stands in the file.
type lineMasker struct {
	before  []string       // the lines a value can go on from
	open    int            // how many more lines are kept in before
	key     int            // how many more lines a private key can have
	stop    *regexp.Regexp // the last line of that key
	keyLine bool           // the line that was read last belongs to a private key
	keyNew  bool           // a key starts in it
	keyEnds bool           // … as its last one
	endAt   int            // where the key ends in that line
}

// read takes the next line. mask then masks it.
func (m *lineMasker) read(line string) {
	if m.keyEnds && !m.keyNew {
		m.key = 0
	}
	m.keyLine, m.keyEnds, m.keyNew = m.key > 0, false, false
	if m.key > 0 && !keyBody.MatchString(line) {
		m.key--
	}
	if strings.Contains(line, "---- ") || strings.Contains(line, "-----") || strings.Contains(line, "Private-") {
		rest := line
		if m.keyLine {
			at := m.stop.FindStringIndex(line)
			if at == nil {
				return
			}
			m.keyEnds, m.endAt, rest = true, at[1], line[at[1]:]
			m.before, m.open = nil, 0
		}
		if stop := openKey(rest); stop != nil { // the line is masked from there on by itself
			m.key, m.stop, m.keyNew = maxKeyLines, stop, true
		}
	}
}

// done is called when line has been masked, before the next one is read.
func (m *lineMasker) done(line string) {
	line = line[max(0, len(line)-lineBefore):]
	if valueOpen(line) {
		m.open = linesBefore
	} else if strings.TrimSpace(line) != "" {
		m.open--
	}
	if m.open <= 0 {
		m.before, m.open = nil, 0
		return
	}
	if len(m.before) == linesBefore {
		m.before = m.before[1:]
	}
	m.before = append(m.before, line)
}

// mask masks line, the one that was read last.
func (m *lineMasker) mask(line string) string {
	if m.keyLine && !m.keyEnds {
		return PrivateKeyMarker
	}
	if m.keyEnds { // text can follow the key
		return PrivateKeyMarker + m.mask1(line[m.endAt:])
	}
	return m.mask1(line)
}

func (m *lineMasker) mask1(line string) string {
	if len(m.before) == 0 {
		text, _ := Mask(line)
		return text
	}
	text, _ := MaskLines(strings.Join(m.before, "\n") + "\n" + line)
	return text[strings.LastIndexByte(text, '\n')+1:]
}

// MaskOutput masks the output of a program and keeps at most its first head and its last tail bytes,
// with note between them. It is masked before it is cut. Of a very long output only the ends are
// looked at, with much more than is kept of them.
func MaskOutput(out string, head, tail int, note string) string {
	const look = 256 << 10
	if len(out) <= 2*look+head+tail {
		text, _ := Mask(out)
		if len(text) <= head+tail {
			return text
		}
		return cutEnds(text, text, head, tail, note)
	}
	var first, last string
	if head > 0 { // whole lines, if there are any
		first = out[:head+look]
		if i := strings.LastIndexByte(first, '\n'); i >= head {
			first = first[:i+1]
		}
		first, _ = Mask(first)
	}
	if tail > 0 {
		last = out[len(out)-tail-look:]
		if i := strings.IndexByte(last, '\n'); i >= 0 && i < look {
			last = last[i+1:]
		}
		last, _ = Mask(last)
	}
	return cutEnds(first, last, head, tail, note)
}

// cutEnds is the start of first and the end of last, cut between two characters.
func cutEnds(first, last string, head, tail int, note string) string {
	head, from := min(head, len(first)), max(0, len(last)-tail)
	for head > 0 && head < len(first) && !utf8.RuneStart(first[head]) {
		head--
	}
	for from < len(last) && !utf8.RuneStart(last[from]) {
		from++
	}
	return first[:head] + note + last[from:]
}

// MaskJSON masks the texts in a JSON document, and the values whose names are those of secrets. It
// returns raw as it is when nothing was masked.
func MaskJSON(raw []byte) (json.RawMessage, int, error) {
	d := json.NewDecoder(bytes.NewReader(raw))
	d.UseNumber()
	var v any
	if err := d.Decode(&v); err != nil {
		return nil, 0, err
	}
	n := 0
	v = maskValue(v, false, &n)
	if n == 0 {
		return raw, 0, nil
	}
	var b bytes.Buffer
	e := json.NewEncoder(&b)
	e.SetEscapeHTML(false)
	if err := e.Encode(v); err != nil {
		return nil, 0, err
	}
	return bytes.TrimSpace(b.Bytes()), n, nil
}

func maskValue(v any, secret bool, n *int) any {
	switch t := v.(type) {
	case string:
		if secret && !harmlessValue(t) {
			*n++
			return marker("secret_key")
		}
		text, c := Mask(t)
		*n += c
		return text
	case json.Number:
		if secret {
			*n++
			return marker("secret_key")
		}
	case []any:
		for i := range t {
			t[i] = maskValue(t[i], secret, n)
		}
	case map[string]any:
		for k := range t {
			t[k] = maskValue(t[k], secretKey(k), n)
		}
	}
	return v
}
