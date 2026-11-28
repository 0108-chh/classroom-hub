"""全局配置：应用信息、公共消息节点、路径与端口。

本应用把「班级便签」与「文件摆渡」合成一个：老师手机发一条便签（或链接），
电脑立刻以置顶便签纸弹出；发文件则落到本机摆渡箱里。

两者共用**同一套设备身份 + 同一条信道**，所以扫码绑定一次就够，
之后便签和文件都走这条绑定，不再需要扫码。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "课堂摆渡"
APP_ID = "ClassroomHub"
VERSION = "1.0.0"
APP_VERSION = VERSION

# 公共 MQTT 节点（免注册、无广告）。桌面端把全部 TCP 链路连上，
# 哪条通都能广播地址、收便签；手机端用 WebSocket 连同一批节点，任一条通即可。
# 只要两端能连上其中任意一个节点，信道就成立。
#
# 最后一条 mqtt.eclipseprojects.io 是特意补的：它的 WebSocket 走标准 443 端口，
# 学校 / 公司网络经常只放行 80 与 443，8084 / 8884 / 8081 这类端口会被直接拦掉。
BROKERS: list[tuple[str, int]] = [
    ("broker-cn.emqx.io", 1883),        # 国内直连优先
    ("broker.emqx.io", 1883),
    ("broker.hivemq.com", 1883),
    ("test.mosquitto.org", 1883),
    ("mqtt.eclipseprojects.io", 1883),
]

# 手机端（浏览器）用的 WebSocket 地址，必须与上面同源同节点，否则会话不互通。
BROKER_WSS: list[dict] = [
    {"host": "broker-cn.emqx.io", "url": "wss://broker-cn.emqx.io:8084/mqtt"},
    {"host": "broker.emqx.io", "url": "wss://broker.emqx.io:8084/mqtt"},
    {"host": "broker.hivemq.com", "url": "wss://broker.hivemq.com:8884/mqtt"},
    {"host": "test.mosquitto.org", "url": "wss://test.mosquitto.org:8081"},
    {"host": "mqtt.eclipseprojects.io", "url": "wss://mqtt.eclipseprojects.io:443/mqtt"},
]

# 主题根。cb1 = classroom bridge 1，便签与文件共用。
TOPIC_ROOT = "cb1"

# 分片大小：单请求 4MB。Cloudflare 免费隧道对单请求体约 100MB 有限制，
# 分片之后任意大的文件都能走公网，且弱网断开可以接着传。
CHUNK_SIZE = 4 * 1024 * 1024

PORT_START = 8900
PORT_END = 8999

# 桌面端地址在信道上广播的间隔（秒）。retained 消息本身保证新订阅者立刻收到，
# 这里只是防止某些公共节点丢弃 retained。
HUB_REFRESH = 45

# 便签浮层宽（DIP）与最多保留条数
NOTE_W = 356
NOTE_MAX_Q = 12

NOTE_COLORS = ("amber", "rose", "sky", "green", "violet")


def app_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS"))
    return Path(__file__).resolve().parent


def data_dir() -> Path:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    d = Path(base) / APP_ID
    d.mkdir(parents=True, exist_ok=True)
    return d


def default_box() -> Path:
    """默认摆渡箱：文档\\课堂摆渡。

    老版本「文件摆渡」留下的箱子如果还在，直接沿用，
    免得升级之后老师找不到之前收到的文件。
    """
    home = os.path.expanduser("~")
    docs = None
    for name in ("Documents", "文档"):
        p = Path(home) / name
        if p.is_dir():
            docs = p
            break
    base = docs or Path(home)
    legacy = base / "文件摆渡"
    if legacy.is_dir():
        return legacy
    return base / APP_NAME


def static_dir() -> Path:
    return app_root() / "static"
