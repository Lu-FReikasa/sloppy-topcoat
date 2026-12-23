package workshop

import (
	"errors"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"strings"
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
		if !e.IsDir() || !repoNameRe.MatchString(e.Name()) {
			continue
		}
		cfg, err := os.ReadFile(filepath.Join(dir, e.Name(), ".git", "config")) //nolint:gosec // G304: below the workshop's own directory
		if errors.Is(err, fs.ErrNotExist) {
			continue
		}
		if err != nil {
			return nil, err
		}
		if strings.Contains(string(cfg), cloneEmail) {
			names = append(names, e.Name())
		}
	}
	return names, nil
}

// SetOwner writes down which pairing the copies in dir belong to, unless that is known already.
// A directory that does not exist has no copies.
func SetOwner(dir, nodeID string) error {
	if _, err := os.Stat(dir); errors.Is(err, fs.ErrNotExist) {
		return nil
	}
	switch owner, err := readOwner(dir); {
	case err != nil:
		return err
	case owner != "":
		return nil
	}
	return writeOwner(dir, nodeID)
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
	return gone, writeOwner(dir, nodeID)
}

// deleteCopies moves each copy aside first: a copy is there as a whole or not at all, also when
// the deletion stops half way. What an earlier try left aside goes with it.
func deleteCopies(dir string, names []string) error {
	gone := filepath.Join(dir, goneDir)
	if err := os.RemoveAll(gone); err != nil {
		return err
	}
	if err := os.Mkdir(gone, 0o700); err != nil {
		return err
	}
	for _, name := range names {
		if err := os.Rename(filepath.Join(dir, name), filepath.Join(gone, name)); err != nil {
			return err
		}
	}
	return os.RemoveAll(gone)
}

func readOwner(dir string) (string, error) {
	b, err := os.ReadFile(filepath.Join(dir, ownerFile)) //nolint:gosec // G304: below the workshop's own directory
	if errors.Is(err, fs.ErrNotExist) {
		return "", nil
	}
	return strings.TrimSpace(string(b)), err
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
