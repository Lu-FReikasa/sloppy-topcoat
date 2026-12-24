//go:build !windows

package workshop

import (
	"errors"
	"os"
	"os/exec"
	"syscall"
)

// stopWithHelpers makes the end of the command's context stop git's helper processes too. git
// alone would leave its https helper behind, waiting for a silent server with the credential in
// its environment, and what still writes would be in the way of deleting a half-made clone.
func stopWithHelpers(cmd *exec.Cmd) {
	cmd.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}
	cmd.Cancel = func() error {
		err := syscall.Kill(-cmd.Process.Pid, syscall.SIGKILL)
		if errors.Is(err, syscall.ESRCH) {
			return os.ErrProcessDone
		}
		return err
	}
}
