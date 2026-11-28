"""端到端自检：模拟手机往信道发一条便签，看桌面端收没收到、回执发没发。

这条链路是便签的核心 —— 不依赖隧道，只走公共 MQTT 节点。
"""
import json
import sys
import time
import uuid

sys.path.insert(0, "app")

import paho.mqtt.client as mqtt

import server as S
from identity import channel_id

app = S.AppServer()
app.start()
ch = channel_id(app.store.device_id, app.store.device_key)
app.store.clear_notes()

got_ack = []
ack_client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                         client_id="selftest-ack-" + uuid.uuid4().hex[:6])
ack_client.on_message = lambda c, u, m: got_ack.append(m.payload.decode("utf-8"))
ack_client.connect("broker-cn.emqx.io", 1883, keepalive=30)
ack_client.loop_start()
ack_client.subscribe(f"cb1/{ch}/ack", qos=1)
time.sleep(1.5)

note_id = "selftest" + uuid.uuid4().hex[:8]
payload = json.dumps({
    "v": 1, "t": "note", "id": note_id,
    "text": "课间注意安全\nhttps://www.example.com/notice",
    "color": "sky", "ts": int(time.time()), "from": "自检脚本",
}, ensure_ascii=False)

pub = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                  client_id="selftest-pub-" + uuid.uuid4().hex[:6])
pub.connect("broker-cn.emqx.io", 1883, keepalive=30)
pub.loop_start()
info = pub.publish(f"cb1/{ch}/in", payload, qos=1)
info.wait_for_publish(timeout=8)

# 等桌面端收下来
deadline = time.time() + 12
hit = None
while time.time() < deadline:
    for n in app.store.notes():
        if n.get("id") == note_id:
            hit = n
            break
    if hit:
        break
    time.sleep(0.4)

results = []
def chk(name, cond, extra=""):
    results.append(bool(cond))
    print(("PASS  " if cond else "FAIL  ") + name + (("  -> " + str(extra)) if extra else ""))

chk("桌面端通过 MQTT 收到便签", hit is not None)
if hit:
    chk("正文完整", "课间注意安全" in hit.get("text", ""), hit.get("text", "")[:24])
    chk("从正文里认出链接", hit.get("urls") == ["https://www.example.com/notice"], hit.get("urls"))
    chk("颜色保留", hit.get("color") == "sky", hit.get("color"))

# 回执
time.sleep(1.5)
chk("手机端收到送达回执", any(note_id in a for a in got_ack), got_ack[:1])

# 去重：同一条再发两次，历史里也只应有一条
for _ in range(2):
    pub.publish(f"cb1/{ch}/in", payload, qos=1)
time.sleep(3)
dup = [n for n in app.store.notes() if n.get("id") == note_id]
chk("重复投递只记一条", len(dup) == 1, len(dup))

app.stop()
try:
    ack_client.loop_stop(); ack_client.disconnect()
    pub.loop_stop(); pub.disconnect()
except Exception:
    pass

print("\n%d / %d passed" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
