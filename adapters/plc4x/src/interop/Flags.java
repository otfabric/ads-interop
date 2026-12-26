// SPDX-License-Identifier: MIT
package interop;

import com.google.gson.JsonElement;
import com.google.gson.JsonParseException;
import com.google.gson.JsonParser;
import com.google.gson.Strictness;
import com.google.gson.stream.JsonReader;
import com.google.gson.stream.JsonToken;
import java.io.IOException;
import java.io.StringReader;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;

/** The flags of a client operation. Every problem is a usage error. */
final class Flags {

    static final class Usage extends RuntimeException {
        Usage(String message) {
            super(message);
        }
    }

    /** An item of a sum command; length and data are there when the operation has them. */
    record Item(long group, long offset, int length, byte[] data) { }

    static final long U32 = 0xFFFFFFFFL;
    static final int MAX_LENGTH = 1 << 20;

    private final Map<String, String> values = new HashMap<>();

    Flags(List<String> args, List<String> known) {
        for (int i = 0; i < args.size(); i += 2) {
            String flag = args.get(i);
            if (!flag.startsWith("--") || !known.contains(flag.substring(2))) {
                throw new Usage("unknown flag " + flag);
            }
            if (i + 1 == args.size()) {
                throw new Usage(flag + " needs a value");
            }
            values.put(flag.substring(2), args.get(i + 1));
        }
    }

    boolean has(String name) {
        return values.containsKey(name);
    }

    String text(String name) {
        String value = values.get(name);
        if (value == null) {
            throw new Usage("--" + name + " is required");
        }
        return value;
    }

    long number(String name, long min, long max) {
        return number(name, text(name), min, max);
    }

    long number(String name, long min, long max, long fallback) {
        return has(name) ? number(name, min, max) : fallback;
    }

    private static long number(String name, String s, long min, long max) {
        if (s.matches("[0-9]{1,18}")) {
            long n = Long.parseLong(s);
            if (n >= min && n <= max) {
                return n;
            }
        }
        throw new Usage("--" + name + ": " + s + " is not a number from " + min + " to " + max);
    }

    private static byte[] hex(String name, String s) {
        if (!s.matches("([0-9a-fA-F]{2})+")) {
            throw new Usage("--" + name + ": " + s + " is not hex");
        }
        return HexFormat.of().parseHex(s);
    }

    byte[] data(String name) {
        return hex(name, text(name));
    }

    List<byte[]> dataList(String name) {
        return Arrays.stream(text(name).split(",", -1)).map(s -> hex(name, s)).toList();
    }

    short[] netId(String name) {
        String[] parts = text(name).split("\\.", -1);
        if (parts.length != 6) {
            throw new Usage("--" + name + " is not an AMS NetID");
        }
        short[] id = new short[6];
        for (int i = 0; i < 6; i++) {
            id[i] = (short) number(name, parts[i], 0, 255);
        }
        return id;
    }

    JsonElement json(String name) {
        try {
            JsonReader reader = new JsonReader(new StringReader(text(name)));
            reader.setStrictness(Strictness.STRICT);
            JsonElement value = JsonParser.parseReader(reader);
            if (reader.peek() != JsonToken.END_DOCUMENT) {
                throw new Usage("--" + name + " has more than one JSON value");
            }
            return value;
        } catch (IOException | JsonParseException e) {
            throw new Usage("--" + name + " is not JSON");
        }
    }

    /** The items of a sum command: GROUP:OFFSET, then what the operation takes. */
    List<Item> items(boolean length, boolean data) {
        List<Item> items = new ArrayList<>();
        for (String item : text("items").split(",", -1)) {
            String[] p = item.split(":", -1);
            if (p.length != 2 + (length ? 1 : 0) + (data ? 1 : 0)) {
                throw new Usage("--items: " + item + " is not GROUP:OFFSET" + (length ? ":LENGTH" : "") + (data ? ":DATA" : ""));
            }
            items.add(new Item(number("items", p[0], 0, U32), number("items", p[1], 0, U32),
                length ? (int) number("items", p[2], 1, MAX_LENGTH) : 0, data ? hex("items", p[p.length - 1]) : null));
        }
        return items;
    }
}
