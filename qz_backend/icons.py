import math
import struct
import zlib
from pathlib import Path

from . import state as st


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def ensure_xidu_icon() -> Path:
    """用纯 Python 生成轻舟圆角青玉波纹桌面图标 ui/qingzhou.ico（零第三方依赖）。"""
    if st.ICON_FILE.exists() and st.ICON_FILE.stat().st_size > 1000:
        return st.ICON_FILE
    size = 128
    raw = bytearray()
    half = size / 2.0
    r = size * 0.24
    for y in range(size):
        raw.append(0)
        for x in range(size):
            dx = max(abs(x - half + 0.5) - (half - r - 1), 0.0)
            dy = max(abs(y - half + 0.5) - (half - r - 1), 0.0)
            dist = math.hypot(dx, dy) - r
            if dist > 0.8:
                raw.extend((0, 0, 0, 0))
                continue
            alpha = 255 if dist < -0.5 else int(max(0.0, min(1.0, (0.8 - dist) / 1.3)) * 255)
            t = (x + y) / (2.0 * size)
            bg_r = int(45 * (1 - t) + 13 * t)
            bg_g = int(212 * (1 - t) + 148 * t)
            bg_b = int(191 * (1 - t) + 136 * t)
            nx = x / size
            ny = y / size
            ink = 0.0
            if 0.16 <= nx <= 0.84:
                w1 = 0.39 + 0.11 * math.sin((nx - 0.16) / 0.68 * 2.0 * math.pi)
                w2 = 0.63 + 0.11 * math.sin((nx - 0.16) / 0.68 * 2.0 * math.pi)
                d = min(abs(ny - w1), abs(ny - w2))
                if d < 0.058:
                    ink = 1.0 if d < 0.044 else max(0.0, (0.058 - d) / 0.014)
            raw.extend((int(bg_r * (1 - ink) + 4 * ink), int(bg_g * (1 - ink) + 47 * ink), int(bg_b * (1 - ink) + 46 * ink), alpha))
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + _png_chunk(b"IEND", b"")
    ico = struct.pack("<HHH", 0, 1, 1) + struct.pack("<BBBBHHII", size, size, 0, 0, 1, 32, len(png), 22) + png
    st.ICON_FILE.parent.mkdir(parents=True, exist_ok=True)
    st.ICON_FILE.write_bytes(ico)
    return st.ICON_FILE


def ensure_tray_status_icon(state_key: str) -> Path:
    """生成带右下角状态指示灯的 64x64 系统托盘图标（off=待机灰青 / proxy=系统代理翠绿 / tun=TUN电光蓝紫）。"""
    sk = state_key if state_key in ("off", "proxy", "tun") else "off"
    out_path = st.CONFIG_DIR / f"tray_{sk}_v1.ico"
    if out_path.exists() and out_path.stat().st_size > 400:
        return out_path
    size = 64
    raw = bytearray()
    half = size / 2.0
    r = size * 0.24
    if sk == "tun":
        c1, c2 = (14, 165, 233), (99, 102, 241)
        dot_rgb = (56, 189, 248)
    elif sk == "proxy":
        c1, c2 = (45, 212, 191), (13, 148, 136)
        dot_rgb = (16, 235, 145)
    else:
        c1, c2 = (112, 138, 146), (71, 92, 102)
        dot_rgb = (148, 163, 184)
    dot_cx, dot_cy = size * 0.78, size * 0.78
    dot_r_in, dot_r_ring = size * 0.145, size * 0.205
    for y in range(size):
        raw.append(0)
        for x in range(size):
            px, py = x + 0.5, y + 0.5
            dd = math.hypot(px - dot_cx, py - dot_cy)
            if dd <= dot_r_ring + 0.7:
                ring_a = 255 if dd < dot_r_ring - 0.5 else int(max(0.0, min(1.0, (dot_r_ring + 0.7 - dd) / 1.2)) * 255)
                if dd <= dot_r_in:
                    raw.extend((dot_rgb[0], dot_rgb[1], dot_rgb[2], 255))
                elif dd <= dot_r_in + 1.0:
                    k = dd - dot_r_in
                    rr = int(dot_rgb[0] * (1 - k) + 255 * k)
                    gg = int(dot_rgb[1] * (1 - k) + 255 * k)
                    bb = int(dot_rgb[2] * (1 - k) + 255 * k)
                    raw.extend((rr, gg, bb, 255))
                else:
                    raw.extend((255, 255, 255, ring_a))
                continue
            dx = max(abs(px - half) - (half - r - 1), 0.0)
            dy = max(abs(py - half) - (half - r - 1), 0.0)
            dist = math.hypot(dx, dy) - r
            if dist > 0.8:
                raw.extend((0, 0, 0, 0))
                continue
            alpha = 255 if dist < -0.5 else int(max(0.0, min(1.0, (0.8 - dist) / 1.3)) * 255)
            t = (x + y) / (2.0 * size)
            bg_r = int(c1[0] * (1 - t) + c2[0] * t)
            bg_g = int(c1[1] * (1 - t) + c2[1] * t)
            bg_b = int(c1[2] * (1 - t) + c2[2] * t)
            nx, ny = x / size, y / size
            ink = 0.0
            if 0.16 <= nx <= 0.84:
                w1 = 0.39 + 0.11 * math.sin((nx - 0.16) / 0.68 * 2.0 * math.pi)
                w2 = 0.63 + 0.11 * math.sin((nx - 0.16) / 0.68 * 2.0 * math.pi)
                d = min(abs(ny - w1), abs(ny - w2))
                if d < 0.062:
                    ink = 1.0 if d < 0.045 else max(0.0, (0.062 - d) / 0.017)
            raw.extend((int(bg_r * (1 - ink) + 12 * ink), int(bg_g * (1 - ink) + 38 * ink), int(bg_b * (1 - ink) + 45 * ink), alpha))
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + _png_chunk(b"IEND", b"")
    ico = struct.pack("<HHH", 0, 1, 1) + struct.pack("<BBBBHHII", size, size, 0, 0, 1, 32, len(png), 22) + png
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(ico)
    return out_path
