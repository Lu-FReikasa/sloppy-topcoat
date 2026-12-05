package winreg

import (
	"context"
	"errors"
	"fmt"
	"io"

	"golang.org/x/sys/windows"
	"golang.org/x/sys/windows/registry"
)

// UNVERIFIED on real hardware: written and linted for Windows without a Windows machine.

// Local reads HKLM as the node service (its 64-bit view).
type Local struct{}

// Key reads one key below HKLM.
func (Local) Key(_ context.Context, path string) (KeyData, error) {
	if Forbidden(path) {
		return KeyData{}, errors.New("never read")
	}
	k, err := registry.OpenKey(registry.LOCAL_MACHINE, path, registry.QUERY_VALUE|registry.ENUMERATE_SUB_KEYS|registry.WOW64_64KEY)
	if errors.Is(err, windows.ERROR_FILE_NOT_FOUND) || errors.Is(err, windows.ERROR_PATH_NOT_FOUND) {
		return KeyData{}, ErrNotFound
	}
	if err != nil {
		return KeyData{}, err
	}
	defer k.Close()
	var out KeyData
	// n > 0 answers io.EOF when the key has fewer
	names, err := k.ReadValueNames(1000)
	if err != nil && !errors.Is(err, io.EOF) {
		return KeyData{}, err
	}
	for _, n := range names {
		if v, ok := value(k, n); ok {
			out.Values = append(out.Values, v)
		}
	}
	out.Subkeys, _ = k.ReadSubKeyNames(MaxSubkeys + 1)
	return out, nil
}

func value(k registry.Key, name string) (Value, bool) {
	_, typ, err := k.GetValue(name, nil)
	if err != nil {
		return Value{}, false
	}
	switch typ {
	case registry.SZ, registry.EXPAND_SZ:
		s, _, err := k.GetStringValue(name)
		return Value{Name: name, Type: "string", Data: s}, err == nil
	case registry.DWORD, registry.QWORD:
		n, _, err := k.GetIntegerValue(name)
		return Value{Name: name, Type: "number", Data: n}, err == nil
	case registry.MULTI_SZ:
		s, _, err := k.GetStringsValue(name)
		return Value{Name: name, Type: "strings", Data: s}, err == nil
	default:
		b, _, err := k.GetBinaryValue(name)
		if err != nil {
			// GetBinaryValue refuses other types; their type and size are enough
			n, _, _ := k.GetValue(name, nil)
			return Value{Name: name, Type: "other", Data: fmt.Sprintf("<type %d, %d bytes>", typ, n)}, true
		}
		return Value{Name: name, Type: "binary", Data: b}, true
	}
}
