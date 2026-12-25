// SPDX-License-Identifier: MIT
// ads-interop adapter for ads-client (jisotalo): the client of
// docs/CONTAINER_CONTRACT.md. The package has no server.
'use strict';

const fs = require('node:fs');
const net = require('node:net');
const { Client } = require('ads-client');
const build = require('../build-info.json');

const ADAPTER = 'ads-client';
const OPERATIONS = ['device-info', 'state', 'read', 'write', 'read-raw', 'write-raw', 'read-value', 'symbols', 'notify', 'sum-read', 'sum-write', 'sum-read-write', 'call'];
const COMMON = ['host', 'port', 'target-netid', 'target-port', 'local-netid', 'timeout-ms'];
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
};

class Usage extends Error {}
class Timeout extends Error {}

// 64-bit integers are BigInt in the library and numbers in the contract. Only
// a value that a double holds exactly may pass.
const print = (doc) => process.stdout.write(JSON.stringify(doc, (_, v) => {
  if (typeof v !== 'bigint') return v;
  if (!Number.isSafeInteger(Number(v))) throw new Error(`${v} is no JSON number`);
  return Number(v);
}) + '\n');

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
    object: (name) => {
      let v;
      try { v = JSON.parse(need(name)); } catch (e) { if (e instanceof Usage) throw e; }
      if (v === null || typeof v !== 'object' || Array.isArray(v)) throw new Usage(`--${name} is not a JSON object`);
      return v;
    },
    data: () => hex('--data', need('data')),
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

// createVariableHandle, getSymbol and getDataType ask for 0xFFFFFFFF bytes,
// which the server of beckhoff-dotnet refuses (0x705). The adapter asks for the
// four bytes of a handle itself, and uploads symbols and types as a whole
// before the functions that need them.
const HANDLE_BY_NAME = 0xf003;
const VALUE_BY_HANDLE = 0xf005;
const handleOf = async (c, symbol) =>
  (await c.readWriteRaw(HANDLE_BY_NAME, 0, 4, Buffer.from(`${symbol}\0`, 'latin1'))).readUInt32LE(0);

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
        await c.cacheSymbols();
        await c.cacheDataTypes();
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
    case 'symbols': return async (c) => ({
      symbols: Object.values(await c.getSymbols()).map((s) => ({
        name: s.name, type: s.type, size: s.size, indexGroup: s.indexGroup, indexOffset: s.indexOffset,
      })),
    });
    case 'notify': {
      const [symbol, data] = [f.need('symbol'), f.data()];
      return async (c) => {
        const samples = [];
        let arrived = () => {};
        const wait = (count) => new Promise((resolve, reject) => {
          const timer = setTimeout(() => reject(new Timeout(`notification ${count} did not arrive`)), timeout);
          arrived = () => { if (samples.length >= count) { clearTimeout(timer); resolve(); } };
          arrived();
        });
        const handle = await handleOf(c, symbol);
        const subscription = await c.subscribeRaw(VALUE_BY_HANDLE, handle, data.length, (d) => { samples.push(d.value.toString('hex')); arrived(); }, 50, true, 0);
        await wait(1);
        await c.writeRaw(VALUE_BY_HANDLE, handle, data);
        await wait(2);
        await subscription.unsubscribe();
        await c.deleteVariableHandle(handle);
        return { samples };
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

async function client(args) {
  const op = args[0] ?? '';
  const fail = (status, code, adsError, message) => {
    print({ schemaVersion: '1.0', adapter: ADAPTER, operation: op, ok: false, result: null, error: { code, adsError, message } });
    return status;
  };
  if (op === 'identify' || op === 'add-route') return fail(3, 'unsupported', null, 'the library has no function for it');
  if (!OPERATIONS.includes(op)) throw new Usage(`unknown operation ${op}`);
  const f = parseFlags(args.slice(1), [...COMMON, ...(OWN[op] ?? [])]);
  const timeout = f.number('timeout-ms', 1, 600000, 5000);
  const settings = {
    targetAmsNetId: f.netId('target-netid'),
    targetAdsPort: f.number('target-port', 1, 65535),
    routerAddress: f.need('host'),
    routerTcpPort: f.number('port', 1, 65535, 48898),
    localAmsNetId: f.netId('local-netid'),
    localAdsPort: 40000,
    timeoutDelay: timeout,
    autoReconnect: false,
    hideConsoleWarnings: true,
    objectifyEnumerations: false,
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
        roles: { server: false, client: true }, clientOperations: OPERATIONS,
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
