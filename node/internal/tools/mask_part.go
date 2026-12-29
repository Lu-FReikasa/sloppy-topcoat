package tools

import (
	"bytes"
	"encoding/json"
	"io"
	"regexp"
	"strings"
	"unicode"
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
	lineBefore = 4 << 10 // looked at of each of the MaskReach lines before a line, its end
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
		shown := ""
		if from <= len(l) && (at < end || i == 0) { // else part ends with the line break before
			shown = cutMasked(l, masked[i], from, to)
		}
		if from <= len(l) {
			out = append(out, shown)
			key := strings.Contains(shown, PrivateKeyMarker)
			if c := strings.Count(shown, "«masked:") - strings.Count(l[from:to], "«masked:"); c > 0 && (!key || !inKey) {
				n += c
			}
			inKey = key
		}
		if at += len(l) + 1; at > end {
			break
		}
	}
	return strings.Join(out, "\n"), n
}

var markers = regexp.MustCompile(`«masked:\w+»`)

// cutMasked returns what is shown for the part from..to of the line raw, which is shown as masked. A
// masked value that reaches into the part is shown as a whole. All of it is taken from masked.
func cutMasked(raw, masked string, from, to int) string {
	switch {
	case from == 0 && to == len(raw):
		return masked
	case raw == masked:
		return raw[from:to]
	}
	var b strings.Builder
	at, done := 0, 0 // how far raw and masked were read
	for _, m := range append(markers.FindAllStringIndex(masked, -1), []int{len(masked), len(masked)}) {
		text := masked[done:m[0]] // it stands in raw too, behind the value before it
		start := at
		switch {
		case m[0] == len(masked):
			start = len(raw) - len(text)
		case done > 0:
			if i := strings.Index(raw[at:], text); i >= 0 {
				start += i
			}
		}
		if start < at || !strings.HasPrefix(raw[start:], text) {
			return marker("secret_key") // no rule changes a line in another way
		}
		if done > 0 && at < to && start > from {
			b.WriteString(masked[strings.LastIndex(masked[:done], "«"):done])
		}
		if lo, hi := max(from, start), min(to, start+len(text)); lo < hi {
			b.WriteString(text[lo-start : hi-start])
		}
		at, done = start+len(text), m[1]
	}
	return b.String()
}

// schemeEnd is a line that ends between a scheme and its credential.
var schemeEnd = regexp.MustCompile(`(?i)\b(?:bearer|basic)\s*$`)

// keyStops are the last lines of keyKinds for a file that is read line by line.
var keyStops = func() (stops [len(keyKinds)]*regexp.Regexp) {
	for i, k := range keyKinds {
		stops[i] = regexp.MustCompile(k.stop)
	}
	return stops
}()

// openKey finds the private key that starts in line and does not end in it: where it starts and its
// last line, nil when there is none.
func openKey(line string) (int, *regexp.Regexp) {
	keys := PrivateKey.FindAllStringIndex(line, -1)
	if keys == nil {
		return 0, nil
	}
	at := keys[len(keys)-1][0]
	for i, k := range keyKinds {
		if strings.HasPrefix(line[at:], k.first) && !keyStops[i].MatchString(line[at:]) {
			return at, keyStops[i]
		}
	}
	return 0, nil
}

// canGoOn says that the value of a secret in line may go on in the lines after it. It says so too
// often rather than too seldom: the rules decide. Every line that it names costs a search time.
func canGoOn(line string) bool {
	line = asciiOf(line)
	return schemeEnd.MatchString(line) || (endsOpen(line) || openBracket(line)) && secretKey(line)
}

// asciiOf is line with a space for every other letter: the name of a secret has none.
func asciiOf(line string) string {
	return strings.Map(func(r rune) rune {
		if r > unicode.MaxASCII {
			return ' '
		}
		return r
	}, line)
}

// canLead says that line can go on a value that could have ended before it: it starts with an
// operator, or it stands between the two and is empty or a comment.
func canLead(line string) bool {
	return carry{}.skips(line) || leading.MatchString(line) || answers.MatchString(line)
}

// endsOpen says that line, or its part before a comment, ends with an operator or a name.
func endsOpen(line string) bool {
	for i := len(line); i > 0; i-- {
		if i < len(line) && (line[i] != '#' && line[i] != '/' || line[i-1] != ' ' && line[i-1] != '\t') {
			continue
		}
		text := strings.TrimRight(line[:i], " \t\r")
		if text == "" {
			return false
		}
		word := text[strings.LastIndexAny(text, " \t([{,;&\"'")+1:]
		if strings.IndexByte("=:|+&?>\\", text[len(text)-1]) >= 0 || strings.Contains(word, "--") || secretKey(word) {
			return true
		}
	}
	return false
}

// openBracket says that a bracket is open at the end of line. One in a string counts as open.
func openBracket(line string) bool {
	depth, quote := 0, byte(0)
	for i := 0; i < len(line); i++ {
		switch c := line[i]; c {
		case '\\':
			if i+1 < len(line) && strings.IndexByte("\"'`\\", line[i+1]) >= 0 {
				i++
			}
		case '(', '[', '{':
			depth++
		case ')', ']', '}':
			if quote == 0 && depth > 0 {
				depth--
			}
		case '"', '\'', '`':
			switch quote {
			case 0:
				quote = c
			case c:
				quote = 0
			}
		}
	}
	return depth > 0
}

// lineMasker masks the lines of a file one by one, each as it stands in the file.
type lineMasker struct {
	before [MaskReach]lineSeen // the lines before the one that was read last, at n % MaskReach
	n      int                 // how many lines are done
	key    int                 // how many more lines a private key can have
	keyNew bool                // it starts in the line that was read last
	stop   *regexp.Regexp      // its last line
	line   string              // the line that was read last, with a marker for a key over several lines
}

type lineSeen struct {
	text            string
	checked, goesOn bool // canGoOn, asked only when a line after it is masked
	named           bool // it holds the name of a secret
	leads           bool // it can go on the value of the line before, whatever that ends with
}

// read takes the next line. mask then masks it.
func (m *lineMasker) read(line string) {
	m.line, m.keyNew = line, false
	inKey := m.key > 0
	if inKey {
		m.line = PrivateKeyMarker
		if !keyBody.MatchString(line) {
			m.key--
		}
	}
	if !strings.Contains(line, "----") && !strings.Contains(line, "Private-") {
		return
	}
	if inKey {
		end := m.stop.FindStringIndex(line)
		if end == nil {
			return
		}
		m.key = 0
		m.line += line[end[1]:] // text can follow the key
	}
	if at, stop := openKey(m.line); stop != nil {
		m.key, m.keyNew, m.stop = maxKeyLines, true, stop
		m.line = m.line[:at] + PrivateKeyMarker
	}
}

// done is called when the line has been masked, before the next one is read.
func (m *lineMasker) done() {
	line := m.line
	if len(line) > lineBefore {
		line = strings.Clone(line[len(line)-lineBefore:])
	}
	m.before[m.n%MaskReach] = lineSeen{text: line, leads: canLead(m.line)}
	m.n++
}

// linesOf returns the lines that a value in the next line can go on from, each with its line end.
func (m *lineMasker) linesOf() string {
	var b strings.Builder
	leads := canLead(m.line)
	for i := max(0, m.n-MaskReach); i < m.n; i++ {
		l := &m.before[i%MaskReach]
		if b.Len() == 0 {
			if !l.checked {
				l.checked, l.goesOn, l.named = true, canGoOn(l.text), secretKey(asciiOf(l.text))
			}
			after := leads
			if i+1 < m.n {
				after = m.before[(i+1)%MaskReach].leads
			}
			if !l.goesOn && (!l.named || !after) {
				continue
			}
		}
		b.WriteString(l.text)
		b.WriteByte('\n')
	}
	return b.String()
}

// mask masks the line that was read last.
func (m *lineMasker) mask() string {
	if m.line == PrivateKeyMarker {
		return m.line
	}
	before := m.linesOf()
	if before == "" {
		text, _ := Mask(m.line)
		return text
	}
	text, _ := MaskLines(before + m.line)
	return text[strings.LastIndexByte(text, '\n')+1:]
}

// CutLines returns text without its first n lines. A private key that goes on behind them stays whole.
func CutLines(text string, n int) string {
	var m lineMasker
	from, at := 0, 0
	for range n {
		i := strings.IndexByte(text[at:], '\n')
		if i < 0 {
			break
		}
		m.read(text[at : at+i])
		if m.keyNew {
			from = at
		}
		if at += i + 1; m.key == 0 {
			from = at
		}
	}
	return text[from:]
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
	part := func(start, end int) string {
		before, after := readAround(strings.NewReader(out), int64(start), int64(end))
		text, _ := maskPart(string(before), out[start:end], string(after))
		return text
	}
	var first, last string
	if head > 0 {
		first = part(0, head+look)
	}
	if tail > 0 {
		last = part(len(out)-tail-look, len(out))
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

var (
	// nameOnly is a text of a page that ends with the name of what follows: "Password:".
	nameOnly = regexp.MustCompile(`^.{0,60}[:=]\s*$`)
	// fieldName is the name of an input field.
	fieldName = regexp.MustCompile(`^.{1,60}$`)
)

// shownText is what an element of a page shows.
func shownText(v any) string {
	switch t := v.(type) {
	case string:
		return t
	case map[string]any:
		name, _ := t["name"].(string)
		return name
	}
	return ""
}

// inputRoles are the elements of a page that a person fills in. Their name is their label.
var inputRoles = map[string]bool{"textbox": true, "searchbox": true, "combobox": true, "spinbutton": true, "slider": true, "checkbox": true, "radio": true, "switch": true}

// element returns the role and the name of an element of a page, which can be a line: "role|name".
func element(v any) (role, name string) {
	switch t := v.(type) {
	case string:
		if role, name, ok := strings.Cut(t, "|"); ok {
			return role, name
		}
	case map[string]any:
		role, _ = t["role"].(string)
	}
	return role, shownText(v)
}

// valueBehind says that the element v shows the value whose name the element before it shows. Two
// elements can show the same name: a heading and its text, a label and its field.
func valueBehind(before, v any) bool {
	role, name := element(before)
	if inputRoles[role] || role == "button" || !nameOnly.MatchString(name) || !secretKey(name) {
		return false
	}
	role, name = element(v)
	switch {
	case inputRoles[role], nameOnly.MatchString(name) && secretKey(name):
		return false
	case role == "button", role == "link": // what it does, or the value to copy
		return looksSecret(name)
	}
	return true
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
			named := i > 0 && valueBehind(t[i-1], t[i])
			if element, ok := t[i].(map[string]any); named && ok { // a page: the value stands in the next element
				if named = false; shownText(element) != "" {
					element["name"] = maskValue(element["name"], true, n)
				}
			}
			t[i] = maskValue(t[i], secret || named, n)
		}
	case map[string]any:
		field := fieldName.MatchString(shownText(t)) && secretKey(shownText(t))
		for k := range t {
			t[k] = maskValue(t[k], secretKey(k) || field && k == "value", n)
			if state, ok := t[k].(map[string]any); ok && field && k == "state" && state["value"] != nil {
				state["value"] = maskValue(state["value"], true, n)
			}
		}
	}
	return v
}
