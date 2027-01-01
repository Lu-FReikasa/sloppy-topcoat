package tools

// tracks.* (D160): the audio and subtitle tracks of a Matroska file. Names, language and the
// default and forced marks are rewritten in the header (mkvpropedit, seconds). Removing or
// reordering tracks writes a new file (mkvmerge, no re-encode); the original goes to quarantine.

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path"
	"path/filepath"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"time"

	"topcoat/node/internal/providers/capability"
)

// MkvTool runs MKVToolNix. The paths are absolute and have passed the area checks.
type MkvTool interface {
	Identify(ctx context.Context, file string) ([]byte, error)
	PropEdit(ctx context.Context, args []string) error
	Merge(ctx context.Context, args []string) error
}

// MKVToolNix runs the two binaries with fixed argument lists, never through a shell.
// UNVERIFIED on real hardware.
type MKVToolNix struct{ Mkvmerge, Mkvpropedit string }

func (m MKVToolNix) run(ctx context.Context, bin string, args []string, max int) ([]byte, error) {
	cmd := exec.CommandContext(ctx, bin, args...) //nolint:gosec // a fixed binary; the node builds the arguments
	cmd.Env = []string{"LC_ALL=C.UTF-8", "PATH=/usr/sbin:/usr/bin:/sbin:/bin"}
	out := &cappedBuffer{max: max}
	cmd.Stdout, cmd.Stderr = out, out
	err := cmd.Run()
	// MKVToolNix exits 1 for warnings: the result was still written
	var exit *exec.ExitError
	if errors.As(err, &exit) && exit.ExitCode() == 1 {
		err = nil
	}
	if err != nil {
		return nil, fmt.Errorf("%s failed (%w)", filepath.Base(bin), err)
	}
	if out.truncated {
		return nil, fmt.Errorf("%s answered more than %d bytes", filepath.Base(bin), max)
	}
	return out.buf.Bytes(), nil
}

// Identify implements MkvTool.
func (m MKVToolNix) Identify(ctx context.Context, file string) ([]byte, error) {
	ctx, cancel := context.WithTimeout(ctx, time.Minute)
	defer cancel()
	return m.run(ctx, m.Mkvmerge, []string{"-J", file}, 2<<20)
}

// PropEdit implements MkvTool.
func (m MKVToolNix) PropEdit(ctx context.Context, args []string) error {
	_, err := m.run(ctx, m.Mkvpropedit, args, 64<<10)
	return err
}

// Merge implements MkvTool.
func (m MKVToolNix) Merge(ctx context.Context, args []string) error {
	_, err := m.run(ctx, m.Mkvmerge, args, 256<<10)
	return err
}

type mkvTrack struct {
	ID       int    `json:"id"`
	Number   int    `json:"number"`
	Type     string `json:"type"`
	Codec    string `json:"codec"`
	Language string `json:"language"`
	Name     string `json:"name"`
	Default  bool   `json:"default"`
	Forced   bool   `json:"forced"`
}

func (o Options) mkvTracks(ctx context.Context, file string) ([]mkvTrack, error) {
	raw, err := o.Mkv.Identify(ctx, file)
	if err != nil {
		return nil, err
	}
	var doc struct {
		Tracks []struct {
			ID         int    `json:"id"`
			Type       string `json:"type"`
			Codec      string `json:"codec"`
			Properties struct {
				Number   int    `json:"number"`
				Language string `json:"language"`
				Name     string `json:"track_name"`
				Default  bool   `json:"default_track"`
				Forced   bool   `json:"forced_track"`
			} `json:"properties"`
		} `json:"tracks"`
	}
	if err := json.Unmarshal(raw, &doc); err != nil || len(doc.Tracks) == 0 {
		return nil, inputErr("no tracks can be read from this file")
	}
	var out []mkvTrack
	for _, t := range doc.Tracks {
		p := t.Properties
		out = append(out, mkvTrack{t.ID, p.Number, t.Type, t.Codec, p.Language, p.Name, p.Default, p.Forced})
	}
	return out, nil
}

// mkvFile opens the area of an .mkv file and returns the file's place in it.
func (o Options) mkvFile(area, rel string) (SortArea, *os.Root, string, os.FileInfo, error) {
	a, r, err := o.sortArea(area)
	if err != nil {
		return a, nil, "", nil, err
	}
	fail := func(err error) (SortArea, *os.Root, string, os.FileInfo, error) {
		_ = r.Close()
		return a, nil, "", nil, err
	}
	rel, err = sortRel(rel)
	if err != nil {
		return fail(err)
	}
	st, err := sortFile(r, rel)
	if err != nil {
		return fail(err)
	}
	if !strings.EqualFold(path.Ext(rel), ".mkv") {
		return fail(inputErr("only .mkv files have tracks this node can change"))
	}
	return a, r, rel, st, nil
}

type trackEdit struct {
	ID       int     `json:"id"`
	Name     *string `json:"name"`
	Language *string `json:"language"`
	Default  *bool   `json:"default"`
	Forced   *bool   `json:"forced"`
}

var languageTag = regexp.MustCompile(`^[a-z]{2,3}(-[A-Za-z0-9]{2,8})*$`)

func flag(b bool) string {
	if b {
		return "1"
	}
	return "0"
}

func propEditArgs(file string, tracks []mkvTrack, edits []trackEdit) ([]string, []mkvTrack, error) {
	if len(edits) == 0 || len(edits) > 64 {
		return nil, nil, inputErr("give 1..64 track edits")
	}
	args := []string{file}
	var before []mkvTrack
	for _, e := range edits {
		i := slices.IndexFunc(tracks, func(t mkvTrack) bool { return t.ID == e.ID })
		if i < 0 {
			return nil, nil, inputErr("the file has no track %d", e.ID)
		}
		t := tracks[i]
		var set []string
		if e.Name != nil {
			if len(*e.Name) > 200 || strings.ContainsAny(*e.Name, "\x00\r\n") {
				return nil, nil, inputErr("a track name is at most 200 bytes on one line")
			}
			set = append(set, "--set", "name="+*e.Name)
		}
		if e.Language != nil {
			if !languageTag.MatchString(*e.Language) {
				return nil, nil, inputErr("a language is a code such as ger, eng or de-DE")
			}
			set = append(set, "--set", "language="+*e.Language)
		}
		if e.Default != nil {
			set = append(set, "--set", "flag-default="+flag(*e.Default))
		}
		if e.Forced != nil {
			set = append(set, "--set", "flag-forced="+flag(*e.Forced))
		}
		if len(set) == 0 {
			return nil, nil, inputErr("track %d has nothing to change", e.ID)
		}
		args = append(args, "--edit", "track:@"+strconv.Itoa(t.Number))
		args = append(args, set...)
		before = append(before, t)
	}
	return args, before, nil
}

// mergeArgs keeps exactly the tracks named, in the order named. Every video track must be kept.
func mergeArgs(out, in string, tracks []mkvTrack, keep []int) ([]string, error) {
	byType := map[string][]string{}
	var order []string
	seen := map[int]bool{}
	for _, id := range keep {
		i := slices.IndexFunc(tracks, func(t mkvTrack) bool { return t.ID == id })
		if i < 0 || seen[id] {
			return nil, inputErr("keep names a track twice or one the file does not have (%d)", id)
		}
		seen[id] = true
		byType[tracks[i].Type] = append(byType[tracks[i].Type], strconv.Itoa(id))
		order = append(order, "0:"+strconv.Itoa(id))
	}
	for _, t := range tracks {
		if t.Type == "video" && !seen[t.ID] {
			return nil, inputErr("every video track stays; keep must name track %d", t.ID)
		}
	}
	args := []string{"-o", out}
	for _, k := range []struct{ typ, only, none string }{
		{"audio", "--audio-tracks", "--no-audio"},
		{"subtitles", "--subtitle-tracks", "--no-subtitles"},
	} {
		if len(byType[k.typ]) > 0 {
			args = append(args, k.only, strings.Join(byType[k.typ], ","))
		} else {
			args = append(args, k.none)
		}
	}
	return append(args, "--track-order", strings.Join(order, ","), in), nil
}

func (o Options) tracksRemux(ctx context.Context, area, rel string, keep []int) (any, error) {
	a, r, rel, st, err := o.mkvFile(area, rel)
	if err != nil {
		return nil, err
	}
	started := false
	defer func() {
		if !started {
			_ = r.Close()
		}
	}()
	tracks, err := o.mkvTracks(ctx, filepath.Join(a.Path, rel))
	if err != nil {
		return nil, err
	}
	tmp := path.Join(path.Dir(rel), "."+path.Base(rel)+partSuffix)
	args, err := mergeArgs(filepath.Join(a.Path, tmp), filepath.Join(a.Path, rel), tracks, keep)
	if err != nil {
		return nil, err
	}
	stat := o.StatFS
	if stat == nil {
		stat = statFS
	}
	if fsStat, err := stat(a.Path); err == nil && fsStat.AvailBytes < uint64(st.Size())+sortFreeReserve { //nolint:gosec // a file size is never negative
		return nil, inputErr("not enough free space in %s for the new file beside the original", a.Name)
	}
	if _, err := r.Lstat(tmp); err == nil {
		return nil, inputErr("a half-written file of an earlier try is in the way: %s", tmp)
	}
	now := o.now()
	job, err := startSortJob(ctx, "remux", a.Name+"/"+rel, a.Name+"/"+rel, st.Size(), now,
		func(ctx context.Context, j *sortJob, progress func(int)) (_ string, err error) {
			defer r.Close() //nolint:errcheck // the folder handle
			defer func() {
				if err != nil {
					_ = r.Remove(tmp) // our own half-written file
				}
			}()
			if err := o.Mkv.Merge(ctx, args); err != nil {
				return "", err
			}
			made, err := o.mkvTracks(ctx, filepath.Join(a.Path, tmp))
			if err != nil || len(made) != len(keep) {
				return "", errors.New("the new file does not hold the tracks asked for; the original is untouched")
			}
			if again, err := r.Lstat(rel); err != nil || again.Size() != st.Size() || !again.ModTime().Equal(st.ModTime()) {
				return "", errors.New("the original changed meanwhile; it is untouched")
			}
			kept, err := quarantine(r, rel, j.ID, now)
			if err != nil {
				return "", err
			}
			if err := claimRename(r, tmp, rel); err != nil {
				_ = r.Rename(kept, rel) // put the original back
				return "", err
			}
			progress(int(st.Size()))
			return a.Name + "/" + rel + " (original: " + a.Name + "/" + kept + ")", nil
		})
	if err != nil {
		return nil, err
	}
	started = true
	return map[string]any{"job": job, "tracks_before": tracks}, nil
}

func tracksCaps(o Options) []capability.Capability {
	const file = sortAreaSchema + `,"path":{"type":"string","maxLength":1024,"description":"the .mkv file below the area"}`
	return []capability.Capability{
		fn{name: "tracks.list", desc: "The video, audio and subtitle tracks of one .mkv file of a sort area: id, codec, language, name, default and forced.",
			schema: `{"type":"object","additionalProperties":false,"required":["area","path"],"properties":{` + file + `}}`,
			run: func(ctx context.Context, raw json.RawMessage) (any, error) {
				var in struct {
					Area string `json:"area"`
					Path string `json:"path"`
				}
				if err := decodeInput(raw, &in); err != nil {
					return nil, err
				}
				a, r, rel, _, err := o.mkvFile(in.Area, in.Path)
				if err != nil {
					return nil, err
				}
				defer r.Close() //nolint:errcheck // read-only
				tracks, err := o.mkvTracks(ctx, filepath.Join(a.Path, rel))
				if err != nil {
					return nil, err
				}
				return map[string]any{"area": a.Name, "path": rel, "tracks": tracks}, nil
			}},
		writeFn{fn{name: "tracks.edit", desc: "Change name, language, default or forced mark of tracks of one .mkv file, in place and in seconds. The answer holds the old values.",
			schema: `{"type":"object","additionalProperties":false,"required":["area","path","edits"],"properties":{` + file +
				`,"edits":{"type":"array","minItems":1,"maxItems":64,"items":{"type":"object","additionalProperties":false,"required":["id"],"properties":{"id":{"type":"integer","minimum":0},"name":{"type":"string","maxLength":200},"language":{"type":"string","maxLength":35},"default":{"type":"boolean"},"forced":{"type":"boolean"}}}}}}`,
			run: func(ctx context.Context, raw json.RawMessage) (any, error) {
				var in struct {
					Area  string      `json:"area"`
					Path  string      `json:"path"`
					Edits []trackEdit `json:"edits"`
				}
				if err := decodeInput(raw, &in); err != nil {
					return nil, err
				}
				a, r, rel, _, err := o.mkvFile(in.Area, in.Path)
				if err != nil {
					return nil, err
				}
				defer r.Close() //nolint:errcheck // read-only
				abs := filepath.Join(a.Path, rel)
				tracks, err := o.mkvTracks(ctx, abs)
				if err != nil {
					return nil, err
				}
				args, before, err := propEditArgs(abs, tracks, in.Edits)
				if err != nil {
					return nil, err
				}
				if err := o.Mkv.PropEdit(ctx, args); err != nil {
					return nil, err
				}
				after, err := o.mkvTracks(ctx, abs)
				if err != nil {
					return nil, err
				}
				return map[string]any{"area": a.Name, "path": rel, "before": before, "tracks": after}, nil
			}}},
		writeFn{fn{name: "tracks.remux", desc: "Remove or reorder audio and subtitle tracks of one .mkv file: a new file with exactly the tracks in keep, in that order, takes its place; the original goes to the quarantine of the area. Runs as a job (sort.jobs).",
			schema: `{"type":"object","additionalProperties":false,"required":["area","path","keep"],"properties":{` + file +
				`,"keep":{"type":"array","minItems":1,"maxItems":128,"items":{"type":"integer","minimum":0},"description":"track ids of tracks.list to keep, in the new order, all video tracks included"}}}`,
			run: func(ctx context.Context, raw json.RawMessage) (any, error) {
				var in struct {
					Area string `json:"area"`
					Path string `json:"path"`
					Keep []int  `json:"keep"`
				}
				if err := decodeInput(raw, &in); err != nil {
					return nil, err
				}
				return o.tracksRemux(ctx, in.Area, in.Path, in.Keep)
			}}},
	}
}
