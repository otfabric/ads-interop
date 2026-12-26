// SPDX-License-Identifier: MIT
package interop;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonNull;
import com.google.gson.JsonObject;
import com.google.gson.JsonPrimitive;
import java.math.BigInteger;
import java.net.SocketException;
import java.net.SocketTimeoutException;
import java.net.UnknownHostException;
import java.time.Duration;
import java.time.Instant;
import java.time.LocalDateTime;
import java.time.LocalTime;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.BlockingQueue;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import org.apache.plc4x.java.DefaultPlcDriverManager;
import org.apache.plc4x.java.ads.readwrite.DataItem;
import org.apache.plc4x.java.ads.tag.SymbolicAdsTag;
import org.apache.plc4x.java.api.PlcConnection;
import org.apache.plc4x.java.api.exceptions.PlcConnectionException;
import org.apache.plc4x.java.api.messages.PlcBrowseItem;
import org.apache.plc4x.java.api.messages.PlcBrowseResponse;
import org.apache.plc4x.java.api.messages.PlcReadRequest;
import org.apache.plc4x.java.api.messages.PlcReadResponse;
import org.apache.plc4x.java.api.messages.PlcSubscriptionEvent;
import org.apache.plc4x.java.api.messages.PlcSubscriptionRequest;
import org.apache.plc4x.java.api.messages.PlcWriteRequest;
import org.apache.plc4x.java.api.messages.PlcWriteResponse;
import org.apache.plc4x.java.api.model.PlcSubscriptionHandle;
import org.apache.plc4x.java.api.types.PlcResponseCode;
import org.apache.plc4x.java.api.types.PlcValueType;
import org.apache.plc4x.java.api.value.PlcValue;
import org.apache.plc4x.java.spi.buffers.api.WithOption;
import org.apache.plc4x.java.spi.buffers.api.exceptions.BufferException;
import org.apache.plc4x.java.spi.buffers.bytebased.ReadBufferByteBased;
import org.apache.plc4x.java.spi.buffers.bytebased.WithByteBasedOption;
import org.apache.plc4x.java.spi.buffers.bytebased.WriteBufferByteBased;
import org.apache.plc4x.java.spi.values.DefaultPlcValueHandler;
import org.apache.plc4x.java.spi.values.PlcDATE;
import org.apache.plc4x.java.spi.values.PlcDATE_AND_TIME;
import org.apache.plc4x.java.spi.values.PlcLDATE;
import org.apache.plc4x.java.spi.values.PlcLDATE_AND_TIME;
import org.apache.plc4x.java.spi.values.PlcLTIME;
import org.apache.plc4x.java.spi.values.PlcLTIME_OF_DAY;
import org.apache.plc4x.java.spi.values.PlcList;
import org.apache.plc4x.java.spi.values.PlcStruct;
import org.apache.plc4x.java.spi.values.PlcTIME;
import org.apache.plc4x.java.spi.values.PlcTIME_OF_DAY;

/**
 * The operations that the ADS driver of PLC4X has, through its public API.
 *
 * The driver answers with a PlcResponseCode and keeps the ADS error number to
 * itself, so a refusal is a protocol-error here and never an ads-error.
 */
final class Driver implements AutoCloseable {

    /** The default of 81920 makes the driver skip a larger answer, such as the tables of a real program. */
    static final int RECEIVE_BUFFER = 16 << 20;

    private static final String TAG = "v";

    private final PlcConnection connection;
    private final int timeoutMs;

    /** With tables, the driver loads symbols and types on connecting. Without, it sends nothing and knows no names. */
    Driver(Address a, boolean tables) throws Failure {
        timeoutMs = a.timeoutMs();
        String url = "ads:tcp://" + a.host() + ":" + a.port()
            + "?target-ams-net-id=" + Address.text(a.target()) + "&target-ams-port=" + a.targetPort()
            + "&source-ams-net-id=" + Address.text(a.local()) + "&source-ams-port=" + Address.LOCAL_PORT
            + "&request-timeout-ms=" + timeoutMs + "&load-symbol-and-data-type-tables=" + tables
            + "&tcp.connect-timeout-ms=" + timeoutMs + "&tcp.receive-buffer-size=" + RECEIVE_BUFFER;
        try {
            connection = new DefaultPlcDriverManager().getConnection(url);
        } catch (PlcConnectionException e) {
            if (Failure.causedBy(e, TimeoutException.class)) {
                throw Failure.timeout(Failure.reasons(e));
            }
            if (Failure.causedBy(e, SocketException.class) || Failure.causedBy(e, SocketTimeoutException.class)
                || Failure.causedBy(e, UnknownHostException.class)) {
                throw Failure.connect(e);
            }
            throw Failure.protocol(Failure.reasons(e), e);
        }
    }

    @Override
    public void close() throws Exception {
        connection.close();
    }

    private <T> T wait(CompletableFuture<T> future) throws Failure {
        try {
            return future.get(timeoutMs, TimeUnit.MILLISECONDS);
        } catch (TimeoutException e) {
            throw Failure.timeout("no answer");
        } catch (ExecutionException e) {
            if (Failure.causedBy(e, TimeoutException.class)) {
                throw Failure.timeout(Failure.reasons(e.getCause()));
            }
            throw Failure.protocol(Failure.reasons(e.getCause()), e);
        } catch (InterruptedException e) {
            throw Failure.protocol("interrupted", e);
        }
    }

    private static void check(String name, PlcResponseCode code) throws Failure {
        if (code != PlcResponseCode.OK) {
            throw Failure.protocol("the driver answers " + code + " for " + name + ", without an ADS error number");
        }
    }

    // ---- values ----

    JsonObject readValue(String symbol) throws Failure {
        PlcReadResponse response = wait(connection.readRequestBuilder().addTagAddress(TAG, symbol).build()
            .execute().thenApply(r -> (PlcReadResponse) r));
        check(symbol, response.getResponseCode(TAG));
        JsonObject result = new JsonObject();
        result.add("value", json(response.getPlcValue(TAG)));
        return result;
    }

    JsonObject writeValue(String symbol, JsonElement value) throws Failure {
        PlcBrowseItem item = browse().stream().filter(i -> i.getName().equals(symbol)).findFirst().orElse(null);
        write(symbol, plcValue(value, item));
        return new JsonObject();
    }

    private void write(String symbol, PlcValue value) throws Failure {
        PlcWriteResponse response = wait(connection.writeRequestBuilder().addTagAddress(TAG, symbol, value).build()
            .execute().thenApply(r -> (PlcWriteResponse) r));
        check(symbol, response.getResponseCode(TAG));
    }

    /** A value of the library as the contract writes it. */
    private static JsonElement json(PlcValue v) {
        return switch (v) {
            case null -> JsonNull.INSTANCE;
            case PlcStruct s -> {
                JsonObject members = new JsonObject();
                s.getStruct().forEach((name, member) -> members.add(name, json(member)));
                yield members;
            }
            case PlcList l -> {
                JsonArray elements = new JsonArray();
                l.getList().forEach(element -> elements.add(json(element)));
                yield elements;
            }
            case PlcTIME t -> new JsonPrimitive(t.getMilliseconds());
            case PlcLTIME t -> new JsonPrimitive(t.getNanoseconds());
            case PlcDATE t -> new JsonPrimitive(t.getSecondsSinceEpoch());
            case PlcLDATE t -> new JsonPrimitive(t.getNanosecondsSinceEpoch());
            case PlcTIME_OF_DAY t -> new JsonPrimitive(t.getMillisecondsSinceMidnight());
            case PlcLTIME_OF_DAY t -> new JsonPrimitive(t.getNanosecondsSinceMidnight());
            case PlcDATE_AND_TIME t -> new JsonPrimitive(t.getSecondsSinceEpoch());
            case PlcLDATE_AND_TIME t -> new JsonPrimitive(t.getNanosecondsSinceEpoch());
            default -> switch (v.getPlcValueType()) {
                case NULL -> JsonNull.INSTANCE;
                case BOOL -> new JsonPrimitive(v.getBoolean());
                case REAL -> new JsonPrimitive(v.getFloat());
                case LREAL -> new JsonPrimitive(v.getDouble());
                case CHAR, WCHAR, STRING, WSTRING -> new JsonPrimitive(v.getString());
                default -> new JsonPrimitive(v.getBigInteger());
            };
        };
    }

    /**
     * JSON as a value of the library. The driver takes a Java value and does not
     * know the type before it encodes; its browse function does, and says which
     * Java class a date or a time needs.
     */
    private static PlcValue plcValue(JsonElement json, PlcBrowseItem item) throws Failure {
        if (json.isJsonArray()) {
            PlcList list = new PlcList(new ArrayList<>());
            for (JsonElement element : json.getAsJsonArray()) {
                list.add(plcValue(element, item));
            }
            return list;
        }
        if (json.isJsonObject()) {
            Map<String, PlcValue> members = new LinkedHashMap<>();
            for (Map.Entry<String, JsonElement> member : json.getAsJsonObject().entrySet()) {
                members.put(member.getKey(), plcValue(member.getValue(), item == null ? null : item.getChildren().get(member.getKey())));
            }
            return new PlcStruct(members);
        }
        if (json.isJsonNull()) {
            throw Failure.protocol("the library has no value for null");
        }
        PlcValueType type = item == null ? null : item.getTag().getPlcValueType();
        JsonPrimitive p = json.getAsJsonPrimitive();
        if (type == PlcValueType.Struct) {
            type = null; // an array of structures, whose members the driver does not list
        }
        try {
            return DefaultPlcValueHandler.of(new SymbolicAdsTag(TAG, type, List.of()), p.isNumber() ? number(p, type)
                : p.isBoolean() ? p.getAsBoolean() : p.getAsString());
        } catch (RuntimeException e) {
            throw Failure.protocol("the library does not take " + p + " as " + type + ": " + Failure.reasons(e), e);
        }
    }

    /** The Java class that the library's documentation names for each type. */
    private static Object number(JsonPrimitive p, PlcValueType type) {
        if (type == PlcValueType.REAL) {
            return p.getAsFloat();
        }
        if (type == PlcValueType.LREAL || type == null && !p.getAsString().matches("-?[0-9]+")) {
            return p.getAsDouble();
        }
        BigInteger n = p.getAsBigInteger();
        BigInteger[] parts = n.divideAndRemainder(BigInteger.valueOf(1_000_000_000));
        return switch (type) {
            case TIME -> Duration.ofMillis(n.longValueExact());
            case LTIME -> Duration.ofSeconds(parts[0].longValueExact(), parts[1].longValue());
            case TIME_OF_DAY -> LocalTime.ofNanoOfDay(n.longValueExact() * 1_000_000);
            case LTIME_OF_DAY -> LocalTime.ofNanoOfDay(n.longValueExact());
            case DATE -> time(n.longValueExact(), 0).toLocalDate();
            case LDATE -> time(parts[0].longValueExact(), parts[1].intValue()).toLocalDate();
            case DATE_AND_TIME -> time(n.longValueExact(), 0);
            case LDATE_AND_TIME -> time(parts[0].longValueExact(), parts[1].intValue());
            case null, default -> n.bitLength() < 64 ? (Object) n.longValueExact() : n;
        };
    }

    private static LocalDateTime time(long seconds, int nanos) {
        return LocalDateTime.ofEpochSecond(seconds, nanos, ZoneOffset.UTC);
    }

    /** The bytes of an elementary value, by the encoder of the library. */
    private static String hex(PlcValue value) throws Failure {
        PlcValueType type = value.getPlcValueType();
        try {
            WriteBufferByteBased out = new WriteBufferByteBased(new byte[DataItem.getLengthInBytes(value, type, 0)], options());
            DataItem.staticSerialize(out, value, type, 0);
            return HexFormat.of().formatHex(out.getBytes());
        } catch (BufferException e) {
            throw Failure.protocol(Failure.reasons(e), e);
        }
    }

    /** The elementary value of some bytes, by the decoder of the library. */
    private static PlcValue decode(byte[] data, PlcValueType type) throws Failure {
        try {
            PlcValue value = DataItem.staticParse(new ReadBufferByteBased(data, options()), type, 0);
            if (value == null) {
                throw Failure.protocol("the library has no elementary value of type " + type);
            }
            return value;
        } catch (BufferException e) {
            throw Failure.protocol(Failure.reasons(e), e);
        }
    }

    /** The options that the driver encodes and decodes with. */
    private static WithOption[] options() {
        return new WithOption[] {WithOption.WithUnsignedIntegerEncoding("unsigned-binary"),
            WithOption.WithSignedIntegerEncoding("twos-complement"), WithByteBasedOption.WithByteOrder("LITTLE_ENDIAN")};
    }

    // ---- symbols ----

    private List<PlcBrowseItem> browse() throws Failure {
        PlcBrowseResponse response = wait(connection.browseRequestBuilder().addQuery(TAG, "*").build()
            .execute().thenApply(r -> (PlcBrowseResponse) r));
        check("the symbols", response.getResponseCode(TAG));
        return response.getValues(TAG);
    }

    /** The driver has the name of a symbol's type, but gives only a PlcValueType, which is not the declared type. */
    JsonObject symbols() throws Failure {
        JsonArray symbols = new JsonArray();
        for (PlcBrowseItem item : browse()) {
            JsonObject symbol = new JsonObject();
            symbol.addProperty("name", item.getName());
            symbol.add("type", JsonNull.INSTANCE);
            symbol.addProperty("size", item.getOptions().get("size-in-bytes").getLong());
            symbol.addProperty("indexGroup", item.getOptions().get("group-id").getLong());
            symbol.addProperty("indexOffset", item.getOptions().get("offset").getLong());
            symbols.add(symbol);
        }
        JsonObject result = new JsonObject();
        result.add("symbols", symbols);
        return result;
    }

    // ---- notifications ----

    record Sample(String data, Instant time) { }

    /** count samples, with a write after each of the first ones. The driver always asks for a maximum delay of 0. */
    List<Sample> subscribe(String symbol, boolean onChange, int cycleMs, int count, List<byte[]> writes) throws Failure {
        BlockingQueue<Object> events = new LinkedBlockingQueue<>();
        PlcSubscriptionRequest.Builder request = connection.subscriptionRequestBuilder();
        Duration cycle = Duration.ofMillis(cycleMs);
        PlcSubscriptionHandle handle = wait((onChange ? request.addChangeOfStateTagAddress(TAG, symbol, cycle)
            : request.addCyclicTagAddress(TAG, symbol, cycle)).build().execute().thenApply(r -> {
                // The driver ignores a consumer in the request. Registered later than
                // here, the consumer would miss the first sample.
                PlcSubscriptionHandle h = r.getSubscriptionHandle(TAG);
                if (h != null) {
                    h.register(events::add);
                }
                return h;
            }));
        if (handle == null) {
            throw Failure.protocol("the driver gives no subscription handle");
        }
        List<Sample> samples = new ArrayList<>();
        try {
            while (samples.size() < count) {
                PlcSubscriptionEvent event = next(events);
                check(symbol, event.getResponseCode(TAG));
                PlcValue value = event.getPlcValue(TAG);
                if (value == null) {
                    throw Failure.protocol("the driver gives a sample without a value");
                }
                samples.add(new Sample(hex(value), event.getTimestamp()));
                if (samples.size() <= writes.size()) {
                    write(symbol, decode(writes.get(samples.size() - 1), value.getPlcValueType()));
                }
            }
        } finally {
            // Closing the driver leaves the notification with the device.
            wait(connection.unsubscriptionRequestBuilder().addHandles(handle).build().execute());
        }
        return samples;
    }

    private PlcSubscriptionEvent next(BlockingQueue<Object> events) throws Failure {
        try {
            Object event = events.poll(timeoutMs, TimeUnit.MILLISECONDS);
            if (event == null) {
                throw Failure.timeout("no notification");
            }
            return (PlcSubscriptionEvent) event;
        } catch (InterruptedException e) {
            throw Failure.protocol("interrupted", e);
        }
    }

    // ---- sum commands ----

    /** The driver's address of some bytes. It has a type for 1, 2, 4 and 8 of them. */
    private static String at(Flags.Item item, int length) throws Failure {
        return item.group() + "/" + item.offset() + ":" + type(length);
    }

    private static PlcValueType type(int length) throws Failure {
        return switch (length) {
            case 1 -> PlcValueType.USINT;
            case 2 -> PlcValueType.UINT;
            case 4 -> PlcValueType.UDINT;
            case 8 -> PlcValueType.ULINT;
            default -> throw Failure.protocol("the driver has no address for " + length + " bytes");
        };
    }

    private static void several(List<Flags.Item> items) throws Failure {
        if (items.size() < 2) {
            throw Failure.protocol("the driver makes no sum command for one item");
        }
    }

    /** 0xF080: the driver makes one of a request with two tags or more. */
    JsonObject sumRead(List<Flags.Item> items) throws Failure {
        several(items);
        PlcReadRequest.Builder request = connection.readRequestBuilder();
        for (int i = 0; i < items.size(); i++) {
            request.addTagAddress(TAG + i, at(items.get(i), items.get(i).length()));
        }
        PlcReadResponse response = wait(request.build().execute().thenApply(r -> (PlcReadResponse) r));
        JsonArray list = new JsonArray();
        for (int i = 0; i < items.size(); i++) {
            check("item " + i, response.getResponseCode(TAG + i));
            JsonObject item = Codec.outcome(0);
            item.addProperty("data", hex(response.getPlcValue(TAG + i)));
            list.add(item);
        }
        JsonObject result = new JsonObject();
        result.add("items", list);
        return result;
    }

    /** 0xF081, as above. */
    JsonObject sumWrite(List<Flags.Item> items) throws Failure {
        several(items);
        PlcWriteRequest.Builder request = connection.writeRequestBuilder();
        for (int i = 0; i < items.size(); i++) {
            byte[] data = items.get(i).data();
            request.addTagAddress(TAG + i, at(items.get(i), data.length), decode(data, type(data.length)));
        }
        PlcWriteResponse response = wait(request.build().execute().thenApply(r -> (PlcWriteResponse) r));
        JsonArray list = new JsonArray();
        for (int i = 0; i < items.size(); i++) {
            check("item " + i, response.getResponseCode(TAG + i));
            list.add(Codec.outcome(0));
        }
        JsonObject result = new JsonObject();
        result.add("items", list);
        return result;
    }
}
