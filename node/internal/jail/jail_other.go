//go:build !linux

package jail

import "errors"

// Enter exists only on Linux.
func Enter(Spec, []string, []string) error { return errors.New("jail: only on Linux") }
