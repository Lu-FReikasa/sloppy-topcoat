// Package jail starts a program in its own mount namespace that holds only what the root script
// releases (D163). On a host without a safe read-only user (Unraid) it draws the read and write
// boundary with the kernel, as the containers of D132 did.
package jail

import (
	"errors"
	"fmt"
	"path"
	"slices"
	"strings"
)

// Spec says what the program sees and who it runs as. Every folder keeps its host path.
type Spec struct {
	UID    int
	GID    int
	Groups []int
	// Data is the node's data folder (its identity key and config), writable.
	Data string
	// Read and Write are the released folders. A Write folder may lie inside a Read folder.
	Read  []string
	Write []string
}

// neverWritten are Unraid's shares of the system itself: other programs run what lies in them.
var neverWritten = []string{"appdata", "system", "domains", "isos"}

// Validate refuses a spec that would release more than folders under /mnt.
func (s Spec) Validate() error {
	if s.UID <= 0 || s.GID <= 0 || slices.ContainsFunc(s.Groups, func(g int) bool { return g <= 0 }) {
		return errors.New("jail spec: uid, gid and groups must not be root")
	}
	// the data folder holds the node's key: never on a user share (D132 section 1). The plugin
	// hands it to the node's user, so it is never a whole pool either.
	if err := released(s.Data); err != nil {
		return fmt.Errorf("jail spec: data: %w", err)
	}
	if strings.HasPrefix(s.Data+"/", "/mnt/user/") {
		return errors.New("jail spec: data must not lie on a user share")
	}
	for _, p := range s.Read {
		if err := released(p); err != nil {
			return fmt.Errorf("jail spec: read: %w", err)
		}
	}
	for _, p := range s.Write {
		if err := released(p); err != nil {
			return fmt.Errorf("jail spec: write: %w", err)
		}
		if slices.Contains(neverWritten, strings.Split(p, "/")[3]) {
			return fmt.Errorf("jail spec: write: %s belongs to the system", p)
		}
	}
	return nil
}

func folder(p string) error {
	if p == "" || !path.IsAbs(p) || path.Clean(p) != p || p == "/" {
		return fmt.Errorf("%q is not a clean absolute folder", p)
	}
	return nil
}

// released wants at least /mnt/<pool or user>/<share>: never a whole pool, disk or all shares.
func released(p string) error {
	if err := folder(p); err != nil {
		return err
	}
	if parts := strings.Split(p, "/"); len(parts) < 4 || parts[1] != "mnt" {
		return fmt.Errorf("%q: only folders like /mnt/user/<share> can be released", p)
	}
	return nil
}
