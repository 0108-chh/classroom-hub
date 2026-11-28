"""桌面端接口自检：便签收发、链接识别、鉴权、翻页。不启动界面。"""
import json
import sys
import urllib.error
import urllib.request

sys.path.insert(0, "app")

import server as S

app = S.AppServer()
app.start()
base = f"http://127.0.0.1:{app.port}"
tok = app.store.token
results = []

# 从干净状态开始，免得上一轮的历史干扰计数
app.store.clear_notes()
with app._lock:
    app.notes = []
    app.note_idx = 0


def get(path):
    url = f"{base}{path}{'&' if '?' in path else '?'}t={tok}"
    with urllib.request.urlopen(url, timeout=8) as r:
        return json.loads(r.read())


def post(path, obj):
    req = urllib.request.Request(
        f"{base}{path}?t={tok}", method="POST",
        data=json.dumps(obj).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=8) as r:
        return json.loads(r.read())


def post_status(path, obj):
    try:
        post(path, obj)
        return 200
    except urllib.error.HTTPError as e:
        e.close()
        return e.code


def chk(name, cond, extra=""):
    results.append(bool(cond))
    print(("PASS  " if cond else "FAIL  ") + name + (("  -> " + str(extra)) if extra else ""))


st = get("/api/state")
chk("state 带 notes 字段", isinstance(st.get("notes"), list))
chk("state 带 note 字段", "note" in st)
chk("bus.total = 5", st["bus"].get("total") == 5, st["bus"].get("total"))
chk("配对串以 CB1 开头", st["pairing"].startswith("CB1|"), st["pairing"][:14])

r1 = post("/api/note", {"text": "看这个 https://www.example.com/a?x=1", "color": "amber"})
chk("单链接便签发出", r1.get("ok") and len(r1.get("urls", [])) == 1, r1.get("urls"))

t2 = "资料在这两个地方\nhttps://a.com/one\nhttps://b.cn/two?q=1"
r2 = post("/api/note", {"text": t2, "color": "sky"})
chk("多链接便签发出", r2.get("ok") and len(r2.get("urls", [])) == 2, r2.get("urls"))

st = get("/api/state")
chk("历史记到 2 条", len(st["notes"]) >= 2, len(st["notes"]))
cur = st["note"]
chk("当前在第 2 条", cur.get("total") == 2 and cur.get("index") == 1,
    (cur.get("total"), cur.get("index")))

nav = post("/api/note/nav", {"step": -1})
chk("向前翻到第 1 条", nav["note"]["index"] == 0)
nav = post("/api/note/nav", {"step": 9})
chk("翻页不越界", nav["note"]["index"] == 1)

cl = post("/api/note/close", {"x": 1})
chk("关掉一条还剩 1 条", cl["has"] is True and cl["note"]["total"] == 1)
cl = post("/api/note/close", {"x": 1})
chk("关完 has=false", cl["has"] is False)

chk("空内容返回 400", post_status("/api/note", {"text": "   "}) == 400)

o = post("/api/open-url", {"url": "file:///C:/Windows/System32/calc.exe"})
chk("拒绝 file:// 链接", o.get("ok") is False, o.get("error"))
o = post("/api/open-url", {"url": "javascript:alert(1)"})
chk("拒绝 javascript: 链接", o.get("ok") is False)

try:
    urllib.request.urlopen(f"{base}/api/state", timeout=5).close()
    chk("无 token 被拒", False)
except urllib.error.HTTPError as e:
    e.close()
    chk("无 token 被拒 403", e.code == 403, e.code)

print("\n%d / %d passed" % (sum(results), len(results)))
app.stop()
sys.exit(0 if all(results) else 1)
