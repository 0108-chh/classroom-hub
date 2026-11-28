#!/usr/bin/env python
"""一键打包为单文件 exe（需要先 pip install -r requirements.txt）。

产物：
  dist/课堂摆渡.exe              主程序
  dist/tools/cloudflared.exe     公网中转组件（放在 exe 旁边，程序优先用它，
                                 找不到才去网上下载）
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP = ROOT / "app"
NAME = "课堂摆渡"


def main() -> None:
    for d in (ROOT / "build", ROOT / "dist"):
        if d.exists():
            shutil.rmtree(d)
    sep = ";" if sys.platform == "win32" else ":"
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean",
        "--onefile",
        "--windowed",
        "--name", NAME,
        "--icon", str(APP / "static" / "app.ico"),
        "--add-data", f"{APP / 'static'}{sep}static",
        "--collect-submodules", "webview",
        "--collect-submodules", "pystray",
        "--hidden-import", "clr",
        "--hidden-import", "qrcode.image.png",
        "--hidden-import", "paho.mqtt.client",
        "--hidden-import", "pystray._win32",
        "--hidden-import", "tkinter",
        "--hidden-import", "tkinter.filedialog",
        "--distpath", str(ROOT / "dist"),
        "--workpath", str(ROOT / "build"),
        "--specpath", str(ROOT / "build"),
        str(APP / "main.py"),
    ]
    print(" ".join(cmd))
    subprocess.check_call(cmd, cwd=APP)

    # 把公网中转组件摆到 exe 旁边，省得第一次用公网时还要下载
    src = ROOT / "tools" / "cloudflared.exe"
    if src.is_file():
        dst_dir = ROOT / "dist" / "tools"
        dst_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst_dir / "cloudflared.exe")

    exe = ROOT / "dist" / f"{NAME}.exe"
    print("\n生成成功:", exe,
          f"{exe.stat().st_size / 1048576:.1f} MB" if exe.exists() else "未找到")


if __name__ == "__main__":
    main()
