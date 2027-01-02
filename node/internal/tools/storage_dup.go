package tools

// The duplicate search of storage.scan (D161): files of the same content below one folder of a
// scan root. Unlike the scan it reads file content, on the node only: the answer holds paths,
// sizes and times. Paths are opened through os.Root and noLinks, checksums come from hashFile, both
// shared with the sorting tools (D162).

import (
	"cmp"
	"context"
	"io"
	"io/fs"
	"os"
	"path"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

const (
	dupDefaultMin    = 10 << 20
	dupLowestMin     = 1 << 20
	dupHead          = 1 << 20  // compared first, so that most files are never read whole
	dupMaxCandidates = 200000   // files of at least the minimum that are looked at
	dupMaxGroups     = 100      // groups in one answer
	dupMaxPaths      = 20       // paths of one group in one answer
	dupMaxPathBytes  = 96 << 10 // keeps the answer below the output limit
)

type dupFile struct {
	rel      string // below the compared folder, with /
	modified time.Time
	info     fs.FileInfo
}

type dupGroup struct {
	Size  int64        `json:"size"`
	Files []dupListing `json:"files"`
	More  int          `json:"more_files,omitempty"`
	extra int64        // bytes that removing all but one copy would free
}

type dupListing struct {
	Path     string    `json:"path"`
	Modified time.Time `json:"modified,omitzero"`
}

// dupJob is the one comparison a node runs at a time: it loads the disks.
type dupJob struct {
	key    string
	cancel context.CancelFunc
	done   chan struct{}
	// progress, read while it runs
	files, read, total atomic.Int64
	// set before done is closed, read only after it
	groups                      []dupGroup
	redundant                   int64
	unreadable, remote, otherFS int64
	capped, stopped             bool
	finished                    time.Time
}

type dupJobs struct {
	mu  sync.Mutex
	job *dupJob
}

// start returns the comparison of this folder, starting one when there is none or on refresh.
// Another folder's running comparison is cancelled first.
func (st *dupJobs) start(root string, below []string, least int64, dev uint64, refresh bool, now func() time.Time) *dupJob {
	st.mu.Lock()
	defer st.mu.Unlock()
	rel := strings.Join(below, "/")
	key := root + "\x00" + rel + "\x00" + strconv.FormatInt(least, 10)
	if j := st.job; j != nil {
		select {
		case <-j.done:
			if j.key == key && !refresh && !j.stopped {
				return j
			}
		default:
			if j.key == key {
				return j
			}
			j.cancel()
		}
	}
	// not the call's context: the comparison goes on when the caller stops waiting
	ctx, cancel := context.WithCancel(context.Background())
	j := &dupJob{key: key, cancel: cancel, done: make(chan struct{})}
	st.job = j
	go func() {
		defer close(j.done)
		defer cancel()
		j.run(ctx, root, rel, least, dev)
		j.stopped = ctx.Err() != nil
		j.finished = now()
	}()
	return j
}

func (st *dupJobs) stop() {
	st.mu.Lock()
	defer st.mu.Unlock()
	if st.job != nil {
		st.job.cancel()
	}
}

func (j *dupJob) run(ctx context.Context, root, rel string, least int64, dev uint64) {
	r, err := os.OpenRoot(root)
	if err != nil {
		j.unreadable++
		return
	}
	defer func() { _ = r.Close() }()
	start := rel
	if start == "" {
		start = "."
	}
	if _, err := noLinks(r, rel); err != nil {
		j.unreadable++
		return
	}
	bySize := map[int64][]dupFile{}
	j.collect(ctx, r, start, "", least, dev, bySize)
	for size, files := range bySize {
		if files = oneOfEach(files); len(files) < 2 {
			delete(bySize, size)
			continue
		}
		bySize[size] = files
		j.total.Add(size * int64(len(files)))
	}
	sizes := make([]int64, 0, len(bySize))
	for s := range bySize {
		sizes = append(sizes, s)
	}
	// largest first: a stopped comparison has seen what matters most
	slices.SortFunc(sizes, func(a, b int64) int { return cmp.Compare(b, a) })
	for _, size := range sizes {
		if ctx.Err() != nil {
			break
		}
		j.compare(ctx, r, rel, size, bySize[size])
	}
	slices.SortFunc(j.groups, func(a, b dupGroup) int {
		switch {
		case a.extra > b.extra:
			return -1
		case a.extra < b.extra:
			return 1
		}
		return strings.Compare(a.Files[0].Path, b.Files[0].Path)
	})
}

// collect follows the rules of walkStorage: no link is followed and no other file system entered.
func (j *dupJob) collect(ctx context.Context, r *os.Root, dir, prefix string, least int64, dev uint64, into map[int64][]dupFile) {
	if ctx.Err() != nil || j.capped {
		return
	}
	f, err := r.Open(dir)
	if err != nil {
		j.unreadable++
		return
	}
	entries, err := f.ReadDir(-1)
	_ = f.Close()
	if err != nil {
		j.unreadable++
	}
	for _, e := range entries {
		info, err := e.Info()
		if err != nil {
			continue
		}
		name := path.Join(prefix, e.Name())
		switch entryKind(info.Mode()) {
		case "dir":
			if fileDevice(info) != dev {
				j.otherFS++
				continue
			}
			j.collect(ctx, r, path.Join(dir, e.Name()), name, least, dev, into)
		case "file":
			if info.Size() < least {
				continue
			}
			// reading a cloud placeholder would download it
			if remoteOnly(info) {
				j.remote++
				continue
			}
			if j.files.Add(1) > dupMaxCandidates {
				j.capped = true
				return
			}
			into[info.Size()] = append(into[info.Size()], dupFile{rel: name, modified: info.ModTime(), info: info})
		}
	}
}

// oneOfEach drops further names of one file (hard links): removing them would free nothing.
func oneOfEach(files []dupFile) []dupFile {
	slices.SortFunc(files, func(a, b dupFile) int { return strings.Compare(a.rel, b.rel) })
	out := files[:0]
	for _, f := range files {
		if !slices.ContainsFunc(out, func(g dupFile) bool { return os.SameFile(f.info, g.info) }) {
			out = append(out, f)
		}
	}
	return out
}

// compare splits files of one size by the checksum of their head, then of the whole.
func (j *dupJob) compare(ctx context.Context, r *os.Root, base string, size int64, files []dupFile) {
	sum := func(f dupFile, limit int64) (string, bool) {
		rel := path.Join(base, f.rel)
		if _, err := noLinks(r, rel); err != nil {
			j.unreadable++
			return "", false
		}
		h, err := r.Open(rel)
		if err != nil {
			j.unreadable++
			return "", false
		}
		defer func() { _ = h.Close() }()
		s, err := hashFile(ctx, io.LimitReader(h, limit), func(n int) { j.read.Add(int64(n)) })
		if err != nil {
			if ctx.Err() == nil {
				j.unreadable++
			}
			return "", false
		}
		return s, true
	}
	split := func(files []dupFile, limit int64) map[string][]dupFile {
		out := map[string][]dupFile{}
		for _, f := range files {
			if s, ok := sum(f, limit); ok {
				out[s] = append(out[s], f)
			}
		}
		return out
	}
	for _, same := range split(files, dupHead) {
		if len(same) < 2 {
			j.total.Add(-max(0, size-dupHead))
			continue
		}
		full := map[string][]dupFile{"": same}
		if size > dupHead {
			j.total.Add(int64(len(same)) * min(dupHead, size)) // the head is read again
			full = split(same, size)
		}
		for _, equal := range full {
			if len(equal) > 1 && ctx.Err() == nil {
				j.add(base, size, equal)
			}
		}
	}
}

func (j *dupJob) add(base string, size int64, files []dupFile) {
	slices.SortFunc(files, func(a, b dupFile) int { return strings.Compare(a.rel, b.rel) })
	g := dupGroup{Size: size, extra: size * int64(len(files)-1)}
	for _, f := range files[:min(len(files), dupMaxPaths)] {
		g.Files = append(g.Files, dupListing{Path: filepath.FromSlash(f.rel), Modified: f.modified})
	}
	g.More = len(files) - len(g.Files)
	j.redundant += g.extra
	j.groups = append(j.groups, g)
}

func (j *dupJob) answer(asked string) map[string]any {
	groups, used := []dupGroup{}, 0
	for _, g := range j.groups {
		for _, f := range g.Files {
			used += len(f.Path)
		}
		if len(groups) == dupMaxGroups || used > dupMaxPathBytes {
			break
		}
		groups = append(groups, g)
	}
	return map[string]any{
		"path": asked, "state": "done", "compared_at": j.finished, "files": j.files.Load(),
		"groups": groups, "more_groups": len(j.groups) - len(groups), "redundant_size": j.redundant,
		"unreadable": j.unreadable, "other_file_systems": j.otherFS, "online_only": j.remote,
		"capped": j.capped, "stopped": j.stopped,
	}
}
