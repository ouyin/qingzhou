import ctypes
import math
import os
import random
import threading
import time
from ctypes import wintypes
from pathlib import Path

# ==============================================================================
# 轻舟桌面看板娘（桌宠）— 纯 Python 标准库 + Windows 原生 GDI+ 分层窗口
# 零第三方依赖 · 无任务栏图标 · 支持多风格立绘 / 动态缩放 / 呼吸动画 / 拖拽 / 气泡 / 右键菜单
# ==============================================================================

_pet_lock = threading.Lock()
_pet_hwnd = None
_pet_thread = None

# 固定足够大的透明画布：alpha=0 区域在 UpdateLayeredWindow 中天然鼠标穿透，
# 动态缩放桌宠尺寸（100~280px）时无需重建窗口或 DIB，丝滑零闪烁。
WIN_W = 300
WIN_H = 348
PET_SIZE_MIN = 100
PET_SIZE_MAX = 280
PET_SIZE_DEFAULT = 184

# PixelFormat32bppPARGB = 0x000E200B (premultiplied alpha, required for UpdateLayeredWindow)
PIXEL_FORMAT_32BPP_PARGB = 0x000E200B

CONNECTED_QUOTES = [
    "航线畅通中~",
    "轻舟全速护航！",
    "顺风顺水，冲浪愉快~",
    "我在盯着网速呢~",
]
SLEEP_QUOTES = [
    "休息中 zZz，双击叫醒我~",
    "还没启航哦，右键可一键连接~",
    "轻舟待命中，点我随时出发~",
    "zZz... 呼呼大睡中~",
]

STYLE_QUOTES = {
    "xianxia": {
        "conn": ["御剑乘风，灵脉畅通~", "仙途顺遂，道友请~", "云海无阻，全速御行~"],
        "sleep": ["打坐吐纳中，双击唤醒~", "灵舟停泊，右键一键启程~"],
    },
    "apocalypse": {
        "conn": ["荒原中继已上线！", "信号塔满格，链路稳固~", "安全信道护航中~"],
        "sleep": ["休眠节能中，双击重启~", "电台待机，右键建立连接~"],
    },
    "cyberpunk": {
        "conn": ["神经链路同步完成~", "赛博信道全速传输中！", "量子加密隧道已就绪~"],
        "sleep": ["系统待机中，双击唤醒~", "端口离线，右键一键接入~"],
    },
}

# (bg_argb, text_argb, border_argb)
STYLE_BUBBLE_PALETTES = {
    "anime": (0xEBFFFFFF, 0xFF15454B, 0xD820B2AA),
    "xianxia": (0xF0FCF7EA, 0xFF3E2D1A, 0xE0B8893A),
    "apocalypse": (0xF0FDF5E8, 0xFF5C2D12, 0xE0D97706),
    "cyberpunk": (0xEFF0F9FF, 0xFF0C4A6E, 0xE006B6D4),
    "minimal": (0xF2F8FAFC, 0xFF0F172A, 0xCC94A3B8),
}


def clamp_pet_size(val) -> int:
    try:
        n = int(round(float(val)))
    except Exception:
        n = PET_SIZE_DEFAULT
    return max(PET_SIZE_MIN, min(PET_SIZE_MAX, n))


def _fmt_speed(bps: float) -> str:
    b = float(bps or 0)
    if b < 1024:
        return f"{int(b)} B/s"
    if b < 1024 * 1024:
        return f"{b / 1024:.1f} KB/s"
    return f"{b / (1024 * 1024):.1f} MB/s"


def _sanitize_display_text(text: str) -> str:
    """移除 Windows GDI+ 字体无法渲染会变 □□ 豆腐块的国旗与彩色 Emoji，保留中英文与常用符号。"""
    s = str(text or "")
    out = []
    for ch in s:
        cp = ord(ch)
        # Regional Indicator Symbols (国旗 emoji 如 🇭🇰 🇯🇵 🇸🇬 🇺🇸 等)
        if 0x1F1E6 <= cp <= 0x1F1FF:
            continue
        # 其他补充平面 Emoji / 图标（GDI+ Microsoft YaHei UI 会显示为方框）
        if cp >= 0x1F000:
            continue
        # Variation Selectors / ZWJ / 零宽空格
        if cp in (0xFE0E, 0xFE0F, 0x200B, 0x200C, 0x200D):
            continue
        out.append(ch)
    # 合并多余空格
    return " ".join("".join(out).split()).strip()


def _shorten(text: str, max_len: int = 12) -> str:
    s = _sanitize_display_text(text)
    if len(s) <= max_len:
        return s
    return s[: max_len - 1] + "…"


def is_pet_running() -> bool:
    with _pet_lock:
        return _pet_hwnd is not None


def stop_pet():
    global _pet_hwnd
    if os.name != "nt":
        return
    with _pet_lock:
        hwnd = _pet_hwnd
    if hwnd:
        try:
            user32 = ctypes.windll.user32
            user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
            user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
        except Exception:
            pass


def start_pet(
    happy_png: Path,
    sleep_png: Path,
    get_state_cb,
    on_open_cb,
    on_toggle_conn_cb,
    on_scene_cb,
    on_hide_cb,
    on_quit_cb,
    load_pos_cb,
    save_pos_cb,
    pet_dir: Path = None,
    on_size_cb=None,
):
    """启动轻量桌面看板娘（已运行时直接返回）。"""
    global _pet_thread
    if os.name != "nt":
        return False
    with _pet_lock:
        if _pet_hwnd is not None:
            return True

    sprites_dir = pet_dir if pet_dir is not None else happy_png.parent

    def _run():
        global _pet_hwnd
        try:
            user32 = ctypes.windll.user32
            gdi32 = ctypes.windll.gdi32
            kernel32 = ctypes.windll.kernel32
            gdiplus = ctypes.windll.gdiplus
        except Exception:
            return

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

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [
                ("biSize", ctypes.c_uint32),
                ("biWidth", ctypes.c_int32),
                ("biHeight", ctypes.c_int32),
                ("biPlanes", ctypes.c_uint16),
                ("biBitCount", ctypes.c_uint16),
                ("biCompression", ctypes.c_uint32),
                ("biSizeImage", ctypes.c_uint32),
                ("biXPelsPerMeter", ctypes.c_int32),
                ("biYPelsPerMeter", ctypes.c_int32),
                ("biClrUsed", ctypes.c_uint32),
                ("biClrImportant", ctypes.c_uint32),
            ]

        class BITMAPINFO(ctypes.Structure):
            _fields_ = [
                ("bmiHeader", BITMAPINFOHEADER),
                ("bmiColors", ctypes.c_uint32 * 3),
            ]

        class BLENDFUNCTION(ctypes.Structure):
            _fields_ = [
                ("BlendOp", ctypes.c_ubyte),
                ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte),
                ("AlphaFormat", ctypes.c_ubyte),
            ]

        class GdiplusStartupInput(ctypes.Structure):
            _fields_ = [
                ("GdiplusVersion", ctypes.c_uint32),
                ("DebugEventCallback", ctypes.c_void_p),
                ("SuppressBackgroundThread", ctypes.c_int),
                ("SuppressExternalCodecs", ctypes.c_int),
            ]

        class RectF(ctypes.Structure):
            _fields_ = [
                ("X", ctypes.c_float),
                ("Y", ctypes.c_float),
                ("Width", ctypes.c_float),
                ("Height", ctypes.c_float),
            ]

        # Win32 API signatures (64-bit safe)
        user32.DefWindowProcW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
        user32.DefWindowProcW.restype = LRESULT
        user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
        user32.RegisterClassExW.restype = ctypes.c_uint16
        user32.UnregisterClassW.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p]
        user32.CreateWindowExW.argtypes = [
            ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        ]
        user32.CreateWindowExW.restype = ctypes.c_void_p
        user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.DestroyWindow.argtypes = [ctypes.c_void_p]
        user32.LoadCursorW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        user32.LoadCursorW.restype = ctypes.c_void_p
        user32.SetTimer.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint, ctypes.c_void_p]
        user32.SetTimer.restype = ctypes.c_size_t
        user32.KillTimer.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
        user32.SetCapture.argtypes = [ctypes.c_void_p]
        user32.SetCapture.restype = ctypes.c_void_p
        user32.ReleaseCapture.argtypes = []
        user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        user32.GetDC.argtypes = [ctypes.c_void_p]
        user32.GetDC.restype = ctypes.c_void_p
        user32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        user32.UpdateLayeredWindow.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(wintypes.POINT),
            ctypes.POINTER(wintypes.SIZE), ctypes.c_void_p, ctypes.POINTER(wintypes.POINT),
            ctypes.c_uint32, ctypes.POINTER(BLENDFUNCTION), ctypes.c_uint32,
        ]
        user32.UpdateLayeredWindow.restype = ctypes.c_int
        user32.CreatePopupMenu.restype = ctypes.c_void_p
        user32.AppendMenuW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_wchar_p]
        user32.TrackPopupMenu.argtypes = [
            ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
        ]
        user32.DestroyMenu.argtypes = [ctypes.c_void_p]
        user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
        user32.SystemParametersInfoW.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
        user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint]
        user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.PostQuitMessage.argtypes = [ctypes.c_int]

        gdi32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
        gdi32.CreateCompatibleDC.restype = ctypes.c_void_p
        gdi32.DeleteDC.argtypes = [ctypes.c_void_p]
        gdi32.CreateDIBSection.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(BITMAPINFO), ctypes.c_uint,
            ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, ctypes.c_uint,
        ]
        gdi32.CreateDIBSection.restype = ctypes.c_void_p
        gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        gdi32.SelectObject.restype = ctypes.c_void_p
        gdi32.DeleteObject.argtypes = [ctypes.c_void_p]

        kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
        kernel32.GetModuleHandleW.restype = ctypes.c_void_p

        # GDI+ API signatures
        gdiplus.GdiplusStartup.argtypes = [
            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(GdiplusStartupInput), ctypes.c_void_p
        ]
        gdiplus.GdiplusShutdown.argtypes = [ctypes.c_void_p]
        gdiplus.GdipCreateBitmapFromFile.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_void_p)]
        gdiplus.GdipCreateBitmapFromScan0.argtypes = [
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
        ]
        gdiplus.GdipDisposeImage.argtypes = [ctypes.c_void_p]
        gdiplus.GdipGetImageGraphicsContext.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        gdiplus.GdipDeleteGraphics.argtypes = [ctypes.c_void_p]
        gdiplus.GdipGraphicsClear.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        gdiplus.GdipSetSmoothingMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
        gdiplus.GdipSetInterpolationMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
        gdiplus.GdipSetTextRenderingHint.argtypes = [ctypes.c_void_p, ctypes.c_int]
        gdiplus.GdipDrawImageRectI.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int
        ]
        gdiplus.GdipCreatePath.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)]
        gdiplus.GdipDeletePath.argtypes = [ctypes.c_void_p]
        gdiplus.GdipAddPathArc.argtypes = [
            ctypes.c_void_p, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float,
            ctypes.c_float, ctypes.c_float,
        ]
        gdiplus.GdipClosePathFigure.argtypes = [ctypes.c_void_p]
        gdiplus.GdipCreateSolidFill.argtypes = [ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]
        gdiplus.GdipDeleteBrush.argtypes = [ctypes.c_void_p]
        gdiplus.GdipCreatePen1.argtypes = [ctypes.c_uint32, ctypes.c_float, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)]
        gdiplus.GdipDeletePen.argtypes = [ctypes.c_void_p]
        gdiplus.GdipFillPath.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        gdiplus.GdipDrawPath.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        gdiplus.GdipCreateFontFamilyFromName.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        gdiplus.GdipDeleteFontFamily.argtypes = [ctypes.c_void_p]
        gdiplus.GdipCreateFont.argtypes = [
            ctypes.c_void_p, ctypes.c_float, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)
        ]
        gdiplus.GdipDeleteFont.argtypes = [ctypes.c_void_p]
        gdiplus.GdipCreateStringFormat.argtypes = [ctypes.c_int, ctypes.c_uint16, ctypes.POINTER(ctypes.c_void_p)]
        gdiplus.GdipDeleteStringFormat.argtypes = [ctypes.c_void_p]
        gdiplus.GdipSetStringFormatAlign.argtypes = [ctypes.c_void_p, ctypes.c_int]
        gdiplus.GdipSetStringFormatLineAlign.argtypes = [ctypes.c_void_p, ctypes.c_int]
        gdiplus.GdipDrawString.argtypes = [
            ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int, ctypes.c_void_p,
            ctypes.POINTER(RectF), ctypes.c_void_p, ctypes.c_void_p,
        ]

        # Start GDI+
        gdip_token = ctypes.c_void_p()
        si = GdiplusStartupInput(1, None, 0, 0)
        if gdiplus.GdiplusStartup(ctypes.byref(gdip_token), ctypes.byref(si), None) != 0:
            return

        # Lazy cache of GpBitmap handles by file path
        loaded_bmps = {}

        def _load_bmp(path: Path):
            key = str(path)
            if key in loaded_bmps:
                return loaded_bmps[key]
            bmp = ctypes.c_void_p()
            if path.exists():
                gdiplus.GdipCreateBitmapFromFile(key, ctypes.byref(bmp))
            loaded_bmps[key] = bmp
            return bmp

        gp_default_happy = _load_bmp(happy_png)
        gp_default_sleep = _load_bmp(sleep_png)
        if not gp_default_happy.value and not gp_default_sleep.value:
            gdiplus.GdiplusShutdown(gdip_token)
            return
        # 启动时预加载所有主题桌宠立绘，避免切换主题时阻塞绘制线程
        for _s in ("xianxia", "apocalypse", "cyberpunk"):
            _load_bmp(sprites_dir / f"{_s}_happy.png")
            _load_bmp(sprites_dir / f"{_s}_sleep.png")

        def _get_sprite(style_name: str, connected: bool):
            s = style_name if style_name in ("xianxia", "apocalypse", "cyberpunk") else ""
            if s:
                cand_h = _load_bmp(sprites_dir / f"{s}_happy.png")
                cand_s = _load_bmp(sprites_dir / f"{s}_sleep.png")
                if connected:
                    if cand_h.value:
                        return cand_h
                else:
                    if cand_s.value:
                        return cand_s
                    if cand_h.value:
                        return cand_h
            if connected and gp_default_happy.value:
                return gp_default_happy
            if not connected and gp_default_sleep.value:
                return gp_default_sleep
            return gp_default_happy if gp_default_happy.value else gp_default_sleep

        # Pre-create reusable GDI+ drawing resources (bubble + font)
        font_family = ctypes.c_void_p()
        if gdiplus.GdipCreateFontFamilyFromName("Microsoft YaHei UI", None, ctypes.byref(font_family)) != 0:
            gdiplus.GdipCreateFontFamilyFromName("Microsoft YaHei", None, ctypes.byref(font_family))
        gp_font = ctypes.c_void_p()
        if font_family.value:
            gdiplus.GdipCreateFont(font_family, ctypes.c_float(13.0), 0, 2, ctypes.byref(gp_font))
        gp_strfmt = ctypes.c_void_p()
        gdiplus.GdipCreateStringFormat(0, 0, ctypes.byref(gp_strfmt))
        if gp_strfmt.value:
            gdiplus.GdipSetStringFormatAlign(gp_strfmt, 1)      # Center
            gdiplus.GdipSetStringFormatLineAlign(gp_strfmt, 1)  # Middle

        palette_res = {
            "style": None,
            "brush_bg": ctypes.c_void_p(),
            "brush_txt": ctypes.c_void_p(),
            "pen_border": ctypes.c_void_p(),
        }

        def _apply_bubble_palette(style_name: str):
            s = style_name if style_name in STYLE_BUBBLE_PALETTES else "anime"
            if palette_res["style"] == s and palette_res["brush_bg"].value:
                return
            if palette_res["brush_bg"].value:
                gdiplus.GdipDeleteBrush(palette_res["brush_bg"])
                palette_res["brush_bg"] = ctypes.c_void_p()
            if palette_res["brush_txt"].value:
                gdiplus.GdipDeleteBrush(palette_res["brush_txt"])
                palette_res["brush_txt"] = ctypes.c_void_p()
            if palette_res["pen_border"].value:
                gdiplus.GdipDeletePen(palette_res["pen_border"])
                palette_res["pen_border"] = ctypes.c_void_p()
            bg_c, txt_c, bd_c = STYLE_BUBBLE_PALETTES[s]
            gdiplus.GdipCreateSolidFill(bg_c, ctypes.byref(palette_res["brush_bg"]))
            gdiplus.GdipCreateSolidFill(txt_c, ctypes.byref(palette_res["brush_txt"]))
            gdiplus.GdipCreatePen1(bd_c, ctypes.c_float(1.6), 2, ctypes.byref(palette_res["pen_border"]))
            palette_res["style"] = s

        _apply_bubble_palette("anime")

        # Reusable 32-bit top-down DIB section + GDI+ canvas bitmap directly backed by DIB pixels
        screen_dc = user32.GetDC(None)
        mem_dc = gdi32.CreateCompatibleDC(screen_dc)
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = WIN_W
        bmi.bmiHeader.biHeight = -WIN_H  # top-down
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0  # BI_RGB
        bits_ptr = ctypes.c_void_p()
        hbmp = gdi32.CreateDIBSection(mem_dc, ctypes.byref(bmi), 0, ctypes.byref(bits_ptr), None, 0)
        old_bmp = gdi32.SelectObject(mem_dc, hbmp)

        canvas_bmp = ctypes.c_void_p()
        gdiplus.GdipCreateBitmapFromScan0(
            WIN_W, WIN_H, WIN_W * 4, PIXEL_FORMAT_32BPP_PARGB, bits_ptr, ctypes.byref(canvas_bmp)
        )
        gfx = ctypes.c_void_p()
        gdiplus.GdipGetImageGraphicsContext(canvas_bmp, ctypes.byref(gfx))
        gdiplus.GdipSetSmoothingMode(gfx, 4)         # AntiAlias
        gdiplus.GdipSetInterpolationMode(gfx, 7)     # HighQualityBicubic
        gdiplus.GdipSetTextRenderingHint(gfx, 3)     # AntiAliasGridFit

        def _get_work_area():
            rc = wintypes.RECT()
            if user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rc), 0):  # SPI_GETWORKAREA
                return rc.left, rc.top, rc.right, rc.bottom
            return 0, 0, 1920, 1040

        wl, wt, wr, wb = _get_work_area()
        saved_pos = None
        try:
            saved_pos = load_pos_cb()
        except Exception:
            pass
        if isinstance(saved_pos, (list, tuple)) and len(saved_pos) == 2:
            win_x = max(wl - 60, min(int(saved_pos[0]), wr - WIN_W + 60))
            win_y = max(wt - 40, min(int(saved_pos[1]), wb - WIN_H + 40))
        else:
            win_x = max(wl, wr - WIN_W - 12)
            win_y = max(wt, wb - WIN_H - 4)

        st = {
            "x": win_x,
            "y": win_y,
            "size": PET_SIZE_DEFAULT,
            "phase": 0.0,
            "tick": 0,
            "connected": False,
            "down": 0,
            "up": 0,
            "node": "",
            "scene": "daily",
            "style": "anime",
            "bubble_text": "轻舟看板娘就绪~ 双击打开主界面",
            "bubble_until": time.time() + 4.0,
            "dragging": False,
            "moved": False,
            "drag_cur_x": 0,
            "drag_cur_y": 0,
            "drag_win_x": 0,
            "drag_win_y": 0,
            "last_connected": None,
        }

        def _refresh_backend_state(announce_change: bool = True):
            try:
                info = get_state_cb() or {}
            except Exception:
                return
            conn = bool(info.get("connected"))
            st["connected"] = conn
            st["down"] = info.get("down", 0)
            st["up"] = info.get("up", 0)
            st["node"] = str(info.get("node") or "")
            st["scene"] = str(info.get("scene") or "daily")
            st["size"] = clamp_pet_size(info.get("size", st["size"]))
            new_style = str(info.get("style") or "anime")
            st["style"] = new_style
            _apply_bubble_palette(new_style)
            if announce_change and st["last_connected"] is not None and conn != st["last_connected"]:
                if conn:
                    node_s = f" · {_shorten(st['node'], 8)}" if st["node"] else ""
                    st["bubble_text"] = f"航线已连通{node_s}~"
                else:
                    st["bubble_text"] = "先歇一会儿，双击叫醒我~"
                st["bubble_until"] = time.time() + 3.8
            st["last_connected"] = conn

        _refresh_backend_state(announce_change=False)

        blend = BLENDFUNCTION(0, 0, 255, 1)  # AC_SRC_OVER, alpha=255, AC_SRC_ALPHA
        pt_src = wintypes.POINT(0, 0)
        sz_win = wintypes.SIZE(WIN_W, WIN_H)

        def _draw_rounded_bubble(text: str, top_y: float):
            bw, bh, r = 246.0, 42.0, 14.0
            bx = (WIN_W - bw) / 2.0
            by = max(4.0, top_y)
            path = ctypes.c_void_p()
            gdiplus.GdipCreatePath(0, ctypes.byref(path))
            d = r * 2.0
            gdiplus.GdipAddPathArc(path, bx, by, d, d, 180.0, 90.0)
            gdiplus.GdipAddPathArc(path, bx + bw - d, by, d, d, 270.0, 90.0)
            gdiplus.GdipAddPathArc(path, bx + bw - d, by + bh - d, d, d, 0.0, 90.0)
            gdiplus.GdipAddPathArc(path, bx, by + bh - d, d, d, 90.0, 90.0)
            gdiplus.GdipClosePathFigure(path)
            gdiplus.GdipFillPath(gfx, palette_res["brush_bg"], path)
            gdiplus.GdipDrawPath(gfx, palette_res["pen_border"], path)
            gdiplus.GdipDeletePath(path)

            if gp_font.value and gp_strfmt.value:
                clean_text = _sanitize_display_text(text)
                rect = RectF(bx + 8.0, by + 2.0, bw - 16.0, bh - 4.0)
                gdiplus.GdipDrawString(gfx, clean_text, -1, gp_font, ctypes.byref(rect), gp_strfmt, palette_res["brush_txt"])

        def _render(hwnd, force: bool = False):
            if not hwnd:
                return
            sz = st["size"]
            amp = 4.5 if st["connected"] else 2.2
            dy = int(round(math.sin(st["phase"]) * amp))
            vis_bubble = (
                _sanitize_display_text(st["bubble_text"])
                if (st["bubble_text"] and time.time() < st["bubble_until"])
                else ""
            )
            frame_key = (st["x"], st["y"], sz, dy, st["style"], st["connected"], vis_bubble)
            if not force and st.get("_last_frame_key") == frame_key:
                return
            st["_last_frame_key"] = frame_key

            gdiplus.GdipGraphicsClear(gfx, 0x00000000)

            pet_x = (WIN_W - sz) // 2
            pet_base_y = WIN_H - sz - 8
            sprite = _get_sprite(st["style"], st["connected"])
            if sprite and sprite.value:
                gdiplus.GdipDrawImageRectI(gfx, sprite, pet_x, pet_base_y + dy, sz, sz)

            if vis_bubble:
                _draw_rounded_bubble(vis_bubble, float(pet_base_y - 48))

            pt_dst = wintypes.POINT(st["x"], st["y"])
            user32.UpdateLayeredWindow(
                hwnd, screen_dc, ctypes.byref(pt_dst), ctypes.byref(sz_win),
                mem_dc, ctypes.byref(pt_src), 0, ctypes.byref(blend), 2,  # ULW_ALPHA = 2
            )

        # Constants
        WM_DESTROY = 0x0002
        WM_CLOSE = 0x0010
        WM_TIMER = 0x0113
        WM_LBUTTONDOWN = 0x0201
        WM_LBUTTONUP = 0x0202
        WM_LBUTTONDBLCLK = 0x0203
        WM_MOUSEMOVE = 0x0200
        WM_RBUTTONUP = 0x0205

        CS_DBLCLKS = 0x0008
        WS_POPUP = 0x80000000
        WS_EX_TOPMOST = 0x00000008
        WS_EX_TOOLWINDOW = 0x00000080
        WS_EX_LAYERED = 0x00080000

        MF_STRING = 0x0000
        MF_CHECKED = 0x0008
        MF_SEPARATOR = 0x0800
        TPM_RETURNCMD = 0x0100
        TPM_RIGHTBUTTON = 0x0002

        ID_OPEN = 2001
        ID_TOGGLE_CONN = 2002
        ID_SCENE_DAILY = 2003
        ID_SCENE_WORK = 2004
        ID_SCENE_SAVER = 2005
        ID_SIZE_S = 2011
        ID_SIZE_M = 2012
        ID_SIZE_L = 2013
        ID_HIDE = 2006
        ID_QUIT = 2007

        def _apply_size(new_sz: int):
            s = clamp_pet_size(new_sz)
            st["size"] = s
            st["bubble_text"] = f"已调整为 {s}px~"
            st["bubble_until"] = time.time() + 2.0
            if on_size_cb:
                threading.Thread(target=on_size_cb, args=(s,), daemon=True).start()

        def _show_context_menu(hwnd):
            _refresh_backend_state(announce_change=False)
            hmenu = user32.CreatePopupMenu()
            if not hmenu:
                return
            try:
                conn = st["connected"]
                sc = st["scene"]
                cur_sz = st["size"]
                user32.AppendMenuW(hmenu, MF_STRING, ID_OPEN, "打开轻舟主界面")
                user32.AppendMenuW(hmenu, MF_STRING, ID_TOGGLE_CONN, "断开连接" if conn else "一键连接")
                user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
                user32.AppendMenuW(hmenu, MF_STRING | (MF_CHECKED if sc == "daily" else 0), ID_SCENE_DAILY, "场景：日常冲浪")
                user32.AppendMenuW(hmenu, MF_STRING | (MF_CHECKED if sc == "work" else 0), ID_SCENE_WORK, "场景：AI / 办公专线")
                user32.AppendMenuW(hmenu, MF_STRING | (MF_CHECKED if sc == "saver" else 0), ID_SCENE_SAVER, "场景：极简省流")
                user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
                user32.AppendMenuW(hmenu, MF_STRING | (MF_CHECKED if cur_sz <= 145 else 0), ID_SIZE_S, "体型：小巧 (130px)")
                user32.AppendMenuW(hmenu, MF_STRING | (MF_CHECKED if 145 < cur_sz < 215 else 0), ID_SIZE_M, "体型：标准 (184px)")
                user32.AppendMenuW(hmenu, MF_STRING | (MF_CHECKED if cur_sz >= 215 else 0), ID_SIZE_L, "体型：大号 (240px)")
                user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
                user32.AppendMenuW(hmenu, MF_STRING, ID_HIDE, "隐藏桌宠（可在外观设置恢复）")
                user32.AppendMenuW(hmenu, MF_STRING, ID_QUIT, "安全退出轻舟")

                pt = wintypes.POINT()
                user32.GetCursorPos(ctypes.byref(pt))
                user32.SetForegroundWindow(hwnd)
                cmd = user32.TrackPopupMenu(hmenu, TPM_RETURNCMD | TPM_RIGHTBUTTON, pt.x, pt.y, 0, hwnd, None)
                if cmd == ID_OPEN:
                    st["bubble_text"] = "主界面来啦~"
                    st["bubble_until"] = time.time() + 2.2
                    threading.Thread(target=on_open_cb, daemon=True).start()
                elif cmd == ID_TOGGLE_CONN:
                    st["bubble_text"] = "正在断开..." if conn else "正在启航..."
                    st["bubble_until"] = time.time() + 2.5
                    threading.Thread(target=on_toggle_conn_cb, daemon=True).start()
                elif cmd == ID_SCENE_DAILY:
                    st["bubble_text"] = "切换到日常冲浪~"
                    st["bubble_until"] = time.time() + 2.5
                    threading.Thread(target=on_scene_cb, args=("daily",), daemon=True).start()
                elif cmd == ID_SCENE_WORK:
                    st["bubble_text"] = "切换到 AI / 办公专线~"
                    st["bubble_until"] = time.time() + 2.5
                    threading.Thread(target=on_scene_cb, args=("work",), daemon=True).start()
                elif cmd == ID_SCENE_SAVER:
                    st["bubble_text"] = "切换到极简省流~"
                    st["bubble_until"] = time.time() + 2.5
                    threading.Thread(target=on_scene_cb, args=("saver",), daemon=True).start()
                elif cmd == ID_SIZE_S:
                    _apply_size(130)
                elif cmd == ID_SIZE_M:
                    _apply_size(184)
                elif cmd == ID_SIZE_L:
                    _apply_size(240)
                elif cmd == ID_HIDE:
                    threading.Thread(target=on_hide_cb, daemon=True).start()
                elif cmd == ID_QUIT:
                    threading.Thread(target=on_quit_cb, daemon=True).start()
            finally:
                user32.DestroyMenu(hmenu)

        def _wnd_proc(hwnd, msg, wparam, lparam):
            if msg == WM_TIMER:
                st["tick"] += 1
                st["phase"] += 0.14 if st["connected"] else 0.08
                if st["phase"] > math.tau:
                    st["phase"] -= math.tau
                if st["tick"] % 12 == 0:  # ~0.8s 响应风格/尺寸/连接变化
                    _refresh_backend_state(announce_change=True)
                _render(hwnd)
                return 0

            if msg == WM_LBUTTONDOWN:
                pt = wintypes.POINT()
                user32.GetCursorPos(ctypes.byref(pt))
                st["dragging"] = True
                st["moved"] = False
                st["drag_cur_x"] = pt.x
                st["drag_cur_y"] = pt.y
                st["drag_win_x"] = st["x"]
                st["drag_win_y"] = st["y"]
                user32.SetCapture(hwnd)
                return 0

            if msg == WM_MOUSEMOVE:
                if st["dragging"]:
                    pt = wintypes.POINT()
                    user32.GetCursorPos(ctypes.byref(pt))
                    dx = pt.x - st["drag_cur_x"]
                    dy = pt.y - st["drag_cur_y"]
                    if abs(dx) > 4 or abs(dy) > 4:
                        st["moved"] = True
                    if st["moved"]:
                        wl2, wt2, wr2, wb2 = _get_work_area()
                        st["x"] = max(wl2 - 80, min(st["drag_win_x"] + dx, wr2 - WIN_W + 80))
                        st["y"] = max(wt2 - 80, min(st["drag_win_y"] + dy, wb2 - WIN_H + 80))
                        _render(hwnd)
                return 0

            if msg == WM_LBUTTONUP:
                if st["dragging"]:
                    st["dragging"] = False
                    user32.ReleaseCapture()
                    if st["moved"]:
                        try:
                            save_pos_cb(st["x"], st["y"])
                        except Exception:
                            pass
                    else:
                        _refresh_backend_state(announce_change=False)
                        sq = STYLE_QUOTES.get(st["style"])
                        conn_pool = sq["conn"] if sq else CONNECTED_QUOTES
                        sleep_pool = sq["sleep"] if sq else SLEEP_QUOTES
                        if st["connected"]:
                            spd = _fmt_speed(st["down"])
                            node_s = f" · {_shorten(st['node'], 8)}" if st["node"] else ""
                            if st["down"] > 512 * 1024:
                                st["bubble_text"] = f"{random.choice(conn_pool)} ↓ {spd}"
                            elif node_s:
                                st["bubble_text"] = f"↓ {spd}{node_s}"
                            else:
                                st["bubble_text"] = f"{random.choice(conn_pool)} ↓ {spd}"
                        else:
                            st["bubble_text"] = random.choice(sleep_pool)
                        st["bubble_until"] = time.time() + 4.0
                        _render(hwnd)
                return 0

            if msg == WM_LBUTTONDBLCLK:
                st["dragging"] = False
                user32.ReleaseCapture()
                st["bubble_text"] = "主界面来啦~"
                st["bubble_until"] = time.time() + 2.2
                _render(hwnd)
                threading.Thread(target=on_open_cb, daemon=True).start()
                return 0

            if msg == WM_RBUTTONUP:
                _show_context_menu(hwnd)
                return 0

            if msg == WM_CLOSE:
                user32.KillTimer(hwnd, 1)
                user32.DestroyWindow(hwnd)
                return 0

            if msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0

            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        wndproc_cb = WNDPROC(_wnd_proc)
        hinst = kernel32.GetModuleHandleW(None)
        cls_name = f"QingzhouPet_{os.getpid()}_{int(time.time() * 1000) % 100000}"

        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.style = CS_DBLCLKS
        wc.lpfnWndProc = wndproc_cb
        wc.hInstance = hinst
        wc.hCursor = user32.LoadCursorW(None, ctypes.c_void_p(32649))  # IDC_HAND
        wc.lpszClassName = cls_name
        user32.RegisterClassExW(ctypes.byref(wc))

        hwnd = user32.CreateWindowExW(
            WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW,
            cls_name,
            "轻舟看板娘",
            WS_POPUP,
            st["x"], st["y"], WIN_W, WIN_H,
            None, None, hinst, None,
        )
        if not hwnd:
            user32.UnregisterClassW(cls_name, hinst)
            gdiplus.GdiplusShutdown(gdip_token)
            return

        with _pet_lock:
            _pet_hwnd = hwnd

        _render(hwnd)
        user32.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE (不抢主窗口焦点)
        user32.SetTimer(hwnd, 1, 65, None)  # ~15fps 轻呼吸动画

        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            with _pet_lock:
                if _pet_hwnd == hwnd:
                    _pet_hwnd = None
            try:
                user32.UnregisterClassW(cls_name, hinst)
            except Exception:
                pass
            if gfx.value:
                gdiplus.GdipDeleteGraphics(gfx)
            if canvas_bmp.value:
                gdiplus.GdipDisposeImage(canvas_bmp)
            for bmp in loaded_bmps.values():
                if bmp and bmp.value:
                    gdiplus.GdipDisposeImage(bmp)
            if palette_res["brush_bg"].value:
                gdiplus.GdipDeleteBrush(palette_res["brush_bg"])
            if palette_res["brush_txt"].value:
                gdiplus.GdipDeleteBrush(palette_res["brush_txt"])
            if palette_res["pen_border"].value:
                gdiplus.GdipDeletePen(palette_res["pen_border"])
            if gp_font.value:
                gdiplus.GdipDeleteFont(gp_font)
            if font_family.value:
                gdiplus.GdipDeleteFontFamily(font_family)
            if gp_strfmt.value:
                gdiplus.GdipDeleteStringFormat(gp_strfmt)
            gdi32.SelectObject(mem_dc, old_bmp)
            gdi32.DeleteObject(hbmp)
            gdi32.DeleteDC(mem_dc)
            user32.ReleaseDC(None, screen_dc)
            gdiplus.GdiplusShutdown(gdip_token)

    _pet_thread = threading.Thread(target=_run, daemon=True)
    _pet_thread.start()
    return True
