"""state.json 持久化：身份、密钥、摆渡箱设置、文件索引。

写入走「临时文件 + 原子替换」，避免断电写坏；读失败时回落到默认值，
保证程序永远能起来（最坏情况是换一套新的设备号，重新扫码即可）。
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from config import default_box, data_dir
from identity import new_identity


class Store:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (data_dir() / "state.json")
        self._lock = threading.RLock()
        self._data = self._load()
        self._ensure()

    # ---------------- 基础 ----------------
    def _load(self) -> dict:
        try:
            raw = json.loads(self.path.read_text("utf-8"))
            return raw if isinstance(raw, dict) else {}
        except Exception:
            return {}

    def _ensure(self) -> None:
        d = self._data
        changed = False
        if not d.get("device_id") or not d.get("device_key"):
            d["device_id"], d["device_key"] = new_identity()
            changed = True
        if not d.get("token"):
            import secrets
            d["token"] = secrets.token_urlsafe(18)
            changed = True
        if not d.get("name"):
            d["name"] = os.environ.get("COMPUTERNAME") or "我的电脑"
            changed = True
        if not d.get("box"):
            d["box"] = str(default_box())
            changed = True
        if d.get("channel") not in ("lan", "tunnel"):
            d["channel"] = "lan"
            changed = True
        if not isinstance(d.get("files"), dict):
            d["files"] = {}
            changed = True
        if not isinstance(d.get("notes"), list):
            d["notes"] = []
            changed = True
        try:
            Path(d["box"]).mkdir(parents=True, exist_ok=True)
        except Exception:
            d["box"] = str(Path.home() / "课堂摆渡")
            Path(d["box"]).mkdir(parents=True, exist_ok=True)
            changed = True
        if changed:
            self.save()
            # 万一两个实例同时首次启动，各生成了一套身份：以磁盘上最后写入的为准，
            # 否则手机绑定的会是"另一个自己"。
            again = self._load()
            if again.get("device_id") and again["device_id"] != d.get("device_id"):
                self._data.update({k: again[k] for k in
                                   ("device_id", "device_key", "token") if again.get(k)})

    def save(self) -> None:
        with self._lock:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=1), "utf-8")
            tmp.replace(self.path)

    # ---------------- 读取 ----------------
    @property
    def device_id(self) -> str:
        return self._data["device_id"]

    @property
    def device_key(self) -> str:
        return self._data["device_key"]

    @property
    def token(self) -> str:
        return self._data["token"]

    @property
    def name(self) -> str:
        return self._data["name"]

    @property
    def box(self) -> Path:
        return Path(self._data["box"])

    @property
    def channel(self) -> str:
        return self._data["channel"]

    def snapshot(self) -> dict:
        with self._lock:
            return json.loads(json.dumps(self._data))

    # ---------------- 修改 ----------------
    def patch(self, **kw) -> dict:
        allowed = {"name", "box", "channel"}
        with self._lock:
            for k, v in kw.items():
                if k in allowed and v not in (None, ""):
                    self._data[k] = v
            if "box" in kw:
                try:
                    Path(self._data["box"]).mkdir(parents=True, exist_ok=True)
                except Exception:
                    pass
            self.save()
        return self.snapshot()

    def files(self) -> dict:
        with self._lock:
            return dict(self._data.get("files") or {})

    def add_file(self, fid: str, meta: dict) -> None:
        with self._lock:
            self._data.setdefault("files", {})[fid] = meta
            # 只保留最近 800 条索引，箱子里真实文件不受影响
            items = sorted(self._data["files"].items(), key=lambda kv: kv[1].get("ts", 0))
            for old, _ in items[:-800]:
                self._data["files"].pop(old, None)
            self.save()

    def drop_file(self, fid: str) -> None:
        with self._lock:
            self._data.get("files", {}).pop(fid, None)
            self.save()

    def get_file(self, fid: str) -> dict | None:
        with self._lock:
            return (self._data.get("files") or {}).get(fid)

    def rename_box(self, new_dir: str) -> dict:
        return self.patch(box=new_dir)

    # ---------------- 便签 ----------------
    def notes(self) -> list[dict]:
        with self._lock:
            return list(self._data.get("notes") or [])

    def add_note(self, note: dict) -> None:
        with self._lock:
            arr = self._data.setdefault("notes", [])
            if any(n.get("id") == note.get("id") for n in arr):
                return
            arr.append(note)
            if len(arr) > 300:
                del arr[:-300]
            self.save()

    def clear_notes(self) -> None:
        with self._lock:
            self._data["notes"] = []
            self.save()

    def set_window(self, box: dict) -> None:
        with self._lock:
            self._data["window"] = box
            self.save()

    @property
    def window(self) -> dict | None:
        with self._lock:
            w = self._data.get("window")
            return dict(w) if isinstance(w, dict) else None

    def touch(self) -> None:
        with self._lock:
            self._data["seen_at"] = int(time.time())
