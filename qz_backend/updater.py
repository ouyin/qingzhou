import ctypes
import hashlib
import json
import os
import re
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from . import core_sys as cs
from . import state as st

# ==============================================================================
# 轻舟 — 应用内自动检查更新、流式下载、双阶段 SHA256 校验与 UAC 覆盖安装
# ==============================================================================
MAX_UPDATE_BYTES = 160 * 1024 * 1024
_update_dl_lock = threading.Lock()
_update_cancel_ev = threading.Event()
_last_update_manifest: dict | None = None
_update_task = {
    "state": "idle",
    "kind": "installer",
    "version": "",
    "tag": "",
    "filename": "",
    "downloaded_bytes": 0,
    "total_bytes": 0,
    "percent": 0.0,
    "speed_bps": 0,
    "via_proxy": False,
    "expected_sha256": "",
    "actual_sha256": "",
    "sha256_verified": False,
    "file_path": "",
    "error": "",
}


def _get_update_manifest_urls() -> list[str]:
    if st.UPDATE_MANIFEST_URL:
        return [st.UPDATE_MANIFEST_URL]
    try:
        if st.PREFS_FILE.exists():
            prefs = json.loads(st.PREFS_FILE.read_text(encoding="utf-8"))
            url = str(prefs.get("update_url", "")).strip()
            if url:
                return [url]
    except Exception:
        pass
    return list(st.DEFAULT_UPDATE_URLS)


def check_for_update(timeout: float = 6.0) -> dict:
    global _last_update_manifest
    urls = _get_update_manifest_urls()
    data = None
    last_err = ""
    for manifest_url in urls:
        try:
            raw_text, _hdrs, _via_proxy = cs._fetch_url_with_fallback(
                manifest_url,
                {"User-Agent": f"Qingzhou/{st.APP_VERSION}"},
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
            "current_version": st.APP_VERSION,
            "has_update": False,
            "error": "无法连接更新源，请先开启代理连接或稍后重试" + (f"（{last_err}）" if last_err else ""),
        }

    latest_ver = str(data.get("version", "")).strip().lstrip("vV")
    has_update = bool(latest_ver) and st._parse_semver(latest_ver) > st._parse_semver(st.APP_VERSION)
    platforms = data.get("platforms") or {}
    res = {
        "ok": True,
        "current_version": st.APP_VERSION,
        "latest_version": latest_ver,
        "tag": data.get("tag") or (f"v{latest_ver}" if latest_ver else ""),
        "has_update": has_update,
        "force_update": bool(data.get("force_update", False)),
        "notes": data.get("notes", ""),
        "release_url": data.get("release_url", ""),
        "installer": platforms.get("windows-x86_64"),
        "portable": platforms.get("windows-x86_64-portable"),
        "download_task": get_update_download_status(),
    }
    with _update_dl_lock:
        _last_update_manifest = dict(res)
    return res


def _is_trusted_update_url(url_str: str) -> bool:
    parsed = urllib.parse.urlparse(str(url_str or "").strip())
    if parsed.scheme != "https" or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    trusted_hosts = {
        "github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
        f"{st.REPO_OWNER}.github.io".lower(),
    }
    for m_url in _get_update_manifest_urls():
        mh = urllib.parse.urlparse(m_url).hostname
        if mh:
            trusted_hosts.add(mh.lower())
    return host in trusted_hosts


def _compute_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def get_update_download_status() -> dict:
    with _update_dl_lock:
        snap = dict(_update_task)
    snap.pop("file_path", None)
    snap["ok"] = True
    return snap


def cancel_update_download() -> dict:
    _update_cancel_ev.set()
    with _update_dl_lock:
        if _update_task["state"] in ("downloading", "verifying"):
            _update_task["state"] = "cancelled"
            _update_task["speed_bps"] = 0
            _update_task["error"] = "已取消下载"
    return get_update_download_status()


def start_update_download(kind: str = "installer") -> dict:
    target_kind = "portable" if str(kind or "").strip().lower() == "portable" else "installer"
    with _update_dl_lock:
        if _update_task["state"] in ("downloading", "verifying"):
            return get_update_download_status()
        manifest = dict(_last_update_manifest) if _last_update_manifest else None

    if not manifest:
        chk = check_for_update(timeout=6.0)
        if not chk.get("ok"):
            return {"ok": False, "error": chk.get("error") or "拉取更新清单失败"}
        manifest = chk

    asset = manifest.get(target_kind)
    if not isinstance(asset, dict) or not asset.get("url"):
        return {"ok": False, "error": "更新清单中未找到对应的安装包信息"}

    dl_url = str(asset.get("url") or "").strip()
    if not _is_trusted_update_url(dl_url):
        return {"ok": False, "error": "安装包下载地址不在受信任的发布域名内，已拦截"}

    expected_sha = str(asset.get("sha256") or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected_sha):
        return {"ok": False, "error": "更新清单缺少有效的 64 位 SHA256 校验值，已拒绝下载"}

    raw_name = str(asset.get("filename") or urllib.parse.urlparse(dl_url).path.rsplit("/", 1)[-1] or "").strip()
    safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", Path(raw_name).name)
    expected_ext = ".zip" if target_kind == "portable" else ".exe"
    if not safe_name.lower().endswith(expected_ext):
        ver_tag = manifest.get("latest_version") or "latest"
        safe_name = f"Qingzhou-Update-{ver_tag}{expected_ext}"

    st.UPDATES_DIR.mkdir(parents=True, exist_ok=True)
    final_path = st.UPDATES_DIR / safe_name
    part_path = st.UPDATES_DIR / (safe_name + ".part")
    expected_size = int(asset.get("size_bytes") or 0)
    if expected_size > MAX_UPDATE_BYTES:
        return {"ok": False, "error": "安装包体积超过安全上限"}

    # 若本地已存在同名安装包且 SHA256 完全一致，直接复用秒级就绪
    if final_path.exists():
        try:
            if (not expected_size or final_path.stat().st_size == expected_size) and _compute_file_sha256(final_path) == expected_sha:
                fsize = final_path.stat().st_size
                with _update_dl_lock:
                    _update_task.update(
                        {
                            "state": "ready",
                            "kind": target_kind,
                            "version": str(manifest.get("latest_version") or ""),
                            "tag": str(manifest.get("tag") or ""),
                            "filename": safe_name,
                            "downloaded_bytes": fsize,
                            "total_bytes": fsize,
                            "percent": 100.0,
                            "speed_bps": 0,
                            "via_proxy": False,
                            "expected_sha256": expected_sha,
                            "actual_sha256": expected_sha,
                            "sha256_verified": True,
                            "file_path": str(final_path),
                            "error": "",
                        }
                    )
                return get_update_download_status()
        except Exception:
            pass

    _update_cancel_ev.clear()
    with _update_dl_lock:
        _update_task.update(
            {
                "state": "downloading",
                "kind": target_kind,
                "version": str(manifest.get("latest_version") or ""),
                "tag": str(manifest.get("tag") or ""),
                "filename": safe_name,
                "downloaded_bytes": 0,
                "total_bytes": expected_size,
                "percent": 0.0,
                "speed_bps": 0,
                "via_proxy": False,
                "expected_sha256": expected_sha,
                "actual_sha256": "",
                "sha256_verified": False,
                "file_path": "",
                "error": "",
            }
        )

    def _worker():
        try:
            try:
                if part_path.exists():
                    part_path.unlink()
            except Exception:
                pass

            openers = []
            if cs.is_api_online():
                p_addr = st.get_proxy_addr()
                px_op = urllib.request.build_opener(urllib.request.ProxyHandler({"http": p_addr, "https": p_addr}))
                openers.append((px_op, True))
            openers.append((st.DIRECT_OPENER, False))

            resp = None
            used_proxy = False
            last_open_err = None
            headers = {"User-Agent": f"Qingzhou-Updater/{st.APP_VERSION}"}
            for op, is_px in openers:
                if _update_cancel_ev.is_set():
                    break
                try:
                    req = urllib.request.Request(dl_url, headers=headers)
                    resp = op.open(req, timeout=20.0)
                    used_proxy = is_px
                    break
                except Exception as e:
                    last_open_err = e
                    continue

            if _update_cancel_ev.is_set():
                with _update_dl_lock:
                    _update_task["state"] = "cancelled"
                    _update_task["error"] = "已取消下载"
                return

            if resp is None:
                raise RuntimeError(f"无法连接下载源：{last_open_err or '连接超时'}")

            with resp:
                cl_hdr = resp.headers.get("Content-Length")
                tot = int(cl_hdr) if (cl_hdr and cl_hdr.isdigit()) else expected_size
                if tot > MAX_UPDATE_BYTES:
                    raise ValueError("远程文件大小超过安全上限（160 MB）")
                with _update_dl_lock:
                    _update_task["via_proxy"] = used_proxy
                    if tot > 0:
                        _update_task["total_bytes"] = tot

                hasher = hashlib.sha256()
                got = 0
                t_start = time.perf_counter()
                t_last_ui = t_start
                bytes_last_ui = 0
                spd_ema = 0.0

                with open(part_path, "wb") as wf:
                    while True:
                        if _update_cancel_ev.is_set():
                            break
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        got += len(chunk)
                        if got > MAX_UPDATE_BYTES:
                            raise ValueError("下载数据超过安全上限（160 MB）")
                        wf.write(chunk)
                        hasher.update(chunk)

                        now_p = time.perf_counter()
                        dt_ui = now_p - t_last_ui
                        if dt_ui >= 0.14:
                            inst_spd = (got - bytes_last_ui) / dt_ui
                            spd_ema = inst_spd if spd_ema <= 0 else (spd_ema * 0.65 + inst_spd * 0.35)
                            t_last_ui = now_p
                            bytes_last_ui = got
                            pct = min(99.5, round((got / tot) * 100.0, 1)) if tot > 0 else 0.0
                            with _update_dl_lock:
                                _update_task["downloaded_bytes"] = got
                                _update_task["percent"] = pct
                                _update_task["speed_bps"] = int(round(spd_ema))

            if _update_cancel_ev.is_set():
                try:
                    if part_path.exists():
                        part_path.unlink()
                except Exception:
                    pass
                with _update_dl_lock:
                    _update_task["state"] = "cancelled"
                    _update_task["speed_bps"] = 0
                    _update_task["error"] = "已取消下载"
                return

            with _update_dl_lock:
                _update_task["state"] = "verifying"
                _update_task["downloaded_bytes"] = got
                _update_task["percent"] = 99.8
                _update_task["speed_bps"] = 0

            if expected_size > 0 and got != expected_size:
                try:
                    part_path.unlink()
                except Exception:
                    pass
                raise ValueError(f"文件大小不完整（已下 {got} B / 预期 {expected_size} B）")

            actual_sha = hasher.hexdigest().lower()
            if actual_sha != expected_sha:
                try:
                    part_path.unlink()
                except Exception:
                    pass
                raise ValueError("SHA256 完整性校验不一致，已自动清理异常文件")

            os.replace(part_path, final_path)
            # 自动清理旧版本的安装包缓存，避免占用磁盘空间
            for old_f in st.UPDATES_DIR.iterdir():
                if old_f.is_file() and old_f.name != final_path.name:
                    try:
                        old_f.unlink()
                    except Exception:
                        pass

            # 留出短暂缓冲，让 Windows Defender/NTFS 释放刚落盘 exe 的扫描句柄后再通知前端就绪
            time.sleep(0.45)

            with _update_dl_lock:
                _update_task.update(
                    {
                        "state": "ready",
                        "downloaded_bytes": got,
                        "total_bytes": got,
                        "percent": 100.0,
                        "speed_bps": 0,
                        "actual_sha256": actual_sha,
                        "sha256_verified": True,
                        "file_path": str(final_path),
                        "error": "",
                    }
                )
        except Exception as exc:
            try:
                if part_path.exists():
                    part_path.unlink()
            except Exception:
                pass
            with _update_dl_lock:
                if _update_task["state"] != "cancelled":
                    _update_task["state"] = "error"
                    _update_task["speed_bps"] = 0
                    _update_task["error"] = str(exc)

    threading.Thread(target=_worker, daemon=True).start()
    return get_update_download_status()


def reveal_downloaded_update() -> dict:
    if not st._is_windows():
        return {"ok": False, "error": "仅支持 Windows"}
    with _update_dl_lock:
        fpath_str = _update_task.get("file_path", "")
    if not fpath_str or not Path(fpath_str).exists():
        return {"ok": False, "error": "尚未找到已下载的安装包"}
    try:
        subprocess.Popen(["explorer.exe", f"/select,{Path(fpath_str).resolve()}"])
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def install_downloaded_update(silent: bool = True) -> dict:
    """二次核验本地安装包 SHA256 后，拉起 Windows UAC 覆盖安装并优雅退出当前轻舟进程。"""
    if not st._is_windows():
        return {"ok": False, "error": "仅支持 Windows 自动覆盖更新"}
    with _update_dl_lock:
        cur_state = _update_task.get("state")
        kind = _update_task.get("kind")
        fpath_str = _update_task.get("file_path", "")
        exp_sha = _update_task.get("expected_sha256", "")
    if cur_state not in ("ready", "installing") or not fpath_str:
        return {"ok": False, "error": "安装包尚未准备就绪，请先下载并完成校验"}
    fpath = Path(fpath_str)
    if not fpath.exists():
        return {"ok": False, "error": "本地安装包文件已被移除，请重新下载"}
    if kind == "portable" or fpath.suffix.lower() == ".zip":
        return reveal_downloaded_update()

    # 执行前再次校验磁盘文件 SHA256，防止下载后被篡改（TOCTOU 防护）
    try:
        disk_sha = _compute_file_sha256(fpath)
    except Exception as e:
        return {"ok": False, "error": f"读取安装包失败：{e}"}
    if not exp_sha or disk_sha != exp_sha.lower():
        try:
            fpath.unlink()
        except Exception:
            pass
        with _update_dl_lock:
            _update_task["state"] = "error"
            _update_task["sha256_verified"] = False
            _update_task["error"] = "安装前二次 SHA256 校验未通过，已拦截执行"
        return {"ok": False, "error": "安装前二次 SHA256 校验未通过，已拦截执行"}

    params = "/SILENT /CLOSEAPPLICATIONS" if silent else "/CLOSEAPPLICATIONS"
    try:
        try:
            # 允许后台线程拉起的 UAC 提权窗口与安装向导置顶显示，避免在任务栏静默闪烁
            ctypes.windll.user32.AllowSetForegroundWindow(ctypes.c_uint(0xFFFFFFFF))
        except Exception:
            pass

        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        shell32.ShellExecuteW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_int,
        ]
        shell32.ShellExecuteW.restype = ctypes.c_void_p

        exe_path = str(fpath.resolve())
        work_dir = str(fpath.parent.resolve())
        ret_code = 0
        last_err = 0
        # 刚下载完的 exe 可能正被 Windows Defender 扫描占用，遇非用户取消的瞬时错误自动退避重试
        for attempt in range(4):
            ctypes.set_last_error(0)
            ret = shell32.ShellExecuteW(None, "runas", exe_path, params, work_dir, 1)
            ret_code = int(ret or 0)
            last_err = ctypes.get_last_error()
            if ret_code > 32:
                break
            if last_err == 1223:  # ERROR_CANCELLED: 用户在 UAC 弹窗点了「否」
                break
            if attempt < 3:
                time.sleep(0.75)

        if ret_code <= 32:
            if last_err == 1223:
                return {"ok": False, "cancelled_uac": True, "error": "未授予管理员安装权限，轻舟继续运行（可随时再次点击安装）"}
            return {"ok": False, "error": f"拉起安装程序失败（错误码 {ret_code}/{last_err}），可点击「打开所在目录」手动运行"}

        with _update_dl_lock:
            _update_task["state"] = "installing"
        from .desktop_shell import shutdown_all

        # 预留 1.2s 确保 HTTP 响应送达前端且提权后的安装程序完全接管，再优雅退出当前进程
        threading.Timer(1.2, shutdown_all).start()
        return {"ok": True, "installing": True}
    except Exception as e:
        return {"ok": False, "error": f"拉起安装程序失败：{e}"}
