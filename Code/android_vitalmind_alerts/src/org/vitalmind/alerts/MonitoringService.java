package org.vitalmind.alerts;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.media.AudioAttributes;
import android.media.RingtoneManager;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
import org.json.JSONArray;
import org.json.JSONObject;

import java.time.OffsetDateTime;
import java.time.ZoneId;
import java.time.format.DateTimeFormatter;
import java.time.format.FormatStyle;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

public final class MonitoringService extends Service {
    private static final String STATUS_CHANNEL = "monitoring";
    private static final String ALERT_CHANNEL = "fall_advisories";
    private static final int FOREGROUND_ID = 1;
    private static final int ALERT_ID = 2;
    private static final int TEST_ID = 3;

    // Authentication lives in memory. The event cursor survives app restarts.
    static volatile Session session;
    static String signInNotice = "";

    static final class Session {
        final ApiClient api;
        final String token;
        final String cursorKey;
        volatile long cursor;
        boolean monitoring;
        String connection = "Signed in · Monitoring paused";
        JSONObject status;

        Session(ApiClient api, String username, String token, long cursor) {
            this.api = api;
            this.token = token;
            this.cursorKey = "ward/" + api.address + "/" + api.fingerprint + "/" + username;
            this.cursor = cursor;
        }
    }

    private final Handler main = new Handler(Looper.getMainLooper());
    private ScheduledExecutorService worker;
    private Session active;
    private boolean stopping;
    private PowerManager.WakeLock wakeLock;

    static SharedPreferences preferences(Context context) {
        return context.getSharedPreferences("vitalmind_alerts", Context.MODE_PRIVATE);
    }

    static void setupChannels(Context context) {
        NotificationChannel monitoring = new NotificationChannel(STATUS_CHANNEL,
                "Monitoring status", NotificationManager.IMPORTANCE_LOW);
        monitoring.setDescription("Shows when this phone is listening to VitalMind");
        NotificationChannel alerts = new NotificationChannel(ALERT_CHANNEL,
                "Fall advisories", NotificationManager.IMPORTANCE_HIGH);
        alerts.setDescription("Possible falls reported by the Jetson");
        alerts.setSound(RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION),
                new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_NOTIFICATION).build());
        alerts.enableVibration(true);
        alerts.setLockscreenVisibility(Notification.VISIBILITY_PRIVATE);
        NotificationManager manager = context.getSystemService(NotificationManager.class);
        manager.createNotificationChannel(monitoring);
        manager.createNotificationChannel(alerts);
    }

    static boolean alertsEnabled(Context context) {
        NotificationManager manager = context.getSystemService(NotificationManager.class);
        return manager.areNotificationsEnabled()
                && manager.getNotificationChannel(ALERT_CHANNEL).getImportance()
                != NotificationManager.IMPORTANCE_NONE
                && (Build.VERSION.SDK_INT < 33 || context.checkSelfPermission(
                        Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED);
    }

    static void sendTest(Context context) {
        context.getSystemService(NotificationManager.class).notify(TEST_ID,
                alert(context, "VitalMind test notification",
                        "This checks notification delivery on this phone."));
    }

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        if (worker != null) {
            return START_NOT_STICKY;
        }
        active = session;
        setupChannels(this);
        if (active == null || !alertsEnabled(this)) {
            stopSelf();
            return START_NOT_STICKY;
        }
        active.monitoring = true;
        active.connection = "Connecting to ward gateway…";
        startForeground(FOREGROUND_ID, monitoringNotification(active.connection));
        PowerManager power = getSystemService(PowerManager.class);
        wakeLock = power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "VitalMind:Monitoring");
        wakeLock.acquire(TimeUnit.HOURS.toMillis(12));
        worker = Executors.newSingleThreadScheduledExecutor();
        Session current = active;
        worker.scheduleWithFixedDelay(() -> poll(current), 0, 2, TimeUnit.SECONDS);
        return START_NOT_STICKY;
    }

    private void poll(Session current) {
        try {
            JSONObject result = current.api.status(current.token, current.cursor);
            main.post(() -> accept(current, result));
        } catch (ApiClient.RequestError error) {
            main.post(() -> {
                if (!isActive(current)) {
                    return;
                }
                if (error.status == 401) {
                    signInNotice = "Your session expired. Sign in to resume monitoring.";
                    session = null;
                    stopping = true;
                    stopSelf();
                } else {
                    connection(current, "Gateway error · Retrying", null);
                }
            });
        } catch (Exception error) {
            main.post(() -> {
                if (isActive(current)) {
                    connection(current, "Ward gateway unreachable · Retrying", null);
                }
            });
        }
    }

    private boolean isActive(Session current) {
        return !stopping && session == current && active == current;
    }

    private void accept(Session current, JSONObject result) {
        if (!isActive(current)) {
            return;
        }
        if (!alertsEnabled(this)) {
            connection(current, "Notifications blocked · Open Android settings", result);
            return;
        }
        connection(current, "Connected to ward gateway", result);
        JSONArray events = result.optJSONArray("events");
        if (events == null) {
            return;
        }
        NotificationManager manager = getSystemService(NotificationManager.class);
        for (int i = 0; i < events.length(); i++) {
            JSONObject event = events.optJSONObject(i);
            long sequence = event == null ? -1 : event.optLong("sequence", -1);
            if (sequence <= current.cursor) {
                continue;
            }
            String detected = formatTime(event.optString("detected_at"));
            String patient = event.optString("patient", "Patient");
            String room = event.optString("room", "");
            String location = room.toLowerCase(java.util.Locale.ROOT).startsWith("room ") ? room : "Room " + room;
            String message = patient + (room.isEmpty() ? "" : " · " + location) + ". Check the patient.";
            if (!detected.isEmpty()) {
                message += " Reported " + detected + ".";
            }
            manager.notify(current.cursorKey + "/" + sequence, ALERT_ID,
                    alert(this, "Possible fall", message));
            current.cursor = sequence;
            preferences(this).edit().putLong(current.cursorKey, sequence).apply();
        }
    }

    private void connection(Session current, String description, JSONObject status) {
        current.status = status;
        if (!description.equals(current.connection)) {
            current.connection = description;
            getSystemService(NotificationManager.class).notify(FOREGROUND_ID,
                    monitoringNotification(description));
        }
    }

    private static PendingIntent openApp(Context context) {
        Intent intent = new Intent(context, MainActivity.class);
        intent.addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        return PendingIntent.getActivity(context, 0, intent,
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
    }

    private Notification monitoringNotification(String status) {
        Notification.Builder builder = new Notification.Builder(this, STATUS_CHANNEL)
                .setSmallIcon(R.drawable.ic_notification)
                .setContentTitle("VitalMind monitoring")
                .setContentText(status)
                .setContentIntent(openApp(this))
                .setOngoing(true);
        if (Build.VERSION.SDK_INT >= 31) {
            builder.setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_IMMEDIATE);
        }
        return builder.build();
    }

    private static Notification alert(Context context, String title, String message) {
        return new Notification.Builder(context, ALERT_CHANNEL)
                .setSmallIcon(R.drawable.ic_notification)
                .setContentTitle(title)
                .setContentText(message)
                .setStyle(new Notification.BigTextStyle().bigText(message))
                .setContentIntent(openApp(context))
                .setCategory(Notification.CATEGORY_ALARM)
                .setVisibility(Notification.VISIBILITY_PRIVATE)
                .setAutoCancel(true)
                .build();
    }

    static String formatTime(String stamp) {
        try {
            return OffsetDateTime.parse(stamp).atZoneSameInstant(ZoneId.systemDefault())
                    .format(DateTimeFormatter.ofLocalizedDateTime(FormatStyle.SHORT));
        } catch (java.time.DateTimeException error) {
            return "";
        }
    }

    @Override public void onDestroy() {
        stopping = true;
        if (worker != null) {
            worker.shutdownNow();
        }
        if (wakeLock != null && wakeLock.isHeld()) {
            wakeLock.release();
        }
        if (active != null) {
            active.monitoring = false;
            active.status = null;
            active.connection = "Signed in · Monitoring paused";
        }
        stopForeground(STOP_FOREGROUND_REMOVE);
        super.onDestroy();
    }

    @Override public IBinder onBind(Intent intent) {
        return null;
    }
}
