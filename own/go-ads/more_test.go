// SPDX-License-Identifier: MIT

package main

import (
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/json"
	"encoding/pem"
	"fmt"
	"math/big"
	"net"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// recipe calls the methods of the program of docs/TRANSACTIONS.md at a device.
type recipe struct {
	t          *testing.T
	a          []string
	generation string
}

func newRecipe(t *testing.T, a []string) *recipe {
	t.Helper()
	r := &recipe{t: t, a: a}
	generation, _ := json.Marshal(r.call("Describe", "{}")["generation"])
	r.generation = string(generation)
	return r
}

func (r *recipe) call(method, arguments string) map[string]any {
	r.t.Helper()
	code, doc := ask(r.t, r.a, "call", "--symbol", "Main.recipe", "--method", method, "--arguments", arguments)
	if code != 0 {
		r.t.Fatalf("%s: exit %d, %+v", method, code, doc.Error)
	}
	return doc.Result.(map[string]any)["returnValue"].(map[string]any)
}

func bytesJSON(b []byte) string {
	parts := make([]string, len(b))
	for i := range b {
		parts[i] = fmt.Sprint(b[i])
	}
	return "[" + strings.Join(parts, ",") + "]"
}

// identity is that of a transaction: with the revision of the fixture (3 online changes), unless a field says otherwise.
func (r *recipe) identity(id byte, fields ...string) string {
	version, schema, timestamp := "0", "ads-interop-rec1", "1766707200"
	for i := 0; i+1 < len(fields); i += 2 {
		switch fields[i] {
		case "version":
			version = fields[i+1]
		case "schema":
			schema = fields[i+1]
		case "timestamp":
			timestamp = fields[i+1]
		}
	}
	return fmt.Sprintf(`{"version":%s,"schema":%s,"generation":%s,"id":%s,"onlineChanges":3,"timestamp":%s,"digest":%s}`,
		version, bytesJSON([]byte(schema)), r.generation, bytesJSON(append([]byte{id}, make([]byte, 15)...)), timestamp, bytesJSON(make([]byte, 32)))
}

func (r *recipe) submit(id byte, fields ...string) string {
	r.t.Helper()
	return short(r.call("Submit", fmt.Sprintf(`{"identity":%s,"values":{"enabled":true,"speed":1,"ratio":0.5,"name":"a"}}`, r.identity(id, fields...))))
}

func (r *recipe) status(id byte) string {
	r.t.Helper()
	return short(r.call("Status", `{"identity":`+r.identity(id)+`}`))
}

func (r *recipe) cancel(id byte) string {
	r.t.Helper()
	return short(r.call("Cancel", `{"identity":`+r.identity(id)+`}`))
}

// settled waits until the task has decided about a transaction.
func (r *recipe) settled(id byte) string {
	r.t.Helper()
	for range 200 {
		if got := r.status(id); !strings.HasPrefix(got, "[1] [1] ") {
			return got
		}
		time.Sleep(10 * time.Millisecond)
	}
	r.t.Fatal("still pending")
	return ""
}

func (r *recipe) control(name string, value uint32) {
	r.t.Helper()
	data := fmt.Sprintf("%02x000000", value)
	if name == "hold" {
		data = data[:2]
	}
	want(r.t, r.a, `{}`, "write", "--symbol", "Test."+name, "--data", data)
}

// short is the answer, the state and the reason of a reply.
func short(reply map[string]any) string {
	return fmt.Sprint(reply["answer"], reply["state"], reply["reason"])
}

// TestTransactionRefusals is what a request gets that makes no record, in the order of the contract.
func TestTransactionRefusals(t *testing.T) {
	r := newRecipe(t, device(t, "transactions"))
	r.control("hold", 1)
	if got := r.submit(1); got != "[1] [1] [0]" {
		t.Fatalf("a submit while the task is held: %s", got)
	}
	for what, got := range map[string][2]string{
		"the same identity again":         {r.submit(1), "[1] [1] [0]"},
		"the same number, another time":   {r.submit(1, "timestamp", "5"), "[3] [1] [0]"},
		"another version of the contract": {r.submit(2, "version", "1"), "[6] [0] [0]"},
		"another schema":                  {r.submit(2, "schema", "ads-interop-rec2"), "[7] [0] [0]"},
		"a status without a record":       {r.status(9), "[2] [0] [0]"},
	} {
		if got[0] != got[1] {
			t.Errorf("%s: %s, want %s", what, got[0], got[1])
		}
	}
	// A cancel of what is pending is decided by the task, and one of what nobody sent makes a record.
	if got := r.cancel(1); got != "[1] [1] [0]" {
		t.Errorf("cancel of a pending one: %s", got)
	}
	// Six records are for Submit and two more for Cancel: 1 is there, 2 to 6 fit, 7 does not.
	for id := byte(2); id <= 6; id++ {
		if got := r.submit(id); got != "[1] [1] [0]" {
			t.Fatalf("submit %d: %s", id, got)
		}
	}
	if got := r.submit(7); got != "[9] [0] [0]" {
		t.Errorf("a submit without room: %s", got)
	}
	if got, more := r.cancel(7), r.cancel(8); got != "[1] [4] [0]" || more != "[1] [4] [0]" {
		t.Errorf("the room that is kept for cancels: %s, %s", got, more)
	}
	if got := r.cancel(10); got != "[9] [0] [0]" {
		t.Errorf("a cancel without room: %s", got)
	}
	if d := r.call("Describe", "{}"); fmt.Sprintln(d["freeForSubmit"], d["freeForCancel"]) != "0 0\n" {
		t.Errorf("a full generation: %v", d)
	}
	// A restart with the records decides the pending ones: nothing of them was assigned.
	r.control("command", uint32(commandRestartWithRecords))
	if got := r.status(2); got != "[1] [3] [3]" {
		t.Errorf("pending at a restart: %s", got)
	}
	r.control("hold", 0)
	if got := r.settled(1); got != "[1] [3] [3]" {
		t.Errorf("after the restart: %s", got)
	}
}

// TestTransactionOrder has several pending when the task starts: they are applied in the order they came, so the last one stays.
func TestTransactionOrder(t *testing.T) {
	r := newRecipe(t, device(t, "transactions"))
	r.control("hold", 1)
	for id := byte(1); id <= 6; id++ {
		got := short(r.call("Submit", fmt.Sprintf(`{"identity":%s,"values":{"enabled":true,"speed":%d,"ratio":0.5,"name":"a"}}`, r.identity(id), id)))
		if got != "[1] [1] [0]" {
			t.Fatalf("submit %d: %s", id, got)
		}
	}
	r.control("hold", 0)
	for id := byte(1); id <= 6; id++ {
		if got := r.settled(id); got != "[1] [2] [0]" {
			t.Fatalf("%d: %s", id, got)
		}
	}
	want(t, r.a, `{"value":{"enabled":true,"speed":6,"ratio":0.5,"name":"a"}}`, "read-value", "--symbol", "Main.active")
}

// TestTransactionGenerations is the end of a generation, and what a client is told about the one before.
func TestTransactionGenerations(t *testing.T) {
	r := newRecipe(t, device(t, "transactions"))
	if got := r.submit(1); got != "[1] [1] [0]" {
		t.Fatalf("submit: %s", got)
	}
	if got := r.settled(1); got != "[1] [2] [0]" {
		t.Fatalf("applied: %s", got)
	}
	r.control("hold", 1)
	r.control("command", uint32(commandEndGeneration))
	if d := r.call("Describe", "{}"); fmt.Sprint(d["flags"]) != "1" {
		t.Errorf("the description of a generation that ends: %v", d)
	}
	if got := r.submit(2); got != "[8] [0] [0]" {
		t.Errorf("a submit while the generation ends: %s", got)
	}
	if got := r.cancel(3); got != "[1] [4] [0]" {
		t.Errorf("a cancel while the generation ends: %s", got)
	}
	r.control("hold", 0)
	old := *r
	for range 200 {
		if next := newRecipe(t, r.a); next.generation != old.generation {
			r = next
			break
		}
		time.Sleep(10 * time.Millisecond)
	}
	if r.generation == old.generation {
		t.Fatal("no new generation")
	}
	// The generation before answers Status, and nothing else.
	if got := old.status(1); got != "[1] [2] [0]" {
		t.Errorf("a status of the generation before: %s", got)
	}
	if got := old.status(9); got != "[4] [0] [0]" {
		t.Errorf("a status without a record in the generation before: %s", got)
	}
	if got := old.submit(4); got != "[4] [0] [0]" {
		t.Errorf("a submit to the generation before: %s", got)
	}
	// A restart without the records forgets both.
	r.control("command", uint32(commandRestartWithoutRecords))
	if got := old.status(1); got != "[4] [0] [0]" {
		t.Errorf("after a restart without records: %s", got)
	}
}

// TestTransactionFaults is each answer that a test makes wrong on purpose.
func TestTransactionFaults(t *testing.T) {
	r := newRecipe(t, device(t, "transactions"))
	r.submit(1)
	if got := r.settled(1); got != "[1] [2] [0]" {
		t.Fatalf("applied: %s", got)
	}
	right, _ := json.Marshal(r.call("Status", `{"identity":`+r.identity(1)+`}`))
	for fault, want := range map[uint32]string{faultUnknownState: "[1] [9] [0]", faultRejectedWithoutReason: "[1] [3] [0]", faultNoRecordForAll: "[2] [0] [0]", faultRefusalWithRecord: "[4] [2] [0]"} {
		r.control("fault", fault)
		if got := r.status(1); got != want {
			t.Errorf("fault %d: %s, want %s", fault, got, want)
		}
	}
	for _, fault := range []uint32{faultOtherDigest, faultUnknownFlag} {
		r.control("fault", fault)
		if got, _ := json.Marshal(r.call("Status", `{"identity":`+r.identity(1)+`}`)); string(got) == string(right) {
			t.Errorf("fault %d changes nothing: %s", fault, got)
		}
	}
	r.control("fault", faultMoreFreeThanRecords)
	if d := r.call("Describe", "{}"); fmt.Sprint(d["freeForCancel"]) != "9" {
		t.Errorf("more free records than there are: %v", d)
	}
	r.control("fault", 0)
	if got, _ := json.Marshal(r.call("Status", `{"identity":`+r.identity(1)+`}`)); string(got) != string(right) {
		t.Errorf("without a fault: %s, want %s", got, right)
	}
	// A method that the program does not have, and one with too few bytes, are ADS errors.
	if code, doc := ask(t, r.a, "call", "--symbol", "Main.recipe", "--method", "Nothing", "--arguments", "{}"); code == 0 {
		t.Errorf("a method that is not there: %+v", doc)
	}
}

// pki makes a CA and certificates for 127.0.0.1, each with its key in one PEM file as --tls-cert takes it.
func pki(t *testing.T, dir, ca string, names ...string) {
	t.Helper()
	write := func(name string, der []byte, key *ecdsa.PrivateKey) {
		b := pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der})
		if key != nil {
			k, err := x509.MarshalPKCS8PrivateKey(key)
			if err != nil {
				t.Fatal(err)
			}
			b = append(b, pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: k})...)
		}
		if err := os.WriteFile(filepath.Join(dir, name+".pem"), b, 0o600); err != nil {
			t.Fatal(err)
		}
	}
	template := func(serial int64, name string) *x509.Certificate {
		return &x509.Certificate{SerialNumber: big.NewInt(serial), Subject: pkix.Name{CommonName: name}, NotBefore: time.Now().Add(-time.Hour), NotAfter: time.Now().Add(time.Hour),
			KeyUsage: x509.KeyUsageDigitalSignature, ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth, x509.ExtKeyUsageClientAuth}, IPAddresses: []net.IP{net.IPv4(127, 0, 0, 1)}}
	}
	caKey, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	root := template(1, ca)
	root.IsCA, root.BasicConstraintsValid, root.KeyUsage = true, true, x509.KeyUsageCertSign
	der, err := x509.CreateCertificate(rand.Reader, root, root, &caKey.PublicKey, caKey)
	if err != nil {
		t.Fatal(err)
	}
	write(ca, der, nil)
	for i, name := range names {
		key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
		if err != nil {
			t.Fatal(err)
		}
		der, err := x509.CreateCertificate(rand.Reader, template(int64(i+2), name), root, &key.PublicKey, caKey)
		if err != nil {
			t.Fatal(err)
		}
		write(name, der, key)
	}
}

// TestSecure is Secure ADS with a shared CA: who has a certificate of it and a route is let in, and nobody else.
func TestSecure(t *testing.T) {
	dir := t.TempDir()
	pki(t, dir, "ca", "server", "client")
	pki(t, dir, "other-ca", "other-client")
	file := func(name string) string { return filepath.Join(dir, name+".pem") }
	a := device(t, "baseline", "--tls-cert", file("server"), "--tls-ca", file("ca"))
	with := func(cert, ca string) []string {
		return []string{"--tls-cert", file(cert), "--tls-ca", file(ca), "--timeout-ms", "2000"}
	}
	want(t, a, `{"adsState":5,"deviceState":0}`, "state", with("client", "ca")...)
	want(t, a, `{"data":"c7cf"}`, "read", append(with("client", "ca"), "--symbol", "Main.int1", "--length", "2")...)
	for what, flags := range map[string][]string{
		"a client of another CA":           with("other-client", "ca"),
		"a client that trusts another CA":  with("client", "other-ca"),
		"a certificate file without a key": with("ca", "ca"),
		"a CA file that is not there":      with("client", "nothing"),
		"a CA file without a certificate":  {"--tls-cert", file("client"), "--tls-ca", filepath.Join(dir, "empty.pem")},
		"plain ADS at the port of the TLS": {"--timeout-ms", "1000"},
	} {
		_ = os.WriteFile(filepath.Join(dir, "empty.pem"), []byte("nothing\n"), 0o600)
		if code, doc := ask(t, a, "state", flags...); code == 0 {
			t.Errorf("%s: answered, %+v", what, doc)
		}
	}
	// Flags that do not go together are refused before anything is sent.
	for _, flags := range [][]string{{"--tls-ca", file("ca")}, {"--tls-cert", file("client")}, {"--tls-cert", file("client"), "--tls-ca", file("ca"), "--tls-fingerprint", strings.Repeat("0", 64)},
		{"--tls-cert", file("client"), "--tls-fingerprint", "00"}, {"--tls-cert", file("client"), "--tls-fingerprint", strings.Repeat("0", 64), "--tls-user", "u"},
		{"--tls-cert", file("client"), "--tls-ca", file("ca"), "--tls-user", "u", "--tls-password", "p"}} {
		args := append(append([]string{"client", "state"}, a...), "--target-port", "25000")
		if code, out := output(t, append(args, flags...)...); code != exitUsage || out != "" {
			t.Errorf("%v: exit %d, %q", flags, code, out)
		}
	}
}

// TestServerFlags is what a server refuses to start with.
func TestServerFlags(t *testing.T) {
	for _, args := range [][]string{
		{"--route", "1.2.3=10.0.0.1"}, {"--route", "1.2.3.4.1.1=::1"}, {"--route", "1.2.3.4.1.256=10.0.0.1"}, {"--port", "0"}, {"--nonsense", "1"},
		{"--tls-cert", "a"}, {"--tls-ca", "a"}, {"--local-socket", ""}, {"--ads-port", "851"},
		{"--local-router", "nowhere"}, {"--local-router", "unix:"}, {"--local-router", "127.0.0.1:48900", "--port", "1"}, {"--local-router", "127.0.0.1:48900", "--route", "1.2.3.4.1.1=10.0.0.1"},
		{"--local-router", "127.0.0.1:48900", "--ads-port", "0"},
		{"--mqtt", "broker"}, {"--mqtt", "broker:0", "--mqtt-network", "n"}, {"--mqtt", "broker:1883"}, {"--mqtt", "broker:1883", "--mqtt-network", "a/b"}, {"--mqtt", "broker:1883", "--mqtt-network", ""},
		{"--mqtt", "broker:1883", "--mqtt-network", "n", "--tls-cert", "a"}, {"--mqtt-network", "n"},
	} {
		if cfg, err := parseServer(args); err == nil {
			t.Errorf("%v: accepted as %+v", args, cfg)
		}
		if code, out := output(t, append([]string{"server"}, args...)...); code != exitUsage || out != "" {
			t.Errorf("server %v: exit %d, %q", args, code, out)
		}
	}
	for args, want := range map[string]serverConfig{
		"--local-router unix:/run/a --ads-port 851":           {fixture: "baseline", register: "unix:/run/a", adsPort: 851},
		"--mqtt broker:1883 --mqtt-network n --fixture types": {fixture: "types", broker: "broker:1883", network: "n"},
		"--tls-cert a --tls-ca b":                             {fixture: "baseline", cert: "a", ca: "b", port: 8016},
		"":                                                    {fixture: "baseline", port: 48898},
	} {
		if cfg, err := parseServer(strings.Fields(args)); err != nil || fmt.Sprintf("%+v", cfg) != fmt.Sprintf("%+v", want) {
			t.Errorf("%q: %+v, %v, want %+v", args, cfg, err, want)
		}
	}
	// A fixture that is not there, and files of Secure ADS that are not, end the server before it is ready.
	if code, _ := output(t, "server", "--fixture", "nonsense"); code != exitUsage {
		t.Errorf("a fixture that is not there: exit %d", code)
	}
	t.Setenv("ADS_INTEROP_RUN", t.TempDir())
	if code, _ := output(t, "server", "--port", "1", "--tls-cert", "/nothing", "--tls-ca", "/nothing"); code != 1 {
		t.Errorf("certificates that are not there: exit %d", code)
	}
}
