// SPDX-License-Identifier: MIT

package main

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"fmt"
	"net"
	"net/netip"
	"os"
	"os/signal"
	"path/filepath"
	"strings"
	"syscall"
	"time"

	"github.com/otfabric/go-ads/adscodec"
	"github.com/otfabric/go-ads/adsmqtt"
	"github.com/otfabric/go-ads/ams"
	"github.com/otfabric/go-ads/client"
	"github.com/otfabric/go-ads/discovery"
	"github.com/otfabric/go-ads/secure"
	"github.com/otfabric/go-ads/server"
)

const (
	readyFile = "ready"
	// The one handle by name that the cases of the harness ask every server with sum commands for. It is
	// a name and no symbol of a fixture: the test server of ads-rs has it, with this value.
	handleName  = "SYMBOL"
	handleValue = 77
	// What the file service starts with, as docs/FILES.md has it.
	passwdSize   = 888
	restartIndex = 7
)

// Where a server listens besides its TCP port: for the programs of its machine, and on UDP.
var (
	localRouter      = "127.0.0.1:48900"
	discoveryAddress = "0.0.0.0:48899"
)

// runDir is where a server says that it is ready, and keeps its files.
func runDir() string {
	if d := os.Getenv("ADS_INTEROP_RUN"); d != "" {
		return d
	}
	return "/run/ads-interop"
}

type route struct {
	id ams.NetID
	ip netip.Addr
}

// serverConfig is what the flags of a server say.
type serverConfig struct {
	fixture  string
	port     uint16
	routes   []route
	cert, ca string
	socket   string // of its own router, in place of 127.0.0.1:48900
	register string // the router of the machine to be a program at
	adsPort  uint16 // with register; 0 for that of the fixture
	broker   string
	network  string
}

func parseServer(args []string) (serverConfig, error) {
	cfg := serverConfig{fixture: "baseline"}
	f, err := parseFlags(args, []string{"fixture", "port", "tls-cert", "tls-ca", "local-socket", "local-router", "ads-port", "mqtt", "mqtt-network"}, "route")
	if err != nil {
		return cfg, err
	}
	if f.has("fixture") {
		cfg.fixture = f.get("fixture")
	}
	for _, r := range f.many["route"] {
		id, ip, _ := strings.Cut(r, "=")
		netID, err := parseNetID("--route", id)
		if err != nil {
			return cfg, err
		}
		addr, err := netip.ParseAddr(ip)
		if err != nil || !addr.Is4() {
			return cfg, usagef("--route: %q is not an IPv4 address", ip)
		}
		cfg.routes = append(cfg.routes, route{netID, addr})
	}
	not := func(with string, names ...string) error {
		for _, name := range names {
			if f.has(name) || name == "route" && len(cfg.routes) > 0 {
				return usagef("--%s does not go with --%s", name, with)
			}
		}
		return nil
	}
	switch {
	case f.has("local-router"):
		if cfg.register, err = routerAddress("--local-router", f.get("local-router")); err != nil {
			return cfg, err
		}
		if err := not("local-router", "port", "route", "tls-cert", "tls-ca", "local-socket", "mqtt", "mqtt-network"); err != nil {
			return cfg, err
		}
		port, err := f.number("ads-port", 1, 65535, 0)
		if err != nil {
			return cfg, err
		}
		cfg.adsPort = uint16(port)
		return cfg, nil
	case f.has("ads-port"):
		return cfg, usagef("--ads-port needs --local-router")
	case f.has("mqtt"):
		if cfg.broker, err = hostPort("--mqtt", f.get("mqtt")); err != nil {
			return cfg, err
		}
		if err := not("mqtt", "port", "route", "tls-cert", "tls-ca", "local-socket"); err != nil {
			return cfg, err
		}
		if !f.has("mqtt-network") {
			return cfg, usagef("--mqtt needs --mqtt-network")
		}
		cfg.network, err = networkName(f.get("mqtt-network"))
		return cfg, err
	case f.has("mqtt-network"):
		return cfg, usagef("--mqtt-network needs --mqtt")
	}
	if f.has("tls-cert") != f.has("tls-ca") {
		return cfg, usagef("--tls-cert and --tls-ca go together")
	}
	cfg.cert, cfg.ca, cfg.socket = f.get("tls-cert"), f.get("tls-ca"), f.get("local-socket")
	if f.has("local-socket") && cfg.socket == "" {
		return cfg, usagef("--local-socket is empty")
	}
	fallback := int64(48898)
	if cfg.cert != "" {
		fallback = 8016
	}
	port, err := f.number("port", 1, 65535, fallback)
	cfg.port = uint16(port)
	return cfg, err
}

func runServer(args []string) int {
	cfg, err := parseServer(args)
	if err != nil {
		return usage(err.Error())
	}
	b, err := readFixture(cfg.fixture)
	if err != nil {
		return usage(err.Error())
	}
	f, err := ParseFixture(b)
	if err != nil {
		return usage(fmt.Sprintf("fixture %s: %v", cfg.fixture, err))
	}
	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGTERM, syscall.SIGINT)
	defer stop()
	if err := serve(ctx, cfg, f); err != nil {
		_, _ = fmt.Fprintln(stderr, "ads-interop:", err)
		return 1
	}
	emit(map[string]any{"event": "stopped"})
	return exitOK
}

// ready tells that the server answers: a line on stdout, and the file that the health check looks for.
func ready(cfg serverConfig, addr ams.Addr, port any) error {
	emit(map[string]any{"event": "ready", "adapter": adapterName, "fixture": cfg.fixture, "netId": addr.NetID.String(), "adsPort": addr.Port, "port": port})
	return os.WriteFile(filepath.Join(runDir(), readyFile), nil, 0o644)
}

// serve runs a server until ctx ends.
func serve(ctx context.Context, cfg serverConfig, f Fixture) error {
	_ = os.Remove(filepath.Join(runDir(), readyFile))
	addr, err := f.Addr()
	if err != nil {
		return err
	}
	failed := make(chan error, 8)
	background := func(what string, run func() error) {
		go func() {
			if err := run(); err != nil && ctx.Err() == nil {
				failed <- fmt.Errorf("%s: %w", what, err)
			}
		}()
	}
	wait := func() error {
		select {
		case <-ctx.Done():
			return nil
		case err := <-failed:
			return err
		}
	}
	switch {
	case cfg.register != "":
		return registered(ctx, cfg, f, addr)
	case cfg.broker != "":
		router, err := newRouter(ctx, cfg, f, addr, server.InsecureAllowAnyClient())
		if err != nil {
			return err
		}
		defer func() { _ = router.Close() }()
		connected := make(chan struct{}, 1)
		mqtt := adsmqtt.Config{Address: cfg.broker, Network: cfg.network, NetID: addr.NetID, InsecurePlain: true, Name: f.DeviceName,
			Events: func(e adsmqtt.Event) {
				if e.Kind == adsmqtt.Connected {
					select {
					case connected <- struct{}{}:
					default:
					}
				}
			}}
		background("mqtt", func() error { return adsmqtt.Serve(ctx, mqtt, router) })
		select {
		case <-connected:
		case err := <-failed:
			return err
		case <-ctx.Done():
			return nil
		}
		if err := ready(cfg, addr, nil); err != nil {
			return err
		}
		return wait()
	}

	var opts []server.Option
	byAddress := map[netip.Addr][]ams.NetID{}
	for _, r := range cfg.routes {
		opts = append(opts, server.WithRoute(r.id, r.ip))
		byAddress[r.ip] = append(byAddress[r.ip], r.id)
	}
	if cfg.cert != "" {
		settings, err := secureSettings(cfg, addr.NetID)
		if err != nil {
			return err
		}
		opts = append(opts, server.WithTLS(settings), server.WithEvents(func(e server.Event) { connection(e, byAddress) }))
	}
	router, err := newRouter(ctx, cfg, f, addr, opts...)
	if err != nil {
		return err
	}
	defer func() { _ = router.Close() }()
	ln, err := net.Listen("tcp", fmt.Sprintf("0.0.0.0:%d", cfg.port))
	if err != nil {
		return err
	}
	background("ads", func() error { return router.Serve(ln) })
	if cfg.cert == "" {
		// The programs of this machine, and who asks on UDP. Neither has TLS.
		network, address := "tcp", localRouter
		if cfg.socket != "" {
			network, address = "unix", cfg.socket
			_ = os.Remove(address)
		}
		local, err := net.Listen(network, address)
		if err != nil {
			return err
		}
		background("local router", func() error { return router.ServeLocal(local, addr.NetID) })
		v := f.DeviceVersion
		responder, err := discovery.NewResponder(discovery.Info{NetID: addr.NetID, Name: f.DeviceName, Version: discovery.Version{Major: v.Major, Minor: v.Minor, Build: v.Build}},
			func(_ context.Context, r discovery.RouteRequest) error {
				// The route changes the answer only: it lets no client in.
				if r.UserName != "Administrator" || r.Password != "1" {
					return adscodec.CodeInvalidAccess
				}
				return nil
			})
		if err != nil {
			return err
		}
		defer func() { _ = responder.Close() }()
		udp := discoveryAddress
		background("udp", func() error { return responder.ListenAndServe(udp) })
	}
	if err := ready(cfg, addr, cfg.port); err != nil {
		return err
	}
	return wait()
}

// connection prints what the router says about a connection with Secure ADS. The library tells the address
// and, for one that it refuses, the reason. It tells neither the certificate nor the NetID that it verified:
// the NetID here is the one that has the route from that address, when there is exactly one.
func connection(e server.Event, byAddress map[netip.Addr][]ams.NetID) {
	if e.Kind != server.ConnectionAccepted && e.Kind != server.ConnectionRefused {
		return
	}
	var netID, reason any
	if ids := byAddress[e.Remote.Addr()]; len(ids) == 1 {
		netID = ids[0].String()
	}
	if e.Kind == server.ConnectionRefused {
		reason = e.Reason
	}
	emit(map[string]any{"event": "connection", "accepted": e.Kind == server.ConnectionAccepted, "netId": netID, "certificate": nil, "reason": reason})
}

// secureSettings are those of Secure ADS. The library knows a client by its NetID and by what its
// certificate has to name: here the address of its route. So a client needs a certificate of the CA
// and a route, where the contract asks for the certificate alone.
func secureSettings(cfg serverConfig, id ams.NetID) (s secure.Server, err error) {
	if s.Certificate, err = tls.LoadX509KeyPair(cfg.cert, cfg.cert); err != nil {
		return s, fmt.Errorf("--tls-cert: %w", err)
	}
	pem, err := os.ReadFile(cfg.ca)
	if err != nil {
		return s, fmt.Errorf("--tls-ca: %w", err)
	}
	if s.Roots = x509.NewCertPool(); !s.Roots.AppendCertsFromPEM(pem) {
		return s, errors.New("--tls-ca: no certificate in the file")
	}
	s.NetID = id
	for _, r := range cfg.routes {
		s.Peers = append(s.Peers, secure.Peer{NetID: r.id, Name: r.ip.String()})
	}
	return s, nil
}

// newRouter makes the router of a server, with the device of the fixture and its system service.
func newRouter(ctx context.Context, cfg serverConfig, f Fixture, addr ams.Addr, opts ...server.Option) (*server.Router, error) {
	router, err := server.NewRouter(opts...)
	if err != nil {
		return nil, err
	}
	device, err := newDevice(ctx, f, addr)
	if err != nil {
		return nil, err
	}
	system, err := newSystemService(f, addr.NetID)
	if err != nil {
		return nil, err
	}
	return router, errors.Join(router.Add(device), router.Add(system))
}

// writable says which symbols a client may write: the ones that the cases of the harness write.
func writable(fixture, name string) bool {
	name = strings.ToLower(name)
	switch fixture {
	case "types", "shapes":
		return true
	case "transactions":
		return name == "test.hold" || name == "test.fault"
	}
	return strings.Contains(name, "scratch") || strings.Contains(name, "watched")
}

// newDevice makes the device of a fixture: its symbols, its types, its methods and its state.
func newDevice(ctx context.Context, f Fixture, addr ams.Addr) (*server.Server, error) {
	v := f.DeviceVersion
	// The .NET packages of Beckhoff ask for a notification in a form of their own, which the library refuses
	// unless it is told to accept it; see own/go-ads/README.md.
	opts := []server.Option{server.WithInfo(adscodec.DeviceInfo{Name: f.DeviceName, Major: v.Major, Minor: v.Minor, Build: v.Build}),
		server.WithCompatibility(server.DotNetAddNotification)}
	program := f.program()
	if program != nil {
		opts = append(opts, server.WithHandlerTimeout(lostAnswerWait+10*time.Second))
	}
	s, err := server.New(addr, opts...)
	if err != nil {
		return nil, err
	}
	s.SetState(adscodec.DeviceState{ADS: adscodec.State(f.ADSState), Device: f.DeviceState})
	if err := s.AddTypes(f.DataTypes...); err != nil {
		return nil, err
	}
	for _, sym := range f.Symbols {
		if program != nil && strings.EqualFold(sym.Name, program.Controls+".command") {
			continue // the program has it
		}
		if variant, ok := sym.Value.(adscodec.Variant); ok {
			if err := errors.Join(s.AddSymbol(server.Symbol{Name: sym.Name, Type: sym.Type, Writable: true}), s.SetVariant(sym.Name, variant)); err != nil {
				return nil, err
			}
			continue
		}
		data, err := f.Data(sym)
		if err != nil {
			return nil, err
		}
		symbol := server.Symbol{Name: sym.Name, Type: sym.Type, Data: data, Writable: writable(f.Name, sym.Name)}
		if program != nil && !symbol.Writable {
			symbol.Refusal = adscodec.CodeAccessDenied // what docs/TRANSACTIONS.md has for what the program protects
		}
		if err := s.AddSymbol(symbol); err != nil {
			return nil, err
		}
	}
	for _, p := range f.Properties {
		data, err := f.Data(p)
		if err != nil {
			return nil, err
		}
		if err := s.HandleSymbol(p.Name, p.Type, func(context.Context, server.Request) ([]byte, error) { return data, nil },
			func(_ context.Context, r server.Request) ([]byte, error) { data = r.Data; return nil, nil }); err != nil {
			return nil, err
		}
	}
	if err := s.HandleSymbol(handleName, "DINT", func(context.Context, server.Request) ([]byte, error) { return []byte{handleValue, 0, 0, 0}, nil }, nil); err != nil {
		return nil, err
	}
	s.HandleControl(func(_ context.Context, r server.Request) ([]byte, error) {
		s.SetState(adscodec.DeviceState{ADS: r.ADSState, Device: r.DeviceState})
		return nil, nil
	})
	if program != nil {
		return s, startProgram(ctx, s, f, program)
	}
	return s, recordedCalls(s, f)
}

// refusedCall is what the application answers to a call that the fixture does not list: the general error 1, as the
// case "method.refused" of the harness has it.
const refusedCall = adscodec.ReturnCode(1)

// recordedCalls answers the calls that a fixture lists, and refuses any other.
func recordedCalls(s *server.Server, f Fixture) error {
	for _, sym := range f.Symbols {
		for _, t := range f.Types {
			if t.Name != sym.Type {
				continue
			}
			for _, m := range t.Methods {
				if err := s.HandleMethod(sym.Name, m.Name, func(_ context.Context, c server.Call) (server.Result, error) {
					for _, known := range m.Calls {
						if string(known.Input) == string(c.Request.Data) {
							return server.Result{Return: known.ReturnValue, Outputs: known.Outputs}, nil
						}
					}
					return server.Result{}, refusedCall
				}); err != nil {
					return err
				}
			}
		}
	}
	return nil
}

// newSystemService makes the system service: the files of docs/FILES.md in a directory of its own, and
// the state of index group 240.
func newSystemService(f Fixture, id ams.NetID) (*server.Server, error) {
	s, err := server.New(ams.Addr{NetID: id, Port: adscodec.PortSystemService})
	if err != nil {
		return nil, err
	}
	dir, err := os.MkdirTemp(runDir(), "files-")
	if err != nil {
		return nil, err
	}
	for _, d := range []string{"data/sub", "etc", "boot"} {
		if err := os.MkdirAll(filepath.Join(dir, d), 0o755); err != nil {
			return nil, err
		}
	}
	if err := os.WriteFile(filepath.Join(dir, "etc", "passwd"), make([]byte, passwdSize), 0o644); err != nil {
		return nil, err
	}
	served, err := server.OpenFiles(dir, server.FileOptions{Write: true, Delete: true, Boot: "boot"})
	if err != nil {
		return nil, err
	}
	v := f.DeviceVersion
	state := adscodec.SystemState{DeviceState: adscodec.DeviceState{ADS: adscodec.State(f.ADSState), Device: f.DeviceState},
		RestartIndex: restartIndex, Version: v.Major, Revision: v.Minor, Build: v.Build}
	return s, errors.Join(s.ServeFiles(served), s.ServeSystemState(func(context.Context) (adscodec.SystemState, error) { return state, nil }))
}

// registered serves the device as a program at the router of its machine. It has the NetID of that
// router, which a client at the router is told.
func registered(ctx context.Context, cfg serverConfig, f Fixture, addr ams.Addr) error {
	limit, cancel := context.WithTimeout(ctx, 20*time.Second)
	defer cancel()
	probe, err := client.Dial(limit, cfg.register, client.WithRegistration(0))
	if err != nil {
		return err
	}
	addr.NetID = probe.LocalAddr().NetID
	if err := probe.Close(); err != nil {
		return err
	}
	if cfg.adsPort != 0 {
		addr.Port = cfg.adsPort
	}
	device, err := newDevice(ctx, f, addr)
	if err != nil {
		return err
	}
	defer func() { _ = device.Close() }()
	registration, err := device.Register(limit, cfg.register)
	if err != nil {
		return err
	}
	defer func() { _ = registration.Close() }()
	if err := ready(cfg, addr, nil); err != nil {
		return err
	}
	select {
	case <-registration.Done():
		if ctx.Err() == nil {
			return fmt.Errorf("the router ended the registration: %w", registration.Err())
		}
		return nil
	case <-ctx.Done():
		return nil
	}
}
