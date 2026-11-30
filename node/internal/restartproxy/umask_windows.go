package restartproxy

import "net"

// listenPrivate: Windows has no umask; the proxy is a Linux tool (Docker's socket), this only
// keeps the package building.
func listenPrivate(sock string) (net.Listener, error) {
	return net.Listen("unix", sock)
}
