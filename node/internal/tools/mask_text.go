package tools

import (
	"regexp"
	"sort"
	"strings"
)

// The value of a secret key in a text that is no program source (a log, a page, a snippet in a
// document). It can be an expression all the same, so the literals in it are hidden too. Where a
// text has no commas between its parts, a value ends at the next word that no operator connects:
// in `password=x user="jane"` it does not reach "jane".

// MaskReach is how many lines a value can go on for. A part of a file is masked as in the whole file
// when this many lines before it are looked at too.
const MaskReach = 20

// carry is the value of a secret key that goes on in the next line.
type carry struct {
	depth   int  // brackets that are open
	lines   int  // how many more lines are looked at, 0 when no value goes on
	literal bool // only a string literal at the start of the next line belongs to it
	first   bool // no line of it was read yet
	group   bool // there is only a bracket so far: with a comma it holds a list of words
	leads   bool // the value can end here: the next line belongs to it when it starts with an operator
	asked   bool // the line before started with a question mark, so a colon can follow
	loose   bool // the first line in the bracket is no literal
	list    bool // it is a list or an object: only what looks like a value is hidden
}

var (
	// codeOperator is an operator that text and configuration do not use between a name and a value.
	codeOperator = regexp.MustCompile(`^(?:\]|[+?|&]{1,2}=|!==?|===?|=>|:=)`)
	// connecting are the words that connect two parts of an expression.
	connecting = map[string]bool{"or": true, "and": true, "if": true, "else": true, "is": true, "not": true, "in": true, "as": true, "await": true, "new": true, "return": true}
	// block is a line whose colon starts a block or ends a condition, not a value.
	block         = regexp.MustCompile(`^\s*(?:async\s+)?(?:class|def|if|elif|else|for|while|with|except|case|match|return|impl)\b|->`)
	literalStart  = regexp.MustCompile("^\\s*(?i:[bruf]{0,2})\\\\*[\"'`]")
	literalPrefix = regexp.MustCompile(`^(?i:[bruf]{1,2})$`)
	// argumentStart is a string literal at the start of a line, also as a named argument.
	argumentStart = regexp.MustCompile("^\\s*(?:\\w+\\s*=\\s*)?(?i:[bruf]{0,2})\\\\*[\"'`]")
	nextIsKey     = regexp.MustCompile(`^\s*:(?:[^:]|$)`)
	nextIsMore    = regexp.MustCompile(`^\s*,`)
	nextPair      = regexp.MustCompile(`^&[\w.\-]+=`)
	textWord      = regexp.MustCompile(`^(?:«masked:\w+»|[\w.$@%~^\-]|[^\x00-\x7f])+`)

	tupleName = `[*&]?[A-Za-z_][\w.]*(?:\[[^\]\s]*\])?`
	// tupleStart is a list of names that are assigned together: user, password = …
	tupleStart = regexp.MustCompile(`^\s*(?:(?:export|const|let|var|if|for)\s+)*[(\[{]?\s*((?:mut\s+)?` + tupleName + `(?:\s*,\s*(?:mut\s+)?` + tupleName + `)+)\s*,?\s*(?:[)\]}]|\s[\w.*\[\]]+)?\s*:?=`)
	namedPart  = regexp.MustCompile(`^\s*[A-Za-z_]\w*\s*[=:](?:[^=]|$)`)
)

// goesOn says how an expression that reaches the end of its line goes on in the next one.
func goesOn(text string, depth int, group bool) carry {
	text = strings.TrimSpace(text)
	joined := strings.HasSuffix(text, `\`)
	text = strings.TrimSpace(strings.TrimSuffix(text, `\`))
	switch {
	case group && depth > 0: // the names and words of a list are no secret
		return carry{depth: depth, lines: MaskReach, list: true}
	case depth > 0:
		return carry{depth: depth, lines: MaskReach, first: true, group: text == "("}
	case text == "" || strings.ContainsAny(text[len(text)-1:], "|+&?="),
		joined && (strings.ContainsAny(text[len(text)-1:], "\"'`") || connecting[text[strings.LastIndexAny(text, " \t)")+1:]]):
		return carry{lines: MaskReach}
	}
	return carry{lines: MaskReach, leads: true}
}

// starts says whether the next line of the value c can belong to it, and what is known then.
func (c carry) starts(line string) (carry, bool) {
	switch {
	case c.leads:
		ok := leading.MatchString(line) || c.asked && answers.MatchString(line)
		c.asked = asks.MatchString(line)
		return c, ok
	case c.list:
		return c, true
	case c.first && !argumentStart.MatchString(line):
		c.loose = true
		if c.group && strings.Contains(line, ",") {
			return c, false
		}
	}
	return c, !c.loose || !newBlock.MatchString(line)
}

// then is next, the rest of a value behind one of its lines, with what is known from the lines before.
func (c carry) then(next carry) carry {
	if next = next.reaches(c.lines - 1); next.lines == 0 {
		return next
	}
	next.asked = next.leads && c.asked
	if next.depth > 0 {
		next.loose, next.list = c.loose, c.list
	}
	return next
}

// after is c for a value that stands behind the operator op in line.
func (c carry) after(line, op string) carry {
	if c.lines == 0 || c.depth > 0 && !c.list {
		return c
	}
	if strings.HasSuffix(op, ":") {
		if block.MatchString(line) {
			return carry{}
		}
		c.literal = !c.leads && !c.list
	}
	return c
}

// skips says that a line stands between the two parts of a value: it is empty or a comment.
func (c carry) skips(line string) bool {
	line = strings.TrimSpace(line)
	return line == "" || strings.HasPrefix(line, "#") || strings.HasPrefix(line, "//")
}

// reaches is c one line further on.
func (c carry) reaches(lines int) carry {
	if c.lines = min(c.lines, lines); c.lines <= 0 {
		return carry{}
	}
	c.first = false
	return c
}

// skipped is c behind a line that is empty or a comment.
func (c carry) skipped() carry {
	first := c.first
	c = c.reaches(c.lines - 1)
	c.first = first && c.lines > 0
	return c
}

// text returns the literals of a line of text that belong to the value c.
func (c carry) text(line string) ([]span, carry) {
	if c.lines == 0 || c.skips(line) {
		return nil, c.skipped()
	}
	at := literalStart.FindStringIndex(line)
	c, ok := c.starts(line)
	if !ok {
		return nil, carry{}
	}
	if c.depth == 0 && at == nil && !c.leads { // an empty value in a configuration
		return nil, carry{}
	}
	from := len(line) - len(strings.TrimLeft(line, " \t"))
	if c.depth == 0 && at != nil {
		if _, end, ok := textLiteral(line, at[1]-1); ok && nextIsKey.MatchString(line[end:]) {
			return nil, carry{}
		}
	}
	if _, end, ok := textLiteral(line, max(0, literalQuote(line))); c.group && ok && nextIsMore.MatchString(line[end:]) {
		return nil, carry{}
	}
	spans, _, next := textValue(line, from, c.depth, nil)
	if c.list {
		kept := spans[:0]
		for _, s := range spans {
			if looksSecret(line[s.from:s.to]) {
				kept = append(kept, s)
			}
		}
		spans = kept
	}
	return spans, c.then(next)
}

// code returns where the value c ends in a line of a program source.
func (c carry) code(line string, end int, lits []literal) (int, carry) {
	if c.lines == 0 || c.skips(line) {
		return 0, c.skipped()
	}
	if c.literal && (!literalStart.MatchString(line) || len(lits) > 0 && nextIsKey.MatchString(line[lits[0].end:])) {
		return 0, carry{}
	}
	c, ok := c.starts(line)
	if !ok {
		return 0, carry{}
	}
	if c.group && len(lits) > 0 && nextIsMore.MatchString(line[lits[0].end:]) {
		return 0, carry{}
	}
	to, next := expressionEnd(line, 0, end, lits, c.depth)
	return to, c.then(next)
}

// literalQuote returns the place of the quote a line starts with, -1 if it starts with none.
func literalQuote(line string) int {
	at := literalStart.FindStringIndex(line)
	if at == nil {
		return -1
	}
	return at[1] - 1
}

// quotes follows the quotes of a line of text that are open. Its zero value stands at the start.
type quotes struct {
	at   int
	open map[string]bool
}

// read goes on to the place to.
func (q *quotes) read(line string, to int) {
	for i := q.at; i < to; i++ {
		c := line[i]
		if c != '"' && c != '`' && (c != '\'' || apostrophe.MatchString(line[max(0, i-1):i])) {
			continue
		}
		from := i
		for from > 0 && line[from-1] == '\\' {
			from--
		}
		if q.open == nil {
			q.open = map[string]bool{}
		}
		q.open[line[from:i+1]] = !q.open[line[from:i+1]]
	}
	q.at = max(q.at, to)
}

// around says that the value stands inside of this quote, which ends it.
func (q *quotes) around(quote string) bool { return q.open[quote] }

// textLiteral reads the string literal whose quote stands at i, or whose quote follows the
// backslashes that end at i. It returns where its text starts and where the literal ends; false when
// it has no end on this line.
func textLiteral(line string, i int) (int, int, bool) {
	from := i
	for from > 0 && line[from-1] == '\\' {
		from--
	}
	quote := line[from : i+1]
	for at := i + 1; at < len(line); {
		next := strings.Index(line[at:], quote)
		if next < 0 {
			break
		}
		end := at + next
		slashes := end
		for slashes > i+1 && line[slashes-1] == '\\' {
			slashes--
		}
		if escaped := end - slashes; from == i && escaped%2 == 0 || from < i && escaped == 0 {
			return i + 1, end + len(quote), true
		}
		at = end + 1
	}
	return i + 1, len(line), false
}

// textValue finds the string literals in the value that starts at from, and returns them with the
// place where the value ends. depth is the number of brackets open at from, around says which quotes
// are open there.
func textValue(line string, from, depth int, around func(quote string) bool) ([]span, int, carry) {
	const (
		connected = iota // nothing yet, or an operator
		word
		done // a literal or a bracket
	)
	var spans []span
	stack := []byte(strings.Repeat("(", depth))
	groups := 0
	state, last := connected, "" // the word before
	end := line[:max(from, len(strings.TrimSuffix(line, "\r")))]
	i := from
	for i < len(end) {
		c := end[i]
		spaced := i > 0 && (end[i-1] == ' ' || end[i-1] == '\t')
		apart := spaced && state != connected && len(stack) == 0
		quote := i
		for quote < len(end) && end[quote] == '\\' {
			quote++
		}
		switch {
		case c == ' ' || c == '\t':
			i++
			continue
		case quote < len(end) && strings.IndexByte("\"'`", end[quote]) >= 0:
			if apart || len(stack) == 0 && (state != connected && end[quote] == '`' || state == word && !spaced && !strings.HasSuffix(last, marker("password"))) || around != nil && around(end[i:quote+1]) {
				return spans, i, carry{} // the quote around the key and its value
			}
			start, stop, closed := textLiteral(end, quote)
			if !closed && end[quote] == '\'' { // an apostrophe, or a lifetime in Rust
				i = quote + 1
				i += len(textWord.FindString(end[i:]))
				state = connected
				continue
			}
			inner := stop
			if closed {
				inner = stop - (quote + 1 - i)
			}
			i = stop
			isKey := closed && len(stack) > 0 && stack[len(stack)-1] == '{' && nextIsKey.MatchString(end[stop:])
			if state = done; isKey {
				state = connected
			}
			if text := end[start:max(start, inner)]; !isKey && !harmlessValue(text) && !lookup.MatchString(end[max(0, quote-16):quote]) {
				spans = append(spans, span{start, inner, marker("secret_key")})
			}
			continue
		case c == '\\' && i+1 < len(end) && (end[i+1] == 'n' || end[i+1] == 'r'): // a line break in a string
			if len(stack) == 0 && state != connected {
				return spans, i, carry{}
			}
			i++
		case quote > i+1: // the last backslash decides
			state = connected
			i = quote - 1
			continue
		case c == '(' || c == '[' || c == '{':
			if apart {
				return spans, i, carry{}
			}
			stack = append(stack, c)
			if c != '(' {
				groups++
			}
			state = connected
		case c == ')' || c == ']' || c == '}':
			if len(stack) == 0 {
				return spans, i, carry{}
			}
			if stack[len(stack)-1] != '(' {
				groups--
			}
			stack = stack[:len(stack)-1]
			state = done
		case c == ',' || c == ';':
			if len(stack) == 0 {
				return spans, i, carry{}
			}
			state = connected
		case c == '#' && spaced, c == '/' && spaced && strings.HasPrefix(end[i:], "//"):
			return spans, i, goesOn(end[from:i], len(stack), groups > 0)
		case c == '&' && nextPair.MatchString(end[i:]),
			c == ':' && state == word && !spaced && len(stack) == 0 && !strings.HasPrefix(end[i:], "::") && !secretKey(last):
			return spans, i, carry{}
		default:
			w := textWord.FindString(end[i:])
			if w == "" || strings.Trim(w, "-%^~") == "" {
				if state = connected; strings.HasPrefix(end[i:], "::") {
					i++
				}
				break
			}
			if apart && !connecting[w] {
				return spans, i, carry{}
			}
			state, last = word, w
			i += len(w)
			if connecting[w] || i < len(end) && (end[i] == '"' || end[i] == '\'') && literalPrefix.MatchString(w) {
				state = connected
			}
			continue
		}
		i++
	}
	return spans, len(line), goesOn(end[from:], len(stack), groups > 0)
}

// tupleParts returns the parts of a line that names of secrets get in an assignment of several
// names: "b" in user, password = "a", "b".
func tupleParts(line string, end int, lits []literal) []span {
	m := tupleStart.FindStringSubmatchIndex(line[:end])
	if m == nil || m[1] < end && strings.IndexByte("=>", line[m[1]]) >= 0 {
		return nil
	}
	var secret []bool
	found := false
	for _, name := range strings.Split(line[m[2]:m[3]], ",") {
		is := secretKey(strings.TrimSpace(name))
		secret = append(secret, is)
		found = found || is
	}
	if !found {
		return nil
	}
	from := m[1] + len(line[m[1]:end]) - len(strings.TrimLeft(line[m[1]:end], " \t"))
	parts := splitParts(line, from, end, lits)
	if len(parts) == 1 && from < end && strings.IndexByte("([{", line[from]) >= 0 {
		parts = splitParts(line, from+1, end, lits)
	}
	if len(parts) < 2 {
		return nil // a call that returns them
	}
	var out []span
	for i, p := range parts {
		if namedPart.MatchString(line[p.from:p.to]) {
			return nil // the arguments of a call
		}
		if len(parts) != len(secret) || secret[i] {
			out = append(out, p)
		}
	}
	return out
}

// splitParts splits an expression at the commas outside of its brackets.
func splitParts(line string, from, end int, lits []literal) []span {
	var parts []span
	for from < end {
		for len(lits) > 0 && lits[0].start < from {
			lits = lits[1:]
		}
		to, _ := expressionEnd(line, from, end, lits, 0)
		if strings.TrimSpace(line[from:to]) != "" {
			parts = append(parts, span{from: from, to: to})
		}
		if to == end || line[to] != ',' {
			break
		}
		from = to + 1
	}
	return parts
}

// inParts says that a place is in one of the parts, which are in order.
func inParts(parts []span, at int) bool {
	i := sort.Search(len(parts), func(i int) bool { return parts[i].to > at })
	return i < len(parts) && parts[i].from <= at
}

// looksSecret says that a string in a list of a secret name is a value, not a word.
func looksSecret(text string) bool { return len(text) >= 6 && mixed.MatchString(text) }

// textParts returns the literals of valueParts in a line of text.
func textParts(line string) ([]span, carry) {
	if !strings.ContainsAny(line, "\"'`") || !tupleStart.MatchString(line) && !hasName.MatchString(line) {
		return nil, carry{}
	}
	lits, end := splitCode(line, ".py")
	parts, next := valueParts(line, end, lits)
	var out []span
	for _, l := range lits {
		from, to := l.start+1, l.end
		if !l.open {
			to--
		}
		if inParts(parts, l.start) && !harmlessValue(line[from:to]) && !lookup.MatchString(line[max(0, l.start-16):l.start]) {
			out = append(out, span{from, to, marker("secret_key")})
		}
	}
	return out, next
}
