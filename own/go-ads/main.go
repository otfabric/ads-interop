// SPDX-License-Identifier: MIT

// Command ads-interop is the adapter "otfabric": OT Fabric's own library,
// github.com/otfabric/go-ads, behind the container contract of the harness
// (docs/CONTAINER_CONTRACT.md). It is not a reference: the harness keeps it
// apart from the independent implementations, see own/go-ads/README.md.
package main

import (
	"encoding/json"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"sync"
)

const adapterName = "otfabric"

// Set by the build: the version of the image, and the release of the library it was built from.
var (
	adapterVersion   = "dev"
	upstreamVersion  = "0.0.0"
	upstreamRevision = ""
)

// Exit codes of the contract.
const (
	exitOK          = 0
	exitADS         = 1
	exitUsage       = 2
	exitUnsupported = 3
	exitTimeout     = 4
	exitProtocol    = 5
	exitConnect     = 6
)

// The operations of the contract, in its order.
var operations = []string{
	"device-info", "state", "read", "write", "read-raw", "write-raw", "read-value", "symbols", "notify", "sum-read", "sum-write",
	"sum-read-write", "call", "identify", "add-route", "write-control", "read-write", "write-value", "read-by-name", "symbol-info",
	"types", "symbol-version", "subscribe", "sum-read-ex", "sum-read-ex2", "sum-handles", "sum-notify", "file-read", "file-write",
	"file-delete", "file-list", "file-append", "file-rename", "system-state", "tool", "log-messages", "switch-route",
}

// What the client does not have: the library has no command-line program of its makers in this image.
var clientUnsupported = map[string]string{
	"tool": "the image has no command-line program: the one for the library is another repository, and is not part of it",
}

// What the server has an answer for. It has the logger and the route service of the library too, but the contract
// says nothing about what a server does with them, so they are not declared.
var serverOperations = []string{
	"device-info", "state", "read", "write", "read-raw", "write-raw", "read-value", "symbols", "notify", "sum-read", "sum-write",
	"sum-read-write", "call", "identify", "add-route", "write-control", "read-write", "write-value", "read-by-name", "symbol-info",
	"types", "symbol-version", "subscribe", "sum-read-ex", "sum-read-ex2", "sum-handles", "sum-notify", "file-read", "file-write",
	"file-delete", "file-list", "file-append", "file-rename", "system-state",
}

var fixtureNames = []string{"baseline", "files", "methods", "shapes", "transactions", "transactions-other-layout", "types"}

func clientOperations() []string {
	return slices.DeleteFunc(slices.Clone(operations), func(o string) bool { _, no := clientUnsupported[o]; return no })
}

// usageError is an invocation that the contract refuses: exit 2, and nothing on stdout.
type usageError string

func (e usageError) Error() string { return string(e) }

func usagef(format string, args ...any) error { return usageError(fmt.Sprintf(format, args...)) }

var (
	stdout   io.Writer = os.Stdout
	stderr   io.Writer = os.Stderr
	printing sync.Mutex
)

// emit prints one JSON document on a line of its own.
func emit(v any) {
	var b strings.Builder
	e := json.NewEncoder(&b)
	e.SetEscapeHTML(false)
	if err := e.Encode(v); err != nil {
		panic(err) // a document that the adapter itself made
	}
	printing.Lock()
	defer printing.Unlock()
	_, _ = io.WriteString(stdout, b.String())
}

func main() { os.Exit(run(os.Args[1:])) }

func run(args []string) int {
	if len(args) == 0 {
		return usage("no command")
	}
	switch args[0] {
	case "version":
		if len(args) != 1 {
			return usage("version takes no arguments")
		}
		_, _ = fmt.Fprintf(stdout, "%s %s (go-ads %s)\n", adapterName, adapterVersion, upstreamVersion)
		return exitOK
	case "print-capabilities":
		if len(args) != 1 {
			return usage("print-capabilities takes no arguments")
		}
		emit(capabilities())
		return exitOK
	case "print-fixture":
		return printFixture(args[1:])
	case "client":
		return runClient(args[1:])
	case "server":
		return runServer(args[1:])
	case "tls-target":
		// The library has no test target for others: its own tests use its server.
		_, _ = fmt.Fprintln(stderr, "ads-interop: the library has no tls-target")
		return exitUnsupported
	}
	return usage("unknown command " + args[0])
}

func usage(why string) int {
	_, _ = fmt.Fprintln(stderr, "ads-interop: "+why)
	_, _ = fmt.Fprintln(stderr, "usage: ads-interop server|client <operation>|print-capabilities|print-fixture [NAME]|version; see docs/CONTAINER_CONTRACT.md")
	return exitUsage
}

type upstream struct {
	Name              string `json:"name"`
	Version           string `json:"version"`
	Revision          string `json:"revision,omitempty"`
	License           string `json:"license"`
	IndependentEngine bool   `json:"independentEngine"`
}

type capabilityDocument struct {
	SchemaVersion    string              `json:"schemaVersion"`
	Adapter          string              `json:"adapter"`
	AdapterVersion   string              `json:"adapterVersion"`
	Protocol         string              `json:"protocol"`
	Upstream         upstream            `json:"upstream"`
	Roles            map[string]bool     `json:"roles"`
	ClientOperations []string            `json:"clientOperations"`
	ServerOperations []string            `json:"serverOperations"`
	Fixtures         []string            `json:"fixtures"`
	SecureAds        map[string][]string `json:"secureAds"`
	LocalRouter      map[string][]string `json:"localRouter"`
	MQTT             []string            `json:"mqtt"`
	TCP              bool                `json:"tcp"`
}

// capabilities is what the adapter declares. independentEngine is false: this is the library that the
// harness exists to test, so a pass with it is no evidence of interoperability with anything else.
func capabilities() capabilityDocument {
	return capabilityDocument{
		SchemaVersion: "1.0", Adapter: adapterName, AdapterVersion: adapterVersion, Protocol: "ads",
		Upstream: upstream{Name: "go-ads", Version: strings.TrimPrefix(upstreamVersion, "v"), Revision: upstreamRevision, License: "MIT", IndependentEngine: false},
		Roles:    map[string]bool{"server": true, "client": true}, ClientOperations: clientOperations(), ServerOperations: serverOperations,
		Fixtures: fixtureNames,
		// The server knows a client by its NetID and its certificate, so a login cannot be expressed with the flags of
		// the contract, and the library has no test target.
		SecureAds:   map[string][]string{"client": {"shared-ca", "fingerprint"}, "server": {"shared-ca"}, "login": {"client"}},
		LocalRouter: map[string][]string{"client": {"tcp", "unix"}, "server": {"tcp", "unix"}, "router": {"tcp", "unix"}},
		MQTT:        []string{"client", "server"}, TCP: true,
	}
}

// fixtureDir is where the image has the fixtures of the harness.
func fixtureDir() string {
	if d := os.Getenv("ADS_INTEROP_FIXTURES"); d != "" {
		return d
	}
	return "/fixtures"
}

// readFixture returns the bytes of a fixture that the server can play.
func readFixture(name string) ([]byte, error) {
	if !slices.Contains(fixtureNames, name) {
		return nil, fmt.Errorf("no fixture %q", name)
	}
	return os.ReadFile(filepath.Join(fixtureDir(), name, "fixture.json"))
}

func printFixture(args []string) int {
	name := "baseline"
	switch len(args) {
	case 0:
	case 1:
		name = args[0]
	default:
		return usage("print-fixture takes one name")
	}
	b, err := readFixture(name)
	if err != nil {
		_, _ = fmt.Fprintln(stderr, "ads-interop:", err)
		return 1
	}
	_, _ = stdout.Write(b)
	return exitOK
}
