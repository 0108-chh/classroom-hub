"""桌面外壳：pywebview 双窗口 + 内置服务 + 托盘常驻。

一个进程同时干两件事：
  - 主面板窗口：文件列表、便签历史、二维码
  - 置顶便签窗口：收到便签就弹一张纸，浮在所有窗口最上面（投影时学生能看见）

真正的活儿在 server.py 起的 HTTP 服务里，窗口只是浏览器；
手机和电脑拿到的是同一份界面与接口。
"""
from __future__ import annotations

import ctypes
import json
import os
import sys
import threading
import time
import traceback
from ctypes import wintypes
from pathlib import Path

import webview

from config import APP_ID, APP_NAME, APP_VERSION, NOTE_W, data_dir
from identity import pairing_string
from server import AppServer

NOTE_TITLE = "课堂便签"


# ---------------------------------------------------------------- Win32 辅助
class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", RECT),
                ("rcWork", RECT), ("dwFlags", wintypes.DWORD)]


def _log(msg: str) -> None:
    try:
        with open(data_dir() / "place.log", "a", encoding="utf-8") as f:
            f.write(time.strftime("%m-%d %H:%M:%S ") + msg + "\n")
    except Exception:
        pass


def _u32():
    return ctypes.WinDLL("user32", use_last_error=True)


def _hwnd_of(title: str):
    """按标题找窗口。必须声明原型，否则 ctypes 会把 str 按 ANSI 传，拿到错误句柄。"""
    u = _u32()
    u.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    u.FindWindowW.restype = wintypes.HWND
    return u.FindWindowW(None, title)


def monitor_work(hwnd) -> RECT:
    """取窗口所在显示器的可用区域（物理像素，与 SetWindowPos 同一坐标系）。"""
    u = _u32()
    u.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    u.MonitorFromWindow.restype = wintypes.HMONITOR
    u.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
    u.GetMonitorInfoW.restype = wintypes.BOOL

    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    hmon = u.MonitorFromWindow(hwnd, 2) if hwnd else None
    if not hmon:
        hmon = u.MonitorFromPoint(POINT(0, 0), 2)
    if not hmon or not u.GetMonitorInfoW(hmon, ctypes.byref(mi)):
        return RECT(0, 0, 1920, 1080)
    return mi.rcWork


def win_rect(hwnd) -> RECT | None:
    if not hwnd:
        return None
    u = _u32()
    u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
    u.GetWindowRect.restype = wintypes.BOOL
    r = RECT()
    return r if u.GetWindowRect(hwnd, ctypes.byref(r)) else None


def dpi_scale(hwnd) -> float:
    """窗口当前所在显示器的缩放比例（150% → 1.5）。"""
    try:
        u = _u32()
        u.GetDpiForWindow.argtypes = [wintypes.HWND]
        u.GetDpiForWindow.restype = wintypes.UINT
        dpi = u.GetDpiForWindow(hwnd) or 96
        return max(1.0, dpi / 96.0)
    except Exception:
        return 1.0


def set_window_box(hwnd, x: int, y: int, w: int, h: int, topmost: bool = True) -> bool:
    """用物理像素直接摆放窗口，绕开 pywebview 的 DIP 坐标。"""
    if not hwnd:
        return False
    u = _u32()
    u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                               ctypes.c_int, ctypes.c_int, wintypes.UINT]
    u.SetWindowPos.restype = wintypes.BOOL
    SWP_NOACTIVATE = 0x0010
    after = wintypes.HWND(-1 if topmost else 0)     # HWND_TOPMOST / HWND_TOP
    return bool(u.SetWindowPos(hwnd, after, int(x), int(y), int(w), int(h), SWP_NOACTIVATE))


def single_instance() -> bool:
    """同一台机器只允许跑一个，避免两个实例抢端口、重复弹便签。"""
    try:
        k32 = ctypes.windll.kernel32
        h = k32.CreateMutexW(None, False, "Local\\ClassroomHub_SingleInstance")
        if k32.GetLastError() == 183:      # ERROR_ALREADY_EXISTS
            return False
        globals()["_MUTEX"] = h
    except Exception:
        pass
    return True


def message_box(text: str, title: str, flags: int = 0x40) -> int:
    try:
        return ctypes.windll.user32.MessageBoxW(None, text, title, flags)
    except Exception:
        return 1


# ---------------------------------------------------------------- 外壳
class Shell:
    def __init__(self, app: AppServer) -> None:
        self.app = app
        self.bridge = Bridge(self)
        self.win_dash: webview.Window | None = None
        self.win_note: webview.Window | None = None
        self.tray = None
        self._note_visible = False
        self._note_visible_before = False
        self._note_pos = (0, 0)
        self._note_size = (NOTE_W, 220)
        self._quit = False
        self._lock = threading.Lock()
        app.add_note_listener(self.on_note)

    # ---------- 收便签 ----------
    def on_note(self, _note: dict) -> None:
        """由 HTTP 线程或 MQTT 线程回调过来，必须自己切到 UI 线程。"""
        try:
            self.show_note()
        except Exception as e:
            _log(f"show_note fail {e}")

    # ---------- 便签窗 ----------
    def note_hwnd(self):
        return _hwnd_of(NOTE_TITLE)

    def _place_note(self, force: bool = False) -> tuple[int, int]:
        """把便签窗摆到右上角（或上次拖到的位置）。

        pywebview 的 width/height 是 DIP，SetWindowPos 要物理像素，这里统一换算。
        """
        hwnd = self.note_hwnd()
        if not hwnd:
            return 0, 0
        scale = dpi_scale(hwnd)
        w = int(round(NOTE_W * scale))
        h = int(round(self._note_size[1] * scale))
        mg = int(round(28 * scale))
        work = monitor_work(hwnd)
        cur = win_rect(hwnd)
        saved = self.app.store.window
        x = y = None
        if saved and isinstance(saved, dict) and saved.get("x") is not None and not force:
            x, y = int(saved["x"]), int(saved["y"])
        elif cur and not force:
            x, y = cur.left, cur.top
        if x is None:
            x = work.right - w - mg
            y = work.top + int(round(76 * scale))
        x = max(work.left + 6, min(x, work.right - w - 6))
        y = max(work.top + 6, min(y, work.bottom - int(round(60 * scale))))
        ok = set_window_box(hwnd, x, y, w, h)
        _log("place ok=%s scale=%.2f -> (%s,%s,%s,%s)" % (ok, scale, x, y, w, h))
        self._note_pos = (x, y)
        return x, y

    def show_note(self) -> None:
        if not self.win_note:
            return
        if not self._note_visible:
            try:
                self.win_note.show()
            except Exception:
                pass
            self._note_visible = True
        self._place_note(force=not self._note_visible_before)
        self._note_visible_before = True
        self._render_note()

    def _render_note(self) -> None:
        if not self.win_note:
            return
        payload = self.app.note_payload()
        if not payload:
            return

        def push():
            for _ in range(40):
                try:
                    if self.win_note.evaluate_js("window.__alive === true"):
                        break
                except Exception:
                    pass
                time.sleep(0.05)
            try:
                self.win_note.evaluate_js(
                    "window.renderNote && window.renderNote(%s)"
                    % json.dumps(payload, ensure_ascii=False))
            except Exception:
                pass

        threading.Thread(target=push, daemon=True).start()

    def hide_note(self) -> None:
        if self.win_note:
            try:
                self.win_note.hide()
            except Exception:
                pass
        self._note_visible = False

    def note_size(self, h: int) -> None:
        h = int(max(128, min(600, h)))
        if abs(h - self._note_size[1]) < 2:
            return
        self._note_size = (NOTE_W, h)
        hwnd = self.note_hwnd()
        if not hwnd:
            return
        scale = dpi_scale(hwnd)
        cur = win_rect(hwnd)
        work = monitor_work(hwnd)
        pw, ph = int(round(NOTE_W * scale)), int(round(h * scale))
        if cur and cur.right > cur.left:
            # 右边缘固定，向上/下长
            set_window_box(hwnd, cur.right - pw, cur.top, pw, ph)
        else:
            set_window_box(hwnd, work.right - pw - int(round(28 * scale)),
                           work.top + int(round(76 * scale)), pw, ph)

    def nav(self, step: int) -> None:
        self.app.note_nav(step)
        self._render_note()

    def save_note_pos(self) -> None:
        r = win_rect(self.note_hwnd())
        if r and r.right > r.left:
            self.app.store.set_window({"x": r.left, "y": r.top})

    def close_note(self) -> None:
        self.save_note_pos()
        res = self.app.note_close()
        if res.get("has"):
            self._render_note()
        else:
            self.hide_note()

    # ---------- 主窗口 ----------
    def hide_dashboard(self) -> None:
        if self.win_dash:
            try:
                self.win_dash.hide()
            except Exception:
                pass

    def show_dashboard(self) -> None:
        if self.win_dash:
            try:
                self.win_dash.show()
            except Exception:
                pass

    def quit_app(self) -> None:
        self._quit = True
        try:
            if self.tray:
                self.tray.stop()
        except Exception:
            pass
        try:
            self.app.stop()
        except Exception:
            pass
        for w in (self.win_note, self.win_dash):
            try:
                if w:
                    w.destroy()
            except Exception:
                pass


# ---------------------------------------------------------------- JS 桥
class Bridge:
    """暴露给页面的原生能力。

    注意：所有属性必须以 _ 开头。pywebview 会把 js_api 的公开属性递归
    展开成 JS 函数，一旦暴露 Shell 就会顺着 WinForms 控件树无限递归。
    """

    def __init__(self, shell: Shell) -> None:
        self._s = shell

    # 便签窗
    def note_size(self, h: int) -> dict:
        self._s.note_size(int(h))
        return {"ok": True}

    def note_booted(self) -> dict:
        return {"ok": True, "note": self._s.app.note_payload()}

    def nav(self, step: int) -> dict:
        self._s.nav(int(step))
        return {"ok": True}

    def close_note(self) -> dict:
        self._s.close_note()
        return {"ok": True}

    def open_url(self, url: str) -> dict:
        return self._s.app.open_url(str(url))

    def begin_drag(self) -> dict:
        try:
            u = ctypes.windll.user32
            u.WindowFromPoint.argtypes = [POINT]
            u.WindowFromPoint.restype = wintypes.HWND
            pt = POINT()
            u.GetCursorPos(ctypes.byref(pt))
            hwnd = u.WindowFromPoint(pt)
            root = u.GetAncestor(hwnd, 2)      # GA_ROOT
            if root:
                u.ReleaseCapture()
                u.SendMessageW(root, 0x00A1, 2, 0)   # WM_NCLBUTTONDOWN / HTCAPTION
        except Exception:
            pass
        return {"ok": True}

    # 主面板
    def dashboard_ready(self) -> dict:
        return {"ok": True, "version": APP_VERSION,
                "device_id": self._s.app.store.device_id}

    def hide_dashboard(self) -> dict:
        self._s.hide_dashboard()
        return {"ok": True}

    def show_note_window(self) -> dict:
        self._s.show_note()
        return {"ok": True}

    def quit_app(self) -> dict:
        threading.Thread(target=self._s.quit_app, daemon=True).start()
        return {"ok": True}

    def confirm_quit(self) -> bool:
        return message_box(
            "退出后，这台电脑将不再接收便签，也不再能收文件。确定退出吗？",
            APP_NAME, 0x04 | 0x20 | 0x100) == 6   # MB_YESNO|ICONQUESTION|SETFOREGROUND


# ---------------------------------------------------------------- 托盘
def build_tray(shell: Shell):
    try:
        import pystray
        from PIL import Image
    except Exception:
        return None

    from config import static_dir
    try:
        image = Image.open(static_dir() / "icon.png")
    except Exception:
        image = Image.new("RGB", (64, 64), "#2f6bff")

    def on_open(_i=None, _it=None):
        shell.show_dashboard()

    def on_quit(_i=None, _it=None):
        shell.quit_app()

    menu = pystray.Menu(
        pystray.MenuItem("打开面板", on_open, default=True),
        pystray.MenuItem("显示便签", lambda i, it: shell.show_note()),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("退出", on_quit),
    )
    return pystray.Icon(APP_ID, image, f"{APP_NAME} · 正在接收便签与文件", menu)


# ---------------------------------------------------------------- 启动
def main() -> None:
    if not single_instance():
        message_box(f"{APP_NAME} 已经在运行了。\n请到屏幕右下角的托盘图标里打开它。",
                    APP_NAME, 0x40)
        return

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

    app = AppServer()
    app.start()
    shell = Shell(app)

    base = f"http://127.0.0.1:{app.port}"
    print(f"{APP_NAME} v{APP_VERSION}  {base}/  (手机端 {app.mobile_url()})")

    shell.win_dash = webview.create_window(
        f"{APP_NAME} · {app.store.name}",
        f"{base}/",
        js_api=shell.bridge,
        width=1180,
        height=820,
        min_size=(980, 660),
        background_color="#f4f6fb",
        text_select=True,
        easy_drag=False,
    )

    shell.win_note = webview.create_window(
        NOTE_TITLE,
        f"{base}/static/note.html?t={app.store.token}",
        js_api=shell.bridge,
        width=NOTE_W,
        height=220,
        x=1200,
        y=90,
        frameless=True,
        easy_drag=False,
        on_top=True,
        hidden=True,
        resizable=False,
        focus=False,
        shadow=True,
        background_color="#fff6cf",
        text_select=True,
    )

    def on_dash_close():
        if shell._quit:
            return True
        shell.hide_dashboard()
        return False

    try:
        shell.win_dash.events.closing += on_dash_close
    except Exception:
        pass

    def on_note_closing():
        # 便签窗只能隐藏，不能真的销毁，否则之后再也弹不出来
        if shell._quit:
            return True
        shell.save_note_pos()
        shell.hide_note()
        return False

    try:
        shell.win_note.events.closing += on_note_closing
    except Exception:
        pass

    shell.tray = build_tray(shell)
    if shell.tray:
        try:
            shell.tray.run_detached()
        except Exception:
            shell.tray = None

    try:
        webview.start(debug=False, gui="edgechromium",
                      private_mode=False,
                      storage_path=str(Path(os.environ.get("APPDATA", ".")) / APP_ID / "webview"))
    except Exception:
        traceback.print_exc()
    finally:
        try:
            app.stop()
        except Exception:
            pass


if __name__ == "__main__":
    try:
        main()
    except Exception:
        log = data_dir() / "crash.log"
        with open(log, "a", encoding="utf-8") as f:
            f.write(traceback.format_exc() + "\n")
        raise
