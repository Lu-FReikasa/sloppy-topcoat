package workshop

import "os/exec"

// stopWithHelpers: Windows has no process groups to kill. git itself is stopped, a helper ends when
// its server answers or the connection breaks.
func stopWithHelpers(*exec.Cmd) {}
