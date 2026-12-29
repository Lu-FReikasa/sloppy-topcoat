package tools

import (
	"path/filepath"
	"regexp"
	"sort"
	"strings"
)

// Masking of program sources, line by line. A line has three kinds of parts:
//
//   - String literals and comments are text. The rules of secretSpans apply to what is in them, but
//     a plain word in the middle of a sentence is kept ("no token: the hub asks for one"). A comment
//     can hold code, so its literals are hidden like those of the code.
//   - The value of a secret key reaches to the end of its expression: every string literal in it is
//     hidden, also behind a type, an operator or a call (password: str = "…", token := "…"). Only
//     the name in a lookup is kept, as in os.getenv("…") or row["…"].
//   - Everything else is code and is kept, except an unquoted value of a secret key that does not
//     read as an expression, for instance a word with digits.
//
// A value goes on in the next line behind an open round bracket or an operator (carry). A string or a
// comment over several lines is not followed: its inner lines are read as code. An apostrophe there
// can pair with a quote of the text, so a last look hides every quoted word that stands directly
// behind a secret key.

// sourceExts are the file extensions of program sources.
var sourceExts = map[string]bool{".py": true, ".go": true, ".rs": true, ".ts": true, ".tsx": true, ".js": true, ".jsx": true, ".mjs": true}

func sourceExt(path string) string {
	if ext := strings.ToLower(filepath.Ext(path)); sourceExts[ext] {
		return ext
	}
	return ""
}

var (
	// codeName matches the start of an unquoted value that is a name of the program: without digits
	// (a password has them), except in attributes and in the number types.
	codeName = regexp.MustCompile(`^[\[\](){}!*.:=<\-]*(?:[iuf]\d{1,3}\b|u?int\d{1,2}\b|float\d\d\b|[A-Za-z_]+(?:(?:\?\.|!\.|\.|::)[A-Za-z_]\w*)*)`)
	// codeCall matches a name in front of a bracket. It may have digits: sha256(…), row1[…].
	codeCall = regexp.MustCompile(`^[\[\](){}!*.:=<\-]*[A-Za-z_]\w*(?:(?:\?\.|\.|::)[A-Za-z_]\w*)*[(\[]`)
	// afterName is what can follow a name in a word that is code.
	afterName = regexp.MustCompile(`^(?:$|[)\]},]|[?!](?:$|[.,:()\[\]{}])|[|:=?<>!][^\d]*$|<.*>)`)
	operators = regexp.MustCompile(`^[=!<>+*/|()\[\]{},:\\\-]+$`)
	openers   = regexp.MustCompile(`^[(\[{]+(?:\*\*?|\.\.\.|-|!)?`)
	codeToken = regexp.MustCompile("^\\s+([^\\s\"'`;&]+)")
	// charLiteral is what single quotes hold in Go and Rust. Other single quotes are Rust lifetimes.
	charLiteral  = regexp.MustCompile(`^'(?:\\[^']{1,10}|\\'|[^'\\])'`)
	doubleQuoted = regexp.MustCompile(`^"(?:[^"\\]|\\.)*"`)
	singleQuoted = regexp.MustCompile(`^'(?:[^'\\]|\\.)*'`)
	rawQuoted    = regexp.MustCompile("^`[^`]*`")
	// regexLiteral is /…/ in JavaScript and TypeScript, where regexStart matches what is before it.
	regexLiteral = regexp.MustCompile(`^/(?:[^/\\\[]|\\.|\[(?:[^\]\\]|\\.)*\])+/`)
	regexStart   = regexp.MustCompile(`(?:^|[(,=:\[!&|?{;]|=>|\breturn)\s*$`)
	formatPrefix = regexp.MustCompile(`(?:^|\W)(?i:f|rf|fr)$`)
	lookup       = regexp.MustCompile(`(?:\.get|[gG]etenv|\.pop)\($|[\w\])]\[$`)
	// goKey is inlineKey for Go, where a type can stand between the name and the "=".
	goKey = regexp.MustCompile(`(^|[^A-Za-z0-9_.\-])(\\*["']?)([A-Za-z0-9_.\-]+)(\\*["']?)(` + assign + `|\s+[A-Za-z0-9_.*\[\]]+\s*=\s*)`)
	// apostrophe is a letter in front of a single quote (don't), and beforeQuote the words that can
	// stand directly in front of a string.
	apostrophe  = regexp.MustCompile(`[A-Za-z]$`)
	beforeQuote = regexp.MustCompile(`(?:^|\W)(?:(?i:[bruf]{1,2})|return|case|else|if|in|is|of|and|or|not|from|import|typeof|yield|default)$`)
	// sentence is a colon and a plain word with more text behind it.
	sentence = regexp.MustCompile(`^:\s+([A-Za-z]+)(?:['’\-][A-Za-z]+)*[,.]?\s+[^\s]`)
	// The parts of a formatted string that the code fills in: {name} in Python, else ${name}.
	field         = regexp.MustCompile(`\{[^{}]*\}?`)
	templateField = regexp.MustCompile(`\$\{[^{}]*\}?`)
	word          = regexp.MustCompile(`\w+`)
	comparison    = regexp.MustCompile(`^(?:!==?|===?)$`)
	nextCondition = regexp.MustCompile(`\s(?:and|or|&&|\|\|)(?:\s|$)`)
	// quotedWord is a separator and one word in quotes.
	quotedWord = regexp.MustCompile(`^` + assign + `(?:"[^"\s+,(){}\[\]<>;]{1,200}"|'[^'\s+,(){}\[\]<>;]{1,200}')`)
)

// literal is a string literal, quotes included, or a comment between two parts of the code. An open
// one has no closing quote on its line.
type literal struct {
	start, end            int
	open, format, comment bool
}

// isScript says that ext is JavaScript or TypeScript.
func isScript(ext string) bool { return ext != ".py" && ext != ".go" && ext != ".rs" }

// templateEnd returns where the template literal at the start of text ends, 0 if it does not. The
// fields of a template can hold templates again.
func templateEnd(text string) int {
	open := []int{0} // 0 is a template, more is a field with so many open braces
	for i := 1; i < len(text); i++ {
		top := len(open) - 1
		switch c := text[i]; {
		case c == '\\':
			i++
		case c == '`' && open[top] == 0:
			if open = open[:top]; top == 0 {
				return i + 1
			}
		case c == '`':
			open = append(open, 0)
		case open[top] == 0:
			if c == '$' && i+1 < len(text) && text[i+1] == '{' {
				open = append(open, 1)
				i++
			}
		case c == '{':
			open[top]++
		case c == '}':
			if open[top]--; open[top] == 0 {
				open = open[:top]
			}
		}
	}
	return 0
}

// rawEnd returns where the string literal at i of a Rust line ends, 0 if it does not. In a raw
// string (r"…", r#"…"#) only a quote with the same number of # behind it is the end.
func rawEnd(line string, i int) int {
	from := i
	for from > 0 && line[from-1] == '#' {
		from--
	}
	if from == 0 || line[from-1] != 'r' {
		return i + len(doubleQuoted.FindString(line[i:]))
	}
	if at := strings.Index(line[i+1:], `"`+line[from:i]); at >= 0 {
		return i + 1 + at + 1
	}
	return i
}

// splitCode finds the string literals of a line and the place where its comment starts.
func splitCode(line, ext string) ([]literal, int) {
	var lits []literal
	single := true // false after a single quote that nothing closes
	for i := 0; i < len(line); {
		l := literal{start: i, end: i}
		switch c := line[i]; {
		case c == '#' && ext == ".py", c == '/' && ext != ".py" && strings.HasPrefix(line[i+1:], "/"):
			return lits, i
		case c == '/' && ext != ".py" && strings.HasPrefix(line[i+1:], "*"):
			end := strings.Index(line[i+2:], "*/")
			if end < 0 {
				return lits, i
			}
			l.end, l.comment = i+2+end+2, true
			lits = append(lits, l)
			i = l.end
			continue
		case c == '/' && isScript(ext) && regexStart.MatchString(line[max(0, i-16):i]):
			if l.end += len(regexLiteral.FindString(line[i:min(len(line), i+maxRegex)])); l.end == i {
				i++
				continue
			}
		case c == '"' && ext == ".rs":
			l.end = rawEnd(line, i)
		case c == '"':
			l.end += len(doubleQuoted.FindString(line[i:]))
		case c == '\'' && (ext == ".go" || ext == ".rs"):
			l.end += len(charLiteral.FindString(line[i:]))
		case c == '\'' && apostrophe.MatchString(line[max(0, i-1):i]) && !beforeQuote.MatchString(line[max(0, i-8):i]):
			i++
			continue
		case c == '\'' && single:
			l.end += len(singleQuoted.FindString(line[i:]))
		case c == '`' && ext == ".go":
			l.end += len(rawQuoted.FindString(line[i:]))
		case c == '`' && isScript(ext):
			l.end += templateEnd(line[i:])
		default:
			i++
			continue
		}
		if l.end == i {
			if line[i] == '\'' { // an apostrophe or a lifetime
				single = false
				i++
				continue
			}
			l.end, l.open = len(line), true
		}
		text := line[l.start:l.end]
		l.format = ext == ".py" && formatPrefix.MatchString(line[max(0, i-3):i]) && strings.Contains(text, "{") ||
			line[i] == '`' && isScript(ext) && strings.Contains(text, "${")
		lits = append(lits, l)
		i = l.end
	}
	return lits, len(line)
}

// expressionEnd returns where the expression at from ends: at a comma or a semicolon outside of
// brackets, at a bracket that was opened before it, or at the end of the code. depth is the number of
// brackets open at from. The second result says that the expression goes on in the next line.
func expressionEnd(line string, from, end int, lits []literal, depth int) (int, carry) {
	groups := 0 // brackets of a list or an object
	for i := from; i < end; i++ {
		for len(lits) > 0 && lits[0].start < i {
			lits = lits[1:]
		}
		if len(lits) > 0 && lits[0].start == i {
			i = lits[0].end - 1
			continue
		}
		switch line[i] {
		case '[', '{':
			groups++
			depth++
		case '(':
			depth++
		case ')', ']', '}':
			if depth--; depth < 0 {
				return i, carry{}
			}
			if line[i] != ')' {
				groups--
			}
		case ',', ';':
			if depth == 0 {
				return i, carry{}
			}
		}
	}
	return end, goesOn(line[from:end], depth, groups > 0)
}

// comparedEnd returns where the next condition starts behind a comparison: password == x and …
func comparedEnd(line string, from, end int, lits []literal) int {
	for i := from; i < end; {
		at := nextCondition.FindStringIndex(line[i:end])
		if at == nil {
			break
		}
		if !insideLiteral(lits, i+at[0]) && !literalStart.MatchString(line[i+at[1]:end]) {
			return i + at[0]
		}
		i += at[1]
	}
	return end
}

// cutQuote says that a string in single quotes starts at pos and has no end on the line, for
// instance because the line was cut.
func cutQuote(line, ext string, pos int, lits []literal) bool {
	return pos < len(line) && line[pos] == '\'' && (ext == ".py" || isScript(ext)) && (len(lits) == 0 || lits[0].start != pos)
}

// maskCode masks one line of a program source. open is the value that goes on from the line before,
// the second result the one that goes on in the next line.
func maskCode(line, ext string, open carry, n *int) (string, carry) {
	lits, comment := splitCode(line, ext)
	masked, next := maskSplit(line, ext, lits, comment, open, n)
	masked = maskPairs(masked, func(rest string) bool { return !quotedWord.MatchString(rest) }, n)
	return maskWordLine(masked, n), next
}

// maskComment masks a comment. It is read as code first, for the literals in it, and then as text.
func maskComment(text, ext string, n *int) string {
	body := strings.TrimLeft(text, "/*#! \t")
	lits, at := splitCode(body, ext)
	for at < len(body) { // a comment in the comment is not looked for
		rest := strings.TrimLeft(body[at:], "/*#")
		at = len(body) - len(rest)
		more, next := splitCode(rest, ext)
		for _, l := range more {
			l.start, l.end = l.start+at, l.end+at
			lits = append(lits, l)
		}
		at += next
	}
	masked, _ := maskSplit(body, ext, lits, len(body), carry{}, n)
	return maskText(text[:len(text)-len(body)]+masked, n)
}

// maskSplit is maskCode for a line that splitCode has read.
func maskSplit(line, ext string, lits []literal, comment int, open carry, n *int) (string, carry) {
	var b strings.Builder
	last := 0
	replace := func(from, to int, with string) {
		b.WriteString(line[last:from])
		b.WriteString(with)
		last = to
	}
	keys := inlineKey
	if ext == ".go" {
		keys = goKey
	}
	secretTo, left := open.code(line, comment, lits) // the end of the expression a secret key has as its value
	parts, more := valueParts(line, comment, lits)
	list := 0 // the end of a list that started on a line before
	if open.list {
		list = secretTo
	}
	next := 0 // the first literal that is not written yet
	literals := func(before int) {
		for ; next < len(lits) && lits[next].start < before; next++ {
			l := lits[next]
			if l.comment {
				replace(l.start, l.end, maskComment(line[l.start:l.end], ext, n))
				continue
			}
			secret := (l.start < secretTo || inParts(parts, l.start)) && !lookup.MatchString(line[max(0, l.start-16):l.start])
			if l.start < list && !inParts(parts, l.start) {
				secret = looksSecret(strings.Trim(line[l.start:l.end], "\"'`")) && !nextIsKey.MatchString(line[l.end:])
			}
			replace(l.start, l.end, maskLiteral(line[l.start:l.end], ext, l, secret, n))
		}
	}
	for pos := 0; pos < comment; {
		m := keys.FindStringSubmatchIndex(line[pos:comment])
		if m == nil {
			break
		}
		key, sep := line[pos+m[6]:pos+m[7]], pos+m[10]
		op := strings.TrimSpace(line[sep : pos+m[11]])
		if !secretKey(key) || insideLiteral(lits, sep) || op[0] == ']' && m[8] == m[9] {
			pos += m[7] // the next name can follow at once (var token = …)
			continue
		}
		pos += m[1] // behind the separator
		literals(pos)
		if cutQuote(line, ext, pos, lits[next:]) {
			replace(pos+1, len(strings.TrimSuffix(line, "\r")), marker("secret_key"))
			*n++
			b.WriteString(line[last:])
			return b.String(), carry{}
		}
		if pos >= secretTo || list > 0 { // else it is a part of the expression before it
			list = 0
			to := comment
			if comparison.MatchString(op) {
				to = comparedEnd(line, pos, comment, lits[next:])
			}
			secretTo, left = expressionEnd(line, pos, to, lits[next:], 0)
			left = left.after(line, op)
		}
		if codeOperator.MatchString(op) && (op[0] == ']' || op[0] == '!' || strings.HasSuffix(line[:pos], " ")) {
			continue // what is not quoted is code
		}
		end := comment // of the code in front of the next literal
		if next < len(lits) {
			end = min(end, lits[next].start)
		}
		vs, ve := pos, wordEnd(line, pos, min(end, pos+maxCodeWord))
		if authSchemes[strings.ToLower(line[vs:ve])] {
			if t := codeToken.FindStringSubmatchIndex(line[ve:end]); t != nil {
				vs, ve = ve+t[2], ve+t[3]
			}
		}
		if harmlessValue(line[vs:ve]) || isCode(line[vs:ve], line[vs:min(comment, vs+maxCodeWord)]) {
			continue
		}
		vs, ve = secretWord(line, vs, ve, comment)
		if ve == pos+maxCodeWord {
			ve = wordEnd(line, ve, end)
		}
		if ve > vs {
			replace(vs, ve, marker("secret_key"))
			*n++
			pos = ve
		}
	}
	literals(len(line))
	if comment < len(line) {
		replace(comment, len(line), maskComment(line[comment:], ext, n))
	}
	b.WriteString(line[last:])
	if left.lines == 0 || left.leads && more.lines > 0 {
		left = more
	}
	return b.String(), left
}

// maxRegex is how long a regular expression can be. A slash that starts none is read to there.
const maxRegex = 200

// maxCodeWord is how much of an unquoted value is looked at. The words of nested calls overlap, so
// reading each to its end would take far too long on a long line.
const maxCodeWord = 512

func wordEnd(line string, from, to int) int {
	if i := strings.IndexAny(line[from:to], " \t\r\v\f\"'`;&"); i >= 0 {
		return from + i
	}
	return to
}

// isCode says that an unquoted value is an expression; rest is the line from the value on.
func isCode(val, rest string) bool {
	if operators.MatchString(val) {
		return true
	}
	if at := codeCall.FindStringIndex(rest); at != nil && at[1] <= len(val) {
		return bracketCloses(rest[at[1]-1:])
	}
	at := codeName.FindStringIndex(val)
	return at != nil && afterName.MatchString(val[at[1]:])
}

// bracketCloses says that the bracket at the start of text is one of the code: its partner is not
// the middle of a word, or it is on a later line.
func bracketCloses(text string) bool {
	depth := 0
	for i := 0; i < len(text); i++ {
		switch text[i] {
		case '(', '[', '{':
			depth++
		case ')', ']', '}':
			if depth--; depth == 0 {
				return i+1 == len(text) || !word.MatchString(text[i+1:i+2])
			}
		}
	}
	text = strings.TrimSpace(text)
	return len(text) >= maxCodeWord/2 || strings.ContainsAny(text[len(text)-1:], "([{,|+")
}

// secretWord cuts the brackets of the code off the unquoted secret in line[vs:ve].
func secretWord(line string, vs, ve, end int) (int, int) {
	if m := openers.FindString(line[vs:ve]); m != "" && bracketCloses(line[vs:min(end, vs+maxCodeWord)]) {
		vs += len(m)
	}
	var open []int
	for i := vs; i < ve; i++ {
		switch line[i] {
		case '(', '[', '{':
			open = append(open, i)
		case ')', ']', '}':
			if len(open) == 0 {
				return vs, i
			}
			open = open[:len(open)-1]
		}
	}
	if len(open) > 0 && bracketCloses(line[open[0]:min(end, open[0]+maxCodeWord)]) {
		return vs, open[0]
	}
	return vs, vs + len(strings.TrimRight(line[vs:ve], ",:"))
}

func insideLiteral(lits []literal, at int) bool {
	i := sort.Search(len(lits), func(i int) bool { return lits[i].end > at })
	return i < len(lits) && lits[i].start < at
}

// maskLiteral masks a string literal: as a whole when it is part of a secret, else the pairs in it.
func maskLiteral(text, ext string, l literal, secret bool, n *int) string {
	quote, inner, end := text[:1], text[1:], ""
	if !l.open {
		inner, end = inner[:len(inner)-1], quote
	} else if t := strings.TrimSuffix(inner, "\r"); t != inner {
		inner, end = t, "\r"
	}
	fields := field
	if ext != ".py" {
		fields = templateField
	}
	if secret && (l.format && ownText(inner, ext, fields) || !l.format && !harmlessValue(inner) && !onlyScheme(inner)) {
		*n++
		return quote + marker("secret_key") + end
	}
	if !l.format {
		return quote + maskText(inner, n) + end
	}
	var b strings.Builder
	last := 0
	for _, f := range fields.FindAllStringIndex(inner, -1) {
		b.WriteString(maskText(inner[last:f[0]], n))
		b.WriteString(inner[f[0]:f[1]])
		last = f[1]
	}
	b.WriteString(maskText(inner[last:], n))
	return quote + b.String() + end
}

// onlyScheme says that a literal is the start of a header: "Bearer " + token.
func onlyScheme(text string) bool {
	scheme, more, spaced := strings.Cut(text, " ")
	return spaced && more == "" && authSchemes[strings.ToLower(scheme)]
}

// ownText says that the program itself writes a part of a formatted string, next to the fields or as
// a literal in one of them. The scheme in front of a token does not count: f"Bearer {token}".
func ownText(inner, ext string, fields *regexp.Regexp) bool {
	if ext == ".py" { // a doubled brace is text
		inner = strings.ReplaceAll(strings.ReplaceAll(inner, "{{", ""), "}}", "")
	}
	for _, w := range word.FindAllString(fields.ReplaceAllString(inner, ""), -1) {
		if !authSchemes[strings.ToLower(w)] {
			return true
		}
	}
	for _, f := range fields.FindAllString(inner, -1) {
		lits, _ := splitCode(f, ext)
		for _, l := range lits {
			if !lookup.MatchString(f[max(0, l.start-16):l.start]) {
				return true
			}
		}
	}
	return false
}

// maskText masks the text of a program like any other text: plain words of a sentence are kept.
func maskText(text string, n *int) string {
	spans, _ := secretSpans(text, inSentence)
	return replaceSpans(text, spans, n)
}

func inSentence(rest string) bool {
	if op := codeOperator.FindString(strings.TrimSpace(rest)); op != "" && op[0] != '=' {
		// Go or Python code in a comment, its literal is hidden
		return op == ":=" || !quotedWord.MatchString(rest)
	}
	m := sentence.FindStringSubmatch(rest)
	return m != nil && !authSchemes[strings.ToLower(m[1])]
}
