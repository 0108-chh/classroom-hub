"""身份与信道派生规则。

一台电脑 = 设备号(6) + 密钥(10)。两者哈希出一个不可枚举的信道：

    channel = sha256("DEVICE:KEY").hexdigest()[:20]
    topic   = cb1/<channel>/<hub|st|hello|in|ack|ph>

手机端扫码拿到同样的两个值，于是两边各自算出一模一样的信道，
**不依赖任何服务器登记，也不依赖公网地址**——地址变了只是信道里的内容变了。

同一条信道既走便签（in / ack），也走文件寻址（hub / hello），
所以绑定一次，两种功能都通了。

配对串（二维码内容）：
    CB1|<设备号>|<密钥>|<base32 设备名>
"""
from __future__ import annotations

import base64
import hashlib
import io
import secrets

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # 去掉 I O 0 1，方便口头报读
PAIR_PREFIX = "CB1"


def rand_code(n: int) -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(n))


def new_identity() -> tuple[str, str]:
    return rand_code(6), rand_code(10)


def channel_id(device_id: str, device_key: str) -> str:
    raw = f"{device_id.strip().upper()}:{device_key.strip().upper()}".encode()
    return hashlib.sha256(raw).hexdigest()[:20]


def topic_root(device_id: str, device_key: str) -> str:
    from config import TOPIC_ROOT
    return f"{TOPIC_ROOT}/{channel_id(device_id, device_key)}"


def encode_name(name: str) -> str:
    return base64.b32encode(name.encode("utf-8")).decode().rstrip("=")


def decode_name(blob: str) -> str:
    pad = "=" * (-len(blob) % 8)
    try:
        return base64.b32decode(blob.upper() + pad).decode("utf-8")
    except Exception:
        return ""


def pairing_string(device_id: str, device_key: str, name: str) -> str:
    return f"{PAIR_PREFIX}|{device_id}|{device_key}|{encode_name(name)}"


def parse_pairing(text: str) -> tuple[str, str, str] | None:
    parts = (text or "").strip().split("|")
    # CB1 是本应用的配对串；FF1 是上一代「文件摆渡」的，
    # 认它只是为了让已经绑好的老手机不用重扫。
    if len(parts) < 3 or parts[0] not in ("CB1", "FF1"):
        return None
    dev, key = parts[1].upper(), parts[2].upper()
    name = decode_name(parts[3]) if len(parts) > 3 else ""
    if len(dev) < 4 or len(key) < 6:
        return None
    return dev, key, name


def qr_png(text: str, size: int = 460, dark: str = "#16202f") -> bytes:
    import qrcode
    from PIL import Image

    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, border=2)
    qr.add_data(text)
    qr.make(fit=True)
    img = qr.make_image(fill_color=dark, back_color="white").convert("RGB")
    box = max(1, size // img.size[0])
    img = img.resize((img.size[0] * box, img.size[1] * box), Image.NEAREST)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()
