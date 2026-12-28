// SPDX-License-Identifier: MIT
// ads-interop adapter for ads-client (jisotalo): the client of
// docs/CONTAINER_CONTRACT.md. The package has no server.
'use strict';

const fs = require('node:fs');
const net = require('node:net');
const { Client } = require('ads-client');
const build = require('../build-info.json');

const ADAPTER = 'ads-client';
const OPERATIONS = ['device-info', 'state', 'read', 'write', 'read-raw', 'write-raw', 'read-value', 'symbols', 'notify', 'sum-read', 'sum-write', 'sum-read-write', 'call',
  'write-control', 'read-write', 'write-value', 'read-by-name', 'symbol-info', 'types', 'symbol-version', 'subscribe', 'sum-handles'];
// Of the contract, and not of the library: it has nothing for them, or numbers only.
const UNSUPPORTED = ['identify', 'add-route', 'sum-read-ex', 'sum-read-ex2', 'sum-notify', 'file-read', 'file-write', 'file-delete', 'file-list', 'file-append', 'file-rename', 'system-state', 'tool', 'log-messages', 'switch-route'];
const COMMON = ['host', 'port', 'target-netid', 'target-port', 'local-netid', 'timeout-ms', 'local-router'];
const OWN = {
  read: ['symbol', 'length'],
  write: ['symbol', 'data'],
  notify: ['symbol', 'data'],
  'read-raw': ['index-group', 'index-offset', 'length'],
  'write-raw': ['index-group', 'index-offset', 'data'],
  'read-value': ['symbol'],
  'sum-read': ['items'],
  'sum-write': ['items'],
  'sum-read-write': ['items'],
  call: ['symbol', 'method', 'arguments'],
  'write-control': ['ads-state', 'device-state', 'data'],
  'read-write': ['index-group', 'index-offset', 'length', 'data'],
  'write-value': ['symbol', 'value'],
  'read-by-name': ['symbol', 'length'],
  'symbol-info': ['symbol'],
  subscribe: ['symbol', 'mode', 'cycle-ms', 'max-delay-ms', 'count', 'writes'],
  'sum-handles': ['symbols'],
};

class Usage extends Error {}
class Timeout extends Error {}

// 64-bit integers are BigInt in the library and numbers in the contract, with
// all their digits both ways.
const print = (doc) => process.stdout.write(`${JSON.stringify(doc, (_, v) => (typeof v === 'bigint' ? JSON.rawJSON(`${v}`) : v))}\n`);
const parseJSON = (text) => JSON.parse(text, (_, v, { source }) =>
  (typeof v === 'number' && !Number.isSafeInteger(v) && /^-?\d+$/.test(source) ? BigInt(source) : v));

function parseFlags(args, known) {
  const values = {};
  for (let i = 0; i < args.length; i += 2) {
    const name = args[i].replace(/^--/, '');
    if (!args[i].startsWith('--') || !known.includes(name)) throw new Usage(`unknown flag ${args[i]}`);
    if (i + 1 === args.length) throw new Usage(`${args[i]} needs a value`);
    values[name] = args[i + 1];
  }
  const hex = (name, s) => {
    if (!/^([0-9a-fA-F]{2})+$/.test(s)) throw new Usage(`${name}: ${s} is not hex`);
    return Buffer.from(s, 'hex');
  };
  const need = (name) => values[name] ?? (() => { throw new Usage(`--${name} is required`); })();
  const check = (name, s, min, max) => {
    if (!/^\d+$/.test(s) || Number(s) < min || Number(s) > max) throw new Usage(`${name} is not a number from ${min} to ${max}`);
    return Number(s);
  };
  return {
    need,
    number: (name, min = 0, max = 0xffffffff, fallback) =>
      (values[name] === undefined && fallback !== undefined ? fallback : check(`--${name}`, need(name), min, max)),
    json: (name) => {
      try { return parseJSON(need(name)); } catch (e) { throw e instanceof Usage ? e : new Usage(`--${name} is not JSON`); }
    },
    object: (name) => {
      let v;
      try { v = parseJSON(need(name)); } catch (e) { if (e instanceof Usage) throw e; }
      if (v === null || typeof v !== 'object' || Array.isArray(v)) throw new Usage(`--${name} is not a JSON object`);
      return v;
    },
    data: () => hex('--data', need('data')),
    optional: (name) => values[name],
    hexes: (name) => (values[name] === undefined ? [] : values[name].split(',').map((v) => hex(`--${name}`, v))),
    netId: (name) => {
      const parts = need(name).split('.');
      if (parts.length !== 6) throw new Usage(`--${name} is not an AMS NetID`);
      parts.forEach((p) => check(`--${name}`, p, 0, 255));
      return values[name];
    },
    // The items of a sum command; the form names its parts.
    items: (form) => need('items').split(',').map((item) => {
      const [parts, p] = [form.split(':'), item.split(':')];
      if (p.length !== parts.length) throw new Usage(`--items: ${item} is not ${form}`);
      const command = { indexGroup: check('--items', p[0], 0, 0xffffffff), indexOffset: check('--items', p[1], 0, 0xffffffff) };
      if (parts.includes('LENGTH')) command.size = check('--items', p[parts.indexOf('LENGTH')], 1, 1 << 20);
      if (parts.includes('DATA')) command.value = hex('--items', p[parts.indexOf('DATA')]);
      return command;
    }),
  };
}

// Whether TCP is what failed: the library says so only in its text. Asked after
// a failure and never before: an AMS router keeps one connection for each
// address, so another connection would break the one of the library.
const probe = (host, port, timeout) => new Promise((resolve, reject) => {
  const socket = net.connect({ host, port, family: 4 });
  const done = (error) => { socket.destroy(); if (error) reject(error); else resolve(); };
  socket.setTimeout(timeout, () => done(new Error('connect timed out')));
  socket.once('connect', () => done());
  socket.once('error', done);
});

/** The samples of a subscription, and a wait for the first so many of them. */
function collect(timeout) {
  const samples = [];
  let arrived = () => {};
  return {
    samples,
    add: (sample) => { samples.push(sample); arrived(); },
    wait: (count) => new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Timeout(`notification ${count} did not arrive`)), timeout);
      arrived = () => { if (samples.length >= count) { clearTimeout(timer); resolve(); } };
      arrived();
    }),
  };
}

// createVariableHandle, getSymbol and getDataType ask for 0xFFFFFFFF bytes,
// which the server of beckhoff-dotnet refuses (0x705). The adapter asks for the
// four bytes of a handle itself. When a device refuses to give one symbol or
// type, it uploads all of them before the functions that need them.
const HANDLE_BY_NAME = 0xf003;
const VALUE_BY_HANDLE = 0xf005;
const handleOf = async (c, symbol) =>
  (await c.readWriteRaw(HANDLE_BY_NAME, 0, 4, Buffer.from(`${symbol}\0`, 'latin1'))).readUInt32LE(0);

const INVALID_SIZE = 0x705;
async function prepare(c, symbol) {
  try {
    const { type } = await c.getSymbol(symbol);
    await c.getDataType(type);
  } catch (e) {
    if (e.adsError?.errorCode !== INVALID_SIZE) throw e;
    await c.cacheSymbols();
    await c.cacheDataTypes();
  }
}

const entry = (s) => ({ name: s.name, type: s.type, size: s.size, indexGroup: s.indexGroup, indexOffset: s.indexOffset });

/** Reads every flag of the operation before anything is sent. */
function parse(op, f, timeout) {
  switch (op) {
    case 'device-info': return async (c) => {
      const i = await c.readDeviceInfo();
      return { name: i.deviceName, version: { major: i.majorVersion, minor: i.minorVersion, build: i.versionBuild } };
    };
    case 'state': return async (c) => { const s = await c.readState(); return { adsState: s.adsState, deviceState: s.deviceState }; };
    case 'read': {
      const [symbol, length] = [f.need('symbol'), f.number('length', 1, 1 << 20)];
      return async (c) => {
        const handle = await handleOf(c, symbol);
        const data = await c.readRaw(VALUE_BY_HANDLE, handle, length);
        await c.deleteVariableHandle(handle);
        return { data: data.toString('hex') };
      };
    }
    case 'write': {
      const [symbol, data] = [f.need('symbol'), f.data()];
      return async (c) => {
        const handle = await handleOf(c, symbol);
        await c.writeRaw(VALUE_BY_HANDLE, handle, data);
        await c.deleteVariableHandle(handle);
        return {};
      };
    }
    case 'read-raw': {
      const [group, offset, length] = [f.number('index-group'), f.number('index-offset'), f.number('length', 1, 1 << 20)];
      return async (c) => ({ data: (await c.readRaw(group, offset, length)).toString('hex') });
    }
    case 'write-raw': {
      const [group, offset, data] = [f.number('index-group'), f.number('index-offset'), f.data()];
      return async (c) => { await c.writeRaw(group, offset, data); return {}; };
    }
    case 'read-value': {
      const symbol = f.need('symbol');
      return async (c) => {
        await prepare(c, symbol);
        return { value: (await c.readValue(symbol)).value };
      };
    }
    case 'call': {
      const [symbol, method, args] = [f.need('symbol'), f.need('method'), f.object('arguments')];
      return async (c) => {
        await c.cacheSymbols();
        await c.cacheDataTypes();
        // The library's own request for the handle asks for 0xFFFFFFFF bytes, see
        // above. The input, the call and the result are the library's.
        c.createVariableHandle = async (name) => ({ handle: await handleOf(c, name) });
        const r = await c.invokeRpcMethod(symbol, method, args);
        return { returnValue: r.returnValue ?? null, outputs: r.outputs };
      };
    }
    case 'symbols': return async (c) => ({ symbols: Object.values(await c.getSymbols()).map(entry) });
    case 'notify': {
      const [symbol, data] = [f.need('symbol'), f.data()];
      return async (c) => {
        const { samples, add, wait } = collect(timeout);
        const handle = await handleOf(c, symbol);
        const subscription = await c.subscribeRaw(VALUE_BY_HANDLE, handle, data.length, (d) => add(d.value.toString('hex')), 50, true, 0);
        await wait(1);
        await c.writeRaw(VALUE_BY_HANDLE, handle, data);
        await wait(2);
        await subscription.unsubscribe();
        await c.deleteVariableHandle(handle);
        return { samples };
      };
    }
    case 'write-control': {
      const [adsState, deviceState] = [f.number('ads-state', 0, 0xffff), f.number('device-state', 0, 0xffff)];
      const data = f.optional('data') === undefined ? undefined : f.data();
      return async (c) => { await c.writeControl(adsState, deviceState, data); return {}; };
    }
    case 'read-write': {
      const [group, offset, length, data] = [f.number('index-group'), f.number('index-offset'), f.number('length', 1, 1 << 20), f.data()];
      return async (c) => ({ data: (await c.readWriteRaw(group, offset, length, data)).toString('hex') });
    }
    case 'write-value': {
      const [symbol, value] = [f.need('symbol'), f.json('value')];
      return async (c) => {
        await prepare(c, symbol);
        await c.writeValue(symbol, value);
        return {};
      };
    }
    case 'read-by-name': {
      // The library takes no length: it asks for 0xFFFFFFFF bytes.
      const symbol = f.need('symbol');
      f.number('length', 1, 1 << 20);
      return async (c) => ({ data: (await c.readRawByPath(symbol)).toString('hex') });
    }
    case 'symbol-info': {
      const symbol = f.need('symbol');
      return async (c) => entry(await c.getSymbol(symbol));
    }
    case 'types': return async (c) => ({
      types: Object.values(await c.getDataTypes()).map((t) => ({
        name: t.name, size: t.size, members: t.subItems.map((m) => ({ name: m.name, type: m.type, size: m.size, offset: m.offset })),
      })),
    });
    case 'symbol-version': return async (c) => ({ version: await c.readPlcSymbolVersion() });
    case 'subscribe': {
      const [symbol, mode] = [f.need('symbol'), f.need('mode')];
      if (!['on-change', 'cyclic'].includes(mode)) throw new Usage('--mode is not on-change or cyclic');
      // The library takes milliseconds.
      const times = { cycleTime: f.number('cycle-ms', 0, 600000), maxDelay: f.number('max-delay-ms', 0, 600000) };
      const [count, writes] = [f.number('count', 1, 10000), f.hexes('writes')];
      return async (c) => {
        const { samples, add, wait } = collect(timeout);
        // By handle and not by name: a subscription by name gives decoded values only.
        const handle = await handleOf(c, symbol);
        await prepare(c, symbol);
        const { size } = await c.getSymbol(symbol);
        const subscription = await c.subscribe({
          target: { indexGroup: VALUE_BY_HANDLE, indexOffset: handle, size },
          callback: (d) => add({ data: d.value.toString('hex'), timestamp: d.timestamp.toISOString() }),
          sendOnChange: mode === 'on-change', ...times,
        });
        await wait(1);
        for (const data of writes) {
          const before = samples.length;
          await c.writeRaw(VALUE_BY_HANDLE, handle, data);
          await wait(before + 1);
        }
        await wait(count);
        await subscription.unsubscribe();
        await c.deleteVariableHandle(handle);
        return { samples: samples.slice(0, count) };
      };
    }
    case 'sum-handles': {
      const symbols = f.need('symbols').split(',');
      if (symbols.includes('')) throw new Usage('--symbols has an empty name');
      return async (c) => {
        const items = await c.createVariableHandleMulti(symbols);
        const handles = items.filter((i) => i.success).map((i) => i.handle);
        const released = handles.length ? await c.deleteVariableHandleMulti(handles) : [];
        return { items: items.map((i) => ({ adsError: i.errorCode })), released: released.map((i) => ({ adsError: i.errorCode })) };
      };
    }
    case 'sum-write': {
      const items = f.items('GROUP:OFFSET:DATA');
      return async (c) => ({ items: (await c.writeRawMulti(items)).map((r) => ({ adsError: r.errorCode })) });
    }
    case 'sum-read-write': {
      const items = f.items('GROUP:OFFSET:LENGTH:DATA');
      return async (c) => ({
        items: (await c.readWriteRawMulti(items)).map((r) => ({ adsError: r.errorCode, data: r.success ? r.data.toString('hex') : '' })),
      });
    }
    default: {
      const items = f.items('GROUP:OFFSET:LENGTH');
      return async (c) => ({
        items: (await c.readRawMulti(items)).map((r) => ({
          adsError: r.errorCode, data: r.success ? r.value.toString('hex') : '',
        })),
      });
    }
  }
}

function localRouter(f) {
  for (const name of ['host', 'port', 'local-netid']) if (f.optional(name) !== undefined) throw new Usage(`--local-router does not go with --${name}`);
  const at = f.need('local-router');
  const [, host, port] = /^([0-9.]+):([0-9]+)$/.exec(at) ?? [];
  if (!host || port < 1 || port > 65535) throw new Usage(`--local-router ${at} is not IP:PORT, which is all the library has`);
  return { routerAddress: host, routerTcpPort: Number(port) };
}

async function client(args) {
  const op = args[0] ?? '';
  const fail = (status, code, adsError, message) => {
    print({ schemaVersion: '1.0', adapter: ADAPTER, operation: op, ok: false, result: null, error: { code, adsError, message } });
    return status;
  };
  if (UNSUPPORTED.includes(op)) return fail(3, 'unsupported', null, 'the library has no function for it');
  if (!OPERATIONS.includes(op)) throw new Usage(`unknown operation ${op}`);
  const f = parseFlags(args.slice(1), [...COMMON, ...(OWN[op] ?? [])]);
  const timeout = f.number('timeout-ms', 1, 600000, 5000);
  const settings = {
    targetAmsNetId: f.netId('target-netid'),
    targetAdsPort: f.number('target-port', 1, 65535),
    // Without an address of its own the library asks the router for one.
    ...(f.optional('local-router') !== undefined ? localRouter(f) : {
      routerAddress: f.need('host'),
      routerTcpPort: f.number('port', 1, 65535, 48898),
      localAmsNetId: f.netId('local-netid'),
      localAdsPort: 40000,
    }),
    timeoutDelay: timeout,
    autoReconnect: false,
    hideConsoleWarnings: true,
    objectifyEnumerations: false,
    convertDatesToJavascript: false,
    // Without it the library insists on the system state of a TwinCAT runtime.
    rawClient: true,
  };
  const run = parse(op, f, timeout);
  const c = new Client(settings);
  try {
    try {
      await c.connect();
    } catch (e) {
      try { await probe(settings.routerAddress, settings.routerTcpPort, timeout); } catch (reason) {
        return fail(6, 'connect-failed', null, reason.message);
      }
      throw e;
    }
    const result = await run(c);
    print({ schemaVersion: '1.0', adapter: ADAPTER, operation: op, ok: true, result, error: null });
    return 0;
  } catch (e) {
    const text = [e.message, ...(e.trace ?? [])].join(' | ');
    if (e.adsError?.errorCode) return fail(1, 'ads-error', e.adsError.errorCode, text);
    if (e instanceof Timeout || /timeout|no response/i.test(text)) return fail(4, 'timeout', null, text);
    return fail(5, 'protocol-error', null, text);
  } finally {
    await c.disconnect(true).catch(() => {});
  }
}

async function main(args) {
  switch (args[0] ?? 'print-capabilities') {
    case 'client': return client(args.slice(1));
    case 'server': process.stderr.write('unsupported: ads-client has no server\n'); return 3;
    case 'print-capabilities':
      print({
        schemaVersion: '1.0', adapter: ADAPTER, adapterVersion: build.adapterVersion, protocol: 'ads',
        upstream: { name: 'ads-client', version: build.upstreamVersion, revision: build.upstreamRevision, license: 'MIT', independentEngine: true },
        roles: { server: false, client: true }, clientOperations: OPERATIONS, localRouter: { client: ['tcp'] },
      });
      return 0;
    case 'print-fixture':
      try {
        process.stdout.write(fs.readFileSync(`/fixtures/${args[1] ?? 'baseline'}/fixture.json`));
        return 0;
      } catch { process.stderr.write('no such fixture\n'); return 1; }
    case 'version': process.stdout.write(`${ADAPTER} ${build.adapterVersion} (ads-client ${build.upstreamVersion})\n`); return 0;
    default: throw new Usage(`unknown command ${args[0]}`);
  }
}

main(process.argv.slice(2)).then((status) => { process.exitCode = status; }, (e) => {
  process.stderr.write(`${e instanceof Usage ? 'usage: ' : ''}${e.message}\n`);
  process.exitCode = e instanceof Usage ? 2 : 1;
}).finally(() => setImmediate(() => process.exit()));
