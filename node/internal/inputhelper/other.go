//go:build !windows

package inputhelper

import (
	"errors"
	"io"
	"time"
)

var errWindowsOnly = errors.New("the input helper exists on Windows only")

// Run is only meaningful on Windows.
func Run(string, func(string, ...any)) error { return errWindowsOnly }

// IdleFromHelper is only meaningful on Windows.
func IdleFromHelper(uint32) (time.Duration, error) { return 0, errWindowsOnly }

// Dial is only meaningful on Windows.
func Dial(string, uint32, string) (io.ReadWriteCloser, error) { return nil, errWindowsOnly }
