package tools

import (
	"context"
	"fmt"
	"io/fs"
	"os"
	"path"
	"path/filepath"
	"strings"
	"sync"
	"time"

	"topcoat/node/internal/protocol"
)

// One-off folder releases (D137): the person releases a folder by a click on the hub's card, for
// one agent task, read-only, until it expires. The hub pushes it as config.tools.temp_read_roots and
// names it in capability.invoke ("release": {"id", "task"}). Here the node
//
//   - keeps the expiry by its own clock, never later than protocol.MaxReleaseSeconds after it first
//     saw the release, and ends every release it finds in the first config after a start (it cannot
//     account for what was read before);
//   - lets only the task named on the card read under it;
//   - counts the caps itself (reads and bytes per release; a search counts every file it opens);
//   - refuses what no card can release: a drive or filesystem root, the Windows folder, the
//     profiles folder or a whole profile, a mapped or other non-fixed volume, the folders of
//     never_linux, and every name of proto/files/release-deny.json plus the node's own secret
//     names, checked on every read against the path it actually opened (the deny list holds for
//     reads below a saved read root too, not only under a release);
//   - refuses a file with more than one hard link (another name of the same file may be a secret).
//
// A folder inside a user profile is read by the desktop helper in the person's session (D137 step
// 4); until that is built the node refuses it. Linux releases come later; Options.ReleasesOn is set
// only on Windows nodes.

// releaseDenyDirs, releaseDenyGlobs and releaseNeverLinux are proto/files/release-deny.json; a test
// keeps them equal.
var releaseDenyDirs = []string{
	"local storage", "session storage", "indexeddb", "leveldb", "network", "cookies", "inetcookies",
	"credentials", "vault", "protect", "crypto", "systemcertificates", ".ssh", ".gnupg", "gnupg",
	"keepass", "keepassxc", "1password", "bitwarden", "dashlane", "enpass", "lastpass", "keeper",
	"thunderbird", "outlook", "wallets", "electrum", "exodus", "gh",
	"windows.old", "$recycle.bin", "system volume information",
}

var releaseDenyGlobs = []string{
	"*.kdbx", "*.kdb", "*.1pux", "*.opvault", "*.ost", "*.pst", "*.mbox", "*.eml", "wallet.dat",
	"ssfn*", "loginusers.vdf", "hosts.yml", "*.ldb", "*.sqlite", "*.sqlite-wal", "*.db", "*.db-wal",
	"*.cookie*", "*.vdf",
}

var releaseNeverLinux = []string{
	"/proc", "/sys", "/dev", "/run", "/boot", "/etc", "/root", "/home", "/var/lib/topcoat-node",
}

// ReleaseCapabilities are the capabilities that read under a release; capability.invoke takes the
// release argument only with them.
var ReleaseCapabilities = map[string]bool{"files.list": true, "files.read": true, "files.search": true}

// releaseDenied reports whether one path segment is closed to every release.
func releaseDenied(segment string, extra []string) bool {
	s := strings.ToLower(segment)
	for _, d := range releaseDenyDirs {
		if s == d {
			return true
		}
	}
	for _, g := range releaseDenyGlobs {
		if ok, _ := path.Match(g, s); ok {
			return true
		}
	}
	for _, e := range extra {
		if ok, _ := path.Match(strings.ToLower(e), s); ok {
			return true
		}
	}
	return false
}

// ReleaseLedger is the node's own account of the releases: when it first saw each one, what was
// read under it, and whether it ended. It outlives a rebuild of the capability registry.
type ReleaseLedger struct {
	mu      sync.Mutex
	now     func() time.Time
	applied bool
	m       map[string]*releaseState
}

type releaseState struct {
	r        protocol.TempReadRoot
	received time.Time
	reads    int
	bytes    int64
	ended    bool
}

// NewReleaseLedger returns an empty ledger; now = nil uses time.Now.
func NewReleaseLedger(now func() time.Time) *ReleaseLedger {
	if now == nil {
		now = time.Now
	}
	return &ReleaseLedger{now: now, m: map[string]*releaseState{}}
}

// Apply takes the releases of a config. The first call after a start ends every release it holds:
// the node cannot tell what was read under it before. A release keeps what the node first saw (a
// later push cannot widen its path, task, expiry or caps); one the config no longer names is gone.
func (l *ReleaseLedger) Apply(rs []protocol.TempReadRoot) {
	l.mu.Lock()
	defer l.mu.Unlock()
	now := l.now()
	keep := map[string]*releaseState{}
	for _, r := range rs {
		if st, ok := l.m[r.ID]; ok {
			keep[r.ID] = st
			continue
		}
		keep[r.ID] = &releaseState{r: r, received: now, ended: !l.applied}
	}
	l.m, l.applied = keep, true
}

// End ends a release at once (the helper's stop key, a revoke the hub could not push in time).
func (l *ReleaseLedger) End(id string) {
	l.mu.Lock()
	defer l.mu.Unlock()
	if st, ok := l.m[id]; ok {
		st.ended = true
	}
}

// deadline is the earlier of the hub's expiry and MaxReleaseSeconds after the node saw it.
func (st *releaseState) deadline() time.Time {
	d := st.received.Add(protocol.MaxReleaseSeconds * time.Second)
	if st.r.ExpiresAt.Before(d) {
		return st.r.ExpiresAt
	}
	return d
}

var errReleaseGone = inputErr("this folder release has ended (expired, revoked or unknown to this node); the person can release the folder again on a new card")

// Begin checks that the release exists, belongs to the task and is still live, and returns it.
func (l *ReleaseLedger) Begin(id, task string) (protocol.TempReadRoot, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	st, ok := l.m[id]
	if !ok || st.ended || !l.now().Before(st.deadline()) {
		return protocol.TempReadRoot{}, errReleaseGone
	}
	if !strings.EqualFold(st.r.Task, task) {
		return protocol.TempReadRoot{}, inputErr("this folder release was made for another task; the person releases it for this one on a new card")
	}
	if st.reads >= st.r.MaxReads || st.bytes >= st.r.MaxBytes {
		return protocol.TempReadRoot{}, errReleaseCaps
	}
	return st.r, nil
}

var errReleaseCaps = inputErr("the caps of this folder release are used up (reads or bytes); the person can release the folder again on a new card")

// charge counts one open and up to n bytes against the release, or refuses it when the release
// ended meanwhile or the caps would be passed. It charges before anything is read.
func (l *ReleaseLedger) charge(id string, n int64) error {
	l.mu.Lock()
	defer l.mu.Unlock()
	st, ok := l.m[id]
	if !ok || st.ended || !l.now().Before(st.deadline()) {
		return errReleaseGone
	}
	if st.reads+1 > st.r.MaxReads || st.bytes+n > st.r.MaxBytes {
		return errReleaseCaps
	}
	st.reads++
	st.bytes += n
	return nil
}

// Used reports the reads and bytes counted under a release (for the node's log and tests).
func (l *ReleaseLedger) Used(id string) (reads int, bytes int64) {
	l.mu.Lock()
	defer l.mu.Unlock()
	if st, ok := l.m[id]; ok {
		return st.reads, st.bytes
	}
	return 0, 0
}

// activeRelease is the release a call reads under.
type activeRelease struct {
	ledger *ReleaseLedger
	r      protocol.TempReadRoot
}

type releaseKey struct{}

// WithRelease marks a call as reading under the release r (capability.invoke's release argument,
// after ReleaseLedger.Begin).
func WithRelease(ctx context.Context, l *ReleaseLedger, r protocol.TempReadRoot) context.Context {
	return context.WithValue(ctx, releaseKey{}, activeRelease{ledger: l, r: r})
}

// forCall returns the options a files.* call works with: under a release only the released folder
// (never the lasting read roots), with the release's checks switched on.
func (o Options) forCall(ctx context.Context) (Options, error) {
	rel, ok := ctx.Value(releaseKey{}).(activeRelease)
	if !ok {
		return o, nil
	}
	if !o.ReleasesOn {
		return o, inputErr("folder releases are not available on this node")
	}
	if err := o.releaseRootRefused(rel.r.Path); err != nil {
		return o, err
	}
	o.ReadRoots = []string{rel.r.Path}
	o.release = &rel
	return o, nil
}

// releaseRootRefused says why a released folder may not be read, whatever the card said. It runs
// on every call, on the folder as configured and as resolved. Each refusal names its own reason
// (live D137: one sentence for all of them became "no folder is released" in the answer), and
// says that the folder is never released this way, so it is not read as a release that is missing.
func (o Options) releaseRootRefused(root string) error {
	win := o.filesWin()
	refuse := func(why string) error {
		return inputErr("this folder cannot be released: %s. It is never released this way, whatever a card said; nothing was read", why)
	}
	if link := firstLinkInPath(root); link != "" {
		// Since Go 1.23 EvalSymlinks does not follow junctions or mount points on Windows, so the
		// resolved form below would still be the link's own name while os.OpenRoot follows it: a
		// released folder must be reached without any link, junction or mounted volume.
		return refuse(fmt.Sprintf("its path leads through a link (a junction, symlink or mounted volume) at %s, and Topcoat does not follow links when it releases a folder. Release the folder the link points to instead, if that one may be read", link))
	}
	for _, p := range []string{root, o.resolvedOr(root)} {
		segs := splitPath(p, win)
		if len(segs) < 1 || (win && len(segs) < 2) {
			return refuse("it is a whole drive (a drive or filesystem root)")
		}
		for _, s := range segs {
			if SecretName(s) || releaseDenied(s, o.ReleaseDeny) {
				return refuse(fmt.Sprintf("the name %q marks a place that is never read (passwords, browser data, keys, system folders)", s))
			}
		}
		if o.belowNodeDir(p) {
			return refuse("it is or lies in one of the node's own folders (its data, keys or program)")
		}
		if win {
			if !o.fixedVolume(p) {
				return refuse("it is not on a local fixed drive (a network, removable or mapped drive)")
			}
			sys, prof := o.systemRoot(), o.profilesDir()
			if sys == "" || prof == "" {
				// where Windows keeps itself or the profiles is unknown: fail closed
				return refuse("the node cannot tell where Windows and the user profiles are")
			}
			if _, below := segmentsBelow(p, sys, true); below {
				return refuse("it is the Windows folder or lies in it")
			}
			{
				if _, below := segmentsBelow(p, prof, true); below {
					// the profiles folder, a whole profile, or a folder inside one: the service
					// account has no rights there; the desktop helper reads those (D137 step 4)
					return inputErr("a folder inside a user profile is read by the desktop helper, which this node build cannot ask yet (D137 step 4)")
				}
			}
			continue
		}
		for _, n := range releaseNeverLinux {
			if _, below := segmentsBelow(p, n, false); below {
				return refuse(fmt.Sprintf("it lies in %s, which is never released", n))
			}
		}
	}
	return nil
}

// releaseCheckProp is the files.list input that asks whether a folder could be released, on a node
// that takes releases (D137): the hub asks it before it shows a card, so the person never clicks
// a release the node would refuse.
func releaseCheckProp(o Options) string {
	if !o.ReleasesOn {
		return ""
	}
	return `,"check_release":{"type":"boolean","description":"with path: only say whether that folder could be released once (D137), by the rules every read under a release checks; nothing is listed or read"}`
}

// releaseCheck answers check_release: whether the folder could be released, and if not, the
// node's reason. It reads nothing and lists nothing; it runs the checks of every read under a
// release (links, drives, system and profile folders, the node's own folders, the deny list) on
// the path as written. That the folder exists is not checked (it is not said either).
func (o Options) releaseCheck(path string) (any, error) {
	if !o.ReleasesOn {
		return nil, inputErr("this node takes no folder releases")
	}
	if o.release != nil {
		return nil, inputErr("check_release is not taken under a release")
	}
	if path == "" || len(path) > 1024 {
		return nil, inputErr("check_release needs the folder's full path")
	}
	if err := protocol.ValidReadRoot(path); err != nil {
		return map[string]any{"path": path, "releasable": false, "reason": "the path is not a full, plain folder path: " + err.Error()}, nil
	}
	if err := o.formRefused(path); err != nil {
		return map[string]any{"path": path, "releasable": false, "reason": err.Error()}, nil
	}
	if err := o.releaseRootRefused(path); err != nil {
		return map[string]any{"path": path, "releasable": false, "reason": err.Error()}, nil
	}
	return map[string]any{"path": path, "releasable": true}, nil
}

// firstLinkInPath is the deepest part of p (p itself or a folder above it) that is a symlink, a
// junction or another reparse point (a mounted volume), or "". A part that does not exist is no
// link.
func firstLinkInPath(p string) string {
	for {
		if isLink(p) {
			return p
		}
		parent := filepath.Dir(p)
		if parent == p || parent == "." {
			return ""
		}
		p = parent
	}
}

// isLink: a symlink, or (Windows, Go 1.23+) a junction or mount point, which Lstat reports as
// irregular. A part that does not exist is no link.
func isLink(p string) bool {
	st, err := os.Lstat(p)
	return err == nil && st.Mode()&(fs.ModeSymlink|fs.ModeIrregular) != 0
}

// releaseSegmentsRefused checks the whole resolved path of a file or folder (the folder's own
// segments included) against the deny list. The deny list holds for every read, under a release and
// below a saved read root alike: a saved folder that is or lies inside one of its places opens
// nothing. Under a release the node's own folders are refused too.
func (o Options) releaseSegmentsRefused(real string) bool {
	if o.release != nil && o.belowNodeDir(real) {
		return true
	}
	for _, s := range splitPath(real, o.filesWin()) {
		if releaseDenied(s, o.ReleaseDeny) {
			return true
		}
	}
	return false
}

// belowNodeDir reports whether p is one of the node's own folders or files or lies below one,
// compared with each as configured and as resolved.
func (o Options) belowNodeDir(p string) bool {
	win := o.filesWin()
	for _, d := range o.NodeDirs {
		if d == "" {
			continue
		}
		for _, f := range []string{d, o.resolvedOr(d)} {
			if _, below := segmentsBelow(p, f, win); below {
				return true
			}
		}
	}
	return false
}

// secretName is SecretName plus the deny list (proto/files/release-deny.json and
// tools.release_deny), which holds for saved read roots as well as for releases.
func (o Options) secretName(segment string) bool {
	return SecretName(segment) || releaseDenied(segment, o.ReleaseDeny)
}

// secretBelow is secretBelow with the deny list.
func (o Options) secretBelow(segs []string) bool {
	for _, s := range segs {
		if o.secretName(s) {
			return true
		}
	}
	return false
}

// chargeOpen counts one opened file or folder of size n under the release, before it is read; a
// regular file with more than one hard link is refused.
func (o Options) chargeOpen(n int64, links uint32) error {
	if o.release == nil {
		return nil
	}
	if links > 1 {
		return inputErr("refused: this file has more than one name (a hard link), so the deny list cannot vouch for it")
	}
	return o.release.ledger.charge(o.release.r.ID, n)
}

func (o Options) resolvedOr(p string) string {
	if o.evalRoot != nil {
		return o.evalRoot(p)
	}
	return evalOr(p)
}

func (o Options) fixedVolume(p string) bool {
	if o.FixedVolume != nil {
		return o.FixedVolume(p)
	}
	return platformFixedVolume(p)
}

func (o Options) systemRoot() string {
	if o.SystemRoot != "" {
		return o.SystemRoot
	}
	return platformSystemRoot()
}

func (o Options) profilesDir() string {
	if o.ProfilesDir != nil {
		return o.ProfilesDir()
	}
	return platformProfilesDir()
}

// releaseOpenBytes is what one opened file is charged under a release before it is read: its size,
// at most what one call reads of a file (files.read looks at 256 KiB, a search at 64 MiB).
func (o Options) releaseOpenBytes() int64 {
	if o.releasePerOpen > 0 {
		return o.releasePerOpen
	}
	return FilesScanBytes
}
