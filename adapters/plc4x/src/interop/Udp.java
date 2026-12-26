// SPDX-License-Identifier: MIT
package interop;

import com.google.gson.JsonNull;
import com.google.gson.JsonObject;
import java.io.IOException;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.SocketTimeoutException;
import java.util.Arrays;
import java.util.List;
import org.apache.plc4x.java.ads.discovery.readwrite.AdsDiscovery;
import org.apache.plc4x.java.ads.discovery.readwrite.AdsDiscoveryBlock;
import org.apache.plc4x.java.ads.discovery.readwrite.AdsDiscoveryBlockAmsNetId;
import org.apache.plc4x.java.ads.discovery.readwrite.AdsDiscoveryBlockHostName;
import org.apache.plc4x.java.ads.discovery.readwrite.AdsDiscoveryBlockPassword;
import org.apache.plc4x.java.ads.discovery.readwrite.AdsDiscoveryBlockRouteName;
import org.apache.plc4x.java.ads.discovery.readwrite.AdsDiscoveryBlockStatus;
import org.apache.plc4x.java.ads.discovery.readwrite.AdsDiscoveryBlockUserName;
import org.apache.plc4x.java.ads.discovery.readwrite.AdsDiscoveryBlockVersion;
import org.apache.plc4x.java.ads.discovery.readwrite.AdsPortNumbers;
import org.apache.plc4x.java.ads.discovery.readwrite.AmsNetId;
import org.apache.plc4x.java.ads.discovery.readwrite.AmsString;
import org.apache.plc4x.java.ads.discovery.readwrite.Constants;
import org.apache.plc4x.java.ads.discovery.readwrite.Operation;
import org.apache.plc4x.java.ads.discovery.readwrite.Status;
import org.apache.plc4x.java.spi.buffers.api.exceptions.BufferException;
import org.apache.plc4x.java.spi.buffers.bytebased.ReadBufferByteBased;
import org.apache.plc4x.java.spi.buffers.bytebased.WithByteBasedOption;
import org.apache.plc4x.java.spi.buffers.bytebased.WriteBufferByteBased;

/**
 * The operations on UDP, with the library's message class for the datagrams.
 * The driver's own discovery is a broadcast on every interface, and its request
 * for a route is private and never called, so the socket is the adapter's.
 */
final class Udp {

    private Udp() { }

    private static AdsDiscovery ask(Address address, Operation request, Operation answer, List<AdsDiscoveryBlock> blocks) throws Failure {
        short[] o = address.local();
        AdsDiscovery message = new AdsDiscovery(1L, request, new AmsNetId(o[0], o[1], o[2], o[3], o[4], o[5]),
            AdsPortNumbers.SYSTEM_SERVICE, blocks);
        try (DatagramSocket socket = new DatagramSocket()) {
            WriteBufferByteBased out = new WriteBufferByteBased(new byte[message.getLengthInBytes()],
                WithByteBasedOption.WithByteOrder("LITTLE_ENDIAN"));
            message.serialize(out);
            socket.connect(InetAddress.getByName(address.host()), Constants.ADSDISCOVERYUDPDEFAULTPORT);
            socket.setSoTimeout(address.timeoutMs());
            socket.send(new DatagramPacket(out.getBytes(), out.getBytes().length));
            DatagramPacket in = new DatagramPacket(new byte[2048], 2048);
            socket.receive(in);
            AdsDiscovery got = AdsDiscovery.staticParse(new ReadBufferByteBased(
                Arrays.copyOf(in.getData(), in.getLength()), WithByteBasedOption.WithByteOrder("LITTLE_ENDIAN")));
            if (got.getRequestId() != 1 || got.getOperation() != answer) {
                throw Failure.protocol("the datagram is no answer to the request");
            }
            return got;
        } catch (SocketTimeoutException e) {
            throw Failure.timeout("no answer");
        } catch (IOException | BufferException | RuntimeException e) {
            throw Failure.protocol(Failure.reasons(e), e);
        }
    }

    static JsonObject identify(Address address) throws Failure {
        AdsDiscovery answer = ask(address, Operation.DISCOVERY_REQUEST, Operation.DISCOVERY_RESPONSE, List.of());
        AmsNetId id = answer.getAmsNetId();
        JsonObject result = new JsonObject();
        result.addProperty("netId", Address.text(new short[] {id.getOctet1(), id.getOctet2(), id.getOctet3(),
            id.getOctet4(), id.getOctet5(), id.getOctet6()}));
        result.add("name", JsonNull.INSTANCE);
        result.add("version", JsonNull.INSTANCE);
        for (AdsDiscoveryBlock block : answer.getBlocks()) {
            if (block instanceof AdsDiscoveryBlockHostName name) {
                result.addProperty("name", name.getHostName().getText());
            } else if (block instanceof AdsDiscoveryBlockVersion version && version.getVersionData().length >= 4) {
                // The class has bytes only. They are taken apart as the driver's discovery does it.
                byte[] v = version.getVersionData();
                JsonObject parts = new JsonObject();
                parts.addProperty("major", v[0] & 0xFF);
                parts.addProperty("minor", v[1] & 0xFF);
                parts.addProperty("build", (v[3] & 0xFF) << 8 | v[2] & 0xFF);
                result.add("version", parts);
            }
        }
        return result;
    }

    /** The blocks and their order are those of the driver's unused setupAmsRoute. */
    static JsonObject addRoute(Address address, String route, String client, String user, String password) throws Failure {
        short[] o = address.local();
        AdsDiscovery answer = ask(address, Operation.ADD_OR_UPDATE_ROUTE_REQUEST, Operation.ADD_OR_UPDATE_ROUTE_RESPONSE, List.of(
            new AdsDiscoveryBlockRouteName(new AmsString(route)),
            new AdsDiscoveryBlockAmsNetId(new AmsNetId(o[0], o[1], o[2], o[3], o[4], o[5])),
            new AdsDiscoveryBlockUserName(new AmsString(user)),
            new AdsDiscoveryBlockPassword(new AmsString(password)),
            new AdsDiscoveryBlockHostName(new AmsString(client))));
        for (AdsDiscoveryBlock block : answer.getBlocks()) {
            if (block instanceof AdsDiscoveryBlockStatus status) {
                if (status.getStatus() == Status.SUCCESS) {
                    return new JsonObject();
                }
                if (status.getStatus() == null) {
                    throw Failure.protocol("the library has no name for the status, and does not give its number");
                }
                throw Failure.ads(status.getStatus().getValue(), status.getStatus().name());
            }
        }
        throw Failure.protocol("the answer has no status");
    }
}
