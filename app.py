import base64
import ctypes
import json
import os
import secrets
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from qz_backend import core_sys as cs
from qz_backend import desktop_shell as shell
from qz_backend import icons
from qz_backend import state as st
from qz_backend import subs_rules as sr
from qz_backend import updater

# ==============================================================================
# 轻舟 — 独立极简智能代理客户端入口（HTTP API 路由 + 启动生命周期）
# ==============================================================================
APP_NAME = "轻舟"
APP_VERSION = "1.5.5"
st.APP_NAME = APP_NAME
st.APP_VERSION = APP_VERSION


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
        fst = p.stat()
        etag = f'"{fst.st_mtime_ns:x}-{fst.st_size:x}"'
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
            f"{st.WEB_HOST}:{st.WEB_PORT}",
            f"localhost:{st.WEB_PORT}",
            st.WEB_HOST,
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
            "http://" + f"{st.WEB_HOST}:{st.WEB_PORT}",
            "http://" + f"localhost:{st.WEB_PORT}",
        }
        if origin and origin not in allowed_origins:
            self._send_json({"ok": False, "error": "非法请求来源"}, 403)
            return False
        token = (self.headers.get("X-Qingzhou-Token") or "").strip()
        if not token or not secrets.compare_digest(token, st.WEB_TOKEN):
            self._send_json({"ok": False, "error": "本地会话令牌无效，请刷新页面"}, 403)
            return False
        return True

    def do_GET(self):
        if not self._check_local_host():
            return
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/ui/styles.css":
            if st.UI_CSS_FILE.exists():
                self._serve_cached_file(st.UI_CSS_FILE, "text/css; charset=utf-8", cache_max_age=0)
            else:
                self.send_response(404)
                self.end_headers()
            return

        if path == "/ui/app.js":
            if st.UI_JS_FILE.exists():
                self._serve_cached_file(st.UI_JS_FILE, "application/javascript; charset=utf-8", cache_max_age=0)
            else:
                self.send_response(404)
                self.end_headers()
            return

        if path == "/favicon.ico" or path == "/api/icon":
            try:
                self._serve_cached_file(icons.ensure_xidu_icon(), "image/x-icon")
            except Exception:
                self.send_response(404)
                self.end_headers()
            return

        if path == "/api/focus":
            threading.Thread(
                target=lambda: shell.open_desktop_window("http://" + f"{st.WEB_HOST}:{st.WEB_PORT}"),
                daemon=True,
            ).start()
            self._send_json({"ok": True})
            return

        if path == "/api/mascot":
            qs = urllib.parse.parse_qs(parsed.query)
            req_style = (qs.get("style", [""])[0] or st.load_prefs().get("ui_style", "anime")).strip().lower()
            search_targets = []
            if req_style and req_style not in ("anime", "minimal") and all(c.isalnum() or c in "_-" for c in req_style):
                search_targets.extend([
                    (st.USER_THEMES_DIR / f"mascot_{req_style}.webp", "image/webp"),
                    (st.USER_THEMES_DIR / f"mascot_{req_style}.png", "image/png"),
                    (st.USER_THEMES_DIR / f"mascot_{req_style}.jpg", "image/jpeg"),
                    (st.RES_DIR / "ui" / "themes" / f"mascot_{req_style}.webp", "image/webp"),
                    (st.RES_DIR / "ui" / "themes" / f"mascot_{req_style}.png", "image/png"),
                    (st.RES_DIR / "ui" / "themes" / f"mascot_{req_style}.jpg", "image/jpeg"),
                ])
            search_targets.extend([
                (st.RES_DIR / "ui" / "mascot.webp", "image/webp"),
                (st.RES_DIR / "ui" / "mascot.png", "image/png"),
                (st.RES_DIR / "ui" / "mascot.jpg", "image/jpeg"),
                (st.RES_DIR / "ui" / "mascot.svg", "image/svg+xml"),
            ])
            for p, ctype in search_targets:
                if p.exists():
                    is_ext = p.parent == st.USER_THEMES_DIR
                    self._serve_cached_file(p, ctype, cache_max_age=0 if is_ext else 86400)
                    return
            self.send_response(404)
            self.end_headers()
            return

        if path == "/api/bg/info":
            has_custom = any((st.CONFIG_DIR / f"custom_bg.{ext}").exists() for ext in ("png", "webp", "jpg"))
            self._send_json({"ok": True, "custom": has_custom})
            return

        if path == "/api/bg":
            qs = urllib.parse.parse_qs(parsed.query)
            req_style = (qs.get("style", [""])[0] or st.load_prefs().get("ui_style", "anime")).strip().lower()
            use_preset_only = qs.get("preset", ["0"])[0] == "1"
            search_targets = []
            if not use_preset_only:
                search_targets.extend([
                    (st.CONFIG_DIR / "custom_bg.webp", "image/webp"),
                    (st.CONFIG_DIR / "custom_bg.png", "image/png"),
                    (st.CONFIG_DIR / "custom_bg.jpg", "image/jpeg"),
                ])
            if req_style and req_style not in ("anime", "minimal") and all(c.isalnum() or c in "_-" for c in req_style):
                search_targets.extend([
                    (st.USER_THEMES_DIR / f"{req_style}.webp", "image/webp"),
                    (st.USER_THEMES_DIR / f"{req_style}.png", "image/png"),
                    (st.USER_THEMES_DIR / f"{req_style}.jpg", "image/jpeg"),
                    (st.RES_DIR / "ui" / "themes" / f"{req_style}.webp", "image/webp"),
                    (st.RES_DIR / "ui" / "themes" / f"{req_style}.png", "image/png"),
                    (st.RES_DIR / "ui" / "themes" / f"{req_style}.jpg", "image/jpeg"),
                ])
            search_targets.extend([
                (st.RES_DIR / "ui" / "bg.webp", "image/webp"),
                (st.RES_DIR / "ui" / "bg.png", "image/png"),
                (st.RES_DIR / "ui" / "bg.jpg", "image/jpeg"),
            ])
            for p, ctype in search_targets:
                if p.exists():
                    is_custom = p.parent in (st.CONFIG_DIR, st.USER_THEMES_DIR)
                    self._serve_cached_file(p, ctype, cache_max_age=0 if is_custom else 86400)
                    return
            self.send_response(404)
            self.end_headers()
            return

        if path == "/api/themes":
            mf = st.load_themes_manifest()
            prefs_t = st.load_prefs()
            self._send_json({
                "ok": True,
                "categories": mf.get("categories") or [],
                "themes": mf.get("themes") or [],
                "auto_season_theme": bool(prefs_t.get("auto_season_theme", False)),
            })
            return

        if path == "/api/settings":
            self._send_json(cs.get_settings_info())
            return

        if path == "/api/check-update":
            self._send_json(updater.check_for_update())
            return

        if path == "/api/update/status":
            self._send_json(updater.get_update_download_status())
            return

        if path == "/" or path == "/index.html":
            if not st.UI_FILE.exists():
                self._send_json({"error": "ui/index.html 不存在"}, 404)
                return
            html_text = st.UI_FILE.read_text(encoding="utf-8")
            prefs = st.load_prefs()
            init_style = str(prefs.get("ui_style") or "anime").strip().lower()
            if bool(prefs.get("auto_season_theme", False)):
                matched_seasonal = st.match_seasonal_theme_id(datetime.now().strftime("%m-%d"))
                if matched_seasonal:
                    init_style = matched_seasonal
            if init_style not in st.get_valid_ui_styles():
                init_style = "anime"
            init_theme = "dark" if str(prefs.get("ui_theme") or "light").strip().lower() == "dark" else "light"
            init_bg_css = "none" if init_style == "minimal" else f"url('/api/bg?style={init_style}&v=0')"
            html_text = html_text.replace(
                '<html lang="zh-CN" data-theme="light">',
                f'<html lang="zh-CN" data-theme="{init_theme}" data-style="{init_style}">',
                1,
            )
            html_text = html_text.replace(
                'src="/api/mascot"',
                f'src="/api/mascot?style={init_style}"',
                1,
            )
            qs = urllib.parse.parse_qs(parsed.query)
            is_fl = "true" if (st.webview_window is not None and qs.get("frameless") == ["1"]) else "false"
            token_script = (
                f"<style id=\"qz-boot-theme\">:root{{--bg-url:{init_bg_css};}}</style>"
                f"<script>window.__QZ_TOKEN__ = {json.dumps(st.WEB_TOKEN)}; "
                f"window.__QZ_FRAMELESS__ = {is_fl}; "
                f"window.__QZ_STYLE__ = {json.dumps(init_style)}; "
                f"window.__QZ_THEME__ = {json.dumps(init_theme)};</script></head>"
            )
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
                cfg = cs.mihomo_request("GET", "/configs", timeout=1.2)
                st._update_proxy_port_from_cfg(cfg)
                mode = cfg.get("mode", "rule")
                allow_lan = bool(cfg.get("allow-lan", False))
                tun_cfg = cfg.get("tun") or {}
                tun_enabled = bool(tun_cfg.get("enable", False))
                api_online = True
            except Exception:
                pass
            with st.stats_lock:
                st.live_state["mode"] = mode
                st.live_state["tun_enabled"] = tun_enabled if api_online else False
                spd = {
                    "up": st.live_state["up"],
                    "down": st.live_state["down"],
                    "peak_up": st.live_state["peak_up"],
                    "peak_down": st.live_state["peak_down"],
                    "active": st.live_state["active"],
                }
            today_key = datetime.now().strftime("%Y-%m-%d")
            with st.stats_lock:
                scene = st.live_state["scene"]
                node_delay = int(st.live_state.get("node_delay") or 0)
                last_heal = st.live_state.get("last_heal")
                total_up = st.traffic_stats["total_up"]
                total_down = st.traffic_stats["total_down"]
                total_reqs = st.traffic_stats["total_reqs"]
                host_count = len(st.traffic_stats["by_host"])
                td = st.traffic_stats["daily"].get(today_key) or {}
                today_bytes = int(td.get("up") or 0) + int(td.get("down") or 0)
            prefs_now = st.load_prefs()
            if api_online and st.core_start_ts is None:
                st.core_start_ts = time.time()
            uptime = int(time.time() - st.core_start_ts) if (api_online and st.core_start_ts) else 0
            self._send_json(
                {
                    "app": APP_NAME,
                    "version": APP_VERSION,
                    "core_running": cs.is_core_running() or api_online,
                    "core_exists": st.CORE_EXE.exists(),
                    "config_exists": st.CONFIG_FILE.exists(),
                    "api_online": api_online,
                    "mode": mode,
                    "scene": scene,
                    "allow_lan": allow_lan,
                    "tun_enabled": tun_enabled,
                    "is_admin": cs.is_admin(),
                    "proxy_addr": st.get_proxy_addr(),
                    "proxy_port": st.get_proxy_port(),
                    "lan_ip": st.get_lan_ip(),
                    "uptime_sec": uptime,
                    "sysproxy": cs.get_sysproxy_status(),
                    "speed": spd,
                    "total_up": total_up,
                    "total_down": total_down,
                    "today_bytes": today_bytes,
                    "node_delay": node_delay,
                    "auto_heal": bool(prefs_now.get("auto_heal", True)),
                    "pet_capsule": bool(prefs_now.get("pet_capsule", True)),
                    "last_heal": last_heal,
                    "total_reqs": total_reqs,
                    "host_count": host_count,
                    "rule_count_custom": st.get_custom_rules_count(),
                }
            )
            return

        if path == "/api/memory":
            self._send_json(cs.get_memory_info())
            return

        if path == "/api/connectivity":
            self._send_json(sr.probe_connectivity())
            return

        if path == "/api/profile":
            self._send_json(sr.get_profile_info())
            return

        if path == "/api/connections":
            with st.stats_lock:
                payload = {
                    "ok": True,
                    "active": st.live_state["active"],
                    "down": st.live_state["down"],
                    "up": st.live_state["up"],
                    "conns": list(st.live_state["conns"]),
                }
            self._send_json(payload)
            return

        if path == "/api/rules":
            self._send_json({"ok": True, "rules": st.load_custom_rules()})
            return

        if path == "/api/rules/test":
            qs = urllib.parse.parse_qs(parsed.query)
            dom = (qs.get("domain") or [""])[0]
            self._send_json(sr.test_rule_match(dom))
            return

        if path == "/api/traffic":
            qs = urllib.parse.parse_qs(parsed.query)
            period = (qs.get("period") or ["day"])[0]
            with st.stats_lock:
                hosts = sorted(
                    [{"host": k, **v, "total": v["up"] + v["down"]} for k, v in st.traffic_stats["by_host"].items()],
                    key=lambda x: x["total"],
                    reverse=True,
                )[:20]
                nodes = sorted(
                    [{"node": k, **v, "total": v["up"] + v["down"]} for k, v in st.traffic_stats["by_node"].items()],
                    key=lambda x: x["total"],
                    reverse=True,
                )[:10]
                apps = sorted(
                    [{"app": k, **v, "total": v["up"] + v["down"]} for k, v in st.traffic_stats["by_app"].items()],
                    key=lambda x: x["total"],
                    reverse=True,
                )[:10]
                routes = [
                    {"route": k, "up": v["up"], "down": v["down"], "total": v["up"] + v["down"]}
                    for k, v in st.traffic_stats["by_route"].items()
                ]
                now_dt = datetime.now()
                today = now_dt.strftime("%Y-%m-%d")
                bars = []
                if period == "day":
                    for h in range(24):
                        key = f"{today} {h:02d}"
                        v = st.traffic_stats["hourly"].get(key, {"up": 0, "down": 0})
                        bars.append({"label": f"{h}", "up": v["up"], "down": v["down"]})
                elif period == "week":
                    for i in range(6, -1, -1):
                        d = (now_dt - timedelta(days=i)).strftime("%Y-%m-%d")
                        v = st.traffic_stats["daily"].get(d, {"up": 0, "down": 0})
                        bars.append({"label": d[5:], "up": v["up"], "down": v["down"]})
                else:
                    for i in range(29, -1, -1):
                        d = (now_dt - timedelta(days=i)).strftime("%Y-%m-%d")
                        v = st.traffic_stats["daily"].get(d, {"up": 0, "down": 0})
                        bars.append({"label": d[8:], "up": v["up"], "down": v["down"]})

                self._send_json(
                    {
                        "ok": True,
                        "period": period,
                        "total_up": st.traffic_stats["total_up"],
                        "total_down": st.traffic_stats["total_down"],
                        "total_reqs": st.traffic_stats["total_reqs"],
                        "active": st.live_state["active"],
                        "host_count": len(st.traffic_stats["by_host"]),
                        "hosts": hosts,
                        "nodes": nodes,
                        "apps": apps,
                        "routes": routes,
                        "bars": bars,
                        "conns": st.live_state["conns"],
                        "recent_reqs": st.traffic_stats["recent_reqs"][:40],
                    }
                )
            return

        if path == "/api/proxies":
            if not cs.is_api_online():
                self._send_json({"ok": False, "error": "请先启动连接"}, 503)
                return
            try:
                data = cs.mihomo_request("GET", "/proxies", timeout=3)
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
                    with st.stats_lock:
                        st.live_state["current_node"] = str(groups[0].get("now") or "")
                prefs = st.load_prefs()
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
            self._send_json({"ok": True, "logs": cs.read_logs(160)})
            return

        if path.startswith("/api/delay/"):
            raw_node = urllib.parse.unquote(path[len("/api/delay/") :]).strip()
            if not raw_node or "/" in raw_node or "\\" in raw_node or raw_node in (".", ".."):
                self._send_json({"ok": False, "delay": 0, "error": "无效的节点名称"}, 400)
                return
            safe_node = urllib.parse.quote(raw_node, safe="")
            try:
                res = cs.mihomo_request(
                    "GET",
                    f"/proxies/{safe_node}/delay?timeout=5000&url={urllib.parse.quote(st.DELAY_TEST_URL, safe='')}",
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
            cs.set_sysproxy(False)
            r = cs.start_core()
            if not r.get("ok"):
                self._send_json(r)
                return
            locked = sr.enforce_pinned_hk_node(force_hk=False)
            p = cs.set_sysproxy(True)
            self._send_json({"ok": p.get("ok", True), "core": r, "sysproxy": p, "locked": locked})
            return
        if path == "/api/disconnect":
            cs.set_sysproxy(False)
            cs.stop_core()
            self._send_json({"ok": True, "tun_enabled": False})
            return
        if path == "/api/scene":
            body = self._read_json()
            self._send_json(sr.apply_scene(body.get("scene", "daily")))
            return
        if path == "/api/doctor":
            body = self._read_json()
            self._send_json(sr.run_doctor(bool(body.get("auto_fix", True))))
            return
        if path == "/api/connections/close":
            body = self._read_json()
            self._send_json(cs.close_mihomo_connections(body.get("id", ""), bool(body.get("all", False))))
            return
        if path == "/api/rules":
            body = self._read_json()
            self._send_json(sr.upsert_custom_rule(body.get("domain", ""), body.get("action", "DIRECT")))
            return
        if path == "/api/rules/batch":
            body = self._read_json()
            self._send_json(sr.batch_upsert_custom_rules(body.get("domains", ""), body.get("action", "DIRECT")))
            return
        if path == "/api/rules/delete":
            body = self._read_json()
            self._send_json(sr.delete_custom_rule(body.get("domain", "")))
            return
        if path == "/api/sysproxy":
            body = self._read_json()
            self._send_json(cs.set_sysproxy(bool(body.get("enable", False))))
            return
        if path == "/api/pet":
            body = self._read_json()
            self._send_json(shell.set_pet_enabled(bool(body.get("enable", True))))
            return
        if path == "/api/pet/size":
            body = self._read_json()
            self._send_json(shell.set_pet_size(body.get("size", 184)))
            return
        if path == "/api/pet/capsule":
            body = self._read_json()
            self._send_json(shell.set_pet_capsule(bool(body.get("enable", True))))
            return
        if path == "/api/unlock-check":
            self._send_json(sr.probe_unlock_status())
            return
        if path == "/api/settings/auto-heal":
            body = self._read_json()
            self._send_json(sr.set_auto_heal(bool(body.get("enable", True))))
            return
        if path == "/api/style":
            body = self._read_json()
            self._send_json(shell.set_ui_style(body.get("style", "anime")))
            return
        if path == "/api/settings/auto-season-theme":
            body = self._read_json()
            self._send_json(shell.set_auto_season_theme(bool(body.get("enable", False))))
            return
        if path == "/api/theme":
            body = self._read_json()
            self._send_json(shell.set_ui_theme(body.get("theme", "light")))
            return
        if path == "/api/settings/fav-nodes":
            body = self._read_json()
            self._send_json(cs.set_fav_nodes(body.get("fav_nodes"), body.get("node_sort")))
            return
        if path == "/api/settings/git-proxy":
            body = self._read_json()
            self._send_json(cs.set_git_github_proxy(bool(body.get("enable", False))))
            return
        if path == "/api/window":
            body = self._read_json()
            self._send_json(shell._control_webview_window(body.get("action", "")))
            return
        if path == "/api/tun":
            body = self._read_json()
            self._send_json(cs.set_tun(bool(body.get("enable", False))))
            return
        if path == "/api/relaunch-admin":
            body = self._read_json()
            self._send_json(cs.relaunch_as_admin(bool(body.get("enable_tun", False))))
            return
        if path == "/api/allow-lan":
            body = self._read_json()
            val = bool(body.get("enable", False))
            try:
                cs.mihomo_request("PATCH", "/configs", {"allow-lan": val}, timeout=3)
                self._send_json({"ok": True, "allow_lan": val})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, 502)
            return
        if path == "/api/subscription":
            body = self._read_json()
            self._send_json(sr.download_subscription(body.get("url", ""), body.get("name", ""), body.get("slot_id", "")))
            return
        if path == "/api/subscription/switch":
            body = self._read_json()
            self._send_json(sr.switch_subscription(body.get("slot_id", "")))
            return
        if path == "/api/subscription/auto-refresh":
            body = self._read_json()
            self._send_json(sr.set_sub_auto_refresh(body.get("hours", 0)))
            return
        if path == "/api/subscription/refresh":
            body = self._read_json()
            slot_id = str(body.get("slot_id") or "").strip()
            if slot_id:
                self._send_json(sr.download_subscription("", "", slot_id=slot_id))
                return
            meta = st._load_json(st.META_FILE, {})
            saved_url = meta.get("source_url", "")
            if not saved_url:
                self._send_json({"ok": False, "error": "尚未保存订阅链接，请先粘贴导入一次"})
                return
            self._send_json(sr.download_subscription(saved_url, meta.get("name", ""), str(meta.get("id") or "")))
            return
        if path == "/api/subscription/delete":
            body = self._read_json()
            self._send_json(sr.delete_subscription(str(body.get("slot_id") or "")))
            return
        if path == "/api/bg":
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
                st.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
                for old_ext in ("png", "webp", "jpg"):
                    old_p = st.CONFIG_DIR / f"custom_bg.{old_ext}"
                    if old_p.exists():
                        old_p.unlink()
                (st.CONFIG_DIR / f"custom_bg.{ext}").write_bytes(img_bytes)
                self._send_json({"ok": True, "custom": True})
            except Exception as e:
                self._send_json({"ok": False, "error": f"保存背景图失败：{e}"}, 500)
            return
        if path == "/api/bg/reset":
            for old_ext in ("png", "webp", "jpg"):
                old_p = st.CONFIG_DIR / f"custom_bg.{old_ext}"
                try:
                    if old_p.exists():
                        old_p.unlink()
                except Exception:
                    pass
            self._send_json({"ok": True, "custom": False})
            return
        if path == "/api/settings/autostart":
            body = self._read_json()
            self._send_json(cs.set_autostart(bool(body.get("enable", False))))
            return
        if path == "/api/settings/autoconnect":
            body = self._read_json()
            prefs = st.load_prefs()
            prefs["auto_connect"] = bool(body.get("enable", False))
            st.save_prefs(prefs)
            self._send_json({"ok": True, "auto_connect": prefs["auto_connect"]})
            return
        if path == "/api/settings/lock-node":
            body = self._read_json()
            self._send_json(sr.set_lock_node_config(
                lock_ip=body.get("lock_ip", None),
                preferred_region=body.get("preferred_region", None),
                reset_pinned=bool(body.get("reset_pinned", False)),
            ))
            return
        if path == "/api/settings/install-shortcuts":
            self._send_json(cs.create_shortcuts())
            return
        if path == "/api/settings/remove-shortcuts":
            self._send_json(cs.remove_shortcuts())
            return
        if path == "/api/update/download":
            body = self._read_json()
            self._send_json(updater.start_update_download(str(body.get("kind") or "installer")))
            return
        if path == "/api/update/cancel":
            self._send_json(updater.cancel_update_download())
            return
        if path == "/api/update/install":
            body = self._read_json()
            self._send_json(updater.install_downloaded_update(bool(body.get("silent", True))))
            return
        if path == "/api/update/reveal":
            self._send_json(updater.reveal_downloaded_update())
            return
        if path == "/api/open-dir":
            target = os.path.normpath(str(st.CONFIG_DIR.resolve()))
            try:
                st.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
                if st._is_windows():
                    try:
                        ctypes.windll.user32.AllowSetForegroundWindow(-1)
                    except Exception:
                        pass
                    cfg_file = st.CONFIG_DIR / "config.yaml"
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
                if st._is_windows() and hasattr(os, "startfile"):
                    os.startfile(target_url)
                else:
                    webbrowser.open(target_url)
                self._send_json({"ok": True})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, 500)
            return
        if path == "/api/traffic/reset":
            with st.stats_lock:
                st.traffic_stats["total_up"] = 0
                st.traffic_stats["total_down"] = 0
                st.traffic_stats["total_reqs"] = 0
                st.traffic_stats["by_host"] = {}
                st.traffic_stats["by_node"] = {}
                st.traffic_stats["by_app"] = {}
                st.traffic_stats["by_route"] = {}
                st.traffic_stats["hourly"] = {}
                st.traffic_stats["daily"] = {}
                st.traffic_stats["recent_reqs"] = []
                st.seen_conns.clear()
                st._save_traffic_stats()
            self._send_json({"ok": True})
            return
        if path == "/api/quit":
            self._send_json({"ok": True})
            threading.Timer(0.2, shell.shutdown_all).start()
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
                    cs.mihomo_request("PUT", f"/proxies/{safe_group}", {"name": node_name}, timeout=3)
                    if decoded_group == sr._get_primary_group_name():
                        with st.stats_lock:
                            st.live_state["current_node"] = node_name
                        if node_name not in ("自动选择", "故障转移"):
                            prefs = st.load_prefs()
                            if prefs.get("lock_ip", True):
                                prefs["pinned_node"] = node_name
                                st.save_prefs(prefs)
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
                    cs.mihomo_request("PATCH", "/configs", {"mode": mode}, timeout=3)
                    with st.stats_lock:
                        st.live_state["mode"] = mode
                    self._send_json({"ok": True, "mode": mode})
                except Exception as e:
                    self._send_json({"ok": False, "error": f"切换模式失败：{e}"}, 502)
                return
            self._send_json({"error": "Not found"}, 404)
        except _RequestBodyError as e:
            self._send_json({"ok": False, "error": e.msg}, e.status)


def _auto_connect_on_boot():
    prefs = st.load_prefs()
    pending_tun = bool(prefs.get("pending_tun_on"))
    if pending_tun:
        prefs["pending_tun_on"] = False
        st.save_prefs(prefs)
    if not prefs.get("auto_connect") and not pending_tun:
        return
    if not st.CORE_EXE.exists() or not st.CONFIG_FILE.exists():
        return
    cs.set_sysproxy(False)
    r = cs.start_core()
    if r.get("ok"):
        sr.enforce_pinned_hk_node(force_hk=False)
        if pending_tun and cs.is_admin():
            cs.set_tun(True)
        elif prefs.get("auto_connect"):
            cs.set_sysproxy(True)


def main():
    if "--tun-core-helper" in sys.argv:
        idx = sys.argv.index("--tun-core-helper")
        spec_path = sys.argv[idx + 1] if idx + 1 < len(sys.argv) else ""
        cs.run_tun_core_helper(spec_path)
        return
    if "--install" in sys.argv:
        res = cs.create_shortcuts()
        print(json.dumps(res, ensure_ascii=False))
        return
    if "--uninstall" in sys.argv:
        res = cs.remove_shortcuts()
        print(json.dumps(res, ensure_ascii=False))
        return

    elevated_relaunch = "--elevated-relaunch" in sys.argv
    if elevated_relaunch:
        # 提权重启场景：等待旧进程释放 Mutex 与端口（最多 8 秒），绝不误判为重复打开而退出
        for _ in range(40):
            has_mutex = st._acquire_single_instance_mutex()
            if has_mutex and st._is_port_free(st.WEB_HOST, st.WEB_PORT):
                break
            time.sleep(0.2)
    else:
        # 普通启动：严格单实例检查，已有实例时优先通知主进程唤起托盘/后台窗口并退出
        if not st._acquire_single_instance_mutex():
            running_port = st._read_running_web_port()
            if shell._request_existing_focus(running_port):
                return
            for _ in range(12):
                if shell._focus_existing_window():
                    return
                time.sleep(0.25)
            if shell._is_recent_window_launch(6.0):
                for _ in range(8):
                    if shell._focus_existing_window():
                        return
                    time.sleep(0.25)
                return
            shell.open_desktop_window("http://" + f"{st.WEB_HOST}:{running_port}")
            return

    # 如果端口仍被已有轻舟占用，直接唤起界面；若是其他软件占用则顺延空闲端口
    if not st._is_port_free(st.WEB_HOST, st.WEB_PORT):
        if not elevated_relaunch and shell._is_existing_qingzhou(st.WEB_PORT):
            if not shell._request_existing_focus(st.WEB_PORT):
                shell.open_desktop_window("http://" + f"{st.WEB_HOST}:{st.WEB_PORT}")
            return
        st.WEB_PORT = st._find_free_port(st.WEB_HOST, st.WEB_PORT + 1)
    url = "http://" + f"{st.WEB_HOST}:{st.WEB_PORT}"
    try:
        st.CORE_DIR.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    st.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    ico_path = ""
    try:
        ico_path = str(icons.ensure_xidu_icon())
    except Exception:
        pass
    st._load_traffic_stats()
    try:
        server = ThreadingHTTPServer((st.WEB_HOST, st.WEB_PORT), Handler)
    except OSError:
        if not elevated_relaunch and shell._is_existing_qingzhou(st.WEB_PORT):
            if not shell._request_existing_focus(st.WEB_PORT):
                shell.open_desktop_window(url)
            return
        st.WEB_PORT = st._find_free_port(st.WEB_HOST, st.WEB_PORT + 1)
        url = "http://" + f"{st.WEB_HOST}:{st.WEB_PORT}"
        server = ThreadingHTTPServer((st.WEB_HOST, st.WEB_PORT), Handler)
    st.server_ref = server
    shell._register_primary_exit_hooks()
    st._save_running_web_port(st.WEB_PORT)
    shell._start_tray_icon(url)
    st.pet_url_ref[0] = url
    if bool(st.load_prefs().get("pet_enabled", True)):
        # 延迟 1.2s 启动桌宠分层窗口，避开与主窗口 WebView2 首帧 GPU 渲染同时初始化导致的黑闪
        def _delayed_start_pet():
            if not st.allow_window_close and bool(st.load_prefs().get("pet_enabled", True)):
                shell._start_desktop_pet(url)

        threading.Timer(1.2, _delayed_start_pet).start()
    threading.Thread(target=sr._traffic_collector_loop, daemon=True).start()
    threading.Thread(target=sr._auto_heal_loop, daemon=True).start()
    threading.Timer(0.6, _auto_connect_on_boot).start()

    # 优先使用 pywebview (Edge WebView2) 作为独立原生桌面窗口，关闭时最小化到系统托盘
    webview_mod = None
    if st._is_windows():
        try:
            import webview as _wv

            webview_mod = _wv
        except Exception:
            webview_mod = None

    try:
        if webview_mod is not None:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            init_bg = "#0c1316" if st.load_prefs().get("ui_theme") == "dark" else "#f4f8fa"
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
                threading.Timer(0.12, shell._apply_win11_rounded_corners).start()

            def _on_closing():
                if st.allow_window_close:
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
            st.webview_window = win
            shell._mark_window_launch()
            try:
                webview_mod.start(gui="edgechromium", icon=ico_path or None)
            except TypeError:
                webview_mod.start(gui="edgechromium")
        else:
            threading.Timer(0.4, lambda: shell.open_desktop_window(url)).start()
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    except Exception as e:
        try:
            (st.CONFIG_DIR / "app_error.log").write_text(str(e), encoding="utf-8")
        except Exception:
            pass
    finally:
        st.webview_window = None
        shell._stop_desktop_pet()
        shell._stop_tray_icon()
        st._clear_running_web_port()
        st._release_single_instance_mutex()
        st._save_traffic_stats()
        cs.set_sysproxy(False)
        cs.stop_core()
        server.server_close()


if __name__ == "__main__":
    main()
