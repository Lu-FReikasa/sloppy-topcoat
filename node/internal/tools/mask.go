// Package tools holds the read-only capabilities of a tool node (E2-04, D4, D15): what the
// assistant may look at on a server — containers, their logs, systemd units, the journal, disks,
// compose projects — and nothing else. There is no shell here: every capability is a fixed
// operation with a schema-checked input, and everything that leaves the machine has gone through
// the masking of this file and the size limits of limits.go.
package tools

import (
	"regexp"
	"sort"
	"strings"

	"topcoat/node/internal/secretkey"
)

// Marker replaces a secret. It names the rule so a reader knows what was there, never the value.
func marker(rule string) string { return "«masked:" + rule + "»" }

// keyKinds are the first and the last line of a private key: PEM (OpenSSH and PGP too), SSH2 and the
// private part of a PuTTY file. first is what start begins with.
var keyKinds = [...]struct{ first, start, stop string }{
	{"-----BEGIN ", `-----BEGIN [A-Z0-9 ]*(PRIVATE|SECRET) KEY( BLOCK)?-----`, `-----END [A-Z0-9 ]*(PRIVATE|SECRET) KEY( BLOCK)?-----`},
	{"---- BEGIN SSH2 ", `---- BEGIN SSH2 [A-Z0-9 ]*PRIVATE KEY ----`, `---- END SSH2 [A-Z0-9 ]*PRIVATE KEY ----`},
	{"Private-Lines: ", `Private-Lines: [0-9]+`, `Private-(MAC|Hash):[ ]*[0-9A-Fa-f]*`},
}

// KeyStart matches the first line of a private key, also in git grep -E.
var KeyStart = keyKinds[0].start + "|" + keyKinds[1].start + "|" + keyKinds[2].start

// PrivateKey is a whole key; one without a last line reaches to the end of the text.
var PrivateKey = func() *regexp.Regexp {
	var kinds []string
	for _, k := range keyKinds {
		kinds = append(kinds, k.start+`[\s\S]*?(?:`+k.stop+`|$)`)
	}
	return regexp.MustCompile(strings.Join(kinds, "|"))
}()

// keyTail is the end of a private key whose first line is not in the text: a log can be cut there.
var keyTail = func() *regexp.Regexp {
	var stops []string
	for _, k := range keyKinds {
		stops = append(stops, k.stop)
	}
	return regexp.MustCompile(`(?m)(?:^[ \t]*[A-Za-z0-9+/=]{40,}[ \t]*\r?\n)+(?:[ \t]*[A-Za-z0-9+/=]+[ \t]*\r?\n){0,2}[ \t]*(?:` + strings.Join(stops, "|") + `)`)
}()

// passwordPair is Password=…; or pwd=… in a connection string. In a program source it can be code.
var passwordPair = regexp.MustCompile(`(?i)\b(?:password|passwd|pwd)\s*=\s*([^;&\s'"]+)`)

// valueRules find secrets by their shape, wherever they stand (logs, compose files, command
// lines). They mirror the deterministic patterns of the hub's secret filter (hub
// memory_filter.py, D19); the two lists are kept in step by hand. The hub's "long token" rule is
// left out on purpose: in logs it would hide every container ID and image digest.
var valueRules = []struct {
	rule string
	re   *regexp.Regexp
	// group is the submatch that is the secret (0 = the whole match).
	group int
}{
	{"private_key", PrivateKey, 0},
	{"private_key", keyTail, 0},
	{"api_key", regexp.MustCompile(`\b(?:sk|pk|rk)-[A-Za-z0-9_\-]{16,}`), 0},
	{"api_key", regexp.MustCompile(`\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}`), 0},
	{"api_key", regexp.MustCompile(`\bgithub_pat_[A-Za-z0-9_]{20,}`), 0},
	{"api_key", regexp.MustCompile(`\bAKIA[0-9A-Z]{16}\b`), 0},
	{"api_key", regexp.MustCompile(`\bAIza[0-9A-Za-z_\-]{30,}`), 0},
	{"api_key", regexp.MustCompile(`\bxox[baprs]-[A-Za-z0-9\-]{10,}`), 0},
	{"api_key", regexp.MustCompile(`\btc_[A-Za-z0-9_\-]{20,}`), 0}, // this project's own API keys
	{"token", regexp.MustCompile(`\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}`), 0},
	{"token", regexp.MustCompile(`(?i)\b(?:bearer|basic)\s+([A-Za-z0-9._~+/\-]{16,}=*)`), 1},
	// scheme://user:password@host — the password only
	{"url_credentials", regexp.MustCompile(`\b[a-zA-Z][a-zA-Z0-9+.\-]*://[^\s:/@]*:([^\s@]+)@`), 1},
	// … and --password=… on command lines
	{"password", passwordPair, 1},
	{"password", regexp.MustCompile(`(?i)--(?:password|passwd|token|secret|api-key|apikey)(?:=|\s+)([^\s'"]+)`), 1},
	// a one-time code in a URL, a password given to a database client or to curl, and a value
	// named in a sentence (it holds a digit, unlike "the token is invalid")
	{"url_code", regexp.MustCompile(`(?i)[?&]code=([A-Za-z0-9._~%+/\-]{8,})`), 1},
	{"password", regexp.MustCompile(`\b(?:mysql|mysqldump|mysqladmin|mariadb)\b[^\n;|&]*?\s-p([^\s'"\-][^\s'"]{3,})`), 1},
	{"password", regexp.MustCompile(`\bcurl\b[^\n;|]*?\s(?:-u|--user)[\s=]*[^\s:'"]+:([^\s'"]+)`), 1},
	{"token", regexp.MustCompile(`(?i)\b(?:token|secret|api key) is ([A-Za-z_\-+/=]{0,40}[0-9][A-Za-z0-9_\-+/=]{11,})`), 1},
}

// assign is what stands between a name and its value: an assignment, a comparison, a colon, also with
// a type in between as in Go, or behind the bracket of a lookup (x["name"] = …).
const (
	operator = `(?:[+?|&]{1,2}=|!==?|===?|=>|:=|[?!]?:|=)`
	assign   = `\s*(?:\]\s*)?` + operator + `\s*`
)

// keyLine matches "key = value", "key: value" and "- key=value" at the start of a line (.env files,
// compose environment sections). The whole rest of the line is the value, so a password with
// spaces goes away completely. Quoted values are left to secretSpans, which keeps the quotes and
// whatever follows them (the comma in pretty-printed JSON).
var keyLine = regexp.MustCompile(`^(\s*(?:-\s+)?(?:export\s+)?)("?)([A-Za-z0-9_.\-]+)("?)(\s*(?:[+?|&]{1,2}=|:=|[=:])\s*)(.*)$`)

// inlineKey finds key=, key: and "key": anywhere in a line: prefix, opening quote, key, closing
// quote, separator. inlineValue is the value behind it: a quoted string, a backslash-escaped one
// (JSON inside a log line) or a run up to whitespace, quote, ';' or '&' (connection strings, URL
// queries). They are two patterns so that only the value of a secret key is read: a very long line
// full of pairs (minified code) takes time in step with its length. textValue finds the literals
// further on in the value.
var (
	inlineKey   = regexp.MustCompile(`(^|[^A-Za-z0-9_.\-])(\\*["']?)([A-Za-z0-9_.\-]+)(\\*["']?)(` + assign + `|\s+(?:\*|\[\])*(?:string|byte)\s*=\s*)`)
	inlineValue = regexp.MustCompile(`^(?:"(?:[^"\\]|\\.)*"|'[^']*'|\\+["']?[^\s"'\\;&]*|[^\s"';&]+|["'][^\s"']*)`)
)

// authSchemes can stand between an Authorization key and its credential; the credential is the
// secret, the scheme is useful to read.
var authSchemes = map[string]bool{"bearer": true, "basic": true, "token": true, "digest": true, "negotiate": true, "ntlm": true}

var (
	schemeToken = regexp.MustCompile(`^\s+([^\s"';&]+)`)
)

func secretKey(key string) bool { return secretkey.Is(key) }

// harmlessValue says a value of a secret-looking key is no secret: empty, a reference to another
// variable (compose's ${DB_PASSWORD}), null, a block scalar indicator or a value that is already
// masked. Booleans and numbers are not on this list: a password may be "true" or "1234".
func harmlessValue(v string) bool {
	v = strings.TrimSpace(v)
	v = strings.Trim(v, `"'`)
	switch strings.ToLower(v) {
	case "", "null", "~", "|", ">", "|-", ">-", "|+", ">+", "[]", "{}":
		return true
	}
	if strings.HasPrefix(v, "${") && strings.HasSuffix(v, "}") && strings.Count(v, "${") == 1 {
		return true
	}
	if strings.HasPrefix(v, "$") && !strings.ContainsAny(v[1:], " /:=") {
		return true
	}
	return strings.HasPrefix(v, "«masked:")
}

// span is a part of a line and what is shown in its place.
type span struct {
	from, to int
	with     string
}

// replaceSpans writes line with the spans replaced. They are in order; one that starts in the span
// before it only makes that one longer.
func replaceSpans(line string, spans []span, n *int) string {
	if len(spans) == 0 {
		return line
	}
	var b strings.Builder
	last := 0
	for _, s := range spans {
		if s.from < last {
			last = max(last, s.to)
			continue
		}
		b.WriteString(line[last:s.from])
		b.WriteString(s.with)
		last = s.to
		*n++
	}
	b.WriteString(line[last:])
	return b.String()
}

// secretSpans finds the values of the secret keys anywhere in a line of text, and the literals
// further on in those values. A pair whose key is no secret is not skipped as a whole: its value may
// hold more pairs (a JSON document inside a log field). A pair is left alone when keep says so of the
// line from its separator on. The second result is the value that goes on in the next line.
func secretSpans(line string, keep func(rest string) bool) ([]span, carry) {
	var pairs, literals []span
	var next carry
	if strings.ContainsAny(line, "=:") {
		pairs, literals, next = pairSpans(line, keep, true)
	}
	parts, more := textParts(line)
	literals = append(literals, parts...)
	if next.lines == 0 || next.leads && more.lines > 0 {
		next = more
	}
	if len(literals) == 0 {
		return pairs, next
	}
	all := append(pairs, literals...)
	sort.SliceStable(all, func(i, j int) bool { return all[i].from < all[j].from })
	return all, next
}

// maskPairs masks the value directly behind each secret key.
func maskPairs(line string, keep func(rest string) bool, n *int) string {
	pairs, _, _ := pairSpans(line, keep, false)
	return replaceSpans(line, pairs, n)
}

func pairSpans(line string, keep func(rest string) bool, whole bool) (pairs, literals []span, next carry) {
	pos, read := 0, 0
	var open quotes
	for pos < len(line) {
		m := inlineKey.FindStringSubmatchIndex(line[pos:])
		if m == nil {
			break
		}
		key := line[pos+m[6] : pos+m[7]]
		sep, op := pos+m[10], strings.TrimSpace(line[pos+m[10]:pos+m[11]])
		index := op[0] == ']'
		if index && m[8] == m[9] { // x[key] = …: the key is a variable
			pos += m[7]
			continue
		}
		pos += m[1] // behind the separator
		if !secretKey(key) || keep != nil && keep(line[sep:]) {
			continue
		}
		if whole && pos >= read { // else it is a part of the value before it
			var more []span
			open.read(line, pos)
			more, read, next = textValue(line, pos, 0, open.around)
			literals = append(literals, more...)
			next = next.after(line, op)
		}
		if strings.HasPrefix(op, "!") {
			continue // a comparison: only what is quoted
		}
		v := inlineValue.FindStringIndex(line[pos:])
		if v == nil {
			continue
		}
		vs, ve := pos, pos+v[1]
		val := line[vs:ve]
		if authSchemes[strings.ToLower(val)] {
			if t := schemeToken.FindStringSubmatchIndex(line[ve:]); t != nil {
				vs, ve = ve+t[2], ve+t[3]
				val = line[vs:ve]
			}
		}
		pos = ve
		if harmlessValue(val) {
			continue
		}
		q := ""
		if val[0] == '"' || val[0] == '\'' {
			q = val[:1]
		}
		rep := q + marker("secret_key")
		if len(val) >= 2 && q != "" && val[len(val)-1] == val[0] {
			rep += q
		}
		pairs = append(pairs, span{vs, ve, rep})
	}
	return pairs, literals, next
}

// Mask replaces the secrets in text and returns the result with the number of replacements.
// Text that contains none comes back unchanged. The rules are deliberately on the cautious side:
// a wrongly hidden value costs a question, a leaked one costs much more. The order is: secrets
// by shape (whole text), then the value of every secret-looking key, whatever the value looks like,
// with every literal in it (mask_text.go).
func Mask(text string) (string, int) { return mask(text, "") }

// MaskSource is Mask for the file at path in a repository. In a program source an unquoted value
// is code: in "token: str, repo: str" or "self.token = token" is no secret, and a mask there leaves
// a text that no longer parses. See maskCode.
func MaskSource(path, text string) (string, int) { return mask(text, sourceExt(path)) }

// mask is Mask for a program source with the file extension ext, or for any other text ("").
func mask(text, ext string) (string, int) {
	n := 0
	// shape-based rules over the whole text (a PEM block spans lines)
	for _, r := range valueRules {
		if r.re == keyTail && !hasKeyEnd(text) {
			continue
		}
		if ext != "" && r.re == passwordPair {
			continue // maskCode finds the same pairs and tells code from text
		}
		text = r.re.ReplaceAllStringFunc(text, func(m string) string {
			if r.group == 0 {
				n++
				return marker(r.rule)
			}
			loc := r.re.FindStringSubmatchIndex(m)
			if len(loc) < 2*r.group+2 || loc[2*r.group] < 0 {
				return m
			}
			secret := m[loc[2*r.group]:loc[2*r.group+1]]
			if r.re == passwordPair { // the bracket of a call stays, for the rules by key
				if secret = strings.TrimRight(secret, "([{"); strings.Trim(secret, `=|\`) == "" || connecting[secret] {
					return m
				}
			}
			if secret == "" || harmlessValue(secret) {
				return m
			}
			n++
			return m[:loc[2*r.group]] + marker(r.rule) + m[loc[2*r.group]+len(secret):]
		})
	}
	// key-based rules, line by line
	lines := strings.Split(text, "\n")
	var open carry // the value of a secret key that goes on in this line
	for i, l := range lines {
		if ext != "" {
			lines[i], open = maskCode(l, ext, open, &n)
			continue
		}
		var before []span
		before, open = open.text(l)
		spans, next := secretSpans(l, nil)
		if next.lines > 0 {
			open = next
		}
		if len(before) > 0 {
			spans = append(before, spans...)
			sort.SliceStable(spans, func(i, j int) bool { return spans[i].from < spans[j].from })
		}
		if !strings.ContainsAny(l, "=:") {
			lines[i] = replaceSpans(l, spans, &n)
			continue
		}
		if m := keyLine.FindStringSubmatch(l); m != nil && secretKey(m[3]) && !harmlessValue(m[6]) && (strings.IndexAny(m[6], `"'`) != 0 || strings.TrimSpace(m[5]) == ":=") {
			scheme := ""
			rest := m[6]
			if f := strings.Fields(rest); len(f) > 1 && authSchemes[strings.ToLower(f[0])] {
				scheme = f[0] + " "
				rest = strings.TrimSpace(strings.TrimPrefix(strings.TrimSpace(rest), f[0]))
			}
			if !harmlessValue(rest) {
				lines[i] = m[1] + m[2] + m[3] + m[4] + m[5] + scheme + marker("secret_key")
				if strings.HasSuffix(l, "\r") {
					lines[i] += "\r"
				}
				n++
				continue
			}
		}
		lines[i] = replaceSpans(l, spans, &n)
	}
	return strings.Join(lines, "\n"), n
}

// PrivateKeyMarker stands for a private key, or for one line of it (MaskKeyBlocks).
var PrivateKeyMarker = marker("private_key")

// MaskKeyBlocks replaces private keys line by line, so the text keeps its number of lines and its
// line ends. It returns the text and the number of keys.
func MaskKeyBlocks(text string) (string, int) {
	n := 0
	byLine := func(m string) string {
		n++
		lines := strings.Split(m, "\n")
		for i, l := range lines {
			switch {
			case i > 0 && i == len(lines)-1 && l == "": // the line break at the end of the text
			case strings.HasSuffix(l, "\r"):
				lines[i] = PrivateKeyMarker + "\r"
			default:
				lines[i] = PrivateKeyMarker
			}
		}
		return strings.Join(lines, "\n")
	}
	text = PrivateKey.ReplaceAllStringFunc(text, byLine)
	if hasKeyEnd(text) {
		text = keyTail.ReplaceAllStringFunc(text, byLine)
	}
	return text, n
}

// hasKeyEnd is a quick look for a line that keyTail can end with.
func hasKeyEnd(text string) bool {
	return strings.Contains(text, "---- END ") || strings.Contains(text, "-----END ") || strings.Contains(text, "Private-")
}

// MaskLines is Mask for a text that is shown with line numbers: line n of the result is line n of
// the text.
func MaskLines(text string) (string, int) {
	text, keys := MaskKeyBlocks(text)
	text, n := Mask(text)
	return text, keys + n
}

// MaskLinesSource is MaskLines for the file at path in a repository (MaskSource).
func MaskLinesSource(path, text string) (string, int) {
	text, keys := MaskKeyBlocks(text)
	text, n := MaskSource(path, text)
	return text, keys + n
}
