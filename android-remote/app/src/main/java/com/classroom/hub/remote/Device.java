package com.classroom.hub.remote;

import org.json.JSONObject;

/** 一台被绑定的电脑。绑一次永久有效，之后不用再扫码。 */
public class Device {
    public String id = "";
    public String key = "";
    public String name = "";
    /** 文件上传要用的访问令牌，从二维码里的页面地址中解析出来 */
    public String token = "";
    public boolean online;
    public boolean checked = true;

    public Device() {
    }

    public Device(String id, String key, String name) {
        this.id = id;
        this.key = key;
        this.name = name == null ? "" : name;
    }

    public Device(String id, String key, String name, String token) {
        this(id, key, name);
        this.token = token == null ? "" : token;
    }

    public String channel() {
        return Pairing.channelId(id, key);
    }

    public String displayName() {
        return name == null || name.trim().isEmpty() ? "电脑 " + id : name;
    }

    public boolean canUpload() {
        return token != null && !token.isEmpty();
    }

    public JSONObject toJson() {
        try {
            JSONObject o = new JSONObject();
            o.put("id", id);
            o.put("key", key);
            o.put("name", name);
            o.put("token", token);
            return o;
        } catch (Exception e) {
            return new JSONObject();
        }
    }

    public static Device fromJson(JSONObject o) {
        return new Device(o.optString("id"), o.optString("key"),
                o.optString("name"), o.optString("token"));
    }

    public boolean valid() {
        return id != null && id.length() >= 4 && key != null && key.length() >= 6;
    }
}
