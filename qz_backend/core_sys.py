import ctypes
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from collections import deque
from pathlib import Path

from . import state as st
from .icons import ensure_xidu_icon

# ==============================================================================
# 轻舟 — 系统集成（自启/快捷方式/UAC/TUN/系统代理/Git代理）与 Mihomo 内核管理
# ==============================================================================
_is_admin_cached: bool | None = None
_sysproxy_cache: tuple[dict | None, float] = (None, 0.0)


def _pythonw_exe() -> str:
    cand = Path(sys.executable).with_name("pythonw.exe")
    return str(cand if cand.exists() else Path(sys.executable))


def _launch_target() -> tuple[str, str]:
    """返回当前运行形态的可执行文件路径与启动参数（兼容源码与打包 EXE）。"""
    if st.IS_FROZEN:
        return str(Path(sys.executable).resolve()), ""
    return _pythonw_exe(), f'"{st.ENTRY_SCRIPT.resolve()}"'


def _desktop_shortcut_path() -> Path:
    return Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop" / "轻舟.lnk"


def _startmenu_shortcut_path() -> Path:
    appdata = os.environ.get("APPDATA", str(Path.home()))
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "轻舟.lnk"


def get_autostart() -> bool:
    if not st._is_windows():
        return False
    import winreg

    key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ) as key:
            for name in (st.AUTOSTART_NAME, st.LEGACY_AUTOSTART_NAME):
                try:
                    winreg.QueryValueEx(key, name)
                    return True
                except FileNotFoundError:
                    continue
    except Exception:
        pass
    return False


def set_autostart(enable: bool) -> dict:
    if not st._is_windows():
        return {"ok": False, "error": "开机自启仅支持 Windows"}
    import winreg

    key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
            if enable:
                exe, args = _launch_target()
                cmd = f'"{exe}" {args}' if args else f'"{exe}"'
                winreg.SetValueEx(key, st.AUTOSTART_NAME, 0, winreg.REG_SZ, cmd)
                try:
                    winreg.DeleteValue(key, st.LEGACY_AUTOSTART_NAME)
                except FileNotFoundError:
                    pass
            else:
                for name in (st.AUTOSTART_NAME, st.LEGACY_AUTOSTART_NAME):
                    try:
                        winreg.DeleteValue(key, name)
                    except FileNotFoundError:
                        pass
        return {"ok": True, "autostart": get_autostart()}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def create_shortcuts() -> dict:
    if not st._is_windows():
        return {"ok": False, "error": "仅支持 Windows 创建快捷方式"}
    try:
        icon = ensure_xidu_icon()
        exe, args = _launch_target()
        target_ps = exe.replace("'", "''")
        args_ps = args.replace("'", "''")
        workdir = str(st.BASE_DIR).replace("'", "''")
        ico = (f"{exe},0" if st.IS_FROZEN else str(icon)).replace("'", "''")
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


def is_admin() -> bool:
    global _is_admin_cached
    if not st._is_windows():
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


def _is_pid_alive(pid: int) -> bool:
    if not pid or pid <= 0:
        return False
    if not st._is_windows():
        try:
            os.kill(pid, 0)
            return True
        except Exception:
            return False
    try:
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        h = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not h:
            return False
        try:
            code = ctypes.c_ulong(0)
            ok = ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
            return bool(ok and code.value == STILL_ACTIVE)
        finally:
            ctypes.windll.kernel32.CloseHandle(h)
    except Exception:
        return False


def run_tun_core_helper(spec_path: str) -> None:
    """独立提权内核守护进程：无界面、仅托管管理员权限 mihomo.exe，随主程序退出或停止信号自动清理。"""
    sp = Path(spec_path) if spec_path else st.CORE_HELPER_SPEC_FILE
    if not sp.exists():
        return
    try:
        spec = json.loads(sp.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return
    finally:
        try:
            sp.unlink()
        except Exception:
            pass

    parent_pid = int(spec.get("parent_pid") or 0)
    core_exe = st.CORE_EXE if st.CORE_EXE.exists() else Path(str(spec.get("core_exe") or ""))
    if not core_exe.exists() or core_exe.name.lower() != "mihomo.exe":
        return
    config_dir = Path(str(spec.get("config_dir") or st.CONFIG_DIR))
    config_file = Path(str(spec.get("config_file") or st.CONFIG_FILE))
    log_file = Path(str(spec.get("log_file") or st.LOG_FILE))
    pid_file = Path(str(spec.get("pid_file") or st.PID_FILE))
    stop_file = Path(str(spec.get("stop_file") or st.CORE_STOP_FILE))
    ext_ctl = str(spec.get("ext_ctl") or f"{st.MIHOMO_HOST}:{st.MIHOMO_PORT}")
    secret = str(spec.get("secret") or "")

    try:
        if stop_file.exists():
            stop_file.unlink()
    except Exception:
        pass

    config_dir.mkdir(parents=True, exist_ok=True)
    log_fh = None
    proc = None
    try:
        log_fh = open(log_file, "w", encoding="utf-8", errors="replace")
        creationflags = subprocess.CREATE_NO_WINDOW if st._is_windows() else 0
        cmd = [
            str(core_exe),
            "-d",
            str(config_dir),
            "-f",
            str(config_file),
            "-ext-ctl",
            ext_ctl,
        ]
        if secret:
            cmd.extend(["-secret", secret])
        proc = subprocess.Popen(
            cmd,
            stdout=log_fh,
            stderr=subprocess.STDOUT,
            creationflags=creationflags,
        )
        try:
            pid_file.write_text(str(proc.pid), encoding="utf-8")
        except Exception:
            pass

        while True:
            if proc.poll() is not None:
                break
            if stop_file.exists():
                break
            if parent_pid > 0 and not _is_pid_alive(parent_pid):
                break
            time.sleep(0.25)
    except Exception:
        pass
    finally:
        # 退出前优先通过 API 关闭虚拟网卡，确保 Wintun 适配器干净卸载
        try:
            headers = {"Content-Type": "application/json"}
            if secret:
                headers["Authorization"] = f"Bearer {secret}"
            req = urllib.request.Request(
                f"http://{ext_ctl}/configs",
                data=json.dumps({"tun": {"enable": False}}).encode("utf-8"),
                headers=headers,
                method="PATCH",
            )
            with st.DIRECT_OPENER.open(req, timeout=1.5):
                pass
            time.sleep(0.15)
        except Exception:
            pass
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        if log_fh is not None:
            try:
                log_fh.close()
            except Exception:
                pass
        for f in (pid_file, stop_file):
            try:
                if f.exists():
                    f.unlink()
            except Exception:
                pass


def _start_elevated_core_helper() -> dict:
    """不重启轻舟主程序，仅以管理员权限独立拉起 mihomo 内核守护进程。"""
    if not st._is_windows():
        return {"ok": False, "error": "仅支持 Windows"}
    if not st.CORE_EXE.exists():
        return {"ok": False, "error": f"未找到内核文件：{st.CORE_EXE}"}
    if not st.CONFIG_FILE.exists():
        return {"ok": False, "error": "尚未导入订阅"}

    stop_core()
    kill_stale_mihomo()
    cleanup_bad_geoip()
    if not st._is_port_free(st.MIHOMO_HOST, st.MIHOMO_PORT):
        st.MIHOMO_PORT = st._find_free_port(st.MIHOMO_HOST, st.MIHOMO_PORT + 1)
        st.MIHOMO_API = "http://" + f"{st.MIHOMO_HOST}:{st.MIHOMO_PORT}"

    try:
        st.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        if st.CORE_STOP_FILE.exists():
            st.CORE_STOP_FILE.unlink()
        spec = {
            "parent_pid": os.getpid(),
            "core_exe": str(st.CORE_EXE),
            "config_dir": str(st.CONFIG_DIR),
            "config_file": str(st.CONFIG_FILE),
            "log_file": str(st.LOG_FILE),
            "pid_file": str(st.PID_FILE),
            "stop_file": str(st.CORE_STOP_FILE),
            "ext_ctl": f"{st.MIHOMO_HOST}:{st.MIHOMO_PORT}",
            "secret": st.MIHOMO_SECRET,
        }
        st.CORE_HELPER_SPEC_FILE.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        return {"ok": False, "error": f"准备提权内核参数失败：{e}"}

    exe, base_args = _launch_target()
    spec_arg = f'--tun-core-helper "{st.CORE_HELPER_SPEC_FILE}"'
    helper_args = f"{base_args} {spec_arg}".strip() if base_args else spec_arg

    try:
        ctypes.windll.user32.AllowSetForegroundWindow(0xFFFFFFFF)
    except Exception:
        pass

    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, helper_args, str(st.BASE_DIR), 0)
    if rc <= 32:
        try:
            if st.CORE_HELPER_SPEC_FILE.exists():
                st.CORE_HELPER_SPEC_FILE.unlink()
        except Exception:
            pass
        return {"ok": False, "cancelled": True, "error": "已取消管理员授权，已自动恢复原连接"}

    for _ in range(48):
        try:
            cfg = mihomo_request("GET", "/configs", timeout=1.0)
            st._update_proxy_port_from_cfg(cfg)
            st.core_elevated = True
            st.core_start_ts = time.time()
            return {"ok": True, "elevated": True}
        except Exception:
            pass
        time.sleep(0.25)

    return {"ok": False, "error": "提权内核启动超时，请检查运行日志或安全软件拦截"}


def set_tun(enable: bool) -> dict:
    if not st.tun_lock.acquire(blocking=False):
        return {"ok": False, "error": "虚拟网卡正在切换中，请稍候"}
    try:
        if not is_api_online():
            return {"ok": False, "error": "请先点击「立即连接」启动内核"}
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

        # 记住当前模式与局域网设置，若需内核无缝提权切换则自动无感还原
        prev_mode = None
        prev_lan = None
        if enable:
            try:
                cur_cfg = mihomo_request("GET", "/configs", timeout=2.0)
                prev_mode = cur_cfg.get("mode")
                prev_lan = cur_cfg.get("allow-lan")
            except Exception:
                pass

        # 1) 优先直接热切换：若主程序或当前内核已有管理员权限，0.5 秒内无缝完成，零弹窗零断连
        try:
            mihomo_request("PATCH", "/configs", payload, timeout=5)
            time.sleep(0.45)
            active = _check_tun_active()
        except Exception:
            active = False

        # 2) 开启 TUN 但当前内核无管理员权限：绝不重启轻舟主程序，仅无缝替换内核为提权内核
        if enable and not active:
            from .subs_rules import enforce_pinned_hk_node

            if is_admin():
                stop_core()
                kill_stale_mihomo()
                r = start_core()
            else:
                r = _start_elevated_core_helper()
                if not r.get("ok"):
                    # 用户取消授权或提权失败时，立刻恢复普通内核，避免断网
                    restore = start_core()
                    if restore.get("ok"):
                        enforce_pinned_hk_node(force_hk=False)
                        restore_patch = {}
                        if prev_mode in ("rule", "global", "direct"):
                            restore_patch["mode"] = prev_mode
                        if isinstance(prev_lan, bool):
                            restore_patch["allow-lan"] = prev_lan
                        if restore_patch:
                            try:
                                mihomo_request("PATCH", "/configs", restore_patch, timeout=3)
                            except Exception:
                                pass
                    return r

            if r.get("ok"):
                enforce_pinned_hk_node(force_hk=False)
                patch_after = dict(payload)
                if prev_mode in ("rule", "global", "direct"):
                    patch_after["mode"] = prev_mode
                if isinstance(prev_lan, bool):
                    patch_after["allow-lan"] = prev_lan
                mihomo_request("PATCH", "/configs", patch_after, timeout=5)
                time.sleep(0.55)
                active = _check_tun_active()

        if enable and not active:
            return {"ok": False, "error": "虚拟网卡启动失败，请检查系统安全软件或查看运行日志"}

        with st.stats_lock:
            st.live_state["tun_enabled"] = bool(active)
        prefs = st.load_prefs()
        prefs["tun_enabled"] = bool(active)
        st.save_prefs(prefs)
        return {"ok": True, "tun_enabled": bool(active)}
    except Exception as e:
        return {"ok": False, "error": f"切换虚拟网卡失败：{e}"}
    finally:
        st.tun_lock.release()


def relaunch_as_admin(enable_tun_after: bool = False) -> dict:
    if not st._is_windows():
        return {"ok": False, "error": "仅支持 Windows"}
    try:
        if enable_tun_after:
            prefs = st.load_prefs()
            prefs["pending_tun_on"] = True
            st.save_prefs(prefs)
        exe, args = _launch_target()
        elevated_args = f"{args} --elevated-relaunch".strip() if args else "--elevated-relaunch"
        # 先申请提权，用户点「否」或取消时绝不中断当前内核连接或关闭软件
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, elevated_args, str(st.BASE_DIR), 1)
        if rc > 32:
            from .desktop_shell import shutdown_all

            # 立即释放单实例 Mutex，并短暂延迟后关闭旧进程让位给新提权进程
            st._release_single_instance_mutex()
            threading.Timer(0.15, shutdown_all).start()
            return {"ok": True}
        if enable_tun_after:
            prefs = st.load_prefs()
            prefs["pending_tun_on"] = False
            st.save_prefs(prefs)
        return {"ok": False, "error": "已取消管理员授权，当前连接保持不变"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def _git_gh_proxy_key() -> str:
    return "http." + "https" + "://github.com.proxy"


def get_git_github_proxy() -> str:
    try:
        creationflags = subprocess.CREATE_NO_WINDOW if st._is_windows() else 0
        res = subprocess.run(
            ["git", "config", "--global", "--get", _git_gh_proxy_key()],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=2.5,
            creationflags=creationflags,
        )
        if res.returncode == 0:
            return (res.stdout or "").strip()
    except Exception:
        pass
    return ""


def set_git_github_proxy(enable: bool) -> dict:
    creationflags = subprocess.CREATE_NO_WINDOW if st._is_windows() else 0
    key = _git_gh_proxy_key()
    try:
        if enable:
            val = "http" + "://" + st.get_proxy_addr()
            res = subprocess.run(
                ["git", "config", "--global", key, val],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=3.5,
                creationflags=creationflags,
            )
            if res.returncode != 0:
                return {"ok": False, "error": (res.stdout or "写入 Git 全局配置失败").strip()}
            return {"ok": True, "git_proxy_enabled": True, "git_proxy": val}
        else:
            subprocess.run(
                ["git", "config", "--global", "--unset-all", key],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3.5,
                creationflags=creationflags,
            )
            return {"ok": True, "git_proxy_enabled": False, "git_proxy": ""}
    except FileNotFoundError:
        return {"ok": False, "error": "未检测到本地 Git 命令行工具"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def get_settings_info() -> dict:
    prefs = st.load_prefs()
    allow_lan = False
    if is_api_online():
        try:
            cfg = mihomo_request("GET", "/configs", timeout=1.0)
            allow_lan = bool(cfg.get("allow-lan", False))
            st._update_proxy_port_from_cfg(cfg)
        except Exception:
            pass
    git_px = get_git_github_proxy()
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
        "sub_auto_refresh_hours": int(prefs.get("sub_auto_refresh_hours", 0) or 0),
        "git_proxy_enabled": bool(git_px),
        "git_proxy": git_px,
        "allow_lan": allow_lan,
        "lan_ip": st.get_lan_ip(force=True),
        "proxy_addr": st.get_proxy_addr(),
        "proxy_port": st.get_proxy_port(),
        "icon_exists": st.ICON_FILE.exists(),
        "shortcut_exists": _desktop_shortcut_path().exists(),
    }


def set_fav_nodes(fav_nodes=None, node_sort=None) -> dict:
    prefs = st.load_prefs()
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
    st.save_prefs(prefs)
    return {
        "ok": True,
        "fav_nodes": list(prefs.get("fav_nodes") or []),
        "node_sort": prefs.get("node_sort", "default"),
    }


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
    if not st._is_windows() or not pid:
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
    if st._is_windows():
        try:
            app_bytes = _get_pid_working_set_bytes(os.getpid())
            app_mb = round(app_bytes / (1024 * 1024), 1)
            with st.core_lock:
                core_pid = st.core_proc.pid if (st.core_proc is not None and st.core_proc.poll() is None) else 0
            if core_pid:
                core_bytes = _get_pid_working_set_bytes(core_pid)
                core_mb = round(core_bytes / (1024 * 1024), 1)
        except Exception:
            pass
    return {"core_mb": core_mb, "app_mb": app_mb, "total_mb": round(core_mb + app_mb, 1)}


def close_mihomo_connections(conn_id: str = "", close_all: bool = False) -> dict:
    if not is_api_online():
        return {"ok": False, "error": "内核尚未启动"}
    try:
        if close_all:
            mihomo_request("DELETE", "/connections", timeout=3.0)
            return {"ok": True, "closed_all": True}
        cid = str(conn_id or "").strip()
        if not cid or "/" in cid or "\\" in cid:
            return {"ok": False, "error": "无效的连接 ID"}
        mihomo_request("DELETE", f"/connections/{urllib.parse.quote(cid, safe='')}", timeout=2.5)
        with st.stats_lock:
            st.live_state["conns"] = [c for c in st.live_state["conns"] if c.get("id") != cid]
        return {"ok": True, "id": cid}
    except Exception as e:
        return {"ok": False, "error": f"断开连接失败：{e}"}


def _refresh_wininet():
    if not st._is_windows():
        return
    try:
        fn = ctypes.windll.wininet.InternetSetOptionW
        fn(0, 39, 0, 0)
        fn(0, 37, 0, 0)
    except Exception:
        pass


def get_sysproxy_status(force: bool = False) -> dict:
    global _sysproxy_cache
    if not st._is_windows():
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
    if not st._is_windows():
        return {"ok": False, "error": "系统代理开关仅支持 Windows"}
    import winreg

    target_server = server or st.get_proxy_addr()
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
    with st.sysproxy_lock:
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
                    winreg.SetValueEx(key, "ProxyOverride", 0, winreg.REG_SZ, st.PROXY_OVERRIDE)
            _sysproxy_cache = (None, 0.0)
            _refresh_wininet()
            return {"ok": True, **get_sysproxy_status(force=True)}
        except Exception as e:
            return {"ok": False, "error": str(e)}


def mihomo_request(method: str, path: str, data: dict | None = None, timeout: float = 5.0):
    url = f"{st.MIHOMO_API}{path}"
    headers = {"Content-Type": "application/json"}
    if st.MIHOMO_SECRET:
        headers["Authorization"] = f"Bearer {st.MIHOMO_SECRET}"
    body = json.dumps(data).encode("utf-8") if data is not None else None
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    with st.DIRECT_OPENER.open(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw) if raw else {}


def is_api_online() -> bool:
    try:
        mihomo_request("GET", "/configs", timeout=1.0)
        return True
    except Exception:
        return False


def is_core_running() -> bool:
    with st.core_lock:
        if st.core_proc is not None and st.core_proc.poll() is None:
            return True
        elevated = bool(st.core_elevated)
    if elevated:
        if is_api_online():
            return True
        st.core_elevated = False
    return False


def read_logs(max_lines: int = 120) -> str:
    if not st.LOG_FILE.exists():
        return "暂无日志。启动连接后会记录运行输出。"
    try:
        with open(st.LOG_FILE, "r", encoding="utf-8", errors="replace") as f:
            tail = deque(f, maxlen=max_lines)
        text = "".join(tail).rstrip("\r\n")
        return text if text else "暂无日志输出。"
    except Exception as e:
        return f"读取日志失败：{e}"


def _save_core_pid(pid: int):
    try:
        st.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        st.PID_FILE.write_text(str(int(pid)), encoding="utf-8")
    except Exception:
        pass


def _clear_core_pid():
    try:
        if st.PID_FILE.exists():
            st.PID_FILE.unlink()
    except Exception:
        pass


def kill_stale_mihomo():
    """仅按记录的 PID 精确清理轻舟自身遗留的 mihomo 进程，避免误杀其他客户端内核。"""
    if not st._is_windows() or not st.PID_FILE.exists():
        return
    try:
        raw = st.PID_FILE.read_text(encoding="utf-8", errors="ignore").strip()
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
    geoip_path = st.CONFIG_DIR / "geoip.metadb"
    if not geoip_path.exists():
        return
    need_remove = False
    try:
        if geoip_path.stat().st_size < 1024 * 100:
            need_remove = True
        elif st.LOG_FILE.exists():
            txt = st.LOG_FILE.read_text(encoding="utf-8", errors="replace")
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
    if is_admin() or not st.CONFIG_FILE.exists():
        return
    try:
        text = st.CONFIG_FILE.read_text(encoding="utf-8", errors="replace")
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
            st.CONFIG_FILE.write_text("".join(lines), encoding="utf-8")
    except Exception:
        pass


def start_core() -> dict:
    with st.core_lock:
        if ((st.core_proc is not None and st.core_proc.poll() is None) or st.core_elevated) and is_api_online():
            return {"ok": True, "message": "内核已在运行"}
        st.core_elevated = False
        if not st.CORE_EXE.exists():
            return {"ok": False, "error": f"未找到内核文件：{st.CORE_EXE}"}
        if not st.CONFIG_FILE.exists():
            return {"ok": False, "need_subscription": True, "error": "尚未导入订阅，请先前往「订阅与规则」粘贴订阅链接"}
        _sanitize_non_admin_tun_config()
        kill_stale_mihomo()
        cleanup_bad_geoip()
        try:
            if st.CORE_STOP_FILE.exists():
                st.CORE_STOP_FILE.unlink()
        except Exception:
            pass
        if not st._is_port_free(st.MIHOMO_HOST, st.MIHOMO_PORT):
            st.MIHOMO_PORT = st._find_free_port(st.MIHOMO_HOST, st.MIHOMO_PORT + 1)
            st.MIHOMO_API = "http://" + f"{st.MIHOMO_HOST}:{st.MIHOMO_PORT}"
        try:
            st.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            if st.core_log_handle:
                try:
                    st.core_log_handle.close()
                except Exception:
                    pass
            st.core_log_handle = open(st.LOG_FILE, "w", encoding="utf-8", errors="replace")
            creationflags = subprocess.CREATE_NO_WINDOW if st._is_windows() else 0
            cmd = [
                str(st.CORE_EXE),
                "-d",
                str(st.CONFIG_DIR),
                "-f",
                str(st.CONFIG_FILE),
                "-ext-ctl",
                f"{st.MIHOMO_HOST}:{st.MIHOMO_PORT}",
            ]
            if st.MIHOMO_SECRET:
                cmd.extend(["-secret", st.MIHOMO_SECRET])
            st.core_proc = subprocess.Popen(
                cmd,
                stdout=st.core_log_handle,
                stderr=subprocess.STDOUT,
                creationflags=creationflags,
            )
            _save_core_pid(st.core_proc.pid)
            for _ in range(40):
                if st.core_proc.poll() is not None:
                    _clear_core_pid()
                    return {"ok": False, "error": "内核启动失败，请点击「工具 → 运行日志」查看原因"}
                try:
                    cfg = mihomo_request("GET", "/configs", timeout=1.0)
                    st._update_proxy_port_from_cfg(cfg)
                    st.core_start_ts = time.time()
                    return {"ok": True, "pid": st.core_proc.pid, "ctl_port": st.MIHOMO_PORT, "proxy_addr": st.get_proxy_addr()}
                except Exception:
                    pass
                time.sleep(0.25)
            return {"ok": True, "pid": st.core_proc.pid, "warning": "内核仍在初始化，请稍候刷新。"}
        except Exception as e:
            _clear_core_pid()
            return {"ok": False, "error": f"启动内核异常：{e}"}


def stop_core() -> dict:
    try:
        if is_api_online():
            mihomo_request("PATCH", "/configs", {"tun": {"enable": False}}, timeout=1.5)
            time.sleep(0.2)
    except Exception:
        pass
    was_elevated = bool(st.core_elevated)
    if was_elevated or (st.core_proc is None and is_api_online()):
        try:
            st.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            st.CORE_STOP_FILE.write_text("stop", encoding="utf-8")
            for _ in range(16):
                if not is_api_online():
                    break
                time.sleep(0.25)
        except Exception:
            pass
    with st.core_lock:
        if st.core_proc is not None and st.core_proc.poll() is None:
            try:
                st.core_proc.terminate()
                st.core_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                st.core_proc.kill()
        st.core_proc = None
        st.core_elevated = False
        st.core_start_ts = None
        with st.stats_lock:
            st.live_state["current_node"] = ""
            st.live_state["tun_enabled"] = False
        if st.core_log_handle:
            try:
                st.core_log_handle.close()
            except Exception:
                pass
            st.core_log_handle = None
        _clear_core_pid()
    try:
        kill_stale_mihomo()
    except Exception:
        pass
    try:
        if st.CORE_STOP_FILE.exists():
            st.CORE_STOP_FILE.unlink()
    except Exception:
        pass
    try:
        prefs = st.load_prefs()
        if prefs.get("tun_enabled") or prefs.get("pending_tun_on"):
            prefs["tun_enabled"] = False
            prefs["pending_tun_on"] = False
            st.save_prefs(prefs)
    except Exception:
        pass
    return {"ok": True}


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
        with st.DIRECT_OPENER.open(req, timeout=timeout) as resp:
            return _read_resp_bounded(resp, max_bytes), dict(resp.headers.items()), False
    except Exception as direct_err:
        if not is_api_online():
            raise direct_err
        proxy_addr = st.get_proxy_addr()
        proxy_opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy_addr, "https": proxy_addr}))
        req_retry = urllib.request.Request(url, headers=headers)
        with proxy_opener.open(req_retry, timeout=timeout) as resp:
            return _read_resp_bounded(resp, max_bytes), dict(resp.headers.items()), True
