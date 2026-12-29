// SPDX-License-Identifier: MIT

package main

import (
	"encoding/hex"
	"encoding/json"
	"net"
	"net/netip"
	"strconv"
	"strings"

	"github.com/otfabric/go-ads/ams"
)

// flags are the "--name value" pairs of a command. A flag is there once, but those of repeat.
type flags struct {
	values map[string]string
	many   map[string][]string
	rest   []string // behind "--"
}

// parseFlags reads the flags. The last one counts when a flag is there twice, as at the references.
func parseFlags(args []string, known []string, repeat ...string) (flags, error) {
	f := flags{values: map[string]string{}, many: map[string][]string{}}
	for i := 0; i < len(args); i += 2 {
		if args[i] == "--" {
			f.rest = args[i+1:]
			break
		}
		name, ok := strings.CutPrefix(args[i], "--")
		if !ok || name == "" {
			return f, usagef("%q is not a flag", args[i])
		}
		if !contains(known, name) && !contains(repeat, name) {
			return f, usagef("unknown flag --%s", name)
		}
		if i+1 >= len(args) {
			return f, usagef("--%s has no value", name)
		}
		if contains(repeat, name) {
			f.many[name] = append(f.many[name], args[i+1])
			continue
		}
		f.values[name] = args[i+1]
	}
	return f, nil
}

func contains(list []string, s string) bool {
	for _, v := range list {
		if v == s {
			return true
		}
	}
	return false
}

func (f flags) has(name string) bool { _, ok := f.values[name]; return ok }

func (f flags) get(name string) string { return f.values[name] }

func (f flags) need(name string) (string, error) {
	v, ok := f.values[name]
	if !ok || v == "" {
		return "", usagef("--%s is missing", name)
	}
	return v, nil
}

// number reads a decimal number in a range. Without the flag it is fallback, or an error when that is negative.
func (f flags) number(name string, low, high uint64, fallback int64) (uint64, error) {
	v, ok := f.values[name]
	if !ok {
		if fallback < 0 {
			return 0, usagef("--%s is missing", name)
		}
		return uint64(fallback), nil
	}
	return parseNumber("--"+name, v, low, high)
}

func parseNumber(what, v string, low, high uint64) (uint64, error) {
	n, err := strconv.ParseUint(v, 10, 64)
	if err != nil {
		return 0, usagef("%s: %q is not a number", what, v)
	}
	if n < low || n > high {
		return 0, usagef("%s: %d is not between %d and %d", what, n, low, high)
	}
	return n, nil
}

// hexBytes reads data that is there, and not empty.
func (f flags) hexBytes(name string) ([]byte, error) {
	v, err := f.need(name)
	if err != nil {
		return nil, err
	}
	return parseHex("--"+name, v)
}

func parseHex(what, v string) ([]byte, error) {
	b, err := hex.DecodeString(v)
	if err != nil || len(b) == 0 {
		return nil, usagef("%s: %q is not hexadecimal data", what, v)
	}
	return b, nil
}

func (f flags) netID(name string) (ams.NetID, error) {
	v, err := f.need(name)
	if err != nil {
		return ams.NetID{}, err
	}
	return parseNetID("--"+name, v)
}

// parseNetID takes six decimal numbers below 256, and nothing else that a library may accept.
func parseNetID(what, v string) (ams.NetID, error) {
	var id ams.NetID
	parts := strings.Split(v, ".")
	if len(parts) != len(id) {
		return id, usagef("%s: %q is not an AMS NetID", what, v)
	}
	for i, p := range parts {
		n, err := strconv.ParseUint(p, 10, 8)
		if err != nil || len(p) > 3 {
			return id, usagef("%s: %q is not an AMS NetID", what, v)
		}
		id[i] = byte(n)
	}
	return id, nil
}

// parseJSON reads a JSON value with its numbers as they are written.
func parseJSON(what, text string) (any, error) {
	var v any
	d := json.NewDecoder(strings.NewReader(text))
	d.UseNumber()
	if err := d.Decode(&v); err != nil || d.More() {
		return nil, usagef("%s is not JSON", what)
	}
	return plain(v), nil
}

// hostPort reads HOST:PORT.
func hostPort(what, v string) (string, error) {
	host, port, err := net.SplitHostPort(v)
	if err != nil || host == "" {
		return "", usagef("%s: %q is not HOST:PORT", what, v)
	}
	if _, err := parseNumber(what, port, 1, 65535); err != nil {
		return "", err
	}
	return v, nil
}

// routerAddress reads the address of the router of a machine: IP:PORT, or "unix:" and a path.
func routerAddress(what, v string) (string, error) {
	if path, ok := strings.CutPrefix(v, "unix:"); ok {
		if path == "" {
			return "", usagef("%s: no path", what)
		}
		return v, nil
	}
	if _, err := netip.ParseAddrPort(v); err != nil {
		return "", usagef("%s: %q is neither IP:PORT nor unix:PATH", what, v)
	}
	return v, nil
}

// networkName reads the name of a network of ADS over MQTT: the first part of each topic.
func networkName(v string) (string, error) {
	if v == "" || strings.ContainsAny(v, "+#/") {
		return "", usagef("--mqtt-network: %q is not the name of a network", v)
	}
	return v, nil
}
