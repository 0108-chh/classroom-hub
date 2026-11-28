"""内置 HTTP 服务：桌面端界面 + 手机端页面 + 文件收发。

一条服务同时伺候两边：
  - 桌面窗口（pywebview，同源）走 /api/*，带 token
  - 手机页面走 /m 与 /api/m/*，跨源（隧道地址会变，所以必须开 CORS）

文件传输统一走 4MB 分片：
  POST /api/put?t=&id=&name=&size=&off=&src=   每片一个请求，body 是裸字节
  GET  /api/put/status?t=&id=                  问「已经收到多少」，用于断点续传
"""
from __future__ import annotations

import base64
import hashlib
import html
import json
import math
import mimetypes
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from bus import Bus
from config import (APP_NAME, APP_VERSION, CHUNK_SIZE, NOTE_COLORS, NOTE_MAX_Q,
                    PORT_END, PORT_START, data_dir, static_dir)
from identity import channel_id, pairing_string, qr_png
from store import Store
from tunnel import Tunnel

SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{6,48}$")


# ---------------------------------------------------------------- 工具
def lan_ip() -> str:
    """拿到本机在局域网里的地址（连一下外部地址，取出口网卡，不会真的发包）。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("223.5.5.5", 80))
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


def pick_port(start: int = PORT_START, end: int = PORT_END) -> int:
    for p in range(start, end + 1):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("0.0.0.0", p))
                return p
        except OSError:
            continue
    raise RuntimeError("没有可用端口（8900-8999 全被占用）")


def safe_name(raw: str, fallback: str = "文件") -> str:
    """只取文件名部分，去掉路径分隔符和 Windows 非法字符。"""
    name = (raw or "").replace("\\", "/").split("/")[-1].strip()
    name = re.sub(r'[<>:"|?*\x00-\x1f]', "_", name)
    name = name.strip(" .")
    if not name:
        return fallback
    if len(name) > 180:
        stem, dot, ext = name.rpartition(".")
        if dot and len(ext) <= 12:
            name = stem[:180 - len(ext) - 1] + "." + ext
        else:
            name = name[:180]
    return name


def unique_path(folder: Path, name: str) -> Path:
    p = folder / name
    if not p.exists():
        return p
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    i = 2
    while True:
        cand = folder / (f"{stem} ({i}).{ext}" if ext else f"{stem} ({i})")
        if not cand.exists():
            return cand
        i += 1


def human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


# 链接识别：粘来的地址后面经常直接跟中文，所以把汉字也当作边界排除掉，
# 否则「https://a.com很好」会把「很好」一起吞进链接。
URL_RE = re.compile(r"https?://[^\s<>\"'`）)】\]，。；！？、\u4e00-\u9fff]+", re.I)
URL_TAIL = ".,;:!?'\"）)]】>"


def extract_urls(text: str) -> list[str]:
    """按出现顺序取出文本里的链接，去重。"""
    out: list[str] = []
    for m in URL_RE.finditer(text or ""):
        u = m.group(0).rstrip(URL_TAIL)
        if len(u) > 8 and u not in out:
            out.append(u)
    return out


class ClientGone(Exception):
    pass


class LocalHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, handler, app: "AppServer"):
        super().__init__(addr, handler)
        self.app = app


# ---------------------------------------------------------------- 主体
class AppServer:
    def __init__(self) -> None:
        self.store = Store()
        self.port = pick_port()
        self.parts = data_dir() / "parts"
        self.parts.mkdir(parents=True, exist_ok=True)
        self.phone: dict = {"on": False, "name": "", "ts": 0}
        self.httpd: LocalHTTPServer | None = None
        self._lock = threading.Lock()
        self._ulock = threading.Lock()          # 分片元数据的读改写锁
        self._tunnel = Tunnel(self.port, on_change=self._on_net_change)
        self.bus = Bus(self.store.device_id, self.store.device_key,
                       get_hub=self.hub_payload,
                       on_note=self._on_note,
                       on_status=lambda s: self._on_net_change(),
                       on_phone=self._on_phone)
        # 便签：队列只在内存里，历史落在 store.notes
        self.notes: list[dict] = []
        self.note_idx = 0
        self._note_listeners: list = []
        self._note_seq = 0
        self._clean_parts()

    # ---------------- 地址 ----------------
    def lan_base(self) -> str:
        return f"http://{lan_ip()}:{self.port}"

    def tunnel_url(self) -> str:
        return self._tunnel.url or ""

    def base_url(self) -> str:
        """当前该给手机用的地址：公网开着就用公网。"""
        if self.store.channel == "tunnel" and self._tunnel.state == "on" and self._tunnel.url:
            return self._tunnel.url
        return self.lan_base()

    def pairing(self) -> str:
        return pairing_string(self.store.device_id, self.store.device_key, self.store.name)

    def mobile_url(self) -> str:
        q = urllib.parse.urlencode({"t": self.store.token})
        return f"{self.base_url()}/m?{q}#{self.pairing()}"

    def hub_payload(self) -> dict:
        return {
            "lan": self.lan_base(),
            "tunnel": self.tunnel_url(),
            "channel": self.store.channel,
            "pairing": self.pairing(),
        }

    @property
    def tunnel(self) -> Tunnel:
        return self._tunnel

    def _on_net_change(self) -> None:
        try:
            self.bus.publish_hub()
        except Exception:
            pass

    def _on_phone(self, data: dict) -> None:
        if data.get("event") == "hello":
            self.phone["ts"] = int(time.time())
            return
        self.phone = {
            "on": bool(data.get("on")),
            "name": str(data.get("name") or ""),
            "ts": int(data.get("ts") or time.time()),
        }

    def phone_online(self) -> bool:
        if not self.phone.get("on"):
            return False
        return time.time() - float(self.phone.get("ts") or 0) < 120

    # ---------------- 便签 ----------------
    def add_note_listener(self, fn) -> None:
        """注册便签回调。桌面壳用它来弹置顶浮层。"""
        self._note_listeners.append(fn)

    def _emit_note(self, note: dict) -> None:
        for fn in list(self._note_listeners):
            try:
                fn(note)
            except Exception:
                pass

    def _on_note(self, data: dict) -> None:
        """MQTT 来信：手机 App 走 MQTT 直达，不依赖隧道。"""
        text = (data.get("text") or "").strip()
        if not text:
            return
        self.push_note(text, data.get("color"), data.get("from"),
                       note_id=data.get("id"), ts=data.get("ts"))

    def push_note(self, text: str, color=None, src=None,
                  note_id=None, ts=None) -> dict:
        text = (text or "").strip()
        if not text:
            return {}
        text = text[:4000]
        color = color if color in NOTE_COLORS else "amber"
        note = {
            "id": str(note_id or f"n{int(time.time() * 1000)}"),
            "text": text,
            "urls": extract_urls(text),
            "color": color,
            "ts": int(ts or time.time()),
            "from": str(src or "老师的手机")[:24],
        }
        with self._lock:
            if any(n.get("id") == note["id"] for n in self.notes):
                return {}
            self.notes.append(note)
            if len(self.notes) > NOTE_MAX_Q:
                self.notes = self.notes[-NOTE_MAX_Q:]
            self.note_idx = len(self.notes) - 1
            self._note_seq += 1
        self.store.add_note(note)
        self._emit_note(note)
        return note

    def note_payload(self) -> dict:
        with self._lock:
            if not self.notes:
                return {}
            n = dict(self.notes[self.note_idx])
            n["index"] = self.note_idx
            n["total"] = len(self.notes)
            return n

    def note_nav(self, step: int) -> dict:
        with self._lock:
            if not self.notes:
                return {}
            self.note_idx = max(0, min(len(self.notes) - 1,
                                       self.note_idx + int(step)))
        return self.note_payload()

    def note_close(self) -> dict:
        with self._lock:
            if self.notes:
                self.notes.pop(self.note_idx)
                self.note_idx = min(self.note_idx, len(self.notes) - 1)
            has_more = bool(self.notes)
        return {"ok": True, "has": has_more, "note": self.note_payload()}

    def open_url(self, url: str) -> dict:
        """在电脑默认浏览器里打开老师发来的链接（只放行 http/https）。"""
        try:
            u = urllib.parse.urlparse((url or "").strip())
            if u.scheme not in ("http", "https") or not u.netloc:
                return {"ok": False, "error": "只支持 http / https 链接"}
            clean = u.geturl()
            webbrowser.open(clean)
            return {"ok": True, "url": clean}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # ---------------- 隧道 ----------------
    def set_channel(self, channel: str) -> dict:
        channel = "tunnel" if channel == "tunnel" else "lan"
        self.store.patch(channel=channel)
        if channel == "tunnel":
            self._tunnel.start()
        else:
            self._tunnel.stop()
        self._on_net_change()
        return self.info()

    def toggle_tunnel(self, action: str) -> dict:
        if action == "stop":
            self._tunnel.stop()
        else:
            self._tunnel.start()
        self._on_net_change()
        return self.info()

    # ---------------- 摆渡箱 ----------------
    def _clean_parts(self) -> None:
        for p in self.parts.glob("*.part"):
            try:
                p.unlink()
            except OSError:
                pass
        for p in self.parts.glob("*.json"):
            try:
                p.unlink()
            except OSError:
                pass

    def list_box(self) -> list[dict]:
        """索引 + 磁盘对账：用户在资源管理器里手动放进来的文件也要出现。"""
        meta = self.store.files()
        box = self.store.box
        seen: set[str] = set()
        out: list[dict] = []
        for fid, m in meta.items():
            p = box / m.get("name", "")
            if not p.is_file():
                continue
            seen.add(m.get("name", ""))
            out.append({
                "id": fid, "name": p.name, "size": p.stat().st_size,
                "src": m.get("src", "phone"), "ts": m.get("ts", 0),
                "sha256": m.get("sha256", ""),
            })
        try:
            for p in box.iterdir():
                if not p.is_file() or p.name in seen or p.suffix == ".part":
                    continue
                fid = hashlib.sha1(f"{p.name}:{p.stat().st_size}".encode()).hexdigest()[:12]
                out.append({
                    "id": fid, "name": p.name, "size": p.stat().st_size,
                    "src": "desk", "ts": int(p.stat().st_mtime), "sha256": "",
                })
        except OSError:
            pass
        out.sort(key=lambda f: f["ts"], reverse=True)
        return out

    def path_of(self, fid: str) -> Path | None:
        m = self.store.get_file(fid)
        if m:
            p = self.store.box / m.get("name", "")
            if p.is_file():
                return p
            return None
        for f in self.list_box():
            if f["id"] == fid:
                p = self.store.box / f["name"]
                return p if p.is_file() else None
        return None

    # ---------------- 分片接收 ----------------
    def _part_paths(self, uid: str) -> tuple[Path, Path]:
        return self.parts / f"{uid}.part", self.parts / f"{uid}.json"

    def part_meta(self, uid: str) -> dict:
        _, mj = self._part_paths(uid)
        try:
            return json.loads(mj.read_text("utf-8"))
        except Exception:
            return {}

    def _write_meta(self, path: Path, meta: dict) -> None:
        try:
            path.write_text(json.dumps(meta, ensure_ascii=False), "utf-8")
        except OSError:
            pass

    def _open_part(self, part: Path):
        """并发写同一个 .part 时，Windows 偶尔会因扫描/句柄竞争报 PermissionError，
        退避重试几次即可（对上层不可见）。"""
        last = None
        for attempt in range(8):
            try:
                return open(part, "r+b" if part.exists() else "w+b")
            except PermissionError as e:
                last = e
                time.sleep(0.04 * (attempt + 1))
        raise last if last else OSError("无法打开临时文件")

    def receive_chunk(self, uid: str, name: str, size: int, off: int,
                      stream, length: int, src: str = "phone",
                      idx: int | None = None, cs: int | None = None) -> dict:
        """收一片。idx 是分片序号，允许乱序、允许并发到达。

        公网隧道单条连接很慢（实测只有几十~一百 KB/s），所以手机端会同时开多条连接发片，
        而且公网下会把分片调小（1MB）让进度更跟手、重传代价更小。
        服务端只认「第几片」，不假设到达顺序，最后按序号判断是否收齐。
        """
        part, meta_json = self._part_paths(uid)
        with self._ulock:
            meta = self.part_meta(uid)
            # 这一批已经收尾了：迟到的分片（并发时常见）直接当作"已完成"回执
            if meta.get("fin"):
                if meta.get("file") and time.time() - float(meta.get("ts") or 0) < 600:
                    return {"ok": True, "done": True, "file": meta["file"]}
                meta = {}                              # 过期记录，清掉重来
                try:
                    part.unlink()
                except OSError:
                    pass
            # 大小或分片规格变了就不能接着上次数：片号含义完全不同（1MB×12 片 ≠ 4MB×3 片）
            if meta and (meta.get("size") != size or
                         (cs and meta.get("cs") and int(meta.get("cs")) != int(cs))):
                meta = {}
                try:
                    part.unlink()
                except OSError:
                    pass
            if not meta:
                meta = {"id": uid, "name": safe_name(name), "size": size,
                        "src": src, "idx": [], "got": 0, "cs": int(cs or CHUNK_SIZE)}
                try:
                    part.touch(exist_ok=True)      # 先建空文件，后面的并发都走 r+b，不会互相截断
                except OSError:
                    pass
                self._write_meta(meta_json, meta)
            elif cs and cs > 0 and int(meta.get("cs") or 0) != int(cs):
                meta["cs"] = int(cs)
                self._write_meta(meta_json, meta)
            cs_val = int(meta.get("cs") or CHUNK_SIZE)

        written = 0
        try:
            with self._open_part(part) as f:
                f.seek(off)
                remain = length
                while remain > 0:
                    block = stream.read(min(262144, remain))
                    if not block:
                        break
                    f.write(block)
                    written += len(block)
                    remain -= len(block)
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError) as e:
            raise ClientGone() from e
        finally:
            with self._ulock:
                # 重新读一遍：并发的另一路可能刚写进了别的片号，直接覆盖会丢片
                cur = self.part_meta(uid) or meta
                if idx is not None:
                    try:
                        got = set(int(x) for x in cur.get("idx", []))
                        got.add(int(idx))
                        cur["idx"] = sorted(got)
                    except (TypeError, ValueError):
                        pass
                cur["got"] = max(cur.get("got", 0), off + written)
                cur.setdefault("cs", cs_val)
                cur.setdefault("size", size)
                self._write_meta(meta_json, cur)
                meta = cur

        if idx is not None:
            total = max(1, math.ceil(size / cs_val) if size else 1)
            if len(meta.get("idx", [])) >= total:
                return self.finalize(uid)
            return {"ok": True, "done": False, "off": off + written,
                    "have": len(meta.get("idx", [])), "total": total}

        if size and off + written >= size:
            return self.finalize(uid)
        if size == 0 and off == 0:
            return self.finalize(uid)
        return {"ok": True, "done": False, "off": off + written, "got": meta["got"]}

    def finalize(self, uid: str) -> dict:
        part, meta_json = self._part_paths(uid)
        with self._ulock:
            meta = self.part_meta(uid)
            if not meta:
                return {"ok": False, "error": "已经收过了"}
            if meta.get("fin"):                       # 另一路正在搬，别插队
                if meta.get("file"):
                    return {"ok": True, "done": True, "file": meta["file"]}
                return {"ok": False, "error": "正在收尾"}
            meta["fin"] = True
            self._write_meta(meta_json, meta)

        box = self.store.box
        box.mkdir(parents=True, exist_ok=True)
        target = unique_path(box, safe_name(meta.get("name") or "文件"))
        try:
            part.replace(target)
        except OSError:
            try:
                shutil.move(str(part), str(target))
            except Exception as e:  # noqa: BLE001
                with self._ulock:
                    meta.pop("fin", None)
                    self._write_meta(meta_json, meta)
                return {"ok": False, "error": f"写入失败：{e}"}
        sha = ""
        try:
            h = hashlib.sha256()
            with open(target, "rb") as f:
                for block in iter(lambda: f.read(1 << 20), b""):
                    h.update(block)
            sha = h.hexdigest()
        except OSError:
            pass
        st = target.stat()
        self.store.add_file(uid, {
            "name": target.name, "size": st.st_size,
            "src": meta.get("src", "phone"), "ts": int(time.time()), "sha256": sha,
        })
        result = {"id": uid, "name": target.name, "size": st.st_size,
                  "src": meta.get("src", "phone"), "sha256": sha}
        with self._ulock:
            meta["file"] = result
            meta["ts"] = int(time.time())
            self._write_meta(meta_json, meta)
        return {"ok": True, "done": True, "off": st.st_size, "file": result}

    # ---------------- 状态 ----------------
    def info(self) -> dict:
        return {
            "ok": True,
            "app": APP_NAME,
            "version": APP_VERSION,
            "name": self.store.name,
            "device_id": self.store.device_id,
            "channel_id": channel_id(self.store.device_id, self.store.device_key),
            "token": self.store.token,
            "channel": self.store.channel,
            "box": str(self.store.box),
            "lan": self.lan_base(),
            "tunnel": self._tunnel.status(),
            "mobile_url": self.mobile_url(),
            "pairing": self.pairing(),
            "bus": {
                "online": self.bus.online_count(),
                "total": len(self.bus.states),
                "brokers": dict(self.bus.states),
                "phone": {"on": self.phone_online(), "name": self.phone.get("name", ""),
                          "ts": self.phone.get("ts", 0)},
            },
            "files": self.list_box(),
            "note": self.note_payload(),
            "notes": self.store.notes()[-30:],
            "chunk": CHUNK_SIZE,
        }

    # ---------------- 生命周期 ----------------
    def start(self) -> None:
        self.httpd = LocalHTTPServer(("0.0.0.0", self.port), ApiHandler, self)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.bus.start(self.store.name)
        if self.store.channel == "tunnel":
            self._tunnel.start()

    def stop(self) -> None:
        try:
            self._tunnel.shutdown()
        except Exception:
            pass
        try:
            self.bus.stop()
        except Exception:
            pass
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()


# ---------------------------------------------------------------- 路由
class ApiHandler(BaseHTTPRequestHandler):
    server_version = "ClassroomHub"
    protocol_version = "HTTP/1.1"

    # ---- 基础设施 ----
    @property
    def app(self) -> AppServer:
        return self.server.app  # type: ignore[attr-defined]

    def log_message(self, fmt, *args):
        pass

    def _cors(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers",
                         "Content-Type, X-Ferry-Token, Range, If-Range")
        self.send_header("Access-Control-Max-Age", "86400")

    def _send(self, code: int, body: bytes = b"", ctype: str = "application/octet-stream",
              extra: dict | None = None, cors: bool = False) -> None:
        try:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            # 拒绝了带 body 的 POST 却没读走请求体，keep-alive 会错位，直接关连接
            cl = self.headers.get("Content-Length")
            if code >= 400 and self.command == "POST" and cl and cl != "0":
                self.send_header("Connection", "close")
                self.close_connection = True
            if cors:
                self._cors()
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD" and body:
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def _json(self, obj, code: int = 200, cors: bool = False):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8", cors=cors)

    def _query(self) -> dict:
        q = urllib.parse.urlparse(self.path).query
        return {k: v[0] for k, v in urllib.parse.parse_qs(q, keep_blank_values=True).items()}

    def _authed(self, q: dict) -> bool:
        tok = q.get("t") or self.headers.get("X-Ferry-Token") or ""
        return tok == self.app.store.token

    def _body_len(self) -> int:
        try:
            return int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return 0

    # ---- 入口 ----
    def do_OPTIONS(self):
        self._send(204, b"", "text/plain", cors=True)

    def do_HEAD(self):
        self._dispatch("HEAD")

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def _dispatch(self, method: str):
        path = urllib.parse.urlparse(self.path).path
        try:
            self._route(method, path)
        except ClientGone:
            self.close_connection = True
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception as e:  # noqa: BLE001
            try:
                with open(data_dir() / "error.log", "a", encoding="utf-8") as f:
                    f.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] {self.path}\n")
                    traceback.print_exc(file=f)
            except OSError:
                pass
            try:
                self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
            except Exception:
                pass

    # ---- 具体路由 ----
    def _route(self, method: str, path: str) -> None:
        app = self.app
        q = self._query()

        # 页面与静态资源
        if path in ("/", "/index.html") and method in ("GET", "HEAD"):
            return self._desktop_page()
        if path in ("/m", "/m/", "/m.html") and method in ("GET", "HEAD"):
            return self._file(static_dir() / "m.html", "text/html; charset=utf-8")
        if path.startswith("/static/"):
            name = path.split("/static/", 1)[1]
            if "/" in name or ".." in name:
                return self._json({"ok": False}, 404)
            target = static_dir() / name
            if not target.is_file():
                return self._json({"ok": False}, 404)
            ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
            if target.suffix in (".js", ".css", ".webmanifest", ".html"):
                ctype += "; charset=utf-8"
            return self._file(target, ctype)
        if path == "/qr.png":
            try:
                size = int(q.get("size") or 460)
            except ValueError:
                size = 460
            return self._send(200, qr_png(app.mobile_url(), max(220, min(size, 900))),
                              "image/png", {"Cache-Control": "no-store"})
        if path == "/manifest.webmanifest":
            return self._manifest()
        if path == "/sw.js":
            return self._sw()

        # 公开探活（手机端切换地址时用）
        if path == "/api/ping":
            return self._json({"ok": True, "app": APP_NAME, "version": APP_VERSION,
                               "name": app.store.name}, cors=True)

        # 手机端
        if path == "/api/m/list" and method == "GET":
            if not self._authed(q):
                return self._json({"ok": False, "error": "token"}, 403, cors=True)
            return self._json({"ok": True, "name": app.store.name,
                               "files": app.list_box()}, cors=True)
        if path == "/api/m/hub" and method == "GET":
            if not self._authed(q):
                return self._json({"ok": False, "error": "token"}, 403, cors=True)
            return self._json({"ok": True, **app.hub_payload()}, cors=True)
        if path == "/api/m/get" and method == "GET":
            if not self._authed(q):
                return self._json({"ok": False, "error": "token"}, 403, cors=True)
            return self._download(q.get("id", ""))
        if path == "/api/m/ph" and method == "POST":
            if not self._authed(q):
                return self._json({"ok": False}, 403, cors=True)
            length = self._body_len()
            raw = self.rfile.read(length) if length else b""
            try:
                data = json.loads(raw.decode("utf-8"))
                app._on_phone(data)
            except Exception:
                pass
            return self._json({"ok": True}, cors=True)

        # 便签（手机网页版；App 走 MQTT，不经过这里）
        if path == "/api/m/note" and method == "POST":
            if not self._authed(q):
                return self._json({"ok": False, "error": "token"}, 403, cors=True)
            data = self._read_json()
            note = app.push_note(str(data.get("text") or ""),
                                 data.get("color"), data.get("from") or "手机网页版")
            if not note:
                return self._json({"ok": False, "error": "内容为空"}, 400, cors=True)
            return self._json({"ok": True, "id": note["id"],
                               "urls": note["urls"]}, cors=True)
        if path == "/api/m/note" and method == "GET":
            if not self._authed(q):
                return self._json({"ok": False, "error": "token"}, 403, cors=True)
            return self._json({"ok": True, "note": app.note_payload(),
                               "name": app.store.name}, cors=True)

        # 分片上传（桌面与手机共用）
        if path == "/api/put" and method == "POST":
            if not self._authed(q):
                return self._json({"ok": False, "error": "token"}, 403, cors=True)
            uid = q.get("id", "")
            if not SAFE_ID.match(uid):
                return self._json({"ok": False, "error": "bad id"}, 400, cors=True)
            try:
                size = int(q.get("size") or 0)
                off = int(q.get("off") or 0)
                idx = int(q["idx"]) if q.get("idx") not in (None, "") else None
                cs = int(q["cs"]) if q.get("cs") not in (None, "") else None
            except ValueError:
                return self._json({"ok": False, "error": "bad range"}, 400, cors=True)
            length = self._body_len()
            res = app.receive_chunk(uid, q.get("name", ""), size, off,
                                    self.rfile, length, q.get("src") or "phone", idx, cs)
            return self._json(res, cors=True)
        if path == "/api/put/finish" and method == "POST":
            if not self._authed(q):
                return self._json({"ok": False}, 403, cors=True)
            meta = app.part_meta(q.get("id", ""))
            size = int(meta.get("size") or 0)
            cs = int(meta.get("cs") or CHUNK_SIZE)
            total = max(1, math.ceil(size / cs) if size else 1)
            if meta and len(meta.get("idx", [])) >= total:
                return self._json(app.finalize(q.get("id", "")), cors=True)
            return self._json({"ok": False, "error": "还没收齐"}, 400, cors=True)
        if path == "/api/put/status" and method == "GET":
            if not self._authed(q):
                return self._json({"ok": False}, 403, cors=True)
            meta = app.part_meta(q.get("id", ""))
            if not meta:
                return self._json({"ok": True, "found": False, "off": 0}, cors=True)
            return self._json({"ok": True, "found": True, "off": meta.get("got", 0),
                               "idx": meta.get("idx", []),
                               "size": meta.get("size", 0), "name": meta.get("name", "")},
                              cors=True)

        # 桌面端
        if path == "/api/state" and method == "GET":
            if not self._authed(q):
                return self._json({"ok": False, "error": "token"}, 403)
            return self._json(app.info())
        if path == "/api/qr" and method == "GET":
            if not self._authed(q):
                return self._json({"ok": False}, 403)
            return self._json({"ok": True, "url": app.mobile_url(),
                               "channel": app.store.channel,
                               "tunnel_state": app.tunnel.state,
                               "ts": int(time.time())})
        if path == "/api/settings" and method == "POST":
            if not self._authed(q):
                return self._json({"ok": False}, 403)
            data = self._read_json()
            if "channel" in data:
                return self._json(app.set_channel(str(data.get("channel"))))
            patch = {k: data[k] for k in ("name", "box") if k in data and data[k]}
            if patch:
                app.store.patch(**patch)
                if "name" in patch:
                    app.bus.set_name(app.store.name)
                app._on_net_change()
            return self._json(app.info())
        if path == "/api/tunnel" and method == "POST":
            if not self._authed(q):
                return self._json({"ok": False}, 403)
            data = self._read_json()
            return self._json(app.toggle_tunnel(str(data.get("action") or "start")))
        if path == "/api/delete" and method == "POST":
            if not self._authed(q):
                return self._json({"ok": False}, 403)
            data = self._read_json()
            return self._json(self._delete(str(data.get("id") or "")))
        if path == "/api/open" and method == "POST":
            if not self._authed(q):
                return self._json({"ok": False}, 403)
            data = self._read_json()
            return self._json(self._open(str(data.get("id") or "")))
        if path == "/api/pick-box" and method == "POST":
            if not self._authed(q):
                return self._json({"ok": False}, 403)
            return self._json(self._pick_box())

        # 便签（桌面窗口）
        if path == "/api/note" and method == "POST":
            if not self._authed(q):
                return self._json({"ok": False}, 403)
            data = self._read_json()
            note = app.push_note(str(data.get("text") or ""),
                                 data.get("color"), "本机测试")
            if not note:
                return self._json({"ok": False, "error": "内容为空"}, 400)
            return self._json({"ok": True, "note": note, "urls": note["urls"]})
        if path == "/api/note/nav" and method == "POST":
            if not self._authed(q):
                return self._json({"ok": False}, 403)
            data = self._read_json()
            return self._json({"ok": True,
                               "note": app.note_nav(int(data.get("step") or 0))})
        if path == "/api/note/close" and method == "POST":
            if not self._authed(q):
                return self._json({"ok": False}, 403)
            return self._json(app.note_close())
        if path == "/api/note/clear" and method == "POST":
            if not self._authed(q):
                return self._json({"ok": False}, 403)
            app.store.clear_notes()
            with app._lock:
                app.notes = []
                app.note_idx = 0
            return self._json({"ok": True})
        if path == "/api/open-url" and method == "POST":
            if not self._authed(q):
                return self._json({"ok": False}, 403)
            data = self._read_json()
            return self._json(app.open_url(str(data.get("url") or "")))

        return self._json({"ok": False, "error": "not found"}, 404)

    # ---- 具体动作 ----
    def _read_json(self) -> dict:
        length = self._body_len()
        if not length:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except Exception:
            return {}

    def _delete(self, fid: str) -> dict:
        app = self.app
        p = app.path_of(fid)
        if not p:
            return {"ok": False, "error": "找不到这个文件"}
        try:
            box = app.store.box.resolve()
            if box not in p.resolve().parents:
                return {"ok": False, "error": "不在摆渡箱里，拒绝操作"}
            p.unlink()
        except OSError as e:
            return {"ok": False, "error": f"删除失败：{e}"}
        app.store.drop_file(fid)
        return {"ok": True}

    def _open(self, fid: str) -> dict:
        app = self.app
        target = app.path_of(fid) if fid else app.store.box
        if not target:
            return {"ok": False, "error": "找不到这个文件"}
        try:
            if os.name == "nt":
                if target.is_dir():
                    os.startfile(str(target))  # noqa: S606
                else:
                    subprocess.Popen(["explorer", "/select,", str(target)])
            else:
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open",
                                  str(target.parent if target.is_file() else target)])
            return {"ok": True}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    def _pick_box(self) -> dict:
        """换保存目录：用系统对话框选一个文件夹。"""
        try:
            import tkinter
            from tkinter import filedialog

            root = tkinter.Tk()
            root.withdraw()
            root.attributes("-topmost", True)
            folder = filedialog.askdirectory(title="选择摆渡箱存放位置")
            root.destroy()
            if not folder:
                return {"ok": False, "cancelled": True}
            self.app.store.patch(box=folder)
            return {"ok": True, "box": folder}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    def _download(self, fid: str) -> None:
        p = self.app.path_of(fid)
        if not p:
            return self._json({"ok": False, "error": "文件不在了"}, 404, cors=True)
        try:
            size = p.stat().st_size
        except OSError:
            return self._json({"ok": False}, 404, cors=True)

        # 支持 Range：手机端会开 4 条连接并行拉同一个文件（公网单连接太慢）
        start, end = 0, size - 1
        code = 200
        rng = self.headers.get("Range") or ""
        if rng.startswith("bytes="):
            try:
                spec = rng.split("=", 1)[1].split(",")[0].strip()
                a, _, b = spec.partition("-")
                if a:
                    start = int(a)
                    end = int(b) if b else size - 1
                else:
                    start = max(0, size - int(b or 0))
                start = max(0, min(start, size - 1))
                end = max(start, min(end, size - 1))
                code = 206
            except ValueError:
                start, end, code = 0, size - 1, 200

        length = end - start + 1
        name = urllib.parse.quote(p.name)
        ctype = mimetypes.guess_type(str(p))[0] or "application/octet-stream"
        try:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(length))
            self.send_header("Accept-Ranges", "bytes")
            if code == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Content-Disposition",
                             f"attachment; filename*=UTF-8''{name}")
            self._cors()
            self.end_headers()
            with open(p, "rb") as f:
                f.seek(start)
                left = length
                while left > 0:
                    block = f.read(min(262144, left))
                    if not block:
                        break
                    self.wfile.write(block)
                    left -= len(block)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def _file(self, p: Path, ctype: str) -> None:
        try:
            body = p.read_bytes()
        except OSError:
            return self._json({"ok": False}, 404)
        self._send(200, body, ctype, {"Cache-Control": "no-store"})

    def _desktop_page(self) -> None:
        p = static_dir() / "index.html"
        try:
            text = p.read_text("utf-8")
        except OSError:
            return self._json({"ok": False, "error": "缺少界面文件"}, 500)
        boot = json.dumps({
            "token": self.app.store.token,
            "version": APP_VERSION,
            "name": APP_NAME,
        }, ensure_ascii=False)
        text = text.replace("__FERRY_BOOT_JSON__", html.escape(boot, quote=False))
        self._send(200, text.encode("utf-8"), "text/html; charset=utf-8",
                   {"Cache-Control": "no-store"})

    def _manifest(self) -> None:
        name = self.app.store.name
        body = json.dumps({
            "name": f"{APP_NAME} · {name}", "short_name": APP_NAME,
            "start_url": f"/m?t={self.app.store.token}#{self.app.pairing()}",
            "display": "standalone", "background_color": "#0f172a",
            "theme_color": "#0f172a", "orientation": "portrait",
            "icons": [{"src": "/static/icon-192.png", "sizes": "192x192", "type": "image/png"},
                      {"src": "/static/icon-512.png", "sizes": "512x512", "type": "image/png"}],
        }, ensure_ascii=False).encode("utf-8")
        self._send(200, body, "application/manifest+json; charset=utf-8")

    def _sw(self) -> None:
        p = static_dir() / "sw.js"
        try:
            body = p.read_bytes()
        except OSError:
            body = b""
        self._send(200, body, "application/javascript; charset=utf-8",
                   {"Cache-Control": "no-store"})


def main() -> None:
    app = AppServer()
    app.start()
    print(f"{APP_NAME} v{APP_VERSION}  http://127.0.0.1:{app.port}")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        app.stop()


if __name__ == "__main__":
    main()
