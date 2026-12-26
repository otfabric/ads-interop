// SPDX-License-Identifier: MIT
package interop;

/** A failed operation: error.code of the contract, and the device's ADS error for ads-error. */
final class Failure extends Exception {
    final String code;
    final Long adsError;

    private Failure(String code, Long adsError, String message, Throwable cause) {
        super(message, cause);
        this.code = code;
        this.adsError = adsError;
    }

    static Failure ads(long error, String message) {
        return new Failure("ads-error", error, message, null);
    }

    static Failure timeout(String message) {
        return new Failure("timeout", null, message, null);
    }

    static Failure protocol(String message, Throwable cause) {
        return new Failure("protocol-error", null, message, cause);
    }

    static Failure protocol(String message) {
        return protocol(message, null);
    }

    static Failure connect(Throwable cause) {
        return new Failure("connect-failed", null, reasons(cause), cause);
    }

    /** The messages of an exception and its causes, each once. */
    static String reasons(Throwable e) {
        StringBuilder text = new StringBuilder();
        for (Throwable t = e; t != null; t = t.getCause()) {
            String message = t.getMessage() == null ? t.getClass().getSimpleName() : t.getMessage();
            if (text.indexOf(message) < 0) {
                text.append(text.isEmpty() ? "" : ": ").append(message);
            }
        }
        return text.toString();
    }

    static boolean causedBy(Throwable e, Class<? extends Throwable> type) {
        for (Throwable t = e; t != null; t = t.getCause()) {
            if (type.isInstance(t)) {
                return true;
            }
        }
        return false;
    }
}
