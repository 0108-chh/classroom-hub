"""用 CDP 打开手机网页版，验证「便签 / 文件」切换和网页版发便签。"""
import json
import sys
import time
import urllib.parse
import urllib.request

import websocket

CDP = "http://127.0.0.1:9222"
results = []


def chk(name, cond, extra=""):
    results.append(bool(cond))
    print(("PASS  " if cond else "FAIL  ") + name + (("  -> " + str(extra)) if extra else ""))


def targets():
    with urllib.request.urlopen(CDP + "/json/list", timeout=5) as r:
        return json.loads(r.read())


class Page:
    def __init__(self, ws_url):
        self.ws = websocket.create_connection(ws_url, timeout=20)
        self.i = 0

    def call(self, method, **params):
        self.i += 1
        self.ws.send(json.dumps({"id": self.i, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == self.i:
                return msg

    def js(self, expr, wait=True):
        r = self.call("Runtime.evaluate", expression=expr,
                      returnByValue=True, awaitPromise=wait)
        res = r.get("result", {})
        if res.get("exceptionDetails"):
            return {"__error": json.dumps(res["exceptionDetails"], ensure_ascii=False)[:200]}
        return res.get("result", {}).get("value")

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass


# 拿到 token 和配对串
main = [t for t in targets() if (t.get("url") or "").endswith("/")][0]
mp = Page(main["webSocketDebuggerUrl"])
mp.call("Runtime.enable")
tok = mp.js("window.__FERRY_BOOT__ && window.__FERRY_BOOT__.token")
chk("主窗口拿到 token", bool(tok), (tok or "")[:6] + "…")

with urllib.request.urlopen(f"http://127.0.0.1:8900/api/state?t={tok}", timeout=6) as r:
    st = json.loads(r.read())
pair = st["pairing"]
chk("配对串是 CB1 格式", pair.startswith("CB1|"), pair[:16])

# 新开一个标签页加载手机页
url = f"http://127.0.0.1:8900/m?t={urllib.parse.quote(tok)}#{urllib.parse.quote(pair)}"
req = urllib.request.Request(CDP + "/json/new?" + urllib.parse.quote(url, safe=""), method="PUT")
with urllib.request.urlopen(req, timeout=10) as r:
    created = json.loads(r.read())
tid = created["id"]
time.sleep(3.5)

target = [t for t in targets() if t.get("id") == tid][0]
pp = Page(target["webSocketDebuggerUrl"])
pp.call("Runtime.enable")
pp.call("Emulation.setDeviceMetricsOverride", width=390, height=844,
        deviceScaleFactor=2, mobile=True)

# 等脚本起来
for _ in range(30):
    if pp.js("typeof window.__x === 'undefined' && document.querySelector('#tabs') !== null"):
        break
    time.sleep(0.3)
time.sleep(1.2)

chk("手机页加载出页签", pp.js("document.querySelectorAll('#tabs .tab').length") == 2)
chk("默认停在便签页", pp.js("document.querySelector('#paneNote').hidden") is False)
chk("文件页默认隐藏", pp.js("document.querySelector('#paneFile').hidden") is True)

# 切到文件页
pp.js("document.querySelectorAll('#tabs .tab')[1].click()")
time.sleep(0.5)
chk("切到文件页后便签页隐藏", pp.js("document.querySelector('#paneNote').hidden") is True)
chk("文件页显示出来", pp.js("document.querySelector('#paneFile').hidden") is False)

# 切回便签页
pp.js("document.querySelectorAll('#tabs .tab')[0].click()")
time.sleep(0.4)
chk("能切回便签页", pp.js("document.querySelector('#paneNote').hidden") is False)

# 颜色点
chk("颜色圆点渲染了 5 个", pp.js("document.querySelectorAll('#noteColors .c-dot').length") == 5)
pp.js("document.querySelectorAll('#noteColors .c-dot')[2].click()")
time.sleep(0.3)
chk("选中态跟着走", pp.js("document.querySelectorAll('#noteColors .c-dot.on').length") == 1)

# 快捷短语
chk("快捷短语渲染了", pp.js("document.querySelectorAll('#noteQuick .q-chip').length") >= 3)
pp.js("document.querySelectorAll('#noteQuick .q-chip')[0].click()")
time.sleep(0.3)
chk("点短语填进了输入框", bool(pp.js("document.querySelector('#noteInput').value")))

# 发一条便签（拦掉 fetch 只验证请求内容，不真的写历史太多）
pp.js("""
window.__sent = null;
const of = window.fetch;
window.fetch = function(u, o){
  if (String(u).includes('/api/m/note')) {
    window.__sent = {url: String(u), body: o && o.body};
  }
  return of.apply(this, arguments);
};
1
""")
pp.js("document.querySelector('#noteInput').value = '网页版测试 https://www.example.com/web'; 1")
pp.js("document.querySelector('#btnSendNote').click()")
time.sleep(1.5)
sent = pp.js("window.__sent")
chk("网页版发出了便签请求", bool(sent), str(sent)[:80])
if sent:
    chk("请求里带了正文", "网页版测试" in str(sent.get("body")), str(sent.get("body"))[:60])

time.sleep(1)
# 电脑端应该收到（历史里能找到）
with urllib.request.urlopen(f"http://127.0.0.1:8900/api/state?t={tok}", timeout=6) as r:
    st2 = json.loads(r.read())
found = [n for n in st2.get("notes", []) if "网页版测试" in (n.get("text") or "")]
chk("电脑端历史里收到这条便签", len(found) == 1, len(found))
if found:
    chk("电脑端把它识别出链接", found[0].get("urls") == ["https://www.example.com/web"], found[0].get("urls"))

# 主窗口便签列表：链接可点 + 调接口
mp.js("""
window.__c1 = [];
const of2 = window.fetch;
window.fetch = function(u, o){
  if (String(u).includes('/api/open-url')) { window.__c1.push(String(u));
    return Promise.resolve(new Response(JSON.stringify({ok:true}), {status:200})); }
  return of2.apply(this, arguments);
};
1
""")
time.sleep(2)
n_items = mp.js("document.querySelectorAll('#noteList .n-item').length")
chk("主窗口便签列表有内容", (n_items or 0) >= 1, n_items)
mp.js("const a = document.querySelector('#noteList [data-url]'); if (a) a.click(); 1")
time.sleep(1)
chk("主窗口点便签里的链接也会调打开接口", bool(mp.js("window.__c1")))

# 关掉临时标签页
try:
    urllib.request.urlopen(CDP + "/json/close/" + tid, timeout=5).read()
except Exception:
    pass
pp.close()
mp.close()

print("\n%d / %d passed" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
