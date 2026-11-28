"""公网消息总线：多条公共 MQTT 节点并发连接，任一条通即可。

一条信道同时承担两件事：

  便签（走 MQTT 直达，不依赖隧道，所以断网换地址也照样弹）
  ── 订阅 cb1/<chan>/in    收老师发来的便签 / 链接
  ── 发布 cb1/<chan>/ack   送达回执，手机端据此显示「已显示」

  文件寻址（告诉手机「我这会儿在哪个地址」）
  ── 发布 cb1/<chan>/hub   当前 lan / tunnel 地址（retained，地址一变就重发）
  ── 订阅 cb1/<chan>/hello 手机上线时索要地址
  ── 订阅 cb1/<chan>/ph    手机在不在线

  两端共用的状态
  ── 发布 cb1/<chan>/st    自身在线状态（retained + 遗嘱，掉线自动变离线）

这样手机端记住的是「信道」，不是地址；地址怎么变都还能找回来。
"""
from __future__ import annotations

import json
import secrets
import threading
import time
from collections import OrderedDict
from typing import Callable

import paho.mqtt.client as mqtt

from config import BROKERS, VERSION
from identity import topic_root


class Bus:
    def __init__(self, device_id: str, device_key: str,
                 get_hub: Callable[[], dict],
                 on_note: Callable[[dict], None] | None = None,
                 on_status: Callable[[dict[str, str]], None] | None = None,
                 on_phone: Callable[[dict], None] | None = None) -> None:
        self.base = topic_root(device_id, device_key)
        self.get_hub = get_hub
        self.on_note = on_note or (lambda d: None)
        self.on_status = on_status or (lambda s: None)
        self.on_phone = on_phone or (lambda d: None)
        self.clients: dict[str, mqtt.Client] = {}
        self.states: dict[str, str] = {h: "connecting" for h, _ in BROKERS}
        self.name = ""
        # 同一条便签会被手机同时发到多个节点，本机也就可能收到多份，按 id 去重
        self._seen: OrderedDict[str, None] = OrderedDict()
        self._lock = threading.Lock()
        self._started = False

    # ---------- 生命周期 ----------
    def start(self, name: str) -> None:
        self.name = name
        if self._started:
            self.publish_hub()
            self.publish_state()
            return
        self._started = True
        for host, port in BROKERS:
            c = mqtt.Client(
                mqtt.CallbackAPIVersion.VERSION2,
                client_id=f"cb-{secrets.token_hex(4)}",
                protocol=mqtt.MQTTv311,
                clean_session=True,
            )
            c.reconnect_delay_set(1, 25)
            c.on_connect = lambda cl, u, fl, rc, pr, host=host: self._on_connect(cl, host, rc)
            c.on_disconnect = lambda cl, u, fl, rc, pr, host=host: self._on_disconnect(host)
            c.on_message = self._on_message
            c.will_set(f"{self.base}/st", self._state_payload(False), qos=1, retain=True)
            self.clients[host] = c
            try:
                c.connect_async(host, port, keepalive=45)
                c.loop_start()
            except Exception:
                self.states[host] = "error"
            time.sleep(0.05)

    def stop(self) -> None:
        for host, c in list(self.clients.items()):
            try:
                c.publish(f"{self.base}/st", self._state_payload(False), qos=1, retain=True)
                c.disconnect()
                c.loop_stop()
            except Exception:
                pass
        self.clients.clear()
        self._started = False

    def set_name(self, name: str) -> None:
        self.name = name
        self.publish_hub()
        self.publish_state()

    # ---------- 负载 ----------
    def _state_payload(self, online: bool) -> str:
        return json.dumps({
            "v": 1, "t": "st", "on": online, "name": self.name,
            "app": VERSION, "ts": int(time.time()),
        }, ensure_ascii=False)

    def _hub_payload(self) -> str:
        try:
            hub = self.get_hub()
        except Exception:
            hub = {}
        hub.update({"v": 1, "t": "hub", "name": self.name,
                    "app": VERSION, "ts": int(time.time())})
        return json.dumps(hub, ensure_ascii=False)

    def publish_hub(self) -> int:
        """把当前地址广播出去，返回成功投递的节点数。"""
        payload = self._hub_payload()
        ok = 0
        for host, c in self.clients.items():
            if self.states.get(host) != "online":
                continue
            try:
                c.publish(f"{self.base}/hub", payload, qos=1, retain=True)
                ok += 1
            except Exception:
                pass
        return ok

    def publish_state(self) -> int:
        """重发一次在线状态，顺带清掉可能被节点丢弃的 retained。"""
        payload = self._state_payload(True)
        ok = 0
        for host, c in self.clients.items():
            if self.states.get(host) != "online":
                continue
            try:
                c.publish(f"{self.base}/st", payload, qos=1, retain=True)
                ok += 1
            except Exception:
                pass
        return ok

    def online_count(self) -> int:
        return sum(1 for s in self.states.values() if s == "online")

    # ---------- 回调 ----------
    def _set_state(self, host: str, state: str) -> None:
        if self.states.get(host) == state:
            return
        self.states[host] = state
        try:
            self.on_status(dict(self.states))
        except Exception:
            pass

    def _on_connect(self, client: mqtt.Client, host: str, rc) -> None:
        ok = getattr(rc, "value", rc) == 0
        if not ok:
            self._set_state(host, "error")
            return
        try:
            client.subscribe(f"{self.base}/in", qos=1)
            client.subscribe(f"{self.base}/hello", qos=1)
            client.subscribe(f"{self.base}/ph", qos=1)
            client.publish(f"{self.base}/st", self._state_payload(True), qos=1, retain=True)
            client.publish(f"{self.base}/hub", self._hub_payload(), qos=1, retain=True)
        except Exception:
            pass
        self._set_state(host, "online")

    def _on_disconnect(self, host: str) -> None:
        self._set_state(host, "offline")

    def _on_message(self, client, userdata, msg) -> None:
        topic = msg.topic
        if topic.endswith("/in"):
            self._handle_note(client, msg)
            return
        if topic.endswith("/hello"):
            # 手机端刚上线：立刻回一次地址，不必等 retained 生效
            try:
                client.publish(f"{self.base}/hub", self._hub_payload(), qos=1, retain=True)
            except Exception:
                pass
            try:
                self.on_phone({"event": "hello", "ts": int(time.time())})
            except Exception:
                pass
            return
        if topic.endswith("/ph"):
            try:
                data = json.loads(msg.payload.decode("utf-8"))
            except Exception:
                return
            if isinstance(data, dict):
                try:
                    self.on_phone(data)
                except Exception:
                    pass

    def _handle_note(self, client, msg) -> None:
        try:
            data = json.loads(msg.payload.decode("utf-8"))
        except Exception:
            return
        if not isinstance(data, dict) or data.get("t") != "note":
            return
        nid = str(data.get("id") or "")
        if not nid:
            return
        with self._lock:
            if nid in self._seen:
                return
            self._seen[nid] = None
            while len(self._seen) > 400:
                self._seen.popitem(last=False)
        try:
            self.on_note(data)
        except Exception:
            pass
        # 回执：手机端据此显示「已送达并显示」
        try:
            client.publish(f"{self.base}/ack",
                           json.dumps({"v": 1, "t": "ack", "id": nid,
                                       "ok": True, "name": self.name,
                                       "ts": int(time.time())}, ensure_ascii=False), qos=0)
        except Exception:
            pass
