package tools

import (
	"path/filepath"
	"regexp"
	"sort"
	"strings"
)

// Masking of program sources, line by line. A line has three kinds of parts:
//
//   - String literals and comments are text. The rules of maskInline apply to what is in them, but
//     a plain word in the middle of a sentence is kept ("no token: the hub asks for one").
//   - The value of a secret key reaches to the end of its expression: every string literal in it is
//     hidden, also behind a type, an operator or a call (password: str = "…", token := "…"). Only
//     the name in a lookup is kept, as in os.getenv("…") or row["…"].
//   - Everything else is code and is kept, except an unquoted value of a secret key that does not
//     read as an expression, for instance a word with digits.
//
// A string or a comment over several lines is not followed: its inner lines are read as code.

// sourceExts are the file extensions of program sources.
var sourceExts = map[string]bool{".py": true, ".go": true, ".rs": true, ".ts": true, ".tsx": true, ".js": true, ".jsx": true, ".mjs": true}

func sourceExt(path string) string {
	if ext := strings.ToLower(filepath.Ext(path)); sourceExts[ext] {
		return ext
	}
	return ""
}

var (
	// codeValue matches an unquoted value that is an expression: a name without digits (with
	// attributes) up to its end or a delimiter, or only operators and brackets.
	codeValue = regexp.MustCompile(`^(?:[\[\](){}!*.:\-]*[A-Za-z_]+(?:\.[A-Za-z_]\w*)*(?:$|[()\[\]{}<>,:|.?!])|[=!<>+*/|()\[\]{},:\-]+$)`)
	codeToken = regexp.MustCompile("^\\s+([^\\s\"'`;&]+)")
	// charLiteral is what single quotes hold in Go and Rust. Other single quotes are Rust lifetimes.
	charLiteral  = regexp.MustCompile(`^'(?:\\[^']{1,10}|\\'|[^'\\])'`)
	doubleQuoted = regexp.MustCompile(`^"(?:[^"\\]|\\.)*"`)
	singleQuoted = regexp.MustCompile(`^'(?:[^'\\]|\\.)*'`)
	rawQuoted    = regexp.MustCompile("^`[^`]*`")
	template     = regexp.MustCompile("^`(?:[^`\\\\]|\\\\.)*`")
	formatPrefix = regexp.MustCompile(`(?:^|\W)(?i:f|rf|fr)$`)
	lookup       = regexp.MustCompile(`(?:\.get|[gG]etenv|\.pop)\($|[\w\])]\[$`)
	// sentence is a colon and a plain word with more text behind it.
	sentence = regexp.MustCompile(`^:\s+([A-Za-z]+)(?:['’\-][A-Za-z]+)*[,.]?\s+[^\s]`)
	// field is a part of a formatted string that the code fills in: {name} or ${name}.
	field = regexp.MustCompile(`\$?\{[^{}]*\}?`)
)

// literal is a string literal, quotes included. An open one has no closing quote on its line.
type literal struct {
	start, end   int
	open, format bool
}

// splitCode finds the string literals of a line and the place where its comment starts.
func splitCode(line, ext string) ([]literal, int) {
	var lits []literal
	single := true // false after a single quote that nothing closes
	for i := 0; i < len(line); {
		var re *regexp.Regexp
		switch c := line[i]; {
		case c == '#' && ext == ".py", c == '/' && ext != ".py" && i+1 < len(line) && (line[i+1] == '/' || line[i+1] == '*'):
			return lits, i
		case c == '"':
			re = doubleQuoted
		case c == '\'' && (ext == ".go" || ext == ".rs"):
			re = charLiteral
		case c == '\'' && single:
			re = singleQuoted
		case c == '`' && ext == ".go":
			re = rawQuoted
		case c == '`' && ext != ".py" && ext != ".rs":
			re = template
		default:
			i++
			continue
		}
		l := literal{start: i, end: i + len(re.FindString(line[i:]))}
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
			line[i] == '`' && ext != ".go" && strings.Contains(text, "${")
		lits = append(lits, l)
		i = l.end
	}
	return lits, len(line)
}

// expressionEnd returns where the expression at from ends: at a comma or a semicolon outside of
// brackets, at a bracket that was opened before it, or at the end of the code.
func expressionEnd(line string, from, end int, lits []literal) int {
	depth := 0
	for i := from; i < end; i++ {
		for len(lits) > 0 && lits[0].start < i {
			lits = lits[1:]
		}
		if len(lits) > 0 && lits[0].start == i {
			i = lits[0].end - 1
			continue
		}
		switch line[i] {
		case '(', '[', '{':
			depth++
		case ')', ']', '}':
			if depth--; depth < 0 {
				return i
			}
		case ',', ';':
			if depth == 0 {
				return i
			}
		}
	}
	return end
}

// maskCode masks one line of a program source.
func maskCode(line, ext string, n *int) string {
	lits, comment := splitCode(line, ext)
	var b strings.Builder
	last := 0
	replace := func(from, to int, with string) {
		b.WriteString(line[last:from])
		b.WriteString(with)
		last = to
	}
	secretTo := 0 // the end of the expression a secret key has as its value
	next := 0     // the first literal that is not written yet
	literals := func(before int) {
		for ; next < len(lits) && lits[next].start < before; next++ {
			l := lits[next]
			replace(l.start, l.end, maskLiteral(line[l.start:l.end], l, l.start < secretTo && !lookup.MatchString(line[max(0, l.start-16):l.start]), n))
		}
	}
	for pos := 0; pos < comment; {
		m := inlineKey.FindStringSubmatchIndex(line[pos:comment])
		if m == nil {
			break
		}
		key, sep := line[pos+m[6]:pos+m[7]], pos+m[10]
		pos += m[1] // behind the separator
		if !secretKey(key) || insideLiteral(lits, sep) {
			continue
		}
		literals(pos)
		if pos >= secretTo { // else it is a part of the expression before it
			secretTo = expressionEnd(line, pos, comment, lits[next:])
		}
		vs, ve := pos, wordEnd(line, pos, min(comment, pos+maxCodeWord))
		if authSchemes[strings.ToLower(line[vs:ve])] {
			if t := codeToken.FindStringSubmatchIndex(line[ve:comment]); t != nil {
				vs, ve = ve+t[2], ve+t[3]
			}
		}
		ve = vs + len(strings.TrimRight(line[vs:ve], ")]},:"))
		if val := line[vs:ve]; !harmlessValue(val) && !codeValue.MatchString(val) {
			if ve == pos+maxCodeWord {
				ve = wordEnd(line, ve, comment)
			}
			replace(vs, ve, marker("secret_key"))
			*n++
			pos = ve
		}
	}
	literals(len(line))
	if comment < len(line) {
		replace(comment, len(line), maskText(line[comment:], n))
	}
	b.WriteString(line[last:])
	return b.String()
}

// maxCodeWord is how much of an unquoted value is looked at. The words of nested calls overlap, so
// reading each to its end would take far too long on a long line.
const maxCodeWord = 512

func wordEnd(line string, from, to int) int {
	if i := strings.IndexAny(line[from:to], " \t\r\v\f\"'`;&"); i >= 0 {
		return from + i
	}
	return to
}

func insideLiteral(lits []literal, at int) bool {
	i := sort.Search(len(lits), func(i int) bool { return lits[i].end > at })
	return i < len(lits) && lits[i].start < at
}

// maskLiteral masks a string literal: as a whole when it is part of a secret, else the pairs in it.
func maskLiteral(text string, l literal, secret bool, n *int) string {
	quote, inner, end := text[:1], text[1:], ""
	if !l.open {
		inner, end = inner[:len(inner)-1], quote
	} else if t := strings.TrimSuffix(inner, "\r"); t != inner {
		inner, end = t, "\r"
	}
	fixed := inner // what the program itself writes, without the fields
	if l.format {
		fixed = field.ReplaceAllString(inner, "")
	}
	if secret && !harmlessValue(inner) && (!l.format || strings.ContainsAny(fixed, "0123456789")) {
		*n++
		return quote + marker("secret_key") + end
	}
	if !l.format {
		return quote + maskText(inner, n) + end
	}
	var b strings.Builder
	last := 0
	for _, f := range field.FindAllStringIndex(inner, -1) {
		b.WriteString(maskText(inner[last:f[0]], n))
		b.WriteString(inner[f[0]:f[1]])
		last = f[1]
	}
	b.WriteString(maskText(inner[last:], n))
	return quote + b.String() + end
}

// maskText is maskInline for the text of a program: plain words of a sentence are kept.
func maskText(text string, n *int) string { return maskPairs(text, inSentence, n) }

func inSentence(rest string) bool {
	m := sentence.FindStringSubmatch(rest)
	return m != nil && !authSchemes[strings.ToLower(m[1])]
}
