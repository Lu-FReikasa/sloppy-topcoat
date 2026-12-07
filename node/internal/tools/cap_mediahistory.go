package tools

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"time"
	"unicode"
	"unicode/utf8"

	"topcoat/node/internal/providers/capability"
)

// media.history (#400): the play history and the playback settings of accounts from the SQLite
// databases of Plex and Jellyfin, with FIXED queries. There is no free SQL: Jellyfin's database
// holds device access tokens and API keys, Plex's the accounts' password hashes, and a generic
// SELECT would hand them out. Every query selects only columns of a positive list, and only those
// the database actually has (the schemas move between server versions); the caller's values go
// in as quoted literals the node builds itself. User and device names are kept (the maintainer's
// rule: they matter for troubleshooting); every text still runs through Mask.
//
// UNVERIFIED on real hardware: the table and column names follow the servers' public schemas as
// far as known; a database of another version answers with what it has, or names what is missing.

// SQLiteRunner runs one read-only query on a database file and returns sqlite3's -json output.
// immutable opens the file without its write-ahead log (the fallback for a read-only folder).
type SQLiteRunner interface {
	Query(ctx context.Context, db string, immutable bool, sql string) ([]byte, error)
}

const (
	mediaHistoryTimeout   = 20 * time.Second
	mediaHistoryMaxOutput = 4 << 20
	mediaHistoryLimit     = 50
	mediaHistoryMaxLimit  = 200
)

// SQLite3 runs the sqlite3 shell of the tools image (apk add sqlite): read-only, the file opened as
// a URI with mode=ro, one fixed statement, JSON out. sqlite3 is a dependency of the image, not of
// the node binary.
type SQLite3 struct {
	// Path is the sqlite3 binary (from exec.LookPath at start).
	Path string
}

// Query implements SQLiteRunner.
func (s SQLite3) Query(ctx context.Context, db string, immutable bool, sql string) ([]byte, error) {
	ctx, cancel := context.WithTimeout(ctx, mediaHistoryTimeout)
	defer cancel()
	uri := "file:" + sqliteURIPath(db) + "?mode=ro"
	if immutable {
		uri += "&immutable=1"
	}
	// -readonly and mode=ro twice over; -safe refuses ATTACH, extensions and file functions;
	// -nofollow refuses a database that became a link after the path checks (SQLite itself never
	// follows a linked -wal or -shm). .timeout waits for the server's own writes to finish.
	cmd := exec.CommandContext(ctx, s.Path, "-readonly", "-safe", "-nofollow", "-bail", "-json", "-cmd", ".timeout 5000", uri, sql) //nolint:gosec // a fixed binary; db comes from the node's config, sql from fixed text
	cmd.Env = []string{"LC_ALL=C", "PATH=/usr/sbin:/usr/bin:/sbin:/bin", "HOME=/nonexistent"}
	cmd.Stdin = nil
	out := &cappedBuffer{max: mediaHistoryMaxOutput}
	errb := &cappedBuffer{max: 4 << 10}
	cmd.Stdout, cmd.Stderr = out, errb
	if err := cmd.Run(); err != nil {
		if errors.Is(ctx.Err(), context.DeadlineExceeded) {
			return nil, fmt.Errorf("the database did not answer in %s", mediaHistoryTimeout)
		}
		msg := strings.TrimSpace(errb.buf.String())
		if msg == "" {
			msg = err.Error()
		}
		return nil, errors.New(probeErrLine(msg))
	}
	if out.truncated {
		return nil, fmt.Errorf("the answer is larger than %d bytes", mediaHistoryMaxOutput)
	}
	return out.buf.Bytes(), nil
}

// sqliteURIPath escapes what a file: URI would read as its query, fragment or an escape. The
// configured path may hold none of them, but the resolved one (through a link) might.
func sqliteURIPath(p string) string {
	return strings.NewReplacer("%", "%25", "?", "%3f", "#", "%23").Replace(p)
}

// walWithoutShm says whether db is a WAL database whose -wal or -shm file is missing (the server is
// not running). A read-only connection would then CREATE them in the server's folder (owned by
// the node's account, which can keep the server from opening its own database later) when the
// folder is writable, or fail when it is not. Such a database is opened as unchanging instead.
func walWithoutShm(db string) bool {
	f, err := os.Open(db) //nolint:gosec // the path passed mediaDBFile
	if err != nil {
		return false
	}
	defer f.Close() //nolint:errcheck // read only
	var h [20]byte
	if _, err := io.ReadFull(f, h[:]); err != nil || string(h[:16]) != "SQLite format 3\x00" || h[18] != 2 || h[19] != 2 {
		return false
	}
	for _, sfx := range []string{"-wal", "-shm"} {
		if _, err := os.Lstat(db + sfx); err != nil {
			return true
		}
	}
	return false
}

// cutText cuts s to at most n bytes without splitting a character.
func cutText(s string, n int) string {
	if len(s) <= n {
		return s
	}
	for n > 0 && !utf8.RuneStart(s[n]) {
		n--
	}
	return s[:n] + "…"
}

// a column of the positive list: its name in the database and in the answer
type mhCol struct{ db, as string }

// mhKind is one fixed query: a table, the columns it may show, and how to filter it.
type mhKind struct {
	table string
	cols  []mhCol
	// required columns: without them the query makes no sense on this database
	need []string
	// joined tables (left joins), each with the columns it may show
	joins []mhJoin
	// columns for the filters (empty = the filter is not offered for this kind)
	text, account, when, order string
	// when holds unix seconds (Plex) or a text date (Jellyfin)
	whenUnix bool
}

type mhJoin struct {
	table, alias, on string
	cols             []mhCol
}

var mediaKinds = map[string]map[string]mhKind{
	"plex": {
		"views": {table: "metadata_item_views", need: []string{"viewed_at", "title"},
			cols: []mhCol{{"viewed_at", "viewed_at"}, {"grandparent_title", "show"}, {"parent_index", "season"},
				{"index", "episode"}, {"title", "title"}, {"metadata_type", "type"}},
			joins: []mhJoin{
				{table: "accounts", alias: "a", on: "a.id = t.account_id", cols: []mhCol{{"name", "account"}}},
				{table: "devices", alias: "d", on: "d.id = t.device_id", cols: []mhCol{{"name", "device"}, {"platform", "platform"}}},
			},
			text: "title|grandparent_title", account: "a.name", when: "viewed_at", order: "viewed_at", whenUnix: true},
		"accounts": {table: "accounts", need: []string{"name"},
			cols: []mhCol{{"name", "account"}, {"default_audio_language", "audio_language"}, {"default_subtitle_language", "subtitle_language"},
				{"auto_select_audio", "auto_select_audio"}, {"auto_select_subtitle", "auto_select_subtitle"}, {"created_at", "created_at"}},
			account: "t.name", order: "name"},
		"devices": {table: "devices", need: []string{"name"},
			cols: []mhCol{{"name", "device"}, {"platform", "platform"}, {"created_at", "created_at"}, {"updated_at", "last_seen"}},
			text: "name|platform", when: "updated_at", order: "updated_at", whenUnix: true},
	},
	"jellyfin": {
		"activity": {table: "ActivityLogs", need: []string{"DateCreated", "Name"},
			cols: []mhCol{{"DateCreated", "time"}, {"Type", "type"}, {"Name", "name"}, {"ShortOverview", "short_overview"},
				{"Overview", "overview"}, {"LogSeverity", "severity"}},
			joins: []mhJoin{{table: "Users", alias: "u", on: "u.Id = t.UserId", cols: []mhCol{{"Username", "user"}}}},
			text:  "Name|Overview|ShortOverview", account: "u.Username", when: "DateCreated", order: "DateCreated"},
		"users": {table: "Users", need: []string{"Username"},
			cols: []mhCol{{"Username", "user"}, {"SubtitleMode", "subtitle_mode"}, {"SubtitleLanguagePreference", "subtitle_language"},
				{"AudioLanguagePreference", "audio_language"}, {"PlayDefaultAudioTrack", "play_default_audio_track"},
				{"RememberAudioSelections", "remember_audio"}, {"RememberSubtitleSelections", "remember_subtitles"},
				{"EnableNextEpisodeAutoPlay", "next_episode_autoplay"}, {"RemoteClientBitrateLimit", "remote_bitrate_limit"},
				{"MaxActiveSessions", "max_active_sessions"}, {"LastActivityDate", "last_activity"}, {"LastLoginDate", "last_login"}},
			account: "t.Username", order: "Username"},
	},
}

// plexTypes names Plex's metadata_type numbers.
var plexTypes = map[string]string{"1": "movie", "2": "show", "3": "season", "4": "episode", "8": "artist", "9": "album", "10": "track", "12": "clip"}

// sqlText is a string literal for SQLite: quotes doubled, nothing else is special inside one.
func sqlText(s string) string { return "'" + strings.ReplaceAll(s, "'", "''") + "'" }

// sqlIdent quotes a column or table name of the positive list.
func sqlIdent(s string) string { return `"` + s + `"` }

// likeText is a LIKE pattern for "contains s", with \ as the escape character.
func likeText(s string) string {
	r := strings.NewReplacer(`\`, `\\`, `%`, `\%`, `_`, `\_`)
	return sqlText("%"+r.Replace(s)+"%") + ` ESCAPE '\'`
}

// plainText refuses control characters in a filter value (they have no place in a title or a name).
func plainText(field, s string) error {
	if len(s) > 100 {
		return inputErr("%s is longer than 100 characters", field)
	}
	for _, r := range s {
		if unicode.IsControl(r) {
			return inputErr("%s holds a control character", field)
		}
	}
	return nil
}

func (o Options) mediaRunner() SQLiteRunner { return o.MediaSQL }

// mediaDBFile checks the configured database file (#755). It is an entry of its own, not a read
// root: files.* never see it or its folder, and media.history reads only this one file with its
// fixed queries. So the path itself must be exact: absolute and clean, no link anywhere in it (a
// link could point the fixed queries at another file), a regular file. sqlite3 opens it read-only
// with -nofollow, which also refuses a link swapped in after this check.
func mediaDBFile(path string) (string, error) {
	if !filepath.IsAbs(path) || filepath.Clean(path) != path {
		return "", errors.New("the path must be absolute and clean")
	}
	real, err := filepath.EvalSymlinks(path)
	if err != nil {
		return "", fmt.Errorf("it cannot be read: %s", fsReason(err))
	}
	if real != path {
		return "", errors.New("the path goes through a link; name the file itself")
	}
	if st, err := os.Lstat(path); err != nil || !st.Mode().IsRegular() {
		return "", errors.New("it is not a regular file")
	}
	return path, nil
}

func mediaHistoryCap(o Options) capability.Capability {
	var sources []string
	for k := range o.MediaDatabases {
		sources = append(sources, k)
	}
	sort.Strings(sources)
	return fn{
		name: "media.history",
		desc: "Play history and playback settings from the databases of the media servers on this host (" + strings.Join(sources, ", ") + "), read-only with fixed queries. " +
			"plex: kind views (who played what on which device and when: account, device, platform, show, season, episode, title, viewed_at), accounts (default audio and subtitle language, auto-select flags), devices (name, platform, last seen). " +
			"jellyfin: kind activity (the activity log: time, user, type, name, overview, severity), users (playback settings: subtitle mode and languages, audio, autoplay, bitrate limit). " +
			"Filters: title (text in a title or name), account (one account or user), since, until, limit (newest first). User and device names are shown; passwords, tokens and keys never. For why a file transcodes: media.probe the file and files.search the server's log.",
		schema: `{"type":"object","additionalProperties":false,"required":["source","kind"],"properties":{` +
			`"source":{"type":"string","enum":["plex","jellyfin"]},` +
			`"kind":{"type":"string","enum":["views","accounts","devices","activity","users"],"description":"plex: views, accounts, devices; jellyfin: activity, users"},` +
			`"title":{"type":"string","maxLength":100,"description":"only rows whose title or name contains this text (case-insensitive)"},` +
			`"account":{"type":"string","maxLength":100,"description":"only this account (Plex) or user (Jellyfin), exact name"},` +
			`"since":{"type":"string","maxLength":40,"description":"how far back: a duration (2h, 3d), today, yesterday, a date or an RFC 3339 time"},` +
			`"until":{"type":"string","maxLength":40,"description":"as since; end of the range (default now)"},` +
			`"limit":{"type":"integer","minimum":1,"maximum":200,"description":"at most this many rows (default 50)"}}}`,
		run: func(ctx context.Context, raw json.RawMessage) (any, error) {
			var in struct {
				Source, Kind, Title, Account, Since, Until string
				Limit                                      int
			}
			if err := decodeInput(raw, &in); err != nil {
				return nil, err
			}
			kinds, ok := mediaKinds[in.Source]
			if !ok {
				return nil, inputErr("source is plex or jellyfin")
			}
			k, ok := kinds[in.Kind]
			if !ok {
				var names []string
				for n := range kinds {
					names = append(names, n)
				}
				sort.Strings(names)
				return nil, inputErr("kind %q is not one of %s for %s", in.Kind, strings.Join(names, ", "), in.Source)
			}
			path, ok := o.MediaDatabases[in.Source]
			if !ok {
				return nil, inputErr("no %s database is configured on this node (config.tools.media_databases has: %s)", in.Source, strings.Join(sources, ", "))
			}
			if err := plainText("title", in.Title); err != nil {
				return nil, err
			}
			if err := plainText("account", in.Account); err != nil {
				return nil, err
			}
			limit := in.Limit
			if limit == 0 {
				limit = mediaHistoryLimit
			}
			if limit < 1 || limit > mediaHistoryMaxLimit {
				return nil, inputErr("limit must be 1 to %d", mediaHistoryMaxLimit)
			}
			since, hasSince, err := parseWhen(in.Since, o.now())
			if err != nil {
				return nil, err
			}
			if in.Title != "" && k.text == "" {
				return nil, inputErr("title is not a filter of %s %s", in.Source, in.Kind)
			}
			if in.Account != "" && k.account == "" {
				return nil, inputErr("account is not a filter of %s %s", in.Source, in.Kind)
			}
			if hasSince && k.when == "" {
				return nil, inputErr("since is not a filter of %s %s", in.Source, in.Kind)
			}
			until, hasUntil, err := parseWhen(in.Until, o.now()) // #754, as the other time-filtered reads
			if err != nil {
				return nil, err
			}
			if hasUntil && k.when == "" {
				return nil, inputErr("until is not a filter of %s %s", in.Source, in.Kind)
			}
			if hasSince && hasUntil && !until.After(since) {
				return nil, inputErr("until must be later than since")
			}
			db, err := mediaDBFile(path)
			if err != nil {
				return nil, fmt.Errorf("the configured %s database: %w", in.Source, err)
			}
			return o.mediaQuery(ctx, db, in.Source, in.Kind, k, mediaFilter{title: in.Title, account: in.Account, since: since, hasSince: hasSince, until: until, hasUntil: hasUntil, limit: limit})
		},
	}
}

type mediaFilter struct {
	title, account     string
	since, until       time.Time
	hasSince, hasUntil bool
	limit              int
}

// mediaQuery asks the database which of the listed columns it has, builds the fixed query from
// them and runs it. A WAL database without its -wal or -shm file is opened as unchanging from the
// start (see walWithoutShm); one the node still cannot open with its write-ahead log is opened
// once more as unchanging. The answer says so either way.
func (o Options) mediaQuery(ctx context.Context, db, source, kind string, k mhKind, f mediaFilter) (map[string]any, error) {
	run := o.mediaRunner()
	immutable := walWithoutShm(db)
	tables := []string{k.table}
	for _, j := range k.joins {
		tables = append(tables, j.table)
	}
	var parts []string
	for _, t := range tables {
		parts = append(parts, "SELECT "+sqlText(t)+" AS t, name FROM pragma_table_info("+sqlText(t)+")")
	}
	colsSQL := strings.Join(parts, " UNION ALL ") + ";"
	body, err := run.Query(ctx, db, immutable, colsSQL)
	if err != nil && !immutable && walProblem(err) {
		immutable = true
		body, err = run.Query(ctx, db, true, colsSQL)
	}
	if err != nil {
		return nil, fmt.Errorf("the %s database cannot be read: %s", source, mediaErr(err))
	}
	have := map[string]map[string]bool{}
	var rows []struct{ T, Name string }
	if len(strings.TrimSpace(string(body))) > 0 {
		if err := json.Unmarshal(body, &rows); err != nil {
			return nil, fmt.Errorf("sqlite3 answered something unexpected: %w", err)
		}
	}
	for _, r := range rows {
		if have[r.T] == nil {
			have[r.T] = map[string]bool{}
		}
		have[r.T][r.Name] = true
	}
	if have[k.table] == nil {
		return nil, inputErr("this %s database has no table %s (another server version?)", source, k.table)
	}
	for _, c := range k.need {
		if !have[k.table][c] {
			return nil, inputErr("this %s database has no column %s.%s (another server version?)", source, k.table, c)
		}
	}
	sql, missing := buildMediaSQL(k, have, f)
	body, err = run.Query(ctx, db, immutable, sql)
	if err != nil {
		return nil, fmt.Errorf("the %s database cannot be read: %s", source, mediaErr(err))
	}
	var out []map[string]any
	if len(strings.TrimSpace(string(body))) > 0 {
		if err := json.Unmarshal(body, &out); err != nil {
			return nil, fmt.Errorf("sqlite3 answered something unexpected: %w", err)
		}
	}
	masked := 0
	for _, row := range out {
		for key, v := range row {
			s, ok := v.(string)
			if !ok {
				continue
			}
			m, n := Mask(s)
			masked += n
			row[key] = cutText(m, 500)
		}
		if source == "plex" && kind == "views" {
			if t, ok := row["type"]; ok && t != nil {
				if name, ok := plexTypes[fmt.Sprint(t)]; ok {
					row["type"] = name
				}
			}
		}
	}
	if out == nil {
		out = []map[string]any{}
	}
	res := map[string]any{"source": source, "kind": kind, "rows": out, "count": len(out), "limit": f.limit, "masked": masked}
	// the resolved window (#753/#754): the model sees what since and until became
	if f.hasSince {
		res["since"] = f.since.UTC().Format(time.RFC3339)
	}
	if f.hasUntil {
		res["until"] = f.until.UTC().Format(time.RFC3339)
	}
	if len(out) == f.limit {
		res["more"] = "possibly: the limit was reached; narrow with since, until, title or account"
	}
	if len(missing) > 0 {
		res["not_in_this_database"] = missing
	}
	if immutable {
		res["note"] = "opened without its write-ahead log (its -wal or -shm file is missing or cannot be opened, e.g. the server is stopped): plays of the last minutes may be missing"
	}
	return res, nil
}

// buildMediaSQL is the fixed query of a kind over the columns the database has. Column and table
// names come only from the positive list; the caller's values only as literals.
func buildMediaSQL(k mhKind, have map[string]map[string]bool, f mediaFilter) (string, []string) {
	var sel, missing []string
	for _, c := range k.cols {
		if !have[k.table][c.db] {
			missing = append(missing, c.as)
			continue
		}
		expr := "t." + sqlIdent(c.db)
		if k.whenUnix && (c.db == k.when || c.db == "created_at" || c.db == "viewed_at") {
			expr = "CASE WHEN typeof(" + expr + ")='integer' THEN datetime(" + expr + ",'unixepoch') ELSE " + expr + " END"
		}
		sel = append(sel, expr+" AS "+sqlIdent(c.as))
	}
	from := sqlIdent(k.table) + " t"
	joined := map[string]bool{}
	for _, j := range k.joins {
		// the join's key columns must exist on both sides, else its columns are missing
		if have[j.table] == nil || !joinable(j, have, k.table) {
			for _, c := range j.cols {
				missing = append(missing, c.as)
			}
			continue
		}
		joined[j.alias] = true
		from += " LEFT JOIN " + sqlIdent(j.table) + " " + j.alias + " ON " + j.on
		for _, c := range j.cols {
			if !have[j.table][c.db] {
				missing = append(missing, c.as)
				continue
			}
			sel = append(sel, j.alias+"."+sqlIdent(c.db)+" AS "+sqlIdent(c.as))
		}
	}
	var where []string
	if f.title != "" {
		var ors []string
		for _, c := range strings.Split(k.text, "|") {
			if have[k.table][c] {
				ors = append(ors, "t."+sqlIdent(c)+" LIKE "+likeText(f.title))
			}
		}
		if len(ors) == 0 {
			ors = []string{"0"}
		}
		where = append(where, "("+strings.Join(ors, " OR ")+")")
	}
	if f.account != "" {
		alias, col, _ := strings.Cut(k.account, ".")
		if alias == "t" || joined[alias] {
			where = append(where, alias+"."+sqlIdent(col)+" = "+sqlText(f.account)+" COLLATE NOCASE")
		} else {
			where = append(where, "0") // no account table in this database: nothing matches
		}
	}
	if have[k.table][k.when] {
		bound := func(op string, at time.Time) {
			w := "t." + sqlIdent(k.when)
			if k.whenUnix {
				where = append(where, "(CASE WHEN typeof("+w+")='integer' THEN "+w+" ELSE CAST(strftime('%s',"+w+") AS INTEGER) END) "+op+" "+strconv.FormatInt(at.Unix(), 10))
			} else {
				where = append(where, "datetime("+w+") "+op+" datetime("+sqlText(at.UTC().Format("2006-01-02 15:04:05"))+")")
			}
		}
		if f.hasSince {
			bound(">=", f.since)
		}
		if f.hasUntil {
			bound("<=", f.until) // #754
		}
	}
	sql := "SELECT " + strings.Join(sel, ", ") + " FROM " + from
	if len(where) > 0 {
		sql += " WHERE " + strings.Join(where, " AND ")
	}
	order := "t." + sqlIdent(k.order)
	if k.order == k.when {
		order += " DESC"
	}
	sql += " ORDER BY " + order + " LIMIT " + strconv.Itoa(f.limit) + ";"
	return sql, missing
}

// joinable says whether both key columns of a join exist ("x.col = t.col").
func joinable(j mhJoin, have map[string]map[string]bool, table string) bool {
	left, right, ok := strings.Cut(j.on, " = ")
	if !ok {
		return false
	}
	_, lc, _ := strings.Cut(left, ".")
	_, rc, _ := strings.Cut(right, ".")
	return have[j.table][lc] && have[table][rc]
}

// walProblem is an open error that the read-only fallback may cure: a WAL database in a folder the
// node cannot write, without the -shm file it would have to create.
func walProblem(err error) bool {
	s := strings.ToLower(err.Error())
	return strings.Contains(s, "unable to open database") || strings.Contains(s, "readonly database") ||
		strings.Contains(s, "disk i/o error") || strings.Contains(s, "cannot open")
}

// mediaErr is the part of sqlite3's error a caller may see, masked.
func mediaErr(err error) string {
	s, _ := Mask(err.Error())
	return s
}
