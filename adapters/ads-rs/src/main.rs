// SPDX-License-Identifier: MIT
//! ads-interop adapter for the `ads` crate (ads-rs): the client of
//! docs/CONTAINER_CONTRACT.md. The crate has no server.

use std::collections::HashMap;
use std::net::ToSocketAddrs;
use std::process::exit;
use std::time::Duration;

use ads::notif::{Attributes, TransmissionMode};
use ads::{AmsAddr, AmsNetId, Client, Device, Error, Handle, Source, Timeouts};
use serde_json::{json, Value};

const OPERATIONS: [&str; 9] =
    ["device-info", "state", "read", "write", "read-raw", "write-raw", "symbols", "notify", "sum-read"];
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
        let s = self.need("data");
        if s.is_empty() || s.len() % 2 != 0 || !s.bytes().all(|b| b.is_ascii_hexdigit()) {
            usage("--data is not hex");
        }
        (0..s.len()).step_by(2).map(|i| u8::from_str_radix(&s[i..i + 2], 16).unwrap()).collect()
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
        _ => {
            let items: Vec<(u32, u32, usize)> = f
                .need("items")
                .split(',')
                .map(|item| match item.split(':').map(parse_number).collect::<Vec<_>>()[..] {
                    [Some(g), Some(o), Some(l)] if (1..=1 << 20).contains(&l) => (g, o, l as usize),
                    _ => usage(&format!("--items: {item} is not GROUP:OFFSET:LENGTH")),
                })
                .collect();
            Box::new(move |_, d| {
                let mut buffers: Vec<Vec<u8>> = items.iter().map(|i| vec![0; i.2]).collect();
                let mut requests: Vec<_> =
                    items.iter().zip(&mut buffers).map(|(i, b)| ads::client::ReadRequest::new(i.0, i.1, b)).collect();
                d.read_multi(&mut requests)?;
                let mut list = Vec::new();
                for r in &requests {
                    list.push(match r.data() {
                        Ok(data) => json!({"adsError": 0, "data": hex(data)}),
                        Err(Error::Ads(_, _, code)) => json!({"adsError": code, "data": ""}),
                        Err(e) => return Err(e.into()),
                    });
                }
                Ok(json!({"items": list}))
            })
        }
    }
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
    if !OPERATIONS.contains(&op) {
        usage(&format!("unknown operation {op}"));
    }
    let mut known = vec!["host", "port", "target-netid", "target-port", "local-netid", "timeout-ms"];
    known.extend_from_slice(match op {
        "read" => &["symbol", "length"],
        "write" | "notify" => &["symbol", "data"],
        "read-raw" => &["index-group", "index-offset", "length"],
        "write-raw" => &["index-group", "index-offset", "data"],
        "sum-read" => &["items"],
        _ => &[],
    });
    let f = Flags::parse(&args[1..], &known);
    let host = f.need("host").to_string();
    let port = f.number("port", Some(48898), 1, 65535) as u16;
    let target = AmsAddr::new(f.net_id("target-netid"), f.number("target-port", None, 1, 65535) as u16);
    // The crate does not open a port on a router: any free source port will do.
    let source = AmsAddr::new(f.net_id("local-netid"), 40000);
    let timeout = Duration::from_millis(f.number("timeout-ms", Some(5000), 1, 600_000) as u64);
    let run = parse(op, &f, timeout);

    let result = (|| {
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
            eprintln!("unsupported: the crate has no server");
            3
        }
        "print-capabilities" => {
            println!("{}", json!({"schemaVersion": "1.0", "adapter": "ads-rs", "adapterVersion": version, "protocol": "ads",
                "upstream": {"name": "ads (ads-rs)", "version": upstream, "revision": env!("UPSTREAM_REVISION"),
                    "license": "MIT OR Apache-2.0", "independentEngine": true},
                "roles": {"server": false, "client": true}, "clientOperations": OPERATIONS}));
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
