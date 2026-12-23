package workshop

import (
	"errors"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"slices"
	"strings"

	"topcoat/node/internal/protocol"
)

// The scratch copies belong to one pairing: what the hub knows about a copy, it keeps under the
// node's id. ownerFile holds the id the copies were made under. A workshop that starts under
// another id deletes them and starts with none; the origins of local repositories (.origin) and
// the kept builds (out) stay.
const (
	ownerFile  = ".node"
	goneDir    = ".gone"                    // copies on their way out, so none is left half deleted under its name
	cloneEmail = "workshop@topcoat.invalid" // in the git config of every clone the workshop makes
)

// Copies returns the names of the scratch copies in a workshop directory: the clones the workshop
// made itself. Anything else in the directory is not the workshop's to delete.
func Copies(dir string) ([]string, error) {
	entries, err := os.ReadDir(dir)
	if errors.Is(err, fs.ErrNotExist) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	var names []string
	for _, e := range entries {
		// the name the workshop opens it by: on Windows a folder App is the copy app
		name := strings.ToLower(e.Name())
		if !repoNameRe.MatchString(name) || slices.Contains(names, name) {
			continue
		}
		own, err := isCopy(filepath.Join(dir, name))
		if err != nil {
			return nil, err
		}
		if own {
			names = append(names, name)
		}
	}
	return names, nil
}

// isCopy says whether path is a clone the workshop made, or a link to one (somebody moved it to
// another disk; the workshop follows the link). A .git that is a file or a link is not its work.
func isCopy(path string) (bool, error) {
	git := filepath.Join(path, ".git")
	for _, look := range []struct {
		stat func(string) (fs.FileInfo, error)
		path string
	}{{os.Stat, path}, {os.Lstat, git}} {
		st, err := look.stat(look.path)
		if errors.Is(err, fs.ErrNotExist) {
			return false, nil
		}
		if err != nil {
			return false, err
		}
		if !st.IsDir() {
			return false, nil
		}
	}
	cfg, err := os.ReadFile(filepath.Join(git, "config")) //nolint:gosec // G304: below the workshop's own directory
	if errors.Is(err, fs.ErrNotExist) {
		return false, nil
	}
	return strings.Contains(string(cfg), cloneEmail), err
}

// SetOwner writes down which pairing the copies in dir belong to, unless that is known already
// (nodeID empty = only look), and says whether it is known now. A directory that does not exist
// has no copies.
func SetOwner(dir, nodeID string) (known bool, err error) {
	if !filepath.IsAbs(dir) { // New refuses it, so there is no workshop
		return false, nil
	}
	if _, err := os.Stat(dir); errors.Is(err, fs.ErrNotExist) {
		return false, nil
	}
	owner, err := readOwner(dir)
	if err != nil || owner != "" || nodeID == "" {
		return owner != "", err
	}
	return true, writeOwner(dir, nodeID)
}

// adopt makes the directory this pairing's: copies of another one are deleted first, so a start
// that is cut off does it again. It returns the names of the deleted copies.
func adopt(dir, nodeID string) ([]string, error) {
	owner, err := readOwner(dir)
	if err != nil {
		return nil, err
	}
	if owner == nodeID {
		return nil, nil
	}
	var gone []string
	if owner != "" {
		if gone, err = Copies(dir); err != nil {
			return nil, err
		}
		if err := deleteCopies(dir, gone); err != nil {
			return nil, fmt.Errorf("the copies of an earlier pairing could not be deleted (delete them by hand): %w", err)
		}
	}
	if err := writeOwner(dir, nodeID); err != nil {
		return nil, fmt.Errorf("deleted the copies of an earlier pairing %v, but not noted: %w", gone, err)
	}
	return gone, nil
}

// deleteCopies moves each copy aside first: a copy is there as a whole or not at all, also when
// the deletion stops half way. What an earlier try left aside goes with it. Of a linked copy only
// the link goes.
func deleteCopies(dir string, names []string) error {
	if slices.Contains(names, outDirName) {
		return fmt.Errorf("the copy %s holds the kept builds too: move them away first", filepath.Join(dir, outDirName))
	}
	gone := filepath.Join(dir, goneDir)
	if err := os.RemoveAll(gone); err != nil {
		return err
	}
	if err := os.Mkdir(gone, 0o700); err != nil {
		return err
	}
	for _, name := range names {
		from := filepath.Join(dir, name)
		st, err := os.Lstat(from)
		if err != nil {
			return err
		}
		if st.IsDir() {
			err = os.Rename(from, filepath.Join(gone, name))
		} else {
			err = os.Remove(from)
		}
		if err != nil {
			return err
		}
	}
	return os.RemoveAll(gone)
}

// readOwner returns "" when nobody wrote an owner down. Anything but a node id is an error: copies
// are never deleted because of a file the workshop did not write.
func readOwner(dir string) (string, error) {
	b, err := os.ReadFile(filepath.Join(dir, ownerFile)) //nolint:gosec // G304: below the workshop's own directory
	if errors.Is(err, fs.ErrNotExist) {
		return "", nil
	}
	owner := strings.TrimSpace(string(b))
	if err == nil && owner != "" && !protocol.IsUUID(owner) {
		err = fmt.Errorf("%s does not hold a node id", filepath.Join(dir, ownerFile))
	}
	return owner, err
}

// writeOwner replaces the file. It is no secret and readable for all: `pair` may run as another
// account than the service that reads it. O_EXCL: the temp file is never one that was put there.
func writeOwner(dir, nodeID string) error {
	tmp := filepath.Join(dir, ownerFile+".tmp")
	if err := os.Remove(tmp); err != nil && !errors.Is(err, fs.ErrNotExist) {
		return err
	}
	f, err := os.OpenFile(tmp, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o644) //nolint:gosec // G302, G304: see above
	if err != nil {
		return err
	}
	_, err = f.WriteString(nodeID + "\n")
	if err := errors.Join(err, f.Close()); err != nil {
		return err
	}
	return os.Rename(tmp, filepath.Join(dir, ownerFile))
}
