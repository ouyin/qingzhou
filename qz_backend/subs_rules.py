import json
import math
import os
import re
import secrets
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

from . import core_sys as cs
from . import state as st

# ==============================================================================
# 轻舟 — 连通性探测、节点锁定、分流规则、场景模式、体检自愈、多订阅与流量采集
# ==============================================================================
_ISO_LOC_NAMES = {
    "HK": "香港", "JP": "日本", "SG": "新加坡", "TW": "台湾", "US": "美国",
    "KR": "韩国", "GB": "英国", "UK": "英国", "DE": "德国", "FR": "法国",
    "NL": "荷兰", "CA": "加拿大", "AU": "澳大利亚", "IN": "印度", "MY": "马来西亚",
    "TH": "泰国", "VN": "越南", "PH": "菲律宾", "RU": "俄罗斯", "CN": "中国大陆",
}

_subs_lock = threading.Lock()
_pet_alert_cache = ("", 0.0)


def probe_connectivity() -> dict:
    """并发探测当前出口 IP/归属地与 Google、GitHub、ChatGPT、YouTube 四类站点真实握手延迟。"""
    from concurrent.futures import ThreadPoolExecutor

    core_on = bool(cs.is_core_running() or cs.is_api_online())
    p_port = st.get_proxy_port()
    p_addr = st.get_proxy_addr()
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
        ("google", "Google", st.DELAY_TEST_URL),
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

    with st.stats_lock:
        cur_node = st.live_state.get("current_node", "")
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
    if r in st.REGION_KEYWORDS:
        kws = st.REGION_KEYWORDS[r]
    else:
        kws = tuple(x.strip() for x in re.split(r"[,，/\s]+", r) if x.strip())
    if not kws:
        return list(real_nodes)
    low_kws = tuple(k.lower() for k in kws)
    return [c for c in real_nodes if any(k in c.lower() for k in low_kws)]


def enforce_pinned_hk_node(force_hk: bool = False) -> dict:
    """按用户配置锁定固定节点（默认锁定首选地区或上次手动选中的节点），关闭锁定时跳过。"""
    prefs = st.load_prefs()
    if not prefs.get("lock_ip", True):
        return {"ok": True, "skipped": True, "node": "", "reason": "已关闭固定节点锁定"}
    if not cs.is_api_online():
        return {"ok": False, "error": "内核未运行"}
    try:
        data = cs.mihomo_request("GET", "/proxies", timeout=3)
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
        real_nodes = [c for c in candidates if not st._is_group_type(proxies.get(c, {}).get("type", ""))]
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
            cs.mihomo_request("PUT", f"/proxies/{urllib.parse.quote(gname, safe='')}", {"name": target}, timeout=3)
        with st.stats_lock:
            st.live_state["current_node"] = target
        prefs["pinned_node"] = target
        st.save_prefs(prefs)
        return {"ok": True, "group": gname, "node": target, "region": region}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def set_lock_node_config(lock_ip=None, preferred_region=None, reset_pinned: bool = False) -> dict:
    prefs = st.load_prefs()
    if lock_ip is not None:
        prefs["lock_ip"] = bool(lock_ip)
    if preferred_region is not None:
        region = str(preferred_region).strip() or "香港"
        prefs["preferred_region"] = region
    if reset_pinned:
        prefs["pinned_node"] = ""
    st.save_prefs(prefs)
    locked = None
    if prefs.get("lock_ip", True) and cs.is_api_online():
        locked = enforce_pinned_hk_node(force_hk=bool(reset_pinned))
        prefs = st.load_prefs()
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


def validate_config_file(path: Path) -> tuple[bool, str]:
    if not st.CORE_EXE.exists():
        return True, ""
    try:
        res = subprocess.run(
            [str(st.CORE_EXE), "-t", "-d", str(st.CONFIG_DIR), "-f", str(path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW if st._is_windows() else 0,
        )
        if res.returncode == 0:
            return True, ""
        tail = " ".join((res.stdout or "").strip().splitlines()[-2:])
        return False, tail[:240] or "配置文件语法错误"
    except subprocess.TimeoutExpired:
        return False, "配置校验超时（>5秒）"
    except Exception as e:
        return False, str(e)


def apply_custom_rules_to_yaml() -> dict:
    """将自定义域名分流规则安全注入到 config.yaml 的 rules: 顶部，并热重载内核。"""
    if not st.CONFIG_FILE.exists():
        return {"ok": False, "error": "config.yaml 不存在"}
    rules = st.load_custom_rules()
    text = st.CONFIG_FILE.read_text(encoding="utf-8", errors="replace")

    pattern = re.compile(
        rf"\n?[ \t]*{re.escape(st.RULE_MARKER_START)}.*?{re.escape(st.RULE_MARKER_END)}\n?",
        flags=re.S,
    )
    text = pattern.sub("\n", text)

    primary_group = _get_primary_group_name()
    if rules:
        m_indent = re.search(r"^rules:[ \t]*\n(?:[ \t]*#[^\n]*\n|[ \t]*\n)*([ \t]*)- ", text, flags=re.M)
        indent = m_indent.group(1) if m_indent is not None else "  "
        block_lines = [f"{indent}{st.RULE_MARKER_START}"]
        for r in rules:
            dom = r.get("domain", "").strip()
            act = r.get("action", "DIRECT").upper()
            target = "DIRECT" if act == "DIRECT" else ("REJECT" if act == "REJECT" else primary_group)
            if dom:
                if re.match(r"^\d+\.\d+\.\d+\.\d+$", dom):
                    block_lines.append(f"{indent}- 'IP-CIDR,{dom}/32,{target},no-resolve'")
                else:
                    block_lines.append(f"{indent}- 'DOMAIN-SUFFIX,{dom},{target}'")
        block_lines.append(f"{indent}{st.RULE_MARKER_END}")
        block = "\n".join(block_lines) + "\n"

        m = re.search(r"(^rules:[ \t]*\n)", text, flags=re.M)
        if m:
            idx = m.end()
            text = text[:idx] + block + text[idx:]
        else:
            text += "\nrules:\n" + block

    tmp_cfg = st.CONFIG_DIR / "config.yaml.tmp"
    tmp_cfg.write_text(text, encoding="utf-8")
    ok, err_msg = validate_config_file(tmp_cfg)
    if not ok:
        try:
            tmp_cfg.unlink()
        except Exception:
            pass
        return {"ok": False, "error": f"规则校验未通过，已保持原配置：{err_msg}"}
    os.replace(tmp_cfg, st.CONFIG_FILE)

    reloaded = False
    if cs.is_api_online():
        prev_tun = False
        prev_lan = None
        prev_mode = None
        try:
            cur_cfg = cs.mihomo_request("GET", "/configs", timeout=2.0)
            prev_tun = bool((cur_cfg.get("tun") or {}).get("enable", False))
            prev_lan = cur_cfg.get("allow-lan")
            prev_mode = cur_cfg.get("mode")
        except Exception:
            pass
        try:
            cs.mihomo_request("PUT", "/configs?force=true", {"path": str(st.CONFIG_FILE)}, timeout=6)
            reloaded = True
            patch_payload = {}
            if isinstance(prev_lan, bool):
                patch_payload["allow-lan"] = prev_lan
            if prev_mode in ("rule", "global", "direct"):
                patch_payload["mode"] = prev_mode
            if prev_tun:
                patch_payload["tun"] = {
                    "enable": True,
                    "stack": "mixed",
                    "auto-route": True,
                    "auto-detect-interface": True,
                    "dns-hijack": ["any:53"],
                }
            if patch_payload:
                cs.mihomo_request("PATCH", "/configs", patch_payload, timeout=4)
        except Exception:
            pass
    return {"ok": True, "reloaded": reloaded, "count": len(rules)}


def _extract_rule_target(raw: str) -> str:
    """从用户粘贴的完整 URL、带端口地址或泛域名 (*.example.com) 中自动提纯干净域名或 IPv4。"""
    s = str(raw or "").strip().lower()
    if not s:
        return ""
    if "://" in s:
        try:
            s = urllib.parse.urlparse(s).hostname or ""
        except Exception:
            pass
    else:
        s = s.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
        if ":" in s and s.count(":") == 1:
            s = s.split(":", 1)[0]
    while s.startswith("*.") or s.startswith("."):
        s = s[2:] if s.startswith("*.") else s[1:]
    return s.strip().strip(".")


def _is_valid_rule_target(target: str) -> bool:
    if not target or len(target) > 253:
        return False
    if re.match(r"^\d{1,3}(\.\d{1,3}){3}$", target):
        return all(0 <= int(part) <= 255 for part in target.split("."))
    return bool(re.match(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$", target))


def upsert_custom_rule(domain: str, action: str) -> dict:
    domain = _extract_rule_target(domain)
    if not domain or domain == "未知" or not _is_valid_rule_target(domain):
        return {"ok": False, "error": "域名或 IP 格式无效"}
    action = str(action or "DIRECT").upper()
    if action not in ("DIRECT", "PROXY", "REJECT"):
        return {"ok": False, "error": "不支持的规则动作"}
    rules = [r for r in st.load_custom_rules() if r.get("domain", "").lower() != domain]
    rules.insert(0, {"domain": domain, "action": action, "ts": datetime.now().strftime("%Y-%m-%d %H:%M")})
    st.save_custom_rules(rules)
    res = apply_custom_rules_to_yaml()
    return {**res, "domain": domain, "rules": rules}


def batch_upsert_custom_rules(raw_text: str, action: str) -> dict:
    action = str(action or "DIRECT").upper()
    if action not in ("DIRECT", "PROXY", "REJECT"):
        return {"ok": False, "error": "不支持的规则动作"}
    tokens = [x for x in re.split(r"[\s,;，；]+", str(raw_text or "")) if x.strip()]
    if not tokens:
        return {"ok": False, "error": "请输入至少一个域名、网址或 IP"}
    valid_targets = []
    invalid_cnt = 0
    seen = set()
    for tok in tokens[:200]:
        dom = _extract_rule_target(tok)
        if not dom or dom == "未知" or not _is_valid_rule_target(dom):
            invalid_cnt += 1
            continue
        if dom not in seen:
            seen.add(dom)
            valid_targets.append(dom)
    if not valid_targets:
        return {"ok": False, "error": "未识别出有效的域名或 IPv4 地址"}
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    existing = [r for r in st.load_custom_rules() if r.get("domain", "").lower() not in seen]
    new_items = [{"domain": d, "action": action, "ts": now_str} for d in valid_targets]
    merged = new_items + existing
    st.save_custom_rules(merged)
    res = apply_custom_rules_to_yaml()
    return {**res, "added": len(valid_targets), "invalid": invalid_cnt, "rules": merged}


def test_rule_match(raw_target: str) -> dict:
    """模拟 Mihomo 规则自上而下匹配，预览任意域名/网址/IP 命中的具体规则与出口动作。"""
    import ipaddress

    target = _extract_rule_target(raw_target)
    if not target or not _is_valid_rule_target(target):
        return {"ok": False, "error": "请输入有效的网址、域名或 IPv4"}
    if not st.CONFIG_FILE.exists():
        return {"ok": False, "error": "尚未导入订阅配置文件"}

    ip_obj = None
    try:
        ip_obj = ipaddress.ip_address(target)
    except ValueError:
        ip_obj = None

    text = st.CONFIG_FILE.read_text(encoding="utf-8", errors="replace")
    in_rules = False
    in_custom_block = False
    matched_rule = ""
    matched_policy = ""
    matched_source = "订阅自带规则"

    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if st.RULE_MARKER_START in s:
            in_custom_block = True
            continue
        if st.RULE_MARKER_END in s:
            in_custom_block = False
            continue
        if s.startswith("#"):
            continue
        if not line.startswith((" ", "\t")):
            in_rules = s.startswith("rules:")
            continue
        if not in_rules or not s.startswith("-"):
            continue
        item = s[1:].strip().strip("'\"")
        parts = [p.strip() for p in item.split(",")]
        if len(parts) < 2:
            continue
        rtype = parts[0].upper()
        if rtype == "MATCH":
            matched_rule = "MATCH (兜底规则)"
            matched_policy = parts[1]
            matched_source = "自定义规则" if in_custom_block else "订阅兜底规则"
            break
        if len(parts) < 3:
            continue
        rval = parts[1].lower()
        rpol = parts[2]
        hit = False
        if rtype == "DOMAIN" and not ip_obj:
            hit = (target == rval)
        elif rtype == "DOMAIN-SUFFIX" and not ip_obj:
            hit = (target == rval or target.endswith("." + rval))
        elif rtype == "DOMAIN-KEYWORD" and not ip_obj:
            hit = (rval in target)
        elif rtype in ("IP-CIDR", "IP-CIDR6") and ip_obj:
            try:
                net = ipaddress.ip_network(rval, strict=False)
                hit = (ip_obj in net)
            except ValueError:
                hit = False
        if hit:
            matched_rule = f"{rtype},{parts[1]}"
            matched_policy = rpol
            matched_source = "我的自定义规则" if in_custom_block else "订阅自带规则"
            break

    if not matched_policy:
        matched_rule = "未命中显式域名规则（运行时可能由 GeoSite/GeoIP 判定）"
        matched_policy = _get_primary_group_name()
        matched_source = "默认策略"

    resolved_node = matched_policy
    if cs.is_api_online() and matched_policy not in ("DIRECT", "REJECT"):
        try:
            pdata = cs.mihomo_request("GET", "/proxies", timeout=1.2)
            pdict = pdata.get("proxies", {})
            cur = matched_policy
            for _ in range(4):
                info = pdict.get(cur)
                if not info or not info.get("now"):
                    break
                cur = info["now"]
            resolved_node = cur
        except Exception:
            pass

    route_type = "直连" if resolved_node == "DIRECT" or matched_policy == "DIRECT" else (
        "拦截" if resolved_node == "REJECT" or matched_policy == "REJECT" else "代理"
    )
    return {
        "ok": True,
        "target": target,
        "rule": matched_rule,
        "policy": matched_policy,
        "resolved_node": resolved_node,
        "route_type": route_type,
        "source": matched_source,
    }


def delete_custom_rule(domain: str) -> dict:
    domain = _extract_rule_target(domain) or domain.strip().lower()
    rules = [r for r in st.load_custom_rules() if r.get("domain", "").lower() != domain]
    st.save_custom_rules(rules)
    res = apply_custom_rules_to_yaml()
    return {**res, "rules": rules}


# ---------------- 招牌功能：场景模式 ----------------
def apply_scene(scene: str) -> dict:
    if not cs.is_api_online():
        return {"ok": False, "error": "请先点击电源按钮启动内核"}
    try:
        data = cs.mihomo_request("GET", "/proxies", timeout=3)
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
            cs.mihomo_request("PATCH", "/configs", {"mode": "rule"}, timeout=3)
            lk = enforce_pinned_hk_node(force_hk=False)
            chosen = lk.get("node")
            if lk.get("skipped"):
                desc = "已切至「日常冲浪」：规则分流（当前未开启固定节点锁定）"
            else:
                desc = f"已切至「日常冲浪」：规则分流 + 锁定稳定节点 {chosen or ''}"
        elif scene == "work":
            cs.mihomo_request("PATCH", "/configs", {"mode": "rule"}, timeout=3)
            preferred = [c for c in candidates if any(k in c for k in ("新加坡", "SG", "日本", "JP"))]
            if preferred:
                best_d = 99999
                for n in preferred[:6]:
                    try:
                        r = cs.mihomo_request(
                            "GET",
                            f"/proxies/{urllib.parse.quote(n, safe='')}/delay?timeout=2500&url={urllib.parse.quote(st.DELAY_TEST_URL, safe='')}",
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
        elif scene == "game":
            cs.mihomo_request("PATCH", "/configs", {"mode": "rule"}, timeout=3)
            preferred = [c for c in candidates if any(k in c for k in ("香港", "HK", "日本", "JP", "台湾", "TW", "新加坡", "SG"))]
            test_pool = (preferred[:8] if preferred else candidates[:8])
            best_d = 99999
            for n in test_pool:
                try:
                    r = cs.mihomo_request(
                        "GET",
                        f"/proxies/{urllib.parse.quote(n, safe='')}/delay?timeout=2000&url={urllib.parse.quote(st.DELAY_TEST_URL, safe='')}",
                        timeout=2.8,
                    )
                    d = int(r.get("delay") or 0)
                    if 0 < d < best_d:
                        best_d = d
                        chosen = n
                except Exception:
                    pass
            if not chosen and test_pool:
                chosen = test_pool[0]
            if chosen:
                cs.mihomo_request("PUT", f"/proxies/{urllib.parse.quote(gname, safe='')}", {"name": chosen}, timeout=3)
            tun_note = ""
            if not cs._check_tun_active():
                tr = cs.set_tun(True)
                tun_note = " + TUN 虚拟网卡已无缝开启" if tr.get("ok") else "（TUN 未开启，可手动点击开启）"
            else:
                tun_note = " + TUN 已就绪"
            desc = f"已切至「低延迟游戏」：{chosen or ''}{f' ({best_d}ms)' if best_d < 99999 else ''}{tun_note}"
        elif scene == "saver":
            cs.mihomo_request("PATCH", "/configs", {"mode": "direct"}, timeout=3)
            desc = "已切至「极简省流」：全部直连不消耗代理流量"
        else:
            return {"ok": False, "error": "未知场景"}

        if chosen and scene != "saver":
            cs.mihomo_request("PUT", f"/proxies/{urllib.parse.quote(gname, safe='')}", {"name": chosen}, timeout=3)
        with st.stats_lock:
            st.live_state["scene"] = scene
            if scene == "saver":
                st.live_state["current_node"] = "DIRECT"
            elif chosen:
                st.live_state["current_node"] = chosen
        return {"ok": True, "scene": scene, "node": chosen, "message": desc}
    except Exception as e:
        return {"ok": False, "error": f"切换场景失败：{e}"}


# ---------------- 招牌功能：一键体检与自愈 ----------------
def run_doctor(auto_fix: bool = True) -> dict:
    items = []
    if st.CORE_EXE.exists():
        items.append({"name": "内核文件", "status": "ok", "detail": "core/mihomo.exe 就绪"})
    else:
        items.append({"name": "内核文件", "status": "err", "detail": "缺少 core/mihomo.exe"})

    if st.CONFIG_FILE.exists():
        txt = st.CONFIG_FILE.read_text(encoding="utf-8", errors="replace")
        has_active_geoip = bool(re.search(r"^\s*-\s*['\"]?GEOIP,", txt, flags=re.M))
        geoip_exists = (st.CONFIG_DIR / "geoip.metadb").exists()
        if has_active_geoip and not geoip_exists:
            if auto_fix:
                txt = re.sub(r"^(\s*-\s*['\"]?GEOIP,)", r"# \1", txt, flags=re.M)
                txt = txt.replace("geoip: true", "geoip: false")
                st.CONFIG_FILE.write_text(txt, encoding="utf-8")
                items.append({"name": "GeoIP 规则兼容", "status": "fixed", "detail": "检测到缺失 geoip.metadb，已自动注释 GEOIP 规则避免闪退"})
            else:
                items.append({"name": "GeoIP 规则兼容", "status": "warn", "detail": "存在 GEOIP 规则但本地无 geoip.metadb"})
        else:
            items.append({"name": "配置文件", "status": "ok", "detail": "config.yaml 结构正常"})
    else:
        items.append({"name": "订阅配置", "status": "warn", "detail": "尚未导入订阅，请前往「订阅与规则」粘贴订阅链接"})

    api_ok = cs.is_api_online()
    if api_ok:
        items.append({"name": "控制接口 (9090)", "status": "ok", "detail": "API 响应正常"})
    elif auto_fix and st.CORE_EXE.exists() and st.CONFIG_FILE.exists():
        r = cs.start_core()
        if r.get("ok") and cs.is_api_online():
            api_ok = True
            items.append({"name": "控制接口 (9090)", "status": "fixed", "detail": "已自动清理残留进程并重启内核"})
        else:
            items.append({"name": "控制接口 (9090)", "status": "err", "detail": r.get("error", "无法连接控制端口")})
    else:
        items.append({"name": "控制接口 (9090)", "status": "warn", "detail": "内核未运行"})

    sp = cs.get_sysproxy_status()
    if sp.get("enabled") and not api_ok:
        if auto_fix:
            cs.set_sysproxy(False)
            items.append({"name": "系统代理安全", "status": "fixed", "detail": "内核离线但系统代理残留，已自动关闭防止断网"})
        else:
            items.append({"name": "系统代理安全", "status": "warn", "detail": "内核离线但系统代理仍开启"})
    elif sp.get("enabled") and api_ok:
        items.append({"name": "系统代理", "status": "ok", "detail": f"已指向 {sp.get('server') or st.get_proxy_addr()}"})
    else:
        items.append({"name": "系统代理", "status": "warn", "detail": "当前未开启系统代理"})

    best_node = None
    best_ms = 99999
    if api_ok:
        try:
            data = cs.mihomo_request("GET", "/proxies", timeout=3)
            proxies = data.get("proxies", {})
            groups = [(n, info) for n, info in proxies.items() if info.get("type") == "Selector" and n != "GLOBAL"]
            if groups:
                gname, ginfo = groups[0]
                cur_node = ginfo.get("now", "")
                check_list = [c for c in (ginfo.get("all") or []) if proxies.get(c, {}).get("type") not in ("Selector", "URLTest", "Fallback", "LoadBalance")][:8]
                from concurrent.futures import ThreadPoolExecutor

                def _probe(n):
                    try:
                        r = cs.mihomo_request(
                            "GET",
                            f"/proxies/{urllib.parse.quote(n, safe='')}/delay?timeout=2500&url={urllib.parse.quote(st.DELAY_TEST_URL, safe='')}",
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
                pinned = st.load_prefs().get("pinned_node", "")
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


# ---------------- 订阅解析与多卡槽管理 ----------------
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


def _count_yaml_sections(text: str) -> tuple[int, int, int, list[str]]:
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
    return proxy_count, group_count, rule_count, group_names


def _strip_custom_rules_block(text: str) -> str:
    pattern = re.compile(
        rf"\n?[ \t]*{re.escape(st.RULE_MARKER_START)}.*?{re.escape(st.RULE_MARKER_END)}\n?",
        flags=re.S,
    )
    return pattern.sub("\n", text)


def _ensure_subs_registry() -> dict:
    """读取多订阅卡槽注册表；若仅有旧版单份 config.yaml，自动无损迁移为首个订阅卡槽。"""
    with _subs_lock:
        reg = st._load_json(st.SUBS_FILE, {})
        if not isinstance(reg, dict):
            reg = {}
        items = reg.get("items") if isinstance(reg.get("items"), list) else []
        active_id = str(reg.get("active_id") or "")
        if not items and st.CONFIG_FILE.exists():
            meta = st._load_json(st.META_FILE, {})
            raw_text = _strip_custom_rules_block(st.CONFIG_FILE.read_text(encoding="utf-8", errors="replace"))
            p_cnt, g_cnt, r_cnt, g_names = _count_yaml_sections(raw_text)
            sid = "sub_" + secrets.token_hex(4)
            st.SUBS_DIR.mkdir(parents=True, exist_ok=True)
            (st.SUBS_DIR / f"{sid}.yaml").write_text(raw_text, encoding="utf-8")
            sname = str(meta.get("name") or "").strip() or (g_names[0] if g_names else "默认订阅")
            surl = str(meta.get("source_url") or "").strip()
            items = [
                {
                    "id": sid,
                    "name": sname,
                    "source_url": surl,
                    "source_url_masked": meta.get("source_url_masked") or _mask_url(surl),
                    "has_source_url": bool(surl),
                    "userinfo": meta.get("userinfo") or {},
                    "proxy_count": p_cnt,
                    "group_count": g_cnt,
                    "rule_count": r_cnt,
                    "updated_at": meta.get("updated_at") or datetime.fromtimestamp(st.CONFIG_FILE.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                    "updated_ts": int(time.time()),
                }
            ]
            active_id = sid
            reg = {"active_id": active_id, "items": items}
            st._save_json(st.SUBS_FILE, reg)
        return {"active_id": active_id, "items": items}


def _public_sub_slots(reg: dict) -> list[dict]:
    active_id = reg.get("active_id", "")
    out = []
    for it in (reg.get("items") or []):
        out.append(
            {
                "id": it.get("id", ""),
                "active": it.get("id") == active_id,
                "name": it.get("name") or "未命名订阅",
                "source_url_masked": it.get("source_url_masked", ""),
                "has_source_url": bool(it.get("source_url")),
                "userinfo": it.get("userinfo") or {},
                "proxy_count": it.get("proxy_count", 0),
                "rule_count": it.get("rule_count", 0),
                "updated_at": it.get("updated_at", "-"),
            }
        )
    return out


def _get_pet_quota_alert(force: bool = False) -> str:
    global _pet_alert_cache
    now = time.time()
    cached_msg, cached_ts = _pet_alert_cache
    if not force and (now - cached_ts) < 60.0:
        return cached_msg
    msg = ""
    try:
        meta = st._load_json(st.META_FILE, {})
        u = meta.get("userinfo") or {}
        tot = int(u.get("total") or 0)
        used = int(u.get("upload") or 0) + int(u.get("download") or 0)
        exp = int(u.get("expire") or 0)
        if tot > 0 and used >= tot * 0.9:
            pct = min(100, int(round((used / tot) * 100)))
            msg = f"提醒：订阅套餐已用 {pct}%，注意流量余量哦~"
        elif exp > 0:
            days_left = (exp - now) / 86400.0
            if 0 < days_left <= 3.0:
                d_int = max(1, int(math.ceil(days_left)))
                msg = f"提醒：订阅还有约 {d_int} 天到期，记得及时续期呀~"
            elif days_left <= 0:
                msg = "提醒：当前订阅套餐可能已到期，请检查订阅状态~"
    except Exception:
        msg = ""
    _pet_alert_cache = (msg, now)
    return msg


def get_profile_info() -> dict:
    reg = _ensure_subs_registry()
    prefs = st.load_prefs()
    auto_hrs = int(prefs.get("sub_auto_refresh_hours", 0) or 0)
    meta = st._load_json(st.META_FILE, {})
    if not st.CONFIG_FILE.exists():
        return {
            "ok": True,
            "exists": False,
            "meta": meta,
            "subscriptions": _public_sub_slots(reg),
            "active_sub_id": reg.get("active_id", ""),
            "auto_refresh_hours": auto_hrs,
        }

    text = st.CONFIG_FILE.read_text(encoding="utf-8", errors="replace")
    stat = st.CONFIG_FILE.stat()
    proxy_count, group_count, rule_count, group_names = _count_yaml_sections(text)

    return {
        "ok": True,
        "exists": True,
        "file_size": stat.st_size,
        "updated_at": meta.get("updated_at") or datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
        "proxy_count": proxy_count,
        "group_count": group_count,
        "group_names": group_names,
        "rule_count": rule_count,
        "name": meta.get("name") or (group_names[0] if group_names else "本地配置"),
        "source_url_masked": meta.get("source_url_masked", ""),
        "has_source_url": bool(meta.get("source_url")),
        "userinfo": meta.get("userinfo", {}),
        "subscriptions": _public_sub_slots(reg),
        "active_sub_id": reg.get("active_id", ""),
        "auto_refresh_hours": auto_hrs,
    }


def download_subscription(sub_url: str, custom_name: str = "", slot_id: str = "") -> dict:
    sub_url = str(sub_url or "").strip()
    custom_name = str(custom_name or "").strip()[:48]
    slot_id = str(slot_id or "").strip()
    reg = _ensure_subs_registry()
    if not sub_url and slot_id:
        for it in reg.get("items", []):
            if it.get("id") == slot_id and it.get("source_url"):
                sub_url = it["source_url"]
                if not custom_name:
                    custom_name = str(it.get("name") or "")
                break
    parsed_sub = urllib.parse.urlparse(sub_url)
    if parsed_sub.scheme not in ("http", "https") or not parsed_sub.netloc:
        return {"ok": False, "error": "请输入有效的 http/https 订阅链接"}
    try:
        content, resp_headers, via_proxy = cs._fetch_url_with_fallback(
            sub_url, {"User-Agent": "clash.meta/mihomo"}, timeout=20
        )
        hdrs_lower = {k.lower(): v for k, v in resp_headers.items()}
        userinfo_raw = hdrs_lower.get("subscription-userinfo", "")
        disp = hdrs_lower.get("content-disposition", "")
        if "proxies:" not in content and "proxy-groups:" not in content:
            return {"ok": False, "error": "下载内容不像有效的 Clash/Mihomo YAML 配置"}

        st.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        st.SUBS_DIR.mkdir(parents=True, exist_ok=True)
        has_geoip = any(
            (st.CONFIG_DIR / fn).exists()
            for fn in ("geoip.metadb", "geoip.dat", "GeoIP.dat", "Country.mmdb")
        )
        if not has_geoip:
            content = re.sub(r"^(\s*-\s*['\"]?GEOIP,)", r"# \1", content, flags=re.M)
            content = content.replace("geoip: true", "geoip: false")
        content = re.sub(r"^(?:secret|external-controller)\s*:[^\n]*\n?", "", content, flags=re.M)
        content = f"external-controller: '{st.MIHOMO_HOST}:{st.MIHOMO_PORT}'\n{content}"
        if "mixed-port:" not in content:
            content = f"mixed-port: 7890\n{content}"

        tmp_cfg = st.CONFIG_DIR / "config.yaml.tmp"
        tmp_cfg.write_text(content, encoding="utf-8")
        ok, err_msg = validate_config_file(tmp_cfg)
        if not ok:
            try:
                tmp_cfg.unlink()
            except Exception:
                pass
            return {"ok": False, "error": f"订阅配置校验未通过，已保留原配置：{err_msg}"}

        sub_name = custom_name
        if not sub_name:
            m = re.search(r"filename\*?=([^;]+)", disp, flags=re.I)
            if m:
                sub_name = urllib.parse.unquote(m.group(1).strip().strip('"').replace("UTF-8''", ""))
                sub_name = sub_name.replace(".yaml", "").replace(".yml", "").strip()
        if not sub_name:
            sub_name = parsed_sub.hostname or "机场订阅"

        p_cnt, g_cnt, r_cnt, _g_names = _count_yaml_sections(content)
        uinfo = _parse_userinfo(userinfo_raw)
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        with _subs_lock:
            reg_cur = st._load_json(st.SUBS_FILE, {})
            items = reg_cur.get("items") if isinstance(reg_cur.get("items"), list) else []
            target_slot = None
            for it in items:
                if (slot_id and it.get("id") == slot_id) or (it.get("source_url") == sub_url):
                    target_slot = it
                    break
            if target_slot is None:
                sid = "sub_" + secrets.token_hex(4)
                target_slot = {"id": sid}
                items.append(target_slot)
            else:
                sid = target_slot["id"]
                if not custom_name and target_slot.get("name"):
                    sub_name = target_slot["name"]
            target_slot.update(
                {
                    "name": sub_name,
                    "source_url": sub_url,
                    "source_url_masked": _mask_url(sub_url),
                    "has_source_url": True,
                    "userinfo": uinfo,
                    "proxy_count": p_cnt,
                    "group_count": g_cnt,
                    "rule_count": r_cnt,
                    "updated_at": now_str,
                    "updated_ts": int(time.time()),
                }
            )
            (st.SUBS_DIR / f"{sid}.yaml").write_text(content, encoding="utf-8")
            active_id = reg_cur.get("active_id") or sid
            # 新导入或刷新当前激活槽位时直接设为当前激活配置
            if not slot_id or slot_id == active_id or not st.CONFIG_FILE.exists():
                active_id = sid
                activate_now = True
            else:
                activate_now = False
            st._save_json(st.SUBS_FILE, {"active_id": active_id, "items": items})

        reloaded = False
        if activate_now:
            os.replace(tmp_cfg, st.CONFIG_FILE)
            rule_res = apply_custom_rules_to_yaml()
            if not rule_res.get("ok"):
                return {"ok": False, "error": rule_res.get("error", "合并自定义规则失败")}
            reloaded = bool(rule_res.get("reloaded"))
            st._save_json(
                st.META_FILE,
                {
                    "id": sid,
                    "name": sub_name,
                    "source_url": sub_url,
                    "source_url_masked": _mask_url(sub_url),
                    "userinfo": uinfo,
                    "updated_at": now_str,
                },
            )
            _get_pet_quota_alert(force=True)
        else:
            try:
                tmp_cfg.unlink()
            except Exception:
                pass

        return {
            "ok": True,
            "slot_id": sid,
            "reloaded": reloaded,
            "via_proxy": via_proxy,
            "size": len(content),
            "profile": get_profile_info(),
        }
    except Exception as e:
        return {"ok": False, "error": f"订阅下载失败：{e}"}


def switch_subscription(slot_id: str) -> dict:
    sid = str(slot_id or "").strip()
    if not sid:
        return {"ok": False, "error": "缺少订阅卡槽 ID"}
    reg = _ensure_subs_registry()
    target = next((it for it in reg.get("items", []) if it.get("id") == sid), None)
    if not target:
        return {"ok": False, "error": "未找到该订阅卡槽"}
    src_yaml = st.SUBS_DIR / f"{sid}.yaml"
    if not src_yaml.exists():
        if target.get("source_url"):
            return download_subscription(target["source_url"], target.get("name", ""), slot_id=sid)
        return {"ok": False, "error": "该订阅缓存文件不存在，请重新刷新"}
    raw_text = src_yaml.read_text(encoding="utf-8", errors="replace")
    tmp_cfg = st.CONFIG_DIR / "config.yaml.tmp"
    tmp_cfg.write_text(raw_text, encoding="utf-8")
    os.replace(tmp_cfg, st.CONFIG_FILE)
    with _subs_lock:
        reg_cur = st._load_json(st.SUBS_FILE, {})
        reg_cur["active_id"] = sid
        st._save_json(st.SUBS_FILE, reg_cur)
    st._save_json(
        st.META_FILE,
        {
            "id": sid,
            "name": target.get("name", ""),
            "source_url": target.get("source_url", ""),
            "source_url_masked": target.get("source_url_masked", ""),
            "userinfo": target.get("userinfo") or {},
            "updated_at": target.get("updated_at", ""),
        },
    )
    rule_res = apply_custom_rules_to_yaml()
    if cs.is_api_online():
        enforce_pinned_hk_node(force_hk=False)
    _get_pet_quota_alert(force=True)
    return {
        "ok": True,
        "slot_id": sid,
        "name": target.get("name", ""),
        "reloaded": bool(rule_res.get("reloaded")),
        "profile": get_profile_info(),
    }


def set_sub_auto_refresh(hours) -> dict:
    try:
        h = int(hours or 0)
    except Exception:
        h = 0
    if h not in (0, 6, 12, 24):
        h = 0
    prefs = st.load_prefs()
    prefs["sub_auto_refresh_hours"] = h
    st.save_prefs(prefs)
    return {"ok": True, "auto_refresh_hours": h}


def _maybe_auto_refresh_subscription() -> None:
    try:
        prefs = st.load_prefs()
        hrs = int(prefs.get("sub_auto_refresh_hours", 0) or 0)
        if hrs <= 0:
            return
        reg = _ensure_subs_registry()
        active_id = reg.get("active_id", "")
        target = next((it for it in reg.get("items", []) if it.get("id") == active_id), None)
        if not target or not target.get("source_url"):
            return
        last_ts = int(target.get("updated_ts") or 0)
        if (time.time() - last_ts) >= hrs * 3600:
            download_subscription(target["source_url"], target.get("name", ""), slot_id=active_id)
    except Exception:
        pass


def delete_subscription(slot_id: str = "") -> dict:
    """删除指定或当前订阅卡槽；若仍有剩余卡槽则自动平滑切到下一组订阅，若全部清空则安全断开代理。"""
    reg = _ensure_subs_registry()
    items = list(reg.get("items") or [])
    active_id = reg.get("active_id", "")
    target_id = str(slot_id or active_id).strip()

    remaining = [it for it in items if it.get("id") != target_id]
    if target_id:
        try:
            yp = st.SUBS_DIR / f"{target_id}.yaml"
            if yp.exists():
                yp.unlink()
        except Exception:
            pass

    if remaining:
        next_active = active_id if any(it.get("id") == active_id for it in remaining) else remaining[0]["id"]
        with _subs_lock:
            st._save_json(st.SUBS_FILE, {"active_id": next_active, "items": remaining})
        if next_active != active_id or target_id == active_id:
            sw = switch_subscription(next_active)
            return {"ok": True, "switched_to": sw.get("name", ""), "profile": get_profile_info()}
        return {"ok": True, "profile": get_profile_info()}

    with _subs_lock:
        st._save_json(st.SUBS_FILE, {"active_id": "", "items": []})
    try:
        cs.set_sysproxy(False)
    except Exception:
        pass
    try:
        cs.stop_core()
    except Exception:
        pass
    removed = []
    for path, label in ((st.CONFIG_FILE, "config.yaml"), (st.META_FILE, "profile_meta.json")):
        try:
            if path.exists():
                path.unlink()
                removed.append(label)
        except Exception as e:
            return {"ok": False, "error": f"删除 {label} 失败：{e}"}
    try:
        prefs = st.load_prefs()
        if "pinned_node" in prefs:
            prefs["pinned_node"] = ""
            st.save_prefs(prefs)
    except Exception:
        pass
    _get_pet_quota_alert(force=True)
    return {"ok": True, "removed": removed, "profile": get_profile_info()}


# ---------------- 实时流量与连接采集循环 ----------------
def _traffic_collector_loop():
    last_up_sum = None
    last_down_sum = None
    last_ts = time.time()
    loop_tick = 0

    while True:
        time.sleep(2.0)
        loop_tick += 1
        try:
            data = cs.mihomo_request("GET", "/connections", timeout=2.0)
        except Exception:
            with st.stats_lock:
                st.live_state["up"] = 0
                st.live_state["down"] = 0
                st.live_state["active"] = 0
                st.live_state["conns"] = []
                st.live_state["current_node"] = ""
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

        with st.stats_lock:
            total_du = 0
            total_dd = 0
            for c in conns:
                cid = c.get("id", "")
                if not cid:
                    continue
                active_ids.add(cid)
                up = int(c.get("upload") or 0)
                down = int(c.get("download") or 0)
                is_first = cid not in st.seen_conns
                prev_up, prev_down = st.seen_conns.get(cid, (0, 0))
                du = max(0, up - prev_up)
                dd = max(0, down - prev_down)
                st.seen_conns[cid] = (up, down)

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
                    st.traffic_stats["total_reqs"] += 1
                    st.traffic_stats["recent_reqs"].insert(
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
                    if len(st.traffic_stats["recent_reqs"]) > 80:
                        st.traffic_stats["recent_reqs"] = st.traffic_stats["recent_reqs"][:80]

                if du > 0 or dd > 0:
                    total_du += du
                    total_dd += dd
                    st.traffic_stats["total_up"] += du
                    st.traffic_stats["total_down"] += dd

                    h = st.traffic_stats["by_host"].setdefault(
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

                    n = st.traffic_stats["by_node"].setdefault(node, {"up": 0, "down": 0, "hits": 0})
                    n["up"] += du
                    n["down"] += dd
                    if is_first:
                        n["hits"] += 1

                    a = st.traffic_stats["by_app"].setdefault(app_name, {"up": 0, "down": 0, "hits": 0})
                    a["up"] += du
                    a["down"] += dd
                    if is_first:
                        a["hits"] += 1

                    rt = st.traffic_stats["by_route"].setdefault(route_cat, {"up": 0, "down": 0})
                    rt["up"] += du
                    rt["down"] += dd

                cur_list.append(
                    {
                        "id": cid,
                        "time": time_short,
                        "host": host,
                        "dst_port": str(meta.get("destinationPort") or ""),
                        "net": str(meta.get("network") or "tcp").upper(),
                        "node": node,
                        "rule": rule_label,
                        "route": route_cat,
                        "app": app_name,
                        "spd_up": round(du / dt),
                        "spd_down": round(dd / dt),
                        "up": up,
                        "down": down,
                        "total": up + down,
                    }
                )

            if total_du > 0 or total_dd > 0:
                hb = st.traffic_stats["hourly"].setdefault(hour_key, {"up": 0, "down": 0})
                hb["up"] += total_du
                hb["down"] += total_dd
                db = st.traffic_stats["daily"].setdefault(day_key, {"up": 0, "down": 0})
                db["up"] += total_du
                db["down"] += total_dd

            if len(st.seen_conns) > 2500:
                for k in list(st.seen_conns.keys()):
                    if k not in active_ids:
                        st.seen_conns.pop(k, None)

            if len(st.traffic_stats["by_host"]) > 200:
                items = sorted(
                    st.traffic_stats["by_host"].items(),
                    key=lambda kv: kv[1]["up"] + kv[1]["down"],
                    reverse=True,
                )[:150]
                st.traffic_stats["by_host"] = dict(items)

            for bucket_key in ("by_node", "by_app"):
                if len(st.traffic_stats[bucket_key]) > 100:
                    items = sorted(
                        st.traffic_stats[bucket_key].items(),
                        key=lambda kv: kv[1]["up"] + kv[1]["down"],
                        reverse=True,
                    )[:80]
                    st.traffic_stats[bucket_key] = dict(items)

            if len(st.traffic_stats["hourly"]) > 60:
                cutoff_hour = (datetime.now() - timedelta(hours=48)).strftime("%Y-%m-%d %H")
                st.traffic_stats["hourly"] = {k: v for k, v in st.traffic_stats["hourly"].items() if k >= cutoff_hour}

            if len(st.traffic_stats["daily"]) > 100:
                cutoff_day = (datetime.now() - timedelta(days=90)).strftime("%Y-%m-%d")
                st.traffic_stats["daily"] = {k: v for k, v in st.traffic_stats["daily"].items() if k >= cutoff_day}

            cur_list.sort(key=lambda x: (x["spd_down"] + x["spd_up"], x["total"]), reverse=True)
            st.live_state["up"] = round(spd_up)
            st.live_state["down"] = round(spd_down)
            st.live_state["peak_up"] = max(st.live_state["peak_up"], round(spd_up))
            st.live_state["peak_down"] = max(st.live_state["peak_down"], round(spd_down))
            st.live_state["active"] = len(conns)
            st.live_state["conns"] = cur_list[:80]

        if loop_tick % 5 == 1:
            try:
                pdata = cs.mihomo_request("GET", "/proxies", timeout=1.5)
                pdict = pdata.get("proxies", {})
                for gname, ginfo in pdict.items():
                    if ginfo.get("type") == "Selector" and gname != "GLOBAL":
                        with st.stats_lock:
                            st.live_state["current_node"] = str(ginfo.get("now") or "")
                        break
            except Exception:
                pass

        if loop_tick % 150 == 0:
            threading.Thread(target=_maybe_auto_refresh_subscription, daemon=True).start()

        if now - st.last_save_ts > 15:
            st.last_save_ts = now
            with st.stats_lock:
                st._save_traffic_stats()


# ---------------- 创意功能：流媒体 / AI 解锁体检 ----------------
def probe_unlock_status() -> dict:
    """并发检测当前代理节点对主流 AI 与流媒体平台的解锁与可达情况。"""
    if not cs.is_api_online():
        return {"ok": False, "error": "请先点击「立即连接」启动内核"}

    proxy_addr = st.get_proxy_addr()
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": proxy_addr, "https": proxy_addr})
    )
    ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"

    with st.stats_lock:
        cur_node = str(st.live_state.get("current_node") or "")

    def _fetch(url: str, timeout: float = 5.0):
        t0 = time.perf_counter()
        req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept-Language": "en-US,en;q=0.9"})
        try:
            with opener.open(req, timeout=timeout) as resp:
                code = int(getattr(resp, "status", 200) or 200)
                body = resp.read(4096).decode("utf-8", errors="ignore")
                return code, body, int((time.perf_counter() - t0) * 1000)
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read(2048).decode("utf-8", errors="ignore")
            except Exception:
                pass
            return int(e.code), body, int((time.perf_counter() - t0) * 1000)
        except Exception:
            return 0, "", int((time.perf_counter() - t0) * 1000)

    def _check_chatgpt():
        code, body, ms = _fetch("https://chatgpt.com/cdn-cgi/trace", 5.0)
        loc = ""
        if body:
            m = re.search(r"^loc=([A-Z]{2})", body, re.M)
            if m:
                loc = m.group(1)
        blocked_locs = {"CN", "HK", "RU", "BY", "KP", "IR", "SY"}
        if code == 200 and loc:
            if loc in blocked_locs:
                return {"key": "chatgpt", "name": "ChatGPT", "status": "fail", "label": f"受限 ({loc})", "ms": ms, "loc": loc}
            return {"key": "chatgpt", "name": "ChatGPT", "status": "ok", "label": f"已解锁 ({loc})", "ms": ms, "loc": loc}
        return {"key": "chatgpt", "name": "ChatGPT", "status": "fail", "label": "不可达", "ms": ms, "loc": loc}

    def _check_claude():
        code, body, ms = _fetch("https://claude.ai/cdn-cgi/trace", 5.0)
        loc = ""
        if body:
            m = re.search(r"^loc=([A-Z]{2})", body, re.M)
            if m:
                loc = m.group(1)
        blocked_locs = {"CN", "HK", "MO", "RU", "BY", "KP", "IR", "SY"}
        if code == 200 and loc:
            if loc in blocked_locs:
                return {"key": "claude", "name": "Claude", "status": "fail", "label": f"受限 ({loc})", "ms": ms, "loc": loc}
            return {"key": "claude", "name": "Claude", "status": "ok", "label": f"已解锁 ({loc})", "ms": ms, "loc": loc}
        return {"key": "claude", "name": "Claude", "status": "fail", "label": "不可达", "ms": ms, "loc": loc}

    def _check_gemini():
        code, body, ms = _fetch("https://gemini.google.com/", 5.0)
        if code in (200, 301, 302):
            low = body.lower()
            if "isn't supported in your country" in low or "not available in your country" in low:
                return {"key": "gemini", "name": "Gemini", "status": "fail", "label": "地区受限", "ms": ms}
            return {"key": "gemini", "name": "Gemini", "status": "ok", "label": "已解锁", "ms": ms}
        return {"key": "gemini", "name": "Gemini", "status": "fail", "label": "不可达", "ms": ms}

    def _check_netflix():
        code1, _, ms1 = _fetch("https://www.netflix.com/title/70143836", 5.0)
        if code1 == 200:
            return {"key": "netflix", "name": "Netflix", "status": "ok", "label": "完整解锁", "ms": ms1}
        if code1 == 404:
            code2, _, ms2 = _fetch("https://www.netflix.com/title/80018499", 4.0)
            if code2 == 200:
                return {"key": "netflix", "name": "Netflix", "status": "partial", "label": "仅自制剧", "ms": ms2}
            return {"key": "netflix", "name": "Netflix", "status": "fail", "label": "地区受限", "ms": ms1}
        if code1 == 403:
            return {"key": "netflix", "name": "Netflix", "status": "fail", "label": "被拦截", "ms": ms1}
        return {"key": "netflix", "name": "Netflix", "status": "fail", "label": "不可达", "ms": ms1}

    def _check_youtube():
        code, body, ms = _fetch("https://www.youtube.com/premium", 5.0)
        if code == 200:
            m = re.search(r'"GL"\s*:\s*"([A-Z]{2})"', body)
            loc = m.group(1) if m else ""
            if "not available in your country" in body.lower():
                return {"key": "youtube", "name": "YouTube", "status": "partial", "label": f"无会员 ({loc or '--'})", "ms": ms}
            return {"key": "youtube", "name": "YouTube", "status": "ok", "label": f"已解锁{f' ({loc})' if loc else ''}", "ms": ms}
        return {"key": "youtube", "name": "YouTube", "status": "fail", "label": "不可达", "ms": ms}

    def _check_disney():
        code, body, ms = _fetch("https://www.disneyplus.com/", 5.0)
        if code in (200, 301, 302):
            if "unavailable" in body.lower() or "not available" in body.lower():
                return {"key": "disney", "name": "Disney+", "status": "fail", "label": "地区受限", "ms": ms}
            return {"key": "disney", "name": "Disney+", "status": "ok", "label": "可访问", "ms": ms}
        if code == 403:
            return {"key": "disney", "name": "Disney+", "status": "fail", "label": "受限 (403)", "ms": ms}
        return {"key": "disney", "name": "Disney+", "status": "fail", "label": "不可达", "ms": ms}

    tasks = [_check_chatgpt, _check_claude, _check_gemini, _check_netflix, _check_youtube, _check_disney]
    results = [None] * len(tasks)
    threads = []
    for idx, fn in enumerate(tasks):
        def _runner(i=idx, f=fn):
            try:
                results[i] = f()
            except Exception:
                results[i] = {"key": f"t{i}", "name": "未知", "status": "fail", "label": "检测异常", "ms": 0}
        t = threading.Thread(target=_runner, daemon=True)
        t.start()
        threads.append(t)
    for t in threads:
        t.join(timeout=6.0)

    items = [r for r in results if r is not None]
    exit_loc = ""
    for it in items:
        if it.get("loc"):
            exit_loc = it["loc"]
            break
    return {"ok": True, "node": cur_node, "exit_loc": exit_loc, "items": items}


# ---------------- 创意功能：异常自动切节点（故障自愈） ----------------
def set_auto_heal(enable: bool) -> dict:
    prefs = st.load_prefs()
    prefs["auto_heal"] = bool(enable)
    st.save_prefs(prefs)
    return {"ok": True, "auto_heal": bool(enable)}


def _detect_node_region(node_name: str) -> str:
    s = str(node_name or "").upper()
    for reg, kws in st.REGION_KEYWORDS.items():
        if reg == "自动":
            continue
        if any(k.upper() in s for k in kws):
            return reg
    return ""


def _auto_heal_loop():
    """后台每 45 秒静默探活当前节点；连续 2 次超时且开启自愈时自动切至同地区最快备用节点。"""
    fail_streak = 0
    while True:
        time.sleep(45.0)
        try:
            if not cs.is_api_online():
                fail_streak = 0
                with st.stats_lock:
                    st.live_state["node_delay"] = 0
                continue
            cfg = cs.mihomo_request("GET", "/configs", timeout=2.0)
            if str(cfg.get("mode") or "rule").lower() == "direct":
                fail_streak = 0
                continue
            pdata = cs.mihomo_request("GET", "/proxies", timeout=2.5)
            proxies = pdata.get("proxies", {})
            gname, ginfo = None, None
            for n, info in proxies.items():
                if info.get("type") == "Selector" and n != "GLOBAL":
                    gname, ginfo = n, info
                    break
            if not gname or not ginfo:
                continue
            cur_node = str(ginfo.get("now") or "")
            if not cur_node or cur_node in ("DIRECT", "REJECT"):
                fail_streak = 0
                continue

            # 测当前节点延迟
            cur_delay = 0
            try:
                r = cs.mihomo_request(
                    "GET",
                    f"/proxies/{urllib.parse.quote(cur_node, safe='')}/delay?timeout=3500&url={urllib.parse.quote(st.DELAY_TEST_URL, safe='')}",
                    timeout=4.5,
                )
                cur_delay = int(r.get("delay") or 0)
            except Exception:
                cur_delay = 0

            if cur_delay > 0:
                fail_streak = 0
                with st.stats_lock:
                    st.live_state["node_delay"] = cur_delay
                continue

            fail_streak += 1
            with st.stats_lock:
                st.live_state["node_delay"] = -1

            prefs = st.load_prefs()
            if not bool(prefs.get("auto_heal", True)) or fail_streak < 2:
                continue

            # 连续 2 次超时：优先在同地区找最快备用节点，否则全局找最快备用节点
            all_nodes = [c for c in (ginfo.get("all") or []) if c not in (cur_node, "DIRECT", "REJECT")]
            reg = _detect_node_region(cur_node)
            same_reg = [c for c in all_nodes if reg and _detect_node_region(c) == reg]
            pool = (same_reg[:8] + [c for c in all_nodes if c not in same_reg][:6]) if same_reg else all_nodes[:10]

            best_node = None
            best_delay = 99999
            for cand in pool:
                try:
                    r2 = cs.mihomo_request(
                        "GET",
                        f"/proxies/{urllib.parse.quote(cand, safe='')}/delay?timeout=2500&url={urllib.parse.quote(st.DELAY_TEST_URL, safe='')}",
                        timeout=3.5,
                    )
                    d2 = int(r2.get("delay") or 0)
                    if 0 < d2 < best_delay:
                        best_delay = d2
                        best_node = cand
                        if same_reg and cand in same_reg and d2 < 260:
                            break
                except Exception:
                    continue

            if best_node:
                cs.mihomo_request("PUT", f"/proxies/{urllib.parse.quote(gname, safe='')}", {"name": best_node}, timeout=3)
                fail_streak = 0
                now_ts = time.time()
                short_name = best_node if len(best_node) <= 16 else best_node[:15] + "…"
                with st.stats_lock:
                    st.live_state["current_node"] = best_node
                    st.live_state["node_delay"] = best_delay
                    st.live_state["last_heal"] = {
                        "ts": int(now_ts),
                        "from": cur_node,
                        "to": best_node,
                        "delay": best_delay,
                    }
                    st.live_state["pet_event"] = f"刚刚有点卡，已帮你切到 {short_name} 啦~"
                    st.live_state["pet_event_ts"] = now_ts
        except Exception:
            pass
