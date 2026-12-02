package org.vitalmind.alerts;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.Proxy;
import java.net.URI;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.security.cert.CertificateException;
import java.security.cert.X509Certificate;
import java.util.Locale;
import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLSocketFactory;
import javax.net.ssl.TrustManager;
import javax.net.ssl.X509TrustManager;

final class ApiClient {
    static final class RequestError extends IOException {
        final int status;

        RequestError(int status, String message) {
            super(message);
            this.status = status;
        }
    }

    final String address;
    final String fingerprint;
    private final SSLSocketFactory sockets;

    ApiClient(String address, String fingerprint) throws Exception {
        URI uri = new URI(address.trim());
        String host = uri.getHost();
        if (!"https".equals(uri.getScheme()) || host == null
                || !host.matches("[0-9]{1,3}(\\.[0-9]{1,3}){3}")
                || uri.getPort() < 1 || uri.getPort() > 65535 || uri.getUserInfo() != null
                || uri.getQuery() != null || uri.getFragment() != null
                || !(uri.getPath().isEmpty() || "/".equals(uri.getPath()))) {
            throw new IllegalArgumentException("Use the Jetson HTTPS address, including the port.");
        }
        for (String octet : host.split("\\.")) {
            if (Integer.parseInt(octet) > 255 || (octet.length() > 1 && octet.startsWith("0"))) {
                throw new IllegalArgumentException("Enter the Jetson's IPv4 address.");
            }
        }
        String pin = fingerprint.replaceAll("[\\s:]", "").toUpperCase(Locale.ROOT);
        if (!pin.matches("[0-9A-F]{64}")) {
            throw new IllegalArgumentException("Enter the 64-character SHA-256 fingerprint from the Jetson.");
        }
        this.address = "https://" + host + ":" + uri.getPort();
        this.fingerprint = pin;
        byte[] expected = new byte[32];
        for (int i = 0; i < expected.length; i++) {
            expected[i] = (byte) Integer.parseInt(pin.substring(i * 2, i * 2 + 2), 16);
        }
        SSLContext tls = SSLContext.getInstance("TLS");
        tls.init(null, new TrustManager[]{new X509TrustManager() {
            @Override public void checkServerTrusted(X509Certificate[] chain, String authType)
                    throws CertificateException {
                if (chain == null || chain.length == 0) {
                    throw new CertificateException("Missing Jetson certificate");
                }
                chain[0].checkValidity();
                try {
                    byte[] actual = MessageDigest.getInstance("SHA-256").digest(chain[0].getEncoded());
                    if (MessageDigest.isEqual(expected, actual)) {
                        return;
                    }
                } catch (java.security.GeneralSecurityException error) {
                    throw new CertificateException(error);
                }
                throw new CertificateException("Jetson certificate does not match the fingerprint");
            }

            @Override public void checkClientTrusted(X509Certificate[] chain, String authType)
                    throws CertificateException {
                throw new CertificateException("Client certificates are unsupported");
            }

            @Override public X509Certificate[] getAcceptedIssuers() {
                return new X509Certificate[0];
            }
        }}, new SecureRandom());
        sockets = tls.getSocketFactory();
    }

    JSONObject login(String username, String password) throws Exception {
        return request("/v1/login", null,
                new JSONObject().put("username", username).put("password", password));
    }

    JSONObject status(String token, long after) throws Exception {
        return request("/v1/status?after=" + after, token, null);
    }

    void logout(String token) throws Exception {
        request("/v1/logout", token, new JSONObject());
    }

    private JSONObject request(String path, String token, JSONObject body) throws Exception {
        HttpsURLConnection connection = (HttpsURLConnection) new URL(address + path)
                .openConnection(Proxy.NO_PROXY);
        // The platform hostname verifier also checks the Jetson certificate's IP address.
        connection.setSSLSocketFactory(sockets);
        connection.setInstanceFollowRedirects(false);
        connection.setConnectTimeout(3500);
        connection.setReadTimeout(4000);
        connection.setRequestProperty("Accept", "application/json");
        if (token != null) {
            connection.setRequestProperty("Authorization", "Bearer " + token);
        }
        try {
            if (body != null) {
                byte[] payload = body.toString().getBytes(StandardCharsets.UTF_8);
                connection.setRequestMethod("POST");
                connection.setRequestProperty("Content-Type", "application/json");
                connection.setFixedLengthStreamingMode(payload.length);
                connection.setDoOutput(true);
                try (OutputStream output = connection.getOutputStream()) {
                    output.write(payload);
                }
            }
            int status = connection.getResponseCode();
            if (status != 200) {
                String message = status == 401 ? "Sign-in rejected or expired."
                        : status == 429 ? "Too many sign-in attempts. Try again shortly."
                        : "Gateway request failed (" + status + ").";
                throw new RequestError(status, message);
            }
            try (InputStream input = connection.getInputStream()) {
                ByteArrayOutputStream output = new ByteArrayOutputStream();
                byte[] buffer = new byte[4096];
                int size;
                while ((size = input.read(buffer)) != -1) {
                    if (output.size() + size > 262144) {
                        throw new IOException("Gateway response too large");
                    }
                    output.write(buffer, 0, size);
                }
                return new JSONObject(new String(output.toByteArray(), StandardCharsets.UTF_8));
            }
        } finally {
            connection.disconnect();
        }
    }
}
