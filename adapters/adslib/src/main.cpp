// SPDX-License-Identifier: MIT
// ads-interop adapter for Beckhoff's AdsLib (C++): the client of
// docs/CONTAINER_CONTRACT.md. AdsLib has no server.
#include <AdsDevice.h>
#include <AdsException.h>
#include <AdsFile.h>
#include <AdsLib.h>
#include <AdsNotificationOOI.h>
#include <Log.h>
#include <Sockets.h>
#include <SymbolAccess.h>

#include <chrono>
#include <condition_variable>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <functional>
#include <iomanip>
#include <iostream>
#include <map>
#include <memory>
#include <mutex>
#include <regex>
#include <set>
#include <sstream>
#include <vector>

#include <fcntl.h>
#include <netdb.h>
#include <poll.h>
#include <sys/mman.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

using Bytes = std::vector<uint8_t>;

struct Usage : std::runtime_error {
	using std::runtime_error::runtime_error;
};
struct ConnectFailed : std::runtime_error {
	using std::runtime_error::runtime_error;
};
struct Timeout : std::runtime_error {
	using std::runtime_error::runtime_error;
};
/** What the contract asks for and AdsLib cannot express. */
struct Unsupported : std::runtime_error {
	using std::runtime_error::runtime_error;
};

static const char *const OPERATIONS[] = {
	"device-info",	"state",      "read",	     "write",	    "read-raw",	    "write-raw",      "symbols",   "notify",
	"identify",	"add-route",  "read-value",  "write-control",  "read-write", "write-value", "read-by-name",
	 "symbol-info", "symbol-version", "subscribe", "file-read",  "file-write",     "file-delete", "file-list",
	"file-append",	"file-rename", "tool"
};

/** The rest of the contract, and why it is not here. */
static const std::map<std::string, const char *> UNSUPPORTED = {
	{ "log-messages", "AdsLib has no function for the logger" },
	{ "switch-route", "AdsLib has no function for routes over MQTT" },
	{ "call", "AdsLib has no function for method calls" },
	{ "types", "AdsLib does not upload types" },
	{ "sum-read", "AdsLib has a structure for an item, and no function that makes the command" },
	{ "sum-write", "AdsLib has a structure for an item, and no function that makes the command" },
	{ "sum-read-write", "AdsLib has no function or structure for 0xF082" },
	{ "sum-read-ex", "AdsLib does not say what the answer to 0xF083 is" },
	{ "sum-read-ex2", "AdsLib has no function for 0xF084" },
	{ "sum-handles", "AdsLib has no function or structure for 0xF082" },
	{ "sum-notify", "AdsLib has no function or structure for 0xF085" },
	{ "system-state", "AdsLib reads it when it restarts a device, and does not give it to the caller" },
};

static std::string quote(const std::string &s)
{
	std::string out = "\"";
	for (const unsigned char c : s) {
		char buf[8];
		if (c == '"' || c == '\\') {
			out += '\\';
			out += static_cast<char>(c);
		} else if (c < 0x20) {
			snprintf(buf, sizeof(buf), "\\u%04x", c);
			out += buf;
		} else {
			out += static_cast<char>(c);
		}
	}
	return out + '"';
}

static std::string hex(const Bytes &data)
{
	std::string out;
	char buf[3];
	for (const auto b : data) {
		snprintf(buf, sizeof(buf), "%02x", b);
		out += buf;
	}
	return out;
}

static uint32_t number(const std::string &name, const std::string &s, uint64_t min, uint64_t max)
{
	if (!s.empty() && s.size() <= 10 && s.find_first_not_of("0123456789") == std::string::npos) {
		const auto n = std::stoull(s);
		if (n >= min && n <= max)
			return static_cast<uint32_t>(n);
	}
	throw Usage(name + " is not a number from " + std::to_string(min) + " to " + std::to_string(max));
}

static Bytes bytes(const std::string &name, const std::string &s)
{
	if (s.empty() || s.size() % 2 || s.find_first_not_of("0123456789abcdefABCDEF") != std::string::npos)
		throw Usage(name + " is not hex");
	Bytes out;
	for (size_t i = 0; i < s.size(); i += 2)
		out.push_back(static_cast<uint8_t>(std::stoul(s.substr(i, 2), nullptr, 16)));
	return out;
}

static std::vector<std::string> split(const std::string &s, char separator)
{
	std::vector<std::string> out;
	std::stringstream in(s + separator);
	for (std::string part; std::getline(in, part, separator);)
		out.push_back(part);
	return out;
}

/** The text of a device, one byte for each character, in UTF-8. */
static std::string utf8(const std::string &s)
{
	std::string out;
	for (const unsigned char c : s) {
		if (c < 0x80) {
			out += static_cast<char>(c);
		} else {
			out += static_cast<char>(0xC0 | c >> 6);
			out += static_cast<char>(0x80 | (c & 0x3F));
		}
	}
	return out;
}

/** The text that SymbolAccess::Write takes, from JSON: a number as it is, a BOOL as 0 or 1, a string in Latin-1. */
static std::string plain(const std::string &json)
{
	static const std::regex number("-?(0|[1-9][0-9]*)(\\.[0-9]+)?([eE][-+]?[0-9]+)?");
	if (json == "true" || json == "false")
		return json == "true" ? "1" : "0";
	if (std::regex_match(json, number))
		return json;
	if (!json.empty() && (json[0] == '[' || json[0] == '{'))
		throw Unsupported("AdsLib writes no arrays and structures by their declared type");
	if (json.size() < 2 || json[0] != '"' || json.back() != '"')
		throw Usage("--value is not JSON");
	std::string out;
	for (size_t i = 1; i + 1 < json.size(); i++) {
		const auto c = static_cast<unsigned char>(json[i]);
		unsigned code = c;
		if (c == '\\') {
			static const std::string escapes = "\"\\/bfnrt", values = "\"\\/\b\f\n\r\t";
			const char e = json[++i];
			const auto at = escapes.find(e);
			if (e == 'u' && i + 5 < json.size() && json.find_first_not_of("0123456789abcdefABCDEF", i + 1) >= i + 5) {
				code = std::stoul(json.substr(i + 1, 4), nullptr, 16);
				i += 4;
			} else if (at != std::string::npos && i + 1 < json.size()) {
				code = static_cast<unsigned char>(values[at]);
			} else {
				throw Usage("--value is not JSON");
			}
		} else if (c == '"' || c < 0x20) {
			throw Usage("--value is not JSON");
		} else if (c == 0xC2 || c == 0xC3) {
			code = (c & 3u) << 6 | (static_cast<unsigned char>(json[++i]) & 0x3Fu);
		} else if (c >= 0x80) {
			code = 0x100;
		}
		if (code > 0xFF)
			throw Unsupported("AdsLib writes strings of single bytes only");
		out += static_cast<char>(code);
	}
	return out;
}

struct Flags {
	std::map<std::string, std::string> values;

	Flags(int argc, char **argv, const std::set<std::string> &known)
	{
		for (int i = 0; i < argc; i += 2) {
			const std::string name = argv[i];
			if (name.compare(0, 2, "--") || !known.count(name.substr(2)))
				throw Usage("unknown flag " + name);
			if (i + 1 == argc)
				throw Usage(name + " needs a value");
			values[name.substr(2)] = argv[i + 1];
		}
	}
	bool has(const std::string &name) const
	{
		return values.count(name) > 0;
	}

	std::string need(const std::string &name) const
	{
		const auto it = values.find(name);
		if (it == values.end())
			throw Usage("--" + name + " is required");
		return it->second;
	}
	uint32_t num(const std::string &name, uint64_t min = 0, uint64_t max = UINT32_MAX) const
	{
		return number("--" + name, need(name), min, max);
	}
	uint32_t num(const std::string &name, uint32_t fallback, uint64_t min, uint64_t max) const
	{
		return values.count(name) ? num(name, min, max) : fallback;
	}
	Bytes data() const
	{
		return bytes("--data", need("data"));
	}
	/** A flag in ms, in the unit of 100 ns that AdsDef.h asks for. */
	uint32_t ticks(const std::string &name) const
	{
		return num(name, 0, UINT32_MAX / 10000) * 10000;
	}
	AmsNetId netId(const std::string &name) const
	{
		const auto s = need(name);
		std::vector<uint8_t> parts;
		std::stringstream in(s + ".");
		for (std::string part; std::getline(in, part, '.');)
			parts.push_back(static_cast<uint8_t>(number("--" + name, part, 0, 255)));
		if (parts.size() != 6)
			throw Usage("--" + name + " is not an AMS NetID");
		return AmsNetId{ parts[0], parts[1], parts[2], parts[3], parts[4], parts[5] };
	}
};

static void check(long status)
{
	if (status)
		throw AdsException(status);
}

/**
 * Whether TCP is what failed, which AdsLib does not tell. Asked after a failure
 * and never before: an AMS router keeps one connection for each address, so
 * another connection would break the one of the library.
 */
static void probe(const std::string &host, uint32_t port, uint32_t timeout)
{
	addrinfo hints{}, *list = nullptr;
	hints.ai_family = AF_INET;
	hints.ai_socktype = SOCK_STREAM;
	if (getaddrinfo(host.c_str(), std::to_string(port).c_str(), &hints, &list))
		throw ConnectFailed("cannot resolve " + host);
	const int fd = socket(AF_INET, SOCK_STREAM | SOCK_NONBLOCK, 0);
	int error = 0;
	if (connect(fd, list->ai_addr, list->ai_addrlen)) {
		error = errno;
		if (error == EINPROGRESS) {
			pollfd p{ fd, POLLOUT, 0 };
			socklen_t size = sizeof(error);
			if (poll(&p, 1, static_cast<int>(timeout)) != 1)
				error = ETIMEDOUT;
			else
				getsockopt(fd, SOL_SOCKET, SO_ERROR, &error, &size);
		}
	}
	close(fd);
	freeaddrinfo(list);
	if (error)
		throw ConnectFailed(strerror(error));
}

static Bytes read(const AdsDevice &device, uint32_t group, uint32_t offset, uint32_t length)
{
	Bytes data(length);
	uint32_t n = 0;
	check(device.ReadReqEx2(group, offset, length, data.data(), &n));
	data.resize(n);
	return data;
}

/** The entry of one symbol: asked for as AdsDef.h says, and taken apart by the library. */
static bhf::ads::SymbolEntry symbolInfo(const AdsDevice &device, const std::string &symbol)
{
	Bytes data(1 << 16);
	uint32_t n = 0;
	check(device.ReadWriteReqEx2(ADSIGRP_SYM_INFOBYNAMEEX, 0, data.size(), data.data(), symbol.size(), symbol.c_str(), &n));
	return bhf::ads::SymbolEntry::Parse(data.data(), n).second;
}

static std::string entryJson(const bhf::ads::SymbolEntry &s)
{
	return "{\"name\":" + quote(s.name) + ",\"type\":" + quote(s.typeName) + ",\"size\":" + std::to_string(s.header.size) +
	       ",\"indexGroup\":" + std::to_string(s.header.iGroup) + ",\"indexOffset\":" + std::to_string(s.header.iOffs) + "}";
}

/** The JSON of the text that SymbolAccess::Read prints. For a type it does not know, that is the bytes. */
static std::string valueJson(std::string text, const bhf::ads::SymbolEntry &entry)
{
	switch (entry.header.dataType) {
	case 0x2:
	case 0x3:
	case 0x4:
	case 0x5:
	case 0x11:
	case 0x12:
	case 0x13:
	case 0x15:
		text.pop_back();
		return text.find_first_of("in") == std::string::npos ? text : throw std::runtime_error("JSON has no number " + text);
	case 0x21:
		return text == "0\n" ? "false" : "true";
	case 0x1E:
		return quote(utf8(text.c_str()));
	default:
		throw Unsupported("AdsLib gives only the bytes of a " + entry.typeName);
	}
}

/** A time stamp of a notification, in units of 100 ns since 1601, in ISO 8601. */
static std::string iso(uint64_t stamp)
{
	const auto seconds = static_cast<time_t>(stamp / 10000000) - 11644473600;
	tm t{};
	char date[32], fraction[16];
	gmtime_r(&seconds, &t);
	strftime(date, sizeof(date), "%Y-%m-%dT%H:%M:%S", &t);
	snprintf(fraction, sizeof(fraction), ".%07uZ", static_cast<unsigned>(stamp % 10000000));
	return std::string(date) + fraction;
}

struct Sample {
	uint64_t stamp;
	Bytes data;
};
static std::mutex samplesMutex;
static std::condition_variable samplesArrived;
static std::vector<Sample> samples;

static void onNotification(const AmsAddr *, const AdsNotificationHeader *header, uint32_t)
{
	const auto data = reinterpret_cast<const uint8_t *>(header + 1);
	const std::lock_guard<std::mutex> lock(samplesMutex);
	samples.push_back({ header->nTimeStamp, Bytes(data, data + header->cbSampleSize) });
	samplesArrived.notify_all();
}

static void waitForSample(size_t count, uint32_t timeout)
{
	std::unique_lock<std::mutex> lock(samplesMutex);
	if (!samplesArrived.wait_for(lock, std::chrono::milliseconds(timeout), [&] { return samples.size() >= count; }))
		throw Timeout("notification " + std::to_string(count) + " did not arrive");
}

/** Secure ADS, when there is a certificate. */
static bhf::ads::TlsConfig tlsOf(const Flags &f)
{
	bhf::ads::TlsConfig tls;
	const bool ca = f.has("tls-ca"), pin = f.has("tls-fingerprint");
	if (!f.has("tls-cert")) {
		if (ca || pin || f.has("tls-user") || f.has("tls-password"))
			throw Usage("--tls-cert is required for TLS");
		return tls;
	}
	if (ca == pin)
		throw Usage("--tls-cert needs either --tls-ca or --tls-fingerprint");
	tls.certFile = f.need("tls-cert");
	tls.mode = ca ? bhf::ads::TlsConfig::Mode::SHARED_CA : bhf::ads::TlsConfig::Mode::SELF_SIGNED;
	(ca ? tls.caFile : tls.fingerprint) = f.need(ca ? "tls-ca" : "tls-fingerprint");
	if (f.has("tls-user") != f.has("tls-password") || (ca && f.has("tls-user")))
		throw Usage("--tls-user and --tls-password go together, and with --tls-fingerprint");
	if (f.has("tls-user")) {
		tls.username = f.need("tls-user");
		tls.password = f.need("tls-password");
	}
	return tls;
}

static Bytes contents(int fd)
{
	Bytes all, part(1 << 16);
	lseek(fd, 0, SEEK_SET);
	for (ssize_t n; (n = ::read(fd, part.data(), part.size())) > 0;)
		all.insert(all.end(), part.begin(), part.begin() + n);
	return all;
}

/**
 * Runs adstool, the command-line program of AdsLib, as Beckhoff has it. Its three
 * streams are files in memory, so that none can fill up and block it.
 */
static std::string tool(const Flags &f, const std::vector<std::string> &command, const std::string &gateway, const bhf::ads::TlsConfig &tls,
			const std::string &target, const std::string &local, uint32_t timeout)
{
	if (command.empty())
		throw Usage("tool needs -- and a command");
	const auto input = f.has("data") ? f.data() : Bytes();
	std::vector<std::string> args{ "adstool", target, "--localams=" + local, "--connect-timeout=" + std::to_string(timeout) };
	if (tls.mode == bhf::ads::TlsConfig::Mode::NONE) {
		args.push_back("--gw=" + gateway);
	} else {
		if (f.has("tls-user"))
			throw Unsupported("adstool takes a login from a file only");
		args.push_back("--tls-gw=" + gateway);
		args.push_back("--tls-cert=" + tls.certFile);
		args.push_back(f.has("tls-ca") ? "--tls-ca=" + tls.caFile : "--tls-fingerprint=" + tls.fingerprint);
	}
	args.insert(args.end(), command.begin(), command.end());
	std::vector<char *> argv;
	for (auto &a : args)
		argv.push_back(&a[0]);
	argv.push_back(nullptr);

	const int fds[] = { memfd_create("in", MFD_CLOEXEC), memfd_create("out", MFD_CLOEXEC), memfd_create("err", MFD_CLOEXEC) };
	if (fds[0] < 0 || fds[1] < 0 || fds[2] < 0 || ::write(fds[0], input.data(), input.size()) != static_cast<ssize_t>(input.size()))
		throw std::runtime_error(strerror(errno));
	lseek(fds[0], 0, SEEK_SET);
	const pid_t pid = fork();
	if (pid < 0)
		throw std::runtime_error(strerror(errno));
	if (!pid) {
		for (int i = 0; i < 3; i++)
			dup2(fds[i], i);
		execv("/usr/local/bin/adstool", argv.data());
		_exit(127);
	}
	int status = 0;
	const auto end = std::chrono::steady_clock::now() + std::chrono::milliseconds(timeout);
	while (!waitpid(pid, &status, WNOHANG)) {
		if (std::chrono::steady_clock::now() > end) {
			kill(pid, SIGKILL);
			waitpid(pid, &status, 0);
			throw Timeout("adstool did not end in time");
		}
		usleep(5000);
	}
	const auto out = contents(fds[1]), err = contents(fds[2]);
	if (!WIFEXITED(status) || WEXITSTATUS(status) == 127)
		throw std::runtime_error("adstool did not run to its end");
	return "{\"exitCode\":" + std::to_string(WEXITSTATUS(status)) + ",\"output\":" + quote(hex(out)) +
	       ",\"messages\":" + quote(utf8(std::string(err.begin(), err.end()))) + "}";
}

/** The JSON of "result". Every flag is read before the device is made. */
static std::string run(const std::string &op, const Flags &f, const std::vector<std::string> &command)
{
	const auto host = f.need("host");
	const auto tls = tlsOf(f);
	const auto port = f.num("port", tls.mode == bhf::ads::TlsConfig::Mode::NONE ? 48898 : 8016, 1, 65535);
	const auto target = f.netId("target-netid");
	const auto targetPort = static_cast<uint16_t>(f.num("target-port", 1, 65535));
	const auto local = f.netId("local-netid");
	const auto timeout = f.num("timeout-ms", 5000, 1, 600000);
	bhf::ads::GatewayConfig gateway(host + ":" + std::to_string(port));
	gateway.tls = tls;
	const bool secure = tls.mode != bhf::ads::TlsConfig::Mode::NONE;
	if (secure && (op == "identify" || op == "add-route"))
		throw Usage("no TLS on UDP");

	if (op == "tool") {
		const auto result = tool(f, command, gateway.host, tls, f.need("target-netid") + ":" + std::to_string(targetPort), f.need("local-netid"), timeout);
		if (result.compare(0, 13, "{\"exitCode\":0"))
			probe(host, port, timeout);
		return result;
	}
	// UDP: the port and the limit of 5 s are the library's.
	if (op == "identify") {
		AmsNetId id{};
		check(bhf::ads::GetRemoteAddress(host, id));
		std::string text;
		for (const auto b : id.b)
			text += (text.empty() ? "" : ".") + std::to_string(b);
		return "{\"netId\":" + quote(text) + ",\"name\":null,\"version\":null}";
	}
	if (op == "add-route") {
		check(bhf::ads::AddRemoteRoute(host, local, f.need("route-address"), f.need("route-name"), f.need("username"), f.need("password")));
		return "{}";
	}

	std::function<std::string(const AdsDevice &)> body;
	if (op == "device-info") {
		body = [](const AdsDevice &d) {
			const auto info = d.GetDeviceInfo();
			const std::string name(info.name, strnlen(info.name, sizeof(info.name)));
			return "{\"name\":" + quote(name) + ",\"version\":{\"major\":" + std::to_string(info.version.version) +
			       ",\"minor\":" + std::to_string(info.version.revision) +
			       ",\"build\":" + std::to_string(info.version.build) + "}}";
		};
	} else if (op == "state") {
		body = [](const AdsDevice &d) {
			const auto s = d.GetState();
			return "{\"adsState\":" + std::to_string(s.ads) + ",\"deviceState\":" + std::to_string(s.device) + "}";
		};
	} else if (op == "read") {
		const auto symbol = f.need("symbol");
		const auto length = f.num("length", 1, 1 << 20);
		body = [=](const AdsDevice &d) {
			const auto handle = d.GetHandle(symbol);
			return "{\"data\":" + quote(hex(read(d, ADSIGRP_SYM_VALBYHND, *handle, length))) + "}";
		};
	} else if (op == "write") {
		const auto symbol = f.need("symbol");
		const auto data = f.data();
		body = [=](const AdsDevice &d) {
			const auto handle = d.GetHandle(symbol);
			check(d.WriteReqEx(ADSIGRP_SYM_VALBYHND, *handle, data.size(), data.data()));
			return std::string("{}");
		};
	} else if (op == "read-raw") {
		const auto group = f.num("index-group"), offset = f.num("index-offset"), length = f.num("length", 1, 1 << 20);
		body = [=](const AdsDevice &d) { return "{\"data\":" + quote(hex(read(d, group, offset, length))) + "}"; };
	} else if (op == "write-raw") {
		const auto group = f.num("index-group"), offset = f.num("index-offset");
		const auto data = f.data();
		body = [=](const AdsDevice &d) {
			check(d.WriteReqEx(group, offset, data.size(), data.data()));
			return std::string("{}");
		};
	} else if (op == "symbols") {
		body = [=](const AdsDevice &) {
			const bhf::ads::SymbolAccess access(gateway, target, targetPort);
			std::string out;
			for (const auto &entry : access.FetchSymbolEntries())
				out += (out.empty() ? "" : ",") + entryJson(entry.second);
			return "{\"symbols\":[" + out + "]}";
		};
	} else if (op == "read-value") {
		const auto symbol = f.need("symbol");
		body = [=](const AdsDevice &) {
			const bhf::ads::SymbolAccess access(gateway, target, targetPort);
			std::ostringstream text;
			// All digits of an LREAL; the library leaves them to the stream.
			text << std::setprecision(17);
			check(access.Read(symbol, text));
			return "{\"value\":" + valueJson(text.str(), access.FetchSymbolEntries().at(symbol)) + "}";
		};
	} else if (op == "write-value") {
		const auto symbol = f.need("symbol"), value = plain(f.need("value"));
		body = [=](const AdsDevice &) {
			check(bhf::ads::SymbolAccess(gateway, target, targetPort).Write(symbol, value));
			return std::string("{}");
		};
	} else if (op == "write-control") {
		const auto state = f.num("ads-state", 0, 65535), deviceState = f.num("device-state", 0, 65535);
		const auto data = f.values.count("data") ? f.data() : Bytes();
		body = [=](const AdsDevice &d) {
			check(AdsSyncWriteControlReqEx(d.GetLocalPort(), &d.m_Addr, state, deviceState, data.size(), data.data()));
			return std::string("{}");
		};
	} else if (op == "read-write" || op == "read-by-name") {
		const bool name = op == "read-by-name";
		const auto group = name ? ADSIGRP_SYM_VALBYNAME : f.num("index-group"), offset = name ? 0 : f.num("index-offset");
		const auto length = f.num("length", 1, 1 << 20);
		const auto symbol = name ? f.need("symbol") : "";
		const auto data = name ? Bytes(symbol.begin(), symbol.end()) : f.data();
		body = [=](const AdsDevice &d) {
			Bytes answer(length);
			uint32_t n = 0;
			check(d.ReadWriteReqEx2(group, offset, length, answer.data(), data.size(), data.data(), &n));
			answer.resize(n);
			return "{\"data\":" + quote(hex(answer)) + "}";
		};
	} else if (op == "symbol-info") {
		const auto symbol = f.need("symbol");
		body = [=](const AdsDevice &d) { return entryJson(symbolInfo(d, symbol)); };
	} else if (op == "symbol-version") {
		body = [](const AdsDevice &d) {
			return "{\"version\":" + std::to_string(read(d, ADSIGRP_SYM_VERSION, 0, 1).at(0)) + "}";
		};
	} else if (op == "subscribe") {
		const auto symbol = f.need("symbol"), mode = f.need("mode");
		if (mode != "cyclic" && mode != "on-change")
			throw Usage("--mode is not cyclic or on-change");
		const auto cycle = f.ticks("cycle-ms"), delay = f.ticks("max-delay-ms"), count = f.num("count", 1, 1000);
		std::vector<Bytes> writes;
		if (f.values.count("writes"))
			for (const auto &w : split(f.need("writes"), ','))
				writes.push_back(bytes("--writes", w));
		if (writes.size() >= count)
			throw Usage("--count must be more than the values of --writes");
		body = [=](const AdsDevice &d) {
			const auto handle = d.GetHandle(symbol);
			const uint32_t transmission = mode == "cyclic" ? ADSTRANS_SERVERCYCLE : ADSTRANS_SERVERONCHA;
			const AdsNotificationAttrib attributes{ symbolInfo(d, symbol).header.size, transmission, delay, { cycle } };
			std::string out;
			{
				const AdsNotification notification(d, symbol, attributes, &onNotification, 0);
				waitForSample(1, timeout);
				for (const auto &data : writes) {
					size_t next;
					{
						const std::lock_guard<std::mutex> lock(samplesMutex);
						next = samples.size() + 1;
					}
					check(d.WriteReqEx(ADSIGRP_SYM_VALBYHND, *handle, data.size(), data.data()));
					waitForSample(next, timeout);
				}
				for (size_t n = 1; n <= count; n++)
					waitForSample(n, timeout);
			}
			const std::lock_guard<std::mutex> lock(samplesMutex);
			for (size_t i = 0; i < count; i++)
				out += std::string(i ? "," : "") + "{\"data\":" + quote(hex(samples[i].data)) +
				       ",\"timestamp\":" + quote(iso(samples[i].stamp)) + "}";
			return "{\"samples\":[" + out + "]}";
		};
	} else if (op == "file-read") {
		// The flags of the file operations are those of the library's AdsTool.
		const auto path = f.need("path");
		body = [=](const AdsDevice &d) {
			const AdsFile file(d, path, bhf::ads::READ | bhf::ads::BINARY | bhf::ads::ENSURE_DIR);
			Bytes all, part(1 << 16);
			for (uint32_t n = 1; n;) {
				file.Read(part.size(), part.data(), n);
				all.insert(all.end(), part.begin(), part.begin() + n);
			}
			return "{\"data\":" + quote(hex(all)) + "}";
		};
	} else if (op == "file-write" || op == "file-append") {
		const uint32_t mode = op == "file-write" ? bhf::ads::WRITE : bhf::ads::APPEND;
		const auto path = f.need("path");
		const auto data = f.data();
		body = [=](const AdsDevice &d) {
			const AdsFile file(d, path, mode | bhf::ads::BINARY | bhf::ads::PLUS | bhf::ads::ENSURE_DIR);
			file.Write(data.size(), data.data());
			return std::string("{}");
		};
	} else if (op == "file-rename") {
		const auto path = f.need("path"), to = f.need("to");
		const uint32_t replace = f.values.count("overwrite") && f.num("overwrite", 0, 1) ? uint32_t(bhf::ads::OVERWRITE) : 0;
		body = [=](const AdsDevice &d) {
			AdsFile::Rename(d, path, to, 1U << 16 | bhf::ads::ENABLE_DIR | replace);
			return std::string("{}");
		};
	} else if (op == "file-delete") {
		const auto path = f.need("path");
		body = [=](const AdsDevice &d) {
			AdsFile::Delete(d, path, bhf::ads::READ | bhf::ads::ENABLE_DIR);
			return std::string("{}");
		};
	} else if (op == "file-list") {
		const auto path = f.need("path");
		body = [=](const AdsDevice &d) {
			// One path on each line, the directory itself first; no sizes.
			std::stringstream lines;
			check(AdsFile::Find(d, path, 1, lines));
			std::string line, out;
			std::getline(lines, line);
			while (std::getline(lines, line))
				out += std::string(out.empty() ? "" : ",") + "{\"name\":" + quote(utf8(line.substr(path.size() + 1))) + ",\"size\":null}";
			return "{\"files\":[" + out + "]}";
		};
	} else {
		const auto symbol = f.need("symbol");
		const auto data = f.data();
		body = [=](const AdsDevice &d) {
			const auto handle = d.GetHandle(symbol);
			// Times are in units of 100 ns: at once, checked every 50 ms.
			const AdsNotificationAttrib attributes{ static_cast<uint32_t>(data.size()), ADSTRANS_SERVERONCHA, 0, { 500000 } };
			const auto notification = d.GetHandle(ADSIGRP_SYM_VALBYHND, *handle, attributes, &onNotification, 0);
			waitForSample(1, timeout);
			check(d.WriteReqEx(ADSIGRP_SYM_VALBYHND, *handle, data.size(), data.data()));
			waitForSample(2, timeout);
			const std::lock_guard<std::mutex> lock(samplesMutex);
			std::string out;
			for (const auto &s : samples)
				out += (out.empty() ? "" : ",") + quote(hex(s.data));
			return "{\"samples\":[" + out + "]}";
		};
	}

	bhf::ads::SetLocalAddress(local);
	std::unique_ptr<const AdsDevice> device;
	try {
		device.reset(new AdsDevice(gateway, target, targetPort));
	} catch (const std::exception &) {
		probe(host, port, timeout);
		throw;
	}
	device->SetTimeout(timeout);
	return body(*device);
}

static int fail(const std::string &op, int exit, const char *code, long adsError, const std::string &message)
{
	std::cout << "{\"schemaVersion\":\"1.0\",\"adapter\":\"adslib\",\"operation\":" << quote(op)
		  << ",\"ok\":false,\"result\":null,\"error\":{\"code\":\"" << code
		  << "\",\"adsError\":" << (adsError ? std::to_string(adsError) : "null") << ",\"message\":" << quote(message) << "}}\n";
	return exit;
}

static int client(int argc, char **argv)
{
	const std::string op = argc ? argv[0] : "";
	bool known = false;
	for (const auto o : OPERATIONS)
		known = known || op == o;
	if (const auto it = UNSUPPORTED.find(op); it != UNSUPPORTED.end())
		return fail(op, 3, "unsupported", 0, it->second);
	if (!known)
		throw Usage("unknown operation " + op);

	std::set<std::string> flags{ "host", "port", "target-netid", "target-port", "local-netid", "timeout-ms", "tls-cert", "tls-ca", "tls-fingerprint", "tls-user", "tls-password" };
	static const std::map<std::string, std::set<std::string>> OWN = {
		{ "read", { "symbol", "length" } },
		{ "write", { "symbol", "data" } },
		{ "notify", { "symbol", "data" } },
		{ "read-raw", { "index-group", "index-offset", "length" } },
		{ "write-raw", { "index-group", "index-offset", "data" } },
		{ "add-route", { "route-name", "route-address", "username", "password" } },
		{ "read-value", { "symbol" } },
		{ "write-value", { "symbol", "value" } },
		{ "write-control", { "ads-state", "device-state", "data" } },
		{ "read-write", { "index-group", "index-offset", "length", "data" } },
		{ "read-by-name", { "symbol", "length" } },
		{ "symbol-info", { "symbol" } },
		{ "subscribe", { "symbol", "mode", "cycle-ms", "max-delay-ms", "count", "writes" } },
		{ "file-read", { "path" } },
		{ "file-write", { "path", "data" } },
		{ "file-append", { "path", "data" } },
		{ "file-rename", { "path", "to", "overwrite" } },
		{ "file-delete", { "path" } },
		{ "file-list", { "path" } },
		{ "tool", { "data" } },
	};
	if (const auto it = OWN.find(op); it != OWN.end())
		flags.insert(it->second.begin(), it->second.end());
	// What is behind -- is for adstool.
	std::vector<std::string> command;
	for (int i = 1; op == "tool" && i < argc; i += 2) {
		if (std::string(argv[i]) == "--") {
			command.assign(argv + i + 1, argv + argc);
			argc = i;
		}
	}
	try {
		const auto result = run(op, Flags(argc - 1, argv + 1, flags), command);
		std::cout << "{\"schemaVersion\":\"1.0\",\"adapter\":\"adslib\",\"operation\":" << quote(op) << ",\"ok\":true,\"result\":" << result
			  << ",\"error\":null}\n";
		return 0;
	} catch (const Usage &) {
		throw;
	} catch (const Unsupported &e) {
		return fail(op, 3, "unsupported", 0, e.what());
	} catch (const ConnectFailed &e) {
		return fail(op, 6, "connect-failed", 0, e.what());
	} catch (const Timeout &e) {
		return fail(op, 4, "timeout", 0, e.what());
	} catch (const Socket::TimeoutEx &e) {
		return fail(op, 4, "timeout", 0, e.what());
	} catch (const AdsException &e) {
		if (e.errorCode == ADSERR_CLIENT_SYNCTIMEOUT)
			return fail(op, 4, "timeout", 0, e.what());
		return fail(op, 1, "ads-error", e.errorCode, e.what());
	} catch (const std::exception &e) {
		return fail(op, 5, "protocol-error", 0, e.what());
	}
}

/** In target.cpp. */
int tlsTarget(uint16_t port, bool tls13, uint8_t error, bool allowed);

static int run(int argc, char **argv)
{
	const std::string command = argc > 1 ? argv[1] : "print-capabilities";
	if (command == "client")
		return client(argc - 2, argv + 2);
	if (command == "tls-target") {
		const Flags f(argc - 2, argv + 2, { "port", "tls-version", "error", "ams-allowed" });
		const auto version = f.has("tls-version") ? f.need("tls-version") : "1.2";
		if (version != "1.2" && version != "1.3")
			throw Usage("--tls-version is 1.2 or 1.3");
		return tlsTarget(static_cast<uint16_t>(f.num("port", 8016, 1, 65535)), version == "1.3", static_cast<uint8_t>(f.num("error", 0, 0, 255)),
				 f.num("ams-allowed", 1, 0, 1));
	}
	if (command == "server") {
		std::cerr << "unsupported: AdsLib has no server\n";
		return 3;
	}
	if (command == "print-fixture") {
		const std::string name = argc > 2 ? argv[2] : "baseline";
		std::ifstream in("/fixtures/" + name + "/fixture.json", std::ios::binary);
		if (!in) {
			std::cerr << "no such fixture\n";
			return 1;
		}
		std::cout << in.rdbuf();
		return 0;
	}
	if (command == "version") {
		std::cout << "adslib " ADAPTER_VERSION " (AdsLib " UPSTREAM_VERSION ")\n";
		return 0;
	}
	if (command == "print-capabilities") {
		std::cout << "{\"schemaVersion\":\"1.0\",\"adapter\":\"adslib\",\"adapterVersion\":\"" ADAPTER_VERSION
			     "\",\"protocol\":\"ads\",\"upstream\":{\"name\":\"Beckhoff AdsLib\",\"version\":\"" UPSTREAM_VERSION
			     "\",\"revision\":\"" UPSTREAM_REVISION "\",\"license\":\"MIT\",\"independentEngine\":true},"
			     "\"roles\":{\"server\":false,\"client\":true},\"clientOperations\":[";
		const char *comma = "";
		for (const auto o : OPERATIONS) {
			std::cout << comma << quote(o);
			comma = ",";
		}
		std::cout << "],\"secureAds\":{\"client\":[\"shared-ca\",\"fingerprint\"],\"testTarget\":[\"fingerprint\"],\"login\":[\"client\"]}}\n";
		return 0;
	}
	throw Usage("unknown command " + command);
}

int main(int argc, char **argv)
{
	// The library logs to stdout or stderr depending on the level: silence it.
	Logger::logLevel = 4;
	try {
		return run(argc, argv);
	} catch (const Usage &e) {
		std::cerr << "usage: " << e.what() << "\n";
		return 2;
	}
}
