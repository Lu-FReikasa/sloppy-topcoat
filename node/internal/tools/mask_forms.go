package tools

import (
	"regexp"
	"sort"
	"strings"
)

// The places other than "name = value" where the literals of a line belong to a secret name: the
// argument behind the name, a comparison that starts with the literal, a member of the value.

var (
	// plainName is a string that is a name, also an option of a command.
	plainName = regexp.MustCompile(`^-{0,2}[A-Za-z_][\w.\-]*$`)
	// valueArgument is the name in front of an argument that can hold the value.
	valueArgument = regexp.MustCompile(`^\s*(?:default|value|val|fallback|(\w+))\s*(?:=|:)(?:[^=]|$)`)
	// message is a call that gets a text for a person behind a name, and prose is such a text.
	message   = regexp.MustCompile(`(?:^|[^A-Za-z])(?:t|(?i:\w*(?:error|exception|warning))|panic|fatalf?|errorf?|warn|info|debug|log)$`)
	prose     = regexp.MustCompile(`^\s*(?i:[bruf]{0,2})["'](?:[^\s"']*[A-Za-z][^\s"']*\s+)`)
	sentences = regexp.MustCompile(prose.String() + `(?:[^\s"']*[A-Za-z][^\s"']*\s+){3}`) // of five words and more
	noCall    = regexp.MustCompile(`(?:^|\W)(?:if|elif|for|while|in|and|or|not|return|switch|catch|with|assert)$`)

	comparedWith = regexp.MustCompile(`^\s*(?:===?|!==?)\s*([A-Za-z_][\w.]*)`)
	memberOf     = regexp.MustCompile(`(?:(\b[A-Za-z_][\w.]*)|\[\s*["']([\w.\-]+)["']\s*\])(?:\[[^\[\]]*\]|(?:\.(?:\w+_)?(?i:lower|upper|strip|trim|trimspace|casefold|lowercase|uppercase|value|text|string|tostring|str|decode|encode|expose|reveal|unwrap|tolowercase|touppercase|to_string|as_str))\([^()"']*\)|\.\w+){1,8}\s*(?:[+?|&]{1,2}=|!==?|===?|:=|=)`)
	amongOf      = regexp.MustCompile(`\b([A-Za-z_][\w.]*)\s+(?:not\s+)?in\s*[(\[{]`)

	// hasName is a quick look for the forms of valueParts in a line of text.
	hasName = regexp.MustCompile(`["'][\w.\-]+["']\s*[,\]]|["']\s*[=!]==?\s*\w|[)\]]\s*[+?|&!:=]*=|\bin\s*[(\[{]`)

	// leading is an operator at the start of a line, or a call of the value's member.
	leading  = regexp.MustCompile(`^\s*(?:\?\?|\|\||&&|\+|\?(?:[^?.]|$)|\??\.\w+(?:::<[^>]*>)?\()`)
	asks     = regexp.MustCompile(`^\s*\?(?:[^?.]|$)`)
	answers  = regexp.MustCompile(`^\s*:(?:[^:]|$)`)
	newBlock = regexp.MustCompile(`[{;]|=>|\blambda\b|\bfunc(?:tion)?\b|:\s*$|^\s*<`)
	mixed    = regexp.MustCompile(`^\S*(?:[A-Za-z]\S*\d|\d\S*[A-Za-z])\S*$`)

	// wordLine is a line with one name and one plain word, as in a configuration that is written in a
	// string over several lines.
	wordLine = regexp.MustCompile(`^(\s*(?:-\s+)?(?:(?:export|ENV|ARG|set)\s+)?)([A-Za-z_][\w.\-]*)(:[ \t]+|=)([a-z][a-z_\-]*)(\s*)$`)
	// typeWord is a word that stands for a type or a value of the language.
	typeWord = regexp.MustCompile(`^(?:str|string|bytes?|u?int|float|bool|boolean|number|object|any|unknown|never|void|dict|list|tuple|set|type|date|datetime|char|error|none|nil|true|false|undefined|self|this)$`)
)

// valueParts returns the parts of the code line[:end] whose literals belong to a secret name, in
// order, and the value that goes on in the next line.
func valueParts(line string, end int, lits []literal) ([]span, carry) {
	parts := tupleParts(line, end, lits)
	named, next := arguments(line, end, lits)
	parts = append(parts, named...)
	for _, l := range lits {
		if l.comment || l.end > end {
			continue
		}
		if m := comparedWith.FindStringSubmatch(line[l.end:min(end, l.end+maxCodeWord)]); m != nil && secretKey(m[1]) {
			parts = append(parts, span{from: l.start, to: l.end})
		}
	}
	for _, re := range []*regexp.Regexp{memberOf, amongOf} {
		for pos := 0; pos < end; {
			m := re.FindStringSubmatchIndex(line[pos:end])
			if m == nil {
				break
			}
			at := 2
			if m[at] < 0 {
				at = 4
			}
			name, from := line[pos+m[at]:pos+m[at+1]], pos+m[1]
			pos += m[at+1]
			if re == amongOf {
				from-- // the bracket is a part of it
			}
			if !secretKey(name) || insideLiteral(lits, from-1) || strings.HasPrefix(line[from:end], ">") {
				continue
			}
			rest := lits[sort.Search(len(lits), func(i int) bool { return lits[i].start >= from }):]
			to, more := expressionEnd(line, from, comparedEnd(line, from, end, rest), rest, 0)
			parts = append(parts, span{from: from, to: to})
			if to == end && more.lines > 0 {
				next = more
			}
			pos = max(pos, to)
		}
	}
	return joinParts(parts), next
}

// arguments returns the arguments that stand behind the name of a secret: set("PASSWORD", "x"), also
// behind an option in a list: ["--password", "x"].
func arguments(line string, end int, lits []literal) ([]span, carry) {
	names := false
	for _, l := range lits {
		names = names || isName(line, l, end)
	}
	if !names {
		return nil, carry{}
	}
	var parts []span
	var stack []bool // the open brackets: is it a call
	var opened []int
	next := 0
	from, depth := -1, 0 // the argument that is read, and its brackets
	callee := 0          // the end of the name of the function that gets the argument
	done := func(to int) {
		m := valueArgument.FindStringSubmatchIndex(line[from:to])
		text := line[from:to]
		if (m == nil || m[2] < 0) && !optionStart(text) && !sentences.MatchString(text) && (!prose.MatchString(text) || !message.MatchString(line[max(0, callee-40):callee])) {
			parts = append(parts, span{from: from, to: to})
		}
		from = -1
	}
	for i := 0; i < end; i++ {
		for next < len(lits) && lits[next].start < i {
			next++
		}
		if next < len(lits) && lits[next].start == i {
			l := lits[next]
			i = l.end - 1
			if from >= 0 || !isName(line, l, end) {
				continue
			}
			before := strings.TrimRight(line[:l.start], " \t")
			call := len(stack) == 0 || stack[len(stack)-1]
			if !call && line[l.start+1] != '-' || len(before) > 0 && len(stack) > 0 && strings.IndexByte("([,", before[len(before)-1]) < 0 ||
				len(stack) == 0 && before != "" {
				continue
			}
			if comma := len(line[l.end:end]) - len(strings.TrimLeft(line[l.end:end], " \t")); l.end+comma < end && line[l.end+comma] == ',' && len(stack) > 0 {
				i = l.end + comma
				from, depth, callee = i+1, len(stack), opened[len(opened)-1]
			}
			continue
		}
		switch line[i] {
		case '(', '[', '{':
			opened = append(opened, i)
			stack = append(stack, line[i] == '(' && i > 0 && (word.MatchString(line[i-1:i]) || strings.IndexByte(")]>!", line[i-1]) >= 0) && !noCall.MatchString(line[max(0, i-8):i]))
		case ')', ']', '}':
			if from >= 0 && depth == len(stack) {
				done(i)
			}
			if len(stack) > 0 {
				stack, opened = stack[:len(stack)-1], opened[:len(opened)-1]
			}
		case ',':
			if from >= 0 && depth == len(stack) {
				done(i)
			}
		}
	}
	if from < 0 {
		return parts, carry{}
	}
	empty := strings.TrimSpace(line[from:end]) == ""
	_, more := expressionEnd(line, from, end, lits[next:], 0)
	done(end)
	if empty {
		more.literal = true
	}
	return parts, more
}

// isName says that a string is the name of a secret.
func isName(line string, l literal, end int) bool {
	if l.comment || l.open || l.format || l.end > end || l.end-l.start > 100 {
		return false
	}
	text := line[l.start+1 : l.end-1]
	return plainName.MatchString(text) && secretKey(text)
}

// optionStart says that an argument is the next option of a command, not a value.
func optionStart(text string) bool {
	at := literalStart.FindStringIndex(text)
	return at != nil && strings.HasPrefix(text[at[1]:], "-")
}

// joinParts sorts parts and joins those that overlap.
func joinParts(parts []span) []span {
	if len(parts) < 2 {
		return parts
	}
	sort.Slice(parts, func(i, j int) bool { return parts[i].from < parts[j].from })
	out := parts[:1]
	for _, p := range parts[1:] {
		if last := &out[len(out)-1]; p.from <= last.to {
			last.to = max(last.to, p.to)
		} else {
			out = append(out, p)
		}
	}
	return out
}

// maskWordLine hides the word in a line of a program source that is no code: password: word.
func maskWordLine(line string, n *int) string {
	m := wordLine.FindStringSubmatch(line)
	if m == nil || !secretKey(m[2]) || secretKey(m[4]) || typeWord.MatchString(m[4]) || harmlessValue(m[4]) || strings.Contains(strings.ToLower(m[2]), m[4]) {
		return line
	}
	*n++
	return m[1] + m[2] + m[3] + marker("secret_key") + m[5]
}
