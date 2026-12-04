package workshop

import (
	"context"
	"path"
	"sort"
	"strings"
)

// Path suggestions for repo.read (#396): "no such file" was its most common failure (349 times in
// three weeks), and a model that only hears "no" guesses the next path. The answer names the
// closest files of the worktree instead.

const maxPathSuggestions = 8

// notAFile is the answer for a path that is not a file of the worktree, with the closest ones.
func (w *Workshop) notAFile(ctx context.Context, dir, rel string) error {
	near := w.suggestPaths(ctx, dir, rel)
	if len(near) == 0 {
		return inputErr("%s is not a file of this repository and no file has a similar name (repo.list or repo.search find files)", rel)
	}
	return inputErr("%s is not a file of this repository; the closest files: %s (repo.list or repo.search find more)", rel, strings.Join(near, ", "))
}

// suggestPaths returns the worktree files closest to rel, best first: the same file name
// elsewhere, then a similar name in the same directory, then names that contain the asked one.
// Files that may hold credentials are never named.
func (w *Workshop) suggestPaths(ctx context.Context, dir, rel string) []string {
	out, err := w.git(ctx, dir, nil, "", "ls-files", "-z", "--cached", "--others", "--exclude-standard")
	if err != nil {
		return nil
	}
	// every entry ends with a NUL; git's output is capped (gitOutputLimit), so a last piece without
	// one may be a name cut short (x.md.env -> x.md) that passes secretName: it is dropped
	entries := strings.Split(out, "\x00")
	entries = entries[:len(entries)-1]
	var files []string
	for _, f := range entries {
		if f != "" && !secretName(f) {
			files = append(files, f)
		}
	}
	return closestPaths(files, rel)
}

// closestPaths ranks files against the asked path (see suggestPaths).
func closestPaths(files []string, rel string) []string {
	askedDir, askedBase := path.Dir(rel), strings.ToLower(path.Base(rel))
	stem := strings.TrimSuffix(askedBase, path.Ext(askedBase))
	type cand struct {
		name       string
		rank, dist int
	}
	var cs []cand
	for _, f := range files {
		if f == rel {
			continue
		}
		base := strings.ToLower(path.Base(f))
		fstem := strings.TrimSuffix(base, path.Ext(base))
		c := cand{name: f}
		switch {
		case base == askedBase:
			c.rank = 0
		case path.Dir(f) == askedDir && editDistance(askedBase, base) <= max(2, len(askedBase)/3):
			c.rank = 1
		case path.Dir(f) == askedDir && len(stem) >= 3 && strings.Contains(fstem, stem):
			c.rank = 1
		case len(stem) >= 4 && (fstem == stem || strings.Contains(fstem, stem)):
			c.rank = 2
		default:
			continue
		}
		cs = append(cs, c)
	}
	// the distance of the paths orders candidates of one rank. It is worked out only for them and
	// on the paths' last bytes: a 512-byte asked path against every file of a large worktree took
	// seconds (PR #404 review)
	lrel := pathTail(strings.ToLower(rel))
	for i := range cs {
		cs[i].dist = editDistance(lrel, pathTail(strings.ToLower(cs[i].name)))
	}
	sort.Slice(cs, func(i, j int) bool {
		if cs[i].rank != cs[j].rank {
			return cs[i].rank < cs[j].rank
		}
		if cs[i].dist != cs[j].dist {
			return cs[i].dist < cs[j].dist
		}
		return cs[i].name < cs[j].name
	})
	names := make([]string, 0, min(len(cs), maxPathSuggestions))
	for i := 0; i < len(cs) && i < maxPathSuggestions; i++ {
		names = append(names, cs[i].name)
	}
	return names
}

// distTail bounds the bytes of a path that editDistance compares: the end of a path (its file
// name and nearest directories) says most about what was meant.
const distTail = 64

func pathTail(p string) string {
	if len(p) > distTail {
		return p[len(p)-distTail:]
	}
	return p
}

// editDistance is the Levenshtein distance of two paths (bytes).
func editDistance(a, b string) int {
	prev := make([]int, len(b)+1)
	cur := make([]int, len(b)+1)
	for j := range prev {
		prev[j] = j
	}
	for i := 1; i <= len(a); i++ {
		cur[0] = i
		for j := 1; j <= len(b); j++ {
			cost := 1
			if a[i-1] == b[j-1] {
				cost = 0
			}
			cur[j] = min(prev[j]+1, cur[j-1]+1, prev[j-1]+cost)
		}
		prev, cur = cur, prev
	}
	return prev[len(b)]
}
