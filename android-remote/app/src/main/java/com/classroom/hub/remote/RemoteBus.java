package com.classroom.hub.remote;

import android.util.Log;

import org.eclipse.paho.client.mqttv3.IMqttDeliveryToken;
import org.eclipse.paho.client.mqttv3.MqttCallbackExtended;
import org.eclipse.paho.client.mqttv3.MqttClient;
import org.eclipse.paho.client.mqttv3.MqttConnectOptions;
import org.eclipse.paho.client.mqttv3.MqttMessage;
import org.eclipse.paho.client.mqttv3.persist.MemoryPersistence;
import org.json.JSONObject;

import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.CopyOnWriteArraySet;

/**
 * 控制端的公网总线。
 *
 * 一条信道（cb1/&lt;channel&gt;）同时干两件事：
 *   - 便签：往 .../in 发，电脑收到就弹浮层，并往 .../ack 回执
 *   - 寻址：订阅 .../hub 拿电脑当前的 lan / tunnel 地址，文件上传就往那儿发
 *
 * 手机端的配对信息来自扫码，永久存在 SharedPreferences，
 * 之后打开 App 直接就是已绑定状态，不用再扫码。
 */
public final class RemoteBus {

    private static final String TAG = "RemoteBus";

    public interface Listener {
        void onLinkCount(int online, int total);

        void onPresence(String channel, String name, boolean online);

        void onAck(String channel, String noteId);

        /** 电脑广播了当前地址。lan / tunnel 可能有一个为空。 */
        void onHub(String channel, String name, String lan, String tunnel);
    }

    public static final String[][] BROKERS = {
            {"broker-cn.emqx.io", "1883"},
            {"broker.emqx.io", "1883"},
            {"broker.hivemq.com", "1883"},
            {"test.mosquitto.org", "1883"},
            {"mqtt.eclipseprojects.io", "1883"},
    };

    private final Listener listener;
    private final Map<String, MqttClient> clients = new LinkedHashMap<>();
    private final Map<String, String> linkState = new LinkedHashMap<>();
    private final Set<String> subscribed = new CopyOnWriteArraySet<>();
    private final Map<String, JSONObject> hubs = new LinkedHashMap<>();
    private volatile boolean started;
    private Thread heartbeat;

    public RemoteBus(Listener l) {
        this.listener = l;
        for (String[] b : BROKERS) {
            linkState.put(b[0], "connecting");
        }
    }

    public int onlineLinks() {
        int n = 0;
        synchronized (linkState) {
            for (String s : linkState.values()) {
                if ("online".equals(s)) {
                    n++;
                }
            }
        }
        return n;
    }

    public int totalLinks() {
        return BROKERS.length;
    }

    public void start() {
        if (started) {
            return;
        }
        started = true;
        for (String[] b : BROKERS) {
            new Thread(() -> connect(b[0], b[1]), "rbus-" + b[0]).start();
        }
        heartbeat = new Thread(this::beat, "rbus-hb");
        heartbeat.setDaemon(true);
        heartbeat.start();
    }

    /** 每 40 秒给自己绑定的信道报一次在线，电脑端据此点亮绿点。 */
    private void beat() {
        while (started) {
            try {
                Thread.sleep(40000);
            } catch (InterruptedException e) {
                return;
            }
            for (String ch : subscribed) {
                publishAll(ch, "ph", presence(), true);
            }
        }
    }

    private String presence() {
        try {
            JSONObject o = new JSONObject();
            o.put("on", true);
            o.put("name", "老师的手机");
            o.put("ts", System.currentTimeMillis() / 1000);
            return o.toString();
        } catch (Exception e) {
            return "{\"on\":true}";
        }
    }

    private void connect(String host, String port) {
        try {
            String cid = "cb-" + Pairing.randomCode(3) + System.currentTimeMillis() % 100000;
            MqttClient c = new MqttClient("tcp://" + host + ":" + port, cid, new MemoryPersistence());
            MqttConnectOptions o = new MqttConnectOptions();
            o.setMqttVersion(MqttConnectOptions.MQTT_VERSION_3_1_1);
            o.setCleanSession(true);
            o.setAutomaticReconnect(true);
            o.setKeepAliveInterval(45);
            o.setConnectionTimeout(12);
            c.setCallback(new MqttCallbackExtended() {
                @Override
                public void connectComplete(boolean reconnect, String serverURI) {
                    mark(host, "online");
                    for (String ch : subscribed) {
                        safeSubscribe(c, ch);
                        hello(ch);
                    }
                }

                @Override
                public void connectionLost(Throwable cause) {
                    mark(host, "offline");
                }

                @Override
                public void messageArrived(String topic, MqttMessage message) {
                    handle(topic, message);
                }

                @Override
                public void deliveryComplete(IMqttDeliveryToken token) {
                }
            });
            synchronized (clients) {
                clients.put(host, c);
            }
            c.connect(o);
        } catch (Exception e) {
            Log.w(TAG, "connect fail " + host + " " + e);
            mark(host, "error");
        }
    }

    private void safeSubscribe(MqttClient c, String channel) {
        try {
            c.subscribe("cb1/" + channel + "/st", 1);
            c.subscribe("cb1/" + channel + "/ack", 1);
            c.subscribe("cb1/" + channel + "/hub", 1);
        } catch (Exception ignored) {
        }
    }

    /** 给这些设备的信道订阅状态、回执、地址。 */
    public void watch(List<Device> devices) {
        for (Device d : devices) {
            String ch = d.channel();
            if (ch.isEmpty() || !subscribed.add(ch)) {
                continue;
            }
            synchronized (clients) {
                for (MqttClient c : clients.values()) {
                    safeSubscribe(c, ch);
                }
            }
            hello(ch);
            publishAll(ch, "ph", presence(), true);
        }
    }

    public void unwatch(String channel) {
        subscribed.remove(channel);
        synchronized (hubs) {
            hubs.remove(channel);
        }
    }

    /** 问电脑「你现在在哪」，电脑收到会立刻重发一次 hub。 */
    public void hello(String channel) {
        publishAll(channel, "hello", "1", false);
    }

    private void publishAll(String channel, String leaf, String payload, boolean retain) {
        byte[] body = payload.getBytes(StandardCharsets.UTF_8);
        synchronized (clients) {
            for (Map.Entry<String, MqttClient> e : clients.entrySet()) {
                if (!"online".equals(linkState.get(e.getKey()))) {
                    continue;
                }
                try {
                    MqttMessage m = new MqttMessage(body);
                    m.setQos(1);
                    m.setRetained(retain);
                    e.getValue().publish("cb1/" + channel + "/" + leaf, m);
                } catch (Exception ignored) {
                }
            }
        }
    }

    private void handle(String topic, MqttMessage msg) {
        try {
            if (!topic.startsWith("cb1/")) {
                return;
            }
            String rest = topic.substring(4);
            int slash = rest.indexOf('/');
            if (slash <= 0) {
                return;
            }
            String ch = rest.substring(0, slash);
            String leaf = rest.substring(slash + 1);
            JSONObject o = new JSONObject(new String(msg.getPayload(), StandardCharsets.UTF_8));

            if ("st".equals(leaf)) {
                listener.onPresence(ch, o.optString("name", ""), o.optBoolean("on", false));
            } else if ("ack".equals(leaf)) {
                listener.onAck(ch, o.optString("id", ""));
            } else if ("hub".equals(leaf)) {
                synchronized (hubs) {
                    hubs.put(ch, o);
                }
                listener.onHub(ch, o.optString("name", ""),
                        o.optString("lan", ""), o.optString("tunnel", ""));
            }
        } catch (Exception ignored) {
        }
    }

    /** 电脑广播的地址；没收到过就返回 null。 */
    public JSONObject hubOf(String channel) {
        synchronized (hubs) {
            return hubs.get(channel);
        }
    }

    /**
     * 按「优先局域网、其次公网」的顺序给出可用地址。
     * 局域网是同 Wi-Fi 时最快；公网是跨网络时唯一能用的。
     */
    public List<String> baseCandidates(String channel) {
        List<String> out = new ArrayList<>();
        JSONObject h = hubOf(channel);
        if (h != null) {
            String lan = h.optString("lan", "");
            String tun = h.optString("tunnel", "");
            if (lan != null && !lan.isEmpty()) {
                out.add(lan);
            }
            if (tun != null && !tun.isEmpty()) {
                out.add(tun);
            }
        }
        return out;
    }

    /**
     * 广播一条便签给多台设备，返回真正投递出去的链路数。
     */
    public int send(List<Device> devices, String noteJson) {
        int sent = 0;
        byte[] body = noteJson.getBytes(StandardCharsets.UTF_8);
        for (Device d : devices) {
            String topic = "cb1/" + d.channel() + "/in";
            synchronized (clients) {
                for (Map.Entry<String, MqttClient> e : clients.entrySet()) {
                    if (!"online".equals(linkState.get(e.getKey()))) {
                        continue;
                    }
                    try {
                        MqttMessage m = new MqttMessage(body);
                        m.setQos(1);
                        e.getValue().publish(topic, m);
                        sent++;
                    } catch (Exception ignored) {
                    }
                }
            }
        }
        return sent;
    }

    private void mark(String host, String state) {
        boolean changed;
        synchronized (linkState) {
            changed = !state.equals(linkState.get(host));
            linkState.put(host, state);
        }
        if (changed) {
            listener.onLinkCount(onlineLinks(), totalLinks());
        }
    }

    public List<String> hostsStatus() {
        List<String> out = new ArrayList<>();
        synchronized (linkState) {
            for (Map.Entry<String, String> e : linkState.entrySet()) {
                out.add(e.getKey() + " " + e.getValue());
            }
        }
        return out;
    }

    public void stop() {
        started = false;
        if (heartbeat != null) {
            heartbeat.interrupt();
        }
        synchronized (clients) {
            for (MqttClient c : clients.values()) {
                try {
                    c.disconnectForcibly(200, 200, false);
                } catch (Exception ignored) {
                }
            }
            clients.clear();
        }
    }
}
