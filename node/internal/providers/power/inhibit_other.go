//go:build !linux

package power

// Hold keeps the machine awake while a job runs; only Linux has it so far (the workshop runs
// there). Elsewhere it holds nothing.
func Hold(string) func() { return func() {} }
