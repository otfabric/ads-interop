// SPDX-License-Identifier: MIT
package interop;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonNull;
import com.google.gson.JsonObject;
import java.io.FileDescriptor;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.PrintStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * ads-interop adapter for Apache PLC4X (Java): the client of
 * docs/CONTAINER_CONTRACT.md. The library has no server.
 */
public final class Main {

    private static final String ADAPTER = "plc4x";
    private static final PrintStream OUT = new PrintStream(new FileOutputStream(FileDescriptor.out), true, StandardCharsets.UTF_8);

    private static final List<String> COMMON = List.of("host", "port", "target-netid", "target-port", "local-netid", "timeout-ms");
    /** The operations and their flags, in the order of the capabilities. */
    private static final Map<String, List<String>> OPERATIONS = new LinkedHashMap<>();
    /** What the contract has and this adapter has not. */
    private static final List<String> UNSUPPORTED = List.of("call", "sum-read-write", "sum-handles", "sum-read-ex", "sum-read-ex2", "sum-notify",
        "file-read", "file-write", "file-delete", "file-list", "file-append", "file-rename", "system-state", "tool", "log-messages", "switch-route");

    static {
        // The driver.
        OPERATIONS.put("read-value", List.of("symbol"));
        OPERATIONS.put("write-value", List.of("symbol", "value"));
        OPERATIONS.put("symbols", List.of());
        OPERATIONS.put("notify", List.of("symbol", "data"));
        OPERATIONS.put("subscribe", List.of("symbol", "mode", "cycle-ms", "max-delay-ms", "count", "writes"));
        OPERATIONS.put("sum-read", List.of("items"));
        OPERATIONS.put("sum-write", List.of("items"));
        // The codec and the message classes: Codec.java and Udp.java.
        OPERATIONS.put("device-info", List.of());
        OPERATIONS.put("state", List.of());
        OPERATIONS.put("write-control", List.of("ads-state", "device-state", "data"));
        OPERATIONS.put("read", List.of("symbol", "length"));
        OPERATIONS.put("write", List.of("symbol", "data"));
        OPERATIONS.put("read-raw", List.of("index-group", "index-offset", "length"));
        OPERATIONS.put("write-raw", List.of("index-group", "index-offset", "data"));
        OPERATIONS.put("read-write", List.of("index-group", "index-offset", "length", "data"));
        OPERATIONS.put("read-by-name", List.of("symbol", "length"));
        OPERATIONS.put("symbol-info", List.of("symbol"));
        OPERATIONS.put("symbol-version", List.of());
        OPERATIONS.put("types", List.of());
        OPERATIONS.put("identify", List.of());
        OPERATIONS.put("add-route", List.of("route-name", "route-address", "username", "password"));
    }

    private interface Operation {
        JsonObject run(Address address) throws Exception;
    }

    private interface WithCodec {
        JsonObject run(Codec codec) throws Exception;
    }

    private interface WithDriver {
        JsonObject run(Driver driver) throws Exception;
    }

    private static Operation codec(WithCodec operation) {
        return address -> {
            try (Codec codec = new Codec(address)) {
                return operation.run(codec);
            }
        };
    }

    private static Operation driver(boolean tables, WithDriver operation) {
        return address -> {
            try (Driver driver = new Driver(address, tables)) {
                return operation.run(driver);
            }
        };
    }

    private static JsonObject samples(List<Driver.Sample> samples, boolean stamped) {
        JsonArray list = new JsonArray();
        for (Driver.Sample s : samples) {
            if (stamped) {
                JsonObject sample = new JsonObject();
                sample.addProperty("data", s.data());
                sample.addProperty("timestamp", s.time().toString());
                list.add(sample);
            } else {
                list.add(s.data());
            }
        }
        JsonObject result = new JsonObject();
        result.add("samples", list);
        return result;
    }

    /** Reads every flag of the operation before anything is sent. */
    private static Operation parse(String name, Flags f) {
        switch (name) {
            case "read-value": {
                String symbol = f.text("symbol");
                return driver(true, d -> d.readValue(symbol));
            }
            case "write-value": {
                String symbol = f.text("symbol");
                JsonElement value = f.json("value");
                return driver(true, d -> d.writeValue(symbol, value));
            }
            case "symbols":
                return driver(true, Driver::symbols);
            case "notify": {
                String symbol = f.text("symbol");
                byte[] data = f.data("data");
                return driver(true, d -> samples(d.subscribe(symbol, true, 50, 2, List.of(data)), false));
            }
            case "subscribe": {
                String symbol = f.text("symbol");
                String mode = f.text("mode");
                if (!mode.equals("on-change") && !mode.equals("cyclic")) {
                    throw new Flags.Usage("--mode is not on-change or cyclic");
                }
                int cycle = (int) f.number("cycle-ms", 0, 3_600_000);
                long delay = f.number("max-delay-ms", 0, 3_600_000);
                List<byte[]> writes = f.has("writes") ? f.dataList("writes") : List.of();
                int count = (int) f.number("count", 1, 10_000);
                if (count <= writes.size()) {
                    throw new Flags.Usage("--count has to be more than the writes");
                }
                // An address of the driver, such as 16416/24:INT, needs no tables. With
                // them it connects to no server here, see docs/CAPABILITIES.md.
                return driver(!symbol.matches("[0-9]+/[0-9]+:[A-Z]+"), d -> {
                    if (delay != 0) {
                        throw Failure.protocol("the driver has no maximum delay but 0");
                    }
                    return samples(d.subscribe(symbol, mode.equals("on-change"), cycle, count, writes), true);
                });
            }
            case "sum-read": {
                List<Flags.Item> items = f.items(true, false);
                return driver(false, d -> d.sumRead(items));
            }
            case "sum-write": {
                List<Flags.Item> items = f.items(false, true);
                return driver(false, d -> d.sumWrite(items));
            }
            case "device-info":
                return codec(Codec::deviceInfo);
            case "state":
                return codec(Codec::state);
            case "write-control": {
                int ads = (int) f.number("ads-state", 0, 0xFFFF);
                int device = (int) f.number("device-state", 0, 0xFFFF);
                byte[] data = f.has("data") ? f.data("data") : new byte[0];
                return codec(c -> c.writeControl(ads, device, data));
            }
            case "read": {
                String symbol = f.text("symbol");
                long length = f.number("length", 1, Flags.MAX_LENGTH);
                return codec(c -> c.readByHandle(symbol, length));
            }
            case "write": {
                String symbol = f.text("symbol");
                byte[] data = f.data("data");
                return codec(c -> c.writeByHandle(symbol, data));
            }
            case "read-raw": {
                long group = f.number("index-group", 0, Flags.U32);
                long offset = f.number("index-offset", 0, Flags.U32);
                long length = f.number("length", 1, Flags.MAX_LENGTH);
                return codec(c -> c.readRaw(group, offset, length));
            }
            case "write-raw": {
                long group = f.number("index-group", 0, Flags.U32);
                long offset = f.number("index-offset", 0, Flags.U32);
                byte[] data = f.data("data");
                return codec(c -> c.writeRaw(group, offset, data));
            }
            case "read-write": {
                long group = f.number("index-group", 0, Flags.U32);
                long offset = f.number("index-offset", 0, Flags.U32);
                long length = f.number("length", 0, Flags.MAX_LENGTH);
                byte[] data = f.data("data");
                return codec(c -> c.readWriteRaw(group, offset, length, data));
            }
            case "read-by-name": {
                String symbol = f.text("symbol");
                long length = f.number("length", 1, Flags.MAX_LENGTH);
                return codec(c -> c.readByName(symbol, length));
            }
            case "symbol-info": {
                String symbol = f.text("symbol");
                return codec(c -> c.symbolInfo(symbol));
            }
            case "symbol-version":
                return codec(Codec::symbolVersion);
            case "types":
                return codec(Codec::types);
            case "identify":
                return Udp::identify;
            case "add-route": {
                String route = f.text("route-name");
                String client = f.text("route-address");
                String user = f.text("username");
                String password = f.text("password");
                return a -> Udp.addRoute(a, route, client, user, password);
            }
            default:
                throw new IllegalStateException(name);
        }
    }

    private static final Map<String, Integer> EXIT = Map.of("ads-error", 1, "unsupported", 3, "timeout", 4,
        "protocol-error", 5, "connect-failed", 6);

    private static int fail(String operation, String code, Long adsError, String message) {
        JsonObject error = new JsonObject();
        error.addProperty("code", code);
        error.addProperty("adsError", adsError);
        error.addProperty("message", message);
        print(operation, null, error);
        return EXIT.get(code);
    }

    private static void print(String operation, JsonObject result, JsonObject error) {
        JsonObject document = new JsonObject();
        document.addProperty("schemaVersion", "1.0");
        document.addProperty("adapter", ADAPTER);
        document.addProperty("operation", operation);
        document.addProperty("ok", error == null);
        document.add("result", result == null ? JsonNull.INSTANCE : result);
        document.add("error", error == null ? JsonNull.INSTANCE : error);
        OUT.println(document);
    }

    private static int client(List<String> args) {
        String name = args.isEmpty() ? "" : args.get(0);
        if (UNSUPPORTED.contains(name)) {
            return fail(name, "unsupported", null, "the library has no function and no message classes for it");
        }
        if (!OPERATIONS.containsKey(name)) {
            throw new Flags.Usage("unknown operation " + name);
        }
        List<String> known = new ArrayList<>(COMMON);
        known.addAll(OPERATIONS.get(name));
        Flags f = new Flags(args.subList(1, args.size()), known);
        Address address = new Address(f.text("host"), (int) f.number("port", 1, 65535, 48898), f.netId("target-netid"),
            (int) f.number("target-port", 1, 65535), f.netId("local-netid"), (int) f.number("timeout-ms", 1, 600_000, 5000));
        Operation operation = parse(name, f);
        try {
            print(name, operation.run(address), null);
            return 0;
        } catch (Failure e) {
            return fail(name, e.code, e.adsError, e.getMessage());
        } catch (Exception e) {
            return fail(name, "protocol-error", null, Failure.reasons(e));
        }
    }

    private static JsonObject capabilities() {
        JsonObject upstream = new JsonObject();
        upstream.addProperty("name", "Apache PLC4X");
        upstream.addProperty("version", System.getenv("UPSTREAM_VERSION"));
        if (!System.getenv().getOrDefault("UPSTREAM_REVISION", "").isEmpty()) {
            upstream.addProperty("revision", System.getenv("UPSTREAM_REVISION"));
        }
        upstream.addProperty("license", "Apache-2.0");
        upstream.addProperty("independentEngine", true);
        JsonObject roles = new JsonObject();
        roles.addProperty("server", false);
        roles.addProperty("client", true);
        JsonArray operations = new JsonArray();
        OPERATIONS.keySet().forEach(operations::add);
        JsonObject document = new JsonObject();
        document.addProperty("schemaVersion", "1.0");
        document.addProperty("adapter", ADAPTER);
        document.addProperty("adapterVersion", System.getenv("ADAPTER_VERSION"));
        document.addProperty("protocol", "ads");
        document.add("upstream", upstream);
        document.add("roles", roles);
        document.add("clientOperations", operations);
        return document;
    }

    private static int run(List<String> args) {
        switch (args.isEmpty() ? "print-capabilities" : args.get(0)) {
            case "client":
                return client(args.subList(1, args.size()));
            case "server":
                System.err.println("unsupported: PLC4X has no ADS server");
                return 3;
            case "print-capabilities":
                OUT.println(capabilities());
                return 0;
            case "print-fixture":
                String name = args.size() > 1 ? args.get(1) : "baseline";
                try {
                    if (name.matches("[a-z0-9-]+")) {
                        OUT.write(Files.readAllBytes(Path.of("/fixtures", name, "fixture.json")));
                        OUT.flush();
                        return 0;
                    }
                } catch (IOException e) {
                    // as for a name that no fixture can have
                }
                System.err.println("no such fixture");
                return 1;
            case "version":
                OUT.println(ADAPTER + " " + System.getenv("ADAPTER_VERSION") + " (Apache PLC4X " + System.getenv("UPSTREAM_VERSION") + ")");
                return 0;
            default:
                throw new Flags.Usage("unknown command " + args.get(0));
        }
    }

    public static void main(String[] args) {
        int status;
        try {
            status = run(Arrays.asList(args));
        } catch (Flags.Usage e) {
            System.err.println("usage: " + e.getMessage());
            status = 2;
        }
        System.exit(status); // the library's threads would keep the process
    }
}
