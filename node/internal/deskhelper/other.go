//go:build !windows

package deskhelper

import (
	"context"
	"errors"
)

// Client asks the desktop helper; it exists on Windows only.
type Client struct{}

// Ask is only meaningful on Windows.
func (Client) Ask(context.Context, Request) (Reply, error) {
	return Reply{}, errors.New("the desktop helper exists on Windows only")
}
