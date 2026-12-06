package tools

import (
	"regexp"
	"strings"
)

// Log levels for the `level` filter of files.search and logs.search (#530). A question about errors
// started in the noise: a Jellyfin log of one day held 211 `[ERR]` lines under 3957 `[WRN]` lines of
// one plug-in, and a text search for "error" also hit the warnings that mention the word. The level
// is read from the marker a line carries where the usual formats put it, never from a word in the
// message itself:
//
//   - a bracket: `[ERR]`, `[WRN]`, `[FTL]` (Serilog: Jellyfin, Sonarr, …), `[error]`, `[WARNING]`
//   - a key: `level=error`, `lvl=eror`, `severity: WARNING`, JSON `"level":"warn"`
//   - an upper-case word near the start: `ERROR - …` (Plex), `… - WARNING - …` (Python logging)
//
// A line without a marker has no level ("unmarked"): a stack trace line under an `[ERR]` line is
// one, and a level filter leaves it out (context lines show it).

// levelUnmarked … levelCritical rank the levels; a filter keeps its level and every worse one.
const (
	levelUnmarked = iota
	levelDebug
	levelInfo
	levelWarning
	levelError
	levelCritical
)

// levelNames are the names in the answers' `levels` counts, by rank.
var levelNames = [...]string{"unmarked", "debug", "info", "warning", "error", "critical"}

// levelFilters are the values the `level` input takes, mildest first.
var levelFilters = []string{"warning", "error", "critical"}

// levelWords maps a marker (lower case) to its rank.
var levelWords = map[string]int{
	"trace": levelDebug, "trc": levelDebug, "vrb": levelDebug, "verbose": levelDebug,
	"debug": levelDebug, "dbg": levelDebug, "dbug": levelDebug,
	"info": levelInfo, "inf": levelInfo, "information": levelInfo, "notice": levelInfo,
	"warn": levelWarning, "wrn": levelWarning, "warning": levelWarning,
	"err": levelError, "error": levelError, "eror": levelError,
	"crit": levelCritical, "crt": levelCritical, "critical": levelCritical, "fatal": levelCritical,
	"ftl": levelCritical, "emerg": levelCritical, "alert": levelCritical, "panic": levelCritical,
}

// levelHead is how far into a line a bracket or an upper-case word is looked for: the level stands
// near the start (after a time stamp, a thread id and maybe a logger name), a word further on is
// part of the message ("… failed: ERROR 5 from the drive").
const levelHead = 160

var (
	levelBracket = regexp.MustCompile(`(?i)\[\s*(trace|trc|vrb|verbose|debug|dbg|dbug|info|inf|information|notice|warn|wrn|warning|err|error|eror|crit|crt|critical|fatal|ftl|emerg|alert|panic)\s*\]`)
	levelKey     = regexp.MustCompile(`(?i)\b(?:level|lvl|loglevel|severity)"?\s*[=:]\s*"?(trace|trc|vrb|verbose|debug|dbg|dbug|info|inf|information|notice|warn|wrn|warning|err|error|eror|crit|crt|critical|fatal|ftl|emerg|alert|panic)\b`)
	levelUpper   = regexp.MustCompile(`(?:^|[\s\]|:-])(TRACE|VERBOSE|DEBUG|DBG|INFO|INF|NOTICE|WARN|WRN|WARNING|ERR|ERROR|EROR|CRIT|CRITICAL|FATAL|FTL|EMERG|ALERT|PANIC)(?:$|[\s\[|:-])`)
)

// lineLevel is the rank of the level marker of a log line, levelUnmarked when it has none. A key
// counts anywhere in the line (JSON puts it anywhere); a bracket or a bare upper-case word only in
// the line's head, and the leftmost of those wins.
func lineLevel(line string) int {
	head := line
	if len(head) > levelHead {
		head = head[:levelHead]
	}
	best, at := levelUnmarked, len(head)+1
	if m := levelBracket.FindStringSubmatchIndex(head); m != nil {
		best, at = levelWords[strings.ToLower(head[m[2]:m[3]])], m[0]
	}
	if m := levelUpper.FindStringSubmatchIndex(head); m != nil && m[2] < at {
		best = levelWords[strings.ToLower(head[m[2]:m[3]])]
	}
	if best != levelUnmarked {
		return best
	}
	if m := levelKey.FindStringSubmatchIndex(line); m != nil {
		return levelWords[strings.ToLower(line[m[2]:m[3]])]
	}
	return levelUnmarked
}

// parseLevel reads the `level` input: "" is no filter (0), otherwise the lowest rank kept.
func parseLevel(s string) (int, error) {
	switch strings.ToLower(strings.TrimSpace(s)) {
	case "":
		return levelUnmarked, nil
	case "warning", "warn":
		return levelWarning, nil
	case "error", "err":
		return levelError, nil
	case "critical", "crit", "fatal":
		return levelCritical, nil
	}
	return 0, inputErr("level must be %s (that level and worse)", strings.Join(levelFilters, ", "))
}

// levelSchema is the `level` property of the search schemas.
const levelSchema = `"level":{"type":"string","enum":["warning","error","critical"],"description":"only lines whose level marker ([ERR], ERROR, level=error, …) is this level or worse: error also keeps critical/fatal, warning keeps errors too; lines without a marker (stack traces) are left out. The answer counts the lines per level (levels) either way. With a level the pattern may be left out"}`

// levelCounts are the answers' `levels`: per level name, the lines that matched everything but the
// level filter.
type levelCounts map[string]int

func (c levelCounts) add(rank int) { c[levelNames[rank]]++ }

// levelNote explains a level search that found nothing although lines matched the rest: none of
// them carried a marker of that level.
func levelNote(level int, kept int, counts levelCounts) string {
	if level == levelUnmarked || kept > 0 {
		return ""
	}
	total := 0
	for _, n := range counts {
		total += n
	}
	if total == 0 {
		return ""
	}
	if counts["unmarked"] == total {
		return "no line here carries a level marker this filter knows ([ERR], ERROR, level=error, …): search with a pattern instead"
	}
	return "no line of this level or worse; levels counts the lines of the other levels"
}
