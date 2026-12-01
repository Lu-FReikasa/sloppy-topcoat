package deskhelper

import (
	"context"
	"errors"
	"os"
	"path/filepath"

	"golang.org/x/sys/windows"

	"topcoat/node/internal/inputhelper"
)

// UNVERIFIED on real hardware: the pipe dial and the server check are the input helper's (D24),
// which ran on a real machine; that the Rust helper's pipe and ACL work with them is not yet seen.

const helperExe = "topcoat-desktop-helper.exe" // service.DesktopHelperExe; no import cycle

// Client asks the desktop helper of the console session.
type Client struct{}

// helperImage is the installed helper: the program file beside the node's.
func helperImage() string {
	p, err := os.Executable()
	if err != nil {
		return ""
	}
	return filepath.Join(filepath.Dir(p), helperExe)
}

// Ask sends one request to the helper of the session at the console. The context bounds it.
func (Client) Ask(ctx context.Context, req Request) (Reply, error) {
	session := windows.WTSGetActiveConsoleSessionId()
	if session == 0xFFFFFFFF {
		return Reply{}, ErrNoHelper
	}
	conn, err := inputhelper.Dial(PipeName(session), session, helperImage())
	if errors.Is(err, inputhelper.ErrNoHelper) {
		return Reply{}, ErrNoHelper
	}
	if err != nil {
		return Reply{}, err
	}
	type result struct {
		rep Reply
		err error
	}
	done := make(chan result, 1)
	go func() {
		rep, err := Ask(conn, req)
		done <- result{rep, err}
	}()
	select {
	case r := <-done:
		_ = conn.Close()
		return r.rep, r.err
	case <-ctx.Done():
		if c, ok := conn.(interface{ Cancel() }); ok {
			c.Cancel() // ends the blocked read
		}
		<-done
		_ = conn.Close()
		return Reply{}, ctx.Err()
	}
}
