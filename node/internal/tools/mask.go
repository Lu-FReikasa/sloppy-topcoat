// Package tools holds the read-only capabilities of a tool node (E2-04, D4, D15): what the
// assistant may look at on a server — containers, their logs, systemd units, the journal, disks,
// compose projects — and nothing else. There is no shell here: every capability is a fixed
// operation with a schema-checked input, and everything that leaves the machine has gone through
// the masking of this file and the size limits of limits.go.
package tools

import (
	"regexp"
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
}

// keyLine matches "key = value", "key: value" and "- key=value" at the start of a line (.env files,
// compose environment sections). The whole rest of the line is the value, so a password with
// spaces goes away completely. Quoted values are left to maskInline, which keeps the quotes and
// whatever follows them (the comma in pretty-printed JSON).
var keyLine = regexp.MustCompile(`^(\s*(?:-\s+)?(?:export\s+)?)("?)([A-Za-z0-9_.\-]+)("?)(\s*[=:]\s*)(.*)$`)

// inlineKey finds key=, key: and "key": anywhere in a line: prefix, opening quote, key, closing
// quote, separator. inlineValue is the value behind it: a quoted string, a backslash-escaped one
// (JSON inside a log line) or a run up to whitespace, quote, ';' or '&' (connection strings, URL
// queries). They are two patterns so that only the value of a secret key is read: a very long line
// full of pairs (minified code) takes time in step with its length.
var (
	inlineKey   = regexp.MustCompile(`(^|[^A-Za-z0-9_.\-])(\\*["']?)([A-Za-z0-9_.\-]+)(\\*["']?)(\s*[=:]\s*)`)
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

// maskInline masks the values of secret keys anywhere in one line. A pair whose key is no secret
// is not skipped as a whole: its value may hold more pairs (a JSON document inside a log field).
func maskInline(line string, n *int) string { return maskPairs(line, nil, n) }

// maskPairs is maskInline. A pair is kept when keep says so of the line from its separator on.
func maskPairs(line string, keep func(rest string) bool, n *int) string {
	var b strings.Builder
	last, pos := 0, 0
	for pos < len(line) {
		m := inlineKey.FindStringSubmatchIndex(line[pos:])
		if m == nil {
			break
		}
		key := line[pos+m[6] : pos+m[7]]
		sep := pos + m[10]
		pos += m[1] // behind the separator
		if !secretKey(key) || keep != nil && keep(line[sep:]) {
			continue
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
		b.WriteString(line[last:vs])
		b.WriteString(rep)
		last = ve
		*n++
	}
	if last == 0 {
		return line
	}
	b.WriteString(line[last:])
	return b.String()
}

// Mask replaces the secrets in text and returns the result with the number of replacements.
// Text that contains none comes back unchanged. The rules are deliberately on the cautious side:
// a wrongly hidden value costs a question, a leaked one costs much more. The order is: secrets
// by shape (whole text), then the value of every secret-looking key, whatever the value looks like.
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
			if secret == "" || harmlessValue(secret) {
				return m
			}
			n++
			return m[:loc[2*r.group]] + marker(r.rule) + m[loc[2*r.group+1]:]
		})
	}
	// key-based rules, line by line
	lines := strings.Split(text, "\n")
	for i, l := range lines {
		if ext != "" {
			lines[i] = maskCode(l, ext, &n)
			continue
		}
		if m := keyLine.FindStringSubmatch(l); m != nil && secretKey(m[3]) && !harmlessValue(m[6]) && !strings.HasPrefix(strings.TrimSpace(m[6]), "\"") && !strings.HasPrefix(strings.TrimSpace(m[6]), "'") {
			scheme := ""
			rest := m[6]
			if f := strings.Fields(rest); len(f) > 1 && authSchemes[strings.ToLower(f[0])] {
				scheme = f[0] + " "
				rest = strings.TrimSpace(strings.TrimPrefix(strings.TrimSpace(rest), f[0]))
			}
			if !harmlessValue(rest) {
				lines[i] = m[1] + m[2] + m[3] + m[4] + m[5] + scheme + marker("secret_key")
				n++
				continue
			}
		}
		if strings.ContainsAny(l, "=:") {
			lines[i] = maskInline(l, &n)
		}
	}
	return strings.Join(lines, "\n"), n
}

// PrivateKeyMarker stands for a private key, or for one line of it (MaskKeyBlocks).
var PrivateKeyMarker = marker("private_key")

// MaskKeyBlocks replaces private keys line by line, so the text keeps its number of lines and its
// line ends. It returns the text and the number of keys.
func MaskKeyBlocks(text string) (string, int) {
	n := 0
	text = PrivateKey.ReplaceAllStringFunc(text, func(m string) string {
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
	})
	return text, n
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
