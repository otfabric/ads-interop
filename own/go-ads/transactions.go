// SPDX-License-Identifier: MIT

package main

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"errors"
	"fmt"
	"sync"
	"time"

	"github.com/otfabric/go-ads/adscodec"
	"github.com/otfabric/go-ads/server"
)

// The PLC program of docs/TRANSACTIONS.md: it takes a set of values with one call, and
// assigns all of them or none in a later cycle. The library carries the calls; the states
// are written here, from that document. The library has a program of its own for its tests,
// which is not public, so this is the adapter's.
//
// A real program has a task and methods that run at different moments. Here one lock is
// around each cycle and each call, so neither sees half of the other.

const (
	stateNone byte = iota
	statePending
	stateApplied
	stateRejected
	stateCancelled
)

const (
	reasonNone byte = iota
	reasonRevision
	reasonValues
	reasonRestart
)

const (
	answerRecord byte = iota + 1
	answerNoRecord
	answerOtherIdentity
	answerGeneration
	answerNoGeneration
	answerVersion
	answerSchema
	answerClosing
	answerFull
)

// Writing one of these to <controls>.command does it.
const (
	commandOnlineChange uint32 = iota + 1
	commandRestartWithRecords
	commandRestartWithoutRecords
	commandRestartWithoutGeneration
	commandEndGeneration
	commandLoseNextAnswer
)

// What is written to <controls>.fault makes the answers wrong until it is 0.
const (
	faultOtherDigest uint32 = iota + 1
	faultUnknownState
	faultRejectedWithoutReason
	faultNoRecordForAll
	faultRefusalWithRecord
	faultMoreFreeThanRecords
	faultOtherVersion
	faultUnknownFlag
)

const (
	// The identity: version, schema, generation, identifier, count of online changes, time of the build, digest.
	identitySize = 92
	replySize    = 8 + identitySize
	appInfo      = "TwinCAT_SystemInfoVarList._AppInfo."
	cycleTime    = 10 * time.Millisecond
	// How long the call whose answer gets lost keeps its answer back. The library answers every call;
	// a client that waits shorter than this sees none.
	lostAnswerWait = 20 * time.Second
)

type record struct {
	identity        []byte
	values          []byte
	state, reason   byte
	cancelRequested bool
}

func newRecord(identity, values []byte) *record {
	r := &record{identity: identity, values: values, state: statePending}
	if values == nil {
		r.state = stateCancelled
	}
	return r
}

func (r *record) settle(state, reason byte) {
	r.state, r.reason, r.cancelRequested, r.values = state, reason, false, nil
}

type generation struct {
	id      []byte
	records map[string]*record
	pending []*record // in the order they came, which is the one in which they are decided
}

type program struct {
	s        *server.Server
	f        Fixture
	p        *Program
	block    string // the symbol with the methods
	schema   []byte
	checked  int // offset of the member that is checked
	size     int // of the values
	mu       sync.Mutex
	command  uint32
	now      *generation // nil after a restart without a generation
	previous *generation
	closing  bool
	loseNext bool
}

// program returns the program of the fixture, if it has one.
func (f Fixture) program() *Program {
	for _, t := range f.Types {
		if t.Program != nil {
			return t.Program
		}
	}
	return nil
}

func random16() []byte {
	b := make([]byte, 16)
	_, _ = rand.Read(b)
	return b
}

// startProgram adds the methods and the controls of the program to a device, and runs its task until ctx ends.
func startProgram(ctx context.Context, s *server.Server, f Fixture, def *Program) error {
	p := &program{s: s, f: f, p: def, now: &generation{id: random16(), records: map[string]*record{}}}
	var err error
	if p.schema, err = hex.DecodeString(def.Schema); err != nil || len(p.schema) != 16 {
		return fmt.Errorf("the schema of the program is not 16 bytes")
	}
	var target string
	for _, sym := range f.Symbols {
		if sym.Name == def.Target {
			target = sym.Type
		}
		for _, t := range f.Types {
			if t.Name == sym.Type && t.Program == def {
				p.block = sym.Name
			}
		}
	}
	values, ok := f.Table.Lookup(target)
	if !ok || p.block == "" {
		return fmt.Errorf("the program has no target or no function block")
	}
	p.size, p.checked = int(values.Size), -1
	for _, m := range values.Members {
		if m.Name == def.Accept.Member {
			p.checked = int(m.Offset)
		}
	}
	if p.checked < 0 {
		return fmt.Errorf("the target has no member %s", def.Accept.Member)
	}
	// A write to the command does something at once, before its answer: a symbol with a handler.
	command := def.Controls + ".command"
	if err := s.HandleSymbol(command, "UDINT",
		func(context.Context, server.Request) ([]byte, error) {
			p.mu.Lock()
			defer p.mu.Unlock()
			return binary.LittleEndian.AppendUint32(nil, p.command), nil
		},
		func(_ context.Context, r server.Request) ([]byte, error) {
			if len(r.Data) != 4 {
				return nil, adscodec.CodeInvalidSize
			}
			p.mu.Lock()
			defer p.mu.Unlock()
			p.command = binary.LittleEndian.Uint32(r.Data)
			return nil, p.written()
		}); err != nil {
		return err
	}
	for _, method := range []string{"Describe", "Submit", "Status", "Cancel"} {
		if err := s.HandleMethod(p.block, method, func(ctx context.Context, c server.Call) (server.Result, error) {
			return p.call(ctx, method, c.Request.Data)
		}); err != nil {
			return err
		}
	}
	go func() {
		tick := time.NewTicker(cycleTime)
		defer tick.Stop()
		for {
			select {
			case <-ctx.Done():
				return
			case <-tick.C:
				p.mu.Lock()
				if hold, err := s.Value(def.Controls + ".hold"); err == nil && len(hold) == 1 && hold[0] == 0 {
					p.cycle()
				}
				p.mu.Unlock()
			}
		}
	}()
	return nil
}

func (p *program) number(name string) uint32 {
	b, err := p.s.Value(name)
	if err != nil || len(b) != 4 {
		return 0
	}
	return binary.LittleEndian.Uint32(b)
}

func (p *program) count(name string, offset int) {
	b, err := p.s.Value(name)
	if err != nil || len(b) < offset+4 {
		return
	}
	binary.LittleEndian.PutUint32(b[offset:], binary.LittleEndian.Uint32(b[offset:])+1)
	_ = p.s.SetValue(name, b)
}

// revision is the count of online changes and the time of the build, as an identity has them.
func (p *program) revision() []byte {
	b := binary.LittleEndian.AppendUint32(nil, p.number(appInfo+"OnlineChangeCnt"))
	return binary.LittleEndian.AppendUint32(b, p.number(appInfo+"AppTimestamp"))
}

func schemaOf(identity []byte) []byte     { return identity[4:20] }
func generationOf(identity []byte) []byte { return identity[20:36] }
func revisionOf(identity []byte) []byte   { return identity[52:60] }
func keyOf(identity []byte) string        { return string(identity[36:52]) }

// ---- the task --------------------------------------------------------------------

// cycle decides about one transaction, or ends a generation in which all are decided.
func (p *program) cycle() {
	if p.now != nil {
		for len(p.now.pending) > 0 {
			r := p.now.pending[0]
			p.now.pending = p.now.pending[1:]
			if r.state == statePending {
				p.decide(r)
				return
			}
		}
	}
	if p.closing {
		p.begin(true)
	}
}

func (p *program) decide(r *record) {
	if r.cancelRequested {
		r.settle(stateCancelled, reasonNone)
		return
	}
	if string(revisionOf(r.identity)) != string(p.revision()) {
		r.settle(stateRejected, reasonRevision)
		return
	}
	// Everything that can fail comes before the first assignment.
	if len(r.values) != p.size {
		r.settle(stateRejected, reasonValues)
		return
	}
	speed := int32(binary.LittleEndian.Uint32(r.values[p.checked:]))
	if speed < p.p.Accept.Minimum || speed > p.p.Accept.Maximum {
		r.settle(stateRejected, reasonValues)
		return
	}
	_ = p.s.SetValue(p.p.Target, r.values)
	p.count(p.p.Log, 4)
	r.settle(stateApplied, reasonNone)
}

func (p *program) begin(keep bool) {
	p.previous = nil
	if keep && p.now != nil {
		p.previous = p.now
	}
	p.now, p.closing = &generation{id: random16(), records: map[string]*record{}}, false
}

// written does what a command says. The lock is held.
func (p *program) written() error {
	switch p.command {
	case commandOnlineChange:
		p.count(appInfo+"OnlineChangeCnt", 0)
	case commandRestartWithRecords:
		// None of the values of a pending one was assigned: that is certain here.
		if p.now != nil {
			for _, r := range p.now.records {
				if r.state == statePending {
					r.settle(stateRejected, reasonRestart)
				}
			}
		}
	case commandRestartWithoutRecords:
		p.begin(false)
	case commandRestartWithoutGeneration:
		p.begin(false)
		p.now = nil
	case commandEndGeneration:
		p.closing = p.now != nil
	case commandLoseNextAnswer:
		p.loseNext = true
	}
	return nil
}

// ---- the methods -------------------------------------------------------------------

func (p *program) call(ctx context.Context, method string, input []byte) (server.Result, error) {
	p.mu.Lock()
	lose := p.loseNext
	p.loseNext = false
	typ, b, err := p.answer(method, input)
	p.mu.Unlock()
	if err != nil {
		return server.Result{}, err
	}
	if lose {
		// The call was carried out. Its answer waits until nobody is there for it.
		select {
		case <-ctx.Done():
		case <-time.After(lostAnswerWait):
		}
	}
	v, err := p.f.Table.Decode(typ, b)
	if err != nil {
		return server.Result{}, err
	}
	return server.Result{Return: v, Outputs: map[string]any{}}, nil
}

// answer returns the type and the bytes of what a method returns. The lock is held.
func (p *program) answer(method string, input []byte) (string, []byte, error) {
	if method == "Describe" {
		return "ST_TransactionDescription", p.describe(), nil
	}
	if len(input) < identitySize {
		return "", nil, adscodec.CodeInvalidSize
	}
	identity, rest := append([]byte(nil), input[:identitySize]...), append([]byte(nil), input[identitySize:]...)
	var (
		answer byte
		r      *record
	)
	switch method {
	case "Submit":
		answer, r = p.submit(identity, rest)
	case "Status":
		answer, r = p.status(identity)
	case "Cancel":
		answer, r = p.cancel(identity)
	default:
		return "", nil, errors.New("no such method")
	}
	return "ST_TransactionReply", p.reply(answer, r), nil
}

func (p *program) submit(identity, values []byte) (byte, *record) {
	p.count(p.p.Log, 0)
	if log, err := p.s.Value(p.p.Log); err == nil && len(log) >= 8+identitySize+sha256.Size {
		copy(log[8:], identity)
		digest := sha256.Sum256(values)
		copy(log[8+identitySize:], digest[:])
		_ = p.s.SetValue(p.p.Log, log)
	}
	if answer, r, refused := p.refusal(identity, 1+p.p.ReservedForCancel); refused {
		return answer, r
	}
	r := newRecord(identity, values)
	if string(revisionOf(identity)) != string(p.revision()) {
		r.settle(stateRejected, reasonRevision)
	}
	p.now.records[keyOf(identity)] = r
	p.now.pending = append(p.now.pending, r)
	return answerRecord, r
}

func (p *program) cancel(identity []byte) (byte, *record) {
	answer, r, refused := p.refusal(identity, 1)
	if !refused {
		r = newRecord(identity, nil)
		p.now.records[keyOf(identity)] = r
		return answerRecord, r
	}
	if answer == answerRecord && r != nil && r.state == statePending {
		r.cancelRequested = true // the task decides
	}
	return answer, r
}

func (p *program) status(identity []byte) (byte, *record) {
	for _, g := range []*generation{p.now, p.previous} {
		if g != nil && string(generationOf(identity)) == string(g.id) {
			if answer, r, ok := found(identity, g.records); ok {
				return answer, r
			}
		}
	}
	// "No record" is only for a generation that a Submit can still arrive in.
	if p.now == nil {
		return answerNoGeneration, nil
	}
	if string(generationOf(identity)) == string(p.now.id) {
		return answerNoRecord, nil
	}
	return answerGeneration, nil
}

// refusal is what a request gets that makes no record: the record that is there, or why there will be
// none. It is not refused when it can make one. The order is part of the contract. The revision comes
// last, because it makes a record.
func (p *program) refusal(identity []byte, needed int) (byte, *record, bool) {
	if p.now == nil {
		return answerNoGeneration, nil, true
	}
	if string(generationOf(identity)) != string(p.now.id) {
		return answerGeneration, nil, true
	}
	if answer, r, ok := found(identity, p.now.records); ok {
		return answer, r, true
	}
	if binary.LittleEndian.Uint32(identity) != 0 {
		return answerVersion, nil, true
	}
	if string(schemaOf(identity)) != string(p.schema) {
		return answerSchema, nil, true
	}
	if p.closing && needed > 1 {
		return answerClosing, nil, true
	}
	if p.p.Records-len(p.now.records) < needed {
		return answerFull, nil, true
	}
	return 0, nil, false
}

func found(identity []byte, records map[string]*record) (byte, *record, bool) {
	r, ok := records[keyOf(identity)]
	if !ok {
		return 0, nil, false
	}
	if string(r.identity) == string(identity) {
		return answerRecord, r, true
	}
	return answerOtherIdentity, r, true
}

// ---- the answers -------------------------------------------------------------------

func (p *program) reply(answer byte, r *record) []byte {
	b := make([]byte, replySize)
	b[0] = answer
	if r != nil {
		b[1], b[2] = r.state, r.reason
		if r.cancelRequested {
			b[3] = 1
		}
		copy(b[8:], r.identity)
	}
	switch p.number(p.p.Controls + ".fault") {
	case faultOtherDigest:
		b[len(b)-1] ^= 1
	case faultUnknownState:
		b[1] = 9
	case faultRejectedWithoutReason:
		b[1], b[2] = stateRejected, 0
	case faultNoRecordForAll:
		clear(b)
		b[0] = answerNoRecord
	case faultRefusalWithRecord:
		b[0] = answerGeneration
	case faultUnknownFlag:
		b[3] |= 0x80
	}
	return b
}

func (p *program) describe() []byte {
	b := make([]byte, 52)
	put := func(at int, v int) { binary.LittleEndian.PutUint32(b[at:], uint32(v)) }
	free := 0
	if p.now != nil {
		free = p.p.Records - len(p.now.records)
		copy(b[20:], p.now.id)
	}
	copy(b[4:], p.schema)
	if p.closing {
		put(36, 1)
	}
	put(40, p.p.Records)
	put(44, max(0, free-p.p.ReservedForCancel))
	put(48, free)
	switch p.number(p.p.Controls + ".fault") {
	case faultMoreFreeThanRecords:
		put(48, p.p.Records+1)
	case faultOtherVersion:
		put(0, 1)
	case faultUnknownFlag:
		put(36, 0x80)
	}
	return b
}
