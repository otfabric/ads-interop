// SPDX-License-Identifier: MIT
package interop;

/** Where the device is, who the client is, and the limit of each wait. */
record Address(String host, int port, short[] target, int targetPort, short[] local, int timeoutMs) {

    /** The client's AMS port. */
    static final int LOCAL_PORT = 40000;

    static String text(short[] netId) {
        StringBuilder s = new StringBuilder();
        for (short octet : netId) {
            s.append(s.isEmpty() ? "" : ".").append(octet);
        }
        return s.toString();
    }
}
