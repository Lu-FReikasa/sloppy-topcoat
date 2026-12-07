package tools

import (
	"os"
	"path/filepath"
	"strings"
)

// Paths as a person types them (#408, live round 5): a relative path ("FILME/Weihnachten"), a
// Windows share path ("\\unraid-host\Media\FILME\...") or that share path with slashes
// ("/unraid-host/Media/FILME/...", N3), often passed on by the agent as they are.
// typedPath turns them into a path below a released folder before the usual checks run; the result
// still goes through resolveRead and openChecked, so it stays inside the read roots and secret
// names stay refused. A form that is neither is returned unchanged.

// typedPath returns the path to resolve, a note saying how a typed form was read ("" when the path
// was used as given), or an error naming the candidates or the released folders.
func (o Options) typedPath(in string, roots []releasedRoot) (string, string, error) {
	win := o.filesWin()
	switch {
	case in == "" || devicePath(in):
		return in, "", nil // device paths (\\.\, \\?\) stay refused by the form check
	case strings.HasPrefix(in, `\`) || (win && strings.HasPrefix(in, "//")):
		return o.sharePath(in, roots)
	case win && (strings.HasPrefix(in, "/") || (len(in) >= 2 && in[1] == ':')):
		return in, "", nil // rooted or drive paths: the form check decides
	case !win && strings.HasPrefix(in, "/"):
		return o.hostSharePath(in, roots)
	}
	return o.relativePath(in, roots)
}

func devicePath(in string) bool {
	n := strings.ReplaceAll(in, "/", `\`)
	return strings.HasPrefix(n, `\\.\`) || strings.HasPrefix(n, `\\?\`)
}

// typedSegments splits a typed path at both separators, drops "." and refuses "..".
func typedSegments(in string) ([]string, error) {
	var out []string
	for _, s := range strings.FieldsFunc(in, func(r rune) bool { return r == '/' || r == '\\' }) {
		switch s {
		case ".":
			continue
		case "..":
			return nil, inputErr("'..' is not accepted")
		}
		out = append(out, s)
	}
	return out, nil
}

func lastSegment(p string) string {
	segs := strings.FieldsFunc(p, func(r rune) bool { return r == '/' || r == '\\' })
	if len(segs) == 0 {
		return ""
	}
	return segs[len(segs)-1]
}

func joinRoot(root string, rest []string) string {
	return filepath.Join(append([]string{root}, rest...)...)
}

// sharePath maps \\host\share\rest (also with one leading backslash, as models write it) to the
// released folder whose last element is share: on Unraid \\host\Media is /mnt/user/Media. The host
// is not checked: the node can only read its own folders anyway.
func (o Options) sharePath(in string, roots []releasedRoot) (string, string, error) {
	segs, err := typedSegments(in)
	if err != nil {
		return "", "", err
	}
	if len(segs) < 2 {
		return "", "", inputErr("%q is a network share path without a share name%s", in, o.rootsList())
	}
	share, rest := segs[1], segs[2:]
	cands := shareCandidates(share, roots)
	switch len(cands) {
	case 0:
		return "", "", inputErr("%q is a network share path, and no released folder is called %q%s", in, share, o.rootsList())
	case 1:
		p := joinRoot(cands[0], rest)
		return p, "share path " + in + " read as " + p, nil
	}
	return "", "", inputErr("%q is a network share path, and several released folders are called %q: %s; give the absolute path", in, share, strings.Join(cands, ", "))
}

// shareCandidates are the released folders whose last element is share (exact before case-folded).
func shareCandidates(share string, roots []releasedRoot) []string {
	var exact, folded []string
	for _, r := range roots {
		switch last := lastSegment(r.configured); {
		case last == share:
			exact = append(exact, r.configured)
		case strings.EqualFold(last, share):
			folded = append(folded, r.configured)
		}
	}
	if len(exact) > 0 {
		return exact
	}
	return folded
}

// hostSharePath reads /host/Share/rest like \\host\Share\rest (N3: a model that saw the share path
// writes it with slashes) when the path lies in no released folder, its first part is no directory
// of this host (so /mnt/... or /srv/... stay what they are) and its second part names a released
// folder. Every other absolute path is used as given; the usual checks decide.
func (o Options) hostSharePath(in string, roots []releasedRoot) (string, string, error) {
	for _, r := range roots {
		for _, root := range []string{r.configured, r.real} {
			if _, ok := segmentsBelow(filepath.Clean(in), root, false); ok {
				return in, "", nil
			}
		}
	}
	segs, err := typedSegments(in)
	if err != nil || len(segs) < 2 || o.formRefused(in) != nil {
		return in, "", nil // "..", NUL and the like: the form check refuses them before any probe
	}
	if _, err := os.Lstat("/" + segs[0]); err == nil {
		return in, "", nil
	}
	cands := shareCandidates(segs[1], roots)
	switch len(cands) {
	case 0:
		return in, "", nil
	case 1:
		p := joinRoot(cands[0], segs[2:])
		return p, "share path " + in + " read as " + p, nil
	}
	return "", "", inputErr("%q looks like a network share path, and several released folders are called %q: %s; give the absolute path", in, segs[1], strings.Join(cands, ", "))
}

// relativePath resolves a relative path when exactly one released folder contains it, also when
// its first part names the released folder itself ("Media/FILME" for /mnt/user/Media/FILME).
func (o Options) relativePath(in string, roots []releasedRoot) (string, string, error) {
	segs, err := typedSegments(in)
	if err != nil {
		return "", "", err
	}
	if len(segs) == 0 {
		return "", "", inputErr("the path must be absolute%s", o.rootsList())
	}
	if o.secretBelow(segs) {
		return "", "", errFilesSecret // not even which folder holds it
	}
	var found []string
	seen := map[string]bool{}
	try := func(root releasedRoot, rest []string) {
		p := joinRoot(root.configured, rest)
		if o.formRefused(p) != nil {
			return // not even probed: reserved device names, streams, short names on Windows
		}
		real, err := filepath.EvalSymlinks(p)
		if err != nil || seen[real] {
			return
		}
		if _, below, ok := o.rootOf(real, roots); !ok || o.secretBelow(below) {
			return // a link out of the folder or onto a secret: as if it did not exist
		}
		seen[real] = true
		found = append(found, p)
	}
	for _, r := range roots {
		try(r, segs)
		if strings.EqualFold(segs[0], lastSegment(r.configured)) {
			try(r, segs[1:])
		}
	}
	switch len(found) {
	case 0:
		return "", "", inputErr("%q is not an absolute path, and no released folder contains it%s", in, o.rootsList())
	case 1:
		return found[0], "relative path " + in + " read as " + found[0], nil
	}
	return "", "", inputErr("%q is a relative path found in several released folders: %s; give the absolute path", in, strings.Join(found, ", "))
}

// formRefused is the form check of resolveRead for this node's path rules.
func (o Options) formRefused(p string) error {
	if o.filesWin() {
		return windowsFormRefused(p)
	}
	return posixFormRefused(p)
}

func (o Options) rootsList() string {
	if len(o.ReadRoots) == 0 {
		return ""
	}
	return ". Released folders on this node: " + strings.Join(o.ReadRoots, ", ")
}
