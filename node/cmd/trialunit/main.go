// Temporary: prints the updater unit for the CI trial.
package main

import (
	"fmt"
	"os"

	"topcoat/node/internal/service"
)

func main() { fmt.Print(service.UpdaterUnitFile(os.Args[1], os.Args[2], os.Args[3])) }
