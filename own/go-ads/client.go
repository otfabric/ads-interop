// SPDX-License-Identifier: MIT

package main

import (
	"bytes"
	"context"
	"crypto/tls"
	"crypto/x509"
	"encoding/hex"
	"errors"
	"fmt"
	"net"
	"os"
	"strings"
	"sync"
	"time"

	"github.com/otfabric/go-ads/adscodec"
	"github.com/otfabric/go-ads/adsmqtt"
	"github.com/otfabric/go-ads/ams"
	"github.com/otfabric/go-ads/client"
	"github.com/otfabric/go-ads/discovery"
	"github.com/otfabric/go-ads/secure"
)

// The flags that say where the device is, for every operation.
var addressFlags = []string{"host", "port", "target-netid", "target-port", "local-netid", "timeout-ms", "tls-cert", "tls-ca",
	"tls-fingerprint", "tls-user", "tls-password", "local-router", "mqtt", "mqtt-network"}

// The flags of each operation. One with "?" may be left out.
var operationFlags = map[string][]string{
	"device-info": {}, "state": {}, "symbols": {}, "types": {}, "symbol-version": {}, "identify": {}, "system-state": {},
	"read": {"symbol", "length"}, "write": {"symbol", "data"}, "read-raw": {"index-group", "index-offset", "length"},
	"write-raw": {"index-group", "index-offset", "data"}, "read-value": {"symbol"}, "write-value": {"symbol", "value"},
	"notify": {"symbol", "data"}, "sum-read": {"items"}, "sum-read-ex": {"items"}, "sum-read-ex2": {"items"}, "sum-write": {"items"},
	"sum-read-write": {"items"}, "sum-handles": {"symbols"}, "sum-notify": {"items"}, "call": {"symbol", "method", "arguments"},
	"add-route": {"route-name", "route-address", "username", "password"}, "write-control": {"ads-state", "device-state", "data?"},
	"read-write": {"index-group", "index-offset", "length", "data"}, "read-by-name": {"symbol", "length"}, "symbol-info": {"symbol"},
	"subscribe": {"symbol", "mode", "cycle-ms", "max-delay-ms", "count", "writes?"}, "file-read": {"path"}, "file-write": {"path", "data"},
	"file-delete": {"path"}, "file-list": {"path"}, "file-append": {"path", "data"}, "file-rename": {"path", "to", "overwrite?"},
	"log-messages": {"count"}, "switch-route": {"route", "switch"},
}

const maxLength = 1 << 20

// session is the connection of one operation, and what it asks.
type session struct {
	c       *client.Client
	d       *client.Device
	target  ams.Addr
	timeout time.Duration
}

// work does an operation with a connection. Everything that can be wrong with the flags was found before.
type work func(ctx context.Context, s *session) (any, error)

// connectError is a failure to reach the device or the broker at all.
type connectError struct{ err error }

func (e connectError) Error() string { return e.err.Error() }
func (e connectError) Unwrap() error { return e.err }

// unsupportedError is something that the library does not have.
type unsupportedError string

func (e unsupportedError) Error() string { return string(e) }

type resultError struct {
	Code     string  `json:"code"`
	ADSError *uint32 `json:"adsError"`
	Message  string  `json:"message"`
}

type resultDocument struct {
	SchemaVersion string       `json:"schemaVersion"`
	Adapter       string       `json:"adapter"`
	Operation     string       `json:"operation"`
	OK            bool         `json:"ok"`
	Result        any          `json:"result"`
	Error         *resultError `json:"error"`
}

func succeed(operation string, result any) int {
	emit(resultDocument{SchemaVersion: "1.0", Adapter: adapterName, Operation: operation, OK: true, Result: result})
	return exitOK
}

// fail prints why an operation failed, and returns the exit code for it.
func fail(operation string, err error) int {
	code, status, number := classify(err)
	e := &resultError{Code: code, Message: err.Error()}
	if code == "ads-error" {
		e.ADSError = &number
	}
	emit(resultDocument{SchemaVersion: "1.0", Adapter: adapterName, Operation: operation, Error: e})
	return status
}

// classify maps an error of the library to the codes of the contract. An answer of the device with an
// error code counts before anything else that the error says.
func classify(err error) (code string, status int, adsError uint32) {
	var (
		number      adscodec.ReturnCode
		unsupported unsupportedError
		connect     connectError
		op          *net.OpError
	)
	switch {
	case errors.As(err, &unsupported):
		return "unsupported", exitUnsupported, 0
	case errors.As(err, &number) && number != adscodec.CodeOK:
		return "ads-error", exitADS, uint32(number)
	case errors.As(err, &connect), errors.As(err, &op) && op.Op == "dial":
		return "connect-failed", exitConnect, 0
	case errors.Is(err, client.ErrTimeout), errors.Is(err, context.DeadlineExceeded), errors.Is(err, os.ErrDeadlineExceeded):
		return "timeout", exitTimeout, 0
	}
	return "protocol-error", exitProtocol, 0
}

func runClient(args []string) int {
	if len(args) == 0 {
		return usage("no operation")
	}
	operation := args[0]
	if !contains(operations, operation) {
		return usage("unknown operation " + operation)
	}
	// An operation that the adapter does not have is unsupported, whatever its flags.
	if why, no := clientUnsupported[operation]; no {
		return fail(operation, unsupportedError(why))
	}
	var own, optional []string
	for _, name := range operationFlags[operation] {
		if short, ok := strings.CutSuffix(name, "?"); ok {
			name, optional = short, append(optional, short)
		}
		own = append(own, name)
	}
	f, err := parseFlags(args[1:], append(own, addressFlags...))
	if err == nil {
		for _, name := range own {
			if !f.has(name) && !contains(optional, name) {
				err = usagef("--%s is missing", name)
				break
			}
		}
	}
	var (
		do work
		to *destination
	)
	if err == nil {
		to, err = parseDestination(operation, f)
	}
	if err == nil {
		do, err = prepare(operation, f, to)
	}
	if err != nil {
		var u usageError
		if errors.As(err, &u) {
			return usage(err.Error())
		}
		return fail(operation, err)
	}
	result, err := to.run(do)
	if err != nil {
		return fail(operation, err)
	}
	return succeed(operation, result)
}

// destination is where an operation goes, as the flags say.
type destination struct {
	udp      bool
	host     string // of UDP
	address  string // for Dial: HOST:PORT, or that of the router of this machine
	local    bool
	broker   string
	network  string
	target   ams.Addr
	source   ams.NetID
	timeout  time.Duration
	tls      *secure.Client
	login    *secure.Login
	tlsFiles [2]string
}

func parseDestination(operation string, f flags) (*destination, error) {
	to := &destination{udp: operation == "identify" || operation == "add-route"}
	ms, err := f.number("timeout-ms", 1, 3_600_000, 5000)
	if err != nil {
		return nil, err
	}
	to.timeout = time.Duration(ms) * time.Millisecond
	secured := f.has("tls-cert") || f.has("tls-ca") || f.has("tls-fingerprint") || f.has("tls-user") || f.has("tls-password")
	switch {
	case f.has("local-router"):
		if to.address, err = routerAddress("--local-router", f.get("local-router")); err != nil {
			return nil, err
		}
		for _, name := range []string{"host", "port", "local-netid", "mqtt", "mqtt-network", "tls-cert", "tls-ca", "tls-fingerprint", "tls-user", "tls-password"} {
			if f.has(name) {
				return nil, usagef("--%s does not go with --local-router: the router of the machine knows the way", name)
			}
		}
		if to.udp {
			return nil, usagef("%s is on UDP, and not for a program at a router", operation)
		}
		to.local = true
	case f.has("mqtt"):
		if to.broker, err = hostPort("--mqtt", f.get("mqtt")); err != nil {
			return nil, err
		}
		for _, name := range []string{"host", "port"} {
			if f.has(name) {
				return nil, usagef("--%s does not go with --mqtt", name)
			}
		}
		if secured {
			return nil, usagef("the --tls- flags do not go with --mqtt")
		}
		if !f.has("mqtt-network") {
			return nil, usagef("--mqtt needs --mqtt-network")
		}
		if to.network, err = networkName(f.get("mqtt-network")); err != nil {
			return nil, err
		}
		if to.udp {
			return nil, usagef("%s is on UDP, and not over MQTT", operation)
		}
	default:
		if f.has("mqtt-network") {
			return nil, usagef("--mqtt-network needs --mqtt")
		}
		host, err := f.need("host")
		if err != nil {
			return nil, err
		}
		fallback := int64(48898)
		if secured {
			fallback = 8016
		}
		port, err := f.number("port", 1, 65535, fallback)
		if err != nil {
			return nil, err
		}
		to.host, to.address = host, net.JoinHostPort(host, fmt.Sprint(port))
	}
	if to.target.NetID, err = f.netID("target-netid"); err != nil {
		return nil, err
	}
	port, err := f.number("target-port", 0, 65535, -1)
	if err != nil {
		return nil, err
	}
	to.target.Port = uint16(port)
	if !to.local {
		if to.source, err = f.netID("local-netid"); err != nil {
			return nil, err
		}
	}
	if secured {
		if err := to.secure(f); err != nil {
			return nil, err
		}
	}
	return to, nil
}

// secure reads the flags of Secure ADS. The files are read when the connection is made.
func (to *destination) secure(f flags) error {
	if to.udp {
		return usagef("UDP has no TLS")
	}
	cert, err := f.need("tls-cert")
	if err != nil {
		return usagef("the --tls- flags need --tls-cert")
	}
	if f.has("tls-ca") == f.has("tls-fingerprint") {
		return usagef("--tls-cert needs either --tls-ca or --tls-fingerprint")
	}
	if f.has("tls-user") != f.has("tls-password") {
		return usagef("--tls-user and --tls-password go together")
	}
	to.tls, to.tlsFiles = &secure.Client{}, [2]string{cert, f.get("tls-ca")}
	if f.has("tls-fingerprint") {
		pin, err := secure.ParseFingerprint(f.get("tls-fingerprint"))
		if err != nil || len(f.get("tls-fingerprint")) != 64 {
			return usagef("--tls-fingerprint is not 64 hexadecimal digits")
		}
		to.tls.Fingerprints = []secure.Fingerprint{pin}
	}
	if f.has("tls-user") {
		if !f.has("tls-fingerprint") {
			return usagef("a login needs --tls-fingerprint: the password is sent to a certificate that is known only")
		}
		login := secure.NewLogin(f.get("tls-user"), f.get("tls-password"))
		to.login = &login
	}
	return nil
}

// run connects, does the work and closes.
func (to *destination) run(do work) (any, error) {
	ctx := context.Background()
	s := &session{target: to.target, timeout: to.timeout}
	if to.udp {
		return do(ctx, s)
	}
	// The .NET packages of Beckhoff send a notification with a length that is 4 too small. The library
	// refuses that unless it is told to accept it; see own/go-ads/README.md.
	opts := []client.Option{client.WithRequestTimeout(to.timeout), client.WithCompatibility(client.DotNetNotificationLength)}
	dial, cancel := context.WithTimeout(ctx, to.timeout)
	defer cancel()
	var err error
	switch {
	case to.local:
		s.c, err = client.Dial(dial, to.address, append(opts, client.WithRegistration(0))...)
	case to.broker != "":
		cfg := adsmqtt.Config{Address: to.broker, Network: to.network, NetID: to.source, InsecurePlain: true, Name: "ads-interop", Timeout: to.timeout}
		if s.c, err = adsmqtt.Dial(dial, cfg, opts...); err != nil && !errors.Is(err, adsmqtt.ErrConfig) {
			err = connectError{err}
		}
	default:
		// Each run is a process of its own, so the number of the process tells the runs of one machine apart.
		opts = append(opts, client.WithLocalAddr(ams.Addr{NetID: to.source, Port: uint16(32768 + os.Getpid()%16384)}))
		if to.tls != nil {
			if err := to.loadTLS(); err != nil {
				return nil, err
			}
			opts = append(opts, client.WithTLS(*to.tls))
			if to.login != nil {
				if _, err := client.RegisterSecure(dial, to.address, to.target.NetID, *to.login, opts...); err != nil {
					return nil, fmt.Errorf("login: %w", err)
				}
			}
		}
		s.c, err = client.Dial(dial, to.address, opts...)
	}
	if err != nil {
		return nil, err
	}
	defer func() { _ = s.c.Close() }()
	s.d = s.c.Device(to.target)
	return do(ctx, s)
}

func (to *destination) loadTLS() error {
	var err error
	if to.tls.Certificate, err = tls.LoadX509KeyPair(to.tlsFiles[0], to.tlsFiles[0]); err != nil {
		return fmt.Errorf("--tls-cert: %w", err)
	}
	if to.tlsFiles[1] == "" {
		return nil
	}
	pem, err := os.ReadFile(to.tlsFiles[1])
	if err != nil {
		return fmt.Errorf("--tls-ca: %w", err)
	}
	if to.tls.Roots = x509.NewCertPool(); !to.tls.Roots.AppendCertsFromPEM(pem) {
		return errors.New("--tls-ca: no certificate in the file")
	}
	return nil
}

// ---- the operations ------------------------------------------------------------

type dataResult struct {
	Data string `json:"data"`
}

type nothing struct{}

type versionResult struct {
	Major uint8  `json:"major"`
	Minor uint8  `json:"minor"`
	Build uint16 `json:"build"`
}

type symbolResult struct {
	Name        string `json:"name"`
	Type        string `json:"type"`
	Size        uint32 `json:"size"`
	IndexGroup  uint32 `json:"indexGroup"`
	IndexOffset uint32 `json:"indexOffset"`
}

func entry(s adscodec.Symbol) symbolResult {
	return symbolResult{Name: s.Name, Type: s.Type, Size: s.Size, IndexGroup: s.Group, IndexOffset: s.Offset}
}

type itemResult struct {
	ADSError uint32  `json:"adsError"`
	Data     *string `json:"data,omitempty"`
}

// codeOf is the ADS error of one item. An item fails with a code of the device, or the whole command failed.
func codeOf(err error) (uint32, error) {
	if err == nil {
		return 0, nil
	}
	var code adscodec.ReturnCode
	if errors.As(err, &code) && code != adscodec.CodeOK {
		return uint32(code), nil
	}
	return 0, err
}

func blocks(results []adscodec.SumResult, err error) (any, error) {
	if err != nil {
		return nil, err
	}
	items := make([]itemResult, len(results))
	for i, r := range results {
		data := ""
		if r.Code == adscodec.CodeOK {
			data = hex.EncodeToString(r.Data)
		}
		items[i] = itemResult{ADSError: uint32(r.Code), Data: &data}
	}
	return map[string]any{"items": items}, nil
}

func codes(results []adscodec.SumResult) []itemResult {
	items := make([]itemResult, len(results))
	for i, r := range results {
		items[i] = itemResult{ADSError: uint32(r.Code)}
	}
	return items
}

// items reads the items of a sum command, each with a number of parts.
func items(f flags, parts int) ([][]string, error) {
	v, err := f.need("items")
	if err != nil {
		return nil, err
	}
	var out [][]string
	for _, item := range strings.Split(v, ",") {
		p := strings.Split(item, ":")
		if len(p) != parts {
			return nil, usagef("--items: %q has the wrong form", item)
		}
		out = append(out, p)
	}
	return out, nil
}

func itemNumber(v string) (uint32, error) {
	n, err := parseNumber("--items", v, 0, 1<<32-1)
	return uint32(n), err
}

func itemLength(v string) (uint32, error) {
	n, err := parseNumber("--items", v, 1, maxLength)
	return uint32(n), err
}

func readItems(f flags) ([]adscodec.ReadRequest, error) {
	list, err := items(f, 3)
	if err != nil {
		return nil, err
	}
	out := make([]adscodec.ReadRequest, len(list))
	for i, p := range list {
		var e1, e2, e3 error
		out[i].Group, e1 = itemNumber(p[0])
		out[i].Offset, e2 = itemNumber(p[1])
		out[i].Length, e3 = itemLength(p[2])
		if err := errors.Join(e1, e2, e3); err != nil {
			return nil, usagef("%v", err)
		}
	}
	return out, nil
}

// address reads --index-group and --index-offset.
func address(f flags) (group, offset uint32, err error) {
	g, err1 := f.number("index-group", 0, 1<<32-1, -1)
	o, err2 := f.number("index-offset", 0, 1<<32-1, -1)
	if err1 != nil {
		return 0, 0, err1
	}
	return uint32(g), uint32(o), err2
}

func length(f flags) (int, error) {
	n, err := f.number("length", 1, maxLength, -1)
	return int(n), err
}

// prepare reads the flags of an operation and returns what it does.
func prepare(operation string, f flags, to *destination) (work, error) {
	symbol := f.get("symbol")
	if contains(operationFlags[operation], "symbol") && symbol == "" {
		return nil, usagef("--symbol is empty")
	}
	switch operation {
	case "device-info":
		return func(ctx context.Context, s *session) (any, error) {
			info, err := s.d.Info(ctx)
			return map[string]any{"name": info.Name, "version": versionResult{info.Major, info.Minor, info.Build}}, err
		}, nil
	case "state":
		return func(ctx context.Context, s *session) (any, error) {
			state, err := s.d.State(ctx)
			return map[string]any{"adsState": uint16(state.ADS), "deviceState": state.Device}, err
		}, nil
	case "read":
		if _, err := length(f); err != nil {
			return nil, err
		}
		return func(ctx context.Context, s *session) (any, error) {
			h, err := s.d.Open(ctx, symbol)
			if err != nil {
				return nil, err
			}
			defer func() { _ = h.Close(ctx) }()
			b, err := h.Read(ctx)
			return dataResult{hex.EncodeToString(b)}, err
		}, nil
	case "write":
		data, err := f.hexBytes("data")
		if err != nil {
			return nil, err
		}
		return func(ctx context.Context, s *session) (any, error) {
			h, err := s.d.Open(ctx, symbol)
			if err != nil {
				return nil, err
			}
			defer func() { _ = h.Close(ctx) }()
			return nothing{}, h.Write(ctx, data)
		}, nil
	case "read-raw":
		group, offset, err := address(f)
		if err != nil {
			return nil, err
		}
		n, err := length(f)
		if err != nil {
			return nil, err
		}
		return func(ctx context.Context, s *session) (any, error) {
			b, err := s.d.Read(ctx, group, offset, n)
			return dataResult{hex.EncodeToString(b)}, err
		}, nil
	case "write-raw":
		group, offset, err := address(f)
		if err != nil {
			return nil, err
		}
		data, err := f.hexBytes("data")
		if err != nil {
			return nil, err
		}
		return func(ctx context.Context, s *session) (any, error) {
			return nothing{}, s.d.Write(ctx, group, offset, data)
		}, nil
	case "read-write":
		group, offset, err := address(f)
		if err != nil {
			return nil, err
		}
		n, err := length(f)
		if err != nil {
			return nil, err
		}
		data, err := f.hexBytes("data")
		if err != nil {
			return nil, err
		}
		return func(ctx context.Context, s *session) (any, error) {
			b, err := s.d.ReadWrite(ctx, group, offset, n, data)
			return dataResult{hex.EncodeToString(b)}, err
		}, nil
	case "read-by-name":
		n, err := length(f)
		if err != nil {
			return nil, err
		}
		return func(ctx context.Context, s *session) (any, error) {
			b, err := s.d.ReadByName(ctx, symbol, n)
			return dataResult{hex.EncodeToString(b)}, err
		}, nil
	case "write-control":
		state, err := f.number("ads-state", 0, 65535, -1)
		if err != nil {
			return nil, err
		}
		device, err := f.number("device-state", 0, 65535, -1)
		if err != nil {
			return nil, err
		}
		var data []byte
		if f.has("data") {
			if data, err = f.hexBytes("data"); err != nil {
				return nil, err
			}
		}
		return func(ctx context.Context, s *session) (any, error) {
			return nothing{}, s.d.WriteControl(ctx, adscodec.State(state), uint16(device), data)
		}, nil
	case "symbols":
		return func(ctx context.Context, s *session) (any, error) {
			list, err := s.d.Symbols(ctx)
			out := make([]symbolResult, len(list))
			for i := range list {
				out[i] = entry(list[i])
			}
			return map[string]any{"symbols": out}, err
		}, nil
	case "symbol-info":
		return func(ctx context.Context, s *session) (any, error) {
			v, err := s.d.Symbol(ctx, symbol)
			return entry(v), err
		}, nil
	case "symbol-version":
		return func(ctx context.Context, s *session) (any, error) {
			r, err := s.d.Revision(ctx)
			return map[string]any{"version": r.SymbolVersion}, err
		}, nil
	case "types":
		return typesOf, nil
	case "read-value":
		return func(ctx context.Context, s *session) (any, error) { return readValue(ctx, s, symbol) }, nil
	case "write-value":
		value, err := parseJSON("--value", f.get("value"))
		if err != nil {
			return nil, err
		}
		return func(ctx context.Context, s *session) (any, error) {
			return nothing{}, writeValue(ctx, s, symbol, value)
		}, nil
	case "call":
		method, err := f.need("method")
		if err != nil {
			return nil, err
		}
		arguments, err := parseJSON("--arguments", f.get("arguments"))
		if err != nil {
			return nil, err
		}
		inputs, ok := arguments.(map[string]any)
		if !ok {
			return nil, usagef("--arguments is not a JSON object")
		}
		return func(ctx context.Context, s *session) (any, error) { return call(ctx, s, symbol, method, inputs) }, nil
	case "notify":
		data, err := f.hexBytes("data")
		if err != nil {
			return nil, err
		}
		return func(ctx context.Context, s *session) (any, error) {
			samples, err := watch(ctx, s, symbol, client.SubscribeRequest{Length: len(data), Mode: adscodec.TransOnChange, Cycle: 50 * time.Millisecond}, 2, [][]byte{data})
			out := make([]string, len(samples))
			for i := range samples {
				out[i] = hex.EncodeToString(samples[i].Data)
			}
			return map[string]any{"samples": out}, err
		}, nil
	case "subscribe":
		return subscribe(f, symbol)
	case "sum-read", "sum-read-ex", "sum-read-ex2":
		list, err := readItems(f)
		if err != nil {
			return nil, err
		}
		return func(ctx context.Context, s *session) (any, error) {
			switch operation {
			case "sum-read-ex":
				return blocks(s.d.SumReadEx(ctx, list))
			case "sum-read-ex2":
				return blocks(s.d.SumReadEx2(ctx, list))
			}
			return blocks(s.d.SumRead(ctx, list))
		}, nil
	case "sum-write":
		list, err := items(f, 3)
		if err != nil {
			return nil, err
		}
		requests := make([]adscodec.WriteRequest, len(list))
		for i, p := range list {
			var e1, e2, e3 error
			requests[i].Group, e1 = itemNumber(p[0])
			requests[i].Offset, e2 = itemNumber(p[1])
			requests[i].Data, e3 = parseHex("--items", p[2])
			if err := errors.Join(e1, e2, e3); err != nil {
				return nil, usagef("%v", err)
			}
		}
		return func(ctx context.Context, s *session) (any, error) {
			results, err := s.d.SumWrite(ctx, requests)
			return map[string]any{"items": codes(results)}, err
		}, nil
	case "sum-read-write":
		list, err := items(f, 4)
		if err != nil {
			return nil, err
		}
		requests := make([]adscodec.ReadWriteRequest, len(list))
		for i, p := range list {
			var e1, e2, e3, e4 error
			requests[i].Group, e1 = itemNumber(p[0])
			requests[i].Offset, e2 = itemNumber(p[1])
			requests[i].ReadLength, e3 = itemLength(p[2])
			requests[i].Data, e4 = parseHex("--items", p[3])
			if err := errors.Join(e1, e2, e3, e4); err != nil {
				return nil, usagef("%v", err)
			}
		}
		return func(ctx context.Context, s *session) (any, error) { return blocks(s.d.SumReadWrite(ctx, requests)) }, nil
	case "sum-handles":
		names := strings.Split(f.get("symbols"), ",")
		if contains(names, "") {
			return nil, usagef("--symbols has an empty name")
		}
		return func(ctx context.Context, s *session) (any, error) { return sumHandles(ctx, s, names) }, nil
	case "sum-notify":
		list, err := readItems(f)
		if err != nil {
			return nil, err
		}
		return func(ctx context.Context, s *session) (any, error) { return sumNotify(ctx, s, list) }, nil
	case "identify":
		return func(ctx context.Context, s *session) (any, error) {
			d, err := discovery.Identify(ctx, to.host, discovery.WithTimeout(to.timeout))
			if err != nil {
				return nil, err
			}
			return map[string]any{"netId": d.Addr.NetID.String(), "name": d.Name, "version": versionResult{d.Version.Major, d.Version.Minor, d.Version.Build}}, nil
		}, nil
	case "add-route":
		route := discovery.Route{Name: f.get("route-name"), NetID: to.source, Address: f.get("route-address"), UserName: f.get("username"), Password: f.get("password")}
		if route.Name == "" || route.Address == "" {
			return nil, usagef("--route-name and --route-address are not empty")
		}
		return func(ctx context.Context, s *session) (any, error) {
			// The contract has this one password, for tests: it is sent in clear, as the protocol has it.
			return nothing{}, discovery.AddRoute(ctx, to.host, route, discovery.InsecureSendPasswordInClear(), discovery.WithTimeout(to.timeout))
		}, nil
	case "file-read", "file-write", "file-append", "file-delete", "file-list", "file-rename":
		return files(operation, f)
	case "system-state":
		return func(ctx context.Context, s *session) (any, error) {
			v, err := s.c.SystemService(s.target.NetID).State(ctx)
			return map[string]any{"adsState": uint16(v.ADS), "deviceState": v.Device, "restartIndex": v.RestartIndex,
				"version": versionResult{v.Version, v.Revision, v.Build}}, err
		}, nil
	case "log-messages":
		count, err := f.number("count", 1, 10000, -1)
		if err != nil {
			return nil, err
		}
		return func(ctx context.Context, s *session) (any, error) { return logMessages(ctx, s, int(count)) }, nil
	case "switch-route":
		route, err := f.need("route")
		if err != nil {
			return nil, err
		}
		to, err := f.number("switch", 1, 4, -1)
		if err != nil {
			return nil, err
		}
		return func(ctx context.Context, s *session) (any, error) {
			return nothing{}, s.c.SystemService(s.target.NetID).Device().SwitchRoute(ctx, route, adscodec.RouteSwitch(to))
		}, nil
	}
	return nil, usagef("unknown operation %s", operation)
}

type memberResult struct {
	Name   string `json:"name"`
	Type   string `json:"type"`
	Size   uint32 `json:"size"`
	Offset uint32 `json:"offset"`
}

type typeResult struct {
	Name    string         `json:"name"`
	Size    uint32         `json:"size"`
	Members []memberResult `json:"members"`
}

func typesOf(ctx context.Context, s *session) (any, error) {
	t, err := s.d.Types(ctx)
	if err != nil {
		return nil, err
	}
	list := t.List()
	out := make([]typeResult, len(list))
	for i, d := range list {
		out[i] = typeResult{Name: d.Name, Size: d.Size, Members: []memberResult{}}
		for _, m := range d.Members {
			out[i].Members = append(out[i].Members, memberResult{Name: m.Name, Type: m.Type, Size: m.Size, Offset: m.Offset})
		}
	}
	return map[string]any{"types": out}, nil
}

// tableOf reads the type table of the device. One without a table still has the elementary types.
func tableOf(ctx context.Context, s *session) (*client.Types, error) {
	t, err := s.d.Types(ctx)
	var code adscodec.ReturnCode
	if err != nil && errors.As(err, &code) {
		if elementary, err2 := s.d.ElementaryTypes(ctx); err2 == nil {
			return elementary, nil
		}
	}
	return t, err
}

// isVariant says whether a symbol is a VARIANT, which the library reads and writes with functions of their own.
func isVariant(ctx context.Context, s *session, t *client.Types, symbol string) bool {
	entry, err := s.d.Symbol(ctx, symbol)
	return err == nil && t.Table().IsVariant(entry.Type)
}

func readValue(ctx context.Context, s *session, symbol string) (any, error) {
	t, err := tableOf(ctx, s)
	if err != nil {
		return nil, err
	}
	if isVariant(ctx, s, t, symbol) {
		value, err := client.ReadVariant(ctx, t, symbol)
		if err != nil {
			return nil, err
		}
		out, err := toJSON(t.Table(), "", value)
		return map[string]any{"value": out}, err
	}
	v, err := client.Open[any](ctx, t, symbol)
	if err != nil {
		return nil, err
	}
	defer func() { _ = v.Close(ctx) }()
	value, err := v.Read(ctx)
	if err != nil {
		return nil, err
	}
	out, err := toJSON(t.Table(), v.Symbol().Type, value)
	return map[string]any{"value": out}, err
}

func writeValue(ctx context.Context, s *session, symbol string, value any) error {
	t, err := tableOf(ctx, s)
	if err != nil {
		return err
	}
	if isVariant(ctx, s, t, symbol) {
		variant, err := variantOf(value)
		if err != nil {
			return errors.New(err.Error()) // known only now that the device told the type: no usage error any more
		}
		return client.WriteVariant(ctx, t, symbol, variant)
	}
	v, err := client.Open[any](ctx, t, symbol)
	if err != nil {
		return err
	}
	defer func() { _ = v.Close(ctx) }()
	return v.Write(ctx, value)
}

func call(ctx context.Context, s *session, symbol, method string, inputs map[string]any) (any, error) {
	t, err := s.d.Types(ctx)
	if err != nil {
		return nil, err
	}
	r, err := s.d.CallMethod(ctx, t, symbol, method, inputs)
	if errors.Is(err, client.ErrNoOnlineChangeDetection) {
		// Nothing was sent. A device without the counter of online changes is every server of the
		// harness but one, so the call is made as the library allows it for such a device.
		r, err = s.d.CallMethod(ctx, t, symbol, method, inputs, client.AllowUndetectedOnlineChange())
	}
	if err != nil {
		return nil, err
	}
	instance, err := s.d.Symbol(ctx, symbol)
	if err != nil {
		return nil, err
	}
	m, err := t.Method(instance.Type, method)
	if err != nil {
		return nil, err
	}
	out := map[string]any{"returnValue": nil, "outputs": map[string]any{}}
	if r.Return != nil {
		if out["returnValue"], err = toJSON(t.Table(), m.ReturnType, r.Return); err != nil {
			return nil, err
		}
	}
	outputs := map[string]any{}
	for name, v := range r.Outputs {
		of := ""
		for _, p := range m.Parameters {
			if p.Name == name {
				of = p.Type
			}
		}
		if outputs[name], err = toJSON(t.Table(), of, v); err != nil {
			return nil, err
		}
	}
	out["outputs"] = outputs
	return out, nil
}

// watch subscribes to a symbol by its handle, waits for the first sample, writes each value and waits for a
// sample after it, and waits until it has count samples.
func watch(ctx context.Context, s *session, symbol string, r client.SubscribeRequest, count int, writes [][]byte) ([]client.Sample, error) {
	h, err := s.d.Open(ctx, symbol)
	if err != nil {
		return nil, err
	}
	defer func() { _ = h.Close(ctx) }()
	if r.Length == 0 {
		r.Length = int(h.Symbol().Size)
	}
	var (
		mu      sync.Mutex
		samples []client.Sample
		arrived = make(chan struct{}, 1)
	)
	sub, err := h.Subscribe(ctx, r, func(v client.Sample) {
		mu.Lock()
		samples = append(samples, client.Sample{Time: v.Time, Data: bytes.Clone(v.Data)})
		mu.Unlock()
		select {
		case arrived <- struct{}{}:
		default:
		}
	})
	if err != nil {
		return nil, err
	}
	defer func() { _ = sub.Unsubscribe(ctx) }()
	have := func() int { mu.Lock(); defer mu.Unlock(); return len(samples) }
	wait := func(wanted int) error {
		limit := time.NewTimer(s.timeout)
		defer limit.Stop()
		for have() < wanted {
			select {
			case <-arrived:
			case <-sub.Done():
				if have() >= wanted {
					return nil
				}
				return fmt.Errorf("the subscription ended: %w", sub.Err())
			case <-limit.C:
				return fmt.Errorf("notification %d did not arrive: %w", have()+1, context.DeadlineExceeded)
			}
		}
		return nil
	}
	if err := wait(1); err != nil {
		return nil, err
	}
	for _, data := range writes {
		before := have()
		if err := h.Write(ctx, data); err != nil {
			return nil, err
		}
		if err := wait(before + 1); err != nil {
			return nil, err
		}
	}
	if err := wait(count); err != nil {
		return nil, err
	}
	if err := sub.Unsubscribe(ctx); err != nil {
		return nil, err
	}
	mu.Lock()
	defer mu.Unlock()
	return samples[:count], nil
}

type sampleResult struct {
	Data      string `json:"data"`
	Timestamp string `json:"timestamp"`
}

func subscribe(f flags, symbol string) (work, error) {
	r := client.SubscribeRequest{Mode: adscodec.TransOnChange}
	switch f.get("mode") {
	case "on-change":
	case "cyclic":
		r.Mode = adscodec.TransCyclic
	default:
		return nil, usagef("--mode %s is not on-change or cyclic", f.get("mode"))
	}
	cycle, err := f.number("cycle-ms", 0, 600000, -1)
	if err != nil {
		return nil, err
	}
	delay, err := f.number("max-delay-ms", 0, 600000, -1)
	if err != nil {
		return nil, err
	}
	count, err := f.number("count", 1, 10000, -1)
	if err != nil {
		return nil, err
	}
	// The library takes durations, and a cycle of 0 means its default. The shortest it can ask for is one tick of ADS.
	r.Cycle, r.MaxDelay = time.Duration(cycle)*time.Millisecond, time.Duration(delay)*time.Millisecond
	if cycle == 0 {
		r.Cycle = 100 * time.Nanosecond
	}
	var writes [][]byte
	if f.has("writes") {
		for _, w := range strings.Split(f.get("writes"), ",") {
			data, err := parseHex("--writes", w)
			if err != nil {
				return nil, err
			}
			writes = append(writes, data)
		}
	}
	return func(ctx context.Context, s *session) (any, error) {
		samples, err := watch(ctx, s, symbol, r, int(count), writes)
		out := make([]sampleResult, len(samples))
		for i, v := range samples {
			out[i] = sampleResult{hex.EncodeToString(v.Data), v.Time.UTC().Format("2006-01-02T15:04:05.0000000Z")}
		}
		return map[string]any{"samples": out}, err
	}, nil
}

func sumHandles(ctx context.Context, s *session, names []string) (any, error) {
	opened, err := s.d.SumOpen(ctx, names)
	if err != nil {
		return nil, err
	}
	out := make([]itemResult, len(opened))
	var handles []*client.Handle
	for i, o := range opened {
		if out[i].ADSError, err = codeOf(o.Err); err != nil {
			return nil, err
		}
		if o.Err == nil {
			handles = append(handles, o.Handle)
		}
	}
	released := []itemResult{}
	if len(handles) > 0 {
		results, err := s.d.SumClose(ctx, handles)
		if err != nil {
			return nil, err
		}
		released = codes(results)
	}
	return map[string]any{"items": out, "released": released}, nil
}

func sumNotify(ctx context.Context, s *session, list []adscodec.ReadRequest) (any, error) {
	requests := make([]client.SubscribeItem, len(list))
	for i, item := range list {
		requests[i] = client.SubscribeItem{
			SubscribeRequest: client.SubscribeRequest{Group: item.Group, Offset: item.Offset, Length: int(item.Length), Mode: adscodec.TransOnChange, Cycle: 50 * time.Millisecond},
			Handler:          func(client.Sample) {},
		}
	}
	made, err := s.d.SumSubscribe(ctx, requests)
	if err != nil {
		return nil, err
	}
	out := make([]itemResult, len(made))
	var subs []*client.Subscription
	for i, m := range made {
		if out[i].ADSError, err = codeOf(m.Err); err != nil {
			return nil, err
		}
		if m.Err == nil {
			subs = append(subs, m.Subscription)
		}
	}
	removed := []itemResult{}
	if len(subs) > 0 {
		results, err := s.d.SumUnsubscribe(ctx, subs)
		if err != nil {
			return nil, err
		}
		removed = codes(results)
	}
	return map[string]any{"items": out, "removed": removed}, nil
}

type fileResult struct {
	Name string `json:"name"`
	Size uint64 `json:"size"`
}

// files are the operations of the system service for files. Its AMS port is that of the library, 10000.
func files(operation string, f flags) (work, error) {
	path, err := f.need("path")
	if err != nil {
		return nil, err
	}
	var data []byte
	if operation == "file-write" || operation == "file-append" {
		if data, err = f.hexBytes("data"); err != nil {
			return nil, err
		}
	}
	overwrite, err := f.number("overwrite", 0, 1, 0)
	if err != nil {
		return nil, err
	}
	target := f.get("to")
	if operation == "file-rename" && target == "" {
		return nil, usagef("--to is empty")
	}
	return func(ctx context.Context, s *session) (any, error) {
		service := s.c.SystemService(s.target.NetID).Files()
		switch operation {
		case "file-read":
			var b bytes.Buffer
			_, err := service.ReadFile(ctx, path, &b, client.ReadOptions{})
			return dataResult{hex.EncodeToString(b.Bytes())}, err
		case "file-write":
			_, err := service.WriteFile(ctx, path, bytes.NewReader(data), client.WriteOptions{Overwrite: true})
			return nothing{}, err
		case "file-append":
			_, err := service.AppendFile(ctx, path, bytes.NewReader(data), client.AppendOptions{})
			return nothing{}, err
		case "file-delete":
			return nothing{}, service.DeleteFile(ctx, path)
		case "file-rename":
			return nothing{}, service.RenameFile(ctx, path, target, client.RenameOptions{Overwrite: overwrite == 1})
		}
		// The library lists by a pattern, and leaves out "." and "..".
		separator := `\`
		if strings.Contains(path, "/") && !strings.Contains(path, `\`) {
			separator = "/"
		}
		entries, err := service.List(ctx, strings.TrimRight(path, `\/`)+separator+"*")
		out := make([]fileResult, len(entries))
		for i, e := range entries {
			out[i] = fileResult{string(e.Name), e.Size}
		}
		return map[string]any{"files": out}, err
	}, nil
}

type messageResult struct {
	Timestamp string `json:"timestamp"`
	Port      uint16 `json:"port"`
	Sender    string `json:"sender"`
	Text      string `json:"text"`
}

func logMessages(ctx context.Context, s *session, count int) (any, error) {
	var (
		mu       sync.Mutex
		messages []messageResult
		failed   error
		arrived  = make(chan struct{}, 1)
	)
	sub, err := s.c.Log(s.target.NetID).Subscribe(ctx, func(m client.LogMessage) {
		mu.Lock()
		if m.Err != nil {
			failed = m.Err
		} else {
			messages = append(messages, messageResult{m.Time.UTC().Format("2006-01-02T15:04:05.0000000Z"), m.Port, string(m.Sender), string(m.Text)})
		}
		mu.Unlock()
		select {
		case arrived <- struct{}{}:
		default:
		}
	})
	if err != nil {
		return nil, err
	}
	defer func() { _ = sub.Unsubscribe(ctx) }()
	limit := time.NewTimer(s.timeout)
	defer limit.Stop()
	for {
		mu.Lock()
		n, bad := len(messages), failed
		mu.Unlock()
		if bad != nil {
			return nil, bad
		}
		if n >= count {
			break
		}
		select {
		case <-arrived:
			if !limit.Stop() {
				<-limit.C
			}
			limit.Reset(s.timeout)
		case <-sub.Done():
			return nil, fmt.Errorf("the subscription ended: %w", sub.Err())
		case <-limit.C:
			return nil, fmt.Errorf("message %d did not arrive: %w", n+1, context.DeadlineExceeded)
		}
	}
	mu.Lock()
	defer mu.Unlock()
	return map[string]any{"messages": messages[:count]}, nil
}
