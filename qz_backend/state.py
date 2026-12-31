import ctypes
import json
import os
import secrets
import socket
import sys
import threading
import time
import urllib.request
from pathlib import Path

# ==============================================================================
# 轻舟 — 全局常量、路径、共享运行时状态与持久化读写
# ==============================================================================
APP_NAME = "轻舟"
APP_VERSION = "1.5.5"
VALID_UI_STYLES = ("anime", "xianxia", "apocalypse", "cyberpunk", "spring", "minimal")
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
BASE_DIR = Path(sys.executable).resolve().parent if IS_FROZEN else Path(__file__).resolve().parent.parent
ENTRY_SCRIPT = BASE_DIR / "app.py"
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
SUBS_FILE = CONFIG_DIR / "subscriptions.json"
SUBS_DIR = CONFIG_DIR / "subs"
UPDATES_DIR = CONFIG_DIR / "updates"
TRAFFIC_FILE = CONFIG_DIR / "traffic_stats.json"
RULES_FILE = CONFIG_DIR / "custom_rules.json"
PREFS_FILE = CONFIG_DIR / "user_prefs.json"
LOG_FILE = CONFIG_DIR / "mihomo.log"
PID_FILE = CONFIG_DIR / "mihomo.pid"
CORE_STOP_FILE = CONFIG_DIR / "mihomo_stop.flag"
CORE_HELPER_SPEC_FILE = CONFIG_DIR / "mihomo_helper.json"
PORT_FILE = CONFIG_DIR / "web_port.txt"
WINDOW_LAUNCH_FILE = CONFIG_DIR / "window_launch.ts"

UI_FILE = RES_DIR / "ui" / "index.html"
UI_CSS_FILE = RES_DIR / "ui" / "styles.css"
UI_JS_FILE = RES_DIR / "ui" / "app.js"
THEMES_MANIFEST_FILE = RES_DIR / "ui" / "themes" / "themes.json"
USER_THEMES_DIR = CONFIG_DIR / "themes"
USER_PET_DIR = CONFIG_DIR / "pet"
ICON_FILE = RES_DIR / "ui" / "qingzhou.ico"
PET_HAPPY_FILE = RES_DIR / "ui" / "pet" / "pet_happy.png"
PET_SLEEP_FILE = RES_DIR / "ui" / "pet" / "pet_sleep.png"

_themes_manifest_cache: tuple[tuple[float, float], dict] = ((0.0, 0.0), {})


def _read_manifest_file(path: Path) -> dict:
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def load_themes_manifest() -> dict:
    """读取并按 mtime 缓存主题清单，自动合并外部 config/themes/themes.json，新增节气/节日主题无需改代码或重新打包。"""
    global _themes_manifest_cache
    user_mf_file = USER_THEMES_DIR / "themes.json"
    mt_builtin = THEMES_MANIFEST_FILE.stat().st_mtime if THEMES_MANIFEST_FILE.exists() else 0.0
    mt_user = user_mf_file.stat().st_mtime if user_mf_file.exists() else 0.0
    sig = (mt_builtin, mt_user)
    if _themes_manifest_cache[0] == sig and _themes_manifest_cache[1]:
        return _themes_manifest_cache[1]

    base = _read_manifest_file(THEMES_MANIFEST_FILE)
    ext = _read_manifest_file(user_mf_file)

    cats_map: dict[str, dict] = {}
    for src in (base, ext):
        for c in (src.get("categories") or []):
            if isinstance(c, dict) and c.get("id"):
                cid = str(c["id"]).strip().lower()
                cats_map[cid] = {**cats_map.get(cid, {}), **c, "id": cid}

    themes_map: dict[str, dict] = {}
    for src in (base, ext):
        for t in (src.get("themes") or []):
            if isinstance(t, dict) and t.get("id"):
                tid = str(t["id"]).strip().lower()
                if all(ch.isalnum() or ch in "_-" for ch in tid):
                    prev = themes_map.get(tid, {})
                    merged = {**prev, **t, "id": tid}
                    if isinstance(prev.get("pet_quotes"), dict) and isinstance(t.get("pet_quotes"), dict):
                        merged["pet_quotes"] = {**prev["pet_quotes"], **t["pet_quotes"]}
                    themes_map[tid] = merged

    if themes_map:
        result = {
            "categories": list(cats_map.values()) or [
                {"id": "all", "label": "全部"},
                {"id": "classic", "label": "经典风格"},
                {"id": "festival", "label": "传统节日"},
                {"id": "solar", "label": "二十四节气"},
            ],
            "themes": list(themes_map.values()),
        }
        _themes_manifest_cache = (sig, result)
        return result

    return {
        "categories": [{"id": "all", "label": "全部"}, {"id": "classic", "label": "经典风格"}],
        "themes": [{"id": s, "name": s, "subtitle": "", "category": "classic", "has_bg": s != "minimal"} for s in VALID_UI_STYLES],
    }


def get_valid_ui_styles() -> tuple[str, ...]:
    mf = load_themes_manifest()
    ids = [str(t.get("id") or "").strip().lower() for t in (mf.get("themes") or []) if t.get("id")]
    return tuple(ids) if ids else VALID_UI_STYLES


def match_seasonal_theme_id(month_day: str) -> str:
    """按 MM-DD 匹配当前生效的节日或节气主题 ID（支持跨年区间如 12-28~02-18）。"""
    mf = load_themes_manifest()
    for t in (mf.get("themes") or []):
        dr = t.get("date_range")
        if isinstance(dr, list) and len(dr) == 2:
            start_md, end_md = str(dr[0]), str(dr[1])
            if start_md <= end_md:
                if start_md <= month_day <= end_md:
                    return str(t.get("id") or "")
            else:
                if month_day >= start_md or month_day <= end_md:
                    return str(t.get("id") or "")
    return ""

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

# ---- 共享运行时可变状态 ----
_lan_ip_cache = ("127.0.0.1", 0.0)
_custom_rules_count = None
_prefs_lock = threading.Lock()
_prefs_cache: dict | None = None
_instance_mutex = None

core_proc = None
core_elevated = False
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
    "node_delay": 0,
    "pet_event": "",
    "pet_event_ts": 0.0,
    "last_heal": None,
}
last_save_ts = 0.0

webview_window = None
webview_maximized = False
allow_window_close = False
tray_hwnd = None
pet_url_ref = [""]


def _is_windows() -> bool:
    return sys.platform == "win32"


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
