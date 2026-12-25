// SPDX-License-Identifier: MIT
//! The server of the ads-rs adapter: the device the `ads` crate has for its own
//! tests. It is not in the crate's API, so its unmodified source files are
//! compiled in here, at the same place in the module tree (upstream/ is the
//! source of the locked crate, see the Dockerfile).
//!
//! That device answers every request itself, the sum commands included. It
//! listens on a loopback port and serves one connection after the other, so
//! this program connects the port of the contract to it. The fixture's bytes
//! are written into it with an ADS write.
//!
//! The answers on UDP are put together here, as the crate's test of its UDP
//! client does, from the crate's own type for these messages.

#[path = "../upstream/src/client.rs"]
#[allow(dead_code)]
pub mod client;
#[path = "../upstream/src/errors.rs"]
#[allow(dead_code)]
pub mod errors;
#[path = "../upstream/src/file.rs"]
#[allow(dead_code)]
pub mod file;
#[path = "../upstream/src/index.rs"]
#[allow(dead_code)]
pub mod index;
#[path = "../upstream/src/netid.rs"]
#[allow(dead_code)]
pub mod netid;
#[path = "../upstream/src/notif.rs"]
#[allow(dead_code)]
pub mod notif;
#[path = "../upstream/src/ports.rs"]
#[allow(dead_code)]
pub mod ports;
#[path = "../upstream/src/strings.rs"]
#[allow(dead_code)]
pub mod strings;
#[path = "../upstream/src/symbol.rs"]
#[allow(dead_code)]
pub mod symbol;
#[path = "../upstream/src/test/mod.rs"]
#[allow(dead_code, unused_imports)]
mod test;
#[path = "../upstream/src/udp.rs"]
#[allow(dead_code)]
pub mod udp;

#[allow(unused_imports)]
pub use client::{AdsState, Client, Device, Source, Timeouts};
#[allow(unused_imports)]
pub use errors::{Error, Result};
#[allow(unused_imports)]
pub use file::File;
#[allow(unused_imports)]
pub use netid::{AmsAddr, AmsNetId, AmsPort};
#[allow(unused_imports)]
pub use symbol::Handle;

pub const PORT: u16 = 0xBF02;
pub const UDP_PORT: u16 = 0xBF03;

use std::io::{self, Read, Write};
use std::net::{Ipv4Addr, Shutdown, TcpListener, TcpStream, UdpSocket};
use std::process::exit;
use std::thread;

use serde_json::{json, Value};

const READY: &str = "/run/ads-interop/ready";
/// The device has 1024 bytes, and uses the last four for a symbol of its own.
const MEMORY: usize = 1020;
const MAX_FRAME: usize = 1 << 24;

fn usage(message: &str) -> ! {
    eprintln!("usage: {message}");
    exit(2)
}

/// (size, alignment) of a type; a structure is laid out as in TwinCAT 3.
fn layout(types: &Value, name: &str) -> Option<(usize, usize)> {
    let simple = match name {
        "BOOL" | "BYTE" | "SINT" => 1,
        "INT" | "UINT" => 2,
        "DINT" | "UDINT" | "REAL" => 4,
        "LINT" | "LREAL" => 8,
        _ => 0,
    };
    if simple > 0 {
        return Some((simple, simple));
    }
    if let Some((unit, n)) = string(name) {
        return Some((unit * (n + 1), unit));
    }
    if let Some((n, element)) = array(name) {
        let (size, align) = layout(types, element)?;
        return Some((size * n, align));
    }
    let t = types.as_array()?.iter().find(|t| t["name"] == name)?;
    if t["kind"] != "struct" {
        return layout(types, t["base"].as_str()?);
    }
    let (mut end, mut align) = (0usize, 1);
    for m in t["members"].as_array()? {
        let (s, a) = layout(types, m["type"].as_str()?)?;
        end = end.next_multiple_of(a) + s;
        align = align.max(a);
    }
    Some((end.next_multiple_of(align), align))
}

/// STRING(n) and WSTRING(n): the bytes of a character, and n.
fn string(name: &str) -> Option<(usize, usize)> {
    let (unit, rest) = match name.strip_prefix('W') {
        Some(rest) => (2, rest),
        None => (1, name),
    };
    Some((unit, rest.strip_prefix("STRING(")?.strip_suffix(')')?.parse().ok()?))
}

/// ARRAY [a..b] OF T: the number of elements, and T.
fn array(name: &str) -> Option<(usize, &str)> {
    let (bounds, element) = name.strip_prefix("ARRAY [")?.split_once("] OF ")?;
    let (low, high) = bounds.split_once("..")?;
    let (low, high): (i64, i64) = (low.parse().ok()?, high.parse().ok()?);
    Some((usize::try_from(high - low + 1).ok()?, element))
}

fn encode(types: &Value, name: &str, value: &Value) -> Option<Vec<u8>> {
    let integer = |size: usize| value.as_i64().map(|n| n.to_le_bytes()[..size].to_vec());
    match name {
        "BOOL" => return Some(vec![value.as_bool()? as u8]),
        "BYTE" | "SINT" => return integer(1),
        "INT" | "UINT" => return integer(2),
        "DINT" | "UDINT" => return integer(4),
        "LINT" => return integer(8),
        "REAL" => return Some((value.as_f64()? as f32).to_le_bytes().to_vec()),
        "LREAL" => return Some(value.as_f64()?.to_le_bytes().to_vec()),
        _ => {}
    }
    let size = layout(types, name)?.0;
    let mut out = Vec::new();
    if let Some((unit, _)) = string(name) {
        for c in value.as_str()?.chars() {
            let units = &mut [0; 2];
            match unit {
                1 => out.push(u8::try_from(c).ok()?),
                _ => c.encode_utf16(units).iter().for_each(|u| out.extend(u.to_le_bytes())),
            }
        }
        if out.len() >= size {
            return None;
        }
    } else if let Some((n, element)) = array(name) {
        let values = value.as_array().filter(|v| v.len() == n)?;
        for v in values {
            out.extend(encode(types, element, v)?);
        }
    } else {
        let t = types.as_array()?.iter().find(|t| t["name"] == name)?;
        if t["kind"] != "struct" {
            return encode(types, t["base"].as_str()?, value);
        }
        for m in t["members"].as_array()? {
            let typ = m["type"].as_str()?;
            out.resize(out.len().next_multiple_of(layout(types, typ)?.1), 0);
            out.extend(encode(types, typ, &value[m["name"].as_str()?])?);
        }
    }
    out.resize(size, 0);
    Some(out)
}

fn load(name: &str) -> std::result::Result<(Value, Vec<u8>), String> {
    if name.is_empty() || !name.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-') {
        return Err("no such fixture".into());
    }
    let text = std::fs::read_to_string(format!("/fixtures/{name}/fixture.json")).map_err(|e| e.to_string())?;
    let doc: Value = serde_json::from_str(&text).map_err(|e| e.to_string())?;
    if doc["adsState"] != 5 || doc["deviceState"] != 0 {
        return Err("the device starts in the ADS state 5 (run) and the device state 0".into());
    }
    let mut data = Vec::new();
    for s in doc["symbols"].as_array().ok_or("no symbols")? {
        let bytes = s["type"].as_str().and_then(|t| encode(&doc["types"], t, &s["value"]));
        data.extend(bytes.ok_or_else(|| format!("{}: no such type or value", s["name"]))?);
    }
    if data.len() > MEMORY {
        return Err(format!("{} bytes of symbols, and the device has room for {MEMORY}", data.len()));
    }
    Ok((doc, data))
}

fn check_route(route: &str) -> Option<()> {
    let (id, ip) = route.split_once('=')?;
    if id.split('.').count() != 6 || id.parse::<AmsNetId>().is_err() {
        return None;
    }
    ip.parse::<Ipv4Addr>().ok().map(|_| ())
}

/// The next request, or None when the connection is over. The device takes the
/// lengths in the headers on trust, so a frame where they disagree ends it here.
fn frame(from: &mut TcpStream) -> Option<Vec<u8>> {
    let mut data = vec![0; 38];
    from.read_exact(&mut data).ok()?;
    let word = |at: usize| u32::from_le_bytes(data[at..at + 4].try_into().unwrap()) as usize;
    let (total, payload) = (word(2), word(26));
    if payload > MAX_FRAME || total != payload + 32 {
        eprintln!("dropped a connection: an AMS/TCP length of {total} with an ADS length of {payload}");
        return None;
    }
    data.resize(38 + payload, 0);
    from.read_exact(&mut data[38..]).ok()?;
    Some(data)
}

fn relay(outer: TcpStream, port: u16) -> io::Result<()> {
    let inner = TcpStream::connect((Ipv4Addr::LOCALHOST, port))?;
    let (mut from, mut to) = (outer.try_clone()?, inner.try_clone()?);
    thread::spawn(move || {
        while let Some(request) = frame(&mut from) {
            if to.write_all(&request).is_err() {
                break;
            }
        }
        let _ = to.shutdown(Shutdown::Write);
    });
    let (mut from, mut to) = (inner, outer);
    if io::copy(&mut from, &mut to).is_err() {
        // The client is gone. The device must not see a failed write.
        io::copy(&mut from, &mut io::sink())?;
    }
    let _ = to.shutdown(Shutdown::Both);
    Ok(())
}

/// Whether a datagram has the tags it says, and they fit it: the crate reserves
/// memory for the number it reads, and panics on a tag that does not fit and on
/// a text without its zero byte.
fn complete(data: &[u8]) -> bool {
    let Some(count) = data.get(20..24) else { return false };
    let count = u32::from_le_bytes(count.try_into().unwrap());
    let (mut at, mut tags) = (24, 0u32);
    while at < data.len() {
        let Some(head) = data.get(at..at + 4) else { return false };
        let size = u16::from_le_bytes([head[2], head[3]]) as usize;
        at += 4 + size;
        tags += 1;
        if size == 0 || at > data.len() {
            return false;
        }
    }
    tags == count
}

/// The answer to a datagram: who the device is, or whether it adds a route. It
/// has no routes; it only checks the user, who is the crate's default.
fn answer(data: &mut [u8], id: AmsNetId, name: &str, version: &[u8]) -> Option<Vec<u8>> {
    use udp::{Message, ServiceId, Tag};
    if !complete(data) {
        return None;
    }
    // The crate accepts and sends only 0 as the invoke ID. A device repeats it.
    let invoke: [u8; 4] = data[4..8].try_into().unwrap();
    data[4..8].fill(0);
    let source = AmsAddr::new(id, ports::SYSTEM_SERVICE);
    let reply = if Message::parse(data, ServiceId::Identify, false).is_ok() {
        let mut reply = Message::new(ServiceId::Identify, source);
        reply.set_service(ServiceId::Identify, true);
        reply.add_str(Tag::ComputerName, name);
        reply.add_bytes(Tag::TCVersion, version);
        reply
    } else {
        let request = Message::parse(data, ServiceId::AddRoute, false).ok()?;
        let user = (request.get_str(Tag::UserName), request.get_str(Tag::Password));
        let named = [Tag::RouteName, Tag::ComputerName].iter().all(|t| request.get_str(*t).is_some());
        let status = if !named || request.get_bytes(Tag::NetID).map(<[u8]>::len) != Some(6) {
            0x706
        } else if user != (Some("Administrator"), Some("1")) {
            0x704
        } else {
            0
        };
        let mut reply = Message::new(ServiceId::AddRoute, source);
        reply.set_service(ServiceId::AddRoute, true);
        reply.add_u32(Tag::Status, status);
        reply
    };
    let mut out = reply.as_bytes().to_vec();
    out[4..8].copy_from_slice(&invoke);
    Some(out)
}

/// Takes file descriptor 1 away from the device, which prints every header, and
/// gives the documents their own copy of it.
fn documents() -> std::fs::File {
    use std::os::fd::FromRawFd;
    // SAFETY: plain system calls on the standard descriptors, before any thread
    // starts; the copy belongs to the returned file alone.
    unsafe {
        let copy = libc::dup(1);
        if copy < 0 || libc::dup2(2, 1) < 0 {
            eprintln!("cannot redirect stdout: {}", io::Error::last_os_error());
            exit(1);
        }
        std::fs::File::from_raw_fd(copy)
    }
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let (mut name, mut port) = ("baseline", PORT);
    for pair in args.chunks(2) {
        let [flag, value] = pair else { usage(&format!("{} needs a value", pair[0])) };
        match flag.as_str() {
            "--fixture" => name = value,
            "--port" => {
                port = value.parse().ok().filter(|p| *p > 0).unwrap_or_else(|| usage(&format!("--port: {value} is not a port")))
            }
            // The device has no routes: it answers every client.
            "--route" => check_route(value).unwrap_or_else(|| usage(&format!("--route {value} is not NETID=IP"))),
            _ => usage(&format!("unknown flag {flag}")),
        }
    }
    let (doc, data) = load(name).unwrap_or_else(|e| usage(&format!("invalid fixture: {e}")));

    let mut out = documents();
    // SAFETY: the set is initialised by sigemptyset, and blocked before any
    // thread starts, so that sigwait below is the only one to get the signals.
    let signals = unsafe {
        let mut set = std::mem::zeroed();
        libc::sigemptyset(&mut set);
        libc::sigaddset(&mut set, libc::SIGTERM);
        libc::sigaddset(&mut set, libc::SIGINT);
        libc::pthread_sigmask(libc::SIG_BLOCK, &set, std::ptr::null_mut());
        set
    };
    // The device panics on a request it cannot take apart. Nothing would answer
    // after that, so the program ends.
    let report = std::panic::take_hook();
    std::panic::set_hook(Box::new(move |info| {
        report(info);
        exit(1)
    }));

    let device = test::config_test_server(test::ServerOpts::default());
    let target = AmsAddr::new(AmsNetId::new(192, 0, 2, 1, 1, 1), 1);
    Client::new((Ipv4Addr::LOCALHOST, device), Timeouts::none(), Source::Addr(target))
        .and_then(|c| c.device(target).write(index::PLC_RW_M, 0, &data))
        .expect("the device takes the fixture");

    let listener = TcpListener::bind((Ipv4Addr::UNSPECIFIED, port)).unwrap_or_else(|e| {
        eprintln!("cannot listen on port {port}: {e}");
        exit(1)
    });
    thread::spawn(move || {
        for client in listener.incoming().flatten() {
            thread::spawn(move || {
                if let Err(e) = relay(client, device) {
                    eprintln!("connection: {e}");
                }
            });
        }
    });

    let socket = UdpSocket::bind((Ipv4Addr::UNSPECIFIED, UDP_PORT)).unwrap_or_else(|e| {
        eprintln!("cannot listen on UDP port {UDP_PORT}: {e}");
        exit(1)
    });
    let id: AmsNetId = doc["netId"].as_str().and_then(|s| s.parse().ok()).unwrap_or_else(|| usage("invalid fixture: netId"));
    let (device_name, v) = (doc["deviceName"].as_str().unwrap_or("").to_string(), &doc["deviceVersion"]);
    let part = |name: &str| v[name].as_u64().unwrap_or(0);
    let build = (part("build") as u16).to_le_bytes();
    let version = [part("major") as u8, part("minor") as u8, build[0], build[1]];
    thread::spawn(move || {
        let mut data = [0; 2048];
        loop {
            let Ok((n, from)) = socket.recv_from(&mut data) else { continue };
            if let Some(reply) = answer(&mut data[..n], id, &device_name, &version) {
                let _ = socket.send_to(&reply, from);
            }
        }
    });

    std::fs::write(READY, "").expect("the ready file");
    let ready = json!({"event": "ready", "adapter": "ads-rs", "fixture": doc["name"], "netId": doc["netId"], "adsPort": doc["adsPort"], "port": port});
    writeln!(out, "{ready}").expect("stdout");
    let mut signal = 0;
    // SAFETY: both pointers are to initialised locals.
    unsafe { libc::sigwait(&signals, &mut signal) };
    let _ = std::fs::remove_file(READY);
    writeln!(out, "{}", json!({"event": "stopped"})).expect("stdout");
}
