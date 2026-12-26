// SPDX-License-Identifier: MIT
package interop;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HexFormat;
import java.util.List;
import java.util.concurrent.BlockingQueue;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;
import org.apache.plc4x.java.ads.AdsTcpMessageCodec;
import org.apache.plc4x.java.ads.configuration.AdsTcpTransportConfiguration;
import org.apache.plc4x.java.ads.readwrite.AdsDataTypeTableEntry;
import org.apache.plc4x.java.ads.readwrite.AdsMultiRequestItem;
import org.apache.plc4x.java.ads.readwrite.AdsMultiRequestItemReadWrite;
import org.apache.plc4x.java.ads.readwrite.AdsMultiRequestItemWrite;
import org.apache.plc4x.java.ads.readwrite.AdsReadDeviceInfoRequest;
import org.apache.plc4x.java.ads.readwrite.AdsReadDeviceInfoResponse;
import org.apache.plc4x.java.ads.readwrite.AdsReadRequest;
import org.apache.plc4x.java.ads.readwrite.AdsReadResponse;
import org.apache.plc4x.java.ads.readwrite.AdsReadStateRequest;
import org.apache.plc4x.java.ads.readwrite.AdsReadStateResponse;
import org.apache.plc4x.java.ads.readwrite.AdsReadWriteRequest;
import org.apache.plc4x.java.ads.readwrite.AdsReadWriteResponse;
import org.apache.plc4x.java.ads.readwrite.AdsSymbolTableEntry;
import org.apache.plc4x.java.ads.readwrite.AdsTableSizes;
import org.apache.plc4x.java.ads.readwrite.AdsWriteControlRequest;
import org.apache.plc4x.java.ads.readwrite.AdsWriteControlResponse;
import org.apache.plc4x.java.ads.readwrite.AdsWriteRequest;
import org.apache.plc4x.java.ads.readwrite.AdsWriteResponse;
import org.apache.plc4x.java.ads.readwrite.AmsNetId;
import org.apache.plc4x.java.ads.readwrite.AmsPacket;
import org.apache.plc4x.java.ads.readwrite.AmsTCPPacket;
import org.apache.plc4x.java.ads.readwrite.ReservedIndexGroups;
import org.apache.plc4x.java.ads.readwrite.ReturnCode;
import org.apache.plc4x.java.spi.buffers.api.WithOption;
import org.apache.plc4x.java.spi.buffers.api.exceptions.BufferException;
import org.apache.plc4x.java.spi.buffers.bytebased.ReadBufferByteBased;
import org.apache.plc4x.java.spi.buffers.bytebased.WithByteBasedOption;
import org.apache.plc4x.java.spi.drivers.exceptions.MessageCodecException;
import org.apache.plc4x.java.spi.transports.api.exceptions.TransportException;
import org.apache.plc4x.java.transport.tcp.TcpTransport;
import org.apache.plc4x.java.transport.tcp.TcpTransportInstance;
import org.apache.plc4x.java.utils.auditlog.api.AuditLog;

/**
 * The operations that the driver has no public function for, with the public
 * parts of the library: its TCP transport, its AdsTcpMessageCodec, and its
 * message classes for requests, answers and table entries. The driver uses the
 * same ones. What is the adapter's own: matching an answer with its request, the
 * order of requests around a handle, and splitting the answer of a sum command.
 * So these operations are evidence for the codec and not for the driver.
 */
final class Codec implements AutoCloseable {

    /** What the driver has as max-data-type-table-depth. */
    private static final int TABLE_DEPTH = 20;
    /** The room for the description of one symbol. */
    private static final long ENTRY_LENGTH = 0xFFFF;
    /** The room for the table sizes: TwinCAT 3 has 64 bytes, and AdsTableSizes reads the first 24. */
    private static final long SIZES_LENGTH = 64;

    private record Sent(AmsNetId target, int targetPort, AmsNetId source, int sourcePort, long invokeId) { }

    private interface Request {
        AmsPacket make(Sent to);
    }

    private interface Result<T> {
        ReturnCode of(T answer);
    }

    private final Address address;
    private final TcpTransportInstance transport;
    private final AdsTcpMessageCodec codec;
    private final BlockingQueue<Object> received = new LinkedBlockingQueue<>();
    private long invokeId;

    Codec(Address address) throws Failure {
        this.address = address;
        AdsTcpTransportConfiguration configuration = new AdsTcpTransportConfiguration();
        configuration.connectTimeout = address.timeoutMs();
        configuration.receiveBufferSize = Driver.RECEIVE_BUFFER;
        try {
            transport = (TcpTransportInstance) new TcpTransport().createTransportInstance(
                address.host() + ":" + address.port(), configuration, AuditLog.builder().build());
        } catch (TransportException e) {
            throw Failure.connect(e);
        }
        codec = new AdsTcpMessageCodec(transport, received::add);
        transport.registerDisconnectListener(cause -> received.add(new TransportException("the connection was closed", cause)));
        transport.registerDataListener(() -> {
            try {
                codec.processIncomingData();
            } catch (MessageCodecException e) {
                received.add(e);
            }
        });
    }

    @Override
    public void close() throws MessageCodecException {
        transport.removeDisconnectListener();
        codec.close();
    }

    private static AmsNetId netId(short[] o) {
        return new AmsNetId(o[0], o[1], o[2], o[3], o[4], o[5]);
    }

    /** One request and its answer. An ADS error is that of the device, in the header or in the answer. */
    private <T extends AmsPacket> T ask(Class<T> type, Result<T> result, Request request) throws Failure {
        long id = ++invokeId;
        try {
            codec.send(new AmsTCPPacket(request.make(new Sent(netId(address.target()), address.targetPort(),
                netId(address.local()), Address.LOCAL_PORT, id))));
            long deadline = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(address.timeoutMs());
            while (true) {
                Object message = received.poll(deadline - System.nanoTime(), TimeUnit.NANOSECONDS);
                if (message == null) {
                    throw Failure.timeout("no answer");
                }
                if (message instanceof Exception e) {
                    throw Failure.protocol(Failure.reasons(e), e);
                }
                AmsPacket answer = ((AmsTCPPacket) message).getUserdata();
                if (answer.getInvokeId() != id) {
                    continue;
                }
                check(answer.getErrorCode());
                if (!type.isInstance(answer)) {
                    throw Failure.protocol("the answer is a " + answer.getClass().getSimpleName());
                }
                check(result.of(type.cast(answer)));
                return type.cast(answer);
            }
        } catch (MessageCodecException e) {
            throw Failure.protocol(Failure.reasons(e), e);
        } catch (InterruptedException e) {
            throw Failure.protocol("interrupted", e);
        }
    }

    private static void check(ReturnCode code) throws Failure {
        if (code == null) {
            throw Failure.protocol("the library has no name for the ADS error, and does not give its number");
        }
        if (code != ReturnCode.OK) {
            throw Failure.ads(code.getValue(), code.name());
        }
    }

    // ---- the ADS commands ----

    private static long group(ReservedIndexGroups group) {
        return group.getValue();
    }

    private byte[] read(long group, long offset, long length) throws Failure {
        return ask(AdsReadResponse.class, AdsReadResponse::getResult, to -> new AdsReadRequest(to.target, to.targetPort,
            to.source, to.sourcePort, ReturnCode.OK, to.invokeId, group, offset, length)).getData();
    }

    private void write(long group, long offset, byte[] data) throws Failure {
        ask(AdsWriteResponse.class, AdsWriteResponse::getResult, to -> new AdsWriteRequest(to.target, to.targetPort,
            to.source, to.sourcePort, ReturnCode.OK, to.invokeId, group, offset, data));
    }

    private byte[] readWrite(long group, long offset, long length, List<AdsMultiRequestItem> items, byte[] data) throws Failure {
        return ask(AdsReadWriteResponse.class, AdsReadWriteResponse::getResult, to -> new AdsReadWriteRequest(to.target,
            to.targetPort, to.source, to.sourcePort, ReturnCode.OK, to.invokeId, group, offset, length, items, data)).getData();
    }

    /** A name as the driver sends it for a handle: with a null at the end. */
    private static byte[] name(String symbol) {
        return (symbol + "\0").getBytes(StandardCharsets.UTF_8);
    }

    /** A buffer with the options that the driver reads its answers with. */
    private static ReadBufferByteBased buffer(byte[] data) {
        return new ReadBufferByteBased(data, WithOption.WithUnsignedIntegerEncoding("unsigned-binary"),
            WithOption.WithSignedIntegerEncoding("twos-complement"), WithByteBasedOption.WithByteOrder("LITTLE_ENDIAN"));
    }

    private static JsonObject data(byte[] bytes) {
        JsonObject result = new JsonObject();
        result.addProperty("data", HexFormat.of().formatHex(bytes));
        return result;
    }

    private static Failure unreadable(BufferException e) {
        return Failure.protocol("cannot read the answer: " + Failure.reasons(e), e);
    }

    // ---- the operations ----

    JsonObject deviceInfo() throws Failure {
        AdsReadDeviceInfoResponse info = ask(AdsReadDeviceInfoResponse.class, AdsReadDeviceInfoResponse::getResult,
            to -> new AdsReadDeviceInfoRequest(to.target, to.targetPort, to.source, to.sourcePort, ReturnCode.OK, to.invokeId));
        JsonObject version = new JsonObject();
        version.addProperty("major", info.getMajorVersion());
        version.addProperty("minor", info.getMinorVersion());
        version.addProperty("build", info.getVersion());
        JsonObject result = new JsonObject();
        // As the driver turns the bytes into its device name.
        result.addProperty("name", new String(info.getDevice(), StandardCharsets.UTF_8).trim());
        result.add("version", version);
        return result;
    }

    JsonObject state() throws Failure {
        AdsReadStateResponse state = ask(AdsReadStateResponse.class, AdsReadStateResponse::getResult,
            to -> new AdsReadStateRequest(to.target, to.targetPort, to.source, to.sourcePort, ReturnCode.OK, to.invokeId));
        JsonObject result = new JsonObject();
        result.addProperty("adsState", state.getAdsState());
        result.addProperty("deviceState", state.getDeviceState());
        return result;
    }

    JsonObject writeControl(int adsState, int deviceState, byte[] data) throws Failure {
        ask(AdsWriteControlResponse.class, AdsWriteControlResponse::getResult, to -> new AdsWriteControlRequest(to.target,
            to.targetPort, to.source, to.sourcePort, ReturnCode.OK, to.invokeId, adsState, deviceState, data));
        return new JsonObject();
    }

    JsonObject readRaw(long group, long offset, long length) throws Failure {
        return data(read(group, offset, length));
    }

    JsonObject writeRaw(long group, long offset, byte[] data) throws Failure {
        write(group, offset, data);
        return new JsonObject();
    }

    JsonObject readWriteRaw(long group, long offset, long length, byte[] data) throws Failure {
        return data(readWrite(group, offset, length, null, data));
    }

    private byte[] handle(String symbol) throws Failure {
        return readWrite(group(ReservedIndexGroups.ADSIGRP_SYM_HNDBYNAME), 0, 4, null, name(symbol));
    }

    private static long number(byte[] handle) throws Failure {
        try {
            return buffer(handle).readUnsignedLong(32);
        } catch (BufferException e) {
            throw unreadable(e);
        }
    }

    JsonObject readByHandle(String symbol, long length) throws Failure {
        byte[] handle = handle(symbol);
        byte[] value = read(group(ReservedIndexGroups.ADSIGRP_SYM_VALBYHND), number(handle), length);
        write(group(ReservedIndexGroups.ADSIGRP_SYM_RELEASEHND), 0, handle);
        return data(value);
    }

    JsonObject writeByHandle(String symbol, byte[] value) throws Failure {
        byte[] handle = handle(symbol);
        write(group(ReservedIndexGroups.ADSIGRP_SYM_VALBYHND), number(handle), value);
        write(group(ReservedIndexGroups.ADSIGRP_SYM_RELEASEHND), 0, handle);
        return new JsonObject();
    }

    JsonObject readByName(String symbol, long length) throws Failure {
        return data(readWrite(group(ReservedIndexGroups.ADSIGRP_SYM_VALBYNAME), 0, length, null, name(symbol)));
    }

    JsonObject symbolInfo(String symbol) throws Failure {
        byte[] answer = readWrite(group(ReservedIndexGroups.ADSIGRP_SYM_INFOBYNAMEEX), 0, ENTRY_LENGTH, null, name(symbol));
        try {
            AdsSymbolTableEntry entry = AdsSymbolTableEntry.staticParse(buffer(answer));
            JsonObject result = new JsonObject();
            result.addProperty("name", entry.getName());
            result.addProperty("type", entry.getDataTypeName());
            result.addProperty("size", entry.getSize());
            result.addProperty("indexGroup", entry.getGroup());
            result.addProperty("indexOffset", entry.getOffset());
            return result;
        } catch (BufferException e) {
            throw unreadable(e);
        }
    }

    JsonObject symbolVersion() throws Failure {
        byte[] answer = read(group(ReservedIndexGroups.ADSIGRP_SYM_VERSION), 0, 1);
        try {
            JsonObject result = new JsonObject();
            result.addProperty("version", buffer(answer).readUnsignedInt(8));
            return result;
        } catch (BufferException e) {
            throw unreadable(e);
        }
    }

    /**
     * The two requests and the parsers that the driver fills its own type table
     * with, which is private. One thing is different: the driver asks for the 24
     * bytes of AdsTableSizes, and a server may refuse less room than its answer needs.
     */
    JsonObject types() throws Failure {
        byte[] sizes = read(group(ReservedIndexGroups.ADSIGRP_SYMBOL_AND_DATA_TYPE_SIZES), 0, SIZES_LENGTH);
        try {
            AdsTableSizes table = AdsTableSizes.staticParse(buffer(sizes));
            ReadBufferByteBased entries = buffer(read(group(ReservedIndexGroups.ADSIGRP_DATA_TYPE_TABLE_UPLOAD), 0, table.getDataTypeLength()));
            JsonArray types = new JsonArray();
            for (long i = 0; i < table.getDataTypeCount(); i++) {
                AdsDataTypeTableEntry entry = AdsDataTypeTableEntry.staticParse(entries, TABLE_DEPTH);
                JsonArray members = new JsonArray();
                for (AdsDataTypeTableEntry child : entry.getChildren()) {
                    JsonObject member = new JsonObject();
                    member.addProperty("name", child.getMainName());
                    member.addProperty("type", child.getSecondaryName());
                    member.addProperty("size", child.getSize());
                    member.addProperty("offset", child.getOffset());
                    members.add(member);
                }
                JsonObject type = new JsonObject();
                type.addProperty("name", entry.getMainName());
                type.addProperty("size", entry.getSize());
                type.add("members", members);
                types.add(type);
            }
            JsonObject result = new JsonObject();
            result.add("types", types);
            return result;
        } catch (BufferException e) {
            throw unreadable(e);
        }
    }

    static JsonObject outcome(long error) {
        JsonObject item = new JsonObject();
        item.addProperty("adsError", error);
        return item;
    }
}
