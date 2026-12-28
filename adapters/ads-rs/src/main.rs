// SPDX-License-Identifier: MIT
//! ads-interop adapter for the `ads` crate (ads-rs): the client of
//! docs/CONTAINER_CONTRACT.md. The server is a program of its own, server.rs.

use std::collections::HashMap;
use std::io::{Read, Write};
use std::net::ToSocketAddrs;
use std::os::unix::process::CommandExt;
use std::process::exit;
use std::time::Duration;

use ads::client::{AddNotifRequest, DelNotifRequest, ReadRequest, WriteReadRequest, WriteRequest};
use ads::notif::{Attributes, TransmissionMode};
use ads::{file, index, symbol};
use ads::{AdsState, AmsAddr, AmsNetId, Client, Device, Error, Handle, Source, Timeouts};
use serde_json::{json, Value};

const OPERATIONS: [&str; 28] = [
    "device-info", "state", "read", "write", "read-raw", "write-raw", "symbols", "notify", "sum-read", "sum-write",
    "sum-read-write", "identify", "add-route", "write-control", "read-write", "read-by-name", "symbol-info", "types",
    "symbol-version", "subscribe", "sum-read-ex", "sum-handles", "sum-notify", "file-read", "file-write", "file-delete",
    "file-list", "file-append",
];
/// The rest of the contract, and why the crate cannot do it.
const UNSUPPORTED: [(&str, &str); 9] = [
    ("read-value", "the crate decodes no value by its declared type"),
    ("write-value", "the crate encodes no value by its declared type"),
    ("call", "the crate has no function for method calls"),
    ("sum-read-ex2", "the crate has no function for 0xF084"),
    ("file-rename", "the crate has no function to rename a file"),
    ("system-state", "the crate has no function for index group 240"),
    ("tool", "the crate has no program of this kind"),
    ("log-messages", "the crate has no function for the logger"),
    ("switch-route", "the crate has no function for routes over MQTT"),
];
/// What the crate's test device has an answer for. Its name and version are its
/// own, and it knows one symbol, SYMBOL, and one file, /etc/passwd: 888 zeros,
/// whatever was written.
const SERVER_OPERATIONS: [&str; 15] = [
    "state", "read-raw", "write-raw", "sum-read", "sum-write", "sum-read-write", "identify", "add-route", "write-control",
    "sum-read-ex", "sum-handles", "sum-notify", "file-read", "file-write", "file-delete",
];

fn usage(message: &str) -> ! {
    eprintln!("usage: {message}");
    exit(2)
}

struct Flags(HashMap<String, String>);

impl Flags {
    fn parse(args: &[String], known: &[&str]) -> Flags {
        let mut values = HashMap::new();
        for pair in args.chunks(2) {
            let name = pair[0].strip_prefix("--").filter(|n| known.contains(n));
            let name = name.unwrap_or_else(|| usage(&format!("unknown flag {}", pair[0])));
            let value = pair.get(1).unwrap_or_else(|| usage(&format!("--{name} needs a value")));
            values.insert(name.to_string(), value.clone());
        }
        Flags(values)
    }

    fn need(&self, name: &str) -> &str {
        self.0.get(name).unwrap_or_else(|| usage(&format!("--{name} is required")))
    }

    fn number(&self, name: &str, fallback: Option<u32>, min: u32, max: u32) -> u32 {
        match (self.0.get(name), fallback) {
            (None, Some(n)) => n,
            _ => parse_number(self.need(name))
                .filter(|n| (min..=max).contains(n))
                .unwrap_or_else(|| usage(&format!("--{name} is not a number from {min} to {max}"))),
        }
    }

    fn u32(&self, name: &str) -> u32 {
        self.number(name, None, 0, u32::MAX)
    }

    fn millis(&self, name: &str) -> Duration {
        Duration::from_millis(self.number(name, None, 0, 400_000) as u64)
    }

    fn length(&self) -> usize {
        self.number("length", None, 1, 1 << 20) as usize
    }

    fn data(&self) -> Vec<u8> {
        parse_hex(self.need("data")).unwrap_or_else(|| usage("--data is not hex"))
    }

    /// The items of a sum command, each of `parts` parts separated by colons.
    fn items(&self, parts: usize, form: &str) -> Vec<Vec<&str>> {
        let items = self.need("items").split(',').map(|item| {
            let item: Vec<&str> = item.split(':').collect();
            if item.len() != parts {
                usage(&format!("--items: {} is not {form}", item.join(":")));
            }
            item
        });
        items.collect()
    }

    fn net_id(&self, name: &str) -> AmsNetId {
        // The crate completes a short NetID with ".1.1"; the contract wants all six.
        let s = self.need(name);
        let parsed = if s.split('.').count() == 6 { s.parse().ok() } else { None };
        parsed.unwrap_or_else(|| usage(&format!("--{name} is not an AMS NetID")))
    }
}

fn parse_number(s: &str) -> Option<u32> {
    s.bytes().all(|b| b.is_ascii_digit()).then(|| s.parse().ok()).flatten()
}

fn parse_hex(s: &str) -> Option<Vec<u8>> {
    if s.is_empty() || s.len() % 2 != 0 || !s.bytes().all(|b| b.is_ascii_hexdigit()) {
        return None;
    }
    (0..s.len()).step_by(2).map(|i| u8::from_str_radix(&s[i..i + 2], 16).ok()).collect()
}

/// The parts of an item of a sum command.
fn number(s: &str) -> u32 {
    parse_number(s).unwrap_or_else(|| usage(&format!("--items: {s} is not a number")))
}

fn size(s: &str) -> usize {
    Some(number(s)).filter(|n| (1..=1 << 20).contains(n)).unwrap_or_else(|| usage(&format!("--items: {s} is not a length"))) as usize
}

fn bytes(s: &str) -> Vec<u8> {
    parse_hex(s).unwrap_or_else(|| usage(&format!("--items: {s} is not hex")))
}

/// The outcome of one item: its ADS error, or its data.
fn item(data: Result<&[u8], Error>) -> Result<Value, Failure> {
    match data {
        Ok(data) => Ok(json!({"adsError": 0, "data": hex(data)})),
        Err(Error::Ads(_, _, code)) => Ok(json!({"adsError": code, "data": ""})),
        Err(e) => Err(e.into()),
    }
}

fn hex(data: &[u8]) -> String {
    data.iter().map(|b| format!("{b:02x}")).collect()
}

/// The outcome of an item without data.
fn outcome(result: Result<(), Error>) -> Result<Value, Failure> {
    match result {
        Ok(()) => Ok(json!({"adsError": 0})),
        Err(Error::Ads(_, _, code)) => Ok(json!({"adsError": code})),
        Err(e) => Err(e.into()),
    }
}

/// A time stamp of a notification in ISO 8601. The crate gives the number of the
/// device, which counts 100 ns since 1601; its documentation says nanoseconds.
fn iso(stamp: u64) -> String {
    let (seconds, fraction) = (stamp / 10_000_000, stamp % 10_000_000);
    let (mut days, second) = (seconds / 86400, seconds % 86400);
    let leap = |y: u64| y % 4 == 0 && (y % 100 != 0 || y % 400 == 0);
    let mut year = 1601;
    while days >= 365 + leap(year) as u64 {
        days -= 365 + leap(year) as u64;
        year += 1;
    }
    let mut month = 0;
    let lengths = [31, 28 + leap(year) as u64, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
    while days >= lengths[month] {
        days -= lengths[month];
        month += 1;
    }
    let (hour, minute, second) = (second / 3600, second / 60 % 60, second % 60);
    format!("{year:04}-{:02}-{:02}T{hour:02}:{minute:02}:{second:02}.{fraction:07}Z", month + 1, days + 1)
}

/// Waits until there are `count` samples of a notification: time stamp and data.
fn wait(client: &Client, handle: u32, samples: &mut Vec<(u64, String)>, count: usize, timeout: Duration) -> Result<(), Failure> {
    let channel = client.get_notification_channel();
    while samples.len() < count {
        let n = channel
            .recv_timeout(timeout)
            .map_err(|_| Failure::Timeout(format!("notification {} did not arrive", samples.len() + 1)))?;
        samples.extend(n.samples().filter(|s| s.handle == handle).map(|s| (s.timestamp, hex(s.data))));
    }
    Ok(())
}

enum Failure {
    Connect(std::io::Error),
    Timeout(String),
    Ads(Error),
}

impl From<Error> for Failure {
    fn from(e: Error) -> Failure {
        Failure::Ads(e)
    }
}

/// The entry of one symbol, which has the form of those in the symbol list.
fn symbol_info(d: Device, name: &str) -> Result<symbol::Symbol, Error> {
    let mut entry = vec![0; 1 << 16];
    let n = d.write_read(index::GET_SYMINFO_BYNAME_EX, 0, name.as_bytes(), &mut entry)?;
    entry.truncate(n);
    symbol::decode_symbol_info(entry, Vec::new())?.0.pop().ok_or(Error::Reply("symbol info", "no entry", 0))
}

fn symbol_entry(s: &symbol::Symbol) -> Value {
    json!({"name": s.name, "type": s.typ, "size": s.size, "indexGroup": s.ix_group, "indexOffset": s.ix_offset})
}

/// The crate reports errors of an open file as those of any other I/O.
fn file_error(e: std::io::Error) -> Failure {
    Error::Io("file", e).into()
}

type Operation = Box<dyn Fn(&Client, Device) -> Result<Value, Failure>>;

/// What the flags ask for and the crate has no parameter for.
fn lacking(op: &str, f: &Flags) -> Option<&'static str> {
    if op != "write-control" {
        return None;
    }
    if f.0.contains_key("data") {
        f.data();
        return Some("the crate sends no data with a WriteControl");
    }
    let state = f.number("ads-state", None, 0, 65535) as u16;
    AdsState::try_from(state).err().map(|_| "the crate has no such ADS state")
}

/// Reads every flag of the operation before anything is sent.
fn parse(op: &str, f: &Flags, timeout: Duration) -> Operation {
    match op {
        "device-info" => Box::new(|_, d| {
            let i = d.get_info()?;
            Ok(json!({"name": i.name, "version": {"major": i.major, "minor": i.minor, "build": i.version}}))
        }),
        "state" => Box::new(|_, d| {
            let (ads, device) = d.get_state()?;
            Ok(json!({"adsState": ads as u16, "deviceState": device}))
        }),
        "read" => {
            let (symbol, length) = (f.need("symbol").to_string(), f.length());
            Box::new(move |_, d| {
                let handle = Handle::new(d, &symbol)?;
                let mut data = vec![0; length];
                let n = d.read(index::RW_SYMVAL_BYHANDLE, handle.raw(), &mut data)?;
                Ok(json!({"data": hex(&data[..n])}))
            })
        }
        "write" => {
            let (symbol, data) = (f.need("symbol").to_string(), f.data());
            Box::new(move |_, d| {
                Handle::new(d, &symbol)?.write(&data)?;
                Ok(json!({}))
            })
        }
        "read-raw" => {
            let (group, offset, length) = (f.u32("index-group"), f.u32("index-offset"), f.length());
            Box::new(move |_, d| {
                let mut data = vec![0; length];
                let n = d.read(group, offset, &mut data)?;
                Ok(json!({"data": hex(&data[..n])}))
            })
        }
        "write-raw" => {
            let (group, offset, data) = (f.u32("index-group"), f.u32("index-offset"), f.data());
            Box::new(move |_, d| {
                d.write(group, offset, &data)?;
                Ok(json!({}))
            })
        }
        "write-control" => {
            let state = AdsState::try_from(f.number("ads-state", None, 0, 65535) as u16).expect("checked by lacking");
            let device = f.number("device-state", None, 0, 65535) as u16;
            Box::new(move |_, d| {
                d.write_control(state, device)?;
                Ok(json!({}))
            })
        }
        "read-write" => {
            let (group, offset, length, data) = (f.u32("index-group"), f.u32("index-offset"), f.length(), f.data());
            Box::new(move |_, d| {
                let mut answer = vec![0; length];
                let n = d.write_read(group, offset, &data, &mut answer)?;
                Ok(json!({"data": hex(&answer[..n])}))
            })
        }
        "read-by-name" => {
            let (symbol, length) = (f.need("symbol").to_string(), f.length());
            Box::new(move |_, d| {
                let mut data = vec![0; length];
                let n = d.write_read(index::GET_SYMVAL_BYNAME, 0, symbol.as_bytes(), &mut data)?;
                Ok(json!({"data": hex(&data[..n])}))
            })
        }
        "symbol-info" => {
            let name = f.need("symbol").to_string();
            Box::new(move |_, d| Ok(symbol_entry(&symbol_info(d, &name)?)))
        }
        "symbol-version" => Box::new(|_, d| Ok(json!({"version": d.read_value::<u8>(index::GET_SYMVERSION, 0)?}))),
        "types" => Box::new(|_, d| {
            let (_, types) = symbol::get_symbol_info(d)?;
            let list: Vec<Value> = types
                .values()
                .map(|t| {
                    let member = |m: &symbol::Field| json!({"name": m.name, "type": m.typ, "size": m.size, "offset": m.offset});
                    json!({"name": t.name, "size": t.size, "members": t.fields.iter().map(member).collect::<Vec<_>>()})
                })
                .collect();
            Ok(json!({"types": list}))
        }),
        "symbols" => Box::new(|_, d| {
            let (symbols, _) = symbol::get_symbol_info(d)?;
            let list: Vec<Value> = symbols.iter().map(symbol_entry).collect();
            Ok(json!({"symbols": list}))
        }),
        "notify" => {
            let (symbol, data) = (f.need("symbol").to_string(), f.data());
            Box::new(move |client, d| {
                let handle = Handle::new(d, &symbol)?;
                let attributes =
                    Attributes::new(data.len(), TransmissionMode::ServerOnChange, Duration::ZERO, Duration::from_millis(50));
                let notification = d.add_notification(index::RW_SYMVAL_BYHANDLE, handle.raw(), &attributes)?;
                let mut samples = Vec::new();
                wait(client, notification, &mut samples, 1, timeout)?;
                handle.write(&data)?;
                wait(client, notification, &mut samples, 2, timeout)?;
                d.delete_notification(notification)?;
                Ok(json!({"samples": samples.iter().map(|s| &s.1).collect::<Vec<_>>()}))
            })
        }
        "subscribe" => {
            let name = f.need("symbol").to_string();
            let mode = match f.need("mode") {
                "cyclic" => TransmissionMode::ServerCycle,
                "on-change" => TransmissionMode::ServerOnChange,
                other => usage(&format!("--mode: {other} is not cyclic or on-change")),
            };
            let (cycle, delay) = (f.millis("cycle-ms"), f.millis("max-delay-ms"));
            let count = f.number("count", None, 1, 1000) as usize;
            let writes: Vec<Vec<u8>> = f.0.get("writes").map_or(Vec::new(), |w| {
                w.split(',').map(|w| parse_hex(w).unwrap_or_else(|| usage("--writes is not hex"))).collect()
            });
            if writes.len() >= count {
                usage("--count must be more than the values of --writes");
            }
            Box::new(move |client, d| {
                let handle = Handle::new(d, &name)?;
                let attributes = Attributes::new(symbol_info(d, &name)?.size, mode, delay, cycle);
                let notification = d.add_notification(index::RW_SYMVAL_BYHANDLE, handle.raw(), &attributes)?;
                let mut samples = Vec::new();
                wait(client, notification, &mut samples, 1, timeout)?;
                for data in &writes {
                    let next = samples.len() + 1;
                    handle.write(data)?;
                    wait(client, notification, &mut samples, next, timeout)?;
                }
                wait(client, notification, &mut samples, count, timeout)?;
                d.delete_notification(notification)?;
                let list: Vec<Value> =
                    samples[..count].iter().map(|(t, data)| json!({"data": data, "timestamp": iso(*t)})).collect();
                Ok(json!({"samples": list}))
            })
        }
        "sum-read" | "sum-read-ex" => {
            let items = f.items(3, "GROUP:OFFSET:LENGTH");
            let items: Vec<_> = items.iter().map(|i| (number(i[0]), number(i[1]), size(i[2]))).collect();
            Box::new(move |_, d| {
                let mut buffers: Vec<Vec<u8>> = items.iter().map(|i| vec![0; i.2]).collect();
                let mut requests: Vec<_> =
                    items.iter().zip(&mut buffers).map(|(i, b)| ReadRequest::new(i.0, i.1, b)).collect();
                d.read_multi(&mut requests)?;
                let list = requests.iter().map(|r| item(r.data())).collect::<Result<Vec<_>, _>>()?;
                Ok(json!({"items": list}))
            })
        }
        "sum-write" => {
            let items = f.items(3, "GROUP:OFFSET:DATA");
            let items: Vec<_> = items.iter().map(|i| (number(i[0]), number(i[1]), bytes(i[2]))).collect();
            Box::new(move |_, d| {
                let mut requests: Vec<_> = items.iter().map(|i| WriteRequest::new(i.0, i.1, &i.2)).collect();
                d.write_multi(&mut requests)?;
                let list = requests.iter().map(|r| outcome(r.ensure())).collect::<Result<Vec<_>, _>>()?;
                Ok(json!({"items": list}))
            })
        }
        "sum-handles" => {
            let names: Vec<String> = f.need("symbols").split(',').map(String::from).collect();
            Box::new(move |_, d| {
                let mut buffers = vec![[0; 4]; names.len()];
                let mut requests: Vec<_> = names
                    .iter()
                    .zip(&mut buffers)
                    .map(|(n, b)| WriteReadRequest::new(index::GET_SYMHANDLE_BYNAME, 0, n.as_bytes(), b))
                    .collect();
                d.write_read_multi(&mut requests)?;
                let items = requests.iter().map(|r| outcome(r.data().map(drop))).collect::<Result<Vec<_>, _>>()?;
                let handles: Vec<Vec<u8>> = requests.iter().filter_map(|r| r.data().ok()).map(<[u8]>::to_vec).collect();
                let mut requests: Vec<_> = handles.iter().map(|h| WriteRequest::new(index::RELEASE_SYMHANDLE, 0, h)).collect();
                if !requests.is_empty() {
                    d.write_multi(&mut requests)?;
                }
                let released = requests.iter().map(|r| outcome(r.ensure())).collect::<Result<Vec<_>, _>>()?;
                Ok(json!({"items": items, "released": released}))
            })
        }
        "sum-notify" => {
            let items = f.items(3, "GROUP:OFFSET:LENGTH");
            let items: Vec<_> = items.iter().map(|i| (number(i[0]), number(i[1]), size(i[2]))).collect();
            Box::new(move |_, d| {
                let attributes =
                    |n| Attributes::new(n, TransmissionMode::ServerOnChange, Duration::ZERO, Duration::from_millis(50));
                let mut requests: Vec<_> = items.iter().map(|i| AddNotifRequest::new(i.0, i.1, &attributes(i.2))).collect();
                d.add_notification_multi(&mut requests)?;
                let items = requests.iter().map(|r| outcome(r.handle().map(drop))).collect::<Result<Vec<_>, _>>()?;
                let mut requests: Vec<_> = requests.iter().filter_map(|r| r.handle().ok()).map(DelNotifRequest::new).collect();
                if !requests.is_empty() {
                    d.delete_notification_multi(&mut requests)?;
                }
                let removed = requests.iter().map(|r| outcome(r.ensure())).collect::<Result<Vec<_>, _>>()?;
                Ok(json!({"items": items, "removed": removed}))
            })
        }
        // The flags of the file operations are those of the crate's adstool.
        "file-read" => {
            let path = f.need("path").to_string();
            Box::new(move |_, d| {
                let mut data = Vec::new();
                let mut open = file::File::open(d, &path, file::READ | file::BINARY | file::ENSURE_DIR)?;
                open.read_to_end(&mut data).map_err(file_error)?;
                Ok(json!({"data": hex(&data)}))
            })
        }
        "file-write" | "file-append" => {
            let mode = if op == "file-write" { file::WRITE } else { file::APPEND };
            let (path, data) = (f.need("path").to_string(), f.data());
            Box::new(move |_, d| {
                let mut open = file::File::open(d, &path, mode | file::BINARY | file::PLUS | file::ENSURE_DIR)?;
                open.write_all(&data).map_err(file_error)?;
                Ok(json!({}))
            })
        }
        "file-delete" => {
            let path = f.need("path").to_string();
            Box::new(move |_, d| {
                file::File::delete(d, &path, file::ENABLE_DIR)?;
                Ok(json!({}))
            })
        }
        "file-list" => {
            let path = f.need("path").to_string();
            Box::new(move |_, d| {
                // The names are bytes, likely in Windows-1252 as the crate says.
                let text = |name: &[u8]| name.iter().map(|b| *b as char).collect::<String>();
                let files = file::listdir(d, &path)?;
                let list: Vec<Value> = files.iter().map(|(name, _, size)| json!({"name": text(name), "size": size})).collect();
                Ok(json!({"files": list}))
            })
        }
        _ => {
            let items = f.items(4, "GROUP:OFFSET:LENGTH:DATA");
            let items: Vec<_> = items.iter().map(|i| (number(i[0]), number(i[1]), size(i[2]), bytes(i[3]))).collect();
            Box::new(move |_, d| {
                let mut buffers: Vec<Vec<u8>> = items.iter().map(|i| vec![0; i.2]).collect();
                let mut requests: Vec<_> = items
                    .iter()
                    .zip(&mut buffers)
                    .map(|(i, b)| WriteReadRequest::new(i.0, i.1, &i.3, b))
                    .collect();
                d.write_read_multi(&mut requests)?;
                let list = requests.iter().map(|r| item(r.data())).collect::<Result<Vec<_>, _>>()?;
                Ok(json!({"items": list}))
            })
        }
    }
}

/// The operations on UDP, where the port and the limit of 3 s are the crate's.
fn datagram(op: &str, f: &Flags, host: &str, local: AmsNetId) -> Result<Value, Failure> {
    let to = (host, ads::UDP_PORT);
    if op == "identify" {
        let i = ads::udp::get_info(to)?;
        let (major, minor, build) = i.twincat_version;
        return Ok(json!({"netId": i.netid.to_string(), "name": i.hostname, "version": {"major": major, "minor": minor, "build": build}}));
    }
    let (address, name) = (f.need("route-address"), f.need("route-name"));
    ads::udp::add_route(to, local, address, Some(name), Some(f.need("username")), Some(f.need("password")), false)?;
    Ok(json!({}))
}

fn client(args: &[String]) -> i32 {
    let op = args.first().map(String::as_str).unwrap_or("");
    let fail = |status: i32, code: &str, ads_error: Option<u32>, message: String| {
        println!("{}", json!({"schemaVersion": "1.0", "adapter": "ads-rs", "operation": op, "ok": false, "result": null,
            "error": {"code": code, "adsError": ads_error, "message": message}}));
        status
    };
    if let Some((_, reason)) = UNSUPPORTED.iter().find(|u| u.0 == op) {
        return fail(3, "unsupported", None, reason.to_string());
    }
    if !OPERATIONS.contains(&op) {
        usage(&format!("unknown operation {op}"));
    }
    let mut known = vec!["host", "port", "target-netid", "target-port", "local-netid", "timeout-ms", "local-router"];
    known.extend_from_slice(match op {
        "read" => &["symbol", "length"],
        "write" | "notify" => &["symbol", "data"],
        "read-raw" => &["index-group", "index-offset", "length"],
        "write-raw" => &["index-group", "index-offset", "data"],
        "sum-read" | "sum-write" | "sum-read-write" | "sum-read-ex" | "sum-notify" => &["items"],
        "write-control" => &["ads-state", "device-state", "data"],
        "read-write" => &["index-group", "index-offset", "length", "data"],
        "read-by-name" => &["symbol", "length"],
        "symbol-info" => &["symbol"],
        "subscribe" => &["symbol", "mode", "cycle-ms", "max-delay-ms", "count", "writes"],
        "sum-handles" => &["symbols"],
        "file-read" | "file-delete" | "file-list" => &["path"],
        "file-write" | "file-append" => &["path", "data"],
        "add-route" => &["route-name", "route-address", "username", "password"],
        _ => &[],
    });
    let f = Flags::parse(&args[1..], &known);
    // The crate asks a router for a port when it is told to; over TCP only.
    let router = f.0.get("local-router").map(|s| s.parse::<std::net::SocketAddrV4>().unwrap_or_else(|_| usage(&format!("--local-router {s} is not IP:PORT, which is all the crate has"))));
    if router.is_some() && (["host", "port", "local-netid"].iter().any(|n| f.0.contains_key(*n)) || matches!(op, "identify" | "add-route")) {
        usage("--local-router goes with neither --host, --port and --local-netid nor UDP");
    }
    let host = router.map_or_else(|| f.need("host").to_string(), |r| r.ip().to_string());
    let port = router.map_or_else(|| f.number("port", Some(48898), 1, 65535) as u16, |r| r.port());
    let target = AmsAddr::new(f.net_id("target-netid"), f.number("target-port", None, 1, 65535) as u16);
    // Without a router any free source port will do.
    let source = if router.is_some() { None } else { Some(AmsAddr::new(f.net_id("local-netid"), 40000)) };
    let timeout = Duration::from_millis(f.number("timeout-ms", Some(5000), 1, 600_000) as u64);
    if let Some(reason) = lacking(op, &f) {
        return fail(3, "unsupported", None, reason.into());
    }
    let udp = matches!(op, "identify" | "add-route");
    let run = if udp { None } else { Some(parse(op, &f, timeout)) };

    let result = (|| {
        let Some(run) = &run else { return datagram(op, &f, &host, source.expect("no router").netid()) };
        let addr = (host.as_str(), port)
            .to_socket_addrs()
            .map_err(Failure::Connect)?
            .find(|a| a.is_ipv4())
            .ok_or_else(|| Failure::Connect(std::io::ErrorKind::NotFound.into()))?;
        // The only I/O of Client::new with a given source is the connect.
        let client = Client::new(addr, Timeouts::new(timeout), source.map_or(Source::Request, Source::Addr)).map_err(|e| match e {
            Error::Io(_, io) => Failure::Connect(io),
            e => Failure::Ads(e),
        })?;
        let value = run(&client, client.device(target))?;
        Ok(value)
    })();
    match result {
        Ok(value) => {
            println!("{}", json!({"schemaVersion": "1.0", "adapter": "ads-rs", "operation": op, "ok": true, "result": value, "error": null}));
            0
        }
        Err(Failure::Connect(e)) => fail(6, "connect-failed", None, e.to_string()),
        Err(Failure::Timeout(e)) => fail(4, "timeout", None, e),
        Err(Failure::Ads(e)) => match &e {
            Error::Ads(_, _, code) => fail(1, "ads-error", Some(*code), e.to_string()),
            Error::Io(_, io) if matches!(io.kind(), std::io::ErrorKind::TimedOut | std::io::ErrorKind::WouldBlock) => {
                fail(4, "timeout", None, e.to_string())
            }
            _ => fail(5, "protocol-error", None, e.to_string()),
        },
    }
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let (version, upstream) = (env!("ADAPTER_VERSION"), env!("UPSTREAM_VERSION"));
    exit(match args.first().map(String::as_str).unwrap_or("print-capabilities") {
        "client" => client(&args[1..]),
        "server" => {
            // Only returns when the program cannot be started.
            let error = std::process::Command::new("/usr/local/bin/ads-interop-server").args(&args[1..]).exec();
            eprintln!("cannot start the server: {error}");
            1
        }
        "print-capabilities" => {
            println!("{}", json!({"schemaVersion": "1.0", "adapter": "ads-rs", "adapterVersion": version, "protocol": "ads",
                "upstream": {"name": "ads (ads-rs)", "version": upstream, "revision": env!("UPSTREAM_REVISION"),
                    "license": "MIT OR Apache-2.0", "independentEngine": true},
                "roles": {"server": true, "client": true}, "clientOperations": OPERATIONS,
                "serverOperations": SERVER_OPERATIONS, "fixtures": ["baseline"], "localRouter": {"client": ["tcp"]}}));
            0
        }
        "print-fixture" => {
            let name = args.get(1).map(String::as_str).unwrap_or("baseline");
            match std::fs::read_to_string(format!("/fixtures/{name}/fixture.json")) {
                Ok(text) => {
                    print!("{text}");
                    0
                }
                Err(_) => {
                    eprintln!("no such fixture");
                    1
                }
            }
        }
        "version" => {
            println!("ads-rs {version} (ads {upstream})");
            0
        }
        other => usage(&format!("unknown command {other}")),
    })
}
