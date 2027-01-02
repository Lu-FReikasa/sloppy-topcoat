package tools

// storage.scan (D161): what takes up the space below the folders a person chose for it
// (config.tools.scan_roots, which may name whole drives). Names, sizes and times only, never
// content. It is the person's own view: the hub offers it to no assistant and no API key.

import (
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"sync"
	"time"

	"topcoat/node/internal/protocol"
	"topcoat/node/internal/providers/capability"
)

const (
	storageMaxEntries  = 300
	storageMaxLargest  = 100
	storageDefaultTop  = 30
	storageDefaultWait = 12 * time.Second // below the node's and the hub's time for one call
)

// storageScans keeps one scan per root for as long as the capabilities live.
type storageScans struct {
	mu    sync.Mutex
	roots map[string]*rootScan
}

type rootScan struct {
	done    chan struct{}
	started time.Time
	counts  scanCounts
	// set before done is closed, read only after it
	tree     *scanDir
	finished time.Time
}

func (s *rootScan) running() bool {
	select {
	case <-s.done:
		return false
	default:
		return true
	}
}

// scan returns the root's scan, starting one when there is none, or a new one on refresh. A walk
// that is running is never started a second time.
func (st *storageScans) scan(root string, dev uint64, refresh bool, now func() time.Time) *rootScan {
	st.mu.Lock()
	defer st.mu.Unlock()
	s := st.roots[root]
	if s != nil && (s.running() || !refresh) {
		return s
	}
	s = &rootScan{done: make(chan struct{}), started: now()}
	st.roots[root] = s
	go func() {
		defer close(s.done)
		// not the call's context: the walk goes on when the caller stops waiting
		s.tree = walkStorage(root, dev, &s.counts)
		s.finished = now()
	}()
	return s
}

type storageInput struct {
	Path    string `json:"path,omitempty"`
	Largest *int   `json:"largest,omitempty"`
	Refresh bool   `json:"refresh,omitempty"`
	// the duplicate search (storage_dup.go)
	Duplicates bool  `json:"duplicates,omitempty"`
	MinSize    int64 `json:"min_size,omitempty"`
	Stop       bool  `json:"stop,omitempty"`
}

type storageEntry struct {
	Name   string    `json:"name"`
	Kind   string    `json:"kind"` // dir, file or link
	Size   int64     `json:"size"`
	Files  int64     `json:"files,omitempty"`
	Newest time.Time `json:"newest,omitzero"`
}

func storageScanCap(o Options) capability.Capability {
	st := &storageScans{roots: map[string]*rootScan{}}
	dups := &dupJobs{}
	wait := o.storageWait
	if wait == 0 {
		wait = storageDefaultWait
	}
	return fn{
		name:      "storage.scan",
		desc:      "Disk usage below the folders chosen for it on this node: folders and files by size, with their age. Names and sizes only, never content. Without `path` it names the folders. With `duplicates` it compares files by checksum on the node and names those with the same content.",
		schema:    `{"type":"object","additionalProperties":false,"properties":{"path":{"type":"string","maxLength":1024},"largest":{"type":"integer","minimum":0,"maximum":100},"refresh":{"type":"boolean"},"duplicates":{"type":"boolean"},"min_size":{"type":"integer","minimum":1048576},"stop":{"type":"boolean"}}}`,
		maxOutput: HardMaxOutputBytes,
		run: func(ctx context.Context, raw json.RawMessage) (any, error) {
			var in storageInput
			if err := decodeInput(raw, &in); err != nil {
				return nil, err
			}
			if in.Stop {
				dups.stop()
				return map[string]any{"state": "stopping"}, nil
			}
			if in.Path == "" {
				return map[string]any{"roots": o.scanRootList()}, nil
			}
			root, below, err := o.scanPlace(in.Path)
			if err != nil {
				return nil, err
			}
			info, err := os.Stat(root)
			if err != nil {
				return nil, inputErr("that folder cannot be read: %s", fsReason(err))
			}
			timer := time.NewTimer(wait)
			defer timer.Stop()
			if in.Duplicates {
				least := int64(dupDefaultMin)
				if in.MinSize != 0 {
					least = max(in.MinSize, dupLowestMin)
				}
				j := dups.start(root, below, least, fileDevice(info), in.Refresh, o.now)
				select {
				case <-j.done:
					return j.answer(in.Path), nil
				case <-ctx.Done():
					return nil, ctx.Err()
				case <-timer.C:
					return map[string]any{"path": in.Path, "state": "running", "files_seen": j.files.Load(), "bytes_read": j.read.Load(), "bytes_total": j.total.Load()}, nil
				}
			}
			s := st.scan(root, fileDevice(info), in.Refresh, o.now)
			select {
			case <-s.done:
			case <-ctx.Done():
				return nil, ctx.Err()
			case <-timer.C:
				return map[string]any{"path": in.Path, "state": "running", "files_seen": s.counts.files.Load(), "started": s.started}, nil
			}
			top := storageDefaultTop
			if in.Largest != nil {
				top = min(max(*in.Largest, 0), storageMaxLargest)
			}
			return storageAnswer(s, root, below, top)
		},
	}
}

// scanRootList is the chosen folders as configured, and whether the node can open each.
func (o Options) scanRootList() []map[string]any {
	out := []map[string]any{}
	for _, r := range o.ScanRoots {
		f, err := os.Open(r)
		if err == nil {
			_ = f.Close() // opened only to see that it can be
		}
		out = append(out, map[string]any{"path": r, "available": err == nil && protocol.ValidScanRoot(r) == nil})
	}
	return out
}

// scanPlace finds the chosen folder a path lies in and the path's segments below it. The compare is
// by name only: the walk never follows a link, so nothing outside a root is in its tree, whatever
// the path says.
func (o Options) scanPlace(path string) (string, []string, error) {
	segs := splitPath(path, o.filesWin())
	if slices.Contains(segs, "..") || slices.Contains(segs, ".") {
		return "", nil, inputErr("the path must not hold . or .. segments")
	}
	for _, r := range o.ScanRoots {
		if protocol.ValidScanRoot(r) != nil {
			continue
		}
		rootSegs := splitPath(r, o.filesWin())
		same := func(a, b string) bool { return a == b || o.filesWin() && strings.EqualFold(a, b) }
		if len(segs) >= len(rootSegs) && slices.EqualFunc(segs[:len(rootSegs)], rootSegs, same) {
			return filepath.Clean(r), segs[len(rootSegs):], nil
		}
	}
	return "", nil, inputErr("that path is not inside a folder chosen for the disk usage view on this node (config.tools.scan_roots)")
}

func storageAnswer(s *rootScan, root string, below []string, top int) (any, error) {
	dir, path := s.tree, root
	for _, seg := range below {
		name, sub, ok := seg, dir.dirs[seg], dir.dirs[seg] != nil
		if !ok {
			for n, d := range dir.dirs { // Windows names compare without case
				if strings.EqualFold(n, seg) {
					name, sub, ok = n, d, true
				}
			}
		}
		if !ok {
			return nil, inputErr("the last scan holds no folder of that name; refresh to scan again")
		}
		dir, path = sub, filepath.Join(path, name)
	}
	// the folder's own files are read now; the sizes of its folders come from the scan
	var entries []storageEntry
	for name, d := range dir.dirs {
		entries = append(entries, storageEntry{Name: name, Kind: "dir", Size: d.size, Files: d.files, Newest: d.newest})
	}
	listed, _ := os.ReadDir(path)
	for _, e := range listed {
		info, err := e.Info()
		if err != nil || entryKind(info.Mode()) == "dir" {
			continue
		}
		entries = append(entries, storageEntry{Name: e.Name(), Kind: entryKind(info.Mode()), Size: fileSize(info), Newest: info.ModTime()})
	}
	slices.SortFunc(entries, func(a, b storageEntry) int {
		if a.Size != b.Size {
			if a.Size > b.Size {
				return -1
			}
			return 1
		}
		return strings.Compare(a.Name, b.Name)
	})
	more, moreSize := 0, int64(0)
	if len(entries) > storageMaxEntries {
		for _, e := range entries[storageMaxEntries:] {
			more, moreSize = more+1, moreSize+e.Size
		}
		entries = entries[:storageMaxEntries]
	}
	largest := []storageEntry{}
	for _, f := range dir.largest("", top, nil) {
		largest = append(largest, storageEntry{Name: f.name, Kind: "file", Size: f.size, Newest: f.modified})
	}
	return map[string]any{
		"path": path, "state": "done", "scanned_at": s.finished, "size": dir.size, "files": dir.files,
		"entries": entries, "more_entries": more, "more_size": moreSize, "largest": largest,
		// of the whole chosen folder: what the totals leave out
		"unreadable_folders": s.counts.unreadable.Load(), "other_file_systems": s.counts.otherFS.Load(),
	}, nil
}
