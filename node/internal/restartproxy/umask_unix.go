//go:build !windows

package restartproxy

import (
	"net"
	"syscall"
)

// listenPrivate binds the socket with umask 0177, so it is created as 0600.
func listenPrivate(sock string) (net.Listener, error) {
	old := syscall.Umask(0o177)
	defer syscall.Umask(old)
	return net.Listen("unix", sock)
}
