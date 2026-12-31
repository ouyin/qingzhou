import atexit
import ctypes
import json
import math
import os
import re
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import zlib
from collections import deque
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:
    import pet as desktop_pet
except Exception:
    desktop_pet = None

# ==============================================================================
# 轻舟 — 独立极简智能代理客户端后端（零第三方依赖）
# ==============================================================================
APP_NAME = "轻舟"
APP_VERSION = "1.4.16"
VALID_UI_STYLES = ("anime", "xianxia", "apocalypse", "cyberpunk", "minimal")
REGION_KEYWORDS = {
    "香港": ("香港", "HK", "Hong Kong", "HongKong"),
    "日本": ("日本", "JP", "Japan", "东京", "大阪"),
    "新加坡": ("新加坡", "SG", "Singapore", "狮城"),
    "台湾": ("台湾", "TW", "Taiwan", "台北"),
    "美国": ("美国", "US", "United States", "洛杉矶", "硅谷", "西雅图"),
    "韩国": ("韩国", "KR", "Korea", "首尔"),
    "英国": ("英国", "UK", "United Kingdom", "伦敦"),
    "自动": (),
}
IS_FROZEN = getattr(sys, "frozen", False)
BASE_DIR = Path(sys.executable).resolve().parent if IS_FROZEN else Path(__file__).resolve().parent
RES_DIR = Path(getattr(sys, "_MEIPASS", BASE_DIR)) if IS_FROZEN else BASE_DIR
CORE_DIR = (RES_DIR if IS_FROZEN else BASE_DIR) / "core"
CORE_EXE = CORE_DIR / "mihomo.exe"


def resolve_config_dir() -> Path:
    env_dir = os.environ.get("QINGZHOU_CONFIG_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    portable_dir = BASE_DIR / "config"
    # Local dev or portable ZIP with config.yaml next to exe keeps using ./config
    if not IS_FROZEN or (portable_dir / "config.yaml").exists():
        return portable_dir
    appdata = os.environ.get("APPDATA", "").strip()
    if appdata:
        return Path(appdata) / "Qingzhou"
    return Path.home() / ".qingzhou"


CONFIG_DIR = resolve_config_dir()
CONFIG_FILE = CONFIG_DIR / "config.yaml"
META_FILE = CONFIG_DIR / "profile_meta.json"
TRAFFIC_FILE = CONFIG_DIR / "traffic_stats.json"
RULES_FILE = CONFIG_DIR / "custom_rules.json"
PREFS_FILE = CONFIG_DIR / "user_prefs.json"
LOG_FILE = CONFIG_DIR / "mihomo.log"
PID_FILE = CONFIG_DIR / "mihomo.pid"
PORT_FILE = CONFIG_DIR / "web_port.txt"
UI_FILE = RES_DIR / "ui" / "index.html"
ICON_FILE = RES_DIR / "ui" / "qingzhou.ico"
PET_HAPPY_FILE = RES_DIR / "ui" / "pet" / "pet_happy.png"
PET_SLEEP_FILE = RES_DIR / "ui" / "pet" / "pet_sleep.png"
AUTOSTART_NAME = "Qingzhou"
LEGACY_AUTOSTART_NAME = "QingZhouProxy"

WEB_HOST = "127.0.0.1"
WEB_PORT = 8765
WEB_TOKEN = secrets.token_urlsafe(24)
MIHOMO_HOST = "127.0.0.1"
MIHOMO_PORT = 9090
MIHOMO_API = "http://" + f"{MIHOMO_HOST}:{MIHOMO_PORT}"
MIHOMO_SECRET = secrets.token_urlsafe(16)
DEFAULT_PROXY_PORT = 7890
_current_proxy_port = DEFAULT_PROXY_PORT
PROXY_ADDR = f"127.0.0.1:{DEFAULT_PROXY_PORT}"
PROXY_OVERRIDE = "localhost;127.*;10.*;172.16.*;192.168.*;<local>"
DELAY_TEST_URL = "http://" + "www.gstatic.com/generate_204"
RULE_MARKER_START = "# >>> QingZhou Custom Rules Start"
RULE_MARKER_END = "# <<< QingZhou Custom Rules End"

DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
REPO_OWNER = "ouyin"
REPO_NAME = "qingzhou"
DEFAULT_UPDATE_URLS = (
    "https://" + f"{REPO_OWNER}.github.io/{REPO_NAME}/latest.json",
    "https://" + f"github.com/{REPO_OWNER}/{REPO_NAME}/releases/latest/download/latest.json",
)
UPDATE_MANIFEST_URL = os.environ.get("QINGZHOU_UPDATE_URL", "").strip()

_lan_ip_cache = ("127.0.0.1", 0.0)
_custom_rules_count = None


def _is_port_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False


def _find_free_port(host: str, preferred: int, max_tries: int = 50) -> int:
    for p in range(preferred, preferred + max_tries):
        if _is_port_free(host, p):
            return p
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return int(s.getsockname()[1])


def _update_proxy_port_from_cfg(cfg: dict | None) -> int:
    global _current_proxy_port, PROXY_ADDR
    if isinstance(cfg, dict):
        port = int(cfg.get("mixed-port") or cfg.get("port") or 0)
        if 1 <= port <= 65535:
            _current_proxy_port = port
            PROXY_ADDR = f"127.0.0.1:{port}"
    return _current_proxy_port


def get_proxy_port() -> int:
    return _current_proxy_port


def get_proxy_addr() -> str:
    return f"127.0.0.1:{_current_proxy_port}"


def _parse_semver(ver: str) -> tuple:
    clean = ver.strip().lstrip("vV").split("-", 1)[0]
    nums = []
    for part in clean.split("."):
        nums.append(int(part) if part.isdigit() else 0)
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums[:3])


def _get_update_manifest_urls() -> list[str]:
    if UPDATE_MANIFEST_URL:
        return [UPDATE_MANIFEST_URL]
    try:
        if PREFS_FILE.exists():
            prefs = json.loads(PREFS_FILE.read_text(encoding="utf-8"))
            url = str(prefs.get("update_url", "")).strip()
            if url:
                return [url]
    except Exception:
        pass
    return list(DEFAULT_UPDATE_URLS)


def check_for_update(timeout: float = 6.0) -> dict:
    urls = _get_update_manifest_urls()
    data = None
    last_err = ""
    for manifest_url in urls:
        try:
            raw_text, _hdrs, _via_proxy = _fetch_url_with_fallback(
                manifest_url,
                {"User-Agent": f"Qingzhou/{APP_VERSION}"},
                timeout=timeout,
            )
            parsed = json.loads(raw_text)
            if isinstance(parsed, dict) and parsed.get("version"):
                data = parsed
                break
        except Exception as exc:
            last_err = str(exc)
            continue

    if not data:
        return {
            "ok": False,
            "current_version": APP_VERSION,
            "has_update": False,
            "error": "无法连接更新源，请先开启代理连接或稍后重试" + (f"（{last_err}）" if last_err else ""),
        }

    latest_ver = str(data.get("version", "")).strip().lstrip("vV")
    has_update = bool(latest_ver) and _parse_semver(latest_ver) > _parse_semver(APP_VERSION)
    platforms = data.get("platforms") or {}
    return {
        "ok": True,
        "current_version": APP_VERSION,
        "latest_version": latest_ver,
        "tag": data.get("tag") or (f"v{latest_ver}" if latest_ver else ""),
        "has_update": has_update,
        "force_update": bool(data.get("force_update", False)),
        "notes": data.get("notes", ""),
        "release_url": data.get("release_url", ""),
        "installer": platforms.get("windows-x86_64"),
        "portable": platforms.get("windows-x86_64-portable"),
    }

core_proc = None
core_log_handle = None
core_start_ts = None
core_lock = threading.Lock()
tun_lock = threading.Lock()
sysproxy_lock = threading.Lock()
server_ref = None

stats_lock = threading.Lock()
seen_conns = {}
traffic_stats = {
    "total_up": 0,
    "total_down": 0,
    "total_reqs": 0,
    "by_host": {},
    "by_node": {},
    "by_app": {},
    "by_route": {},
    "hourly": {},
    "daily": {},
    "recent_reqs": [],
}
live_state = {
    "up": 0,
    "down": 0,
    "peak_up": 0,
    "peak_down": 0,
    "active": 0,
    "conns": [],
    "scene": "daily",
    "current_node": "",
    "mode": "rule",
    "tun_enabled": False,
}
_last_save_ts = 0.0


def _is_windows() -> bool:
    return sys.platform == "win32"


def _load_json(path: Path, default):
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return default


def _save_json(path: Path, obj):
    tmp_path = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp_path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path and tmp_path.exists():
            try:
                tmp_path.unlink()
            except Exception:
                pass


def _load_traffic_stats():
    saved = _load_json(TRAFFIC_FILE, {})
    for k in traffic_stats:
        if k in saved:
            traffic_stats[k] = saved[k]


def _save_traffic_stats():
    _save_json(TRAFFIC_FILE, traffic_stats)


def load_custom_rules() -> list:
    global _custom_rules_count
    data = _load_json(RULES_FILE, [])
    rules = data if isinstance(data, list) else []
    _custom_rules_count = len(rules)
    return rules


def save_custom_rules(rules: list):
    global _custom_rules_count
    _custom_rules_count = len(rules)
    _save_json(RULES_FILE, rules)


def get_custom_rules_count() -> int:
    if _custom_rules_count is None:
        return len(load_custom_rules())
    return _custom_rules_count


def _is_group_type(t: str) -> bool:
    return t in ("Selector", "URLTest", "Fallback", "LoadBalance")


_prefs_lock = threading.Lock()
_prefs_cache: dict | None = None


def load_prefs() -> dict:
    global _prefs_cache
    with _prefs_lock:
        if _prefs_cache is None:
            data = _load_json(PREFS_FILE, {})
            _prefs_cache = data if isinstance(data, dict) else {}
        return dict(_prefs_cache)


def save_prefs(prefs: dict):
    global _prefs_cache
    clean = dict(prefs) if isinstance(prefs, dict) else {}
    with _prefs_lock:
        _prefs_cache = clean
    _save_json(PREFS_FILE, clean)


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def ensure_xidu_icon() -> Path:
    """用纯 Python 生成轻舟圆角青玉波纹桌面图标 ui/qingzhou.ico（零第三方依赖）。"""
    if ICON_FILE.exists() and ICON_FILE.stat().st_size > 1000:
        return ICON_FILE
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
    ICON_FILE.parent.mkdir(parents=True, exist_ok=True)
    ICON_FILE.write_bytes(ico)
    return ICON_FILE


def ensure_tray_status_icon(state_key: str) -> Path:
    """生成带右下角状态指示灯的 64x64 系统托盘图标（off=待机灰青 / proxy=系统代理翠绿 / tun=TUN电光蓝紫）。"""
    sk = state_key if state_key in ("off", "proxy", "tun") else "off"
    out_path = CONFIG_DIR / f"tray_{sk}_v1.ico"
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


def _pythonw_exe() -> str:
    cand = Path(sys.executable).with_name("pythonw.exe")
    return str(cand if cand.exists() else Path(sys.executable))


def _launch_target() -> tuple[str, str]:
    """返回当前运行形态的可执行文件路径与启动参数（兼容源码与打包 EXE）。"""
    if IS_FROZEN:
        return str(Path(sys.executable).resolve()), ""
    return _pythonw_exe(), f'"{Path(__file__).resolve()}"'


def _desktop_shortcut_path() -> Path:
    return Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop" / "轻舟.lnk"


def _startmenu_shortcut_path() -> Path:
    appdata = os.environ.get("APPDATA", str(Path.home()))
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "轻舟.lnk"


def get_autostart() -> bool:
    if not _is_windows():
        return False
    import winreg
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ) as key:
            for name in (AUTOSTART_NAME, LEGACY_AUTOSTART_NAME):
                try:
                    winreg.QueryValueEx(key, name)
                    return True
                except FileNotFoundError:
                    continue
    except Exception:
        pass
    return False


def set_autostart(enable: bool) -> dict:
    if not _is_windows():
        return {"ok": False, "error": "开机自启仅支持 Windows"}
    import winreg
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
            if enable:
                exe, args = _launch_target()
                cmd = f'"{exe}" {args}' if args else f'"{exe}"'
                winreg.SetValueEx(key, AUTOSTART_NAME, 0, winreg.REG_SZ, cmd)
                try:
                    winreg.DeleteValue(key, LEGACY_AUTOSTART_NAME)
                except FileNotFoundError:
                    pass
            else:
                for name in (AUTOSTART_NAME, LEGACY_AUTOSTART_NAME):
                    try:
                        winreg.DeleteValue(key, name)
                    except FileNotFoundError:
                        pass
        return {"ok": True, "autostart": get_autostart()}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def create_shortcuts() -> dict:
    if not _is_windows():
        return {"ok": False, "error": "仅支持 Windows 创建快捷方式"}
    try:
        icon = ensure_xidu_icon()
        exe, args = _launch_target()
        target_ps = exe.replace("'", "''")
        args_ps = args.replace("'", "''")
        workdir = str(BASE_DIR).replace("'", "''")
        ico = (f"{exe},0" if IS_FROZEN else str(icon)).replace("'", "''")
        desktop_lnk = str(_desktop_shortcut_path()).replace("'", "''")
        menu_lnk = str(_startmenu_shortcut_path()).replace("'", "''")
        ps = (
            "$ws = New-Object -ComObject WScript.Shell; "
            f"foreach ($p in @('{desktop_lnk}', '{menu_lnk}')) {{ "
            "$d = Split-Path -Parent $p; if (-not (Test-Path $p) -and -not (Test-Path $d)) { New-Item -ItemType Directory -Force -Path $d | Out-Null }; "
            "$s = $ws.CreateShortcut($p); "
            f"$s.TargetPath = '{target_ps}'; "
            f"$s.Arguments = '{args_ps}'; "
            f"$s.WorkingDirectory = '{workdir}'; "
            f"$s.IconLocation = '{ico}'; "
            "$s.Description = '轻舟 智能代理客户端'; "
            "$s.Save() }"
        )
        subprocess.run(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
            check=True,
            timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        for old_lnk in (
            Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop" / "轻舟 QingZhou.lnk",
            Path(os.environ.get("APPDATA", str(Path.home()))) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "轻舟 QingZhou.lnk",
        ):
            try:
                if old_lnk.exists():
                    old_lnk.unlink()
            except Exception:
                pass
        return {"ok": True, "desktop": str(_desktop_shortcut_path()), "startmenu": str(_startmenu_shortcut_path()), "icon": str(icon)}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def remove_shortcuts() -> dict:
    removed = []
    for p in (
        _desktop_shortcut_path(),
        _startmenu_shortcut_path(),
        Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop" / "轻舟 QingZhou.lnk",
        Path(os.environ.get("APPDATA", str(Path.home()))) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "轻舟 QingZhou.lnk",
    ):
        try:
            if p.exists():
                p.unlink()
                removed.append(str(p))
        except Exception:
            pass
    set_autostart(False)
    return {"ok": True, "removed": removed}


_is_admin_cached: bool | None = None


def is_admin() -> bool:
    global _is_admin_cached
    if not _is_windows():
        return False
    if _is_admin_cached is None:
        try:
            _is_admin_cached = bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            _is_admin_cached = False
    return _is_admin_cached


def _check_tun_active() -> bool:
    try:
        cfg = mihomo_request("GET", "/configs", timeout=2.0)
        return bool((cfg.get("tun") or {}).get("enable", False))
    except Exception:
        return False


def set_tun(enable: bool) -> dict:
    if not tun_lock.acquire(blocking=False):
        return {"ok": False, "error": "虚拟网卡正在切换中，请稍候"}
    try:
        if not is_api_online():
            return {"ok": False, "error": "请先点击「立即连接」启动内核"}
        if enable and not is_admin():
            return {"ok": False, "need_admin": True, "error": "开启虚拟网卡需要管理员权限"}
        if enable:
            payload = {
                "tun": {
                    "enable": True,
                    "stack": "mixed",
                    "auto-route": True,
                    "auto-detect-interface": True,
                    "dns-hijack": ["any:53"],
                }
            }
        else:
            payload = {"tun": {"enable": False}}
        mihomo_request("PATCH", "/configs", payload, timeout=5)
        time.sleep(0.5)
        active = _check_tun_active()

        # 如果内核仍是旧的无权限进程（会导致 Access is denied），自动用当前管理员权限重启内核后再试一次
        if enable and not active:
            stop_core()
            kill_stale_mihomo()
            r = start_core()
            if r.get("ok"):
                enforce_pinned_hk_node(force_hk=False)
                mihomo_request("PATCH", "/configs", payload, timeout=5)
                time.sleep(0.6)
                active = _check_tun_active()

        if enable and not active:
            return {"ok": False, "need_admin": True, "error": "虚拟网卡启动失败，需要管理员权限"}

        with stats_lock:
            live_state["tun_enabled"] = bool(active)
        prefs = load_prefs()
        prefs["tun_enabled"] = bool(active)
        save_prefs(prefs)
        return {"ok": True, "tun_enabled": bool(active)}
    except Exception as e:
        return {"ok": False, "error": f"切换虚拟网卡失败：{e}"}
    finally:
        tun_lock.release()


def relaunch_as_admin(enable_tun_after: bool = False) -> dict:
    if not _is_windows():
        return {"ok": False, "error": "仅支持 Windows"}
    try:
        if enable_tun_after:
            prefs = load_prefs()
            prefs["pending_tun_on"] = True
            save_prefs(prefs)
        exe, args = _launch_target()
        elevated_args = f"{args} --elevated-relaunch".strip() if args else "--elevated-relaunch"
        # 先申请提权，用户点「否」或取消时绝不中断当前内核连接或关闭软件
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, elevated_args, str(BASE_DIR), 1)
        if rc > 32:
            # 立即释放单实例 Mutex，并短暂延迟后关闭旧进程让位给新提权进程
            _release_single_instance_mutex()
            threading.Timer(0.15, shutdown_all).start()
            return {"ok": True}
        if enable_tun_after:
            prefs = load_prefs()
            prefs["pending_tun_on"] = False
            save_prefs(prefs)
        return {"ok": False, "error": "已取消管理员授权，当前连接保持不变"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def get_settings_info() -> dict:
    prefs = load_prefs()
    allow_lan = False
    if is_api_online():
        try:
            cfg = mihomo_request("GET", "/configs", timeout=1.0)
            allow_lan = bool(cfg.get("allow-lan", False))
            _update_proxy_port_from_cfg(cfg)
        except Exception:
            pass
    return {
        "ok": True,
        "autostart": get_autostart(),
        "auto_connect": bool(prefs.get("auto_connect", False)),
        "pet_enabled": bool(prefs.get("pet_enabled", True)),
        "pet_size": int(prefs.get("pet_size", 184)),
        "ui_style": prefs.get("ui_style", "anime"),
        "ui_theme": prefs.get("ui_theme", "light"),
        "fav_nodes": list(prefs.get("fav_nodes") or []),
        "node_sort": str(prefs.get("node_sort", "default") or "default"),
        "lock_ip": bool(prefs.get("lock_ip", True)),
        "preferred_region": str(prefs.get("preferred_region", "香港") or "香港"),
        "pinned_node": prefs.get("pinned_node", ""),
        "allow_lan": allow_lan,
        "lan_ip": get_lan_ip(force=True),
        "proxy_addr": get_proxy_addr(),
        "proxy_port": get_proxy_port(),
        "icon_exists": ICON_FILE.exists(),
        "shortcut_exists": _desktop_shortcut_path().exists(),
    }


def set_fav_nodes(fav_nodes=None, node_sort=None) -> dict:
    prefs = load_prefs()
    if isinstance(fav_nodes, list):
        cleaned = []
        seen = set()
        for item in fav_nodes:
            s = str(item or "").strip()
            if s and len(s) <= 128 and s not in seen:
                seen.add(s)
                cleaned.append(s)
                if len(cleaned) >= 150:
                    break
        prefs["fav_nodes"] = cleaned
    if node_sort in ("default", "delay"):
        prefs["node_sort"] = node_sort
    save_prefs(prefs)
    return {
        "ok": True,
        "fav_nodes": list(prefs.get("fav_nodes") or []),
        "node_sort": prefs.get("node_sort", "default"),
    }


_ISO_LOC_NAMES = {
    "HK": "香港", "JP": "日本", "SG": "新加坡", "TW": "台湾", "US": "美国",
    "KR": "韩国", "GB": "英国", "UK": "英国", "DE": "德国", "FR": "法国",
    "NL": "荷兰", "CA": "加拿大", "AU": "澳大利亚", "IN": "印度", "MY": "马来西亚",
    "TH": "泰国", "VN": "越南", "PH": "菲律宾", "RU": "俄罗斯", "CN": "中国大陆",
}


def probe_connectivity() -> dict:
    """并发探测当前出口 IP/归属地与 Google、GitHub、ChatGPT、YouTube 四类站点真实握手延迟。"""
    from concurrent.futures import ThreadPoolExecutor

    core_on = bool(is_core_running() or is_api_online())
    p_port = get_proxy_port()
    p_addr = get_proxy_addr()
    if core_on:
        handler = urllib.request.ProxyHandler({"http": p_addr, "https": p_addr})
    else:
        handler = urllib.request.ProxyHandler({})
    opener = urllib.request.build_opener(handler)
    ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"

    def _fetch_ip() -> dict:
        # 1) ipinfo.io/json（含国家、城市与 ASN/运营商）
        try:
            req = urllib.request.Request("https://ipinfo.io/json", headers={"User-Agent": ua})
            with opener.open(req, timeout=3.2) as r:
                d = json.loads(r.read(8192).decode("utf-8", errors="replace"))
                if d.get("ip"):
                    code = str(d.get("country") or "").upper()
                    country = _ISO_LOC_NAMES.get(code) or code
                    city = str(d.get("city") or d.get("region") or "").strip()
                    loc = f"{country} · {city}" if (country and city and city != country) else (country or city)
                    isp = str(d.get("org") or "").strip()
                    return {"ip": str(d["ip"]), "location": loc or "未知地区", "isp": isp}
        except Exception:
            pass
        # 2) Cloudflare trace 兜底
        try:
            req = urllib.request.Request("https://cloudflare.com/cdn-cgi/trace", headers={"User-Agent": ua})
            with opener.open(req, timeout=3.0) as r:
                txt = r.read(4096).decode("utf-8", errors="replace")
                kv = {}
                for line in txt.splitlines():
                    if "=" in line:
                        k, v = line.split("=", 1)
                        kv[k.strip()] = v.strip()
                if kv.get("ip"):
                    code = kv.get("loc", "").upper()
                    colo = kv.get("colo", "").upper()
                    country = _ISO_LOC_NAMES.get(code, code or "未知地区")
                    loc = f"{country} ({colo})" if colo else country
                    return {"ip": kv["ip"], "location": loc, "isp": ""}
        except Exception:
            pass
        return {"ip": "", "location": "获取超时", "isp": ""}

    targets = [
        ("google", "Google", DELAY_TEST_URL),
        ("github", "GitHub", "https://api.github.com/rate_limit"),
        ("chatgpt", "ChatGPT", "https://chatgpt.com/cdn-cgi/trace"),
        ("youtube", "YouTube", "https://www.youtube.com/generate_204"),
    ]

    def _probe_one(item) -> dict:
        key, name, url = item
        t0 = time.perf_counter()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": ua})
            with opener.open(req, timeout=3.6) as resp:
                resp.read(128)
                ms = max(1, int(round((time.perf_counter() - t0) * 1000)))
                return {"key": key, "name": name, "ok": True, "ms": ms}
        except urllib.error.HTTPError as he:
            if he.code < 500:
                ms = max(1, int(round((time.perf_counter() - t0) * 1000)))
                return {"key": key, "name": name, "ok": True, "ms": ms}
            return {"key": key, "name": name, "ok": False, "ms": -1}
        except Exception:
            return {"key": key, "name": name, "ok": False, "ms": -1}

    with ThreadPoolExecutor(max_workers=5) as ex:
        fut_ip = ex.submit(_fetch_ip)
        fut_sites = [ex.submit(_probe_one, t) for t in targets]
        ip_res = fut_ip.result()
        sites_res = [f.result() for f in fut_sites]

    with stats_lock:
        cur_node = live_state.get("current_node", "")
    return {
        "ok": True,
        "via_proxy": core_on,
        "proxy_port": p_port,
        "node": cur_node,
        "ip": ip_res.get("ip", ""),
        "location": ip_res.get("location", ""),
        "isp": ip_res.get("isp", ""),
        "sites": sites_res,
        "checked_at": datetime.now().strftime("%H:%M:%S"),
    }


def _match_region_nodes(real_nodes: list[str], region: str) -> list[str]:
    r = (region or "香港").strip()
    if r in REGION_KEYWORDS:
        kws = REGION_KEYWORDS[r]
    else:
        kws = tuple(x.strip() for x in re.split(r"[,，/\s]+", r) if x.strip())
    if not kws:
        return list(real_nodes)
    low_kws = tuple(k.lower() for k in kws)
    return [c for c in real_nodes if any(k in c.lower() for k in low_kws)]


def enforce_pinned_hk_node(force_hk: bool = False) -> dict:
    """按用户配置锁定固定节点（默认锁定首选地区或上次手动选中的节点），关闭锁定时跳过。"""
    prefs = load_prefs()
    if not prefs.get("lock_ip", True):
        return {"ok": True, "skipped": True, "node": "", "reason": "已关闭固定节点锁定"}
    if not is_api_online():
        return {"ok": False, "error": "内核未运行"}
    try:
        data = mihomo_request("GET", "/proxies", timeout=3)
        proxies = data.get("proxies", {})
        groups = [
            (n, info)
            for n, info in proxies.items()
            if info.get("type") == "Selector" and n != "GLOBAL"
        ]
        if not groups:
            return {"ok": False, "error": "未找到可锁定的策略组"}
        gname, ginfo = groups[0]
        candidates = ginfo.get("all") or []
        real_nodes = [c for c in candidates if not _is_group_type(proxies.get(c, {}).get("type", ""))]
        pinned = prefs.get("pinned_node", "")
        region = str(prefs.get("preferred_region", "香港") or "香港").strip()

        target = None
        if not force_hk and pinned and pinned in real_nodes:
            target = pinned
        else:
            matched = _match_region_nodes(real_nodes, region)
            target = matched[0] if matched else (real_nodes[0] if real_nodes else None)

        if not target:
            return {"ok": False, "error": "未找到可用的固定节点"}

        if ginfo.get("now") != target:
            mihomo_request("PUT", f"/proxies/{urllib.parse.quote(gname, safe='')}", {"name": target}, timeout=3)
        with stats_lock:
            live_state["current_node"] = target
        prefs["pinned_node"] = target
        save_prefs(prefs)
        return {"ok": True, "group": gname, "node": target, "region": region}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def set_lock_node_config(lock_ip=None, preferred_region=None, reset_pinned: bool = False) -> dict:
    prefs = load_prefs()
    if lock_ip is not None:
        prefs["lock_ip"] = bool(lock_ip)
    if preferred_region is not None:
        region = str(preferred_region).strip() or "香港"
        prefs["preferred_region"] = region
    if reset_pinned:
        prefs["pinned_node"] = ""
    save_prefs(prefs)
    locked = None
    if prefs.get("lock_ip", True) and is_api_online():
        locked = enforce_pinned_hk_node(force_hk=bool(reset_pinned))
        prefs = load_prefs()
    return {
        "ok": True,
        "lock_ip": bool(prefs.get("lock_ip", True)),
        "preferred_region": str(prefs.get("preferred_region", "香港") or "香港"),
        "pinned_node": prefs.get("pinned_node", ""),
        "locked": locked,
    }


def _get_primary_group_name() -> str:
    info = get_profile_info()
    names = info.get("group_names") or []
    return names[0] if names else "PROXY"


def apply_custom_rules_to_yaml() -> dict:
    """将自定义域名分流规则安全注入到 config.yaml 的 rules: 顶部，并热重载内核。"""
    if not CONFIG_FILE.exists():
        return {"ok": False, "error": "config.yaml 不存在"}
    rules = load_custom_rules()
    text = CONFIG_FILE.read_text(encoding="utf-8", errors="replace")

    pattern = re.compile(
        rf"\n?[ \t]*{re.escape(RULE_MARKER_START)}.*?{re.escape(RULE_MARKER_END)}\n?",
        flags=re.S,
    )
    text = pattern.sub("\n", text)

    primary_group = _get_primary_group_name()
    if rules:
        m_indent = re.search(r"^rules:[ \t]*\n(?:[ \t]*#[^\n]*\n|[ \t]*\n)*([ \t]*)- ", text, flags=re.M)
        indent = m_indent.group(1) if m_indent is not None else "  "
        block_lines = [f"{indent}{RULE_MARKER_START}"]
        for r in rules:
            dom = r.get("domain", "").strip()
            act = r.get("action", "DIRECT").upper()
            target = "DIRECT" if act == "DIRECT" else ("REJECT" if act == "REJECT" else primary_group)
            if dom:
                if re.match(r"^\d+\.\d+\.\d+\.\d+$", dom):
                    block_lines.append(f"{indent}- 'IP-CIDR,{dom}/32,{target},no-resolve'")
                else:
                    block_lines.append(f"{indent}- 'DOMAIN-SUFFIX,{dom},{target}'")
        block_lines.append(f"{indent}{RULE_MARKER_END}")
        block = "\n".join(block_lines) + "\n"

        m = re.search(r"(^rules:[ \t]*\n)", text, flags=re.M)
        if m:
            idx = m.end()
            text = text[:idx] + block + text[idx:]
        else:
            text += "\nrules:\n" + block

    tmp_cfg = CONFIG_DIR / "config.yaml.tmp"
    tmp_cfg.write_text(text, encoding="utf-8")
    ok, err_msg = validate_config_file(tmp_cfg)
    if not ok:
        try:
            tmp_cfg.unlink()
        except Exception:
            pass
        return {"ok": False, "error": f"规则校验未通过，已保持原配置：{err_msg}"}
    os.replace(tmp_cfg, CONFIG_FILE)

    reloaded = False
    if is_api_online():
        prev_tun = False
        prev_lan = None
        prev_mode = None
        try:
            cur_cfg = mihomo_request("GET", "/configs", timeout=2.0)
            prev_tun = bool((cur_cfg.get("tun") or {}).get("enable", False))
            prev_lan = cur_cfg.get("allow-lan")
            prev_mode = cur_cfg.get("mode")
        except Exception:
            pass
        try:
            mihomo_request("PUT", "/configs?force=true", {"path": str(CONFIG_FILE)}, timeout=6)
            reloaded = True
            patch_payload = {}
            if isinstance(prev_lan, bool):
                patch_payload["allow-lan"] = prev_lan
            if prev_mode in ("rule", "global", "direct"):
                patch_payload["mode"] = prev_mode
            if prev_tun and is_admin():
                patch_payload["tun"] = {
                    "enable": True,
                    "stack": "mixed",
                    "auto-route": True,
                    "auto-detect-interface": True,
                    "dns-hijack": ["any:53"],
                }
            if patch_payload:
                mihomo_request("PATCH", "/configs", patch_payload, timeout=4)
        except Exception:
            pass
    return {"ok": True, "reloaded": reloaded, "count": len(rules)}


def validate_config_file(path: Path) -> tuple[bool, str]:
    if not CORE_EXE.exists():
        return True, ""
    try:
        res = subprocess.run(
            [str(CORE_EXE), "-t", "-d", str(CONFIG_DIR), "-f", str(path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW if _is_windows() else 0,
        )
        if res.returncode == 0:
            return True, ""
        tail = " ".join((res.stdout or "").strip().splitlines()[-2:])
        return False, tail[:240] or "配置文件语法错误"
    except subprocess.TimeoutExpired:
        return False, "配置校验超时（>5秒）"
    except Exception as e:
        return False, str(e)


def _is_valid_rule_target(target: str) -> bool:
    if not target or len(target) > 253:
        return False
    if re.match(r"^\d{1,3}(\.\d{1,3}){3}$", target):
        return all(0 <= int(part) <= 255 for part in target.split("."))
    return bool(re.match(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$", target))


def upsert_custom_rule(domain: str, action: str) -> dict:
    domain = domain.strip().lower()
    if not domain or domain == "未知" or not _is_valid_rule_target(domain):
        return {"ok": False, "error": "域名或 IP 格式无效"}
    action = action.upper()
    if action not in ("DIRECT", "PROXY", "REJECT"):
        return {"ok": False, "error": "不支持的规则动作"}
    rules = [r for r in load_custom_rules() if r.get("domain", "").lower() != domain]
    rules.insert(0, {"domain": domain, "action": action, "ts": datetime.now().strftime("%Y-%m-%d %H:%M")})
    save_custom_rules(rules)
    res = apply_custom_rules_to_yaml()
    return {**res, "rules": rules}


def delete_custom_rule(domain: str) -> dict:
    domain = domain.strip().lower()
    rules = [r for r in load_custom_rules() if r.get("domain", "").lower() != domain]
    save_custom_rules(rules)
    res = apply_custom_rules_to_yaml()
    return {**res, "rules": rules}


def get_lan_ip(force: bool = False) -> str:
    global _lan_ip_cache
    cached_ip, cached_ts = _lan_ip_cache
    now = time.time()
    if not force and (now - cached_ts) < 30.0:
        return cached_ip
    ip = "127.0.0.1"
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("223.5.5.5", 80))
            ip = s.getsockname()[0]
    except Exception:
        pass
    _lan_ip_cache = (ip, now)
    return ip


class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_ulong),
        ("PageFaultCount", ctypes.c_ulong),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


def _get_pid_working_set_bytes(pid: int) -> int:
    if not _is_windows() or not pid:
        return 0
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int
    get_mem = getattr(kernel32, "K32GetProcessMemoryInfo", None)
    if get_mem is None:
        get_mem = ctypes.windll.psapi.GetProcessMemoryInfo
    get_mem.argtypes = [ctypes.c_void_p, ctypes.POINTER(_PROCESS_MEMORY_COUNTERS), ctypes.c_uint32]
    get_mem.restype = ctypes.c_int

    handle = kernel32.OpenProcess(0x1000, 0, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        handle = kernel32.OpenProcess(0x0410, 0, pid)  # PROCESS_QUERY_INFORMATION | PROCESS_VM_READ
    if not handle:
        return 0
    try:
        counters = _PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(_PROCESS_MEMORY_COUNTERS)
        if get_mem(handle, ctypes.byref(counters), counters.cb):
            return int(counters.WorkingSetSize)
        return 0
    finally:
        kernel32.CloseHandle(handle)


def get_memory_info() -> dict:
    core_mb = 0.0
    app_mb = 0.0
    if _is_windows():
        try:
            app_bytes = _get_pid_working_set_bytes(os.getpid())
            app_mb = round(app_bytes / (1024 * 1024), 1)
            with core_lock:
                core_pid = core_proc.pid if (core_proc is not None and core_proc.poll() is None) else 0
            if core_pid:
                core_bytes = _get_pid_working_set_bytes(core_pid)
                core_mb = round(core_bytes / (1024 * 1024), 1)
        except Exception:
            pass
    return {"core_mb": core_mb, "app_mb": app_mb, "total_mb": round(core_mb + app_mb, 1)}


def _traffic_collector_loop():
    global _last_save_ts
    last_up_sum = None
    last_down_sum = None
    last_ts = time.time()
    loop_tick = 0

    while True:
        time.sleep(2.0)
        loop_tick += 1
        try:
            data = mihomo_request("GET", "/connections", timeout=2.0)
        except Exception:
            with stats_lock:
                live_state["up"] = 0
                live_state["down"] = 0
                live_state["active"] = 0
                live_state["conns"] = []
                live_state["current_node"] = ""
            continue

        now = time.time()
        dt = max(now - last_ts, 0.5)
        last_ts = now

        conns = data.get("connections") or []
        cur_up_total = int(data.get("uploadTotal") or 0)
        cur_down_total = int(data.get("downloadTotal") or 0)

        spd_up = max(0, cur_up_total - last_up_sum) / dt if last_up_sum is not None else 0
        spd_down = max(0, cur_down_total - last_down_sum) / dt if last_down_sum is not None else 0
        last_up_sum = cur_up_total
        last_down_sum = cur_down_total

        day_key = datetime.now().strftime("%Y-%m-%d")
        hour_key = datetime.now().strftime("%Y-%m-%d %H")
        time_short = datetime.now().strftime("%H:%M")
        active_ids = set()
        cur_list = []

        with stats_lock:
            total_du = 0
            total_dd = 0
            for c in conns:
                cid = c.get("id", "")
                if not cid:
                    continue
                active_ids.add(cid)
                up = int(c.get("upload") or 0)
                down = int(c.get("download") or 0)
                is_first = cid not in seen_conns
                prev_up, prev_down = seen_conns.get(cid, (0, 0))
                du = max(0, up - prev_up)
                dd = max(0, down - prev_down)
                seen_conns[cid] = (up, down)

                meta = c.get("metadata") or {}
                host = meta.get("host") or meta.get("destinationIP") or "未知"
                chains = c.get("chains") or []
                node = chains[0] if chains else "DIRECT"
                rule = c.get("rule") or "MATCH"
                rule_payload = c.get("rulePayload") or ""
                rule_label = f"{rule} ({rule_payload})" if rule_payload else rule
                route_cat = "直连" if node == "DIRECT" else ("拦截" if node == "REJECT" else "代理")
                proc_path = meta.get("processPath") or ""
                app_name = Path(proc_path).name if proc_path else "浏览器/系统"

                if is_first:
                    traffic_stats["total_reqs"] += 1
                    traffic_stats["recent_reqs"].insert(
                        0,
                        {
                            "time": time_short,
                            "host": host,
                            "node": node,
                            "rule": rule_label,
                            "route": route_cat,
                            "app": app_name,
                            "total": up + down,
                        },
                    )
                    if len(traffic_stats["recent_reqs"]) > 80:
                        traffic_stats["recent_reqs"] = traffic_stats["recent_reqs"][:80]

                if du > 0 or dd > 0:
                    total_du += du
                    total_dd += dd
                    traffic_stats["total_up"] += du
                    traffic_stats["total_down"] += dd

                    h = traffic_stats["by_host"].setdefault(
                        host,
                        {"up": 0, "down": 0, "hits": 0, "last_node": node, "last_rule": rule_label, "last_app": app_name, "last_seen": 0},
                    )
                    h["up"] += du
                    h["down"] += dd
                    if is_first:
                        h["hits"] += 1
                    h["last_node"] = node
                    h["last_rule"] = rule_label
                    h["last_app"] = app_name
                    h["last_seen"] = int(now)

                    n = traffic_stats["by_node"].setdefault(node, {"up": 0, "down": 0, "hits": 0})
                    n["up"] += du
                    n["down"] += dd
                    if is_first:
                        n["hits"] += 1

                    a = traffic_stats["by_app"].setdefault(app_name, {"up": 0, "down": 0, "hits": 0})
                    a["up"] += du
                    a["down"] += dd
                    if is_first:
                        a["hits"] += 1

                    rt = traffic_stats["by_route"].setdefault(route_cat, {"up": 0, "down": 0})
                    rt["up"] += du
                    rt["down"] += dd

                cur_list.append(
                    {
                        "time": time_short,
                        "host": host,
                        "node": node,
                        "rule": rule_label,
                        "route": route_cat,
                        "app": app_name,
                        "up": up,
                        "down": down,
                        "total": up + down,
                    }
                )

            if total_du > 0 or total_dd > 0:
                hb = traffic_stats["hourly"].setdefault(hour_key, {"up": 0, "down": 0})
                hb["up"] += total_du
                hb["down"] += total_dd
                db = traffic_stats["daily"].setdefault(day_key, {"up": 0, "down": 0})
                db["up"] += total_du
                db["down"] += total_dd

            if len(seen_conns) > 2500:
                for k in list(seen_conns.keys()):
                    if k not in active_ids:
                        seen_conns.pop(k, None)

            if len(traffic_stats["by_host"]) > 200:
                items = sorted(
                    traffic_stats["by_host"].items(),
                    key=lambda kv: kv[1]["up"] + kv[1]["down"],
                    reverse=True,
                )[:150]
                traffic_stats["by_host"] = dict(items)

            for bucket_key in ("by_node", "by_app"):
                if len(traffic_stats[bucket_key]) > 100:
                    items = sorted(
                        traffic_stats[bucket_key].items(),
                        key=lambda kv: kv[1]["up"] + kv[1]["down"],
                        reverse=True,
                    )[:80]
                    traffic_stats[bucket_key] = dict(items)

            if len(traffic_stats["hourly"]) > 60:
                cutoff_hour = (datetime.now() - timedelta(hours=48)).strftime("%Y-%m-%d %H")
                traffic_stats["hourly"] = {k: v for k, v in traffic_stats["hourly"].items() if k >= cutoff_hour}

            if len(traffic_stats["daily"]) > 100:
                cutoff_day = (datetime.now() - timedelta(days=90)).strftime("%Y-%m-%d")
                traffic_stats["daily"] = {k: v for k, v in traffic_stats["daily"].items() if k >= cutoff_day}

            cur_list.sort(key=lambda x: x["total"], reverse=True)
            live_state["up"] = round(spd_up)
            live_state["down"] = round(spd_down)
            live_state["peak_up"] = max(live_state["peak_up"], round(spd_up))
            live_state["peak_down"] = max(live_state["peak_down"], round(spd_down))
            live_state["active"] = len(conns)
            live_state["conns"] = cur_list[:40]

        if loop_tick % 5 == 1:
            try:
                pdata = mihomo_request("GET", "/proxies", timeout=1.5)
                pdict = pdata.get("proxies", {})
                for gname, ginfo in pdict.items():
                    if ginfo.get("type") == "Selector" and gname != "GLOBAL":
                        with stats_lock:
                            live_state["current_node"] = str(ginfo.get("now") or "")
                        break
            except Exception:
                pass

        if now - _last_save_ts > 15:
            _last_save_ts = now
            with stats_lock:
                _save_traffic_stats()


# ---------------- 系统与内核 ----------------
def _refresh_wininet():
    if not _is_windows():
        return
    try:
        fn = ctypes.windll.wininet.InternetSetOptionW
        fn(0, 39, 0, 0)
        fn(0, 37, 0, 0)
    except Exception:
        pass


_sysproxy_cache: tuple[dict | None, float] = (None, 0.0)


def get_sysproxy_status(force: bool = False) -> dict:
    global _sysproxy_cache
    if not _is_windows():
        return {"enabled": False, "server": "", "supported": False}
    now = time.time()
    cached, ts = _sysproxy_cache
    if not force and cached is not None and (now - ts) < 2.0:
        return dict(cached)
    import winreg

    key_path = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ) as key:
            enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
            try:
                server, _ = winreg.QueryValueEx(key, "ProxyServer")
            except FileNotFoundError:
                server = ""
            res = {"enabled": bool(enabled), "server": str(server), "supported": True}
            _sysproxy_cache = (res, now)
            return dict(res)
    except Exception as e:
        return {"enabled": False, "server": "", "supported": True, "error": str(e)}


def set_sysproxy(enable: bool, server: str | None = None) -> dict:
    global _sysproxy_cache
    if not _is_windows():
        return {"ok": False, "error": "系统代理开关仅支持 Windows"}
    import winreg

    target_server = server or get_proxy_addr()
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
    with sysproxy_lock:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
                if enable:
                    # Windows 下禁用 PAC 会清掉代理标志，参考 Clash Verge 先清 PAC 再开全局代理
                    try:
                        winreg.DeleteValue(key, "AutoConfigURL")
                    except FileNotFoundError:
                        pass
                winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 1 if enable else 0)
                if enable:
                    winreg.SetValueEx(key, "ProxyServer", 0, winreg.REG_SZ, target_server)
                    winreg.SetValueEx(key, "ProxyOverride", 0, winreg.REG_SZ, PROXY_OVERRIDE)
            _sysproxy_cache = (None, 0.0)
            _refresh_wininet()
            return {"ok": True, **get_sysproxy_status(force=True)}
        except Exception as e:
            return {"ok": False, "error": str(e)}


def mihomo_request(method: str, path: str, data: dict | None = None, timeout: float = 5.0):
    url = f"{MIHOMO_API}{path}"
    headers = {"Content-Type": "application/json"}
    if MIHOMO_SECRET:
        headers["Authorization"] = f"Bearer {MIHOMO_SECRET}"
    body = json.dumps(data).encode("utf-8") if data is not None else None
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    with DIRECT_OPENER.open(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw) if raw else {}


def is_api_online() -> bool:
    try:
        mihomo_request("GET", "/configs", timeout=1.0)
        return True
    except Exception:
        return False


def is_core_running() -> bool:
    with core_lock:
        return core_proc is not None and core_proc.poll() is None


def read_logs(max_lines: int = 120) -> str:
    if not LOG_FILE.exists():
        return "暂无日志。启动连接后会记录运行输出。"
    try:
        with open(LOG_FILE, "r", encoding="utf-8", errors="replace") as f:
            tail = deque(f, maxlen=max_lines)
        text = "".join(tail).rstrip("\r\n")
        return text if text else "暂无日志输出。"
    except Exception as e:
        return f"读取日志失败：{e}"


def _save_core_pid(pid: int):
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        PID_FILE.write_text(str(int(pid)), encoding="utf-8")
    except Exception:
        pass


def _clear_core_pid():
    try:
        if PID_FILE.exists():
            PID_FILE.unlink()
    except Exception:
        pass


def kill_stale_mihomo():
    """仅按记录的 PID 精确清理轻舟自身遗留的 mihomo 进程，避免误杀其他客户端内核。"""
    if not _is_windows() or not PID_FILE.exists():
        return
    try:
        raw = PID_FILE.read_text(encoding="utf-8", errors="ignore").strip()
        pid = int(raw) if raw.isdigit() else 0
        if pid > 0 and pid != os.getpid():
            subprocess.run(
                ["taskkill", "/F", "/PID", str(pid), "/FI", "IMAGENAME eq mihomo.exe"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
    except Exception:
        pass
    finally:
        _clear_core_pid()


def cleanup_bad_geoip():
    geoip_path = CONFIG_DIR / "geoip.metadb"
    if not geoip_path.exists():
        return
    need_remove = False
    try:
        if geoip_path.stat().st_size < 1024 * 100:
            need_remove = True
        elif LOG_FILE.exists():
            txt = LOG_FILE.read_text(encoding="utf-8", errors="replace")
            if "MMDB invalid" in txt or "can't initial GeoIP" in txt:
                need_remove = True
    except Exception:
        pass
    if need_remove:
        try:
            geoip_path.unlink()
        except Exception:
            pass


def _sanitize_non_admin_tun_config() -> None:
    """非管理员状态下，若订阅自带 tun.enable: true，启动前自动关闭以避免无权限报错。"""
    if is_admin() or not CONFIG_FILE.exists():
        return
    try:
        text = CONFIG_FILE.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines(keepends=True)
        in_tun = False
        changed = False
        for i, line in enumerate(lines):
            stripped = line.strip()
            if not line.startswith((" ", "\t")) and stripped and not stripped.startswith("#"):
                in_tun = stripped.startswith("tun:")
                continue
            if in_tun and re.match(r"^\s+enable\s*:\s*true\b", line, re.IGNORECASE):
                lines[i] = re.sub(r"(enable\s*:\s*)true\b", r"\1false", line, count=1, flags=re.IGNORECASE)
                changed = True
        if changed:
            CONFIG_FILE.write_text("".join(lines), encoding="utf-8")
    except Exception:
        pass


def start_core() -> dict:
    global core_proc, core_log_handle, core_start_ts, MIHOMO_PORT, MIHOMO_API
    with core_lock:
        if core_proc is not None and core_proc.poll() is None and is_api_online():
            return {"ok": True, "message": "内核已在运行"}
        if not CORE_EXE.exists():
            return {"ok": False, "error": f"未找到内核文件：{CORE_EXE}"}
        if not CONFIG_FILE.exists():
            return {"ok": False, "need_subscription": True, "error": "尚未导入订阅，请先前往「订阅与规则」粘贴订阅链接"}
        _sanitize_non_admin_tun_config()
        kill_stale_mihomo()
        cleanup_bad_geoip()
        if not _is_port_free(MIHOMO_HOST, MIHOMO_PORT):
            MIHOMO_PORT = _find_free_port(MIHOMO_HOST, MIHOMO_PORT + 1)
            MIHOMO_API = "http://" + f"{MIHOMO_HOST}:{MIHOMO_PORT}"
        try:
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            if core_log_handle:
                try:
                    core_log_handle.close()
                except Exception:
                    pass
            core_log_handle = open(LOG_FILE, "w", encoding="utf-8", errors="replace")
            creationflags = subprocess.CREATE_NO_WINDOW if _is_windows() else 0
            cmd = [
                str(CORE_EXE),
                "-d",
                str(CONFIG_DIR),
                "-f",
                str(CONFIG_FILE),
                "-ext-ctl",
                f"{MIHOMO_HOST}:{MIHOMO_PORT}",
            ]
            if MIHOMO_SECRET:
                cmd.extend(["-secret", MIHOMO_SECRET])
            core_proc = subprocess.Popen(
                cmd,
                stdout=core_log_handle,
                stderr=subprocess.STDOUT,
                creationflags=creationflags,
            )
            _save_core_pid(core_proc.pid)
            for _ in range(40):
                if core_proc.poll() is not None:
                    _clear_core_pid()
                    return {"ok": False, "error": "内核启动失败，请点击「工具 → 运行日志」查看原因"}
                try:
                    cfg = mihomo_request("GET", "/configs", timeout=1.0)
                    _update_proxy_port_from_cfg(cfg)
                    core_start_ts = time.time()
                    return {"ok": True, "pid": core_proc.pid, "ctl_port": MIHOMO_PORT, "proxy_addr": get_proxy_addr()}
                except Exception:
                    pass
                time.sleep(0.25)
            return {"ok": True, "pid": core_proc.pid, "warning": "内核仍在初始化，请稍候刷新。"}
        except Exception as e:
            _clear_core_pid()
            return {"ok": False, "error": f"启动内核异常：{e}"}


def stop_core() -> dict:
    global core_proc, core_log_handle, core_start_ts
    try:
        if is_api_online():
            mihomo_request("PATCH", "/configs", {"tun": {"enable": False}}, timeout=1.5)
            time.sleep(0.25)
    except Exception:
        pass
    with core_lock:
        if core_proc is not None and core_proc.poll() is None:
            try:
                core_proc.terminate()
                core_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                core_proc.kill()
        core_proc = None
        core_start_ts = None
        with stats_lock:
            live_state["current_node"] = ""
        if core_log_handle:
            try:
                core_log_handle.close()
            except Exception:
                pass
            core_log_handle = None
        _clear_core_pid()
    try:
        kill_stale_mihomo()
    except Exception:
        pass
    try:
        prefs = load_prefs()
        if prefs.get("tun_enabled") or prefs.get("pending_tun_on"):
            prefs["tun_enabled"] = False
            prefs["pending_tun_on"] = False
            save_prefs(prefs)
    except Exception:
        pass
    return {"ok": True}


# ---------------- 招牌功能：场景模式 ----------------
def apply_scene(scene: str) -> dict:
    if not is_api_online():
        return {"ok": False, "error": "请先点击电源按钮启动内核"}
    try:
        data = mihomo_request("GET", "/proxies", timeout=3)
        proxies = data.get("proxies", {})
        groups = [
            (n, info)
            for n, info in proxies.items()
            if info.get("type") == "Selector" and n != "GLOBAL"
        ]
        if not groups:
            return {"ok": False, "error": "当前配置没有可切换的策略组"}
        gname, ginfo = groups[0]
        candidates = ginfo.get("all") or []
        chosen = None
        desc = ""

        if scene == "daily":
            mihomo_request("PATCH", "/configs", {"mode": "rule"}, timeout=3)
            lk = enforce_pinned_hk_node(force_hk=False)
            chosen = lk.get("node")
            if lk.get("skipped"):
                desc = "已切至「日常冲浪」：规则分流（当前未开启固定节点锁定）"
            else:
                desc = f"已切至「日常冲浪」：规则分流 + 锁定稳定节点 {chosen or ''}"
        elif scene == "work":
            mihomo_request("PATCH", "/configs", {"mode": "rule"}, timeout=3)
            preferred = [c for c in candidates if any(k in c for k in ("新加坡", "SG", "日本", "JP"))]
            if preferred:
                best_d = 99999
                for n in preferred[:6]:
                    try:
                        r = mihomo_request(
                            "GET",
                            f"/proxies/{urllib.parse.quote(n, safe='')}/delay?timeout=2500&url={urllib.parse.quote(DELAY_TEST_URL, safe='')}",
                            timeout=3,
                        )
                        d = int(r.get("delay") or 0)
                        if 0 < d < best_d:
                            best_d = d
                            chosen = n
                    except Exception:
                        pass
                if not chosen:
                    chosen = preferred[0]
            else:
                chosen = candidates[0] if candidates else None
            desc = f"已切至「AI / 办公专线」：已锁定低波动节点 {chosen or ''}"
        elif scene == "saver":
            mihomo_request("PATCH", "/configs", {"mode": "direct"}, timeout=3)
            desc = "已切至「极简省流」：全部直连不消耗代理流量"
        else:
            return {"ok": False, "error": "未知场景"}

        if chosen and scene != "saver":
            mihomo_request("PUT", f"/proxies/{urllib.parse.quote(gname, safe='')}", {"name": chosen}, timeout=3)
        with stats_lock:
            live_state["scene"] = scene
            if scene == "saver":
                live_state["current_node"] = "DIRECT"
            elif chosen:
                live_state["current_node"] = chosen
        return {"ok": True, "scene": scene, "node": chosen, "message": desc}
    except Exception as e:
        return {"ok": False, "error": f"切换场景失败：{e}"}


# ---------------- 招牌功能：一键体检与自愈 ----------------
def run_doctor(auto_fix: bool = True) -> dict:
    items = []
    if CORE_EXE.exists():
        items.append({"name": "内核文件", "status": "ok", "detail": "core/mihomo.exe 就绪"})
    else:
        items.append({"name": "内核文件", "status": "err", "detail": "缺少 core/mihomo.exe"})

    if CONFIG_FILE.exists():
        txt = CONFIG_FILE.read_text(encoding="utf-8", errors="replace")
        has_active_geoip = bool(re.search(r"^\s*-\s*['\"]?GEOIP,", txt, flags=re.M))
        geoip_exists = (CONFIG_DIR / "geoip.metadb").exists()
        if has_active_geoip and not geoip_exists:
            if auto_fix:
                txt = re.sub(r"^(\s*-\s*['\"]?GEOIP,)", r"# \1", txt, flags=re.M)
                txt = txt.replace("geoip: true", "geoip: false")
                CONFIG_FILE.write_text(txt, encoding="utf-8")
                items.append({"name": "GeoIP 规则兼容", "status": "fixed", "detail": "检测到缺失 geoip.metadb，已自动注释 GEOIP 规则避免闪退"})
            else:
                items.append({"name": "GeoIP 规则兼容", "status": "warn", "detail": "存在 GEOIP 规则但本地无 geoip.metadb"})
        else:
            items.append({"name": "配置文件", "status": "ok", "detail": "config.yaml 结构正常"})
    else:
        items.append({"name": "订阅配置", "status": "warn", "detail": "尚未导入订阅，请前往「订阅与规则」粘贴订阅链接"})

    api_ok = is_api_online()
    if api_ok:
        items.append({"name": "控制接口 (9090)", "status": "ok", "detail": "API 响应正常"})
    elif auto_fix and CORE_EXE.exists() and CONFIG_FILE.exists():
        r = start_core()
        if r.get("ok") and is_api_online():
            api_ok = True
            items.append({"name": "控制接口 (9090)", "status": "fixed", "detail": "已自动清理残留进程并重启内核"})
        else:
            items.append({"name": "控制接口 (9090)", "status": "err", "detail": r.get("error", "无法连接控制端口")})
    else:
        items.append({"name": "控制接口 (9090)", "status": "warn", "detail": "内核未运行"})

    sp = get_sysproxy_status()
    if sp.get("enabled") and not api_ok:
        if auto_fix:
            set_sysproxy(False)
            items.append({"name": "系统代理安全", "status": "fixed", "detail": "内核离线但系统代理残留，已自动关闭防止断网"})
        else:
            items.append({"name": "系统代理安全", "status": "warn", "detail": "内核离线但系统代理仍开启"})
    elif sp.get("enabled") and api_ok:
        items.append({"name": "系统代理", "status": "ok", "detail": f"已指向 {sp.get('server') or PROXY_ADDR}"})
    else:
        items.append({"name": "系统代理", "status": "warn", "detail": "当前未开启系统代理"})

    best_node = None
    best_ms = 99999
    if api_ok:
        try:
            data = mihomo_request("GET", "/proxies", timeout=3)
            proxies = data.get("proxies", {})
            groups = [(n, info) for n, info in proxies.items() if info.get("type") == "Selector" and n != "GLOBAL"]
            if groups:
                gname, ginfo = groups[0]
                cur_node = ginfo.get("now", "")
                check_list = [c for c in (ginfo.get("all") or []) if proxies.get(c, {}).get("type") not in ("Selector", "URLTest", "Fallback", "LoadBalance")][:8]
                from concurrent.futures import ThreadPoolExecutor
                def _probe(n):
                    try:
                        r = mihomo_request(
                            "GET",
                            f"/proxies/{urllib.parse.quote(n, safe='')}/delay?timeout=2500&url={urllib.parse.quote(DELAY_TEST_URL, safe='')}",
                            timeout=3,
                        )
                        return n, int(r.get("delay") or 0)
                    except Exception:
                        return n, 0
                with ThreadPoolExecutor(max_workers=min(8, max(1, len(check_list)))) as ex:
                    for n, d in ex.map(_probe, check_list):
                        if 0 < d < best_ms:
                            best_ms = d
                            best_node = n
                pinned = load_prefs().get("pinned_node", "")
                if best_node:
                    if pinned and cur_node == pinned:
                        items.append({"name": "节点连通性（IP保护）", "status": "ok", "detail": f"已锁定 {cur_node}，未自动切换以防 IP 变动（参考最快：{best_node} {best_ms} ms）"})
                    else:
                        items.append({"name": "节点连通性（IP保护）", "status": "ok", "detail": f"当前使用 {cur_node}，未自动切换以防 IP 变动（参考最快：{best_node} {best_ms} ms）"})
                else:
                    items.append({"name": "节点连通性", "status": "warn", "detail": "抽检节点均超时，请检查订阅或本地网络"})
        except Exception as e:
            items.append({"name": "节点连通性", "status": "warn", "detail": f"测速跳过：{e}"})

    score = 100
    for it in items:
        if it["status"] == "err":
            score -= 30
        elif it["status"] == "warn":
            score -= 10
    return {"ok": True, "score": max(0, score), "items": items, "best_node": best_node}


# ---------------- 订阅解析 ----------------
def _mask_url(url: str) -> str:
    if not url:
        return ""
    return re.sub(r"(token|key|pass|auth|uuid)=[^&]+", r"\1=***", url, flags=re.I)


def _parse_userinfo(header_val: str) -> dict:
    info = {}
    if not header_val:
        return info
    for part in header_val.split(";"):
        part = part.strip()
        if "=" in part:
            k, v = part.split("=", 1)
            try:
                info[k.strip().lower()] = int(v.strip())
            except ValueError:
                pass
    return info


def get_profile_info() -> dict:
    meta = _load_json(META_FILE, {})
    if not CONFIG_FILE.exists():
        return {"ok": True, "exists": False, "meta": meta}

    text = CONFIG_FILE.read_text(encoding="utf-8", errors="replace")
    stat = CONFIG_FILE.stat()
    proxy_count = group_count = rule_count = 0
    group_names = []
    section = ""
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if not line.startswith((" ", "\t")):
            if s.startswith("proxies:"):
                section = "proxies"
            elif s.startswith("proxy-groups:"):
                section = "groups"
            elif s.startswith("rules:"):
                section = "rules"
            else:
                section = ""
            continue
        if s.startswith("- "):
            if section == "proxies":
                proxy_count += 1
            elif section == "groups":
                group_count += 1
                m = re.search(r"name:\s*['\"]?([^,'\"\n]+)", s)
                if m:
                    group_names.append(m.group(1).strip())
            elif section == "rules":
                rule_count += 1

    return {
        "ok": True,
        "exists": True,
        "file_size": stat.st_size,
        "updated_at": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
        "proxy_count": proxy_count,
        "group_count": group_count,
        "group_names": group_names,
        "rule_count": rule_count,
        "name": meta.get("name") or (group_names[0] if group_names else "本地配置"),
        "source_url_masked": meta.get("source_url_masked", ""),
        "has_source_url": bool(meta.get("source_url")),
        "userinfo": meta.get("userinfo", {}),
    }


def _read_resp_bounded(resp, max_bytes: int) -> str:
    raw = resp.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError(f"远程响应体积超过安全上限（{max_bytes // (1024 * 1024)} MB）")
    return raw.decode("utf-8", errors="replace")


def _fetch_url_with_fallback(
    url: str, headers: dict, timeout: float = 15.0, max_bytes: int = 15 * 1024 * 1024
) -> tuple[str, dict, bool]:
    req = urllib.request.Request(url, headers=headers)
    try:
        with DIRECT_OPENER.open(req, timeout=timeout) as resp:
            return _read_resp_bounded(resp, max_bytes), dict(resp.headers.items()), False
    except Exception as direct_err:
        if not is_api_online():
            raise direct_err
        proxy_url = "http://" + get_proxy_addr()
        proxy_opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url}))
        req_retry = urllib.request.Request(url, headers=headers)
        with proxy_opener.open(req_retry, timeout=timeout) as resp:
            return _read_resp_bounded(resp, max_bytes), dict(resp.headers.items()), True


def download_subscription(sub_url: str) -> dict:
    sub_url = sub_url.strip()
    parsed_sub = urllib.parse.urlparse(sub_url)
    if parsed_sub.scheme not in ("http", "https") or not parsed_sub.netloc:
        return {"ok": False, "error": "请输入有效的 http/https 订阅链接"}
    try:
        content, resp_headers, via_proxy = _fetch_url_with_fallback(
            sub_url, {"User-Agent": "clash.meta/mihomo"}, timeout=20
        )
        hdrs_lower = {k.lower(): v for k, v in resp_headers.items()}
        userinfo_raw = hdrs_lower.get("subscription-userinfo", "")
        disp = hdrs_lower.get("content-disposition", "")
        if "proxies:" not in content and "proxy-groups:" not in content:
            return {"ok": False, "error": "下载内容不像有效的 Clash/Mihomo YAML 配置"}

        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        has_geoip = any(
            (CONFIG_DIR / fn).exists()
            for fn in ("geoip.metadb", "geoip.dat", "GeoIP.dat", "Country.mmdb")
        )
        if not has_geoip:
            content = re.sub(r"^(\s*-\s*['\"]?GEOIP,)", r"# \1", content, flags=re.M)
            content = content.replace("geoip: true", "geoip: false")
        # 移除订阅自带的顶层 secret / external-controller，防止热重载覆盖本地安全控制口或导致 401 鉴权失联
        content = re.sub(r"^(?:secret|external-controller)\s*:[^\n]*\n?", "", content, flags=re.M)
        content = f"external-controller: '{MIHOMO_HOST}:{MIHOMO_PORT}'\n{content}"
        if "mixed-port:" not in content:
            content = f"mixed-port: 7890\n{content}"

        tmp_cfg = CONFIG_DIR / "config.yaml.tmp"
        tmp_cfg.write_text(content, encoding="utf-8")
        ok, err_msg = validate_config_file(tmp_cfg)
        if not ok:
            try:
                tmp_cfg.unlink()
            except Exception:
                pass
            return {"ok": False, "error": f"订阅配置校验未通过，已保留原配置：{err_msg}"}
        os.replace(tmp_cfg, CONFIG_FILE)

        rule_res = apply_custom_rules_to_yaml()
        if not rule_res.get("ok"):
            return {"ok": False, "error": rule_res.get("error", "合并自定义规则失败")}

        sub_name = ""
        m = re.search(r"filename\*?=([^;]+)", disp, flags=re.I)
        if m:
            sub_name = urllib.parse.unquote(m.group(1).strip().strip('"').replace("UTF-8''", ""))
            sub_name = sub_name.replace(".yaml", "").replace(".yml", "")

        _save_json(
            META_FILE,
            {
                "name": sub_name,
                "source_url": sub_url,
                "source_url_masked": _mask_url(sub_url),
                "userinfo": _parse_userinfo(userinfo_raw),
                "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            },
        )
        return {"ok": True, "reloaded": bool(rule_res.get("reloaded")), "via_proxy": via_proxy, "size": len(content), "profile": get_profile_info()}
    except Exception as e:
        return {"ok": False, "error": f"订阅下载失败：{e}"}


def delete_subscription() -> dict:
    """删除当前导入的订阅配置与元数据，并安全断开代理与内核。"""
    try:
        set_sysproxy(False)
    except Exception:
        pass
    try:
        stop_core()
    except Exception:
        pass
    removed = []
    for path, label in ((CONFIG_FILE, "config.yaml"), (META_FILE, "profile_meta.json")):
        try:
            if path.exists():
                path.unlink()
                removed.append(label)
        except Exception as e:
            return {"ok": False, "error": f"删除 {label} 失败：{e}"}
    try:
        prefs = load_prefs()
        if "pinned_node" in prefs:
            prefs["pinned_node"] = ""
            save_prefs(prefs)
    except Exception:
        pass
    return {"ok": True, "removed": removed, "profile": get_profile_info()}


_open_window_lock = threading.Lock()
_last_window_launch_ts = 0.0
_WINDOW_LAUNCH_FILE = CONFIG_DIR / "window_launch.ts"


def _mark_window_launch() -> None:
    global _last_window_launch_ts
    now = time.time()
    _last_window_launch_ts = now
    try:
        _WINDOW_LAUNCH_FILE.parent.mkdir(parents=True, exist_ok=True)
        _WINDOW_LAUNCH_FILE.write_text(f"{now:.3f}", encoding="utf-8")
    except Exception:
        pass


def _is_recent_window_launch(cooldown_sec: float = 4.0) -> bool:
    now = time.time()
    if now - _last_window_launch_ts < cooldown_sec:
        return True
    try:
        if _WINDOW_LAUNCH_FILE.exists():
            ts = float(_WINDOW_LAUNCH_FILE.read_text(encoding="utf-8").strip())
            if 0 <= now - ts < cooldown_sec:
                return True
    except Exception:
        pass
    return False


def _focus_existing_window() -> bool:
    if not _is_windows():
        return False
    try:
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        # 显式声明 64 位句柄签名，避免 HWND 被截断为 32 位导致查找失败
        user32.EnumWindows.argtypes = [EnumWindowsProc, wintypes.LPARAM]
        user32.EnumWindows.restype = wintypes.BOOL
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetClassNameW.restype = ctypes.c_int
        user32.IsIconic.argtypes = [wintypes.HWND]
        user32.IsIconic.restype = wintypes.BOOL
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.ShowWindow.restype = wintypes.BOOL
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL

        preferred = []
        fallback = []

        def _enum(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.replace("\u200b", "").strip()
            if (
                title == APP_NAME
                or title == "轻舟"
                or title == "轻舟 QingZhou"
                or title.startswith("轻舟 - ")
                or title.startswith("轻舟 — ")
                or title.startswith("轻舟 QingZhou")
            ):
                cls_buf = ctypes.create_unicode_buffer(64)
                user32.GetClassNameW(hwnd, cls_buf, 64)
                if cls_buf.value == "Chrome_WidgetWin_1":
                    preferred.append(hwnd)
                    return False
                fallback.append(hwnd)
            return True

        user32.EnumWindows(EnumWindowsProc(_enum), 0)
        matched = preferred or fallback
        if not matched:
            return False
        hwnd = matched[0]
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        else:
            user32.ShowWindow(hwnd, 5)  # SW_SHOW
        # 使用线程输入附加机制安全置顶，避免模拟全局 Alt 键导致桌面/菜单栏闪烁
        try:
            user32.GetForegroundWindow.restype = wintypes.HWND
            user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
            user32.GetWindowThreadProcessId.restype = wintypes.DWORD
            user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
            user32.AttachThreadInput.restype = wintypes.BOOL
            user32.BringWindowToTop.argtypes = [wintypes.HWND]
            user32.BringWindowToTop.restype = wintypes.BOOL
            fg = user32.GetForegroundWindow()
            cur_tid = ctypes.windll.kernel32.GetCurrentThreadId()
            fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
            attached = False
            if fg_tid and fg_tid != cur_tid:
                attached = bool(user32.AttachThreadInput(fg_tid, cur_tid, True))
            try:
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
            finally:
                if attached:
                    user32.AttachThreadInput(fg_tid, cur_tid, False)
        except Exception:
            try:
                user32.SetForegroundWindow(hwnd)
            except Exception:
                pass
        return True
    except Exception:
        return False


_webview_window = None
_webview_maximized = False
_allow_window_close = False


def _find_webview_hwnd() -> int:
    if not _is_windows():
        return 0
    try:
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        user32.EnumWindows.argtypes = [EnumWindowsProc, wintypes.LPARAM]
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        cur_pid = os.getpid()
        found = []

        def _cb(hwnd, _lp):
            if not user32.IsWindowVisible(hwnd):
                return True
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value != cur_pid:
                return True
            cbuf = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(hwnd, cbuf, 64)
            cname = cbuf.value
            if cname.startswith("QingzhouPet_") or cname.startswith("QingzhouTray_"):
                return True
            found.append(int(hwnd))
            return False

        user32.EnumWindows(EnumWindowsProc(_cb), 0)
        return found[0] if found else 0
    except Exception:
        return 0


def _apply_win11_rounded_corners() -> None:
    if not _is_windows():
        return
    try:
        hwnd = _find_webview_hwnd()
        if not hwnd:
            return
        pref = ctypes.c_int(2)  # DWMWCP_ROUND = 2, DWMWA_WINDOW_CORNER_PREFERENCE = 33
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd), 33, ctypes.byref(pref), ctypes.sizeof(pref)
        )
    except Exception:
        pass


def _control_webview_window(action: str) -> dict:
    global _webview_maximized
    win = _webview_window
    if win is None:
        return {"ok": False, "error": "当前非原生窗口模式"}
    act = (action or "").strip().lower()
    if act == "minimize":
        try:
            win.minimize()
        except Exception:
            hwnd = _find_webview_hwnd()
            if hwnd:
                ctypes.windll.user32.ShowWindow(ctypes.c_void_p(hwnd), 6)
        return {"ok": True, "maximized": _webview_maximized}
    if act == "toggle_max":
        hwnd = _find_webview_hwnd()
        is_max = _webview_maximized
        if hwnd:
            try:
                ctypes.windll.user32.IsZoomed.argtypes = [ctypes.c_void_p]
                is_max = bool(ctypes.windll.user32.IsZoomed(ctypes.c_void_p(hwnd)))
            except Exception:
                pass
        if is_max:
            try:
                win.restore()
            except Exception:
                if hwnd:
                    ctypes.windll.user32.ShowWindow(ctypes.c_void_p(hwnd), 9)
            _webview_maximized = False
        else:
            try:
                win.maximize()
            except Exception:
                if hwnd:
                    ctypes.windll.user32.ShowWindow(ctypes.c_void_p(hwnd), 3)
            _webview_maximized = True
        return {"ok": True, "maximized": _webview_maximized}
    if act == "close":
        try:
            win.hide()
        except Exception:
            pass
        return {"ok": True, "hidden": True}
    return {"ok": False, "error": "不支持的窗口动作"}


def _show_webview_window() -> bool:
    win = _webview_window
    if win is None:
        return False
    try:
        win.show()
    except Exception:
        pass
    if not _webview_maximized:
        try:
            win.restore()
        except Exception:
            pass
    _focus_existing_window()
    return True


def _request_existing_focus(port: int) -> bool:
    try:
        req = urllib.request.Request(f"http://{WEB_HOST}:{port}/api/focus", method="GET")
        with DIRECT_OPENER.open(req, timeout=0.8) as resp:
            return resp.status == 200
    except Exception:
        return False


def open_desktop_window(url: str):
    if _webview_window is not None:
        _show_webview_window()
        return
    with _open_window_lock:
        if _focus_existing_window():
            return
        # 防止快速连点或在浏览器启动窗口期间重复拉起第二个轻舟窗口
        if _is_recent_window_launch(4.5):
            for _ in range(8):
                time.sleep(0.25)
                if _focus_existing_window():
                    return
            return
        _open_desktop_window_unlocked(url)


def _open_desktop_window_unlocked(url: str):
    if _is_windows():
        candidates = [
            shutil.which("msedge"),
            shutil.which("chrome"),
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        ]
        for exe in candidates:
            if exe and os.path.exists(exe):
                try:
                    _mark_window_launch()
                    subprocess.Popen(
                        [exe, f"--app={url}", "--window-size=1120,750"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                    )
                    return
                except Exception:
                    continue
    _mark_window_launch()
    webbrowser.open(url)


_tray_hwnd = None


def _stop_tray_icon():
    global _tray_hwnd
    if not _is_windows() or not _tray_hwnd:
        return
    try:
        hwnd = _tray_hwnd
        _tray_hwnd = None
        ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
    except Exception:
        pass


def _start_tray_icon(url: str):
    """纯标准库 Win32 系统托盘图标，支持双击打开界面、快捷开关连接/系统代理与安全退出。"""
    if not _is_windows():
        return

    def _run():
        global _tray_hwnd
        try:
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            shell32 = ctypes.windll.shell32

            LRESULT = ctypes.c_ssize_t
            WNDPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t)

            class WNDCLASSEXW(ctypes.Structure):
                _fields_ = [
                    ("cbSize", ctypes.c_uint),
                    ("style", ctypes.c_uint),
                    ("lpfnWndProc", WNDPROC),
                    ("cbClsExtra", ctypes.c_int),
                    ("cbWndExtra", ctypes.c_int),
                    ("hInstance", ctypes.c_void_p),
                    ("hIcon", ctypes.c_void_p),
                    ("hCursor", ctypes.c_void_p),
                    ("hbrBackground", ctypes.c_void_p),
                    ("lpszMenuName", ctypes.c_wchar_p),
                    ("lpszClassName", ctypes.c_wchar_p),
                    ("hIconSm", ctypes.c_void_p),
                ]

            class NOTIFYICONDATAW(ctypes.Structure):
                _fields_ = [
                    ("cbSize", ctypes.c_uint),
                    ("hWnd", ctypes.c_void_p),
                    ("uID", ctypes.c_uint),
                    ("uFlags", ctypes.c_uint),
                    ("uCallbackMessage", ctypes.c_uint),
                    ("hIcon", ctypes.c_void_p),
                    ("szTip", ctypes.c_wchar * 128),
                    ("dwState", ctypes.c_uint),
                    ("dwStateMask", ctypes.c_uint),
                    ("szInfo", ctypes.c_wchar * 256),
                    ("uVersion", ctypes.c_uint),
                    ("szInfoTitle", ctypes.c_wchar * 64),
                    ("dwInfoFlags", ctypes.c_uint),
                ]

            WM_DESTROY = 0x0002
            WM_CLOSE = 0x0010
            WM_QUERYENDSESSION = 0x0011
            WM_ENDSESSION = 0x0016
            WM_TIMER = 0x0113
            WM_TRAY = 0x0400 + 20
            WM_LBUTTONDBLCLK = 0x0203
            WM_RBUTTONUP = 0x0205
            NIM_ADD = 0x00000000
            NIM_MODIFY = 0x00000001
            NIM_DELETE = 0x00000002
            NIF_MESSAGE = 0x00000001
            NIF_ICON = 0x00000002
            NIF_TIP = 0x00000004
            MF_STRING = 0x0000
            MF_GRAYED = 0x0001
            MF_CHECKED = 0x0008
            MF_POPUP = 0x0010
            MF_SEPARATOR = 0x0800
            TPM_RETURNCMD = 0x0100
            TPM_RIGHTBUTTON = 0x0002

            ID_OPEN = 1001
            ID_TOGGLE_CONN = 1002
            ID_TOGGLE_SYSPROXY = 1003
            ID_QUIT = 1004
            ID_TOGGLE_PET = 1005
            ID_COPY_PS_PROXY = 1006
            ID_MODE_RULE = 1011
            ID_MODE_GLOBAL = 1012
            ID_MODE_DIRECT = 1013
            ID_SCENE_DAILY = 1021
            ID_SCENE_WORK = 1022
            ID_SCENE_SAVER = 1023
            ID_NODE_BASE = 1100

            user32.DefWindowProcW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
            user32.DefWindowProcW.restype = LRESULT
            user32.CreateWindowExW.argtypes = [
                ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint,
                ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
            ]
            user32.CreateWindowExW.restype = ctypes.c_void_p
            user32.LoadImageW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
            user32.LoadImageW.restype = ctypes.c_void_p
            user32.LoadIconW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            user32.LoadIconW.restype = ctypes.c_void_p
            user32.CreatePopupMenu.restype = ctypes.c_void_p
            user32.AppendMenuW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_wchar_p]
            user32.TrackPopupMenu.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p]
            user32.DestroyMenu.argtypes = [ctypes.c_void_p]
            user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
            user32.DestroyWindow.argtypes = [ctypes.c_void_p]
            user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
            user32.SetTimer.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint, ctypes.c_void_p]
            user32.KillTimer.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
            kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
            kernel32.GetModuleHandleW.restype = ctypes.c_void_p
            shell32.Shell_NotifyIconW.argtypes = [ctypes.c_uint, ctypes.POINTER(NOTIFYICONDATAW)]

            nid_holder = [None]
            tray_icons = {}
            last_tray_state = ["", ""]

            def _fmt_spd_short(b: float) -> str:
                v = float(b or 0)
                if v < 1024:
                    return f"{int(v)} B/s"
                if v < 1024 * 1024:
                    return f"{v / 1024:.1f} KB/s"
                return f"{v / (1024 * 1024):.1f} MB/s"

            def _clean_label(s: str) -> str:
                out = [ch for ch in str(s or "") if not (0x1F1E6 <= ord(ch) <= 0x1F1FF or ord(ch) >= 0x1F000)]
                return re.sub(r"\s+", " ", "".join(out)).strip()

            def _copy_clipboard_text(text: str) -> bool:
                try:
                    user32.OpenClipboard.argtypes = [ctypes.c_void_p]
                    user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
                    kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
                    kernel32.GlobalAlloc.restype = ctypes.c_void_p
                    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
                    kernel32.GlobalLock.restype = ctypes.c_void_p
                    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
                    if not user32.OpenClipboard(None):
                        return False
                    try:
                        user32.EmptyClipboard()
                        raw_bytes = (text + "\0").encode("utf-16-le")
                        hmem = kernel32.GlobalAlloc(0x0042, len(raw_bytes))
                        if not hmem:
                            return False
                        ptr = kernel32.GlobalLock(hmem)
                        if not ptr:
                            return False
                        ctypes.memmove(ptr, raw_bytes, len(raw_bytes))
                        kernel32.GlobalUnlock(hmem)
                        user32.SetClipboardData(13, hmem)  # CF_UNICODETEXT = 13
                        return True
                    finally:
                        user32.CloseClipboard()
                except Exception:
                    return False

            def _refresh_tray_visual():
                nid = nid_holder[0]
                if nid is None:
                    return
                sp_on = bool(get_sysproxy_status().get("enabled"))
                core_on = is_core_running()
                with stats_lock:
                    down = live_state.get("down", 0)
                    up = live_state.get("up", 0)
                    cur_node = _clean_label(live_state.get("current_node", ""))
                    tun_on = bool(live_state.get("tun_enabled", False))
                if core_on and tun_on:
                    ikey = "tun"
                    node_part = f"\n节点：{cur_node[:22]}" if cur_node else ""
                    tip = f"{APP_NAME} · TUN全局网卡已连接{node_part}\n↓ {_fmt_spd_short(down)}  ↑ {_fmt_spd_short(up)}"
                elif core_on and sp_on:
                    ikey = "proxy"
                    node_part = f"\n节点：{cur_node[:22]}" if cur_node else ""
                    tip = f"{APP_NAME} · 系统代理已连接{node_part}\n↓ {_fmt_spd_short(down)}  ↑ {_fmt_spd_short(up)}"
                elif core_on:
                    ikey = "off"
                    tip = f"{APP_NAME} · 内核运行中（系统代理未开）\n双击打开控制台"
                else:
                    ikey = "off"
                    tip = f"{APP_NAME} v{APP_VERSION} · 未连接\n双击打开主界面，右键快捷菜单"
                tip = tip[:124]
                if last_tray_state[0] == ikey and last_tray_state[1] == tip:
                    return
                last_tray_state[0] = ikey
                last_tray_state[1] = tip
                if tray_icons.get(ikey):
                    nid.hIcon = tray_icons[ikey]
                nid.szTip = tip
                shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

            def _handle_menu(hwnd):
                hmenu = user32.CreatePopupMenu()
                if not hmenu:
                    return
                sub_menus = []
                node_candidates = []
                primary_group = ""
                try:
                    sp_on = bool(get_sysproxy_status().get("enabled"))
                    api_ok = is_api_online()
                    running = is_core_running() or api_ok
                    has_cfg = CONFIG_FILE.exists()
                    pet_on = bool(desktop_pet and desktop_pet.is_pet_running())
                    prefs = load_prefs()
                    fav_set = set(prefs.get("fav_nodes") or [])
                    with stats_lock:
                        down = live_state.get("down", 0)
                        cur_node = _clean_label(live_state.get("current_node", ""))
                        cur_mode = live_state.get("mode", "rule")
                        cur_scene = live_state.get("scene", "daily")
                        tun_on = bool(live_state.get("tun_enabled", False))

                    connected = running and (sp_on or tun_on)
                    if connected:
                        hdr = f"● 已连接{(' · ' + cur_node[:16]) if cur_node else ''} · ↓ {_fmt_spd_short(down)}"
                    elif running:
                        hdr = "◐ 内核就绪 · 未开系统代理"
                    else:
                        hdr = f"○ 未连接 · {APP_NAME} v{APP_VERSION}"
                    user32.AppendMenuW(hmenu, MF_STRING | MF_GRAYED, 0, hdr)
                    user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
                    user32.AppendMenuW(hmenu, MF_STRING, ID_OPEN, "打开轻舟主界面")
                    user32.AppendMenuW(hmenu, MF_STRING, ID_TOGGLE_CONN, "断开连接" if connected else ("一键连接" if has_cfg else "去导入订阅"))

                    # 二级菜单：代理模式
                    m_mode = user32.CreatePopupMenu()
                    if m_mode:
                        sub_menus.append(m_mode)
                        user32.AppendMenuW(m_mode, MF_STRING | (MF_CHECKED if cur_mode == "rule" else 0), ID_MODE_RULE, "规则分流 (Rule)")
                        user32.AppendMenuW(m_mode, MF_STRING | (MF_CHECKED if cur_mode == "global" else 0), ID_MODE_GLOBAL, "全局代理 (Global)")
                        user32.AppendMenuW(m_mode, MF_STRING | (MF_CHECKED if cur_mode == "direct" else 0), ID_MODE_DIRECT, "全部直连 (Direct)")
                        mode_lbl = {"rule": "规则", "global": "全局", "direct": "直连"}.get(cur_mode, "规则")
                        user32.AppendMenuW(hmenu, MF_POPUP, m_mode, f"代理模式（{mode_lbl}）")

                    # 二级菜单：快捷场景
                    m_scene = user32.CreatePopupMenu()
                    if m_scene:
                        sub_menus.append(m_scene)
                        user32.AppendMenuW(m_scene, MF_STRING | (MF_CHECKED if cur_scene == "daily" else 0), ID_SCENE_DAILY, "日常冲浪（锁定首选地区）")
                        user32.AppendMenuW(m_scene, MF_STRING | (MF_CHECKED if cur_scene == "work" else 0), ID_SCENE_WORK, "AI / 办公专线（SG / JP）")
                        user32.AppendMenuW(m_scene, MF_STRING | (MF_CHECKED if cur_scene == "saver" else 0), ID_SCENE_SAVER, "极简省流（全部直连）")
                        user32.AppendMenuW(hmenu, MF_POPUP, m_scene, "一键场景模式")

                    # 二级菜单：快速切换节点（优先展示收藏置顶节点）
                    if api_ok:
                        try:
                            pdata = mihomo_request("GET", "/proxies", timeout=1.0)
                            proxies = pdata.get("proxies", {})
                            sel_groups = [(n, info) for n, info in proxies.items() if info.get("type") == "Selector" and n != "GLOBAL"]
                            if sel_groups:
                                primary_group, ginfo = sel_groups[0]
                                raw_now = ginfo.get("now", "")
                                all_nodes = list(ginfo.get("all") or [])
                                favs = [n for n in all_nodes if n in fav_set]
                                others = [n for n in all_nodes if n not in fav_set]
                                ordered = favs + others
                                if raw_now and raw_now in ordered and raw_now not in ordered[:16]:
                                    node_candidates = [raw_now] + ordered[:15]
                                else:
                                    node_candidates = ordered[:16]
                                if node_candidates:
                                    m_nodes = user32.CreatePopupMenu()
                                    if m_nodes:
                                        sub_menus.append(m_nodes)
                                        for idx, nname in enumerate(node_candidates):
                                            star = "★ " if nname in fav_set else ""
                                            lbl = f"{star}{_clean_label(nname) or nname}"
                                            flags = MF_STRING | (MF_CHECKED if nname == raw_now else 0)
                                            user32.AppendMenuW(m_nodes, flags, ID_NODE_BASE + idx, lbl[:42])
                                        user32.AppendMenuW(hmenu, MF_POPUP, m_nodes, "快速切换节点")
                        except Exception:
                            pass

                    user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
                    user32.AppendMenuW(hmenu, MF_STRING | (MF_CHECKED if sp_on else 0), ID_TOGGLE_SYSPROXY, "系统代理")
                    user32.AppendMenuW(hmenu, MF_STRING | (MF_CHECKED if pet_on else 0), ID_TOGGLE_PET, "桌面看板娘")
                    p_port = get_proxy_port()
                    user32.AppendMenuW(hmenu, MF_STRING, ID_COPY_PS_PROXY, f"复制终端代理命令 (:{p_port})")
                    user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
                    user32.AppendMenuW(hmenu, MF_STRING, ID_QUIT, "安全退出（关闭代理与内核）")
                    pt = wintypes.POINT()
                    user32.GetCursorPos(ctypes.byref(pt))
                    user32.SetForegroundWindow(hwnd)
                    cmd = user32.TrackPopupMenu(hmenu, TPM_RETURNCMD | TPM_RIGHTBUTTON, pt.x, pt.y, 0, hwnd, None)
                    if cmd == ID_OPEN:
                        threading.Thread(target=open_desktop_window, args=(url,), daemon=True).start()
                    elif cmd == ID_TOGGLE_CONN:
                        def _toggle_conn():
                            if connected:
                                set_sysproxy(False)
                                try:
                                    set_tun(False)
                                except Exception:
                                    pass
                                stop_core()
                            elif not CONFIG_FILE.exists():
                                open_desktop_window(url)
                            else:
                                set_sysproxy(False)
                                r = start_core()
                                if r.get("ok"):
                                    enforce_pinned_hk_node(force_hk=False)
                                    set_sysproxy(True)
                        threading.Thread(target=_toggle_conn, daemon=True).start()
                    elif cmd == ID_TOGGLE_SYSPROXY:
                        threading.Thread(target=set_sysproxy, args=(not sp_on,), daemon=True).start()
                    elif cmd == ID_TOGGLE_PET:
                        threading.Thread(target=set_pet_enabled, args=(not pet_on,), daemon=True).start()
                    elif cmd == ID_COPY_PS_PROXY:
                        pa = get_proxy_addr()
                        hp = "http" + "://" + pa
                        sp = "socks5" + "://" + pa
                        ps_cmd = f'$env:HTTP_PROXY="{hp}"; $env:HTTPS_PROXY="{hp}"; $env:ALL_PROXY="{sp}"'
                        _copy_clipboard_text(ps_cmd)
                    elif cmd in (ID_MODE_RULE, ID_MODE_GLOBAL, ID_MODE_DIRECT):
                        target_m = {ID_MODE_RULE: "rule", ID_MODE_GLOBAL: "global", ID_MODE_DIRECT: "direct"}[cmd]
                        def _sw_mode():
                            try:
                                mihomo_request("PATCH", "/configs", {"mode": target_m}, timeout=3)
                                with stats_lock:
                                    live_state["mode"] = target_m
                            except Exception:
                                pass
                        threading.Thread(target=_sw_mode, daemon=True).start()
                    elif cmd in (ID_SCENE_DAILY, ID_SCENE_WORK, ID_SCENE_SAVER):
                        target_sc = {ID_SCENE_DAILY: "daily", ID_SCENE_WORK: "work", ID_SCENE_SAVER: "saver"}[cmd]
                        threading.Thread(target=apply_scene, args=(target_sc,), daemon=True).start()
                    elif ID_NODE_BASE <= cmd < ID_NODE_BASE + len(node_candidates) and primary_group:
                        chosen_node = node_candidates[cmd - ID_NODE_BASE]
                        def _sw_node():
                            try:
                                safe_g = urllib.parse.quote(primary_group, safe="")
                                mihomo_request("PUT", f"/proxies/{safe_g}", {"name": chosen_node}, timeout=3)
                                with stats_lock:
                                    live_state["current_node"] = chosen_node
                                if chosen_node not in ("自动选择", "故障转移"):
                                    pf = load_prefs()
                                    if pf.get("lock_ip", True):
                                        pf["pinned_node"] = chosen_node
                                        save_prefs(pf)
                            except Exception:
                                pass
                        threading.Thread(target=_sw_node, daemon=True).start()
                    elif cmd == ID_QUIT:
                        threading.Thread(target=shutdown_all, daemon=True).start()
                finally:
                    user32.DestroyMenu(hmenu)

            def _wnd_proc(hwnd, msg, wparam, lparam):
                if msg == WM_QUERYENDSESSION:
                    try:
                        set_sysproxy(False)
                    except Exception:
                        pass
                    return 1
                if msg == WM_ENDSESSION:
                    if wparam:
                        try:
                            set_sysproxy(False)
                            _save_traffic_stats()
                        except Exception:
                            pass
                    return 0
                if msg == WM_TIMER:
                    _refresh_tray_visual()
                    return 0
                if msg == WM_TRAY:
                    if lparam == WM_LBUTTONDBLCLK:
                        threading.Thread(target=open_desktop_window, args=(url,), daemon=True).start()
                    elif lparam == WM_RBUTTONUP:
                        _handle_menu(hwnd)
                    return 0
                if msg == WM_CLOSE:
                    user32.KillTimer(hwnd, 1)
                    if nid_holder[0] is not None:
                        shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid_holder[0]))
                        nid_holder[0] = None
                    user32.DestroyWindow(hwnd)
                    return 0
                if msg == WM_DESTROY:
                    user32.PostQuitMessage(0)
                    return 0
                return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

            wndproc_cb = WNDPROC(_wnd_proc)
            hinst = kernel32.GetModuleHandleW(None)
            cls_name = f"QingzhouTray_{os.getpid()}"
            wc = WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
            wc.lpfnWndProc = wndproc_cb
            wc.hInstance = hinst
            wc.lpszClassName = cls_name
            user32.RegisterClassExW(ctypes.byref(wc))

            hwnd = user32.CreateWindowExW(0, cls_name, APP_NAME, 0, 0, 0, 0, 0, None, None, hinst, None)
            if not hwnd:
                return
            _tray_hwnd = hwnd

            cx = user32.GetSystemMetrics(49) or 16
            cy = user32.GetSystemMetrics(50) or 16

            def _load_hicon(p_str: str):
                hi = user32.LoadImageW(None, p_str, 1, cx, cy, 0x00000010)
                if not hi:
                    hi = user32.LoadImageW(None, p_str, 1, 0, 0, 0x00000010 | 0x00000040)
                return hi

            hicon_base = None
            try:
                hicon_base = _load_hicon(str(ensure_xidu_icon()))
            except Exception:
                pass
            if not hicon_base:
                hicon_base = user32.LoadIconW(None, ctypes.c_void_p(32512))
            for sk in ("off", "proxy", "tun"):
                try:
                    tray_icons[sk] = _load_hicon(str(ensure_tray_status_icon(sk))) or hicon_base
                except Exception:
                    tray_icons[sk] = hicon_base

            nid = NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
            nid.hWnd = hwnd
            nid.uID = 1
            nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
            nid.uCallbackMessage = WM_TRAY
            nid.hIcon = tray_icons.get("off") or hicon_base
            nid.szTip = f"{APP_NAME} v{APP_VERSION}（双击打开，右键菜单）"
            nid_holder[0] = nid
            shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))
            _refresh_tray_visual()
            user32.SetTimer(hwnd, 1, 2500, None)

            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        except Exception:
            pass

    threading.Thread(target=_run, daemon=True).start()


_pet_url_ref = [""]


def _pet_get_state() -> dict:
    with stats_lock:
        down = live_state.get("down", 0)
        up = live_state.get("up", 0)
        scene = live_state.get("scene", "daily")
        cur_node = live_state.get("current_node", "")
    prefs = load_prefs()
    return {
        "connected": bool(is_core_running() or is_api_online()),
        "down": down,
        "up": up,
        "node": cur_node or prefs.get("pinned_node", ""),
        "scene": scene,
        "style": prefs.get("ui_style", "anime"),
        "theme": prefs.get("ui_theme", "light"),
        "size": int(prefs.get("pet_size", 184)),
    }


def _pet_toggle_conn():
    url = _pet_url_ref[0] or f"http://{WEB_HOST}:{WEB_PORT}"
    if is_core_running() or is_api_online():
        set_sysproxy(False)
        stop_core()
    elif not CONFIG_FILE.exists():
        open_desktop_window(url)
    else:
        set_sysproxy(False)
        r = start_core()
        if r.get("ok"):
            enforce_pinned_hk_node(force_hk=False)
            set_sysproxy(True)


def _pet_load_pos():
    prefs = load_prefs()
    pos = prefs.get("pet_pos")
    if isinstance(pos, list) and len(pos) == 2:
        return pos
    return None


def _pet_save_pos(x: int, y: int):
    prefs = load_prefs()
    prefs["pet_pos"] = [int(x), int(y)]
    save_prefs(prefs)


def _start_desktop_pet(url: str = ""):
    if url:
        _pet_url_ref[0] = url
    if not desktop_pet or os.name != "nt":
        return False
    target_url = _pet_url_ref[0] or f"http://{WEB_HOST}:{WEB_PORT}"
    return desktop_pet.start_pet(
        happy_png=PET_HAPPY_FILE,
        sleep_png=PET_SLEEP_FILE,
        get_state_cb=_pet_get_state,
        on_open_cb=lambda: open_desktop_window(target_url),
        on_toggle_conn_cb=_pet_toggle_conn,
        on_scene_cb=lambda sc: apply_scene(sc),
        on_hide_cb=lambda: set_pet_enabled(False),
        on_quit_cb=shutdown_all,
        load_pos_cb=_pet_load_pos,
        save_pos_cb=_pet_save_pos,
        pet_dir=RES_DIR / "ui" / "pet",
        on_size_cb=set_pet_size,
    )


def _stop_desktop_pet():
    if desktop_pet:
        try:
            desktop_pet.stop_pet()
        except Exception:
            pass


def set_pet_enabled(enable: bool) -> dict:
    prefs = load_prefs()
    val = bool(enable)
    prefs["pet_enabled"] = val
    save_prefs(prefs)
    if val:
        _start_desktop_pet()
    else:
        _stop_desktop_pet()
    return {"ok": True, "pet_enabled": val}


def set_pet_size(size) -> dict:
    try:
        n = int(round(float(size)))
    except Exception:
        n = 184
    n = max(100, min(280, n))
    prefs = load_prefs()
    prefs["pet_size"] = n
    save_prefs(prefs)
    return {"ok": True, "pet_size": n}


def set_ui_style(style: str) -> dict:
    s = str(style or "anime").strip().lower()
    if s not in VALID_UI_STYLES:
        s = "anime"
    prefs = load_prefs()
    prefs["ui_style"] = s
    save_prefs(prefs)
    return {"ok": True, "ui_style": s}


def set_ui_theme(theme: str) -> dict:
    t = "dark" if str(theme or "light").strip().lower() == "dark" else "light"
    prefs = load_prefs()
    prefs["ui_theme"] = t
    save_prefs(prefs)
    return {"ok": True, "ui_theme": t}


def shutdown_all():
    global _allow_window_close
    _allow_window_close = True
    _stop_desktop_pet()
    _stop_tray_icon()
    _clear_running_web_port()
    _release_single_instance_mutex()
    _save_traffic_stats()
    set_sysproxy(False)
    stop_core()
    if _webview_window is not None:
        try:
            _webview_window.destroy()
        except Exception:
            pass
    if server_ref:
        threading.Thread(target=server_ref.shutdown, daemon=True).start()


class _RequestBodyError(Exception):
    def __init__(self, msg: str, status: int = 400):
        super().__init__(msg)
        self.msg = msg
        self.status = status


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def _send_json(self, payload: dict, status: int = 200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self, max_bytes: int = 1024 * 1024) -> dict:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise _RequestBodyError("非法的 Content-Length", 400)
        if length <= 0:
            return {}
        if length > max_bytes:
            raise _RequestBodyError(f"请求体过大（上限 {max_bytes // (1024 * 1024)} MB）", 413)
        try:
            raw = self.rfile.read(length).decode("utf-8")
            parsed = json.loads(raw) if raw else {}
        except Exception:
            raise _RequestBodyError("JSON 请求体格式无效", 400)
        if not isinstance(parsed, dict):
            raise _RequestBodyError("JSON 请求体必须为对象", 400)
        return parsed

    def _serve_cached_file(self, p: Path, ctype: str, cache_max_age: int = 0):
        st = p.stat()
        etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'
        cc = f"public, max-age={cache_max_age}" if cache_max_age > 0 else "no-cache"
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", cc)
            self.end_headers()
            return
        data = p.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", cc)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _check_local_host(self) -> bool:
        host = (self.headers.get("Host") or "").strip().lower()
        allowed_hosts = {
            f"{WEB_HOST}:{WEB_PORT}",
            f"localhost:{WEB_PORT}",
            WEB_HOST,
            "localhost",
        }
        if host not in allowed_hosts:
            self._send_json({"ok": False, "error": "禁止非本地 Host 访问"}, 403)
            return False
        sec_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if sec_site == "cross-site":
            self._send_json({"ok": False, "error": "禁止外部跨站网页访问本地接口"}, 403)
            return False
        return True

    def _check_write_auth(self) -> bool:
        if not self._check_local_host():
            return False
        origin = (self.headers.get("Origin") or "").strip().lower()
        allowed_origins = {
            f"http://{WEB_HOST}:{WEB_PORT}",
            f"http://localhost:{WEB_PORT}",
        }
        if origin and origin not in allowed_origins:
            self._send_json({"ok": False, "error": "非法请求来源"}, 403)
            return False
        token = (self.headers.get("X-Qingzhou-Token") or "").strip()
        if not token or not secrets.compare_digest(token, WEB_TOKEN):
            self._send_json({"ok": False, "error": "本地会话令牌无效，请刷新页面"}, 403)
            return False
        return True

    def do_GET(self):
        if not self._check_local_host():
            return
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/favicon.ico" or path == "/api/icon":
            try:
                self._serve_cached_file(ensure_xidu_icon(), "image/x-icon")
            except Exception:
                self.send_response(404)
                self.end_headers()
            return

        if path == "/api/focus":
            threading.Thread(target=lambda: open_desktop_window(f"http://{WEB_HOST}:{WEB_PORT}"), daemon=True).start()
            self._send_json({"ok": True})
            return

        if path == "/api/mascot":
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            req_style = (qs.get("style", [""])[0] or load_prefs().get("ui_style", "anime")).strip().lower()
            search_targets = []
            if req_style in ("xianxia", "apocalypse", "cyberpunk"):
                search_targets.extend([
                    (RES_DIR / "ui" / "themes" / f"mascot_{req_style}.webp", "image/webp"),
                    (RES_DIR / "ui" / "themes" / f"mascot_{req_style}.png", "image/png"),
                    (RES_DIR / "ui" / "themes" / f"mascot_{req_style}.jpg", "image/jpeg"),
                ])
            search_targets.extend([
                (RES_DIR / "ui" / "mascot.webp", "image/webp"),
                (RES_DIR / "ui" / "mascot.png", "image/png"),
                (RES_DIR / "ui" / "mascot.jpg", "image/jpeg"),
                (RES_DIR / "ui" / "mascot.svg", "image/svg+xml"),
            ])
            for p, ctype in search_targets:
                if p.exists():
                    self._serve_cached_file(p, ctype, cache_max_age=86400)
                    return
            self.send_response(404)
            self.end_headers()
            return

        if path == "/api/bg/info":
            has_custom = any((CONFIG_DIR / f"custom_bg.{ext}").exists() for ext in ("png", "webp", "jpg"))
            self._send_json({"ok": True, "custom": has_custom})
            return

        if path == "/api/bg":
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            req_style = (qs.get("style", [""])[0] or load_prefs().get("ui_style", "anime")).strip().lower()
            use_preset_only = qs.get("preset", ["0"])[0] == "1"
            search_targets = []
            if not use_preset_only:
                search_targets.extend([
                    (CONFIG_DIR / "custom_bg.webp", "image/webp"),
                    (CONFIG_DIR / "custom_bg.png", "image/png"),
                    (CONFIG_DIR / "custom_bg.jpg", "image/jpeg"),
                ])
            if req_style in ("xianxia", "apocalypse", "cyberpunk"):
                search_targets.extend([
                    (RES_DIR / "ui" / "themes" / f"{req_style}.webp", "image/webp"),
                    (RES_DIR / "ui" / "themes" / f"{req_style}.png", "image/png"),
                    (RES_DIR / "ui" / "themes" / f"{req_style}.jpg", "image/jpeg"),
                ])
            search_targets.extend([
                (RES_DIR / "ui" / "bg.webp", "image/webp"),
                (RES_DIR / "ui" / "bg.png", "image/png"),
                (RES_DIR / "ui" / "bg.jpg", "image/jpeg"),
            ])
            for p, ctype in search_targets:
                if p.exists():
                    is_custom = p.parent == CONFIG_DIR
                    self._serve_cached_file(p, ctype, cache_max_age=0 if is_custom else 86400)
                    return
            self.send_response(404)
            self.end_headers()
            return

        if path == "/api/settings":
            self._send_json(get_settings_info())
            return

        if path == "/api/check-update":
            self._send_json(check_for_update())
            return

        if path == "/" or path == "/index.html":
            if not UI_FILE.exists():
                self._send_json({"error": "ui/index.html 不存在"}, 404)
                return
            html_text = UI_FILE.read_text(encoding="utf-8")
            qs = urllib.parse.parse_qs(parsed.query)
            is_fl = "true" if (_webview_window is not None and qs.get("frameless") == ["1"]) else "false"
            token_script = f"<script>window.__QZ_TOKEN__ = {json.dumps(WEB_TOKEN)}; window.__QZ_FRAMELESS__ = {is_fl};</script></head>"
            if "</head>" in html_text:
                html_text = html_text.replace("</head>", token_script, 1)
            else:
                html_text = token_script + html_text
            html = html_text.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)
            return

        if path == "/api/status":
            mode = "rule"
            allow_lan = False
            tun_enabled = False
            api_online = False
            try:
                cfg = mihomo_request("GET", "/configs", timeout=1.2)
                _update_proxy_port_from_cfg(cfg)
                mode = cfg.get("mode", "rule")
                allow_lan = bool(cfg.get("allow-lan", False))
                tun_cfg = cfg.get("tun") or {}
                tun_enabled = bool(tun_cfg.get("enable", False))
                api_online = True
            except Exception:
                pass
            with stats_lock:
                live_state["mode"] = mode
                live_state["tun_enabled"] = tun_enabled if api_online else False
                spd = {
                    "up": live_state["up"],
                    "down": live_state["down"],
                    "peak_up": live_state["peak_up"],
                    "peak_down": live_state["peak_down"],
                    "active": live_state["active"],
                }
                scene = live_state["scene"]
                total_up = traffic_stats["total_up"]
                total_down = traffic_stats["total_down"]
                total_reqs = traffic_stats["total_reqs"]
                host_count = len(traffic_stats["by_host"])
            global core_start_ts
            if api_online and core_start_ts is None:
                core_start_ts = time.time()
            uptime = int(time.time() - core_start_ts) if (api_online and core_start_ts) else 0
            self._send_json(
                {
                    "app": APP_NAME,
                    "version": APP_VERSION,
                    "core_running": is_core_running() or api_online,
                    "core_exists": CORE_EXE.exists(),
                    "config_exists": CONFIG_FILE.exists(),
                    "api_online": api_online,
                    "mode": mode,
                    "scene": scene,
                    "allow_lan": allow_lan,
                    "tun_enabled": tun_enabled,
                    "is_admin": is_admin(),
                    "proxy_addr": get_proxy_addr(),
                    "proxy_port": get_proxy_port(),
                    "lan_ip": get_lan_ip(),
                    "uptime_sec": uptime,
                    "sysproxy": get_sysproxy_status(),
                    "speed": spd,
                    "total_up": total_up,
                    "total_down": total_down,
                    "total_reqs": total_reqs,
                    "host_count": host_count,
                    "rule_count_custom": get_custom_rules_count(),
                }
            )
            return

        if path == "/api/memory":
            self._send_json(get_memory_info())
            return

        if path == "/api/connectivity":
            self._send_json(probe_connectivity())
            return

        if path == "/api/profile":
            self._send_json(get_profile_info())
            return

        if path == "/api/rules":
            self._send_json({"ok": True, "rules": load_custom_rules()})
            return

        if path == "/api/traffic":
            qs = urllib.parse.parse_qs(parsed.query)
            period = (qs.get("period") or ["day"])[0]
            with stats_lock:
                hosts = sorted(
                    [{"host": k, **v, "total": v["up"] + v["down"]} for k, v in traffic_stats["by_host"].items()],
                    key=lambda x: x["total"],
                    reverse=True,
                )[:20]
                nodes = sorted(
                    [{"node": k, **v, "total": v["up"] + v["down"]} for k, v in traffic_stats["by_node"].items()],
                    key=lambda x: x["total"],
                    reverse=True,
                )[:10]
                apps = sorted(
                    [{"app": k, **v, "total": v["up"] + v["down"]} for k, v in traffic_stats["by_app"].items()],
                    key=lambda x: x["total"],
                    reverse=True,
                )[:10]
                routes = [
                    {"route": k, "up": v["up"], "down": v["down"], "total": v["up"] + v["down"]}
                    for k, v in traffic_stats["by_route"].items()
                ]
                now_dt = datetime.now()
                today = now_dt.strftime("%Y-%m-%d")
                bars = []
                if period == "day":
                    for h in range(24):
                        key = f"{today} {h:02d}"
                        v = traffic_stats["hourly"].get(key, {"up": 0, "down": 0})
                        bars.append({"label": f"{h}", "up": v["up"], "down": v["down"]})
                elif period == "week":
                    for i in range(6, -1, -1):
                        d = (now_dt - timedelta(days=i)).strftime("%Y-%m-%d")
                        v = traffic_stats["daily"].get(d, {"up": 0, "down": 0})
                        bars.append({"label": d[5:], "up": v["up"], "down": v["down"]})
                else:
                    for i in range(29, -1, -1):
                        d = (now_dt - timedelta(days=i)).strftime("%Y-%m-%d")
                        v = traffic_stats["daily"].get(d, {"up": 0, "down": 0})
                        bars.append({"label": d[8:], "up": v["up"], "down": v["down"]})

                self._send_json(
                    {
                        "ok": True,
                        "period": period,
                        "total_up": traffic_stats["total_up"],
                        "total_down": traffic_stats["total_down"],
                        "total_reqs": traffic_stats["total_reqs"],
                        "active": live_state["active"],
                        "host_count": len(traffic_stats["by_host"]),
                        "hosts": hosts,
                        "nodes": nodes,
                        "apps": apps,
                        "routes": routes,
                        "bars": bars,
                        "conns": live_state["conns"],
                        "recent_reqs": traffic_stats["recent_reqs"][:40],
                    }
                )
            return

        if path == "/api/proxies":
            if not is_api_online():
                self._send_json({"ok": False, "error": "请先启动连接"}, 503)
                return
            try:
                data = mihomo_request("GET", "/proxies", timeout=3)
                proxies = data.get("proxies", {})
                groups, types, delays = [], {}, {}
                for name, info in proxies.items():
                    types[name] = info.get("type", "")
                    hist = info.get("history") or []
                    if hist:
                        delays[name] = hist[-1].get("delay", 0)
                    if info.get("type") in ("Selector", "URLTest", "Fallback", "LoadBalance") and name != "GLOBAL":
                        groups.append({"name": name, "type": info.get("type"), "now": info.get("now", ""), "all": info.get("all", [])})
                if groups:
                    with stats_lock:
                        live_state["current_node"] = str(groups[0].get("now") or "")
                prefs = load_prefs()
                self._send_json({
                    "ok": True,
                    "groups": groups,
                    "delays": delays,
                    "types": types,
                    "fav_nodes": list(prefs.get("fav_nodes") or []),
                    "node_sort": prefs.get("node_sort", "default"),
                })
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, 502)
            return

        if path == "/api/logs":
            self._send_json({"ok": True, "logs": read_logs(160)})
            return

        if path.startswith("/api/delay/"):
            raw_node = urllib.parse.unquote(path[len("/api/delay/") :]).strip()
            if not raw_node or "/" in raw_node or "\\" in raw_node or raw_node in (".", ".."):
                self._send_json({"ok": False, "delay": 0, "error": "无效的节点名称"}, 400)
                return
            safe_node = urllib.parse.quote(raw_node, safe="")
            try:
                res = mihomo_request(
                    "GET",
                    f"/proxies/{safe_node}/delay?timeout=5000&url={urllib.parse.quote(DELAY_TEST_URL, safe='')}",
                    timeout=6,
                )
                self._send_json({"ok": True, "delay": res.get("delay", 0)})
            except Exception as e:
                self._send_json({"ok": False, "delay": 0, "error": str(e)}, 200)
            return

        self._send_json({"error": "Not found"}, 404)

    def do_POST(self):
        try:
            self._handle_post()
        except _RequestBodyError as e:
            self._send_json({"ok": False, "error": e.msg}, e.status)

    def _handle_post(self):
        if not self._check_write_auth():
            return
        path = urllib.parse.urlparse(self.path).path
        if path == "/api/connect":
            set_sysproxy(False)
            r = start_core()
            if not r.get("ok"):
                self._send_json(r)
                return
            locked = enforce_pinned_hk_node(force_hk=False)
            p = set_sysproxy(True)
            self._send_json({"ok": p.get("ok", True), "core": r, "sysproxy": p, "locked": locked})
            return
        if path == "/api/disconnect":
            set_sysproxy(False)
            stop_core()
            self._send_json({"ok": True, "tun_enabled": False})
            return
        if path == "/api/scene":
            body = self._read_json()
            self._send_json(apply_scene(body.get("scene", "daily")))
            return
        if path == "/api/doctor":
            body = self._read_json()
            self._send_json(run_doctor(bool(body.get("auto_fix", True))))
            return
        if path == "/api/rules":
            body = self._read_json()
            self._send_json(upsert_custom_rule(body.get("domain", ""), body.get("action", "DIRECT")))
            return
        if path == "/api/rules/delete":
            body = self._read_json()
            self._send_json(delete_custom_rule(body.get("domain", "")))
            return
        if path == "/api/sysproxy":
            body = self._read_json()
            self._send_json(set_sysproxy(bool(body.get("enable", False))))
            return
        if path == "/api/pet":
            body = self._read_json()
            self._send_json(set_pet_enabled(bool(body.get("enable", True))))
            return
        if path == "/api/pet/size":
            body = self._read_json()
            self._send_json(set_pet_size(body.get("size", 184)))
            return
        if path == "/api/style":
            body = self._read_json()
            self._send_json(set_ui_style(body.get("style", "anime")))
            return
        if path == "/api/theme":
            body = self._read_json()
            self._send_json(set_ui_theme(body.get("theme", "light")))
            return
        if path == "/api/settings/fav-nodes":
            body = self._read_json()
            self._send_json(set_fav_nodes(body.get("fav_nodes"), body.get("node_sort")))
            return
        if path == "/api/window":
            body = self._read_json()
            self._send_json(_control_webview_window(body.get("action", "")))
            return
        if path == "/api/tun":
            body = self._read_json()
            self._send_json(set_tun(bool(body.get("enable", False))))
            return
        if path == "/api/relaunch-admin":
            body = self._read_json()
            self._send_json(relaunch_as_admin(bool(body.get("enable_tun", False))))
            return
        if path == "/api/allow-lan":
            body = self._read_json()
            val = bool(body.get("enable", False))
            try:
                mihomo_request("PATCH", "/configs", {"allow-lan": val}, timeout=3)
                self._send_json({"ok": True, "allow_lan": val})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, 502)
            return
        if path == "/api/subscription":
            body = self._read_json()
            self._send_json(download_subscription(body.get("url", "")))
            return
        if path == "/api/subscription/refresh":
            meta = _load_json(META_FILE, {})
            saved_url = meta.get("source_url", "")
            if not saved_url:
                self._send_json({"ok": False, "error": "尚未保存订阅链接，请先粘贴导入一次"})
                return
            self._send_json(download_subscription(saved_url))
            return
        if path == "/api/subscription/delete":
            self._send_json(delete_subscription())
            return
        if path == "/api/bg":
            import base64
            body = self._read_json(max_bytes=22 * 1024 * 1024)
            raw = str(body.get("data") or "")
            if "," in raw and raw.startswith("data:"):
                raw = raw.split(",", 1)[1]
            fname = str(body.get("filename") or "").lower()
            ext = "jpg"
            if fname.endswith(".png"):
                ext = "png"
            elif fname.endswith(".webp"):
                ext = "webp"
            elif fname.endswith(".jpg") or fname.endswith(".jpeg"):
                ext = "jpg"
            if not raw:
                self._send_json({"ok": False, "error": "图片数据为空"}, 400)
                return
            try:
                img_bytes = base64.b64decode(raw)
            except Exception:
                self._send_json({"ok": False, "error": "图片解析失败"}, 400)
                return
            if len(img_bytes) > 15 * 1024 * 1024:
                self._send_json({"ok": False, "error": "图片太大，请选择 15 MB 以内的图片"}, 400)
                return
            try:
                CONFIG_DIR.mkdir(parents=True, exist_ok=True)
                for old_ext in ("png", "webp", "jpg"):
                    old_p = CONFIG_DIR / f"custom_bg.{old_ext}"
                    if old_p.exists():
                        old_p.unlink()
                (CONFIG_DIR / f"custom_bg.{ext}").write_bytes(img_bytes)
                self._send_json({"ok": True, "custom": True})
            except Exception as e:
                self._send_json({"ok": False, "error": f"保存背景图失败：{e}"}, 500)
            return
        if path == "/api/bg/reset":
            for old_ext in ("png", "webp", "jpg"):
                old_p = CONFIG_DIR / f"custom_bg.{old_ext}"
                try:
                    if old_p.exists():
                        old_p.unlink()
                except Exception:
                    pass
            self._send_json({"ok": True, "custom": False})
            return
        if path == "/api/settings/autostart":
            body = self._read_json()
            self._send_json(set_autostart(bool(body.get("enable", False))))
            return
        if path == "/api/settings/autoconnect":
            body = self._read_json()
            prefs = load_prefs()
            prefs["auto_connect"] = bool(body.get("enable", False))
            save_prefs(prefs)
            self._send_json({"ok": True, "auto_connect": prefs["auto_connect"]})
            return
        if path == "/api/settings/lock-node":
            body = self._read_json()
            self._send_json(set_lock_node_config(
                lock_ip=body.get("lock_ip", None),
                preferred_region=body.get("preferred_region", None),
                reset_pinned=bool(body.get("reset_pinned", False)),
            ))
            return
        if path == "/api/settings/install-shortcuts":
            self._send_json(create_shortcuts())
            return
        if path == "/api/settings/remove-shortcuts":
            self._send_json(remove_shortcuts())
            return
        if path == "/api/open-dir":
            target = os.path.normpath(str(CONFIG_DIR.resolve()))
            try:
                CONFIG_DIR.mkdir(parents=True, exist_ok=True)
                if _is_windows():
                    try:
                        ctypes.windll.user32.AllowSetForegroundWindow(-1)
                    except Exception:
                        pass
                    cfg_file = CONFIG_DIR / "config.yaml"
                    args = f'/select,"{os.path.normpath(str(cfg_file.resolve()))}"' if cfg_file.exists() else f'"{target}"'
                    rc = ctypes.windll.shell32.ShellExecuteW(None, "open", "explorer.exe", args, None, 1)
                    if rc <= 32:
                        subprocess.Popen(["explorer.exe", target])
                self._send_json({"ok": True, "path": target})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e), "path": target})
            return
        if path == "/api/open-url":
            body = self._read_json()
            target_url = str(body.get("url") or "").strip()
            parsed_u = urllib.parse.urlparse(target_url)
            if parsed_u.scheme not in ("http", "https") or not parsed_u.netloc:
                self._send_json({"ok": False, "error": "仅允许打开有效的 http/https 链接"}, 400)
                return
            try:
                if _is_windows() and hasattr(os, "startfile"):
                    os.startfile(target_url)
                else:
                    webbrowser.open(target_url)
                self._send_json({"ok": True})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, 500)
            return
        if path == "/api/traffic/reset":
            with stats_lock:
                traffic_stats["total_up"] = 0
                traffic_stats["total_down"] = 0
                traffic_stats["total_reqs"] = 0
                traffic_stats["by_host"] = {}
                traffic_stats["by_node"] = {}
                traffic_stats["by_app"] = {}
                traffic_stats["by_route"] = {}
                traffic_stats["hourly"] = {}
                traffic_stats["daily"] = {}
                traffic_stats["recent_reqs"] = []
                seen_conns.clear()
                _save_traffic_stats()
            self._send_json({"ok": True})
            return
        if path == "/api/quit":
            self._send_json({"ok": True})
            threading.Timer(0.2, shutdown_all).start()
            return
        self._send_json({"error": "Not found"}, 404)

    def do_PUT(self):
        try:
            if not self._check_write_auth():
                return
            path = urllib.parse.urlparse(self.path).path
            if path.startswith("/api/proxies/"):
                decoded_group = urllib.parse.unquote(path[len("/api/proxies/") :]).strip()
                if not decoded_group or "/" in decoded_group or "\\" in decoded_group or decoded_group in (".", ".."):
                    self._send_json({"ok": False, "error": "无效的策略组名称"}, 400)
                    return
                safe_group = urllib.parse.quote(decoded_group, safe="")
                body = self._read_json()
                node_name = str(body.get("name") or "").strip()
                try:
                    mihomo_request("PUT", f"/proxies/{safe_group}", {"name": node_name}, timeout=3)
                    if decoded_group == _get_primary_group_name():
                        with stats_lock:
                            live_state["current_node"] = node_name
                        if node_name not in ("自动选择", "故障转移"):
                            prefs = load_prefs()
                            if prefs.get("lock_ip", True):
                                prefs["pinned_node"] = node_name
                                save_prefs(prefs)
                    self._send_json({"ok": True, "pinned_node": node_name})
                except Exception as e:
                    self._send_json({"ok": False, "error": str(e)}, 502)
                return
            self._send_json({"error": "Not found"}, 404)
        except _RequestBodyError as e:
            self._send_json({"ok": False, "error": e.msg}, e.status)

    def do_PATCH(self):
        try:
            if not self._check_write_auth():
                return
            path = urllib.parse.urlparse(self.path).path
            if path == "/api/mode":
                body = self._read_json()
                mode = body.get("mode", "rule")
                if mode not in ("rule", "global", "direct"):
                    self._send_json({"ok": False, "error": "不支持的模式"}, 400)
                    return
                try:
                    mihomo_request("PATCH", "/configs", {"mode": mode}, timeout=3)
                    with stats_lock:
                        live_state["mode"] = mode
                    self._send_json({"ok": True, "mode": mode})
                except Exception as e:
                    self._send_json({"ok": False, "error": f"切换模式失败：{e}"}, 502)
                return
            self._send_json({"error": "Not found"}, 404)
        except _RequestBodyError as e:
            self._send_json({"ok": False, "error": e.msg}, e.status)


def _auto_connect_on_boot():
    prefs = load_prefs()
    pending_tun = bool(prefs.get("pending_tun_on"))
    if pending_tun:
        prefs["pending_tun_on"] = False
        save_prefs(prefs)
    if not prefs.get("auto_connect") and not pending_tun:
        return
    if not CORE_EXE.exists() or not CONFIG_FILE.exists():
        return
    set_sysproxy(False)
    r = start_core()
    if r.get("ok"):
        enforce_pinned_hk_node(force_hk=False)
        if pending_tun and is_admin():
            set_tun(True)
        elif prefs.get("auto_connect"):
            set_sysproxy(True)


def _is_existing_qingzhou(port: int) -> bool:
    try:
        req = urllib.request.Request(f"http://{WEB_HOST}:{port}/api/status")
        with DIRECT_OPENER.open(req, timeout=0.45) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            return data.get("app") == APP_NAME or "core_running" in data
    except Exception:
        return False


_instance_mutex = None


def _acquire_single_instance_mutex() -> bool:
    """使用 Windows 命名 Mutex 保证全局仅运行一个轻舟实例。"""
    global _instance_mutex
    if not _is_windows():
        return True
    if _instance_mutex:
        return True
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        handle = kernel32.CreateMutexW(None, 0, "Local\\QingzhouSingleInstanceMutex")
        err = ctypes.get_last_error()
        if not handle:
            return True
        if err == 183:  # ERROR_ALREADY_EXISTS
            try:
                kernel32.CloseHandle(handle)
            except Exception:
                pass
            return False
        _instance_mutex = handle
        return True
    except Exception:
        return True


def _release_single_instance_mutex() -> None:
    global _instance_mutex
    if _instance_mutex and _is_windows():
        try:
            ctypes.windll.kernel32.CloseHandle(_instance_mutex)
        except Exception:
            pass
    _instance_mutex = None


def _save_running_web_port(port: int) -> None:
    try:
        PORT_FILE.parent.mkdir(parents=True, exist_ok=True)
        PORT_FILE.write_text(str(port), encoding="utf-8")
    except Exception:
        pass


def _read_running_web_port() -> int:
    try:
        val = int(PORT_FILE.read_text(encoding="utf-8").strip())
        if 1 <= val <= 65535:
            return val
    except Exception:
        pass
    return WEB_PORT


def _clear_running_web_port() -> None:
    try:
        if PORT_FILE.exists():
            PORT_FILE.unlink()
    except Exception:
        pass


_ctrl_handler_ref = None
_exit_hooks_registered = False


def _register_primary_exit_hooks() -> None:
    """仅在获取单实例主服务后注册退出与系统关机/注销钩子，确保异常终止或关机时清理系统代理而不误关主实例代理。"""
    global _ctrl_handler_ref, _exit_hooks_registered
    if _exit_hooks_registered:
        return
    _exit_hooks_registered = True

    def _safe_cleanup():
        try:
            set_sysproxy(False)
        except Exception:
            pass

    atexit.register(_safe_cleanup)
    if _is_windows():
        try:
            HandlerRoutine = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)

            def _on_ctrl(ctrl_type):
                # CTRL_CLOSE_EVENT=2, CTRL_LOGOFF_EVENT=5, CTRL_SHUTDOWN_EVENT=6
                if ctrl_type in (0, 1, 2, 5, 6):
                    _safe_cleanup()
                return 0

            _ctrl_handler_ref = HandlerRoutine(_on_ctrl)
            ctypes.windll.kernel32.SetConsoleCtrlHandler(_ctrl_handler_ref, 1)
        except Exception:
            pass


def main():
    global server_ref, WEB_PORT
    if "--install" in sys.argv:
        res = create_shortcuts()
        print(json.dumps(res, ensure_ascii=False))
        return
    if "--uninstall" in sys.argv:
        res = remove_shortcuts()
        print(json.dumps(res, ensure_ascii=False))
        return

    elevated_relaunch = "--elevated-relaunch" in sys.argv
    if elevated_relaunch:
        # 提权重启场景：等待旧进程释放 Mutex 与端口（最多 8 秒），绝不误判为重复打开而退出
        for _ in range(40):
            has_mutex = _acquire_single_instance_mutex()
            if has_mutex and _is_port_free(WEB_HOST, WEB_PORT):
                break
            time.sleep(0.2)
    else:
        # 普通启动：严格单实例检查，已有实例时优先通知主进程唤起托盘/后台窗口并退出
        if not _acquire_single_instance_mutex():
            running_port = _read_running_web_port()
            if _request_existing_focus(running_port):
                return
            for _ in range(12):
                if _focus_existing_window():
                    return
                time.sleep(0.25)
            if _is_recent_window_launch(6.0):
                for _ in range(8):
                    if _focus_existing_window():
                        return
                    time.sleep(0.25)
                return
            open_desktop_window("http://" + f"{WEB_HOST}:{running_port}")
            return

    # 如果端口仍被已有轻舟占用，直接唤起界面；若是其他软件占用则顺延空闲端口
    if not _is_port_free(WEB_HOST, WEB_PORT):
        if not elevated_relaunch and _is_existing_qingzhou(WEB_PORT):
            if not _request_existing_focus(WEB_PORT):
                open_desktop_window("http://" + f"{WEB_HOST}:{WEB_PORT}")
            return
        WEB_PORT = _find_free_port(WEB_HOST, WEB_PORT + 1)
    url = "http://" + f"{WEB_HOST}:{WEB_PORT}"
    try:
        CORE_DIR.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    ico_path = ""
    try:
        ico_path = str(ensure_xidu_icon())
    except Exception:
        pass
    _load_traffic_stats()
    try:
        server = ThreadingHTTPServer((WEB_HOST, WEB_PORT), Handler)
    except OSError:
        if not elevated_relaunch and _is_existing_qingzhou(WEB_PORT):
            if not _request_existing_focus(WEB_PORT):
                open_desktop_window(url)
            return
        WEB_PORT = _find_free_port(WEB_HOST, WEB_PORT + 1)
        url = "http://" + f"{WEB_HOST}:{WEB_PORT}"
        server = ThreadingHTTPServer((WEB_HOST, WEB_PORT), Handler)
    server_ref = server
    _register_primary_exit_hooks()
    _save_running_web_port(WEB_PORT)
    _start_tray_icon(url)
    _pet_url_ref[0] = url
    if bool(load_prefs().get("pet_enabled", True)):
        # 延迟 1.2s 启动桌宠分层窗口，避开与主窗口 WebView2 首帧 GPU 渲染同时初始化导致的黑闪
        def _delayed_start_pet():
            if not _allow_window_close and bool(load_prefs().get("pet_enabled", True)):
                _start_desktop_pet(url)
        threading.Timer(1.2, _delayed_start_pet).start()
    threading.Thread(target=_traffic_collector_loop, daemon=True).start()
    threading.Timer(0.6, _auto_connect_on_boot).start()

    # 优先使用 pywebview (Edge WebView2) 作为独立原生桌面窗口，关闭时最小化到系统托盘
    global _webview_window
    webview_mod = None
    if _is_windows():
        try:
            import webview as _wv
            webview_mod = _wv
        except Exception:
            webview_mod = None

    try:
        if webview_mod is not None:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            init_bg = "#0c1316" if load_prefs().get("ui_theme") == "dark" else "#f4f8fa"
            win = webview_mod.create_window(
                APP_NAME,
                f"{url}/?frameless=1",
                width=1120,
                height=760,
                min_size=(860, 580),
                background_color=init_bg,
                frameless=True,
                easy_drag=False,
                resizable=True,
            )

            def _on_shown():
                threading.Timer(0.12, _apply_win11_rounded_corners).start()

            def _on_closing():
                if _allow_window_close:
                    return True
                try:
                    win.hide()
                except Exception:
                    pass
                return False

            try:
                win.events.shown += _on_shown
            except Exception:
                pass
            win.events.closing += _on_closing
            _webview_window = win
            _mark_window_launch()
            try:
                webview_mod.start(gui="edgechromium", icon=ico_path or None)
            except TypeError:
                webview_mod.start(gui="edgechromium")
        else:
            threading.Timer(0.4, lambda: open_desktop_window(url)).start()
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    except Exception as e:
        try:
            (CONFIG_DIR / "app_error.log").write_text(str(e), encoding="utf-8")
        except Exception:
            pass
    finally:
        _webview_window = None
        _stop_desktop_pet()
        _stop_tray_icon()
        _clear_running_web_port()
        _release_single_instance_mutex()
        _save_traffic_stats()
        set_sysproxy(False)
        stop_core()
        server.server_close()


if __name__ == "__main__":
    main()
