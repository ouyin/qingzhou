import atexit
import ctypes
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime

try:
    import pet as desktop_pet
except Exception:
    desktop_pet = None

from . import core_sys as cs
from . import icons
from . import state as st
from . import subs_rules as sr

# ==============================================================================
# 轻舟 — 桌面窗口控制（pywebview/Edge）、三态系统托盘、桌宠桥接与优雅退出
# ==============================================================================
_open_window_lock = threading.Lock()
_last_window_launch_ts = 0.0
_ctrl_handler_ref = None
_exit_hooks_registered = False


def _mark_window_launch() -> None:
    global _last_window_launch_ts
    now = time.time()
    _last_window_launch_ts = now
    try:
        st.WINDOW_LAUNCH_FILE.parent.mkdir(parents=True, exist_ok=True)
        st.WINDOW_LAUNCH_FILE.write_text(f"{now:.3f}", encoding="utf-8")
    except Exception:
        pass


def _is_recent_window_launch(cooldown_sec: float = 4.0) -> bool:
    now = time.time()
    if now - _last_window_launch_ts < cooldown_sec:
        return True
    try:
        if st.WINDOW_LAUNCH_FILE.exists():
            ts = float(st.WINDOW_LAUNCH_FILE.read_text(encoding="utf-8").strip())
            if 0 <= now - ts < cooldown_sec:
                return True
    except Exception:
        pass
    return False


def _focus_existing_window() -> bool:
    if not st._is_windows():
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
                title == st.APP_NAME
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


def _find_webview_hwnd() -> int:
    if not st._is_windows():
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
    if not st._is_windows():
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
    win = st.webview_window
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
        return {"ok": True, "maximized": st.webview_maximized}
    if act == "toggle_max":
        hwnd = _find_webview_hwnd()
        is_max = st.webview_maximized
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
            st.webview_maximized = False
        else:
            try:
                win.maximize()
            except Exception:
                if hwnd:
                    ctypes.windll.user32.ShowWindow(ctypes.c_void_p(hwnd), 3)
            st.webview_maximized = True
        return {"ok": True, "maximized": st.webview_maximized}
    if act == "close":
        try:
            win.hide()
        except Exception:
            pass
        return {"ok": True, "hidden": True}
    return {"ok": False, "error": "不支持的窗口动作"}


def _show_webview_window() -> bool:
    win = st.webview_window
    if win is None:
        return False
    try:
        win.show()
    except Exception:
        pass
    if not st.webview_maximized:
        try:
            win.restore()
        except Exception:
            pass
    _focus_existing_window()
    return True


def _request_existing_focus(port: int) -> bool:
    try:
        req = urllib.request.Request("http://" + f"{st.WEB_HOST}:{port}/api/focus", method="GET")
        with st.DIRECT_OPENER.open(req, timeout=0.8) as resp:
            return resp.status == 200
    except Exception:
        return False


def _is_existing_qingzhou(port: int) -> bool:
    try:
        req = urllib.request.Request("http://" + f"{st.WEB_HOST}:{port}/api/status")
        with st.DIRECT_OPENER.open(req, timeout=0.45) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            return data.get("app") == st.APP_NAME or "core_running" in data
    except Exception:
        return False


def open_desktop_window(url: str):
    if st.webview_window is not None:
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
    if st._is_windows():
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


def _stop_tray_icon():
    if not st._is_windows() or not st.tray_hwnd:
        return
    try:
        hwnd = st.tray_hwnd
        st.tray_hwnd = None
        ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
    except Exception:
        pass


def _start_tray_icon(url: str):
    """纯标准库 Win32 系统托盘图标，支持双击打开界面、快捷开关连接/系统代理与安全退出。"""
    if not st._is_windows():
        return

    def _run():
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
                sp_on = bool(cs.get_sysproxy_status().get("enabled"))
                core_on = cs.is_core_running()
                with st.stats_lock:
                    down = st.live_state.get("down", 0)
                    up = st.live_state.get("up", 0)
                    cur_node = _clean_label(st.live_state.get("current_node", ""))
                    tun_on = bool(st.live_state.get("tun_enabled", False))
                if core_on and tun_on:
                    ikey = "tun"
                    node_part = f"\n节点：{cur_node[:22]}" if cur_node else ""
                    tip = f"{st.APP_NAME} · TUN全局网卡已连接{node_part}\n↓ {_fmt_spd_short(down)}  ↑ {_fmt_spd_short(up)}"
                elif core_on and sp_on:
                    ikey = "proxy"
                    node_part = f"\n节点：{cur_node[:22]}" if cur_node else ""
                    tip = f"{st.APP_NAME} · 系统代理已连接{node_part}\n↓ {_fmt_spd_short(down)}  ↑ {_fmt_spd_short(up)}"
                elif core_on:
                    ikey = "off"
                    tip = f"{st.APP_NAME} · 内核运行中（系统代理未开）\n双击打开控制台"
                else:
                    ikey = "off"
                    tip = f"{st.APP_NAME} v{st.APP_VERSION} · 未连接\n双击打开主界面，右键快捷菜单"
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
                    sp_on = bool(cs.get_sysproxy_status().get("enabled"))
                    api_ok = cs.is_api_online()
                    running = cs.is_core_running() or api_ok
                    has_cfg = st.CONFIG_FILE.exists()
                    pet_on = bool(desktop_pet and desktop_pet.is_pet_running())
                    prefs = st.load_prefs()
                    fav_set = set(prefs.get("fav_nodes") or [])
                    with st.stats_lock:
                        down = st.live_state.get("down", 0)
                        cur_node = _clean_label(st.live_state.get("current_node", ""))
                        cur_mode = st.live_state.get("mode", "rule")
                        cur_scene = st.live_state.get("scene", "daily")
                        tun_on = bool(st.live_state.get("tun_enabled", False))

                    connected = running and (sp_on or tun_on)
                    if connected:
                        hdr = f"● 已连接{(' · ' + cur_node[:16]) if cur_node else ''} · ↓ {_fmt_spd_short(down)}"
                    elif running:
                        hdr = "◐ 内核就绪 · 未开系统代理"
                    else:
                        hdr = f"○ 未连接 · {st.APP_NAME} v{st.APP_VERSION}"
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
                            pdata = cs.mihomo_request("GET", "/proxies", timeout=1.0)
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
                    p_port = st.get_proxy_port()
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
                                cs.set_sysproxy(False)
                                try:
                                    cs.set_tun(False)
                                except Exception:
                                    pass
                                cs.stop_core()
                            elif not st.CONFIG_FILE.exists():
                                open_desktop_window(url)
                            else:
                                cs.set_sysproxy(False)
                                r = cs.start_core()
                                if r.get("ok"):
                                    sr.enforce_pinned_hk_node(force_hk=False)
                                    cs.set_sysproxy(True)

                        threading.Thread(target=_toggle_conn, daemon=True).start()
                    elif cmd == ID_TOGGLE_SYSPROXY:
                        threading.Thread(target=cs.set_sysproxy, args=(not sp_on,), daemon=True).start()
                    elif cmd == ID_TOGGLE_PET:
                        threading.Thread(target=set_pet_enabled, args=(not pet_on,), daemon=True).start()
                    elif cmd == ID_COPY_PS_PROXY:
                        pa = st.get_proxy_addr()
                        hp = "http" + "://" + pa
                        sp = "socks5" + "://" + pa
                        ps_cmd = f'$env:HTTP_PROXY="{hp}"; $env:HTTPS_PROXY="{hp}"; $env:ALL_PROXY="{sp}"'
                        _copy_clipboard_text(ps_cmd)
                    elif cmd in (ID_MODE_RULE, ID_MODE_GLOBAL, ID_MODE_DIRECT):
                        target_m = {ID_MODE_RULE: "rule", ID_MODE_GLOBAL: "global", ID_MODE_DIRECT: "direct"}[cmd]

                        def _sw_mode():
                            try:
                                cs.mihomo_request("PATCH", "/configs", {"mode": target_m}, timeout=3)
                                with st.stats_lock:
                                    st.live_state["mode"] = target_m
                            except Exception:
                                pass

                        threading.Thread(target=_sw_mode, daemon=True).start()
                    elif cmd in (ID_SCENE_DAILY, ID_SCENE_WORK, ID_SCENE_SAVER):
                        target_sc = {ID_SCENE_DAILY: "daily", ID_SCENE_WORK: "work", ID_SCENE_SAVER: "saver"}[cmd]
                        threading.Thread(target=sr.apply_scene, args=(target_sc,), daemon=True).start()
                    elif ID_NODE_BASE <= cmd < ID_NODE_BASE + len(node_candidates) and primary_group:
                        chosen_node = node_candidates[cmd - ID_NODE_BASE]

                        def _sw_node():
                            try:
                                safe_g = urllib.parse.quote(primary_group, safe="")
                                cs.mihomo_request("PUT", f"/proxies/{safe_g}", {"name": chosen_node}, timeout=3)
                                with st.stats_lock:
                                    st.live_state["current_node"] = chosen_node
                                if chosen_node not in ("自动选择", "故障转移"):
                                    pf = st.load_prefs()
                                    if pf.get("lock_ip", True):
                                        pf["pinned_node"] = chosen_node
                                        st.save_prefs(pf)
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
                        cs.set_sysproxy(False)
                    except Exception:
                        pass
                    return 1
                if msg == WM_ENDSESSION:
                    if wparam:
                        try:
                            cs.set_sysproxy(False)
                            st._save_traffic_stats()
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

            hwnd = user32.CreateWindowExW(0, cls_name, st.APP_NAME, 0, 0, 0, 0, 0, None, None, hinst, None)
            if not hwnd:
                return
            st.tray_hwnd = hwnd

            cx = user32.GetSystemMetrics(49) or 16
            cy = user32.GetSystemMetrics(50) or 16

            def _load_hicon(p_str: str):
                hi = user32.LoadImageW(None, p_str, 1, cx, cy, 0x00000010)
                if not hi:
                    hi = user32.LoadImageW(None, p_str, 1, 0, 0, 0x00000010 | 0x00000040)
                return hi

            hicon_base = None
            try:
                hicon_base = _load_hicon(str(icons.ensure_xidu_icon()))
            except Exception:
                pass
            if not hicon_base:
                hicon_base = user32.LoadIconW(None, ctypes.c_void_p(32512))
            for sk in ("off", "proxy", "tun"):
                try:
                    tray_icons[sk] = _load_hicon(str(icons.ensure_tray_status_icon(sk))) or hicon_base
                except Exception:
                    tray_icons[sk] = hicon_base

            nid = NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
            nid.hWnd = hwnd
            nid.uID = 1
            nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
            nid.uCallbackMessage = WM_TRAY
            nid.hIcon = tray_icons.get("off") or hicon_base
            nid.szTip = f"{st.APP_NAME} v{st.APP_VERSION}（双击打开，右键菜单）"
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


def _pet_get_state() -> dict:
    with st.stats_lock:
        down = st.live_state.get("down", 0)
        up = st.live_state.get("up", 0)
        scene = st.live_state.get("scene", "daily")
        cur_node = st.live_state.get("current_node", "")
        node_delay = int(st.live_state.get("node_delay") or 0)
        pet_event = str(st.live_state.get("pet_event") or "")
        pet_event_ts = float(st.live_state.get("pet_event_ts") or 0.0)
    prefs = st.load_prefs()
    return {
        "connected": bool(cs.is_core_running() or cs.is_api_online()),
        "down": down,
        "up": up,
        "node": cur_node or prefs.get("pinned_node", ""),
        "delay": node_delay,
        "scene": scene,
        "style": prefs.get("ui_style", "anime"),
        "theme": prefs.get("ui_theme", "light"),
        "size": int(prefs.get("pet_size", 184)),
        "capsule": bool(prefs.get("pet_capsule", True)),
        "alert": sr._get_pet_quota_alert(),
        "pet_event": pet_event,
        "pet_event_ts": pet_event_ts,
    }


def _pet_toggle_conn():
    url = st.pet_url_ref[0] or ("http://" + f"{st.WEB_HOST}:{st.WEB_PORT}")
    if cs.is_core_running() or cs.is_api_online():
        cs.set_sysproxy(False)
        cs.stop_core()
    elif not st.CONFIG_FILE.exists():
        open_desktop_window(url)
    else:
        cs.set_sysproxy(False)
        r = cs.start_core()
        if r.get("ok"):
            sr.enforce_pinned_hk_node(force_hk=False)
            cs.set_sysproxy(True)


def _pet_load_pos():
    prefs = st.load_prefs()
    pos = prefs.get("pet_pos")
    if isinstance(pos, list) and len(pos) == 2:
        return pos
    return None


def _pet_save_pos(x: int, y: int):
    prefs = st.load_prefs()
    prefs["pet_pos"] = [int(x), int(y)]
    st.save_prefs(prefs)


def _start_desktop_pet(url: str = ""):
    if url:
        st.pet_url_ref[0] = url
    if not desktop_pet or os.name != "nt":
        return False
    target_url = st.pet_url_ref[0] or ("http://" + f"{st.WEB_HOST}:{st.WEB_PORT}")
    return desktop_pet.start_pet(
        happy_png=st.PET_HAPPY_FILE,
        sleep_png=st.PET_SLEEP_FILE,
        get_state_cb=_pet_get_state,
        on_open_cb=lambda: open_desktop_window(target_url),
        on_toggle_conn_cb=_pet_toggle_conn,
        on_scene_cb=lambda sc: sr.apply_scene(sc),
        on_hide_cb=lambda: set_pet_enabled(False),
        on_quit_cb=shutdown_all,
        load_pos_cb=_pet_load_pos,
        save_pos_cb=_pet_save_pos,
        pet_dir=st.RES_DIR / "ui" / "pet",
        on_size_cb=set_pet_size,
        user_pet_dir=st.USER_PET_DIR,
        themes_manifest_files=(st.THEMES_MANIFEST_FILE, st.USER_THEMES_DIR / "themes.json"),
    )


def _stop_desktop_pet():
    if desktop_pet:
        try:
            desktop_pet.stop_pet()
        except Exception:
            pass


def set_pet_enabled(enable: bool) -> dict:
    prefs = st.load_prefs()
    val = bool(enable)
    prefs["pet_enabled"] = val
    st.save_prefs(prefs)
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
    prefs = st.load_prefs()
    prefs["pet_size"] = n
    st.save_prefs(prefs)
    return {"ok": True, "pet_size": n}


def set_ui_style(style: str) -> dict:
    s = str(style or "anime").strip().lower()
    if s not in st.get_valid_ui_styles():
        s = "anime"
    prefs = st.load_prefs()
    prefs["ui_style"] = s
    st.save_prefs(prefs)
    return {"ok": True, "ui_style": s}


def set_auto_season_theme(enable: bool) -> dict:
    prefs = st.load_prefs()
    prefs["auto_season_theme"] = bool(enable)
    applied = ""
    if enable:
        md = datetime.now().strftime("%m-%d")
        matched = st.match_seasonal_theme_id(md)
        if matched:
            prefs["ui_style"] = matched
            applied = matched
    st.save_prefs(prefs)
    return {"ok": True, "auto_season_theme": bool(enable), "applied_style": applied}


def set_pet_capsule(enable: bool) -> dict:
    prefs = st.load_prefs()
    prefs["pet_capsule"] = bool(enable)
    st.save_prefs(prefs)
    return {"ok": True, "pet_capsule": bool(enable)}


def set_ui_theme(theme: str) -> dict:
    t = "dark" if str(theme or "light").strip().lower() == "dark" else "light"
    prefs = st.load_prefs()
    prefs["ui_theme"] = t
    st.save_prefs(prefs)
    return {"ok": True, "ui_theme": t}


def shutdown_all():
    st.allow_window_close = True
    _stop_desktop_pet()
    _stop_tray_icon()
    st._clear_running_web_port()
    st._release_single_instance_mutex()
    st._save_traffic_stats()
    cs.set_sysproxy(False)
    cs.stop_core()
    if st.webview_window is not None:
        try:
            st.webview_window.destroy()
        except Exception:
            pass
    if st.server_ref:
        threading.Thread(target=st.server_ref.shutdown, daemon=True).start()


def _register_primary_exit_hooks() -> None:
    """仅在获取单实例主服务后注册退出与系统关机/注销钩子，确保异常终止或关机时清理系统代理而不误关主实例代理。"""
    global _ctrl_handler_ref, _exit_hooks_registered
    if _exit_hooks_registered:
        return
    _exit_hooks_registered = True

    def _safe_cleanup():
        try:
            cs.set_sysproxy(False)
        except Exception:
            pass

    atexit.register(_safe_cleanup)
    if st._is_windows():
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
