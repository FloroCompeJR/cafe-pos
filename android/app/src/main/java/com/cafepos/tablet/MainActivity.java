package com.cafepos.tablet;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.util.Log;
import android.view.View;
import android.view.WindowManager;
import android.webkit.ConsoleMessage;
import android.webkit.JavascriptInterface;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.InterfaceAddress;
import java.net.NetworkInterface;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Enumeration;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * CafePOS Tablet — Android order-taking / KDS client.
 *
 * The whole UI is bundled in assets/www (the same web app the Windows main POS
 * serves). It talks to the main POS over the shop Wi-Fi (HTTP + WebSocket).
 * This activity adds one native capability the browser cannot do: UDP broadcast
 * discovery of the main POS on the local network (port 47800).
 *
 * The app opens offline: the last synced snapshot and any queued actions live
 * in the WebView's localStorage, so order taking keeps working through Wi-Fi blips.
 */
public class MainActivity extends Activity {

    private static final String TAG = "CafePOS";
    private static final String START_URL = "file:///android_asset/www/index.html";
    private static final int DISCOVERY_PORT = 47800;

    private WebView webView;

    @SuppressLint("SetJavaScriptEnabled")
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);

        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.parseColor("#F5EEE4"));

        webView = new WebView(this);
        webView.setBackgroundColor(Color.parseColor("#F5EEE4"));
        WebSettings s = webView.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setAllowFileAccess(true);
        s.setAllowContentAccess(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setCacheMode(WebSettings.LOAD_DEFAULT);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
        s.setLoadWithOverviewMode(true);
        s.setUseWideViewPort(true);

        webView.addJavascriptInterface(new Bridge(), "CafeNative");
        webView.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                if (uri != null && "file".equals(uri.getScheme())) return false;
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, uri));
                } catch (Exception e) {
                    Log.w(TAG, "No handler for " + uri);
                }
                return true;
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                Log.i(TAG, "Loaded " + url);
            }
        });
        webView.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onConsoleMessage(ConsoleMessage msg) {
                Log.d(TAG, msg.message() + " @" + msg.lineNumber());
                return true;
            }
        });
        webView.loadUrl(START_URL);

        root.addView(webView, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));
        setContentView(root);
    }

    @Override
    public void onBackPressed() {
        if (webView != null && webView.canGoBack()) {
            webView.goBack();
        } else {
            moveTaskToBack(true); // don't kill the POS session with an accidental Back press
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (webView != null) webView.onResume();
    }

    @Override
    protected void onPause() {
        if (webView != null) webView.onPause();
        super.onPause();
    }

    @Override
    protected void onDestroy() {
        if (webView != null) {
            webView.removeJavascriptInterface("CafeNative");
            webView.destroy();
            webView = null;
        }
        super.onDestroy();
    }

    // ------------------------------------------------------------------ JS bridge
    /** Methods exposed to the web UI as window.CafeNative.* */
    private class Bridge {

        /** Human friendly device name used as the default pairing name. */
        @JavascriptInterface
        public String getDeviceName() {
            String m = Build.MANUFACTURER == null ? "" : Build.MANUFACTURER.trim();
            String model = Build.MODEL == null ? "Android" : Build.MODEL.trim();
            if (model.toLowerCase().startsWith(m.toLowerCase())) return model;
            return (m + " " + model).trim();
        }

        @JavascriptInterface
        public String getAppVersion() {
            try {
                return getPackageManager().getPackageInfo(getPackageName(), 0).versionName;
            } catch (Exception e) {
                return "1.0.0";
            }
        }

        @JavascriptInterface
        public void vibrate(int ms) {
            try {
                android.os.Vibrator v = (android.os.Vibrator) getSystemService(VIBRATOR_SERVICE);
                if (v != null && v.hasVibrator()) {
                    if (Build.VERSION.SDK_INT >= 26) {
                        v.vibrate(android.os.VibrationEffect.createOneShot(Math.max(5, ms), android.os.VibrationEffect.DEFAULT_AMPLITUDE));
                    } else {
                        v.vibrate(Math.max(5, ms));
                    }
                }
            } catch (Exception ignored) { }
        }

        @JavascriptInterface
        public void toast(final String message) {
            runOnUiThread(() -> Toast.makeText(MainActivity.this, message, Toast.LENGTH_SHORT).show());
        }

        /**
         * Broadcast a discovery packet on every network interface and collect
         * replies from CafePOS servers for ~2.6 seconds. Returns JSON:
         *   {"servers":[{"name":"Brew & Bean","host":"192.168.1.20","port":8090,"version":"1.0.0"}]}
         * Called by the page on the WebView JavaBridge thread (not the UI thread),
         * so blocking socket reads are safe here.
         */
        @JavascriptInterface
        public String discover() {
            Map<String, JSONObject> found = new LinkedHashMap<>();
            DatagramSocket socket = null;
            try {
                socket = new DatagramSocket();
                socket.setBroadcast(true);
                socket.setSoTimeout(250);
                byte[] request = "{\"cafepos\":\"discover\",\"v\":1}".getBytes(StandardCharsets.UTF_8);

                List<InetAddress> targets = new ArrayList<>();
                targets.add(InetAddress.getByName("255.255.255.255"));
                try {
                    Enumeration<NetworkInterface> nifs = NetworkInterface.getNetworkInterfaces();
                    for (NetworkInterface nif : Collections.list(nifs)) {
                        if (!nif.isUp() || nif.isLoopback()) continue;
                        for (InterfaceAddress ia : nif.getInterfaceAddresses()) {
                            InetAddress b = ia.getBroadcast();
                            if (b != null && !targets.contains(b)) targets.add(b);
                        }
                    }
                } catch (Exception e) {
                    Log.w(TAG, "interface scan failed: " + e.getMessage());
                }
                for (InetAddress target : targets) {
                    try {
                        socket.send(new DatagramPacket(request, request.length, target, DISCOVERY_PORT));
                    } catch (Exception e) {
                        Log.w(TAG, "broadcast to " + target + " failed: " + e.getMessage());
                    }
                }

                byte[] buf = new byte[4096];
                long deadline = System.currentTimeMillis() + 2600;
                long quietAfterFirst = 0;
                while (System.currentTimeMillis() < deadline) {
                    DatagramPacket packet = new DatagramPacket(buf, buf.length);
                    try {
                        socket.receive(packet);
                    } catch (java.net.SocketTimeoutException timeout) {
                        if (quietAfterFirst > 0 && System.currentTimeMillis() > quietAfterFirst) break;
                        continue;
                    }
                    try {
                        String text = new String(packet.getData(), 0, packet.getLength(), StandardCharsets.UTF_8);
                        JSONObject msg = new JSONObject(text);
                        if (!"server".equals(msg.optString("cafepos"))) continue;
                        String host = packet.getAddress().getHostAddress();
                        int port = msg.optInt("port", 8090);
                        String key = host + ":" + port;
                        if (found.containsKey(key)) continue;
                        JSONObject server = new JSONObject();
                        server.put("name", msg.optString("name", "CafePOS"));
                        server.put("host", host);
                        server.put("port", port);
                        server.put("version", msg.optString("version", ""));
                        server.put("protocol", msg.optInt("protocol", 1));
                        found.put(key, server);
                        // once something answered, wait at most 450 ms more for other servers
                        if (quietAfterFirst == 0) quietAfterFirst = System.currentTimeMillis() + 450;
                    } catch (Exception e) {
                        Log.w(TAG, "bad discovery reply: " + e.getMessage());
                    }
                }
            } catch (Exception e) {
                Log.w(TAG, "discovery failed: " + e.getMessage());
            } finally {
                if (socket != null) socket.close();
            }
            JSONObject out = new JSONObject();
            try {
                JSONArray servers = new JSONArray();
                for (JSONObject s : found.values()) servers.put(s);
                out.put("servers", servers);
            } catch (Exception ignored) { }
            return out.toString();
        }
    }
}
