package tools

import (
	"regexp"
	"strings"
	"time"
)

// The line engine of files.search: time stamps of the usual log formats, a time window, several
// terms that must all be in a line, repeats collapsed, and the ids a line carries (a request or a
// session) so that the lines of the same request can be followed in one call ("related").

// lineQuery decides whether one log line is wanted.
type lineQuery struct {
	re       *regexp.Regexp   // the pattern (nil in a related pass)
	all      []*regexp.Regexp // further terms that must all be in the line
	ids      []string         // a related pass: the line holds one of these ids
	since    time.Time
	until    time.Time
	hasSince bool
	hasUntil bool
	// a related pass: only lines within span of one of these times (the matches'). Short ids such
	// as Plex's "#d4f6" are counters that come round again; a request's lines are minutes apart.
	near []time.Time
	span time.Duration
	// level: keep only lines whose level marker is this rank or worse (0: no filter, #530)
	level int
	// levels, when set, counts the lines that match everything but the level, per level
	levels levelCounts
}

// keepLevel counts a line that matched the text and the time by its level and says whether it
// passes the level filter. line is the masked line.
func (q *lineQuery) keepLevel(line string) bool {
	if q.level == levelUnmarked && q.levels == nil {
		return true
	}
	rank := lineLevel(line)
	if q.levels != nil {
		q.levels.add(rank)
	}
	return rank >= q.level
}

// matchText: the terms, never the time (inWindow decides that).
func (q *lineQuery) matchText(line string) bool {
	if q.re != nil && !q.re.MatchString(line) {
		return false
	}
	if len(q.ids) > 0 {
		found := false
		for _, id := range q.ids {
			if strings.Contains(line, id) {
				found = true
				break
			}
		}
		if !found {
			return false
		}
	}
	for _, t := range q.all {
		if !t.MatchString(line) {
			return false
		}
	}
	return true
}

// inWindow: a line whose time is unknown (none seen yet in the file) is kept.
func (q *lineQuery) inWindow(t time.Time, known bool) bool {
	if !known {
		return true
	}
	if q.hasSince && t.Before(q.since) {
		return false
	}
	if q.hasUntil && t.After(q.until) {
		return false
	}
	if len(q.near) > 0 {
		for _, n := range q.near {
			if d := t.Sub(n); d <= q.span && d >= -q.span {
				return true
			}
		}
		return false
	}
	return true
}

func (q *lineQuery) timed() bool { return q.hasSince || q.hasUntil || len(q.near) > 0 }

var (
	// Plex and many C++ servers: "Dec 01, 2026 18:12:48.322"
	stampMonth = regexp.MustCompile(`^([A-Z][a-z]{2} \d{2}, \d{4} \d{2}:\d{2}:\d{2})`)
	// ISO-like at the start, optionally in brackets, with an optional zone:
	// "[2026-12-04 10:33:38.908 +01:00]", "2026-12-04T09:33:38Z", "2026-12-04 10:33:38,123"
	// A zone after a space must have its colon ("+01:00"): "... 10:33:38 -1234 bytes" has none.
	stampISO = regexp.MustCompile(`^\[?(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})(?:[.,]\d+)?(?:(Z|[+-]\d{2}:?\d{2})\b|\s*([+-]\d{2}:\d{2})\b)?`)
	// a stamp and a thread or level bracket, for telling repeats apart from new lines
	leadStamp = regexp.MustCompile(`^(?:\[[^\]]*\]|[A-Z][a-z]{2} \d{2}, \d{4} [\d:.]+|\d{4}-\d{2}-\d{2}[T ][\d:.,]+\S*)\s*`)
	digitRun  = regexp.MustCompile(`\d+`)
	// the ids a log line carries for one request or session: Plex "Req#d4f6" and "#d4f6",
	// session=..., and UUIDs (transcode sessions, Jellyfin play sessions)
	idPatterns = []*regexp.Regexp{
		regexp.MustCompile(`#[0-9a-f]{3,6}\b`),
		regexp.MustCompile(`session=([A-Za-z0-9_-]{8,64})`),
		regexp.MustCompile(`\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b`),
	}
)

// lineTime reads the time stamp at the start of a log line. A stamp without a zone is local time
// of the node (a container node gets the host's zone through TZ).
func lineTime(line string) (time.Time, bool) {
	if m := stampMonth.FindStringSubmatch(line); m != nil {
		if t, err := time.ParseInLocation("Jan 02, 2006 15:04:05", m[1], time.Local); err == nil {
			return t, true
		}
	}
	if m := stampISO.FindStringSubmatch(line); m != nil {
		s := m[1] + " " + m[2]
		if z := m[3] + m[4]; z != "" {
			if z != "Z" && !strings.Contains(z, ":") {
				z = z[:3] + ":" + z[3:]
			}
			if z == "Z" {
				z = "+00:00"
			}
			if t, err := time.Parse("2006-01-02 15:04:05-07:00", s+z); err == nil {
				return t, true
			}
		}
		if t, err := time.ParseInLocation("2006-01-02 15:04:05", s, time.Local); err == nil {
			return t, true
		}
	}
	return time.Time{}, false
}

// repeatKey is a line without its stamp and with its numbers blurred: two lines with the same key
// say the same thing (a byte count, a port, a time apart) and are shown once with a count.
func repeatKey(line string) string {
	return digitRun.ReplaceAllString(leadStamp.ReplaceAllString(line, ""), "#")
}

// lineIDs are the request and session ids in a line, as literal texts to look for.
func lineIDs(line string) []string {
	var out []string
	for _, re := range idPatterns {
		for _, m := range re.FindAllStringSubmatch(line, 4) {
			id := m[0]
			if len(m) > 1 && m[1] != "" {
				id = m[1]
			}
			out = append(out, id)
		}
	}
	return out
}

// idSet keeps ids in the order they were found, at most max of them.
type idSet struct {
	seen  map[string]bool
	order []string
	max   int
}

func newIDSet(max int) *idSet { return &idSet{seen: map[string]bool{}, max: max} }

func (s *idSet) add(ids ...string) {
	for _, id := range ids {
		if len(s.order) >= s.max {
			return
		}
		if !s.seen[id] {
			s.seen[id] = true
			s.order = append(s.order, id)
		}
	}
}
