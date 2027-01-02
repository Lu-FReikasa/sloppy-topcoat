package main

import (
	"flag"
	"fmt"
	"io"
	"os"
	"strconv"
	"strings"

	"topcoat/node/internal/jail"
)

// folders is a repeatable flag.
type folders []string

func (f *folders) String() string     { return strings.Join(*f, ",") }
func (f *folders) Set(v string) error { *f = append(*f, v); return nil }

// cmdJail starts a program that sees only the folders named here (D163, the Unraid plugin).
func cmdJail(args []string, stderr io.Writer) int {
	fs := flag.NewFlagSet("jail", flag.ContinueOnError)
	fs.SetOutput(stderr)
	var s jail.Spec
	var read, write, groups folders
	fs.IntVar(&s.UID, "uid", 0, "user the program runs as (not root)")
	fs.IntVar(&s.GID, "gid", 0, "its primary group (not root)")
	fs.Var(&groups, "group", "a further group ID (repeatable)")
	fs.StringVar(&s.Data, "data-dir", "", "the node's data folder, writable")
	fs.Var(&read, "read", "a folder under /mnt the program may read (repeatable)")
	fs.Var(&write, "write", "a folder under /mnt the program may change (repeatable)")
	if err := fs.Parse(args); err != nil {
		return 2
	}
	if fs.NArg() == 0 {
		fmt.Fprintln(stderr, "jail: usage: topcoat-node jail --uid N --gid N --data-dir DIR [--read DIR] [--write DIR] -- /path/to/program [args]")
		return 2
	}
	s.Read, s.Write = read, write
	for _, g := range groups {
		n, err := strconv.Atoi(g)
		if err != nil {
			fmt.Fprintln(stderr, "jail: --group wants a number")
			return 2
		}
		s.Groups = append(s.Groups, n)
	}
	err := s.Validate()
	if err == nil {
		err = jail.Enter(s, fs.Args(), os.Environ()) // returns only on an error
	}
	fmt.Fprintln(stderr, err)
	return 1
}
