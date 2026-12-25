// SPDX-License-Identifier: MIT
//! ads-interop adapter for the `ads` crate (ads-rs): the client of
//! docs/CONTAINER_CONTRACT.md. The server is a program of its own, server.rs.

use std::collections::HashMap;
use std::net::ToSocketAddrs;
use std::os::unix::process::CommandExt;
use std::process::exit;
use std::time::Duration;

use ads::notif::{Attributes, TransmissionMode};
use ads::{AmsAddr, AmsNetId, Client, Device, Error, Handle, Source, Timeouts};
use serde_json::{json, Value};

const OPERATIONS: [&str; 13] = [
    "device-info", "state", "read", "write", "read-raw", "write-raw", "symbols", "notify", "sum-read", "sum-write",
    "sum-read-write", "identify", "add-route",
];
/// What the crate's test device has an answer for. Its name and version are its
/// own, and it knows one symbol, SYMBOL.
const SERVER_OPERATIONS: [&str; 8] =
    ["state", "read-raw", "write-raw", "sum-read", "sum-write", "sum-read-write", "identify", "add-route"];
/// ADSIGRP_SYM_VALBYHND: the value of a symbol, by its handle.
const VALUE_BY_HANDLE: u32 = 0xF005;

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

type Operation = Box<dyn Fn(&Client, Device) -> Result<Value, Failure>>;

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
                let n = d.read(VALUE_BY_HANDLE, handle.raw(), &mut data)?;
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
        "symbols" => Box::new(|_, d| {
            let (symbols, _) = ads::symbol::get_symbol_info(d)?;
            let list: Vec<Value> = symbols
                .iter()
                .map(|s| json!({"name": s.name, "type": s.typ, "size": s.size, "indexGroup": s.ix_group, "indexOffset": s.ix_offset}))
                .collect();
            Ok(json!({"symbols": list}))
        }),
        "notify" => {
            let (symbol, data) = (f.need("symbol").to_string(), f.data());
            Box::new(move |client, d| {
                let channel = client.get_notification_channel();
                let handle = Handle::new(d, &symbol)?;
                let attributes =
                    Attributes::new(data.len(), TransmissionMode::ServerOnChange, Duration::ZERO, Duration::from_millis(50));
                let notification = d.add_notification(VALUE_BY_HANDLE, handle.raw(), &attributes)?;
                let mut samples: Vec<String> = Vec::new();
                let mut wait = |count: usize| {
                    while samples.len() < count {
                        let n = channel
                            .recv_timeout(timeout)
                            .map_err(|_| Failure::Timeout(format!("notification {count} did not arrive")))?;
                        samples.extend(n.samples().filter(|s| s.handle == notification).map(|s| hex(s.data)));
                    }
                    Ok::<(), Failure>(())
                };
                wait(1)?;
                handle.write(&data)?;
                wait(2)?;
                d.delete_notification(notification)?;
                Ok(json!({"samples": samples}))
            })
        }
        "sum-read" => {
            let items = f.items(3, "GROUP:OFFSET:LENGTH");
            let items: Vec<_> = items.iter().map(|i| (number(i[0]), number(i[1]), size(i[2]))).collect();
            Box::new(move |_, d| {
                let mut buffers: Vec<Vec<u8>> = items.iter().map(|i| vec![0; i.2]).collect();
                let mut requests: Vec<_> =
                    items.iter().zip(&mut buffers).map(|(i, b)| ads::client::ReadRequest::new(i.0, i.1, b)).collect();
                d.read_multi(&mut requests)?;
                let list = requests.iter().map(|r| item(r.data())).collect::<Result<Vec<_>, _>>()?;
                Ok(json!({"items": list}))
            })
        }
        "sum-write" => {
            let items = f.items(3, "GROUP:OFFSET:DATA");
            let items: Vec<_> = items.iter().map(|i| (number(i[0]), number(i[1]), bytes(i[2]))).collect();
            Box::new(move |_, d| {
                let mut requests: Vec<_> = items.iter().map(|i| ads::client::WriteRequest::new(i.0, i.1, &i.2)).collect();
                d.write_multi(&mut requests)?;
                let mut list = Vec::new();
                for r in &requests {
                    list.push(match r.ensure() {
                        Ok(()) => json!({"adsError": 0}),
                        Err(Error::Ads(_, _, code)) => json!({"adsError": code}),
                        Err(e) => return Err(e.into()),
                    });
                }
                Ok(json!({"items": list}))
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
                    .map(|(i, b)| ads::client::WriteReadRequest::new(i.0, i.1, &i.3, b))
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
    if op == "read-value" {
        return fail(3, "unsupported", None, "the crate decodes no value by its declared type".into());
    }
    if op == "call" {
        return fail(3, "unsupported", None, "the crate has no function for method calls".into());
    }
    if !OPERATIONS.contains(&op) {
        usage(&format!("unknown operation {op}"));
    }
    let mut known = vec!["host", "port", "target-netid", "target-port", "local-netid", "timeout-ms"];
    known.extend_from_slice(match op {
        "read" => &["symbol", "length"],
        "write" | "notify" => &["symbol", "data"],
        "read-raw" => &["index-group", "index-offset", "length"],
        "write-raw" => &["index-group", "index-offset", "data"],
        "sum-read" | "sum-write" | "sum-read-write" => &["items"],
        "add-route" => &["route-name", "route-address", "username", "password"],
        _ => &[],
    });
    let f = Flags::parse(&args[1..], &known);
    let host = f.need("host").to_string();
    let port = f.number("port", Some(48898), 1, 65535) as u16;
    let target = AmsAddr::new(f.net_id("target-netid"), f.number("target-port", None, 1, 65535) as u16);
    // The crate does not open a port on a router: any free source port will do.
    let source = AmsAddr::new(f.net_id("local-netid"), 40000);
    let timeout = Duration::from_millis(f.number("timeout-ms", Some(5000), 1, 600_000) as u64);
    let udp = matches!(op, "identify" | "add-route");
    let run = if udp { None } else { Some(parse(op, &f, timeout)) };

    let result = (|| {
        let Some(run) = &run else { return datagram(op, &f, &host, source.netid()) };
        let addr = (host.as_str(), port)
            .to_socket_addrs()
            .map_err(Failure::Connect)?
            .find(|a| a.is_ipv4())
            .ok_or_else(|| Failure::Connect(std::io::ErrorKind::NotFound.into()))?;
        // The only I/O of Client::new with a given source is the connect.
        let client = Client::new(addr, Timeouts::new(timeout), Source::Addr(source)).map_err(|e| match e {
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
                "serverOperations": SERVER_OPERATIONS}));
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
