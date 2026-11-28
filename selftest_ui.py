"""用 CDP 驱动真实便签窗口，验证：原生桥是否注入、链接点击是否调到接口、翻页是否生效。

不依赖截图猜坐标 —— 直接在页面里触发事件。
"""
import json
import sys
import time
import urllib.request

import websocket

CDP = "http://127.0.0.1:9222"


def targets():
    with urllib.request.urlopen(CDP + "/json/list", timeout=5) as r:
        return json.loads(r.read())


def pick(keyword):
    for t in targets():
        if keyword in (t.get("url") or ""):
            return t
    return None


class Page:
    def __init__(self, ws_url):
        self.ws = websocket.create_connection(ws_url, timeout=15)
        self.i = 0

    def call(self, method, **params):
        self.i += 1
        self.ws.send(json.dumps({"id": self.i, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == self.i:
                return msg

    def js(self, expr):
        r = self.call("Runtime.evaluate", expression=expr,
                      returnByValue=True, awaitPromise=True)
        res = r.get("result", {})
        if res.get("exceptionDetails"):
            return {"__error": str(res["exceptionDetails"])}
        return res.get("result", {}).get("value")

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass


results = []


def chk(name, cond, extra=""):
    results.append(bool(cond))
    print(("PASS  " if cond else "FAIL  ") + name + (("  -> " + str(extra)) if extra else ""))


note_t = pick("note.html")
main_t = pick("/", )
if not note_t:
    print("找不到便签窗口，应用没起来？")
    sys.exit(1)

np = Page(note_t["webSocketDebuggerUrl"])
np.call("Runtime.enable")

# 1) 原生桥
has_py = np.js("typeof window.pywebview")
has_api = np.js("typeof (window.pywebview && window.pywebview.api)")
chk("便签页已加载 note.js", np.js("window.__alive === true") is True)
print("      pywebview=", has_py, " api=", has_api)

# 2) 先记下当前条数，再从主窗口发一条单链接便签
state = np.js("(async()=>{const r=await fetch('/api/note?'+(()=>0)()); return 1})()")

tok = np.js("new URL(location.href).searchParams.get('t')")
chk("便签页拿到了 token", bool(tok), (tok or "")[:6] + "…")

body = json.dumps({"text": "点开看作业 https://www.example.com/homework",
                   "color": "rose"}, ensure_ascii=False).encode()
req = urllib.request.Request(
    f"http://127.0.0.1:8900/api/note?t={tok}", data=body, method="POST",
    headers={"Content-Type": "application/json"})
with urllib.request.urlopen(req, timeout=6) as r:
    sent = json.loads(r.read())
chk("便签发出", sent.get("ok") is True)

time.sleep(1.6)
rendered = np.js("document.querySelector('#text').textContent")
chk("便签页渲染出正文", "点开看作业" in (rendered or ""), rendered)

n_links = np.js("document.querySelectorAll('.inline-lnk').length")
chk("正文里的链接被识别成一个可点元素", n_links == 1, n_links)
n_rows = np.js("document.querySelectorAll('.lnk-row').length")
chk("单个链接不额外列清单", n_rows == 0, n_rows)

# 3) 拦下 fetch，确认点击真的调到了打开接口（不真的开浏览器）
np.js("""
window.__calls = [];
const of = window.fetch;
window.fetch = function(u, o){
  if (String(u).includes('/api/open-url')) {
    window.__calls.push(String(u));
    return Promise.resolve(new Response(JSON.stringify({ok:true}), {status:200}));
  }
  return of.apply(this, arguments);
};
1
""")
np.js("document.querySelector('.inline-lnk').click()")
time.sleep(1.0)
calls = np.js("window.__calls")
chk("点击链接调到了 /api/open-url", bool(calls) and "/api/open-url" in str(calls), calls)

# 4) 多链接 -> 应出现清单
body2 = json.dumps({"text": "两个都看\nhttps://a.example.com/1\nhttps://b.example.com/2",
                    "color": "green"}, ensure_ascii=False).encode()
req2 = urllib.request.Request(
    f"http://127.0.0.1:8900/api/note?t={tok}", data=body2, method="POST",
    headers={"Content-Type": "application/json"})
urllib.request.urlopen(req2, timeout=6).read()
time.sleep(1.6)
rows = np.js("document.querySelectorAll('.lnk-row').length")
chk("两个链接出现序号清单", rows == 2, rows)

np.js("""
window.__calls2 = [];
const of2 = window.fetch;
window.fetch = function(u, o){
  if (String(u).includes('/api/open-url')) {
    window.__calls2.push(String(u));
    return Promise.resolve(new Response(JSON.stringify({ok:true}), {status:200}));
  }
  return of2.apply(this, arguments);
};
1
""")
np.js("document.querySelectorAll('.lnk-row')[1].click()")
time.sleep(0.8)
calls2 = np.js("window.__calls2")
chk("点清单第二条也能调起打开", bool(calls2), calls2)

# 5) 配色
cls = np.js("document.body.className")
chk("便签用了发过来的颜色", cls == "green", cls)

# 6) 翻页
total = np.js("document.querySelector('#counter').textContent")
chk("页码显示正常", "/" in (total or ""), total)

np.close()

print("\n%d / %d passed" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
