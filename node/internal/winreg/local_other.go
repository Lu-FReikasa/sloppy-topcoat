//go:build !windows

package winreg

import (
	"context"
	"errors"
)

// Local reads HKLM; it exists on Windows only.
type Local struct{}

// Key is only meaningful on Windows.
func (Local) Key(context.Context, string) (KeyData, error) {
	return KeyData{}, errors.New("the registry exists on Windows only")
}
