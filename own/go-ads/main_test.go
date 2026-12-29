// SPDX-License-Identifier: MIT

package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"net"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/otfabric/go-ads/adscodec"
)

func TestMain(m *testing.M) {
	// The image has the fixtures in /fixtures; a checkout has them two directories up.
	if _, err := os.Stat(fixtureDir()); err != nil {
		_ = os.Setenv("ADS_INTEROP_FIXTURES", filepath.Join("..", "..", "fixtures"))
	}
	os.Exit(m.Run())
}

// output runs a command of the adapter and returns its exit code and what it printed.
var capture sync.Mutex

func output(t *testing.T, args ...string) (int, string) {
	t.Helper()
	capture.Lock()
	defer capture.Unlock()
	var b syncBuffer
	old, oldErr := stdout, stderr
	printing.Lock()
	stdout, stderr = &b, &syncBuffer{}
	printing.Unlock()
	defer func() {
		printing.Lock()
		stdout, stderr = old, oldErr
		printing.Unlock()
	}()
	return run(args), b.String()
}

type syncBuffer struct {
	mu sync.Mutex
	b  bytes.Buffer
}

func (s *syncBuffer) Write(p []byte) (int, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.b.Write(p)
}

func (s *syncBuffer) String() string {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.b.String()
}

func TestCapabilities(t *testing.T) {
	code, out := output(t, "print-capabilities")
	if code != 0 {
		t.Fatalf("exit %d", code)
	}
	var doc struct {
		Adapter  string `json:"adapter"`
		Upstream struct {
			Name              string `json:"name"`
			IndependentEngine *bool  `json:"independentEngine"`
		} `json:"upstream"`
		ClientOperations []string `json:"clientOperations"`
		ServerOperations []string `json:"serverOperations"`
		Fixtures         []string `json:"fixtures"`
	}
	if err := json.Unmarshal([]byte(out), &doc); err != nil {
		t.Fatal(err)
	}
	if doc.Adapter != "otfabric" || doc.Upstream.Name != "go-ads" {
		t.Errorf("adapter %q of %q", doc.Adapter, doc.Upstream.Name)
	}
	// The harness counts an implementation as a reference by this field alone.
	if doc.Upstream.IndependentEngine == nil || *doc.Upstream.IndependentEngine {
		t.Error("independentEngine is not false")
	}
	if contains(doc.ClientOperations, "tool") || len(doc.ClientOperations) != len(operations)-1 {
		t.Errorf("client operations %v", doc.ClientOperations)
	}
	for _, o := range append(doc.ClientOperations, doc.ServerOperations...) {
		if !contains(operations, o) {
			t.Errorf("%s is no operation of the contract", o)
		}
		if _, ok := operationFlags[o]; !ok {
			t.Errorf("%s has no flags", o)
		}
	}
	for _, name := range doc.Fixtures {
		b, err := readFixture(name)
		if err != nil {
			t.Fatal(err)
		}
		if _, err := ParseFixture(b); err != nil {
			t.Errorf("fixture %s: %v", name, err)
		}
	}
}

func TestVersionAndFixture(t *testing.T) {
	if code, out := output(t, "version"); code != 0 || !strings.HasPrefix(out, "otfabric ") {
		t.Errorf("version: exit %d, %q", code, out)
	}
	want, err := os.ReadFile(filepath.Join(fixtureDir(), "baseline", "fixture.json"))
	if err != nil {
		t.Fatal(err)
	}
	if code, out := output(t, "print-fixture"); code != 0 || out != string(want) {
		t.Errorf("print-fixture: exit %d", code)
	}
	if code, out := output(t, "print-fixture", "types"); code != 0 || !strings.Contains(out, `"name": "types"`) {
		t.Errorf("print-fixture types: exit %d", code)
	}
	if code, out := output(t, "print-fixture", "nonsense"); code != 1 || out != "" {
		t.Errorf("print-fixture nonsense: exit %d, %q", code, out)
	}
}

func TestUsage(t *testing.T) {
	address := []string{"--host", "127.0.0.1", "--target-netid", "192.0.2.1.1.1", "--target-port", "25000", "--local-netid", "192.0.2.2.1.1"}
	local := []string{"client", "state", "--local-router", "127.0.0.1:48900", "--target-netid", "192.0.2.1.1.1", "--target-port", "25000"}
	mqtt := []string{"--mqtt", "127.0.0.1:1883", "--mqtt-network", "Net"}
	pin := []string{"--tls-cert", "/none.pem", "--tls-fingerprint", strings.Repeat("00", 32)}
	with := func(base []string, more ...string) []string { return append(append([]string{}, base...), more...) }
	client := func(operation string, more ...string) []string {
		return with(append([]string{"client", operation}, address...), more...)
	}
	cases := map[string][]string{
		"no command":              {},
		"command":                 {"nonsense"},
		"operation":               {"client", "nonsense"},
		"no operation":            {"client"},
		"missing flag":            {"client", "state"},
		"unknown flag":            client("state", "--nonsense", "1"),
		"missing value":           client("state", "--port"),
		"flag of another":         client("state", "--symbol", "Main.int1"),
		"number":                  client("read", "--symbol", "Main.int1", "--length", "0"),
		"not a number":            client("read", "--symbol", "Main.int1", "--length", "two"),
		"hex":                     client("write", "--symbol", "Main.int1", "--data", "0x1"),
		"empty hex":               client("write", "--symbol", "Main.int1", "--data", ""),
		"netid":                   with(append([]string{"client", "state"}, address[:7]...), "192.0.2.2"),
		"netid part":              with(append([]string{"client", "state"}, address[:7]...), "192.0.2.2.1.256"),
		"mode":                    client("subscribe", "--symbol", "a", "--mode", "often", "--cycle-ms", "1", "--max-delay-ms", "0", "--count", "1"),
		"items":                   client("sum-read", "--items", "1:2"),
		"item hex":                client("sum-write", "--items", "1:2:zz"),
		"empty symbol":            client("sum-handles", "--symbols", "a,,b"),
		"arguments":               client("call", "--symbol", "a", "--method", "b", "--arguments", "[1]"),
		"value":                   client("write-value", "--symbol", "a", "--value", "{"),
		"switch":                  client("switch-route", "--route", "MQTT:a:b", "--switch", "5"),
		"overwrite":               client("file-rename", "--path", "a", "--to", "b", "--overwrite", "2"),
		"local router address":    {"client", "state", "--local-router", "nonsense", "--target-netid", "192.0.2.1.1.1", "--target-port", "25000"},
		"local router with host":  with(local, "--host", "127.0.0.1"),
		"local router with netid": with(local, "--local-netid", "192.0.2.2.1.1"),
		"local router with tls":   with(local, "--tls-cert", "/none.pem"),
		"local router on udp":     {"client", "identify", "--local-router", "127.0.0.1:48900", "--target-netid", "192.0.2.1.1.1", "--target-port", "25000"},
		"login without password":  client("state", append(pin, "--tls-user", "a")...),
		"login without tls":       client("state", "--tls-user", "a", "--tls-password", "b"),
		"login with a ca":         client("state", "--tls-cert", "/none.pem", "--tls-ca", "/none.pem", "--tls-user", "a", "--tls-password", "b"),
		"ca and fingerprint":      client("state", append(pin, "--tls-ca", "/none.pem")...),
		"ca without certificate":  client("state", "--tls-ca", "/none.pem"),
		"fingerprint":             client("state", "--tls-cert", "/none.pem", "--tls-fingerprint", "00"),
		"network without mqtt":    client("state", "--mqtt-network", "Net"),
		"mqtt with host":          client("state", mqtt...),
		"mqtt without network":    with([]string{"client", "state", "--mqtt", "127.0.0.1:1883"}, address[2:]...),
		"mqtt address":            with([]string{"client", "state", "--mqtt", "nonsense", "--mqtt-network", "Net"}, address[2:]...),
		"mqtt network":            with([]string{"client", "state", "--mqtt", "127.0.0.1:1883", "--mqtt-network", "Net/#"}, address[2:]...),
		"mqtt with tls":           with(append([]string{"client", "state"}, mqtt...), append(address[2:], pin...)...),
		"server route":            {"server", "--route", "nonsense"},
		"server route address":    {"server", "--route", "192.0.2.2.1.1=host"},
		"server fixture":          {"server", "--fixture", "nonsense"},
		"server local router":     {"server", "--local-router", "nonsense"},
		"server ads port":         {"server", "--ads-port", "25000"},
		"server mqtt with port":   {"server", "--mqtt", "127.0.0.1:1883", "--mqtt-network", "Net", "--port", "48898"},
		"server mqtt no network":  {"server", "--mqtt", "127.0.0.1:1883"},
		"server network alone":    {"server", "--mqtt-network", "Net"},
		"server one tls flag":     {"server", "--tls-cert", "/none.pem"},
		"server router with port": {"server", "--local-router", "127.0.0.1:48900", "--port", "1"},
		"version with more":       {"version", "now"},
		"capabilities with more":  {"print-capabilities", "now"},
		"two fixtures":            {"print-fixture", "a", "b"},
	}
	for name, args := range cases {
		if code, out := output(t, args...); code != exitUsage || out != "" {
			t.Errorf("%s: exit %d and %q, want 2 and nothing", name, code, out)
		}
	}
}

func TestUnsupported(t *testing.T) {
	code, out := output(t, "client", "tool")
	var doc resultDocument
	if err := json.Unmarshal([]byte(out), &doc); err != nil {
		t.Fatal(err)
	}
	if code != exitUnsupported || doc.OK || doc.Error == nil || doc.Error.Code != "unsupported" || doc.Error.ADSError != nil {
		t.Errorf("exit %d: %s", code, out)
	}
	if code, _ := output(t, "tls-target"); code != exitUnsupported {
		t.Errorf("tls-target: exit %d", code)
	}
}

func TestToJSON(t *testing.T) {
	b, err := readFixture("types")
	if err != nil {
		t.Fatal(err)
	}
	f, err := ParseFixture(b)
	if err != nil {
		t.Fatal(err)
	}
	// Every value of the fixture has to come back as the fixture writes it.
	for _, s := range f.Symbols {
		data, err := f.Data(s)
		if err != nil {
			t.Fatal(err)
		}
		v, err := f.Table.Decode(s.Type, data)
		if err != nil {
			t.Fatal(err)
		}
		got, err := toJSON(f.Table, s.Type, v)
		if err != nil {
			t.Errorf("%s: %v", s.Name, err)
			continue
		}
		text, _ := json.Marshal(got)
		var a, b any
		_ = json.Unmarshal(text, &a)
		_ = json.Unmarshal([]byte(s.JSON), &b)
		if s.Type == "REAL" { // any decimal that rounds to its single
			a, b = float32(a.(float64)), float32(b.(float64))
		}
		if !reflect.DeepEqual(a, b) {
			t.Errorf("%s: %s, want %s", s.Name, text, s.JSON)
		}
	}
	got, err := toJSON(nil, "ARRAY [0..1,0..1] OF LTIME", []any{[]any{time.Nanosecond, 2 * time.Nanosecond}, []any{time.Second, time.Duration(0)}})
	if text, _ := json.Marshal(got); err != nil || string(text) != "[[1,2],[1000000000,0]]" {
		t.Errorf("an array without an entry: %s, %v", text, err)
	}
	for typ, want := range map[string]string{"TIME": "1500", "LTIME": "1500000000", "TIME_OF_DAY": "1500", "LTOD": "1500000000"} {
		got, _ := toJSON(nil, typ, 1500*time.Millisecond)
		if fmt.Sprint(got) != want {
			t.Errorf("%s: %v, want %s", typ, got, want)
		}
	}
	day := time.Date(2026, 1, 2, 3, 4, 5, 6, time.UTC)
	for typ, want := range map[string]int64{"DATE_AND_TIME": day.Unix(), "LDT": day.UnixNano()} {
		if got, _ := toJSON(nil, typ, day); got != want {
			t.Errorf("%s: %v, want %d", typ, got, want)
		}
	}
	if got, _ := toJSON(nil, "", adscodec.Variant{}); got != nil {
		t.Errorf("an empty VARIANT: %v", got)
	}
	if got, _ := toJSON(nil, "", adscodec.Variant{Type: "INT", Array: true, Value: []any{int64(1), int64(2)}}); !reflect.DeepEqual(got, []any{int64(1), int64(2)}) {
		t.Errorf("a VARIANT with a list: %v", got)
	}
	if got, _ := toJSON(nil, "", []byte{1, 255}); got != "01ff" {
		t.Errorf("bytes: %v", got)
	}
	if _, err := toJSON(nil, "", struct{}{}); err == nil {
		t.Error("a value of another kind is taken")
	}
}

func TestVariantOf(t *testing.T) {
	v, err := variantOf(map[string]any{"type": "ARRAY [0..2] OF INT", "value": []any{int64(1)}})
	if err != nil || v.Type != "INT" || !v.Array {
		t.Errorf("%+v, %v", v, err)
	}
	if v, err := variantOf(nil); err != nil || v.Type != "" {
		t.Errorf("%+v, %v", v, err)
	}
	for _, bad := range []any{int64(1), map[string]any{"type": "INT"}, map[string]any{"type": 1, "value": 1}, map[string]any{"type": "INT", "other": 1}} {
		if _, err := variantOf(bad); err == nil {
			t.Errorf("%v is taken", bad)
		}
	}
}

func TestClassify(t *testing.T) {
	cases := map[string]error{
		"ads-error":      fmt.Errorf("read: %w", adscodec.CodeSymbolNotFound),
		"unsupported":    unsupportedError("no"),
		"connect-failed": connectError{context.DeadlineExceeded},
		"timeout":        fmt.Errorf("wait: %w", context.DeadlineExceeded),
		"protocol-error": fmt.Errorf("another"),
	}
	for want, err := range cases {
		if code, status, number := classify(err); code != want || status == 0 || (number != 0) != (want == "ads-error") {
			t.Errorf("%v: %s, exit %d, ADS error %d", err, code, status, number)
		}
	}
	if code, _, _ := classify(&net.OpError{Op: "dial", Err: os.ErrDeadlineExceeded}); code != "connect-failed" {
		t.Errorf("a dial that failed is %s", code)
	}
}

// device starts a server with a fixture, and with more flags if there are any, and returns the flags of a client for it.
func device(t *testing.T, fixture string, more ...string) []string {
	t.Helper()
	dir := t.TempDir()
	t.Setenv("ADS_INTEROP_RUN", dir)
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	port := ln.Addr().(*net.TCPAddr).Port
	_ = ln.Close()
	udp, err := net.ListenPacket("udp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	discoveryAddress = udp.LocalAddr().String()
	_ = udp.Close()
	cfg, err := parseServer(append([]string{"--fixture", fixture, "--port", fmt.Sprint(port), "--route", "192.0.2.2.1.1=127.0.0.1", "--local-socket", filepath.Join(dir, "ams.sock")}, more...))
	if err != nil {
		t.Fatal(err)
	}
	b, err := readFixture(fixture)
	if err != nil {
		t.Fatal(err)
	}
	f, err := ParseFixture(b)
	if err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithCancel(context.Background())
	done := make(chan error, 1)
	printing.Lock()
	old := stdout
	stdout = &syncBuffer{}
	printing.Unlock()
	go func() { done <- serve(ctx, cfg, f) }()
	t.Cleanup(func() {
		cancel()
		if err := <-done; err != nil {
			t.Errorf("the server ended with %v", err)
		}
		printing.Lock()
		stdout = old
		printing.Unlock()
	})
	deadline := time.Now().Add(10 * time.Second)
	for {
		if _, err := os.Stat(filepath.Join(dir, readyFile)); err == nil {
			break
		}
		select {
		case err := <-done:
			done <- err
			t.Fatalf("the server ended: %v", err)
		default:
		}
		if time.Now().After(deadline) {
			t.Fatal("the server does not get ready")
		}
		time.Sleep(10 * time.Millisecond)
	}
	return []string{"--host", "127.0.0.1", "--port", fmt.Sprint(port), "--target-netid", f.NetID, "--local-netid", "192.0.2.2.1.1"}
}

// ask runs a client operation and returns its exit code and its document.
func ask(t *testing.T, address []string, operation string, more ...string) (int, resultDocument) {
	t.Helper()
	args := append([]string{"client", operation}, address...)
	if !contains(more, "--target-port") {
		args = append(args, "--target-port", "25000")
	}
	printing.Lock()
	old := stdout
	var b syncBuffer
	stdout = &b
	printing.Unlock()
	code := run(append(args, more...))
	printing.Lock()
	stdout = old
	printing.Unlock()
	// A server of this process prints its events to the same place: with Secure ADS, one for each connection.
	var lines []string
	for _, line := range strings.SplitAfter(b.String(), "\n") {
		if !strings.Contains(line, `"event":`) {
			lines = append(lines, line)
		}
	}
	var doc resultDocument
	d := json.NewDecoder(strings.NewReader(strings.Join(lines, "")))
	d.UseNumber()
	if err := d.Decode(&doc); err != nil {
		t.Fatalf("%s: exit %d, %q: %v", operation, code, b.String(), err)
	}
	return code, doc
}

// want compares the result of an operation with a JSON document.
func want(t *testing.T, address []string, result string, operation string, more ...string) {
	t.Helper()
	code, doc := ask(t, address, operation, more...)
	got, _ := json.Marshal(doc.Result)
	var a, b any
	_ = json.Unmarshal(got, &a)
	_ = json.Unmarshal([]byte(result), &b)
	if code != 0 || !reflect.DeepEqual(a, b) {
		t.Errorf("%s %v: exit %d, %s (%+v), want %s", operation, more, code, got, doc.Error, result)
	}
}

// refused expects an ADS error.
func refused(t *testing.T, address []string, number uint32, operation string, more ...string) {
	t.Helper()
	code, doc := ask(t, address, operation, more...)
	if code != exitADS || doc.Error == nil || doc.Error.ADSError == nil || *doc.Error.ADSError != number {
		t.Errorf("%s %v: exit %d, %+v, want the ADS error %d", operation, more, code, doc.Error, number)
	}
}

func TestBaseline(t *testing.T) {
	a := device(t, "baseline")
	want(t, a, `{"name":"ads-interop","version":{"major":3,"minor":1,"build":4024}}`, "device-info")
	want(t, a, `{"adsState":5,"deviceState":0}`, "state")
	want(t, a, `{"data":"c7cf"}`, "read", "--symbol", "Main.int1", "--length", "2")
	want(t, a, `{"data":"c7cf"}`, "read", "--symbol", "MAIN.INT1", "--length", "2")
	want(t, a, `{"data":"feff"}`, "read", "--symbol", "Main.array1[1]", "--length", "2")
	refused(t, a, 1808, "read", "--symbol", "Main.nope", "--length", "2")
	want(t, a, `{}`, "write", "--symbol", "Main.scratchDint", "--data", "15cd5b07")
	want(t, a, `{"data":"15cd5b07"}`, "read-by-name", "--symbol", "Main.scratchDint", "--length", "4")
	want(t, a, `{"data":"c7cf"}`, "read-write", "--index-group", "61444", "--index-offset", "0", "--length", "2", "--data", "4d61696e2e696e743100")
	want(t, a, `{"name":"Main.struct1","type":"ST_Sample","size":16,"indexGroup":16416,"indexOffset":168}`, "symbol-info", "--symbol", "Main.struct1")
	want(t, a, `{"value":{"flag":true,"count":77,"ratio":-0.25}}`, "read-value", "--symbol", "Main.struct1")
	want(t, a, `{"value":-9007199254740991}`, "read-value", "--symbol", "Main.lint1")
	want(t, a, `{"value":[1,-2,300,-400,32767]}`, "read-value", "--symbol", "Main.array1")
	want(t, a, `{"value":3}`, "read-value", "--symbol", "Main.enum1")
	want(t, a, `{"samples":["0a00","0b00"]}`, "notify", "--symbol", "Main.watched", "--data", "0b00")
	code, doc := ask(t, a, "subscribe", "--symbol", "Main.watched", "--mode", "on-change", "--cycle-ms", "20", "--max-delay-ms", "0", "--count", "3", "--writes", "0c00,0a00")
	if samples, _ := doc.Result.(map[string]any)["samples"].([]any); code != 0 || len(samples) != 3 {
		t.Errorf("subscribe: exit %d, %+v", code, doc)
	}
	want(t, a, `{"items":[{"adsError":0,"data":"c7cf"},{"adsError":1794,"data":""}]}`, "sum-read", "--items", "16416:3:2,1:0:2")
	want(t, a, `{"items":[{"adsError":0,"data":"c7cf"},{"adsError":1794,"data":""}]}`, "sum-read-ex", "--items", "16416:3:2,1:0:2")
	want(t, a, `{"items":[{"adsError":0,"data":"c7cf"}]}`, "sum-read-ex2", "--items", "16416:3:2")
	want(t, a, `{"items":[{"adsError":1794}]}`, "sum-write", "--items", "1:0:0000")
	want(t, a, `{"items":[{"adsError":1808,"data":""}]}`, "sum-read-write", "--items", "61443:0:4:4e4f5045")
	want(t, a, `{"items":[{"adsError":0},{"adsError":1808}],"released":[{"adsError":0}]}`, "sum-handles", "--symbols", "SYMBOL,NOPE")
	want(t, a, `{"items":[{"adsError":0},{"adsError":1794}],"removed":[{"adsError":0}]}`, "sum-notify", "--items", "16416:3:2,1:0:2")
	want(t, a, `{}`, "write-control", "--ads-state", "6", "--device-state", "3")
	want(t, a, `{"adsState":6,"deviceState":3}`, "state")
	want(t, a, `{"adsState":5,"deviceState":0,"restartIndex":7,"version":{"major":3,"minor":1,"build":4024}}`, "system-state", "--target-port", "10000")
	if code, doc := ask(t, a, "symbols"); code != 0 || len(doc.Result.(map[string]any)["symbols"].([]any)) != 19 {
		t.Errorf("symbols: exit %d, %+v", code, doc)
	}
	if code, doc := ask(t, a, "types"); code != 0 || len(doc.Result.(map[string]any)["types"].([]any)) == 0 {
		t.Errorf("types: exit %d, %+v", code, doc)
	}
	if code, doc := ask(t, a, "symbol-version"); code != 0 || doc.Result.(map[string]any)["version"] == nil {
		t.Errorf("symbol-version: exit %d, %+v", code, doc)
	}
	// A client without a route is not answered, and no server is at another port.
	other := append(append([]string{}, a[:7]...), "192.0.2.3.1.1")
	if code, doc := ask(t, other, "state", "--timeout-ms", "500"); code == 0 || code == exitConnect {
		t.Errorf("without a route: exit %d, %+v", code, doc)
	}
	if code, doc := ask(t, []string{"--host", "127.0.0.1", "--port", "9", "--target-netid", "192.0.2.10.1.1", "--local-netid", "192.0.2.2.1.1"}, "state", "--timeout-ms", "500"); code != exitConnect {
		t.Errorf("no server: exit %d, %+v", code, doc)
	}
	// A program of the machine needs no route.
	router := []string{"--local-router", "unix:" + filepath.Join(os.Getenv("ADS_INTEROP_RUN"), "ams.sock"), "--target-netid", "192.0.2.10.1.1"}
	want(t, router, `{"adsState":6,"deviceState":3}`, "state")
}

func TestFiles(t *testing.T) {
	a := device(t, "files")
	system := []string{"--target-port", "10000"}
	with := func(more ...string) []string { return append(append([]string{}, system...), more...) }
	want(t, a, `{"data":"`+strings.Repeat("00", passwdSize)+`"}`, "file-read", with("--path", "/etc/passwd")...)
	want(t, a, `{}`, "file-write", with("--path", `\data\a.bin`, "--data", "0d0a001aff0a")...)
	want(t, a, `{"data":"0d0a001aff0a"}`, "file-read", with("--path", "/data/a.bin")...)
	want(t, a, `{}`, "file-write", with("--path", `\data\a.bin`, "--data", "01")...)
	want(t, a, `{}`, "file-append", with("--path", `\data\a.bin`, "--data", "0203")...)
	want(t, a, `{}`, "file-append", with("--path", `\data\sub\b.bin`, "--data", "04")...)
	want(t, a, `{"files":[{"name":"b.bin","size":1}]}`, "file-list", with("--path", `\data\sub`)...)
	want(t, a, `{}`, "file-rename", with("--path", `\data\a.bin`, "--to", `\data\c.bin`)...)
	refused(t, a, 1804, "file-read", with("--path", `\data\a.bin`)...)
	refused(t, a, 1807, "file-rename", with("--path", `\data\c.bin`, "--to", `\data\sub\b.bin`)...)
	want(t, a, `{}`, "file-rename", with("--path", `\data\c.bin`, "--to", `\data\sub\b.bin`, "--overwrite", "1")...)
	want(t, a, `{"data":"010203"}`, "file-read", with("--path", `\data\sub\b.bin`)...)
	want(t, a, `{}`, "file-delete", with("--path", `\data\sub\b.bin`)...)
	refused(t, a, 1804, "file-write", with("--path", `\nothing\a`, "--data", "00")...)
}

func TestMethods(t *testing.T) {
	a := device(t, "methods")
	b, _ := readFixture("methods")
	f, err := ParseFixture(b)
	if err != nil {
		t.Fatal(err)
	}
	calls := 0
	for _, s := range f.Symbols {
		for _, typ := range f.Types {
			if typ.Name != s.Type {
				continue
			}
			for _, m := range typ.Methods {
				for _, c := range m.Calls {
					want(t, a, c.ResultJSON, "call", "--symbol", s.Name, "--method", m.Name, "--arguments", c.ArgumentsJSON)
					calls++
				}
			}
		}
	}
	if calls == 0 {
		t.Fatal("the fixture has no calls")
	}
}

func TestTypesAndShapes(t *testing.T) {
	for _, name := range []string{"types", "shapes"} {
		a := device(t, name)
		b, _ := readFixture(name)
		f, err := ParseFixture(b)
		if err != nil {
			t.Fatal(err)
		}
		for _, s := range append(f.Symbols, f.Properties...) {
			if s.Type == "FB_Drive" { // its value in the fixture has its property, which has no bytes in it
				want(t, a, `{"value":{"position":123456}}`, "read-value", "--symbol", s.Name)
				continue
			}
			want(t, a, `{"value":`+s.JSON+`}`, "read-value", "--symbol", s.Name)
		}
	}
	a := device(t, "shapes")
	want(t, a, `{}`, "write-value", "--symbol", "Shapes.variantDint", "--value", `{"type":"STRING(7)","value":"abc"}`)
	want(t, a, `{"value":"abc"}`, "read-value", "--symbol", "Shapes.variantDint")
	want(t, a, `{}`, "write-value", "--symbol", "Shapes.variantDint", "--value", `null`)
	want(t, a, `{"value":null}`, "read-value", "--symbol", "Shapes.variantDint")
	want(t, a, `{}`, "write-value", "--symbol", "Shapes.bits", "--value", `{"ready":false,"error":true,"busy":false,"count":5,"last":false,"code":1}`)
	want(t, a, `{"value":{"ready":false,"error":true,"busy":false,"count":5,"last":false,"code":1}}`, "read-value", "--symbol", "Shapes.bits")
}

// TestTransactions is the way of one set of values through the program of docs/TRANSACTIONS.md.
// TestOtherLayout is the fixture whose identity has two members in another order: a client has to see that by itself.
func TestOtherLayout(t *testing.T) {
	want(t, device(t, "transactions-other-layout"), `{"name":"Main.recipe","type":"FB_Recipe","size":2,"indexGroup":16416,"indexOffset":0}`, "symbol-info", "--symbol", "Main.recipe")
}

// TestLastFlag gives a flag twice: the last one counts.
func TestLastFlag(t *testing.T) {
	f, err := parseFlags([]string{"--port", "1", "--port", "2"}, []string{"port"})
	if err != nil || f.get("port") != "2" {
		t.Fatal(f.values, err)
	}
}

// TestEverySymbolIsWritable writes a symbol that no case of the harness writes, as the references let a client do.
func TestEverySymbolIsWritable(t *testing.T) {
	a := device(t, "baseline")
	want(t, a, `{}`, "write", "--symbol", "Main.int1", "--data", "0700")
	want(t, a, `{"data":"0700"}`, "read", "--symbol", "Main.int1", "--length", "2")
}

func TestTransactions(t *testing.T) {
	a := device(t, "transactions")
	call := func(method, arguments string) map[string]any {
		t.Helper()
		code, doc := ask(t, a, "call", "--symbol", "Main.recipe", "--method", method, "--arguments", arguments)
		if code != 0 {
			t.Fatalf("%s: exit %d, %+v", method, code, doc.Error)
		}
		return doc.Result.(map[string]any)["returnValue"].(map[string]any)
	}
	description := call("Describe", "{}")
	if fmt.Sprintln(description["records"], description["freeForSubmit"], description["freeForCancel"]) != "8 6 8\n" {
		t.Fatalf("description %v", description)
	}
	generation, _ := json.Marshal(description["generation"])
	zeros := func(n int) string { return "[" + strings.TrimSuffix(strings.Repeat("0,", n), ",") + "]" }
	list := func(b []byte) string {
		parts := make([]string, len(b))
		for i := range b {
			parts[i] = fmt.Sprint(b[i])
		}
		return "[" + strings.Join(parts, ",") + "]"
	}
	identity := func(id byte, changes int) string {
		return fmt.Sprintf(`{"version":0,"schema":%s,"generation":%s,"id":%s,"onlineChanges":%d,"timestamp":1766707200,"digest":%s}`,
			list([]byte("ads-interop-rec1")), generation, list(append([]byte{id}, make([]byte, 15)...)), changes, zeros(32))
	}
	submit := func(id byte, changes, speed int) map[string]any {
		return call("Submit", fmt.Sprintf(`{"identity":%s,"values":{"enabled":true,"speed":%d,"ratio":0.5,"name":"a"}}`, identity(id, changes), speed))
	}
	settled := func(id byte, changes int) string {
		t.Helper()
		for range 100 {
			r := call("Status", `{"identity":`+identity(id, changes)+`}`)
			if fmt.Sprint(r["state"]) != "[1]" {
				return fmt.Sprint(r["answer"], r["state"], r["reason"])
			}
			time.Sleep(10 * time.Millisecond)
		}
		t.Fatal("still pending")
		return ""
	}
	if r := submit(1, 3, 100); fmt.Sprint(r["answer"]) != "[1]" {
		t.Fatalf("submit: %v", r)
	}
	if got := settled(1, 3); got != "[1] [2] [0]" {
		t.Errorf("applied: %s", got)
	}
	want(t, a, `{"value":{"enabled":true,"speed":100,"ratio":0.5,"name":"a"}}`, "read-value", "--symbol", "Main.active")
	submit(2, 3, 5000)
	if got := settled(2, 3); got != "[1] [3] [2]" {
		t.Errorf("values out of range: %s", got)
	}
	submit(3, 2, 100)
	if got := settled(3, 2); got != "[1] [3] [1]" {
		t.Errorf("another revision: %s", got)
	}
	if r := call("Cancel", `{"identity":`+identity(4, 3)+`}`); fmt.Sprint(r["answer"], r["state"]) != "[1] [4]" {
		t.Errorf("cancel before submit: %v", r)
	}
	if r := submit(4, 3, 100); fmt.Sprint(r["answer"], r["state"]) != "[1] [4]" {
		t.Errorf("submit after cancel: %v", r)
	}
	want(t, a, `{}`, "write", "--symbol", "Test.command", "--data", "01000000")
	want(t, a, `{"data":"04000000"}`, "read", "--symbol", "TwinCAT_SystemInfoVarList._AppInfo.OnlineChangeCnt", "--length", "4")
	want(t, a, `{}`, "write", "--symbol", "Test.fault", "--data", "07000000")
	if d := call("Describe", "{}"); fmt.Sprint(d["version"]) != "1" {
		t.Errorf("fault 7: %v", d)
	}
	want(t, a, `{}`, "write", "--symbol", "Test.fault", "--data", "00000000")
	want(t, a, `{}`, "write", "--symbol", "Test.command", "--data", "04000000")
	if r := call("Status", `{"identity":`+identity(1, 3)+`}`); fmt.Sprint(r["answer"]) != "[5]" {
		t.Errorf("without a generation: %v", r)
	}
	if code, doc := ask(t, a, "write", "--symbol", "Main.active", "--data", strings.Repeat("00", 32)); code != exitADS {
		t.Errorf("a write to what the program has: exit %d, %+v", code, doc)
	}
}
