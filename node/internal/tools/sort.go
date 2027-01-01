package tools

// Sorting finished downloads into a library (D160). Every path is a pair of a configured area and
// a path below it; the node never takes an absolute path from a caller. Nothing here deletes a
// file of the person: a placement copies, a tidy-up moves into the area's quarantine folder.

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"os"
	"path"
	"strings"
	"sync"
	"time"
	"unicode"
)

// SortArea is a folder the sort.* capabilities work in (config.tools.sort_areas).
type SortArea struct {
	Name string
	Path string
	// Downloads marks where finished downloads wait; every other area is a library.
	Downloads bool
}

const (
	// quarantineDir holds what was tidied away, inside the area it came from, so the move is a
	// rename and can be undone by moving the file back. The node never empties it.
	quarantineDir = ".topcoat-quarantine"
	partSuffix    = ".topcoat-part"
	// sortFreeReserve stays free on a target after a copy.
	sortFreeReserve = 5 << 30
)

var videoExts = map[string]bool{".mkv": true, ".mp4": true, ".m4v": true, ".avi": true, ".mov": true, ".ts": true, ".iso": true, ".m2ts": true}
var subtitleExts = map[string]bool{".srt": true, ".ass": true, ".sup": true, ".sub": true, ".idx": true}

// sortRel checks a path below an area: relative, with no "..", no hidden part (which also keeps
// the quarantine and half-written copies out of reach) and no control characters. "" is the area.
func sortRel(in string) (string, error) {
	if in == "" {
		return "", nil
	}
	if len(in) > 1024 || strings.HasPrefix(in, "/") || strings.Contains(in, `\`) {
		return "", inputErr("the path must be relative to the area, with / between folders")
	}
	for _, s := range strings.Split(in, "/") {
		if err := sortName(s); err != nil {
			return "", err
		}
	}
	return in, nil
}

func sortName(s string) error {
	switch {
	case s == "" || len(s) > 240:
		return inputErr("a name in the path is empty or too long")
	case strings.HasPrefix(s, "."):
		return inputErr("names that start with a dot are not accepted")
	case strings.ContainsAny(s, `/\`) || strings.IndexFunc(s, unicode.IsControl) >= 0:
		return inputErr("a name holds a character that is not accepted")
	}
	return nil
}

func (o Options) sortArea(name string) (SortArea, *os.Root, error) {
	for _, a := range o.SortAreas {
		if a.Name == name {
			r, err := os.OpenRoot(a.Path)
			if err != nil {
				return a, nil, inputErr("the area %s cannot be opened: %s", name, fsReason(err))
			}
			return a, r, nil
		}
	}
	return SortArea{}, nil, inputErr("there is no area %q on this node", name)
}

// noLinks refuses a path with a link or a special file anywhere on it. os.Root already keeps a
// link from leading outside the area; this also keeps it from leading elsewhere inside it.
func noLinks(r *os.Root, rel string) (fs.FileInfo, error) {
	if rel == "" {
		return r.Stat(".")
	}
	var st fs.FileInfo
	cur := ""
	for _, s := range strings.Split(rel, "/") {
		cur = path.Join(cur, s)
		var err error
		if st, err = r.Lstat(cur); err != nil {
			return nil, inputErr("%s does not exist or cannot be read: %s", rel, fsReason(err))
		}
		if !st.IsDir() && !st.Mode().IsRegular() {
			return nil, inputErr("%s is a link or a special file", cur)
		}
	}
	return st, nil
}

func sortFile(r *os.Root, rel string) (fs.FileInfo, error) {
	st, err := noLinks(r, rel)
	if err != nil {
		return nil, err
	}
	if rel == "" || !st.Mode().IsRegular() {
		return nil, inputErr("%q is not a file", rel)
	}
	return st, nil
}

// ctxReader stops a copy or a checksum when the job is cancelled and counts what was read.
type ctxReader struct {
	ctx  context.Context
	r    io.Reader
	done func(int)
}

func (c ctxReader) Read(p []byte) (int, error) {
	if err := c.ctx.Err(); err != nil {
		return 0, err
	}
	n, err := c.r.Read(p)
	if c.done != nil {
		c.done(n)
	}
	return n, err
}

// hashFile is the SHA-256 of a file that the path checks opened.
func hashFile(ctx context.Context, f io.Reader, done func(int)) (string, error) {
	h := sha256.New()
	if _, err := io.CopyBuffer(h, ctxReader{ctx, f, done}, make([]byte, 1<<20)); err != nil {
		return "", err
	}
	return hex.EncodeToString(h.Sum(nil)), nil
}

// claimRename renames tmp to final and never replaces a file: the final name is first created
// exclusively (which fails when it exists), then the rename replaces only that empty file of ours.
func claimRename(r *os.Root, tmp, final string) error {
	f, err := r.OpenFile(final, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o644)
	if err != nil {
		if errors.Is(err, fs.ErrExist) {
			return inputErr("%s already exists: nothing is overwritten", final)
		}
		return err
	}
	_ = f.Close()
	if err := r.Rename(tmp, final); err != nil {
		_ = r.Remove(final) // the empty file we made
		return err
	}
	return nil
}

// quarantine moves a file of an area into its quarantine folder and says where it went.
func quarantine(r *os.Root, rel, id string, now time.Time) (string, error) {
	to := path.Join(quarantineDir, now.UTC().Format("2006-01-02")+"-"+id, rel)
	if err := r.MkdirAll(path.Dir(to), 0o777); err != nil {
		return "", err
	}
	if _, err := r.Lstat(to); err == nil {
		return "", fmt.Errorf("the quarantine already holds %s", to)
	}
	if err := r.Rename(rel, to); err != nil {
		return "", err
	}
	return to, nil
}

// sortJob is one long write (a copy, a checksum, a remux). It lives in the node's memory: after a
// restart the job is gone, and a half-written *.topcoat-part file is all it leaves behind.
type sortJob struct {
	ID       string    `json:"id"`
	Kind     string    `json:"kind"`
	From     string    `json:"from"`
	To       string    `json:"to,omitempty"`
	State    string    `json:"state"` // running, done, failed
	Bytes    int64     `json:"bytes_done"`
	Total    int64     `json:"bytes_total"`
	Error    string    `json:"error,omitempty"`
	Started  time.Time `json:"started"`
	Finished time.Time `json:"finished,omitzero"`
}

const sortJobsKept = 20

// sortJobs runs one job at a time: two large copies on one array are slower than one after another.
var sortJobs struct {
	sync.Mutex
	list []*sortJob
	wg   sync.WaitGroup
}

func startSortJob(ctx context.Context, kind, from, to string, total int64, now time.Time,
	run func(ctx context.Context, j *sortJob, progress func(int)) (string, error)) (sortJob, error) {
	sortJobs.Lock()
	defer sortJobs.Unlock()
	for _, j := range sortJobs.list {
		if j.State == "running" {
			return sortJob{}, inputErr("job %s (%s) is still running; try again when it is done", j.ID, j.Kind)
		}
	}
	var b [4]byte
	if _, err := rand.Read(b[:]); err != nil {
		return sortJob{}, err
	}
	j := &sortJob{ID: hex.EncodeToString(b[:]), Kind: kind, From: from, To: to, State: "running", Total: total, Started: now}
	sortJobs.list = append(sortJobs.list, j)
	if len(sortJobs.list) > sortJobsKept {
		sortJobs.list = sortJobs.list[1:]
	}
	first := *j
	sortJobs.wg.Add(1)
	// the job outlives the call that started it: a copy takes minutes
	jctx := context.WithoutCancel(ctx)
	go func() {
		defer sortJobs.wg.Done()
		result, err := run(jctx, j, func(n int) {
			sortJobs.Lock()
			j.Bytes += int64(n)
			sortJobs.Unlock()
		})
		sortJobs.Lock()
		defer sortJobs.Unlock()
		j.Finished = time.Now()
		if err != nil {
			j.State, j.Error = "failed", err.Error()
			return
		}
		j.State = "done"
		if result != "" {
			j.To = result
		}
	}()
	return first, nil
}

func sortJobList() []sortJob {
	sortJobs.Lock()
	defer sortJobs.Unlock()
	out := make([]sortJob, 0, len(sortJobs.list))
	for i := len(sortJobs.list) - 1; i >= 0; i-- {
		out = append(out, *sortJobs.list[i])
	}
	return out
}
