package com.classroom.hub.remote;

import android.annotation.SuppressLint;
import android.content.ClipData;
import android.content.Intent;
import android.database.Cursor;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.OpenableColumns;
import android.text.Editable;
import android.text.TextWatcher;
import android.view.Gravity;
import android.view.LayoutInflater;
import android.view.View;
import android.view.ViewGroup;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;
import android.widget.Toast;

import androidx.activity.result.ActivityResultLauncher;
import androidx.activity.result.contract.ActivityResultContracts;
import androidx.appcompat.app.AppCompatActivity;

import org.json.JSONObject;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

public class MainActivity extends AppCompatActivity implements RemoteBus.Listener {

    private static final int REQ_ADD = 21;
    private static final String[] COLOR_KEYS = {"amber", "rose", "sky", "green", "violet"};
    private static final String[] COLOR_VALS = {"#FFF6CF", "#FFE6EC", "#E2EEFF", "#DFF6E6", "#ECE4FF"};
    private static final String[] PHRASES = {
            "请翻到第 12 页", "听力马上开始，请安静", "这道题再听一遍", "课间休息，可以离开座位"
    };

    private DeviceStore store;
    private List<Device> devices = new ArrayList<>();
    private RemoteBus bus;
    private LinearLayout deviceList;
    private LinearLayout uploadList;
    private EditText input;
    private TextView linkPill;
    private TextView tabNote;
    private TextView tabFile;
    private View paneNote;
    private View paneFile;
    private String color = "amber";
    private boolean fileTab = false;
    private int uploadSeq = 0;

    private final Handler main = new Handler(Looper.getMainLooper());
    private final Map<String, Set<String>> expectAck = new HashMap<>();

    private final ActivityResultLauncher<String[]> filePicker =
            registerForActivityResult(new ActivityResultContracts.OpenMultipleDocuments(), uris -> {
                if (uris == null || uris.isEmpty()) {
                    return;
                }
                sendFiles(uris);
            });

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_main);

        store = new DeviceStore(this);
        devices = store.devices();
        deviceList = findViewById(R.id.deviceList);
        uploadList = findViewById(R.id.uploadList);
        input = findViewById(R.id.input);
        linkPill = findViewById(R.id.linkPill);
        tabNote = findViewById(R.id.tabNote);
        tabFile = findViewById(R.id.tabFile);
        paneNote = findViewById(R.id.paneNote);
        paneFile = findViewById(R.id.paneFile);

        bus = new RemoteBus(this);
        bus.start();
        bus.watch(devices);

        input.setText(store.draft());
        input.addTextChangedListener(new TextWatcher() {
            @Override
            public void beforeTextChanged(CharSequence s, int a, int b, int c) {
            }

            @Override
            public void onTextChanged(CharSequence s, int a, int b, int c) {
            }

            @Override
            public void afterTextChanged(Editable s) {
                store.setDraft(s.toString());
            }
        });

        findViewById(R.id.btnAdd).setOnClickListener(v ->
                startActivityForResult(new Intent(this, AddDeviceActivity.class), REQ_ADD));
        findViewById(R.id.btnSend).setOnClickListener(v -> sendNote());
        findViewById(R.id.btnPickFile).setOnClickListener(v -> filePicker.launch(new String[]{"*/*"}));

        tabNote.setOnClickListener(v -> switchTab(false));
        tabFile.setOnClickListener(v -> switchTab(true));

        buildPhrases();
        buildColors();
        renderDevices();
        switchTab(false);
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == REQ_ADD && resultCode == RESULT_OK && data != null) {
            Device d = new Device(
                    data.getStringExtra("id"),
                    data.getStringExtra("key"),
                    data.getStringExtra("name"),
                    data.getStringExtra("token"));
            if (d.valid()) {
                boolean added = store.add(d);
                devices = store.devices();
                bus.watch(devices);
                renderDevices();
                Toast.makeText(this, added ? "已绑定 " + d.displayName()
                                : "已更新 " + d.displayName(),
                        Toast.LENGTH_SHORT).show();
            }
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        onLinkCount(bus == null ? 0 : bus.onlineLinks(), RemoteBus.BROKERS.length);
    }

    // ---------------- 页签 ----------------
    private void switchTab(boolean file) {
        fileTab = file;
        paneNote.setVisibility(file ? View.GONE : View.VISIBLE);
        paneFile.setVisibility(file ? View.VISIBLE : View.GONE);
        tabNote.setBackgroundResource(file ? R.drawable.bg_pill_gray : R.drawable.bg_pill_blue);
        tabNote.setTextColor(file ? 0xFF6B7385 : 0xFF2F6BFF);
        tabNote.setTypeface(null, file ? android.graphics.Typeface.NORMAL
                : android.graphics.Typeface.BOLD);
        tabFile.setBackgroundResource(file ? R.drawable.bg_pill_blue : R.drawable.bg_pill_gray);
        tabFile.setTextColor(file ? 0xFF2F6BFF : 0xFF6B7385);
        tabFile.setTypeface(null, file ? android.graphics.Typeface.BOLD
                : android.graphics.Typeface.NORMAL);
    }

    // ---------------- 设备列表 ----------------
    @SuppressLint("SetTextI18n")
    private void renderDevices() {
        deviceList.removeAllViews();
        findViewById(R.id.emptyHint).setVisibility(devices.isEmpty() ? View.VISIBLE : View.GONE);

        for (Device d : devices) {
            View row = LayoutInflater.from(this).inflate(R.layout.row_device, deviceList, false);
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            lp.bottomMargin = dp(7);
            row.setLayoutParams(lp);

            CheckBox cb = row.findViewById(R.id.cb);
            cb.setChecked(d.checked);
            cb.setOnCheckedChangeListener((v, checked) -> d.checked = checked);

            ((TextView) row.findViewById(R.id.name)).setText(d.displayName());
            TextView sub = row.findViewById(R.id.sub);
            String tail = d.online ? "在线" : "离线";
            if (!d.canUpload()) {
                tail += " · 需重扫才能传文件";
            }
            sub.setText("设备号 " + d.id + " · " + tail);
            sub.setTextColor(d.online ? 0xFF0F9D63 : 0xFF8B94A6);
            row.findViewById(R.id.dot).setBackgroundResource(
                    d.online ? R.drawable.bg_dot_green : R.drawable.bg_dot_gray);

            row.findViewById(R.id.del).setOnClickListener(v -> {
                new androidx.appcompat.app.AlertDialog.Builder(this)
                        .setMessage("移除「" + d.displayName() + "」？")
                        .setNegativeButton("取消", null)
                        .setPositiveButton("移除", (dd, w) -> {
                            store.remove(d.id);
                            bus.unwatch(d.channel());
                            devices = store.devices();
                            renderDevices();
                        })
                        .show();
            });
            deviceList.addView(row);
        }
    }

    private List<Device> targets() {
        List<Device> out = new ArrayList<>();
        for (Device d : devices) {
            if (d.checked) {
                out.add(d);
            }
        }
        return out;
    }

    // ---------------- 短语 / 颜色 ----------------
    private void buildPhrases() {
        LinearLayout box = findViewById(R.id.phrases);
        for (String p : PHRASES) {
            TextView t = new TextView(this);
            t.setText(p);
            t.setTextSize(11.5f);
            t.setTextColor(0xFF475063);
            t.setBackgroundResource(R.drawable.bg_chip);
            t.setPadding(dp(12), dp(5), dp(12), dp(5));
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            lp.rightMargin = dp(7);
            t.setLayoutParams(lp);
            t.setGravity(Gravity.CENTER);
            t.setOnClickListener(v -> {
                String cur = input.getText().toString().trim();
                input.setText(cur.isEmpty() ? p : cur + "\n" + p);
                input.setSelection(input.getText().length());
            });
            box.addView(t);
        }
    }

    private void buildColors() {
        LinearLayout box = findViewById(R.id.colors);
        for (int i = 0; i < COLOR_KEYS.length; i++) {
            final String key = COLOR_KEYS[i];
            View dot = new View(this);
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(dp(26), dp(26));
            lp.rightMargin = dp(10);
            dot.setLayoutParams(lp);
            dot.setTag(key);
            dot.setOnClickListener(v -> {
                color = key;
                paintColors();
            });
            box.addView(dot);
        }
        paintColors();
    }

    private void paintColors() {
        LinearLayout box = findViewById(R.id.colors);
        for (int i = 0; i < box.getChildCount(); i++) {
            View dot = box.getChildAt(i);
            String key = (String) dot.getTag();
            GradientDrawable g = new GradientDrawable();
            g.setShape(GradientDrawable.OVAL);
            g.setColor(android.graphics.Color.parseColor(COLOR_VALS[i]));
            boolean sel = key.equals(color);
            g.setStroke(dp(sel ? 2.5f : 1f),
                    sel ? android.graphics.Color.parseColor("#2F6BFF") : 0xFFE1E6EF);
            dot.setBackground(g);
        }
    }

    // ---------------- 发便签（走 MQTT，不依赖隧道） ----------------
    private void sendNote() {
        String text = input.getText().toString().trim();
        if (text.isEmpty()) {
            Toast.makeText(this, "先写点内容再发", Toast.LENGTH_SHORT).show();
            return;
        }
        List<Device> list = targets();
        if (list.isEmpty()) {
            Toast.makeText(this, "请先勾选要发送的电脑", Toast.LENGTH_SHORT).show();
            return;
        }
        if (bus.onlineLinks() == 0) {
            Toast.makeText(this, "公网通道还没连上，请稍等几秒再试", Toast.LENGTH_LONG).show();
            return;
        }

        String id = UUID.randomUUID().toString().replace("-", "").substring(0, 12);
        try {
            JSONObject o = new JSONObject();
            o.put("v", 1);
            o.put("t", "note");
            o.put("id", id);
            o.put("text", text);
            o.put("color", color);
            o.put("ts", System.currentTimeMillis() / 1000);
            o.put("from", "老师的手机");
            Set<String> chans = new HashSet<>();
            for (Device d : list) {
                chans.add(d.channel());
            }
            expectAck.put(id, chans);
            bus.send(list, o.toString());
            Toast.makeText(this, "已发往 " + list.size() + " 台电脑", Toast.LENGTH_SHORT).show();
            input.setText("");
            store.setDraft("");

            final String noteId = id;
            final int total = chans.size();
            main.postDelayed(() -> {
                Set<String> left = expectAck.remove(noteId);
                if (left != null && !left.isEmpty()) {
                    Toast.makeText(MainActivity.this,
                            "已显示 " + (total - left.size()) + "/" + total
                                    + " 台（其余电脑可能离线）",
                            Toast.LENGTH_LONG).show();
                }
            }, 3200);
        } catch (Exception e) {
            Toast.makeText(this, "发送失败：" + e.getMessage(), Toast.LENGTH_LONG).show();
        }
    }

    // ---------------- 传文件（走 HTTP 分片） ----------------
    private void sendFiles(List<Uri> uris) {
        List<Device> list = targets();
        if (list.isEmpty()) {
            Toast.makeText(this, "请先勾选要发送的电脑", Toast.LENGTH_SHORT).show();
            return;
        }
        Device dev = null;
        for (Device d : list) {
            if (d.canUpload()) {
                dev = d;
                break;
            }
        }
        if (dev == null) {
            Toast.makeText(this, "这台电脑还没绑定上传令牌，请重新扫码绑定",
                    Toast.LENGTH_LONG).show();
            return;
        }
        if (bus.hubOf(dev.channel()) == null) {
            Toast.makeText(this, "还没拿到电脑地址，等几秒再试", Toast.LENGTH_LONG).show();
            return;
        }

        for (Uri uri : uris) {
            String name = queryName(uri);
            long size = querySize(uri);
            View row = addUploadRow(name);
            ProgressBar bar = row.findViewById(R.id.upBar);
            TextView pct = row.findViewById(R.id.upPct);
            TextView state = row.findViewById(R.id.upState);

            FileUploader.upload(this, bus, dev, uri, name, size, new FileUploader.Cb() {
                @Override
                public void onProgress(long sent, long total) {
                    main.post(() -> {
                        int p = total > 0 ? (int) Math.min(100, sent * 100 / total) : 0;
                        bar.setProgress(p);
                        pct.setText(p + "%");
                    });
                }

                @Override
                public void onDone(String n) {
                    main.post(() -> {
                        bar.setProgress(100);
                        pct.setText("100%");
                        state.setText("已送达");
                        state.setTextColor(0xFF0F9D63);
                        Toast.makeText(MainActivity.this, "「" + n + "」已传到电脑",
                                Toast.LENGTH_SHORT).show();
                    });
                }

                @Override
                public void onError(String n, String message) {
                    main.post(() -> {
                        state.setText("失败：" + message);
                        state.setTextColor(0xFFD93B3B);
                        Toast.makeText(MainActivity.this,
                                "「" + n + "」传输失败：" + message, Toast.LENGTH_LONG).show();
                    });
                }
            });
        }
    }

    @SuppressLint("SetTextI18n")
    private View addUploadRow(String name) {
        findViewById(R.id.uploadEmpty).setVisibility(View.GONE);
        LinearLayout wrap = new LinearLayout(this);
        wrap.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.bottomMargin = dp(10);
        wrap.setLayoutParams(lp);
        wrap.setId(View.generateViewId());

        LinearLayout top = new LinearLayout(this);
        top.setOrientation(LinearLayout.HORIZONTAL);
        top.setGravity(Gravity.CENTER_VERTICAL);

        TextView title = new TextView(this);
        title.setText(name);
        title.setTextSize(12.5f);
        title.setTextColor(0xFF171C26);
        title.setSingleLine(true);
        title.setEllipsize(android.text.TextUtils.TruncateAt.MIDDLE);
        LinearLayout.LayoutParams tlp = new LinearLayout.LayoutParams(
                0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        title.setLayoutParams(tlp);

        TextView pct = new TextView(this);
        pct.setId(R.id.upPct);
        pct.setText("0%");
        pct.setTextSize(11.5f);
        pct.setTextColor(0xFF2F6BFF);
        pct.setGravity(Gravity.END);

        top.addView(title);
        top.addView(pct);

        ProgressBar bar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        bar.setId(R.id.upBar);
        bar.setMax(100);
        bar.setProgress(0);
        LinearLayout.LayoutParams blp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(6));
        blp.topMargin = dp(6);
        bar.setLayoutParams(blp);

        TextView state = new TextView(this);
        state.setId(R.id.upState);
        state.setText("传输中…");
        state.setTextSize(11f);
        state.setTextColor(0xFF8B94A6);
        LinearLayout.LayoutParams slp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        slp.topMargin = dp(4);
        state.setLayoutParams(slp);

        wrap.addView(top);
        wrap.addView(bar);
        wrap.addView(state);
        uploadList.addView(wrap, 0);
        uploadSeq++;
        return wrap;
    }

    private String queryName(Uri uri) {
        String name = null;
        try (Cursor c = getContentResolver().query(uri, null, null, null, null)) {
            if (c != null && c.moveToFirst()) {
                int i = c.getColumnIndex(OpenableColumns.DISPLAY_NAME);
                if (i >= 0) {
                    name = c.getString(i);
                }
            }
        } catch (Exception ignored) {
        }
        if (name == null || name.isEmpty()) {
            name = "file-" + System.currentTimeMillis();
        }
        return name;
    }

    private long querySize(Uri uri) {
        try (Cursor c = getContentResolver().query(uri, null, null, null, null)) {
            if (c != null && c.moveToFirst()) {
                int i = c.getColumnIndex(OpenableColumns.SIZE);
                if (i >= 0 && !c.isNull(i)) {
                    return c.getLong(i);
                }
            }
        } catch (Exception ignored) {
        }
        return 0;
    }

    // ---------------- RemoteBus 回调 ----------------
    @Override
    public void onLinkCount(int online, int total) {
        main.post(() -> {
            linkPill.setText(online > 0 ? "通道正常 · " + online + " 路" : "连接中…");
            linkPill.setBackgroundResource(online > 0 ? R.drawable.bg_pill_green : R.drawable.bg_pill_gray);
            linkPill.setTextColor(online > 0 ? 0xFF0F9D63 : 0xFF6B7385);
        });
    }

    @Override
    public void onPresence(String channel, String name, boolean online) {
        main.post(() -> {
            boolean changed = false;
            for (Device d : devices) {
                if (d.channel().equals(channel)) {
                    if (d.online != online) {
                        changed = true;
                    }
                    d.online = online;
                    if ((d.name == null || d.name.trim().isEmpty()) && name != null && !name.isEmpty()) {
                        d.name = name;
                        store.save(devices);
                    }
                }
            }
            if (changed) {
                renderDevices();
            }
        });
    }

    @Override
    public void onAck(String channel, String noteId) {
        main.post(() -> {
            Set<String> left = expectAck.get(noteId);
            if (left != null && left.remove(channel) && left.isEmpty()) {
                expectAck.remove(noteId);
                Toast.makeText(this, "便签已送达并显示", Toast.LENGTH_SHORT).show();
            }
        });
    }

    @Override
    public void onHub(String channel, String name, String lan, String tunnel) {
        main.post(() -> {
            for (Device d : devices) {
                if (d.channel().equals(channel)) {
                    if (d.online != true) {
                        d.online = true;
                    }
                    if ((d.name == null || d.name.trim().isEmpty()) && name != null && !name.isEmpty()) {
                        d.name = name;
                        store.save(devices);
                    }
                }
            }
            renderDevices();
        });
    }

    @Override
    protected void onDestroy() {
        if (bus != null) {
            bus.stop();
        }
        super.onDestroy();
    }

    private int dp(float v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }
}
