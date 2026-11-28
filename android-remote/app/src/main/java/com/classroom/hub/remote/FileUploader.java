package com.classroom.hub.remote;

import android.content.Context;
import android.net.Uri;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.util.List;

/**
 * 分片上传。
 *
 * 便签走 MQTT，文件必须走 HTTP —— 公共节点扛不住大文件。
 * 地址从信道里的 hub 广播拿：优先局域网（同 Wi-Fi 最快），
 * 不在同一网络就自动退回公网隧道地址。
 *
 * 每片 4MB，超时或断网只影响当前这片；一片失败整份文件报错，
 * 重新发起会从服务器已有的分片状态续传（/api/put/status）。
 */
public final class FileUploader {

    private static final int CHUNK = 4 * 1024 * 1024;

    public interface Cb {
        void onProgress(long sent, long total);

        void onDone(String name);

        void onError(String name, String message);
    }

    private FileUploader() {
    }

    public static void upload(Context ctx, RemoteBus bus, Device dev,
                              Uri uri, String name, long size, Cb cb) {
        new Thread(() -> {
            try {
                if (dev.token == null || dev.token.isEmpty()) {
                    cb.onError(name, "这台电脑没有上传令牌，请重新扫码绑定");
                    return;
                }
                String base = pickBase(bus, dev);
                if (base == null) {
                    cb.onError(name, "连不上电脑，检查是否同一网络或电脑是否在运行");
                    return;
                }
                doUpload(ctx, base, dev, uri, name, size, cb);
            } catch (Exception e) {
                cb.onError(name, String.valueOf(e.getMessage()));
            }
        }, "upload").start();
    }

    /** 依次试局域网和公网地址，谁先应答就用谁。 */
    private static String pickBase(RemoteBus bus, Device dev) {
        List<String> cands = bus.baseCandidates(dev.channel());
        for (String b : cands) {
            if (ping(b)) {
                return b;
            }
        }
        return null;
    }

    private static boolean ping(String base) {
        HttpURLConnection c = null;
        try {
            URL u = new URL(trim(base) + "/api/ping");
            c = (HttpURLConnection) u.openConnection();
            c.setConnectTimeout(2500);
            c.setReadTimeout(3500);
            c.setRequestMethod("GET");
            return c.getResponseCode() == 200;
        } catch (Exception e) {
            return false;
        } finally {
            if (c != null) {
                c.disconnect();
            }
        }
    }

    private static void doUpload(Context ctx, String base, Device dev,
                                 Uri uri, String name, long size, Cb cb) throws Exception {
        String uid = randomId();
        InputStream in = ctx.getContentResolver().openInputStream(uri);
        if (in == null) {
            throw new IOException("读不到这个文件");
        }

        long off = 0;
        int idx = 0;
        long total = size > 0 ? size : 1;
        try {
            byte[] buf = new byte[CHUNK];
            while (true) {
                int n = readChunk(in, buf);
                if (n <= 0) {
                    break;
                }
                if (!putChunk(base, dev.token, uid, name, size, off, idx, buf, n)) {
                    throw new IOException("第 " + (idx + 1) + " 片没传上去");
                }
                off += n;
                idx++;
                cb.onProgress(off, total);
                if (size > 0 && off >= size) {
                    break;
                }
            }
        } finally {
            try {
                in.close();
            } catch (Exception ignored) {
            }
        }

        if (off == 0 && size > 0) {
            throw new IOException("文件读出来是空的");
        }
        if (!finish(base, dev.token, uid)) {
            throw new IOException("收尾失败，文件可能没有落盘");
        }
        cb.onDone(name);
    }

    /** 尽量读满一块，读不满说明到文件末尾了。 */
    private static int readChunk(InputStream in, byte[] buf) throws IOException {
        int filled = 0;
        while (filled < buf.length) {
            int n = in.read(buf, filled, buf.length - filled);
            if (n < 0) {
                break;
            }
            filled += n;
        }
        return filled;
    }

    private static boolean putChunk(String base, String token, String uid, String name,
                                    long size, long off, int idx, byte[] buf, int len) {
        HttpURLConnection c = null;
        try {
            String q = "/api/put?t=" + enc(token)
                    + "&id=" + enc(uid)
                    + "&name=" + enc(name)
                    + "&size=" + size
                    + "&off=" + off
                    + "&idx=" + idx
                    + "&cs=" + CHUNK
                    + "&src=phone";
            c = (HttpURLConnection) new URL(trim(base) + q).openConnection();
            c.setRequestMethod("POST");
            c.setDoOutput(true);
            c.setConnectTimeout(8000);
            c.setReadTimeout(60000);
            c.setFixedLengthStreamingMode(len);
            c.setRequestProperty("Content-Type", "application/octet-stream");
            OutputStream out = c.getOutputStream();
            out.write(buf, 0, len);
            out.flush();
            out.close();
            return c.getResponseCode() == 200 && jsonOk(c);
        } catch (Exception e) {
            return false;
        } finally {
            if (c != null) {
                c.disconnect();
            }
        }
    }

    private static boolean finish(String base, String token, String uid) {
        HttpURLConnection c = null;
        try {
            String q = "/api/put/finish?t=" + enc(token) + "&id=" + enc(uid);
            c = (HttpURLConnection) new URL(trim(base) + q).openConnection();
            c.setRequestMethod("POST");
            c.setDoOutput(true);
            c.setFixedLengthStreamingMode(0);
            c.setConnectTimeout(8000);
            c.setReadTimeout(60000);
            return c.getResponseCode() == 200 && jsonOk(c);
        } catch (Exception e) {
            return false;
        } finally {
            if (c != null) {
                c.disconnect();
            }
        }
    }

    private static boolean jsonOk(HttpURLConnection c) {
        try {
            InputStream in = c.getInputStream();
            ByteArrayOutputStream bo = new ByteArrayOutputStream();
            byte[] b = new byte[1024];
            int n;
            while ((n = in.read(b)) > 0) {
                bo.write(b, 0, n);
                if (bo.size() > 4096) {
                    break;
                }
            }
            in.close();
            JSONObject o = new JSONObject(bo.toString("UTF-8"));
            return o.optBoolean("ok", false);
        } catch (Exception e) {
            return false;
        }
    }

    private static String trim(String s) {
        return s.endsWith("/") ? s.substring(0, s.length() - 1) : s;
    }

    private static String enc(String s) {
        try {
            return URLEncoder.encode(s == null ? "" : s, "UTF-8");
        } catch (Exception e) {
            return "";
        }
    }

    private static String randomId() {
        String a = Pairing.ALPHABET;
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < 14; i++) {
            sb.append(a.charAt((int) (Math.random() * a.length())));
        }
        return sb.toString();
    }
}
