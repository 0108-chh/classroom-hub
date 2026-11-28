# 课堂摆渡

> 老师的手机上打一行字、贴一个链接，或者挑几个文件发过去，教室里的电脑立刻弹出置顶便签，文件直接落到摆渡箱里。
>
> **扫一次码，绑定永久有效。** 之后手机打开 App 就能直接发，不用再扫；公网地址变了也照样找得到。

它是「班级便签屏」和「文件摆渡」两个项目的合并版：便签和文件共用同一套设备身份、同一条信道、
同一个二维码，所以只需要绑定一次。

```
            手机 App（安卓）            网页版（扫码即用）
                  │                          │
                  │  ① 便签 / 链接            │
                  ├──── 公共 MQTT 节点 ───────┤   （不依赖公网地址，直达）
                  │  ② 文件                   │
                  └──── HTTP 分片直传 ────────┘   （局域网直连 / 公网隧道）
                              │
                              ▼
                     这台电脑 · 课堂摆渡
                     ├─ 置顶便签纸（盖住投影）
                     └─ 摆渡箱（收到的文件）
```

## 下载

从 [Releases](https://github.com/0108-chh/classroom-hub/releases/latest) 拿现成的，不用自己编译：

| 文件 | 说明 | 大小 |
|---|---|---|
| [`classroom-hub-1.0.0.exe`](https://github.com/0108-chh/classroom-hub/releases/latest/download/classroom-hub-1.0.0.exe) | 电脑端，双击即用 | 25 MB |
| [`classroom-hub-1.0.0.apk`](https://github.com/0108-chh/classroom-hub/releases/latest/download/classroom-hub-1.0.0.apk) | 手机端，扫码绑定一次 | 5.7 MB |

公网中转组件 `cloudflared.exe`（53 MB）不放在仓库里。第一次开启公网中转时会自动下载到
`%APPDATA%\ClassroomHub\bin\`；想离线用就从 Release 附件里拿，手动放到 exe 旁边的 `tools/` 目录。

> 只在安卓平板上当便签屏用、不需要电脑端的那套，还是看老仓库
> [classroom-note-screen](https://github.com/0108-chh/classroom-note-screen)。

## 组成

| 目录 | 是什么 | 运行环境 |
|---|---|---|
| `app/` | 电脑端（一个 exe，便签 + 文件 + 托盘常驻） | Windows 10/11 + WebView2 |
| `android-remote/` | 手机 App（发便签 / 传文件，绑定后永久免扫码） | Android 7.0+ |
| `app/static/m.*` | 网页版（扫码直接在浏览器用，可「添加到主屏幕」） | 任意手机浏览器 |

## 三种用法

### 1. 手机 App（推荐，绑定一次永久有效）

1. 电脑上双击 `课堂摆渡.exe`，主窗口里就有二维码。
2. 手机装 `课堂摆渡.apk`，点「+ 添加设备」→ 扫电脑上的二维码。
3. 之后**不用再扫码**了。打开 App 直接就是已绑定状态，看到绿点就能发。

App 里顶部有两个页签：

- **发便签** — 打字、选颜色、点发送。电脑上立刻弹一张置顶便签纸。
- **传文件** — 选文件（可多选任意格式），显示每份的进度，传完落到电脑的摆渡箱。

### 2. 网页版（临时用一下，或者 iPhone）

用手机相机扫电脑上的二维码，直接打开网页版。同样有两个页签。
选「添加到主屏幕」之后，图标和 App 差不多，配对信息也会一直留着，下次打开不用重扫。

### 3. 在电脑上操作

主窗口右侧是摆渡箱：可以把文件拖进去，手机就能下载；也可以点「打开文件夹」到资源管理器里处理。
左侧「最近便签」留着所有发过来的便签，里面的链接可以直接点开。

## 发链接会怎样

手机发的内容里如果有网址，电脑端会自动认出来：

- **一个链接** — 便签上那段网址本身就是蓝色的，鼠标点一下在默认浏览器里打开。
- **多个链接** — 正文下面再列一份编号清单，每条一行，点哪条开哪条。
- 网址后面紧跟着中文也没关系（`https://a.com/x请查收` 只会认到 `https://a.com/x`）。

电脑不会自作主张帮你弹浏览器 —— 投影的时候突然跳窗口太打断上课，所以交给老师自己点。

## 通信协议

两端必须逐字节一致，改协议要三处一起改（`app/identity.py`、`Pairing.java`、`m.js`）。

```
channel = sha256("设备号:密钥").hex()[0:20]
配对串  = CB1|<设备号>|<密钥>|base32(电脑名)        ← 二维码内容（也兼容旧的 FF1）

cb1/<channel>/in      手机 → 电脑   便签（JSON）
cb1/<channel>/ack     电脑 → 手机   已显示的送达回执
cb1/<channel>/st      双方在线状态（retained + 遗嘱，掉线自动变离线）
cb1/<channel>/hub     电脑 → 手机   当前地址（lan / tunnel，retained）
cb1/<channel>/hello   手机 → 电脑   问「你在哪」，电脑立刻回一次 hub
cb1/<channel>/ph      手机 → 电脑   手机在线心跳
```

- 便签走 MQTT 直达，**不依赖公网地址**，所以哪怕隧道断了、地址换了，便签照样能弹出来。
- 文件走 HTTP 分片（4MB 一片，多路并发），一条片断了只重传这一片。
- 5 个公共节点**并发连接**（`broker-cn.emqx.io`、`broker.emqx.io`、`broker.hivemq.com`、
  `test.mosquitto.org`、`mqtt.eclipseprojects.io`），任一条通即可。
  最后一条的 WebSocket 走标准 443 端口，学校 / 公司网络只放行 80 与 443 时能派上用场。
- 同一条便签会被发到多个节点，电脑端按 `id` 去重，不会重复弹。

## 常驻与退出

- 关掉主窗口只是收进右下角托盘，MQTT、HTTP 服务、隧道都还在跑。
- 托盘右键 → 退出，或在面板里退出，才会真正停下来。
- 开机自启：`Win+R` → 输入 `shell:startup` → 把 exe 的快捷方式丢进去。

## 从源码构建

### 电脑端

需要 Python 3.10+。

```bash
pip install -r requirements.txt
python app/main.py        # 开发运行
python build_exe.py       # 打包 -> dist/课堂摆渡.exe（顺带把 cloudflared 摆到 dist/tools/）
```

`tools/cloudflared.exe` 是公网中转组件。放在 exe 旁边的 `tools/` 里就会直接用；
没有的话，第一次开公网中转时会自动下载到 `%APPDATA%\ClassroomHub\bin\`。

### 手机 App

需要 JDK 17、Android SDK 34、Gradle 8.7。先写 `android-remote/local.properties`：

```properties
sdk.dir=C:\\path\\to\\Android\\Sdk
```

```bash
cd android-remote && gradle assembleDebug
# 产物：app/build/outputs/apk/debug/app-debug.apk
```

## 自检脚本

改完代码跑一遍，三条链路都有覆盖：

```bash
python selftest_api.py     # HTTP 接口、链接识别、鉴权、翻页
python selftest_mqtt.py    # 便签经公共节点到电脑 + 回执 + 去重（需要联网）
python selftest_ui.py      # 用 CDP 驱动真实便签窗口（需要应用以调试端口启动）
python selftest_web.py     # 手机网页版的页签与发送
```

`selftest_ui.py` / `selftest_web.py` 需要应用带调试端口启动：

```bash
set WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--remote-debugging-port=9222
python app/main.py
```

## 已知限制

- 消息走**公共免费 MQTT 节点**，未做端到端加密。信道名由设备号 + 密钥哈希得出（不可枚举），
  但课堂提示语这类内容没问题，不要用来传敏感信息。
- 二维码里含密钥，别贴到公开的地方。
- 公共节点是共享的，极端情况下会限流或短暂不可用；并发连 5 个就是为了兜底。
  它们都不提供 SLA —— 想要绝对稳定，把 `BROKERS` 换成自建 Mosquitto 并启用 TLS。
- 便签只支持纯文本 + 5 种底色，不做富文本 / 图片。
- 从旧版「文件摆渡」升级过来的手机，配对串还能用（认 `FF1`），但**没有上传令牌**，
  传文件会提示重新扫码 —— 扫一次就好。

## License

MIT
