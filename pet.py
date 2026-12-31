import ctypes
import datetime
import json
import math
import os
import random
import threading
import time
from ctypes import wintypes
from pathlib import Path


def _hex_to_argb(val, default_alpha: int = 0xFF):
    """将 #RRGGBB / #AARRGGBB 或整数转换为 GDI+ ARGB 颜色值。"""
    if isinstance(val, int):
        return val & 0xFFFFFFFF
    if not isinstance(val, str):
        return None
    s = val.strip().lstrip("#")
    try:
        if len(s) == 6:
            return ((default_alpha & 0xFF) << 24) | int(s, 16)
        if len(s) == 8:
            return int(s, 16) & 0xFFFFFFFF
    except ValueError:
        return None
    return None

# ==============================================================================
# 轻舟桌面看板娘（桌宠）— 纯 Python 标准库 + Windows 原生 GDI+ 分层窗口
# 零第三方依赖 · 无任务栏图标 · 支持多风格立绘 / 果冻Q弹物理 / 爱心与zZz粒子 /
# 摸头与连戳彩蛋 / 屏幕贴边探头 / 时段问候 / 自适应小尾巴气泡 / 右键快捷菜单
# ==============================================================================

_pet_lock = threading.Lock()
_pet_hwnd = None
_pet_thread = None

# 固定足够大的透明画布：alpha=0 区域在 UpdateLayeredWindow 中天然鼠标穿透，
# 动态缩放桌宠尺寸（100~280px）及贴边滑出动画时无需重建窗口或 DIB，丝滑零闪烁。
WIN_W = 308
WIN_H = 360
PET_SIZE_MIN = 100
PET_SIZE_MAX = 280
PET_SIZE_DEFAULT = 184

# PixelFormat32bppPARGB = 0x000E200B (premultiplied alpha, required for UpdateLayeredWindow)
PIXEL_FORMAT_32BPP_PARGB = 0x000E200B

CONNECTED_QUOTES = [
    "航线畅通中~",
    "轻舟全速护航！",
    "顺风顺水，冲浪愉快~",
    "我在认真盯着网速呢~",
]
SLEEP_QUOTES = [
    "休息中 zZz，双击叫醒我~",
    "还没启航哦，右键可一键连接~",
    "轻舟待命中，点我随时出发~",
    "zZz... 呼呼小憩中~",
]
HEADPAT_QUOTES = [
    "唔~ 再摸头要长不高啦~",
    "嘿嘿，今天也陪你一起冲浪~",
    "好暖和呀，干劲满满！",
    "蹭蹭~ 航线交给我放心吧~",
]
POKE_QUOTES = [
    "戳我干嘛呀，我在值班呢~",
    "诶？发现一只好奇的船长~",
    "轻点戳嘛，痒痒的~",
]
DIZZY_QUOTES = [
    "别戳啦~ 小船要晃晕啦 @_@",
    "呜哇~ 晕船了晕船了~",
    "投降投降！再戳要翻船啦~",
]
ROAM_START_QUOTES = [
    "坐太久啦，出去飘一圈~",
    "起飞！巡视一下桌面领地~",
    "咻—— 换个角落晒太阳去~",
    "无聊啦，在屏幕上溜达一会儿~",
    "轻舟巡航模式启动！",
]
ROAM_END_QUOTES = [
    "着陆成功！这里视野不错~",
    "呼~ 逛完一圈，继续值班！",
    "嘿咻~ 新据点占领完毕~",
    "飘累啦，先在这儿歇会儿~",
]
ROAM_PAUSE_QUOTES = [
    "这边有什么好玩的呀？",
    "东张西望中...",
    "发现一个新角落！",
    "瞅瞅你在忙啥呢~",
    "嘿嘿，继续往前逛~",
    "这里风景不错，再往前看看~",
]

STYLE_QUOTES = {
    "xianxia": {
        "conn": ["御剑乘风，灵脉畅通~", "仙途顺遂，道友请~", "云海无阻，全速御行~"],
        "sleep": ["打坐吐纳中，双击唤醒~", "灵舟停泊，右键一键启程~"],
        "pat": ["道友轻抚，灵气都充盈了几分~", "嘿嘿，御剑路上幸得道友相伴~", "仙风拂顶，心情大好~"],
        "poke": ["道友何故戳我护体灵光~", "莫闹莫闹，正掐诀护航呢~"],
        "dizzy": ["道友手下留情，飞剑要歪啦 @_@", "灵台晃晕啦，快扶我一把~"],
        "roam_start": ["御剑巡山去也~", "乘风破浪，换处灵穴吐纳~", "云游片刻，去去就回~"],
        "roam_end": ["御剑落定，此地灵气甚佳~", "巡游归来，继续为道友护法~"],
    },
    "apocalypse": {
        "conn": ["荒原中继已上线！", "信号塔满格，链路稳固~", "安全信道护航中~"],
        "sleep": ["休眠节能中，双击重启~", "电台待机，右键建立连接~"],
        "pat": ["废土风大，摸摸头真让人安心~", "补给满格！随时为你守夜~", "嘿嘿，信号都变甜啦~"],
        "poke": ["报告指挥官，装备一切正常！", "别戳天线呀，会串台的~"],
        "dizzy": ["警报！陀螺仪被戳晕啦 @_@", "呜哇~ 雷达天旋地转中~"],
        "roam_start": ["例行桌面巡逻，出发！", "换个制高点架信号塔~", "侦察模式启动，溜达一圈~"],
        "roam_end": ["新哨点已就位，视野极佳~", "巡逻完毕，一切安全！"],
    },
    "cyberpunk": {
        "conn": ["神经链路同步完成~", "赛博信道全速传输中！", "量子加密隧道已就绪~"],
        "sleep": ["系统待机中，双击唤醒~", "端口离线，右键一键接入~"],
        "pat": ["检测到摸头指令，多巴胺模块 +99~", "好感度缓存已刷新~", "核心温度微升，运行超愉快~"],
        "poke": ["触觉传感器响应正常~", "嘿，别乱按全息投影呀~"],
        "dizzy": ["警告：高频戳击导致萌度过载 @_@", "视觉陀螺仪校准失败~"],
        "roam_start": ["启动全息漫游协议~", "反重力推进器点火，飘一会儿~", "桌面巡航中，扫描像素点~"],
        "roam_end": ["坐标锁定，悬停待命~", "漫游任务完成，继续值守~"],
    },
    "spring": {
        "conn": ["新年顺风顺水，轻舟全速护航！", "灯火长明，万事胜意，冲浪愉快~", "福气满格，航线一路畅通！"],
        "sleep": ["抱着福袋小憩中，双击叫醒我~", "新春休整中，右键一键启航~"],
        "pat": ["新年快乐！摸摸头沾沾福气呀~", "恭喜发财，红包拿来~ 嘿嘿 ♪", "福气 +99！新的一年也要一起冲浪~"],
        "poke": ["诶呀，别戳我的小红灯笼嘛~", "福气都在口袋里装满啦，不信你再戳~"],
        "dizzy": ["呜哇~ 灯笼都要晃掉啦 @_@", "慢点慢点，团子头转晕啦~"],
        "roam_start": ["提着小灯笼逛庙会去咯~", "出去放烟花转一圈~", "新春巡游开始，给桌面送福气！"],
        "roam_end": ["逛完庙会回来啦，继续为你守岁~", "福气派送完毕，回来值班咯~"],
    },
}

# 日间清透琉璃色板 (bg_argb, text_argb, border_argb, particle_heart_argb, particle_star_argb)
STYLE_BUBBLE_PALETTES = {
    "anime": (0xF2FFFFFF, 0xFF134046, 0xE020B2AA, 0xFFFF6B9D, 0xFF2DD4BF),
    "xianxia": (0xF4FCF7EA, 0xFF3E2D1A, 0xE5B8893A, 0xFFF472B6, 0xFFEAB308),
    "apocalypse": (0xF4FDF5E8, 0xFF5C2D12, 0xE5D97706, 0xFFFB7185, 0xFFF59E0B),
    "cyberpunk": (0xF2F0F9FF, 0xFF0C4A6E, 0xE506B6D4, 0xFFE879F9, 0xFF22D3EE),
    "spring": (0xF5FFF5EE, 0xFF5C1514, 0xE8DC2626, 0xFFEF4444, 0xFFF59E0B),
    "minimal": (0xF5F8FAFC, 0xFF0F172A, 0xD894A3B8, 0xFFFB7185, 0xFF38BDF8),
}

# 夜间暗黑琉璃色板：深色黑曜石半透底 + 柔和莹白字 + 主题霓虹琉璃描边
STYLE_DARK_BUBBLE_PALETTES = {
    "anime": (0xEE0F1B1E, 0xFFE6FAFC, 0xEC2DD4BF, 0xFFFF7AA8, 0xFF5EEAD4),
    "xianxia": (0xEE1A1611, 0xFFF7EBD2, 0xECD9A441, 0xFFF472B6, 0xFFFCD34D),
    "apocalypse": (0xEE1E1612, 0xFFFCEAD9, 0xECF97316, 0xFFFB7185, 0xFFFBBF24),
    "cyberpunk": (0xEE0B1322, 0xFFE2F3FF, 0xF022D3EE, 0xFFE879F9, 0xFF38BDF8),
    "spring": (0xEE240D0E, 0xFFFEF2E8, 0xF0F59E0B, 0xFFF87171, 0xFFFBBF24),
    "minimal": (0xEE111827, 0xFFF1F5F9, 0xDC64748B, 0xFFFB7185, 0xFF7DD3FC),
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
        if 0x1F1E6 <= cp <= 0x1F1FF:
            continue
        if cp >= 0x1F000:
            continue
        if cp in (0xFE0E, 0xFE0F, 0x200B, 0x200C, 0x200D):
            continue
        out.append(ch)
    return " ".join("".join(out).split()).strip()


def _shorten(text: str, max_len: int = 12) -> str:
    s = _sanitize_display_text(text)
    if len(s) <= max_len:
        return s
    return s[: max_len - 1] + "…"


WATER_REMINDER_QUOTES = [
    "♥ 坐满 45 分钟啦，喝口温水、眺望下远处吧~",
    "✦ 起来活动一下肩颈，顺手补杯水哦~",
    "♥ 水分补给时间到！站起来伸个大懒腰吧~",
    "✦ 屏幕看久啦，眨眨眼喝口水再继续~",
]

SEASONAL_FALLBACK_GREETINGS = [
    ("12-31", "12-31", ["岁末跨年愉快呀~ 轻舟陪你迎接崭新的一年！"]),
    ("01-01", "01-03", ["元旦快乐呀~ 新年第一天，轻舟陪你一路顺风！"]),
    ("02-03", "02-05", ["立春啦~ 万物复苏，轻舟伴你开启顺畅新季！"]),
    ("04-04", "04-06", ["清明时节细雨绵绵，出门记得带伞哦~"]),
    ("05-01", "05-05", ["小长假愉快~ 轻舟随时为你护航！"]),
    ("06-21", "06-22", ["夏至日长，记得多喝水防暑降温哦~"]),
    ("08-07", "08-09", ["立秋微凉，记得添衣贴秋膘呀~"]),
    ("09-22", "09-24", ["秋分昼夜平分，愿你顺心惬意每一天~"]),
    ("10-01", "10-07", ["国庆假期快乐！畅游网络交给我吧~"]),
    ("12-21", "12-23", ["冬至安康呀~ 今天记得吃热腾腾的饺子或汤圆哦~"]),
]


def _match_md_range(md: str, start_md: str, end_md: str) -> bool:
    if start_md <= end_md:
        return start_md <= md <= end_md
    return md >= start_md or md <= end_md


def _time_greeting() -> str:
    h = datetime.datetime.now().hour
    if 5 <= h < 11:
        return "早安呀~ 轻舟陪你开启顺畅的一天~"
    if 11 <= h < 14:
        return "午安~ 忙完记得按时吃午饭哦~"
    if 14 <= h < 18:
        return "下午好~ 我在桌面角落随时待命~"
    if 18 <= h < 23:
        return "晚上好呀~ 轻松冲浪交给我吧~"
    return "夜深啦，冲浪也别熬太晚哦~"


def _with_alpha(argb: int, alpha_scale: float) -> int:
    base_a = (argb >> 24) & 0xFF
    a = max(0, min(255, int(round(base_a * max(0.0, min(1.0, alpha_scale))))))
    return (a << 24) | (argb & 0x00FFFFFF)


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
    user_pet_dir: Path = None,
    themes_manifest_files=None,
):
    """启动轻量桌面看板娘（已运行时直接返回）。"""
    global _pet_thread
    if os.name != "nt":
        return False
    with _pet_lock:
        if _pet_hwnd is not None:
            return True

    sprites_dir = pet_dir if pet_dir is not None else happy_png.parent
    manifest_paths = [Path(p) for p in (themes_manifest_files or []) if p]
    if not manifest_paths:
        manifest_paths = [sprites_dir.parent / "themes" / "themes.json"]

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
        user32.GetKeyState.argtypes = [ctypes.c_int]
        user32.GetKeyState.restype = ctypes.c_short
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
        gdiplus.GdipTranslateWorldTransform.argtypes = [ctypes.c_void_p, ctypes.c_float, ctypes.c_float, ctypes.c_int]
        gdiplus.GdipRotateWorldTransform.argtypes = [ctypes.c_void_p, ctypes.c_float, ctypes.c_int]
        gdiplus.GdipScaleWorldTransform.argtypes = [ctypes.c_void_p, ctypes.c_float, ctypes.c_float, ctypes.c_int]
        gdiplus.GdipResetWorldTransform.argtypes = [ctypes.c_void_p]
        gdiplus.GdipDrawImageRectI.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int
        ]
        gdiplus.GdipCreatePath.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)]
        gdiplus.GdipDeletePath.argtypes = [ctypes.c_void_p]
        gdiplus.GdipAddPathArc.argtypes = [
            ctypes.c_void_p, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float,
            ctypes.c_float, ctypes.c_float,
        ]
        gdiplus.GdipAddPathLine.argtypes = [
            ctypes.c_void_p, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float
        ]
        gdiplus.GdipAddPathBezier.argtypes = [
            ctypes.c_void_p,
            ctypes.c_float, ctypes.c_float,
            ctypes.c_float, ctypes.c_float,
            ctypes.c_float, ctypes.c_float,
            ctypes.c_float, ctypes.c_float,
        ]
        gdiplus.GdipClosePathFigure.argtypes = [ctypes.c_void_p]
        gdiplus.GdipCreateSolidFill.argtypes = [ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]
        gdiplus.GdipDeleteBrush.argtypes = [ctypes.c_void_p]
        gdiplus.GdipCreatePen1.argtypes = [ctypes.c_uint32, ctypes.c_float, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)]
        gdiplus.GdipDeletePen.argtypes = [ctypes.c_void_p]
        gdiplus.GdipFillPath.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        gdiplus.GdipDrawPath.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        gdiplus.GdipFillEllipse.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float
        ]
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
        gdiplus.GdipMeasureString.argtypes = [
            ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int, ctypes.c_void_p,
            ctypes.POINTER(RectF), ctypes.c_void_p, ctypes.POINTER(RectF),
            ctypes.c_void_p, ctypes.c_void_p,
        ]
        gdiplus.GdipDrawString.argtypes = [
            ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int, ctypes.c_void_p,
            ctypes.POINTER(RectF), ctypes.c_void_p, ctypes.c_void_p,
        ]

        # Start GDI+
        gdip_token = ctypes.c_void_p()
        si = GdiplusStartupInput(1, None, 0, 0)
        if gdiplus.GdiplusStartup(ctypes.byref(gdip_token), ctypes.byref(si), None) != 0:
            return

        loaded_bmps = {}

        def _load_bmp(path: Path):
            key = str(path)
            if key in loaded_bmps:
                return loaded_bmps[key]
            bmp = ctypes.c_void_p()
            if path.exists():
                gdiplus.GdipCreateBitmapFromFile(str(path), ctypes.byref(bmp))
            loaded_bmps[key] = bmp
            return bmp

        gp_default_happy = _load_bmp(happy_png)
        gp_default_sleep = _load_bmp(sleep_png)
        if not gp_default_happy.value and not gp_default_sleep.value:
            gdiplus.GdiplusShutdown(gdip_token)
            return

        _MAX_CACHED_STYLES = 4
        _style_lru: list[str] = []
        _manifest_cache = {"sig": None, "themes": {}}

        def _get_manifest_theme_map():
            sig = tuple(p.stat().st_mtime if p and p.exists() else 0.0 for p in manifest_paths)
            if _manifest_cache["sig"] == sig:
                return _manifest_cache["themes"], sig
            merged = {}
            for p in manifest_paths:
                try:
                    if not p or not p.exists():
                        continue
                    data = json.loads(p.read_text(encoding="utf-8"))
                    if not isinstance(data, dict):
                        continue
                    for t in (data.get("themes") or []):
                        if isinstance(t, dict) and t.get("id"):
                            tid = str(t["id"]).strip().lower()
                            prev = merged.get(tid, {})
                            item = {**prev, **t, "id": tid}
                            if isinstance(prev.get("pet_quotes"), dict) and isinstance(t.get("pet_quotes"), dict):
                                item["pet_quotes"] = {**prev["pet_quotes"], **t["pet_quotes"]}
                            merged[tid] = item
                except Exception:
                    pass
            _manifest_cache["sig"] = sig
            _manifest_cache["themes"] = merged
            return merged, sig

        def _get_style_quotes(style_name: str) -> dict:
            s = str(style_name or "").strip().lower()
            base = dict(STYLE_QUOTES.get(s) or {})
            tmap, _ = _get_manifest_theme_map()
            extra = (tmap.get(s) or {}).get("pet_quotes")
            if isinstance(extra, dict):
                for k, v in extra.items():
                    if isinstance(v, list) and v:
                        base[k] = [str(x) for x in v if x]
            return base

        def _parse_manifest_palette(raw, is_dark: bool):
            if isinstance(raw, dict):
                raw = [raw.get("bg"), raw.get("txt"), raw.get("border"), raw.get("heart"), raw.get("star")]
            if not isinstance(raw, (list, tuple)) or len(raw) < 5:
                return None
            default_alphas = (0xF2 if is_dark else 0xF5, 0xFF, 0xF0, 0xFF, 0xFF)
            parsed = []
            for val, da in zip(raw[:5], default_alphas):
                c = _hex_to_argb(val, da)
                if c is None:
                    return None
                parsed.append(c)
            return tuple(parsed)

        def _evict_old_sprites():
            while len(_style_lru) > _MAX_CACHED_STYLES:
                old_s = _style_lru.pop(0)
                dirs = [d for d in (user_pet_dir, sprites_dir) if d is not None]
                for d in dirs:
                    for suf in ("_happy.png", "_sleep.png"):
                        k = str(d / f"{old_s}{suf}")
                        bmp = loaded_bmps.pop(k, None)
                        if bmp and bmp.value:
                            try:
                                gdiplus.GdipDisposeImage(bmp)
                            except Exception:
                                pass

        def _load_style_bmp(style_id: str, suffix: str):
            if user_pet_dir is not None:
                ext_p = user_pet_dir / f"{style_id}{suffix}"
                if ext_p.exists():
                    b = _load_bmp(ext_p)
                    if b.value:
                        return b
            return _load_bmp(sprites_dir / f"{style_id}{suffix}")

        def _get_sprite(style_name: str, connected: bool):
            s = str(style_name or "").strip().lower()
            if s and s not in ("anime", "minimal") and all(c.isalnum() or c in "_-" for c in s):
                if s in _style_lru:
                    _style_lru.remove(s)
                _style_lru.append(s)
                _evict_old_sprites()
                cand_h = _load_style_bmp(s, "_happy.png")
                cand_s = _load_style_bmp(s, "_sleep.png")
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

        # Pre-create reusable GDI+ drawing resources (bubble + particle fonts)
        font_family = ctypes.c_void_p()
        if gdiplus.GdipCreateFontFamilyFromName("Microsoft YaHei UI", None, ctypes.byref(font_family)) != 0:
            gdiplus.GdipCreateFontFamilyFromName("Microsoft YaHei", None, ctypes.byref(font_family))
        gp_font = ctypes.c_void_p()
        gp_zzz_font = ctypes.c_void_p()
        gp_cap_font = ctypes.c_void_p()
        if font_family.value:
            gdiplus.GdipCreateFont(font_family, ctypes.c_float(12.8), 0, 2, ctypes.byref(gp_font))
            gdiplus.GdipCreateFont(font_family, ctypes.c_float(14.5), 1, 2, ctypes.byref(gp_zzz_font))  # Bold
            gdiplus.GdipCreateFont(font_family, ctypes.c_float(10.5), 1, 2, ctypes.byref(gp_cap_font))  # Capsule Bold
        gp_strfmt = ctypes.c_void_p()
        gdiplus.GdipCreateStringFormat(0, 0, ctypes.byref(gp_strfmt))
        if gp_strfmt.value:
            gdiplus.GdipSetStringFormatAlign(gp_strfmt, 1)      # Center
            gdiplus.GdipSetStringFormatLineAlign(gp_strfmt, 1)  # Middle

        palette_res = {
            "style": None,
            "theme": None,
            "mf_sig": None,
            "brush_bg": ctypes.c_void_p(),
            "brush_txt": ctypes.c_void_p(),
            "pen_border": ctypes.c_void_p(),
            "pen_glow": ctypes.c_void_p(),
            "heart_argb": 0xFFFF6B9D,
            "star_argb": 0xFF2DD4BF,
            "txt_argb": 0xFF134046,
        }

        def _apply_bubble_palette(style_name: str, theme_name: str = "light"):
            s_raw = str(style_name or "anime").strip().lower() or "anime"
            t = "dark" if theme_name == "dark" else "light"
            tmap, mf_sig = _get_manifest_theme_map()
            if (
                palette_res["style"] == s_raw
                and palette_res["theme"] == t
                and palette_res["mf_sig"] == mf_sig
                and palette_res["brush_bg"].value
            ):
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
            if palette_res["pen_glow"].value:
                gdiplus.GdipDeletePen(palette_res["pen_glow"])
                palette_res["pen_glow"] = ctypes.c_void_p()
            t_meta = tmap.get(s_raw) or {}
            mf_pal = _parse_manifest_palette(
                t_meta.get("pet_palette_dark" if t == "dark" else "pet_palette_light"),
                is_dark=(t == "dark"),
            )
            if mf_pal is not None:
                bg_c, txt_c, bd_c, heart_c, star_c = mf_pal
            else:
                table = STYLE_DARK_BUBBLE_PALETTES if t == "dark" else STYLE_BUBBLE_PALETTES
                fb_s = s_raw if s_raw in table else "anime"
                bg_c, txt_c, bd_c, heart_c, star_c = table[fb_s]
            gdiplus.GdipCreateSolidFill(bg_c, ctypes.byref(palette_res["brush_bg"]))
            gdiplus.GdipCreateSolidFill(txt_c, ctypes.byref(palette_res["brush_txt"]))
            gdiplus.GdipCreatePen1(bd_c, ctypes.c_float(1.55), 2, ctypes.byref(palette_res["pen_border"]))
            glow_c = ((0x3A if t == "dark" else 0x1E) << 24) | (bd_c & 0x00FFFFFF)
            gdiplus.GdipCreatePen1(glow_c, ctypes.c_float(3.6), 2, ctypes.byref(palette_res["pen_glow"]))
            palette_res["heart_argb"] = heart_c
            palette_res["star_argb"] = star_c
            palette_res["txt_argb"] = txt_c
            palette_res["style"] = s_raw
            palette_res["theme"] = t
            palette_res["mf_sig"] = mf_sig

        _apply_bubble_palette("anime", "light")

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
            win_x = max(wl - 90, min(int(saved_pos[0]), wr - WIN_W + 90))
            win_y = max(wt - 40, min(int(saved_pos[1]), wb - WIN_H + 40))
        else:
            win_x = max(wl, wr - WIN_W - 12)
            win_y = max(wt, wb - WIN_H - 4)

        def _initial_greeting() -> tuple[str, float]:
            """优先读取 themes.json 中当日节气/节日主题的专属 greeting，其次内置节气彩蛋，最后回落时段问候。"""
            md = datetime.datetime.now().strftime("%m-%d")
            tmap, _ = _get_manifest_theme_map()
            for t in tmap.values():
                dr = t.get("date_range")
                if isinstance(dr, list) and len(dr) == 2 and _match_md_range(md, str(dr[0]), str(dr[1])):
                    g = t.get("greeting")
                    if isinstance(g, list) and g:
                        return str(random.choice([x for x in g if x]) or _time_greeting()), 5.6
                    if isinstance(g, str) and g.strip():
                        return g.strip(), 5.6
            for s_md, e_md, g_pool in SEASONAL_FALLBACK_GREETINGS:
                if _match_md_range(md, s_md, e_md):
                    return random.choice(g_pool), 5.6
            return _time_greeting(), 4.2

        _init_msg, _init_dur = _initial_greeting()

        st = {
            "x": win_x,
            "y": win_y,
            "size": float(PET_SIZE_DEFAULT),
            "target_size": float(PET_SIZE_DEFAULT),
            "size_lock_until": 0.0,
            "size_save_due": 0.0,
            "last_frame_ts": time.time(),
            "phase": 0.0,
            "tick": 0,
            "connected": False,
            "down": 0,
            "up": 0,
            "node": "",
            "delay": 0,
            "scene": "daily",
            "style": "anime",
            "theme": "light",
            "capsule_enabled": True,
            "pomo_mode": "",
            "pomo_end": 0.0,
            "pomo_done_count": 0,
            "water_enabled": False,
            "next_water_ts": 0.0,
            "last_pet_event_ts": 0.0,
            "rub_last_x": None,
            "rub_last_dir": 0,
            "rub_flips": [],
            "last_rub_pat_ts": 0.0,
            "bubble_text": _init_msg,
            "bubble_until": time.time() + _init_dur,
            "dragging": False,
            "moved": False,
            "drag_announced": False,
            "drag_cur_x": 0,
            "drag_cur_y": 0,
            "drag_win_x": 0,
            "drag_win_y": 0,
            "last_connected": None,
            # 果冻 Q 弹形变与悬停反馈
            "bounce_start": 0.0,
            "bounce_amp": 0.0,
            "hovered": False,
            # 贴边探头（Edge Peek）
            "edge_peek_enabled": True,
            "dock_side": "",       # "", "left", "right"
            "peek_offset": 0.0,    # 当前实际水平探头偏移 px
            # 自主屏幕漫游（全屏多点溜达，像真宠物一样）
            "roam_enabled": True,
            "roaming": False,
            "roam_mode": "full_tour",  # full_tour 全屏大巡游 / floor_stroll 贴底散步 / playful_dash 撒欢乱窜
            "roam_leg_style": "glide",
            "roam_seg_dist": 300.0,
            "roam_waypoints": [],
            "roam_pause_until": 0.0,
            "roam_pause_looked": False,
            "roam_seg_start": (float(win_x), float(win_y)),
            "roam_seg_ctrl": (float(win_x), float(win_y)),
            "roam_seg_end": (float(win_x), float(win_y)),
            "roam_seg_t0": 0.0,
            "roam_seg_dur": 3.0,
            "roam_tilt": 0.0,
            "roam_hop_y": 0.0,
            "roam_hop_phase": 0.0,
            "facing": 1,               # 1 朝右 / -1 朝左
            "roam_ignore_hover_until": 0.0,
            "next_roam_ts": time.time() + random.uniform(6.0, 10.0),
            # 生动小动作状态机
            "act_kind": "",
            "act_t0": 0.0,
            "act_dur": 0.0,
            "next_act_ts": time.time() + random.uniform(7.5, 13.0),
            # 连戳计数 & 主动喝彩冷却
            "poke_times": [],
            "last_speed_cheer_ts": 0.0,
            "shown_alerts": {},
            "last_hour_greet": datetime.datetime.now().hour,
            # 动态粒子列表
            "particles": [],
        }

        def _detect_dock_side(wx: int, sz: int) -> str:
            if not st["edge_peek_enabled"]:
                return ""
            wl2, _wt2, wr2, _wb2 = _get_work_area()
            pet_left_screen = wx + (WIN_W - sz) // 2
            pet_right_screen = pet_left_screen + sz
            if pet_left_screen <= wl2 + 22:
                return "left"
            if pet_right_screen >= wr2 - 22:
                return "right"
            return ""

        def _snap_to_dock_edge():
            sz = int(round(st["size"]))
            side = _detect_dock_side(int(round(st["x"])), sz)
            st["dock_side"] = side
            if not side:
                return
            wl2, _wt2, wr2, _wb2 = _get_work_area()
            margin = (WIN_W - sz) // 2
            if side == "left":
                st["x"] = int(wl2 - margin + 2)
            elif side == "right":
                st["x"] = int(wr2 - WIN_W + margin - 2)

        def _trigger_bounce(amp: float = 0.13):
            st["bounce_start"] = time.time()
            st["bounce_amp"] = amp

        def _spawn_particles(kind: str, count: int = 4):
            sz = st["size"]
            cx = WIN_W / 2.0 + st["peek_offset"] * 0.6
            top_y = float(WIN_H - sz - 6)
            for i in range(count):
                if len(st["particles"]) >= 20:
                    break
                if kind == "heart":
                    st["particles"].append({
                        "kind": "heart" if i % 3 != 2 else "star",
                        "x": cx + random.uniform(-sz * 0.34, sz * 0.34),
                        "y": top_y + random.uniform(4.0, sz * 0.32),
                        "vx": random.uniform(-0.55, 0.55),
                        "vy": random.uniform(-1.55, -0.95),
                        "size": random.uniform(10.0, 14.5),
                        "color": palette_res["heart_argb"] if i % 3 != 2 else palette_res["star_argb"],
                        "age": 0,
                        "max_age": random.randint(22, 32),
                        "seed": random.uniform(0.0, math.tau),
                    })
                elif kind == "star":
                    st["particles"].append({
                        "kind": "star",
                        "x": cx + random.uniform(-sz * 0.38, sz * 0.38),
                        "y": top_y + random.uniform(6.0, sz * 0.48),
                        "vx": random.uniform(-0.8, 0.8),
                        "vy": random.uniform(-1.65, -0.9),
                        "size": random.uniform(9.5, 13.5),
                        "color": palette_res["star_argb"] if i % 2 == 0 else palette_res["heart_argb"],
                        "age": 0,
                        "max_age": random.randint(20, 30),
                        "seed": random.uniform(0.0, math.tau),
                    })
                elif kind == "zzz":
                    st["particles"].append({
                        "kind": "zzz",
                        "label": "Z" if random.random() > 0.45 else "z",
                        "x": cx + sz * 0.22 + random.uniform(-6.0, 8.0),
                        "y": top_y + sz * 0.16,
                        "vx": random.uniform(0.28, 0.52),
                        "vy": random.uniform(-0.82, -0.55),
                        "size": 14.0,
                        "color": palette_res["txt_argb"],
                        "age": 0,
                        "max_age": 38,
                        "seed": random.uniform(0.0, math.tau),
                    })
                elif kind == "note":
                    st["particles"].append({
                        "kind": "note",
                        "label": "♪" if random.random() > 0.35 else "♫",
                        "x": cx + random.uniform(-sz * 0.34, sz * 0.34),
                        "y": top_y + random.uniform(2.0, sz * 0.28),
                        "vx": random.uniform(-0.65, 0.65),
                        "vy": random.uniform(-1.45, -0.85),
                        "size": 14.0,
                        "color": palette_res["star_argb"] if i % 2 == 0 else palette_res["heart_argb"],
                        "age": 0,
                        "max_age": 30,
                        "seed": random.uniform(0.0, math.tau),
                    })

        # 后台守护线程异步拉取后端状态，避免在 Win32 UI 线程同步请求导致右键菜单或动画卡顿
        _bg_info_box = {"info": None}
        _bg_stop_ev = threading.Event()

        def _bg_state_poller():
            while not _bg_stop_ev.is_set():
                try:
                    info = get_state_cb() or {}
                    if isinstance(info, dict):
                        _bg_info_box["info"] = info
                except Exception:
                    pass
                _bg_stop_ev.wait(0.85)

        threading.Thread(target=_bg_state_poller, daemon=True).start()

        def _refresh_backend_state(announce_change: bool = True):
            info = _bg_info_box["info"]
            if not info:
                return
            conn = bool(info.get("connected"))
            st["connected"] = conn
            st["down"] = float(info.get("down", 0) or 0)
            st["up"] = float(info.get("up", 0) or 0)
            st["node"] = str(info.get("node") or "")
            st["delay"] = int(info.get("delay") or 0)
            st["scene"] = str(info.get("scene") or "daily")
            if "capsule" in info and st["tick"] < 30:
                st["capsule_enabled"] = bool(info.get("capsule"))
            new_sz = clamp_pet_size(info.get("size", st["target_size"]))
            if time.time() >= st["size_lock_until"] and abs(float(new_sz) - st["target_size"]) > 0.5:
                st["target_size"] = float(new_sz)
            new_style = str(info.get("style") or "anime")
            new_theme = "dark" if str(info.get("theme") or "light") == "dark" else "light"
            prev_theme = st.get("theme")
            st["style"] = new_style
            st["theme"] = new_theme
            _apply_bubble_palette(new_style, new_theme)
            if announce_change and prev_theme and prev_theme != new_theme:
                st["bubble_text"] = "夜琉璃护眼模式已同步~" if new_theme == "dark" else "日间明亮模式已同步~"
                st["bubble_until"] = time.time() + 2.6
                _trigger_bounce(0.09)

            now = time.time()
            pet_ev = str(info.get("pet_event") or "").strip()
            pet_ev_ts = float(info.get("pet_event_ts") or 0.0)
            if pet_ev and pet_ev_ts > st["last_pet_event_ts"]:
                st["last_pet_event_ts"] = pet_ev_ts
                st["bubble_text"] = pet_ev
                st["bubble_until"] = now + 4.8
                _trigger_bounce(0.16)
                _spawn_particles("star", 5)
            elif announce_change and st["last_connected"] is not None and conn != st["last_connected"]:
                if conn:
                    node_s = f" · {_shorten(st['node'], 8)}" if st["node"] else ""
                    st["bubble_text"] = f"航线已连通{node_s}~"
                    _trigger_bounce(0.14)
                    _spawn_particles("star", 4)
                else:
                    st["bubble_text"] = "先歇一会儿，双击叫醒我~"
                    _trigger_bounce(0.08)
                st["bubble_until"] = now + 3.8
            elif conn and st["down"] >= 5.0 * 1024 * 1024 and (now - st["last_speed_cheer_ts"]) > 65.0:
                st["last_speed_cheer_ts"] = now
                if now >= st["bubble_until"]:
                    st["bubble_text"] = f"全速冲刺中~ ↓ {_fmt_speed(st['down'])}"
                    st["bubble_until"] = now + 3.6
                    _spawn_particles("star", 4)
                    if not st["roaming"] and not st["dragging"] and st["roam_enabled"]:
                        _trigger_action("joy_hops", announce=False)

            alert_msg = str(info.get("alert") or "").strip()
            if alert_msg and now >= st["bubble_until"]:
                prev_alert_ts = st["shown_alerts"].get(alert_msg, 0.0)
                if (now - prev_alert_ts) > 1800.0:
                    st["shown_alerts"][alert_msg] = now
                    st["bubble_text"] = alert_msg
                    st["bubble_until"] = now + 4.8
                    _trigger_bounce(0.13)
                    _spawn_particles("heart", 3)

            # 整点时段陪伴轻问候（仅在气泡空闲且跨入关键时段时触发一次）
            cur_h = datetime.datetime.now().hour
            if cur_h != st["last_hour_greet"]:
                st["last_hour_greet"] = cur_h
                if cur_h in (8, 12, 18, 23, 0) and now >= st["bubble_until"]:
                    st["bubble_text"] = _time_greeting()
                    st["bubble_until"] = now + 4.0

            st["last_connected"] = conn

        _refresh_backend_state(announce_change=False)
        st["dock_side"] = _detect_dock_side(st["x"], st["size"])
        if st["dock_side"]:
            _snap_to_dock_edge()

        blend = BLENDFUNCTION(0, 0, 255, 1)  # AC_SRC_OVER, alpha=255, AC_SRC_ALPHA
        pt_src = wintypes.POINT(0, 0)
        sz_win = wintypes.SIZE(WIN_W, WIN_H)

        def _draw_heart(cx: float, cy: float, size: float, argb: int):
            br = ctypes.c_void_p()
            if gdiplus.GdipCreateSolidFill(argb, ctypes.byref(br)) != 0 or not br.value:
                return
            path = ctypes.c_void_p()
            gdiplus.GdipCreatePath(0, ctypes.byref(path))
            s = size * 0.5
            gdiplus.GdipAddPathBezier(
                path,
                cx, cy + s * 0.85,
                cx - s * 1.25, cy + s * 0.05,
                cx - s * 0.95, cy - s * 0.95,
                cx, cy - s * 0.32,
            )
            gdiplus.GdipAddPathBezier(
                path,
                cx, cy - s * 0.32,
                cx + s * 0.95, cy - s * 0.95,
                cx + s * 1.25, cy + s * 0.05,
                cx, cy + s * 0.85,
            )
            gdiplus.GdipClosePathFigure(path)
            gdiplus.GdipFillPath(gfx, br, path)
            gdiplus.GdipDeletePath(path)
            gdiplus.GdipDeleteBrush(br)

        def _draw_sparkle_star(cx: float, cy: float, size: float, argb: int):
            br = ctypes.c_void_p()
            if gdiplus.GdipCreateSolidFill(argb, ctypes.byref(br)) != 0 or not br.value:
                return
            path = ctypes.c_void_p()
            gdiplus.GdipCreatePath(0, ctypes.byref(path))
            r_out = size * 0.55
            r_in = size * 0.19
            pts = [
                (cx, cy - r_out),
                (cx + r_in, cy - r_in),
                (cx + r_out, cy),
                (cx + r_in, cy + r_in),
                (cx, cy + r_out),
                (cx - r_in, cy + r_in),
                (cx - r_out, cy),
                (cx - r_in, cy - r_in),
            ]
            for idx in range(len(pts)):
                x1, y1 = pts[idx]
                x2, y2 = pts[(idx + 1) % len(pts)]
                gdiplus.GdipAddPathLine(path, x1, y1, x2, y2)
            gdiplus.GdipClosePathFigure(path)
            gdiplus.GdipFillPath(gfx, br, path)
            gdiplus.GdipDeletePath(path)
            gdiplus.GdipDeleteBrush(br)

        def _draw_particles():
            for p in st["particles"]:
                t = p["age"] / max(1, p["max_age"])
                alpha_k = (1.0 - t) if t > 0.25 else (t / 0.25)
                col = _with_alpha(p["color"], alpha_k * 0.94)
                kind = p["kind"]
                if kind == "heart":
                    _draw_heart(p["x"], p["y"], p["size"] * (0.85 + 0.25 * (1.0 - t)), col)
                elif kind == "star":
                    _draw_sparkle_star(p["x"], p["y"], p["size"] * (0.8 + 0.3 * math.sin(t * math.pi)), col)
                elif kind in ("zzz", "note") and gp_zzz_font.value and gp_strfmt.value:
                    br = ctypes.c_void_p()
                    if gdiplus.GdipCreateSolidFill(col, ctypes.byref(br)) == 0 and br.value:
                        rc = RectF(p["x"] - 14.0, p["y"] - 12.0, 28.0, 24.0)
                        lbl = p.get("label", "♪" if kind == "note" else "z")
                        gdiplus.GdipDrawString(gfx, lbl, -1, gp_zzz_font, ctypes.byref(rc), gp_strfmt, br)
                        gdiplus.GdipDeleteBrush(br)

        def _draw_ground_shadow(cx: float, base_y: float, sprite_w: float, lift_above: float):
            """在角色脚下绘制随高度缩放与淡化的柔和投影，增强立体落地感。"""
            h_ratio = max(0.0, min(1.0, float(lift_above) / 48.0))
            sw = sprite_w * (0.56 - 0.22 * h_ratio)
            sh = max(5.0, sw * 0.19)
            alpha = int(round((0x34 if st["theme"] == "dark" else 0x26) * (1.0 - 0.62 * h_ratio)))
            if alpha <= 4 or sw <= 12.0:
                return
            argb = (alpha << 24) | 0x000A141A
            br = ctypes.c_void_p()
            if gdiplus.GdipCreateSolidFill(argb, ctypes.byref(br)) == 0 and br.value:
                gdiplus.GdipFillEllipse(
                    gfx, br,
                    ctypes.c_float(cx - sw * 0.5),
                    ctypes.c_float(base_y - sh * 0.55),
                    ctypes.c_float(sw),
                    ctypes.c_float(sh),
                )
                gdiplus.GdipDeleteBrush(br)

        def _draw_speech_bubble(clean_text: str, top_y: float, head_cx: float):
            if not clean_text:
                return
            bw = 216.0
            bh = 38.0
            if gp_font.value and gp_strfmt.value:
                layout = RectF(0.0, 0.0, 260.0, 64.0)
                bound = RectF()
                if gdiplus.GdipMeasureString(gfx, clean_text, -1, gp_font, ctypes.byref(layout), gp_strfmt, ctypes.byref(bound), None, None) == 0:
                    bw = max(116.0, min(282.0, float(bound.Width) + 28.0))
                    bh = max(36.0, min(56.0, float(bound.Height) + 14.0))

            # 气泡自动居中于桌宠头顶，同时限制在窗口及屏幕可见边界内防止贴边被裁切
            bx = head_cx - bw / 2.0
            wl2, _wt2, wr2, _wb2 = _get_work_area()
            min_bx = max(6.0, float(wl2 - st["x"] + 6))
            max_bx = min(float(WIN_W) - bw - 6.0, float(wr2 - st["x"]) - bw - 6.0)
            if min_bx <= max_bx:
                bx = max(min_bx, min(bx, max_bx))
            else:
                bx = max(6.0, min(bx, float(WIN_W) - bw - 6.0))

            by = max(6.0, top_y - (bh - 38.0))
            r = 13.0
            d = r * 2.0
            tail_w = 11.0
            tail_h = 6.5
            tail_cx = max(bx + r + 10.0, min(head_cx, bx + bw - r - 10.0))

            path = ctypes.c_void_p()
            gdiplus.GdipCreatePath(0, ctypes.byref(path))
            gdiplus.GdipAddPathArc(path, bx, by, d, d, 180.0, 90.0)
            gdiplus.GdipAddPathArc(path, bx + bw - d, by, d, d, 270.0, 90.0)
            gdiplus.GdipAddPathArc(path, bx + bw - d, by + bh - d, d, d, 0.0, 90.0)
            # 底部带指向桌宠头顶的小三角尾巴
            gdiplus.GdipAddPathLine(path, bx + bw - r, by + bh, tail_cx + tail_w * 0.5, by + bh)
            gdiplus.GdipAddPathLine(path, tail_cx + tail_w * 0.5, by + bh, tail_cx, by + bh + tail_h)
            gdiplus.GdipAddPathLine(path, tail_cx, by + bh + tail_h, tail_cx - tail_w * 0.5, by + bh)
            gdiplus.GdipAddPathLine(path, tail_cx - tail_w * 0.5, by + bh, bx + r, by + bh)
            gdiplus.GdipAddPathArc(path, bx, by + bh - d, d, d, 90.0, 90.0)
            gdiplus.GdipClosePathFigure(path)

            if palette_res["pen_glow"].value:
                gdiplus.GdipDrawPath(gfx, palette_res["pen_glow"], path)
            gdiplus.GdipFillPath(gfx, palette_res["brush_bg"], path)
            gdiplus.GdipDrawPath(gfx, palette_res["pen_border"], path)
            gdiplus.GdipDeletePath(path)

            if gp_font.value and gp_strfmt.value:
                rect = RectF(bx + 10.0, by + 2.0, bw - 20.0, bh - 4.0)
                gdiplus.GdipDrawString(gfx, clean_text, -1, gp_font, ctypes.byref(rect), gp_strfmt, palette_res["brush_txt"])

        def _compute_squash_stretch(now: float) -> tuple[float, float, int]:
            if st["dragging"] and st["moved"]:
                return 0.94, 1.06, -6
            dt = now - st["bounce_start"]
            if 0.0 <= dt < 0.48 and st["bounce_amp"] > 0.0:
                s = math.exp(-6.8 * dt) * math.sin(dt * 23.0) * st["bounce_amp"]
                sx = 1.0 + s
                sy = 1.0 - s * 0.92
                return sx, sy, 0
            if st["hovered"]:
                return 1.028, 1.028, -2
            return 1.0, 1.0, 0

        def _compute_action_pose(now: float) -> tuple[float, float, float, float, float]:
            """返回小动作与活体呼吸的叠加形变：(sx_mul, sy_mul, dy_add, rot_add, scale_x_3d)。"""
            act = st["act_kind"]
            if act:
                t = max(0.0, min(1.0, (now - st["act_t0"]) / max(0.2, st["act_dur"])))
                if act == "wiggle":
                    env = math.sin(t * math.pi)
                    rot = math.sin(t * math.tau * 2.5) * 12.5 * env
                    sq = math.sin(t * math.tau * 5.0) * 0.045 * env
                    return 1.0 + sq, 1.0 - sq, -abs(math.sin(t * math.pi * 2.0)) * 5.0, rot, 1.0
                if act == "flip_spin":
                    # 起跳 + 水平 cos 3D 翻面转圈 + 落地微压扁
                    jump_y = -math.sin(t * math.pi) * 34.0
                    spin_sx = math.cos(t * math.tau)
                    if abs(spin_sx) < 0.08:
                        spin_sx = 0.08 if spin_sx >= 0 else -0.08
                    rot = math.sin(t * math.tau) * 11.0
                    sy_m = 1.06 if t < 0.82 else (0.91 + (t - 0.82) * 0.5)
                    return 1.0, sy_m, jump_y, rot, spin_sx
                if act == "stretch":
                    if t < 0.55:
                        k = math.sin((t / 0.55) * math.pi * 0.5)
                        return 1.0 - 0.12 * k, 1.0 + 0.15 * k, -4.0 * k, -3.5 * k, 1.0
                    k2 = (t - 0.55) / 0.45
                    reb = math.sin(k2 * math.pi)
                    return 1.0 + 0.09 * reb, 1.0 - 0.08 * reb, 0.0, 2.5 * reb, 1.0
                if act == "joy_hops":
                    ph = t * math.pi * 3.0
                    h = abs(math.sin(ph))
                    # 起跳与滞空拉长，落地瞬间压扁（经典挤压拉伸）
                    if h > 0.25:
                        sx_m, sy_m = 0.93, 1.08
                    else:
                        sx_m, sy_m = 1.09, 0.91
                    rot = math.sin(ph) * 6.5
                    return sx_m, sy_m, -h * 26.0, rot, 1.0
                if act == "look_curious":
                    flip_s = -1.0 if (0.28 < t < 0.72) else 1.0
                    rot = math.sin(t * math.tau * 1.5) * 9.5
                    return 1.0, 1.02, -abs(math.sin(t * math.pi)) * 3.0, rot, flip_s

            # 行走蹦跳时的动态挤压拉伸，让移动更有肉感
            if st["roaming"] and st["roam_pause_until"] <= 0.0 and st["roam_leg_style"] == "hop":
                h = abs(math.sin(st["roam_hop_phase"]))
                if h > 0.35:
                    return 0.94, 1.07, 0.0, 0.0, 1.0
                return 1.07, 0.93, 0.0, 0.0, 1.0

            # 平时待机细腻呼吸缩放 + 微幅摇摆，告别静止死板贴图
            breath = math.sin(st["phase"])
            sway = math.sin(st["phase"] * 0.5) * (1.7 if st["connected"] else 0.9)
            return 1.0 - 0.011 * breath, 1.0 + 0.017 * breath, 0.0, sway, 1.0

        def _render(hwnd, force: bool = False):
            if not hwnd:
                return
            now = time.time()
            sz = float(st["size"])
            amp = 3.8 if st["connected"] else 1.8
            dy = int(round(math.sin(st["phase"]) * amp))
            sx, sy, lift_y = _compute_squash_stretch(now)
            act_sx, act_sy, act_dy, act_rot, act_flip_3d = _compute_action_pose(now)
            draw_w = max(40, int(round(sz * sx * act_sx)))
            draw_h = max(40, int(round(sz * sy * act_sy)))
            peek_dx = int(round(st["peek_offset"]))

            vis_bubble = (
                _sanitize_display_text(st["bubble_text"])
                if (st["bubble_text"] and now < st["bubble_until"])
                else ""
            )
            hop_dy = int(round(st["roam_hop_y"] + act_dy))
            tilt_deg = round(float(st["roam_tilt"] + act_rot), 1)
            scale_x = round((-1.0 if st["facing"] < 0 else 1.0) * act_flip_3d, 2)
            has_particles = bool(st["particles"])
            is_animating = (
                st["roaming"]
                or bool(st["act_kind"])
                or abs(st["target_size"] - st["size"]) > 0.25
                or (now - st["bounce_start"]) < 0.5
            )
            capsule_txt = ""
            if abs(peek_dx) < sz * 0.25:
                if st["pomo_mode"] and st["pomo_end"] > 0.0:
                    rem_s = max(0, int(round(st["pomo_end"] - now)))
                    mm, ss = divmod(rem_s, 60)
                    p_lbl = "专注" if st["pomo_mode"] == "focus" else "休息"
                    if st["capsule_enabled"] and st["connected"] and st["down"] > 64 * 1024:
                        capsule_txt = f"✦ {p_lbl} {mm:02d}:{ss:02d} · ↓{_fmt_speed(st['down'])}"
                    else:
                        capsule_txt = f"✦ {p_lbl} {mm:02d}:{ss:02d}"
                elif st["capsule_enabled"]:
                    if st["connected"]:
                        d_str = f" · {st['delay']}ms" if st["delay"] > 0 else (" · 波动" if st["delay"] < 0 else "")
                        capsule_txt = f"↓ {_fmt_speed(st['down'])}{d_str}"
                    else:
                        capsule_txt = "未连接"

            frame_key = (
                st["x"], st["y"], draw_w, draw_h, dy + lift_y + hop_dy, peek_dx, tilt_deg, scale_x,
                st["style"], st["theme"], st["connected"], vis_bubble, capsule_txt,
            )
            if not force and not has_particles and st.get("_last_frame_key") == frame_key:
                return
            st["_last_frame_key"] = None if has_particles else frame_key

            # 缩放/飞行/小动作动画期间用 HighQualityBilinear（5）提速 3 倍，静止时切回 HighQualityBicubic（7）极致清晰
            want_interp = 5 if is_animating else 7
            if st.get("_interp_mode") != want_interp:
                gdiplus.GdipSetInterpolationMode(gfx, want_interp)
                st["_interp_mode"] = want_interp

            gdiplus.GdipGraphicsClear(gfx, 0x00000000)

            base_foot_y = WIN_H - (28 if capsule_txt else 10)
            foot_y = base_foot_y + dy + lift_y + hop_dy
            draw_x = (WIN_W - draw_w) // 2 + peek_dx
            draw_y = foot_y - draw_h

            # 绘制脚下随起跳高度变化的柔和阴影（贴边隐藏时不画）
            if abs(peek_dx) < sz * 0.25:
                lift_above = max(0.0, float(base_foot_y - foot_y))
                _draw_ground_shadow(float(draw_x + draw_w * 0.5), float(base_foot_y + 1), float(draw_w), lift_above)

            sprite = _get_sprite(st["style"], st["connected"] and st["delay"] >= 0)
            if sprite and sprite.value:
                if abs(tilt_deg) > 0.15 or abs(scale_x - 1.0) > 0.01:
                    cx = float(draw_x + draw_w * 0.5)
                    cy = float(draw_y + draw_h * 0.55)
                    gdiplus.GdipTranslateWorldTransform(gfx, ctypes.c_float(cx), ctypes.c_float(cy), 0)
                    if abs(tilt_deg) > 0.15:
                        gdiplus.GdipRotateWorldTransform(gfx, ctypes.c_float(tilt_deg), 0)
                    if abs(scale_x - 1.0) > 0.01:
                        gdiplus.GdipScaleWorldTransform(gfx, ctypes.c_float(scale_x), ctypes.c_float(1.0), 0)
                    gdiplus.GdipTranslateWorldTransform(gfx, ctypes.c_float(-cx), ctypes.c_float(-cy), 0)
                    gdiplus.GdipDrawImageRectI(gfx, sprite, draw_x, draw_y, draw_w, draw_h)
                    gdiplus.GdipResetWorldTransform(gfx)
                else:
                    gdiplus.GdipDrawImageRectI(gfx, sprite, draw_x, draw_y, draw_w, draw_h)

            if capsule_txt and gp_cap_font.value and gp_strfmt.value:
                cw = min(210.0, max(92.0, len(capsule_txt) * 8.2 + 24.0))
                ch = 21.0
                cx_pill = float(draw_x + draw_w * 0.5)
                px = max(6.0, min(float(WIN_W) - cw - 6.0, cx_pill - cw * 0.5))
                py = float(WIN_H - ch - 4)
                pr = ch * 0.5
                pd = ch
                p_path = ctypes.c_void_p()
                gdiplus.GdipCreatePath(0, ctypes.byref(p_path))
                gdiplus.GdipAddPathArc(p_path, px, py, pd, pd, 90.0, 180.0)
                gdiplus.GdipAddPathArc(p_path, px + cw - pd, py, pd, pd, 270.0, 180.0)
                gdiplus.GdipClosePathFigure(p_path)
                gdiplus.GdipFillPath(gfx, palette_res["brush_bg"], p_path)
                gdiplus.GdipDrawPath(gfx, palette_res["pen_border"], p_path)
                gdiplus.GdipDeletePath(p_path)
                p_rc = RectF(px + 6.0, py, cw - 12.0, ch)
                gdiplus.GdipDrawString(gfx, capsule_txt, -1, gp_cap_font, ctypes.byref(p_rc), gp_strfmt, palette_res["brush_txt"])

            if has_particles:
                _draw_particles()

            if vis_bubble:
                head_cx = float(WIN_W / 2.0 + peek_dx * 0.72)
                _draw_speech_bubble(vis_bubble, float(draw_y - 46), head_cx)

            pt_dst = wintypes.POINT(int(round(st["x"])), int(round(st["y"])))
            user32.UpdateLayeredWindow(
                hwnd, screen_dc, ctypes.byref(pt_dst), ctypes.byref(sz_win),
                mem_dc, ctypes.byref(pt_src), 0, ctypes.byref(blend), 2,  # ULW_ALPHA = 2
            )

        # Constants
        WM_DESTROY = 0x0002
        WM_CLOSE = 0x0010
        WM_TIMER = 0x0113
        WM_MOUSEMOVE = 0x0200
        WM_LBUTTONDOWN = 0x0201
        WM_LBUTTONUP = 0x0202
        WM_LBUTTONDBLCLK = 0x0203
        WM_RBUTTONUP = 0x0205
        WM_MOUSEWHEEL = 0x020A
        VK_CONTROL = 0x11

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
        ID_TOGGLE_PEEK = 2014
        ID_PAT = 2015
        ID_ROAM_NOW = 2016
        ID_TOGGLE_ROAM = 2017
        ID_PLAY_ACTION = 2018
        ID_SCENE_GAME = 2019
        ID_TOGGLE_CAPSULE = 2020
        ID_TOGGLE_POMO = 2021
        ID_TOGGLE_WATER = 2022
        ID_HIDE = 2006
        ID_QUIT = 2007

        def _apply_size(new_sz: int, from_wheel: bool = False):
            s = clamp_pet_size(new_sz)
            now = time.time()
            st["target_size"] = float(s)
            st["size_lock_until"] = now + 2.2
            st["size_save_due"] = now + 0.45
            st["bubble_text"] = f"体型已调整为 {s}px~"
            st["bubble_until"] = now + 1.8
            if not from_wheel:
                _trigger_bounce(0.09)

        def _do_headpat():
            sq = _get_style_quotes(st["style"])
            pool = sq.get("pat") or HEADPAT_QUOTES
            msg = random.choice(pool)
            if st["connected"] and st["down"] > 64 * 1024:
                msg = f"{msg} · ↓ {_fmt_speed(st['down'])}"
            st["bubble_text"] = msg
            st["bubble_until"] = time.time() + 3.8
            _trigger_bounce(0.15)
            _spawn_particles("heart", 5)

        def _show_context_menu(hwnd):
            _refresh_backend_state(announce_change=False)
            hmenu = user32.CreatePopupMenu()
            if not hmenu:
                return
            try:
                conn = st["connected"]
                sc = st["scene"]
                cur_sz = int(round(st["target_size"]))
                user32.AppendMenuW(hmenu, MF_STRING, ID_OPEN, "打开轻舟主界面")
                user32.AppendMenuW(hmenu, MF_STRING, ID_PAT, "摸摸头互动 ♥")
                user32.AppendMenuW(hmenu, MF_STRING, ID_PLAY_ACTION, "表演一个小动作 ♪")
                user32.AppendMenuW(hmenu, MF_STRING, ID_ROAM_NOW, "出去溜达一圈 ✦")
                user32.AppendMenuW(hmenu, MF_STRING, ID_TOGGLE_CONN, "断开连接" if conn else "一键连接")
                user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
                user32.AppendMenuW(hmenu, MF_STRING | (MF_CHECKED if sc == "daily" else 0), ID_SCENE_DAILY, "场景：日常冲浪")
                user32.AppendMenuW(hmenu, MF_STRING | (MF_CHECKED if sc == "work" else 0), ID_SCENE_WORK, "场景：AI / 办公专线")
                user32.AppendMenuW(hmenu, MF_STRING | (MF_CHECKED if sc == "game" else 0), ID_SCENE_GAME, "场景：低延迟游戏 (TUN)")
                user32.AppendMenuW(hmenu, MF_STRING | (MF_CHECKED if sc == "saver" else 0), ID_SCENE_SAVER, "场景：极简省流")
                user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
                user32.AppendMenuW(hmenu, MF_STRING | (MF_CHECKED if cur_sz <= 145 else 0), ID_SIZE_S, "体型：小巧 (130px)")
                user32.AppendMenuW(hmenu, MF_STRING | (MF_CHECKED if 145 < cur_sz < 215 else 0), ID_SIZE_M, "体型：标准 (184px)")
                user32.AppendMenuW(hmenu, MF_STRING | (MF_CHECKED if cur_sz >= 215 else 0), ID_SIZE_L, "体型：大号 (240px)")
                user32.AppendMenuW(
                    hmenu,
                    MF_STRING | (MF_CHECKED if st["capsule_enabled"] else 0),
                    ID_TOGGLE_CAPSULE,
                    "显示迷你悬浮网速胶囊",
                )
                user32.AppendMenuW(
                    hmenu,
                    MF_STRING | (MF_CHECKED if st["roam_enabled"] else 0),
                    ID_TOGGLE_ROAM,
                    "隔段时间在屏幕上自由漫游",
                )
                user32.AppendMenuW(
                    hmenu,
                    MF_STRING | (MF_CHECKED if st["edge_peek_enabled"] else 0),
                    ID_TOGGLE_PEEK,
                    "拖到屏幕边缘自动半藏探头",
                )
                user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
                if st["pomo_mode"]:
                    rem_s = max(0, int(round(st["pomo_end"] - time.time())))
                    mm, ss = divmod(rem_s, 60)
                    pomo_lbl = f"结束当前{'专注' if st['pomo_mode'] == 'focus' else '休息'} (剩 {mm:02d}:{ss:02d})"
                    user32.AppendMenuW(hmenu, MF_STRING | MF_CHECKED, ID_TOGGLE_POMO, pomo_lbl)
                else:
                    user32.AppendMenuW(hmenu, MF_STRING, ID_TOGGLE_POMO, "开启 25 分钟番茄专注 ✦")
                user32.AppendMenuW(
                    hmenu,
                    MF_STRING | (MF_CHECKED if st["water_enabled"] else 0),
                    ID_TOGGLE_WATER,
                    "每 45 分钟喝水 / 起身提醒 ♥",
                )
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
                    _trigger_bounce(0.12)
                    threading.Thread(target=on_open_cb, daemon=True).start()
                elif cmd == ID_PAT:
                    _do_headpat()
                    _render(hwnd, force=True)
                elif cmd == ID_PLAY_ACTION:
                    _trigger_action("", announce=True)
                    _render(hwnd, force=True)
                elif cmd == ID_ROAM_NOW:
                    _start_roam(manual=True)
                    _step_roam(time.time(), 0.02)
                    _render(hwnd, force=True)
                elif cmd == ID_TOGGLE_CONN:
                    st["bubble_text"] = "正在断开..." if conn else "正在启航..."
                    st["bubble_until"] = time.time() + 2.5
                    _trigger_bounce(0.13)
                    threading.Thread(target=on_toggle_conn_cb, daemon=True).start()
                elif cmd == ID_SCENE_DAILY:
                    st["bubble_text"] = "切换到日常冲浪~"
                    st["bubble_until"] = time.time() + 2.5
                    _spawn_particles("star", 3)
                    threading.Thread(target=on_scene_cb, args=("daily",), daemon=True).start()
                elif cmd == ID_SCENE_WORK:
                    st["bubble_text"] = "切换到 AI / 办公专线~"
                    st["bubble_until"] = time.time() + 2.5
                    _spawn_particles("star", 3)
                    threading.Thread(target=on_scene_cb, args=("work",), daemon=True).start()
                elif cmd == ID_SCENE_GAME:
                    st["bubble_text"] = "切换到低延迟游戏专线~"
                    st["bubble_until"] = time.time() + 2.8
                    _spawn_particles("star", 4)
                    threading.Thread(target=on_scene_cb, args=("game",), daemon=True).start()
                elif cmd == ID_TOGGLE_CAPSULE:
                    st["capsule_enabled"] = not st["capsule_enabled"]
                    st["bubble_text"] = "悬浮网速胶囊已开启~" if st["capsule_enabled"] else "悬浮网速胶囊已隐藏"
                    st["bubble_until"] = time.time() + 2.0
                    _render(hwnd, force=True)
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
                elif cmd == ID_TOGGLE_ROAM:
                    st["roam_enabled"] = not st["roam_enabled"]
                    if st["roam_enabled"]:
                        st["next_roam_ts"] = time.time() + random.uniform(10.0, 18.0)
                        st["bubble_text"] = "自由漫游已开启，过会儿我就去溜达~"
                    else:
                        if st["roaming"]:
                            _stop_roam(land_bounce=False, announce=False)
                        st["bubble_text"] = "好哒，我乖乖待在这里不动~"
                    st["bubble_until"] = time.time() + 2.8
                elif cmd == ID_TOGGLE_PEEK:
                    st["edge_peek_enabled"] = not st["edge_peek_enabled"]
                    if st["edge_peek_enabled"]:
                        _snap_to_dock_edge()
                        st["bubble_text"] = "已开启贴边探头~ 拖到屏幕边试试！"
                    else:
                        st["dock_side"] = ""
                        st["peek_offset"] = 0.0
                        st["bubble_text"] = "已关闭贴边半藏~"
                    st["bubble_until"] = time.time() + 2.8
                elif cmd == ID_TOGGLE_POMO:
                    now_p = time.time()
                    if st["pomo_mode"]:
                        st["pomo_mode"] = ""
                        st["pomo_end"] = 0.0
                        st["bubble_text"] = "已结束当前番茄钟，随时可以重新开始~"
                        st["bubble_until"] = now_p + 2.6
                    else:
                        st["pomo_mode"] = "focus"
                        st["pomo_end"] = now_p + 25 * 60
                        st["bubble_text"] = "✦ 25分钟番茄专注开始！我安静陪你冲刺~"
                        st["bubble_until"] = now_p + 3.6
                        _trigger_bounce(0.14)
                        _spawn_particles("star", 4)
                    _render(hwnd, force=True)
                elif cmd == ID_TOGGLE_WATER:
                    now_w = time.time()
                    st["water_enabled"] = not st["water_enabled"]
                    if st["water_enabled"]:
                        st["next_water_ts"] = now_w + 45 * 60
                        st["bubble_text"] = "♥ 已开启喝水/起身提醒，每 45 分钟叫你一次~"
                        _spawn_particles("heart", 3)
                    else:
                        st["next_water_ts"] = 0.0
                        st["bubble_text"] = "已关闭喝水/起身提醒~"
                    st["bubble_until"] = now_w + 3.0
                    _render(hwnd, force=True)
                elif cmd == ID_HIDE:
                    threading.Thread(target=on_hide_cb, daemon=True).start()
                elif cmd == ID_QUIT:
                    threading.Thread(target=on_quit_cb, daemon=True).start()
            finally:
                user32.DestroyMenu(hmenu)

        def _update_hover_and_peek(now: float):
            if st["dragging"]:
                st["peek_offset"] *= 0.65
                if abs(st["peek_offset"]) < 0.5:
                    st["peek_offset"] = 0.0
                return
            pt = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            sz = st["size"]
            pet_left = st["x"] + (WIN_W - sz) // 2 + int(st["peek_offset"])
            pet_top = st["y"] + WIN_H - sz - 14
            in_pet = (pet_left - 14 <= pt.x <= pet_left + sz + 14) and (pet_top - 10 <= pt.y <= pet_top + sz + 16)
            st["hovered"] = in_pet

            target_peek = 0.0
            if st["edge_peek_enabled"] and st["dock_side"] and not in_pet and now >= st["bubble_until"]:
                hide_amt = round(sz * 0.44)
                target_peek = -float(hide_amt) if st["dock_side"] == "left" else float(hide_amt)

            diff = target_peek - st["peek_offset"]
            if abs(diff) <= 0.6:
                st["peek_offset"] = target_peek
            else:
                st["peek_offset"] += diff * 0.24

        def _get_roam_bounds() -> tuple[float, float, float, float]:
            wl2, wt2, wr2, wb2 = _get_work_area()
            sz = st["size"]
            margin_x = (WIN_W - sz) // 2
            min_x = float(wl2 - margin_x + 8)
            max_x = float(wr2 - WIN_W + margin_x - 8)
            min_y = float(wt2 - max(0, (WIN_H - sz) - 56))
            max_y = float(wb2 - WIN_H - 4)
            if max_x <= min_x:
                min_x = max_x = float(wl2)
            if max_y <= min_y:
                min_y = max_y = float(wt2)
            return min_x, min_y, max_x, max_y

        def _build_roam_plan(mode: str) -> list[tuple[float, float, str]]:
            """规划跨全屏的多段路径点：返回 [(x, y, leg_style), ...]"""
            min_x, min_y, max_x, max_y = _get_roam_bounds()
            span_x = max(1.0, max_x - min_x)
            span_y = max(1.0, max_y - min_y)
            cur_x, cur_y = float(st["x"]), float(st["y"])
            plan = []

            if mode == "floor_stroll":
                # 沿着屏幕底部任务栏左右跨屏散步 3~4 段，像真宠物在桌面底边溜达
                steps = random.randint(3, 4)
                # 优先先走到屏幕另一半的底边
                go_left = cur_x > (min_x + max_x) * 0.5
                prev_x = cur_x
                for i in range(steps):
                    if go_left:
                        tx = random.uniform(min_x, min_x + span_x * 0.36)
                    else:
                        tx = random.uniform(max_x - span_x * 0.36, max_x)
                    if abs(tx - prev_x) < span_x * 0.28:
                        tx = min_x + span_x * 0.12 if go_left else max_x - span_x * 0.12
                    ty = max_y - random.uniform(0.0, min(24.0, span_y * 0.04))
                    plan.append((tx, ty, "hop"))
                    prev_x = tx
                    go_left = not go_left
                return plan

            # 全屏 6 大区域（左上/中上/右上/左下/中下/右下），确保每次溜达真正走遍全屏
            zones = [
                (0.00, 0.30, 0.00, 0.42),
                (0.35, 0.65, 0.00, 0.42),
                (0.70, 1.00, 0.00, 0.42),
                (0.00, 0.30, 0.58, 1.00),
                (0.35, 0.65, 0.58, 1.00),
                (0.70, 1.00, 0.58, 1.00),
            ]
            random.shuffle(zones)
            steps = random.randint(3, 5) if mode == "full_tour" else random.randint(3, 4)
            px, py = cur_x, cur_y
            min_leg = max(320.0, math.hypot(span_x, span_y) * 0.32)
            for z in zones:
                if len(plan) >= steps:
                    break
                tx = min_x + span_x * random.uniform(z[0], z[1])
                ty = min_y + span_y * random.uniform(z[2], z[3])
                if math.hypot(tx - px, ty - py) < min_leg and len(zones) > steps:
                    continue
                leg_style = "dash" if mode == "playful_dash" else random.choice(("glide", "hop"))
                plan.append((tx, ty, leg_style))
                px, py = tx, ty

            if not plan:
                tx = min_x + span_x * (0.15 if cur_x > (min_x + max_x) * 0.5 else 0.85)
                ty = min_y + span_y * random.uniform(0.15, 0.85)
                plan.append((tx, ty, "glide"))
            return plan

        def _begin_roam_segment(now: float, dst_x: float, dst_y: float, leg_style: str = "glide"):
            sx, sy = float(st["x"]), float(st["y"])
            dx, dy = dst_x - sx, dst_y - sy
            dist = max(1.0, math.hypot(dx, dy))
            if abs(dx) > 12.0:
                st["facing"] = 1 if dx > 0 else -1
            # 贴底散步弧度较小，空中巡游/撒欢划大弧线
            nx, ny = -dy / dist, dx / dist
            if leg_style == "hop" and abs(dy) < 60.0:
                arc = -min(36.0, dist * 0.06)
            else:
                arc = dist * random.uniform(0.16, 0.32) * random.choice((-1.0, 1.0))
            min_x, min_y, max_x, max_y = _get_roam_bounds()
            cx = max(min_x, min(max_x, (sx + dst_x) * 0.5 + nx * arc))
            cy = max(min_y, min(max_y, (sy + dst_y) * 0.5 + ny * arc))
            speed = 290.0 if leg_style == "dash" else (185.0 if leg_style == "hop" else 225.0)
            dur = max(1.6, min(5.6, dist / speed))
            st["roam_leg_style"] = leg_style
            st["roam_seg_dist"] = dist
            st["roam_seg_start"] = (sx, sy)
            st["roam_seg_ctrl"] = (cx, cy)
            st["roam_seg_end"] = (dst_x, dst_y)
            st["roam_seg_t0"] = now
            st["roam_seg_dur"] = dur

        def _start_roam(manual: bool = False):
            now = time.time()
            st["dock_side"] = ""
            st["peek_offset"] = 0.0
            if manual:
                # 刚点完右键菜单时鼠标还在桌宠身上，给 2.8s 忽略悬停宽限期让它立刻起飞离开
                st["roam_ignore_hover_until"] = now + 2.8
                st["hovered"] = False
            mode = random.choices(("full_tour", "floor_stroll", "playful_dash"), weights=(48, 30, 22), k=1)[0]
            st["roam_mode"] = mode
            waypoints = _build_roam_plan(mode)
            first = waypoints.pop(0)
            st["roam_waypoints"] = waypoints
            st["roaming"] = True
            st["roam_pause_until"] = 0.0
            st["roam_pause_looked"] = False
            _begin_roam_segment(now, first[0], first[1], first[2])
            _trigger_bounce(0.12)
            _spawn_particles("star", 3)
            if manual or random.random() < 0.80:
                sq = _get_style_quotes(st["style"])
                pool = sq.get("roam_start") or ROAM_START_QUOTES
                st["bubble_text"] = random.choice(pool)
                st["bubble_until"] = now + 2.8

        def _stop_roam(land_bounce: bool = False, announce: bool = False):
            now = time.time()
            st["roaming"] = False
            st["roam_waypoints"] = []
            st["roam_pause_until"] = 0.0
            st["roam_pause_looked"] = False
            st["roam_tilt"] = 0.0
            st["roam_hop_y"] = 0.0
            st["next_roam_ts"] = now + random.uniform(10.0, 22.0)
            if land_bounce:
                _trigger_bounce(0.14)
                _spawn_particles("star", 3)
                if announce and random.random() < 0.72:
                    sq = _get_style_quotes(st["style"])
                    pool = sq.get("roam_end") or ROAM_END_QUOTES
                    st["bubble_text"] = random.choice(pool)
                    st["bubble_until"] = now + 2.8

        def _trigger_action(kind: str = "", announce: bool = True):
            """触发一个生动的小动作（摇摆、3D翻面转圈跳、伸懒腰、连跳撒欢、好奇歪头）。"""
            now = time.time()
            choices = ("wiggle", "flip_spin", "stretch", "joy_hops", "look_curious")
            act = kind if kind in choices else random.choice(choices)
            dur_map = {
                "wiggle": 1.35,
                "flip_spin": 1.15,
                "stretch": 1.65,
                "joy_hops": 1.35,
                "look_curious": 1.45,
            }
            st["act_kind"] = act
            st["act_t0"] = now
            st["act_dur"] = dur_map[act]
            st["next_act_ts"] = now + random.uniform(8.5, 16.5)

            if act == "wiggle":
                _spawn_particles("note", 3)
                quotes = ["哼着小曲儿摇一摇 ♪", "今天心情超好~", "摇摇晃晃，快乐护航 ♪"]
            elif act == "flip_spin":
                _spawn_particles("star", 5)
                quotes = ["看我空中转体 360 度！", "嘿咻~ 转个圈圈给你看！", "华丽转身 ✦"]
            elif act == "stretch":
                _spawn_particles("heart", 2)
                quotes = ["唔—— 伸个大懒腰~", "活动一下筋骨，继续值班！", "哈欠~ 舒展一下~"]
            elif act == "joy_hops":
                _spawn_particles("note", 2)
                _spawn_particles("star", 3)
                quotes = ["蹦蹦跳跳真开心 ♪", "耶！活力满满~", "一二三，跳高高！"]
            else:
                _spawn_particles("star", 2)
                quotes = ["让我瞅瞅你在看啥~", "左右看看，一切正常！", "发现什么好玩的了吗？"]

            if announce and now >= st["bubble_until"]:
                st["bubble_text"] = random.choice(quotes)
                st["bubble_until"] = now + 2.6

        def _step_action(now: float):
            if st["dragging"]:
                st["act_kind"] = ""
                return
            act = st["act_kind"]
            if act:
                if (now - st["act_t0"]) >= st["act_dur"]:
                    st["act_kind"] = ""
                    _trigger_bounce(0.08)
                return
            # 待机未漫游时，每隔 8.5~16.5 秒自动表演一个小动作，不再傻站着
            if not st["roaming"] and not st["hovered"] and abs(st["peek_offset"]) < 8.0 and now >= st["next_act_ts"]:
                _trigger_action("", announce=(random.random() < 0.55))

        def _step_wellness(now: float):
            """轻量处理番茄专注倒计时与每 45 分钟喝水/起身提醒（不抢焦点、不打扰全屏）。"""
            pm = st["pomo_mode"]
            if pm and st["pomo_end"] > 0.0 and now >= st["pomo_end"]:
                if pm == "focus":
                    st["pomo_done_count"] += 1
                    st["pomo_mode"] = "break"
                    st["pomo_end"] = now + 5 * 60
                    cnt = st["pomo_done_count"]
                    st["bubble_text"] = f"✦ 25分钟专注达成（今日第 {cnt} 轮）！起来歇 5 分钟吧~"
                    st["bubble_until"] = now + 8.5
                    _trigger_action("joy_hops", announce=False)
                    _spawn_particles("heart", 4)
                    _spawn_particles("star", 4)
                else:
                    st["pomo_mode"] = ""
                    st["pomo_end"] = 0.0
                    st["bubble_text"] = "✦ 5分钟休息结束啦，随时可以开启下一轮专注~"
                    st["bubble_until"] = now + 6.5
                    _trigger_action("wiggle", announce=False)
                    _spawn_particles("star", 4)

            if st["water_enabled"] and st["next_water_ts"] > 0.0 and now >= st["next_water_ts"]:
                if st["dragging"] or abs(st["peek_offset"]) > 16.0:
                    st["next_water_ts"] = now + 60.0
                    return
                st["next_water_ts"] = now + 45 * 60
                if now >= st["bubble_until"]:
                    st["bubble_text"] = random.choice(WATER_REMINDER_QUOTES)
                    st["bubble_until"] = now + 7.5
                _trigger_action("stretch", announce=False)
                _spawn_particles("heart", 3)

        def _step_roam(now: float, dt: float = 0.02):
            if st["dragging"]:
                return
            if not st["roaming"]:
                if st["roam_enabled"] and now >= st["next_roam_ts"] and not st["hovered"]:
                    _start_roam(manual=False)
                else:
                    if abs(st["roam_tilt"]) > 0.05:
                        st["roam_tilt"] *= 0.85
                    else:
                        st["roam_tilt"] = 0.0
                    if abs(st["roam_hop_y"]) > 0.1:
                        st["roam_hop_y"] *= 0.82
                    else:
                        st["roam_hop_y"] = 0.0
                    st["roam_hop_phase"] = 0.0
                return

            # 鼠标悬停到桌宠身上时温柔悬停暂停；但手动点击「出去溜达一圈」后的起飞宽限期内不拦截
            if st["hovered"] and now >= st["roam_ignore_hover_until"]:
                st["roam_seg_t0"] += dt
                if st["roam_pause_until"] > now:
                    st["roam_pause_until"] += dt
                st["roam_tilt"] *= 0.86
                st["roam_hop_y"] *= 0.84
                return

            # 途经点短暂停留：东张西望、转身、顺手做个小动作再继续出发
            if st["roam_pause_until"] > 0.0:
                st["roam_tilt"] *= 0.84
                st["roam_hop_y"] *= 0.82
                st["roam_hop_phase"] = 0.0
                rem = st["roam_pause_until"] - now
                if not st["roam_pause_looked"] and rem < 0.95:
                    st["roam_pause_looked"] = True
                    st["facing"] = -st["facing"]
                    if random.random() < 0.65 and not st["act_kind"]:
                        _trigger_action(random.choice(("wiggle", "look_curious", "joy_hops")), announce=False)
                if now >= st["roam_pause_until"]:
                    st["roam_pause_until"] = 0.0
                    st["roam_pause_looked"] = False
                    if st["roam_waypoints"]:
                        nxt = st["roam_waypoints"].pop(0)
                        _begin_roam_segment(now, nxt[0], nxt[1], nxt[2])
                    else:
                        _stop_roam(land_bounce=True, announce=True)
                        _snap_to_dock_edge()
                return

            dur = max(0.4, float(st["roam_seg_dur"]))
            t = max(0.0, min(1.0, (now - st["roam_seg_t0"]) / dur))
            # Smoothstep 缓入缓出，起飞与着陆更自然
            u = t * t * (3.0 - 2.0 * t)
            om = 1.0 - u
            x0, y0 = st["roam_seg_start"]
            cx, cy = st["roam_seg_ctrl"]
            x1, y1 = st["roam_seg_end"]
            nx = om * om * x0 + 2.0 * om * u * cx + u * u * x1
            ny = om * om * y0 + 2.0 * om * u * cy + u * u * y1
            # 二次贝塞尔切线水平速度，驱动朝向与身体倾斜角度
            vx = (2.0 * om * (cx - x0) + 2.0 * u * (x1 - cx)) / dur
            if abs(vx) > 28.0:
                st["facing"] = 1 if vx > 0 else -1

            leg_style = st["roam_leg_style"]
            waddle = 0.0
            if leg_style == "hop":
                hops = max(2, min(9, int(round(st["roam_seg_dist"] / 115.0))))
                ph = t * math.pi * hops
                st["roam_hop_phase"] = ph
                st["roam_hop_y"] = -abs(math.sin(ph)) * 28.0
                waddle = math.sin(ph) * 4.8
            elif leg_style == "dash":
                ph = t * math.pi * 3.0
                st["roam_hop_phase"] = ph
                st["roam_hop_y"] = -abs(math.sin(ph)) * 14.0
                waddle = math.sin(ph * 2.0) * 3.2
            else:
                ph = t * math.pi * 2.0
                st["roam_hop_phase"] = ph
                st["roam_hop_y"] = -math.sin(ph) * 8.5
                waddle = math.sin(ph) * 2.8

            max_tilt = 13.5 if leg_style == "dash" else 10.0
            target_tilt = max(-max_tilt, min(max_tilt, vx * 0.025 + waddle))
            st["roam_tilt"] += (target_tilt - st["roam_tilt"]) * min(1.0, 0.22 * (dt / 0.02))

            st["x"] = int(round(nx))
            st["y"] = int(round(ny))

            spark_gap = 12 if leg_style == "dash" else 18
            if st["tick"] % spark_gap == 0:
                _spawn_particles(random.choice(("star", "star", "note", "heart")), 1)

            if t >= 1.0:
                st["x"] = int(round(x1))
                st["y"] = int(round(y1))
                st["roam_hop_phase"] = 0.0
                if st["roam_waypoints"]:
                    # 在当前途经点停下来张望 1.2~2.4 秒，像真宠物一样到处瞅瞅再走
                    st["roam_pause_until"] = now + random.uniform(1.2, 2.4)
                    st["roam_pause_looked"] = False
                    _trigger_bounce(0.11)
                    if random.random() < 0.55:
                        st["bubble_text"] = random.choice(ROAM_PAUSE_QUOTES)
                        st["bubble_until"] = now + 2.2
                else:
                    _stop_roam(land_bounce=True, announce=True)
                    _snap_to_dock_edge()

        def _step_particles(dt_scale: float = 1.0):
            if not st["particles"]:
                return
            alive = []
            for p in st["particles"]:
                p["age"] += dt_scale
                if p["age"] >= p["max_age"]:
                    continue
                sway = math.sin(p["age"] * 0.24 + p["seed"]) * 0.35
                p["x"] += (p["vx"] + sway) * dt_scale
                p["y"] += p["vy"] * dt_scale
                alive.append(p)
            st["particles"] = alive

        def _wnd_proc(hwnd, msg, wparam, lparam):
            if msg == WM_TIMER:
                now = time.time()
                dt = max(0.008, min(0.08, now - st["last_frame_ts"]))
                st["last_frame_ts"] = now
                dt_scale = dt / 0.06
                st["tick"] += 1
                spd_boost = 0.05 if (st["connected"] and st["down"] > 1.5 * 1024 * 1024) else 0.0
                st["phase"] += ((0.14 + spd_boost) if st["connected"] else 0.075) * dt_scale
                if st["phase"] > math.tau:
                    st["phase"] -= math.tau

                # 丝滑弹簧插值缩放（消除跳变与卡顿）
                sz_diff = st["target_size"] - st["size"]
                if abs(sz_diff) > 0.25:
                    st["size"] += sz_diff * min(1.0, 0.24 * (dt / 0.02))
                    if st["dock_side"]:
                        _snap_to_dock_edge()
                elif sz_diff != 0.0:
                    st["size"] = st["target_size"]

                # 防抖落盘：停止缩放 0.45s 后再写一次配置，避免滚轮狂写磁盘卡顿
                if st["size_save_due"] > 0.0 and now >= st["size_save_due"]:
                    st["size_save_due"] = 0.0
                    if on_size_cb:
                        threading.Thread(
                            target=on_size_cb,
                            args=(int(round(st["target_size"])),),
                            daemon=True,
                        ).start()

                if st["tick"] % 25 == 0:
                    _refresh_backend_state(announce_change=True)
                if st["tick"] % 3 == 0:
                    _update_hover_and_peek(now)

                _step_roam(now, dt)
                _step_action(now)
                _step_wellness(now)

                # 未连接小憩或节点异常时，定时飘出轻柔的 zZz 睡眠粒子；高速下载时喷射冲刺星光
                if (not st["connected"] or st["delay"] < 0) and not st["dragging"] and not st["roaming"] and abs(st["peek_offset"]) < 8.0:
                    if st["tick"] % 125 == 0:
                        _spawn_particles("zzz", 1)
                elif st["connected"] and st["down"] >= 5.0 * 1024 * 1024 and st["tick"] % 24 == 0:
                    _spawn_particles("star", 1)
                elif st["connected"] and st["down"] > 2.0 * 1024 * 1024 and st["tick"] % 80 == 0:
                    _spawn_particles("star", 1)

                _step_particles(dt_scale)
                _render(hwnd)
                return 0

            if msg == WM_MOUSEWHEEL:
                # Ctrl + 滚轮：丝滑无极调节桌宠大小
                if (user32.GetKeyState(VK_CONTROL) & 0x8000) != 0:
                    delta = ctypes.c_short((wparam >> 16) & 0xFFFF).value
                    step = 12 if delta > 0 else -12
                    _apply_size(int(round(st["target_size"])) + step, from_wheel=True)
                return 0

            if msg == WM_LBUTTONDOWN:
                if st["roaming"]:
                    _stop_roam(land_bounce=False, announce=False)
                pt = wintypes.POINT()
                user32.GetCursorPos(ctypes.byref(pt))
                st["dragging"] = True
                st["moved"] = False
                st["drag_announced"] = False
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
                        st["dock_side"] = ""
                        st["peek_offset"] = 0.0
                        if not st["drag_announced"]:
                            st["drag_announced"] = True
                            st["bubble_text"] = "诶诶~ 要带我去哪呀~"
                            st["bubble_until"] = time.time() + 2.2
                        wl2, wt2, wr2, wb2 = _get_work_area()
                        st["x"] = max(wl2 - 90, min(st["drag_win_x"] + dx, wr2 - WIN_W + 90))
                        st["y"] = max(wt2 - 60, min(st["drag_win_y"] + dy, wb2 - WIN_H + 80))
                        _render(hwnd, force=True)
                else:
                    # 鼠标来回轻蹭触发「摸摸头」爱心互动
                    now_m = time.time()
                    if (now_m - st["last_rub_pat_ts"]) > 2.6:
                        lx = ctypes.c_short(lparam & 0xFFFF).value
                        prev_x = st["rub_last_x"]
                        if prev_x is not None:
                            mdx = lx - prev_x
                            if abs(mdx) >= 7:
                                cur_dir = 1 if mdx > 0 else -1
                                if st["rub_last_dir"] != 0 and cur_dir != st["rub_last_dir"]:
                                    st["rub_flips"] = [t for t in st["rub_flips"] if now_m - t < 1.25]
                                    st["rub_flips"].append(now_m)
                                    if len(st["rub_flips"]) >= 4:
                                        st["rub_flips"].clear()
                                        st["last_rub_pat_ts"] = now_m
                                        _do_headpat()
                                        _trigger_action("joy_hops", announce=False)
                                        _render(hwnd, force=True)
                                st["rub_last_dir"] = cur_dir
                                st["rub_last_x"] = lx
                        else:
                            st["rub_last_x"] = lx
                return 0

            if msg == WM_LBUTTONUP:
                if st["dragging"]:
                    st["dragging"] = False
                    user32.ReleaseCapture()
                    st["next_roam_ts"] = time.time() + random.uniform(28.0, 50.0)
                    if st["moved"]:
                        _snap_to_dock_edge()
                        _trigger_bounce(0.12)
                        if st["dock_side"]:
                            st["bubble_text"] = "贴在屏幕边啦，鼠标移过来我就会探头哦~"
                            st["bubble_until"] = time.time() + 2.8
                        else:
                            st["bubble_text"] = "嘿咻~ 安家落户啦~"
                            st["bubble_until"] = time.time() + 1.8
                        try:
                            save_pos_cb(st["x"], st["y"])
                        except Exception:
                            pass
                        _render(hwnd, force=True)
                    else:
                        now = time.time()
                        _refresh_backend_state(announce_change=False)
                        pt = wintypes.POINT()
                        user32.GetCursorPos(ctypes.byref(pt))
                        local_y = pt.y - st["y"]
                        pet_top = WIN_H - st["size"] - 10

                        # 记录 2.6 秒内连戳次数，>= 4 次触发晕乎乎傲娇彩蛋
                        st["poke_times"] = [t for t in st["poke_times"] if now - t < 2.6]
                        st["poke_times"].append(now)

                        sq = _get_style_quotes(st["style"])
                        if len(st["poke_times"]) >= 4:
                            st["poke_times"].clear()
                            dizzy_pool = sq.get("dizzy") or DIZZY_QUOTES
                            st["bubble_text"] = random.choice(dizzy_pool)
                            st["bubble_until"] = now + 3.8
                            _trigger_bounce(0.22)
                            _spawn_particles("star", 6)
                        elif local_y <= pet_top + st["size"] * 0.42:
                            # 点击头顶区域：触发摸头杀 + 爱心粒子
                            _do_headpat()
                        else:
                            # 点击身体区域：播报实时网速/节点或俏皮互动
                            conn_pool = sq.get("conn") or CONNECTED_QUOTES
                            sleep_pool = sq.get("sleep") or SLEEP_QUOTES
                            poke_pool = sq.get("poke") or POKE_QUOTES
                            if st["connected"]:
                                spd = _fmt_speed(st["down"])
                                node_s = f" · {_shorten(st['node'], 8)}" if st["node"] else ""
                                if st["down"] > 512 * 1024:
                                    st["bubble_text"] = f"{random.choice(conn_pool)} ↓ {spd}"
                                elif node_s and random.random() < 0.65:
                                    st["bubble_text"] = f"↓ {spd}{node_s}"
                                else:
                                    st["bubble_text"] = f"{random.choice(poke_pool)}（↓ {spd}）"
                                _spawn_particles("star", 3)
                            else:
                                st["bubble_text"] = random.choice(sleep_pool if random.random() < 0.65 else poke_pool)
                                _spawn_particles("heart", 2)
                            st["bubble_until"] = now + 4.0
                            _trigger_bounce(0.13)
                        _render(hwnd, force=True)
                return 0

            if msg == WM_LBUTTONDBLCLK:
                if st["roaming"]:
                    _stop_roam(land_bounce=False, announce=False)
                st["dragging"] = False
                user32.ReleaseCapture()
                st["poke_times"].clear()
                st["bubble_text"] = "主界面来啦~"
                st["bubble_until"] = time.time() + 2.2
                _trigger_bounce(0.15)
                _spawn_particles("star", 4)
                _render(hwnd, force=True)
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
                _bg_stop_ev.set()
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

        _render(hwnd, force=True)
        user32.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE
        user32.SetTimer(hwnd, 1, 20, None)  # ~50fps 丝滑缩放、果冻回弹与小动作动画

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
            if palette_res["pen_glow"].value:
                gdiplus.GdipDeletePen(palette_res["pen_glow"])
            if gp_font.value:
                gdiplus.GdipDeleteFont(gp_font)
            if gp_zzz_font.value:
                gdiplus.GdipDeleteFont(gp_zzz_font)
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
