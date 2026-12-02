package org.vitalmind.alerts;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.text.InputType;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import org.json.JSONArray;
import org.json.JSONObject;

import java.text.NumberFormat;

import javax.net.ssl.SSLException;

public final class MainActivity extends Activity {
    private static final int NOTIFICATION_REQUEST = 11;
    private static final int INK = Color.rgb(18, 43, 41);
    private static final int MUTED = Color.rgb(68, 93, 90);
    private static final int TEAL = Color.rgb(0, 103, 86);
    private static final int BACKGROUND = Color.rgb(238, 244, 243);
    private static final int LINE = Color.rgb(208, 222, 219);
    private static final int AMBER = Color.rgb(135, 71, 14);

    private final Handler main = new Handler(Looper.getMainLooper());
    private LinearLayout content;
    private MonitoringService.Session shown;
    private TextView connection;
    private LinearLayout patients;
    private TextView patientSummary;
    private String shownPatients;
    private boolean configuring;
    private Button monitor;
    private boolean testAfterPermission;
    private final Runnable refresh = new Runnable() {
        @Override public void run() {
            update();
            main.postDelayed(this, 500);
        }
    };

    @Override public void onCreate(Bundle savedState) {
        super.onCreate(savedState);
        MonitoringService.setupChannels(this);
        render();
    }

    @Override protected void onResume() {
        super.onResume();
        main.post(refresh);
    }

    @Override protected void onPause() {
        main.removeCallbacks(refresh);
        super.onPause();
    }

    private void render() {
        shown = MonitoringService.session;
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setBackgroundColor(BACKGROUND);
        scroll.setOnApplyWindowInsetsListener((view, insets) -> {
            view.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(),
                    insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom());
            return insets.consumeSystemWindowInsets();
        });
        content = new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL);
        content.setPadding(dp(22), dp(24), dp(22), dp(30));
        scroll.addView(content);
        setContentView(scroll);
        scroll.requestApplyInsets();

        TextView title = text("VitalMind", 32, INK, true);
        if (Build.VERSION.SDK_INT >= 28) {
            title.setAccessibilityHeading(true);
        }
        add(content, title, 0);
        add(content, text("Ward monitoring", 17, TEAL, true), 2);

        if (configuring) {
            connectionSettings();
        } else if (shown == null) {
            signIn();
        } else {
            monitorView();
        }
    }

    private void signIn() {
        SharedPreferences saved = MonitoringService.preferences(this);
        LinearLayout card = card("Sign in");
        EditText username = field(card, "Username", "doctor",
                saved.getString("username", "doctor"), InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        EditText password = field(card, "Password", "Doctor app password", "",
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        TextView feedback = text(MonitoringService.signInNotice, 14, AMBER, false);
        feedback.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        add(card, feedback, 10);
        Button submit = action(card, "Sign in", true);
        Button settings = action(content, "Settings", false);
        settings.setOnClickListener(view -> {
            configuring = true;
            render();
        });
        submit.setOnClickListener(view -> {
            String endpoint = saved.getString("address", "");
            String pin = saved.getString("fingerprint", "");
            if (endpoint.isEmpty() || pin.isEmpty()) {
                feedback.setText("Open Settings to pair this phone with the ward gateway.");
                return;
            }
            String user = username.getText().toString().trim();
            String secret = password.getText().toString();
            if (user.isEmpty() || secret.isEmpty()) {
                feedback.setText("Enter a username and password.");
                return;
            }
            submit.setEnabled(false);
            settings.setEnabled(false);
            feedback.setText("Signing in…");
            new Thread(() -> {
                try {
                    ApiClient api = new ApiClient(endpoint, pin);
                    JSONObject reply = api.login(user, secret);
                    long latest = reply.getLong("latest_sequence");
                    MonitoringService.Session newSession = new MonitoringService.Session(
                            api, user, reply.getString("token"), 0);
                    newSession.cursor = Math.min(latest, saved.getLong(newSession.cursorKey, latest));
                    runOnUiThread(() -> {
                        if (isDestroyed() || isFinishing()) {
                            revoke(newSession);
                            return;
                        }
                        saved.edit().putString("address", api.address).putString("fingerprint", api.fingerprint)
                                .putString("username", user).putLong(newSession.cursorKey, newSession.cursor).apply();
                        password.setText("");
                        MonitoringService.signInNotice = "";
                        MonitoringService.session = newSession;
                        render();
                        if (hasWindowFocus() && MonitoringService.alertsEnabled(this)) {
                            withNotifications(false);
                        }
                    });
                } catch (Exception error) {
                    String message;
                    if (error instanceof IllegalArgumentException || error instanceof ApiClient.RequestError) {
                        message = error.getMessage();
                    } else if (error instanceof java.net.URISyntaxException) {
                        message = "Enter the Jetson HTTPS address, including the port.";
                    } else if (error instanceof SSLException) {
                        message = "Jetson certificate verification failed. Check the address and fingerprint.";
                    } else {
                        message = "Could not reach the gateway. Check Wi‑Fi, the address, and gateway status.";
                    }
                    runOnUiThread(() -> {
                        feedback.setText(message);
                        submit.setEnabled(true);
                        settings.setEnabled(true);
                    });
                }
            }, "vitalmind-sign-in").start();
        });
    }

    private void connectionSettings() {
        SharedPreferences saved = MonitoringService.preferences(this);
        LinearLayout card = card("Ward connection");
        add(card, text("Pair this phone once with the ward gateway on the same Wi‑Fi.", 14, MUTED, false), 8);
        EditText address = field(card, "Gateway address", "https://192.168.1.50:8443",
                saved.getString("address", ""), InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        EditText fingerprint = field(card, "Certificate fingerprint", "SHA-256 fingerprint from the gateway",
                saved.getString("fingerprint", ""), InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        TextView feedback = text("", 14, AMBER, false);
        feedback.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        add(card, feedback, 8);
        action(card, "Save connection", true).setOnClickListener(view -> {
            try {
                ApiClient api = new ApiClient(address.getText().toString(), fingerprint.getText().toString());
                saved.edit().putString("address", api.address).putString("fingerprint", api.fingerprint).apply();
                configuring = false;
                render();
            } catch (IllegalArgumentException error) {
                feedback.setText(error.getMessage());
            } catch (Exception error) {
                feedback.setText("Enter the HTTPS gateway address and its SHA-256 fingerprint.");
            }
        });
        action(content, "Test phone notification", false).setOnClickListener(view -> withNotifications(true));
        action(content, "Back to sign in", false).setOnClickListener(view -> {
            configuring = false;
            render();
        });
    }

    private void monitorView() {
        LinearLayout network = card("Connection");
        connection = text("", 16, TEAL, true);
        add(network, connection, 8);
        monitor = action(network, "Start monitoring", true);
        monitor.setOnClickListener(view -> {
            if (shown.monitoring) {
                stopService(new Intent(this, MonitoringService.class));
            } else {
                withNotifications(false);
            }
        });

        TextView heading = text("Patients", 24, INK, true);
        add(content, heading, 22);
        patientSummary = text("", 14, MUTED, false);
        add(content, patientSummary, 4);
        patients = new LinearLayout(this);
        patients.setOrientation(LinearLayout.VERTICAL);
        add(content, patients, 0);
        shownPatients = null;

        Button signOut = action(content, "Sign out", false);
        signOut.setOnClickListener(view -> {
            MonitoringService.Session closing = shown;
            MonitoringService.session = null;
            stopService(new Intent(this, MonitoringService.class));
            revoke(closing);
            render();
        });
        update();
    }

    private static void revoke(MonitoringService.Session closing) {
        new Thread(() -> {
            try {
                closing.api.logout(closing.token);
            } catch (Exception ignored) {
                // The local session is already closed and the remote token expires.
            }
        }, "vitalmind-sign-out").start();
    }

    private void withNotifications(boolean sendTest) {
        if (MonitoringService.alertsEnabled(this)) {
            if (sendTest) {
                MonitoringService.sendTest(this);
            } else if (MonitoringService.session != null) {
                startForegroundService(new Intent(this, MonitoringService.class));
            }
        } else if (Build.VERSION.SDK_INT >= 33
                && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                != android.content.pm.PackageManager.PERMISSION_GRANTED
                && !MonitoringService.preferences(this).getBoolean("notification_requested", false)) {
            testAfterPermission = sendTest;
            MonitoringService.preferences(this).edit().putBoolean("notification_requested", true).apply();
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, NOTIFICATION_REQUEST);
        } else {
            Intent settings = new Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS);
            settings.putExtra(Settings.EXTRA_APP_PACKAGE, getPackageName());
            startActivity(settings);
        }
    }

    @Override public void onRequestPermissionsResult(int request, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(request, permissions, results);
        if (request == NOTIFICATION_REQUEST && MonitoringService.alertsEnabled(this)) {
            withNotifications(testAfterPermission);
        }
    }

    private void update() {
        if (shown != MonitoringService.session) {
            render();
            return;
        }
        if (shown == null) {
            return;
        }
        boolean alertsEnabled = MonitoringService.alertsEnabled(this);
        display(connection, alertsEnabled || shown.monitoring ? shown.connection : "Notification permission needed");
        display(monitor, shown.monitoring ? "Pause monitoring"
                : alertsEnabled ? "Start monitoring" : "Enable notifications");
        JSONArray rows = shown.status == null ? null : shown.status.optJSONArray("patients");
        String snapshot = rows == null ? "" : rows.toString();
        if (!snapshot.equals(shownPatients)) {
            shownPatients = snapshot;
            renderPatients(rows);
        }
    }

    private void renderPatients(JSONArray rows) {
        patients.removeAllViews();
        if (rows == null) {
            display(patientSummary, "Waiting for the ward gateway.");
            return;
        }
        if (rows.length() == 0) {
            display(patientSummary, "No Jetsons registered.");
            return;
        }
        int connected = 0;
        for (int i = 0; i < rows.length(); i++) {
            JSONObject row = rows.optJSONObject(i);
            if (row == null) {
                continue;
            }
            String condition = row.optString("condition");
            if (!"offline".equals(condition)) {
                connected++;
            }
            addPatient(row, condition);
        }
        display(patientSummary, connected + " of " + rows.length() + " Jetsons connected");
    }

    private void addPatient(JSONObject row, String condition) {
        LinearLayout card = card(patients, row.optString("patient"));
        String room = row.optString("room");
        String location = room.toLowerCase(java.util.Locale.ROOT).startsWith("room ") ? room : "Room " + room;
        int age = row.optInt("age_years", -1);
        add(card, text(age < 0 ? location : location + " · Age " + age, 15, MUTED, false), 2);
        String label;
        switch (condition) {
            case "check_patient": label = "Check patient · Possible fall"; break;
            case "monitoring": label = "Monitoring"; break;
            case "waiting_for_data": label = "Waiting for sensor data"; break;
            default: label = "Jetson offline";
        }
        add(card, text(label, 15, "check_patient".equals(condition) ? AMBER : MUTED, true), 10);

        LinearLayout metrics = new LinearLayout(this);
        metrics.setOrientation(LinearLayout.HORIZONTAL);
        add(card, metrics, 14);
        addMetric(metrics, "Heart rate", measurement(row, "heart_rate_bpm", " bpm"));
        addMetric(metrics, "SpO₂", measurement(row, "spo2_percent", "%"));

        String cough = row.isNull("cough_last_2m") ? "Unavailable"
                : row.optBoolean("cough_last_2m") ? "Detected" : "None flagged";
        add(card, text("Cough · Last 2 min", 14, MUTED, false), 13);
        add(card, text(cough, 17, row.optBoolean("cough_last_2m") ? AMBER : INK, true), 2);
    }

    private void addMetric(LinearLayout metrics, String label, String value) {
        LinearLayout column = new LinearLayout(this);
        column.setOrientation(LinearLayout.VERTICAL);
        metrics.addView(column, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        add(column, text(label, 14, MUTED, false), 0);
        add(column, text(value, 22, INK, true), 3);
    }

    private String measurement(JSONObject row, String key, String units) {
        double value = row.optDouble(key);
        if (!Double.isFinite(value)) {
            return "—";
        }
        NumberFormat format = NumberFormat.getNumberInstance();
        format.setMaximumFractionDigits(1);
        return format.format(value) + units;
    }

    private void display(TextView label, String value) {
        if (!value.contentEquals(label.getText())) {
            label.setText(value);
        }
    }

    private LinearLayout card(String title) {
        return card(content, title);
    }

    private LinearLayout card(LinearLayout container, String title) {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setPadding(dp(18), dp(17), dp(18), dp(18));
        card.setBackground(surface(Color.WHITE, LINE, 20));
        add(container, card, 16);
        add(card, text(title, 19, INK, true), 0);
        return card;
    }

    private EditText field(LinearLayout card, String label, String hint, String value, int type) {
        TextView heading = text(label, 14, INK, true);
        add(card, heading, 12);
        EditText edit = new EditText(this);
        edit.setId(View.generateViewId());
        heading.setLabelFor(edit.getId());
        edit.setSingleLine(true);
        edit.setInputType(type);
        edit.setTextColor(INK);
        edit.setHintTextColor(MUTED);
        edit.setTextSize(15);
        edit.setPadding(dp(12), dp(12), dp(12), dp(12));
        edit.setBackground(surface(BACKGROUND, LINE, 10));
        edit.setHint(hint);
        edit.setText(value);
        add(card, edit, 5);
        return edit;
    }

    private Button action(LinearLayout container, String label, boolean primary) {
        Button button = new Button(this);
        button.setAllCaps(false);
        button.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        button.setTextSize(15);
        button.setText(label);
        button.setTextColor(primary ? Color.WHITE : TEAL);
        button.setBackgroundTintList(ColorStateList.valueOf(primary ? TEAL : Color.rgb(219, 235, 230)));
        button.setMinHeight(dp(48));
        add(container, button, 8);
        return button;
    }

    private TextView text(String value, int size, int color, boolean bold) {
        TextView view = new TextView(this);
        view.setText(value);
        view.setTextSize(size);
        view.setTextColor(color);
        if (bold) {
            view.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        }
        return view;
    }

    private GradientDrawable surface(int color, int stroke, int radius) {
        GradientDrawable drawable = new GradientDrawable();
        drawable.setColor(color);
        drawable.setCornerRadius(dp(radius));
        drawable.setStroke(dp(1), stroke);
        return drawable;
    }

    private void add(LinearLayout container, View view, int margin) {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        params.topMargin = dp(margin);
        container.addView(view, params);
    }

    private int dp(int value) {
        return Math.round(getResources().getDisplayMetrics().density * value);
    }
}
