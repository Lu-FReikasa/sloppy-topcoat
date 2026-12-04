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
	var files []string
	for _, f := range strings.Split(out, "\x00") {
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
		c := cand{name: f, dist: editDistance(strings.ToLower(rel), strings.ToLower(f))}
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
