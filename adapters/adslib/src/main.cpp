// SPDX-License-Identifier: MIT
// ads-interop adapter for Beckhoff's AdsLib (C++): the client of
// docs/CONTAINER_CONTRACT.md. AdsLib has no server.
#include <AdsDevice.h>
#include <AdsException.h>
#include <AdsLib.h>
#include <Log.h>
#include <Sockets.h>
#include <SymbolAccess.h>

#include <chrono>
#include <condition_variable>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <functional>
#include <iostream>
#include <map>
#include <memory>
#include <mutex>
#include <set>
#include <sstream>
#include <vector>

#include <fcntl.h>
#include <netdb.h>
#include <poll.h>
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

static const char *const OPERATIONS[] = { "device-info", "state",     "read",    "write",
					  "read-raw",    "write-raw", "symbols", "notify",
					  "identify",    "add-route" };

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
		const auto s = need("data");
		if (s.empty() || s.size() % 2 || s.find_first_not_of("0123456789abcdefABCDEF") != std::string::npos)
			throw Usage("--data is not hex");
		Bytes out;
		for (size_t i = 0; i < s.size(); i += 2)
			out.push_back(static_cast<uint8_t>(std::stoul(s.substr(i, 2), nullptr, 16)));
		return out;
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

static std::mutex samplesMutex;
static std::condition_variable samplesArrived;
static std::vector<Bytes> samples;

static void onNotification(const AmsAddr *, const AdsNotificationHeader *header, uint32_t)
{
	const auto data = reinterpret_cast<const uint8_t *>(header + 1);
	const std::lock_guard<std::mutex> lock(samplesMutex);
	samples.emplace_back(data, data + header->cbSampleSize);
	samplesArrived.notify_all();
}

static void waitForSample(size_t count, uint32_t timeout)
{
	std::unique_lock<std::mutex> lock(samplesMutex);
	if (!samplesArrived.wait_for(lock, std::chrono::milliseconds(timeout), [&] { return samples.size() >= count; }))
		throw Timeout("notification " + std::to_string(count) + " did not arrive");
}

/** The JSON of "result". Every flag is read before the device is made. */
static std::string run(const std::string &op, const Flags &f)
{
	const auto host = f.need("host");
	const auto port = f.num("port", 48898, 1, 65535);
	const auto target = f.netId("target-netid");
	const auto targetPort = static_cast<uint16_t>(f.num("target-port", 1, 65535));
	const auto local = f.netId("local-netid");
	const auto timeout = f.num("timeout-ms", 5000, 1, 600000);
	const auto address = host + ":" + std::to_string(port);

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
			const bhf::ads::SymbolAccess access(address, target, targetPort);
			std::string out;
			for (const auto &entry : access.FetchSymbolEntries()) {
				const auto &s = entry.second;
				out += std::string(out.empty() ? "" : ",") + "{\"name\":" + quote(s.name) + ",\"type\":" + quote(s.typeName) +
				       ",\"size\":" + std::to_string(s.header.size) +
				       ",\"indexGroup\":" + std::to_string(s.header.iGroup) +
				       ",\"indexOffset\":" + std::to_string(s.header.iOffs) + "}";
			}
			return "{\"symbols\":[" + out + "]}";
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
				out += (out.empty() ? "" : ",") + quote(hex(s));
			return "{\"samples\":[" + out + "]}";
		};
	}

	bhf::ads::SetLocalAddress(local);
	std::unique_ptr<const AdsDevice> device;
	try {
		device.reset(new AdsDevice(address, target, targetPort));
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
	if (op == "sum-read" || op == "sum-write" || op == "sum-read-write" || op == "read-value" || op == "call")
		return fail(op, 3, "unsupported", 0, "AdsLib has no function for it");
	if (!known)
		throw Usage("unknown operation " + op);

	std::set<std::string> flags{ "host", "port", "target-netid", "target-port", "local-netid", "timeout-ms" };
	if (op == "read" || op == "write" || op == "notify")
		flags.insert("symbol");
	if (op == "read-raw" || op == "write-raw")
		flags.insert({ "index-group", "index-offset" });
	if (op == "read" || op == "read-raw")
		flags.insert("length");
	if (op == "write" || op == "write-raw" || op == "notify")
		flags.insert("data");
	if (op == "add-route")
		flags.insert({ "route-name", "route-address", "username", "password" });
	try {
		const auto result = run(op, Flags(argc - 1, argv + 1, flags));
		std::cout << "{\"schemaVersion\":\"1.0\",\"adapter\":\"adslib\",\"operation\":" << quote(op) << ",\"ok\":true,\"result\":" << result
			  << ",\"error\":null}\n";
		return 0;
	} catch (const Usage &) {
		throw;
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

static int run(int argc, char **argv)
{
	const std::string command = argc > 1 ? argv[1] : "print-capabilities";
	if (command == "client")
		return client(argc - 2, argv + 2);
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
		std::cout << "]}\n";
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
