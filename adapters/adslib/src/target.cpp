// SPDX-License-Identifier: MIT
//
// "ads-interop tls-target": the target for Secure ADS that Beckhoff wrote for
// the unit tests of AdsLib, FakeTarget. It answers READ_STATE and nothing else,
// takes one version of TLS, and trusts any certificate. The class is used as
// it is, from the sources of the pinned commit. Here is only what it lacks: it
// listens on loopback, for one connection, so this file forwards the bytes of
// each connection to a new one, and prints what it saw.

#define main adslib_unit_tests
#include "AdsLibUnitTest/main.cpp"
#undef main

#include <poll.h>
#include <unistd.h>

static void forward(const int a, const int b)
{
	pollfd fds[] = { { a, POLLIN, 0 }, { b, POLLIN, 0 } };
	char data[65536];
	while (poll(fds, 2, -1) > 0) {
		for (int i = 0; i < 2; ++i) {
			if (!fds[i].revents)
				continue;
			const auto n = recv(fds[i].fd, data, sizeof(data), 0);
			for (ssize_t done = 0; done < n;) {
				const auto sent = send(fds[1 - i].fd, data + done, static_cast<size_t>(n - done), MSG_NOSIGNAL);
				if (sent <= 0)
					return;
				done += sent;
			}
			if (n <= 0)
				return;
		}
	}
}

static std::string netId(const AmsNetId &id)
{
	std::string text;
	for (const auto b : id.b)
		text += (text.empty() ? "" : ".") + std::to_string(b);
	return text;
}

int tlsTarget(const uint16_t port, const bool tls13, const uint8_t error, const bool allowed)
{
	std::signal(SIGPIPE, SIG_IGN);
	// Where it may write: the certificate goes to a file too.
	if (chdir("/run/ads-interop")) {
		std::cerr << "/run/ads-interop is needed\n";
		return 1;
	}
	TestCertificate certificate("ads-interop");
	sockaddr_in addr{};
	addr.sin_family = AF_INET;
	addr.sin_port = htons(port);
	const int on = 1, listener = socket(AF_INET, SOCK_STREAM, 0);
	setsockopt(listener, SOL_SOCKET, SO_REUSEADDR, &on, sizeof(on));
	if (bind(listener, reinterpret_cast<sockaddr *>(&addr), sizeof(addr)) || listen(listener, 8)) {
		std::cerr << "cannot listen: " << strerror(errno) << "\n";
		return 1;
	}
	std::cout << "{\"event\":\"ready\",\"adapter\":\"adslib\",\"port\":" << port << ",\"netId\":\"10.20.30.40.1.1\",\"fingerprint\":\""
		  << certificate.fingerprint << "\"}" << std::endl;
	std::ofstream("ready").flush();
	for (;;) {
		const int client = accept(listener, nullptr, nullptr);
		if (client < 0)
			continue;
		FakeTarget::Config config;
		config.cert = &certificate;
		config.tlsVersion = tls13 ? TLS1_3_VERSION : TLS1_2_VERSION;
		config.connectInfoError = error;
		if (!allowed)
			config.connectInfoFlags = bhf::ads::TlsConnectInfo::FLAG_RESPONSE;
		FakeTarget target{ config };
		const int inner = socket(AF_INET, SOCK_STREAM, 0);
		sockaddr_in to{};
		to.sin_family = AF_INET;
		to.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
		to.sin_port = htons(static_cast<uint16_t>(std::stoi(target.address.substr(target.address.find(':') + 1))));
		if (!connect(inner, reinterpret_cast<sockaddr *>(&to), sizeof(to)))
			forward(client, inner);
		close(client);
		close(inner);
		target.Join();
		std::cout << "{\"event\":\"connection\",\"tlsVersion\":\"" << (target.tlsVersion == TLS1_3_VERSION ? "1.3" : target.tlsVersion == TLS1_2_VERSION ? "1.2" : "")
			  << "\",\"clientCertificate\":" << (target.clientCertificate ? "true" : "false")
			  << ",\"identified\":" << (target.connectInfoReceived ? "true" : "false") << ",\"flags\":" << target.connectInfoFlags
			  << ",\"netId\":\"" << netId(target.connectInfoNetId) << "\",\"source\":\"" << netId(target.amsSource)
			  << "\",\"requests\":" << target.requests << "}" << std::endl;
	}
}
