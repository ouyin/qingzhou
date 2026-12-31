let state = { core_running: false, api_online: false, sysproxy: { enabled: false }, mode: "rule", scene: "daily" };
let groups = [], delays = {}, types = {}, activeGroup = "", activeRegion = "ALL", curPage = "home", curPeriod = "day";
let favNodes = new Set();
try {
  const rawFav = JSON.parse(localStorage.getItem("qz_fav_nodes") || "[]");
  if (Array.isArray(rawFav)) rawFav.forEach(x => { if (x) favNodes.add(String(x)); });
} catch {}
let nodeSort = localStorage.getItem("qz_node_sort") === "delay" ? "delay" : "default";
let ipMasked = true;
let lastProbeData = null;
let toastTimer = null;

const fmtBytes = (b) => {
  b = Number(b || 0);
  if (b < 1024) return b.toFixed(0) + " B";
  if (b < 1024 ** 2) return (b / 1024).toFixed(1) + " KB";
  if (b < 1024 ** 3) return (b / 1024 ** 2).toFixed(1) + " MB";
  return (b / 1024 ** 3).toFixed(2) + " GB";
};
const fmtUp = (s) => {
  if (!s) return "-";
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  return h > 0 ? `${h}h ${m}m` : (m > 0 ? `${m}m ${sec}s` : `${sec}s`);
};
const esc = (s) => String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

const REGION_RULES = [
  { code: "HK", cls: "reg-hk", re: /香港|\bHK\b|Hong\s*Kong/i, stripPrefix: /^HK\s+(?=[\u4e00-\u9fa5])/i },
  { code: "JP", cls: "reg-jp", re: /日本|\bJP\b|Japan|东京|大阪/i, stripPrefix: /^JP\s+(?=[\u4e00-\u9fa5])/i },
  { code: "SG", cls: "reg-sg", re: /新加坡|\bSG\b|Singapore|狮城/i, stripPrefix: /^SG\s+(?=[\u4e00-\u9fa5])/i },
  { code: "TW", cls: "reg-tw", re: /台湾|\bTW\b|Taiwan|台北/i, stripPrefix: /^TW\s+(?=[\u4e00-\u9fa5])/i },
  { code: "US", cls: "reg-us", re: /美国|\bUS\b|United\s*States|洛杉矶|硅谷|西雅图/i, stripPrefix: /^US\s+(?=[\u4e00-\u9fa5])/i },
  { code: "KR", cls: "reg-kr", re: /韩国|\bKR\b|Korea|首尔/i, stripPrefix: /^KR\s+(?=[\u4e00-\u9fa5])/i },
  { code: "UK", cls: "reg-eu", re: /英国|\b(UK|GB)\b|伦敦/i, stripPrefix: /^(UK|GB)\s+(?=[\u4e00-\u9fa5])/i },
  { code: "EU", cls: "reg-eu", re: /德国|法国|荷兰|欧洲|\b(DE|FR|NL|EU)\b|法兰克福/i, stripPrefix: /^(DE|FR|NL|EU)\s+(?=[\u4e00-\u9fa5])/i },
  { code: "AUTO", cls: "reg-auto", re: /^(自动|故障|直连|DIRECT|REJECT|全局)/i, stripPrefix: null },
];
const REGION_LABELS = {
  ALL: "全部",
  HK: "香港",
  JP: "日本",
  SG: "新加坡",
  TW: "台湾",
  US: "美国",
  KR: "韩国",
  UK: "英国",
  EU: "欧洲",
  AUTO: "策略/直连",
  OTHER: "其他",
};
const REGION_ORDER = ["HK", "JP", "SG", "TW", "US", "KR", "UK", "EU", "AUTO", "OTHER"];

function getNodeRegionCode(rawName) {
  const s = String(rawName ?? "").replace(/\uD83C[\uDDE6-\uDDFF]/g, "").replace(/[\uFE0E\uFE0F\u200B-\u200D]/g, "").replace(/\s+/g, " ").trim();
  if (!s || s === "-") return "OTHER";
  for (const r of REGION_RULES) {
    if (r.re.test(s)) return r.code;
  }
  return "OTHER";
}

function renderSignalHtml(d, labelOverride = "") {
  let lv = "";
  if (d > 0) {
    lv = d < 160 ? "lv-4" : (d < 280 ? "lv-3" : (d < 450 ? "lv-2" : "lv-1"));
  }
  const txt = labelOverride || (d > 0 ? `${d} ms` : (d < 0 ? "超时" : "测速"));
  return `<span class="sig-bars ${lv}" aria-hidden="true"><i></i><i></i><i></i><i></i></span><span>${esc(txt)}</span>`;
}

function formatNodeHtml(rawName) {
  let s = String(rawName ?? "").replace(/\uD83C[\uDDE6-\uDDFF]/g, "").replace(/[\uFE0E\uFE0F\u200B-\u200D]/g, "").replace(/\s+/g, " ").trim();
  if (!s || s === "-") return "-";
  for (const r of REGION_RULES) {
    if (r.re.test(s)) {
      if (r.stripPrefix) s = s.replace(r.stripPrefix, "").trim();
      return `<span class="reg-badge ${r.cls}">${r.code}</span><span>${esc(s)}</span>`;
    }
  }
  return `<span>${esc(s)}</span>`;
}

const _spdHist = Array(26).fill(0);
let _wavePhase = 0;
function updateSparkline(downBps, upBps, connected) {
  const lineEl = document.getElementById("heroSparkLine");
  const areaEl = document.getElementById("heroSparkArea");
  if (!lineEl || !areaEl) return;
  _wavePhase += 0.65;
  const total = Math.max(0, Number(downBps || 0) + Number(upBps || 0));
  _spdHist.push(total);
  if (_spdHist.length > 26) _spdHist.shift();
  const W = 240, H = 34, base = 30, topPad = 4;
  const maxVal = Math.max(..._spdHist, 16 * 1024);
  const pts = _spdHist.map((v, idx) => {
    const x = (idx / (_spdHist.length - 1)) * W;
    const norm = v > 0 ? Math.pow(Math.min(1, v / maxVal), 0.55) : 0;
    const idleWave = connected ? (Math.sin(_wavePhase + idx * 0.45) * 1.3 + 1.6) : 0;
    const y = Math.max(topPad, base - norm * (base - topPad) - (v > 0 ? 1.5 : idleWave));
    return [Number(x.toFixed(1)), Number(y.toFixed(1))];
  });
  let d = `M${pts[0][0]},${pts[0][1]}`;
  for (let i = 1; i < pts.length; i++) {
    const mx = ((pts[i - 1][0] + pts[i][0]) / 2).toFixed(1);
    const my = ((pts[i - 1][1] + pts[i][1]) / 2).toFixed(1);
    d += ` Q${pts[i - 1][0]},${pts[i - 1][1]} ${mx},${my}`;
  }
  const last = pts[pts.length - 1];
  d += ` L${last[0]},${last[1]}`;
  lineEl.setAttribute("d", d);
  areaEl.setAttribute("d", `${d} L${W},${H} L0,${H} Z`);
}

const MASCOT_TIPS = {
  anime: ["轻舟全速护航中~", "摸摸头，今天也顺风顺水~", "双击桌面上的我也能打开这里哦~"],
  xianxia: ["御剑乘风，仙途顺遂~", "灵脉清朗，道友尽管畅游~", "仙风拂面，今日宜冲浪~"],
  apocalypse: ["信号满格，安全信道值守中~", "荒原电台一切正常，指挥官~", "补给充足，随时出发~"],
  cyberpunk: ["神经链路同步率 100%~", "量子隧道已锁定最优频段~", "全息核心运转良好~"],
  minimal: ["连接稳定，专注高效办公~", "智能分流规则已就绪~"],
};
let _mascotTipTimer = null;
function triggerMascotPulse(tipText = "") {
  const box = document.getElementById("heroMascot");
  const tip = document.getElementById("mascotTip");
  if (box) {
    box.classList.remove("pulse");
    void box.offsetWidth;
    box.classList.add("pulse");
  }
  if (tip && tipText) {
    tip.textContent = tipText;
    tip.classList.add("show");
    clearTimeout(_mascotTipTimer);
    _mascotTipTimer = setTimeout(() => tip.classList.remove("show"), 2600);
  }
}

const showToast = (msg, isErr = false) => {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.className = "toast show" + (isErr ? " err" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove("show"), 3000);
};
const api = async (url, opts = {}) => {
  const headers = {
    "Content-Type": "application/json",
    ...(window.__QZ_TOKEN__ ? { "X-Qingzhou-Token": window.__QZ_TOKEN__ } : {}),
    ...(opts.headers || {}),
  };
  const r = await fetch(url, { ...opts, headers });
  return r.json();
};

function applyAppearance(alphaPct, blurPx) {
  const a = Math.min(95, Math.max(15, Number(alphaPct) || 42));
  const b = Math.min(20, Math.max(0, Number(blurPx) || 0));
  document.documentElement.style.setProperty("--card-alpha", (a / 100).toFixed(2));
  document.documentElement.style.setProperty("--card-blur", b + "px");
  const av = document.getElementById("alphaVal");
  const bv = document.getElementById("blurVal");
  const ra = document.getElementById("rngCardAlpha");
  const rb = document.getElementById("rngCardBlur");
  if (av) av.textContent = a + "%";
  if (bv) bv.textContent = b + "px";
  if (ra) ra.value = String(a);
  if (rb) rb.value = String(b);
}

async function loadBgInfo() {
  try {
    const r = await api("/api/bg/info");
    const el = document.getElementById("bgModeTxt");
    if (el) el.textContent = r && r.custom ? "当前：自定义背景图" : "当前：默认内置背景";
  } catch {}
}

const STYLE_LABELS = { anime: "二次元", xianxia: "仙侠古风", apocalypse: "末世废土", cyberpunk: "赛博科技", spring: "新春贺岁", minimal: "极简办公" };
const STYLE_META = {};
let _themeCategories = [
  { id: "all", label: "全部" },
  { id: "classic", label: "经典风格" },
  { id: "festival", label: "传统节日" },
  { id: "solar", label: "二十四节气" },
];
let _themeList = [];
let _curThemeCat = "all";
const PAGE_LABELS = { home: "总览控制台", nodes: "节点切换", context: "流量上下文", profile: "订阅与规则", appearance: "外观设置" };
let curStyle = (window.__QZ_STYLE__ && STYLE_LABELS[window.__QZ_STYLE__]) ? window.__QZ_STYLE__ : (localStorage.getItem("qz_style") || "anime");
let curTheme = (window.__QZ_THEME__ === "dark" || (!window.__QZ_THEME__ && localStorage.getItem("qz_theme") === "dark")) ? "dark" : "light";
let customBgVer = 0;
let _lastAppliedBgKey = window.__QZ_STYLE__ ? (curStyle === "minimal" ? "minimal" : `${curStyle}:${customBgVer}`) : "";
let _lastAppliedMascotStyle = window.__QZ_STYLE__ ? curStyle : "";
let _styleSaveTimer = null;
let _themeSaveTimer = null;
let _styleSwitchSeq = 0;
let _activeBgSlot = 0;
let _snapClearTimer = null;
const _decodedAssets = new Map();
const _MAX_DECODED_ASSETS = 8;

function ensureImageDecoded(url, timeoutMs = 260) {
  if (!url) return Promise.resolve();
  const cached = _decodedAssets.get(url);
  if (cached && cached.ready) {
    _decodedAssets.delete(url);
    _decodedAssets.set(url, cached);
    return Promise.resolve();
  }
  let p = cached && cached.promise;
  if (!p) {
    if (_decodedAssets.size >= _MAX_DECODED_ASSETS) {
      const oldestKey = _decodedAssets.keys().next().value;
      if (oldestKey) _decodedAssets.delete(oldestKey);
    }
    const img = new Image();
    img.decoding = "async";
    img.src = url;
    const entry = { img, ready: false, promise: null };
    p = (typeof img.decode === "function"
      ? img.decode().catch(() => {})
      : new Promise(res => {
          if (img.complete) return res();
          img.onload = img.onerror = () => res();
        })
    ).then(() => { entry.ready = true; });
    entry.promise = p;
    _decodedAssets.set(url, entry);
  }
  if (!timeoutMs || timeoutMs <= 0) return p;
  return Promise.race([p, new Promise(res => setTimeout(res, timeoutMs))]);
}

function preloadThemeAssets() {
  // 按需懒加载：启动时仅预解码当前激活主题，悬停其他主题卡片时再提前预解码，支持 50+ 节气/节日主题不占内存
  if (curStyle && curStyle !== "minimal") {
    ensureImageDecoded(`/api/bg?style=${encodeURIComponent(curStyle)}&v=${customBgVer}`, 0);
    ensureImageDecoded(`/api/mascot?style=${encodeURIComponent(curStyle)}`, 0);
  }
}
setTimeout(preloadThemeAssets, 400);

function runZeroJankSwap(applyFn) {
  const root = document.documentElement;
  clearTimeout(_snapClearTimer);
  root.classList.add("qz-theme-snap");
  try {
    applyFn();
  } finally {
    _snapClearTimer = setTimeout(() => {
      requestAnimationFrame(() => root.classList.remove("qz-theme-snap"));
    }, 32);
  }
}

function refreshBgImage(styleOverride = null, forceBust = false, animated = true) {
  if (forceBust) {
    customBgVer += 1;
    _decodedAssets.clear();
  }
  const st = styleOverride || curStyle || "anime";
  if (st === "minimal") {
    _lastAppliedBgKey = "minimal";
    return;
  }
  const key = `${st}:${customBgVer}`;
  if (!forceBust && _lastAppliedBgKey === key) return;
  _lastAppliedBgKey = key;
  const url = `/api/bg?style=${encodeURIComponent(st)}&v=${customBgVer}`;
  const bgA = document.getElementById("qzBgA");
  const bgB = document.getElementById("qzBgB");
  if (!bgA || !bgB) {
    document.documentElement.style.setProperty("--bg-url", `url('${url}')`);
    return;
  }
  if (!animated) {
    const activeEl = _activeBgSlot === 0 ? bgA : bgB;
    activeEl.style.backgroundImage = `url('${url}')`;
    activeEl.classList.add("is-active");
    (_activeBgSlot === 0 ? bgB : bgA).classList.remove("is-active");
    return;
  }
  const nextSlot = _activeBgSlot === 0 ? 1 : 0;
  const prevEl = _activeBgSlot === 0 ? bgA : bgB;
  const nextEl = nextSlot === 0 ? bgA : bgB;
  nextEl.style.backgroundImage = `url('${url}')`;
  _activeBgSlot = nextSlot;
  requestAnimationFrame(() => {
    nextEl.classList.add("is-active");
    prevEl.classList.remove("is-active");
  });
}

function applyThemeUI(theme, persist = true) {
  const t = theme === "dark" ? "dark" : "light";
  curTheme = t;
  localStorage.setItem("qz_theme", t);
  runZeroJankSwap(() => {
    document.documentElement.setAttribute("data-theme", t);
    const ico = document.getElementById("themeBtnIco");
    const txt = document.getElementById("themeBtnTxt");
    const appBtn = document.getElementById("btnAppearanceTheme");
    if (ico) ico.textContent = t === "dark" ? "☀️" : "🌙";
    if (txt) txt.textContent = t === "dark" ? "明亮" : "夜琉璃";
    if (appBtn) appBtn.textContent = t === "dark" ? "☀️ 切换日间明亮" : "🌙 切换夜琉璃";
    const lbl = document.getElementById("styleCurTxt");
    if (lbl) lbl.textContent = `当前：${STYLE_LABELS[curStyle] || curStyle} · ${t === "dark" ? "夜间暗黑琉璃" : "日间清透琉璃"}`;
  });
  if (persist) {
    clearTimeout(_themeSaveTimer);
    _themeSaveTimer = setTimeout(async () => {
      try {
        await api("/api/theme", { method: "POST", body: JSON.stringify({ theme: t }) });
      } catch {}
    }, 180);
    showToast(t === "dark" ? "已切换为「夜间暗黑琉璃」模式" : "已切换为「日间清透琉璃」模式");
  }
}

async function applyStyleUI(style, animated = false) {
  const s = STYLE_LABELS[style] ? style : "anime";
  const seq = ++_styleSwitchSeq;
  curStyle = s;
  localStorage.setItem("qz_style", s);
  document.querySelectorAll("#styleGrid .style-card").forEach(c => c.classList.toggle("active", c.dataset.style === s));
  if (animated && s !== "minimal") {
    const bgUrl = `/api/bg?style=${encodeURIComponent(s)}&v=${customBgVer}`;
    const avUrl = `/api/mascot?style=${encodeURIComponent(s)}`;
    await Promise.all([ensureImageDecoded(bgUrl, 260), ensureImageDecoded(avUrl, 160)]);
    if (seq !== _styleSwitchSeq) return;
  }
  runZeroJankSwap(() => {
    document.documentElement.setAttribute("data-theme", curTheme);
    document.documentElement.setAttribute("data-style", s);
    const lbl = document.getElementById("styleCurTxt");
    if (lbl) lbl.textContent = `当前：${STYLE_LABELS[s]} · ${curTheme === "dark" ? "夜间暗黑琉璃" : "日间清透琉璃"}`;
    const mascotImg = document.querySelector(".hero-mascot img");
    if (mascotImg && _lastAppliedMascotStyle !== s) {
      _lastAppliedMascotStyle = s;
      mascotImg.src = `/api/mascot?style=${encodeURIComponent(s)}`;
    }
    refreshBgImage(s, false, animated);
  });
}

function updateTopbarStatus() {
  const dot = document.getElementById("topStatusDot");
  const txt = document.getElementById("topStatusTxt");
  if (!dot || !txt) return;
  const pOn = !!(state.sysproxy && state.sysproxy.enabled);
  const tunOn = !!state.tun_enabled;
  const hasConfig = state.config_exists !== false;
  const connected = !!(state.core_running && (pOn || tunOn));
  dot.classList.toggle("on", connected);
  const sp = state.speed || {};
  const pageTitle = PAGE_LABELS[curPage] || "总览控制台";
  if (!hasConfig) {
    txt.textContent = `轻舟 · ${pageTitle} · 待导入订阅`;
  } else if (connected) {
    txt.textContent = `轻舟 · ${pageTitle} · 已启航（↓ ${fmtBytes(sp.down || 0)}/s）`;
  } else {
    txt.textContent = `轻舟 · ${pageTitle} · 准备就绪`;
  }
}

function go(page, focusSub = false) {
  curPage = page;
  document.querySelectorAll(".page").forEach(p => p.classList.remove("active"));
  document.querySelectorAll(".nav-pill[data-page]").forEach(b => b.classList.toggle("active", b.dataset.page === page));
  document.getElementById("page-" + page).classList.add("active");
  updateTopbarStatus();
  if (page === "nodes") loadProxies();
  if (page === "context") loadTraffic();
  if (page === "profile") {
    loadProfile(); loadRules(); loadSettings(); loadLogs();
    if (focusSub) {
      setTimeout(() => {
        const inp = document.getElementById("subUrl");
        if (inp) { inp.focus(); inp.scrollIntoView({ behavior: "smooth", block: "center" }); }
      }, 60);
    }
  }
  if (page === "appearance") { loadBgInfo(); loadSettings(); }
}

function guideToSubscription(msg = "请先粘贴 Clash / Mihomo 订阅链接并点击「导入并更新」") {
  go("profile", true);
  showToast(msg);
}

if (window.__QZ_FRAMELESS__) {
  document.body.classList.add("is-frameless");
}
const setMaxIcon = (isMax) => {
  const svg = document.getElementById("icoWinMax");
  if (!svg) return;
  svg.innerHTML = isMax
    ? '<path d="M4.2 2.2h5.6v5.6"/><rect x="2.2" y="4.2" width="5.6" height="5.6" rx="1.2"/>'
    : '<rect x="2" y="2" width="8" height="8" rx="1.5"/>';
};
const toggleWinMax = async () => {
  if (!window.__QZ_FRAMELESS__) return;
  try {
    const r = await api("/api/window", { method: "POST", body: JSON.stringify({ action: "toggle_max" }) });
    if (r && r.ok) setMaxIcon(!!r.maximized);
  } catch {}
};
const btnWinMin = document.getElementById("btnWinMin");
const btnWinMax = document.getElementById("btnWinMax");
const btnWinClose = document.getElementById("btnWinClose");
const qzDragZone = document.getElementById("qzDragZone");
if (btnWinMin) btnWinMin.addEventListener("click", () => api("/api/window", { method: "POST", body: JSON.stringify({ action: "minimize" }) }));
if (btnWinMax) btnWinMax.addEventListener("click", toggleWinMax);
if (qzDragZone) qzDragZone.addEventListener("dblclick", toggleWinMax);
if (btnWinClose) btnWinClose.addEventListener("click", () => api("/api/window", { method: "POST", body: JSON.stringify({ action: "close" }) }));

const handleThemeToggle = () => applyThemeUI(curTheme === "dark" ? "light" : "dark", true);
const btnTopTheme = document.getElementById("btnToggleTheme");
const btnAppTheme = document.getElementById("btnAppearanceTheme");
if (btnTopTheme) btnTopTheme.addEventListener("click", handleThemeToggle);
if (btnAppTheme) btnAppTheme.addEventListener("click", handleThemeToggle);

document.querySelectorAll(".nav-pill[data-page]").forEach(b => b.addEventListener("click", () => go(b.dataset.page)));
applyThemeUI(curTheme, false);
applyStyleUI(curStyle);
document.querySelectorAll("#styleGrid .style-card").forEach(btn => btn.addEventListener("click", () => {
  const s = btn.dataset.style || "anime";
  if (s === curStyle) return;
  applyStyleUI(s, true);
  clearTimeout(_styleSaveTimer);
  _styleSaveTimer = setTimeout(async () => {
    const r = await api("/api/style", { method: "POST", body: JSON.stringify({ style: s }) });
    if (!r || !r.ok) return showToast("风格保存失败", true);
    showToast(`已切换为「${STYLE_LABELS[s] || s}」风格`);
  }, 250);
}));
const savedAlpha = localStorage.getItem("qz_card_alpha");
const savedBlur = localStorage.getItem("qz_card_blur");
applyAppearance(savedAlpha !== null ? Number(savedAlpha) : 42, savedBlur !== null ? Number(savedBlur) : 6);

document.getElementById("rngCardAlpha").addEventListener("input", (e) => {
  const a = Number(e.target.value);
  localStorage.setItem("qz_card_alpha", String(a));
  applyAppearance(a, localStorage.getItem("qz_card_blur") ?? 6);
});
document.getElementById("rngCardBlur").addEventListener("input", (e) => {
  const b = Number(e.target.value);
  localStorage.setItem("qz_card_blur", String(b));
  applyAppearance(localStorage.getItem("qz_card_alpha") ?? 42, b);
});
document.getElementById("btnResetAppearance").addEventListener("click", () => {
  localStorage.removeItem("qz_card_alpha");
  localStorage.removeItem("qz_card_blur");
  applyAppearance(42, 6);
  showToast("已恢复默认卡片透明度与磨砂度");
});
document.getElementById("btnUploadBg").addEventListener("click", () => {
  document.getElementById("bgFileInput").click();
});
document.getElementById("bgFileInput").addEventListener("change", (e) => {
  const file = e.target.files && e.target.files[0];
  if (!file) return;
  if (file.size > 15 * 1024 * 1024) {
    showToast("图片超过 15 MB，请换一张小一点的图片", true);
    e.target.value = "";
    return;
  }
  const reader = new FileReader();
  reader.onload = async () => {
    showToast("正在上传背景图...");
    const r = await api("/api/bg", {
      method: "POST",
      body: JSON.stringify({ filename: file.name, data: reader.result }),
    });
    e.target.value = "";
    if (!r || !r.ok) return showToast((r && r.error) || "上传失败", true);
    refreshBgImage(null, true);
    loadBgInfo();
    showToast("背景图已更换");
  };
  reader.readAsDataURL(file);
});
document.getElementById("btnResetBg").addEventListener("click", async () => {
  const r = await api("/api/bg/reset", { method: "POST" });
  if (!r || !r.ok) return showToast((r && r.error) || "恢复失败", true);
  refreshBgImage(null, true);
  loadBgInfo();
  showToast("已恢复默认背景图");
});
const setPeekBg = (on) => {
  document.body.classList.toggle("peek-bg", !!on);
};
document.getElementById("btnPeekBg").addEventListener("click", (e) => {
  e.stopPropagation();
  if (curStyle === "minimal") return showToast("极简办公风格无背景壁纸，可先切换到其他主题~");
  setPeekBg(true);
});
document.getElementById("btnExitPeek").addEventListener("click", (e) => {
  e.stopPropagation();
  setPeekBg(false);
});
document.addEventListener("click", () => {
  if (document.body.classList.contains("peek-bg")) setPeekBg(false);
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && document.body.classList.contains("peek-bg")) setPeekBg(false);
});
document.getElementById("heroMascot").addEventListener("click", () => {
  const pool = MASCOT_TIPS[curStyle] || MASCOT_TIPS.anime;
  const connected = state.core_running && ((state.sysproxy && state.sysproxy.enabled) || state.tun_enabled);
  const msg = connected ? pool[Math.floor(Math.random() * pool.length)] : "点右侧按钮就可以启航啦~";
  triggerMascotPulse(msg);
});
document.getElementById("btnQuit").addEventListener("click", async () => {
  await api("/api/quit", { method: "POST" });
  window.close();
});
document.getElementById("btnConnect").addEventListener("click", toggleConnect);
document.querySelectorAll(".scene-card[data-scene]").forEach(b => b.addEventListener("click", async () => {
  if (state.config_exists === false) return guideToSubscription("请先导入订阅链接后再选择场景");
  showToast("正在切换场景...");
  const r = await api("/api/scene", { method: "POST", body: JSON.stringify({ scene: b.dataset.scene }) });
  if (!r.ok) return showToast(r.error || "切换失败", true);
  triggerMascotPulse(r.message || "场景已切换~");
  showToast(r.message || "场景已切换");
  await refreshStatus();
  await loadProxies();
}));
document.querySelectorAll("button[data-mode]").forEach(b => b.addEventListener("click", async () => {
  const r = await api("/api/mode", { method: "PATCH", body: JSON.stringify({ mode: b.dataset.mode }) });
  if (!r.ok) return showToast(r.error || "切换失败", true);
  showToast(`已切换为「${{ rule: "规则", global: "全局", direct: "直连" }[b.dataset.mode]}」模式`);
  refreshStatus();
}));
function updateSortBtnUI() {
  const b = document.getElementById("btnSortDelay");
  if (!b) return;
  const on = nodeSort === "delay";
  b.classList.toggle("primary", on);
  b.textContent = on ? "⚡ 延迟升序中" : "⚡ 按延迟排序";
}
updateSortBtnUI();

let _favSyncTimer = null;
function persistFavAndSort() {
  const arr = Array.from(favNodes);
  localStorage.setItem("qz_fav_nodes", JSON.stringify(arr));
  localStorage.setItem("qz_node_sort", nodeSort);
  clearTimeout(_favSyncTimer);
  _favSyncTimer = setTimeout(() => {
    api("/api/settings/fav-nodes", { method: "POST", body: JSON.stringify({ fav_nodes: arr, node_sort: nodeSort }) }).catch(() => {});
  }, 200);
}

document.getElementById("btnSortDelay").addEventListener("click", () => {
  nodeSort = nodeSort === "delay" ? "default" : "delay";
  updateSortBtnUI();
  persistFavAndSort();
  renderProxies();
  showToast(nodeSort === "delay" ? "已按延迟从低到高排序（★收藏置顶）" : "已恢复默认顺序（★收藏置顶）");
});

function maskIpStr(ip) {
  if (!ip) return "未获取";
  if (!ipMasked) return ip;
  if (ip.includes(".")) {
    const p = ip.split(".");
    if (p.length === 4) return `${p[0]}.***.***.${p[3]}`;
  }
  if (ip.includes(":")) {
    const p = ip.split(":").filter(Boolean);
    if (p.length >= 2) return `${p[0]}:***:${p[p.length - 1]}`;
  }
  return ip;
}

function renderProbeIpUI() {
  const badge = document.getElementById("probeIpBadge");
  const maskBtn = document.getElementById("btnToggleIpMask");
  const locEl = document.getElementById("probeLocTxt");
  if (!lastProbeData || !badge) return;
  const ip = lastProbeData.ip || "";
  badge.textContent = ip ? maskIpStr(ip) : "获取超时";
  if (maskBtn) {
    maskBtn.style.display = ip ? "inline-block" : "none";
    maskBtn.textContent = ipMasked ? "👁 显示" : "🙈 隐藏";
  }
  const viaTxt = lastProbeData.via_proxy ? "代理出口" : "本地直连";
  const ispPart = lastProbeData.isp ? ` · ${lastProbeData.isp}` : "";
  if (locEl) locEl.textContent = `${viaTxt} · ${lastProbeData.location || "未知地区"}${ispPart}（${lastProbeData.checked_at || ""}）`;
}

document.getElementById("btnToggleIpMask").addEventListener("click", () => {
  ipMasked = !ipMasked;
  renderProbeIpUI();
});

async function runConnectivityProbe() {
  const btn = document.getElementById("btnProbeConn");
  if (!btn || btn.disabled) return;
  btn.disabled = true;
  btn.textContent = "检测中...";
  document.getElementById("probeIpBadge").textContent = "探测中...";
  document.querySelectorAll("#probeSitesGrid .probe-site").forEach(el => {
    el.className = "probe-site";
    const msEl = el.querySelector(".ps-ms");
    if (msEl) msEl.textContent = "测速中";
  });
  try {
    const r = await api("/api/connectivity");
    if (!r || !r.ok) {
      showToast((r && r.error) || "连通性检测失败", true);
      return;
    }
    lastProbeData = r;
    renderProbeIpUI();
    (r.sites || []).forEach(s => {
      const box = document.querySelector(`#probeSitesGrid .probe-site[data-probe-site="${s.key}"]`);
      if (!box) return;
      const msEl = box.querySelector(".ps-ms");
      if (s.ok && s.ms > 0) {
        box.className = "probe-site " + (s.ms < 420 ? "ok" : "warn");
        if (msEl) msEl.textContent = `${s.ms} ms`;
      } else {
        box.className = "probe-site bad";
        if (msEl) msEl.textContent = "超时";
      }
    });
    const okCnt = (r.sites || []).filter(x => x.ok).length;
    showToast(`连通性检测完成：${okCnt}/${(r.sites || []).length} 个站点畅通`);
  } catch {
    showToast("连通性检测异常，请检查后台服务", true);
  } finally {
    btn.disabled = false;
    btn.textContent = "⚡ 速查连通性";
  }
}
document.getElementById("btnProbeConn").addEventListener("click", runConnectivityProbe);

async function copyTextSafe(txt) {
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(txt);
      return true;
    }
  } catch {}
  const ta = document.createElement("textarea");
  ta.value = txt;
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.select();
  let ok = false;
  try { ok = document.execCommand("copy"); } catch {}
  document.body.removeChild(ta);
  return ok;
}

document.querySelectorAll("button[data-copy-shell]").forEach(btn => btn.addEventListener("click", async () => {
  const kind = btn.dataset.copyShell;
  const port = state.proxy_port || 7890;
  const addr = state.proxy_addr || `127.0.0.1:${port}`;
  const hp = ["http", addr].join("://");
  const sp = ["socks5", addr].join("://");
  let cmd = "", label = "";
  if (kind === "ps") {
    cmd = `$env:HTTP_PROXY="${hp}"; $env:HTTPS_PROXY="${hp}"; $env:ALL_PROXY="${sp}"`;
    label = "PowerShell";
  } else if (kind === "cmd") {
    cmd = `set HTTP_PROXY=${hp}&& set HTTPS_PROXY=${hp}`;
    label = "CMD";
  } else {
    cmd = `export http_proxy=${hp} https_proxy=${hp} all_proxy=${sp}`;
    label = "Bash / Git";
  }
  const ok = await copyTextSafe(cmd);
  if (ok) showToast(`已复制 ${label} 终端代理命令（端口 ${port}）`);
  else showToast("复制失败，请手动设置端口 " + port, true);
}));

document.getElementById("btnDoctor").addEventListener("click", runDoctor);
document.getElementById("nodeSearch").addEventListener("input", renderProxies);
document.getElementById("btnTestAll").addEventListener("click", testAllNodes);
document.getElementById("btnRefreshNodes").addEventListener("click", loadProxies);
document.querySelectorAll("button[data-period]").forEach(b => b.addEventListener("click", () => {
  curPeriod = b.dataset.period;
  document.querySelectorAll("button[data-period]").forEach(x => x.classList.toggle("primary", x.dataset.period === curPeriod));
  loadTraffic();
}));
document.getElementById("btnResetTraffic").addEventListener("click", async () => {
  await api("/api/traffic/reset", { method: "POST" });
  showToast("统计已清空");
  loadTraffic();
});
document.getElementById("btnOpenDir").addEventListener("click", async () => {
  try {
    const r = await api("/api/open-dir", { method: "POST" });
    if (!r || !r.ok) return showToast((r && r.error) || "打开配置目录失败", true);
    showToast("已打开配置目录：" + (r.path || ""));
  } catch (e) {
    showToast("打开配置目录失败：" + (e.message || e), true);
  }
});
document.getElementById("btnImportSub").addEventListener("click", importSub);
document.getElementById("btnRefreshSub").addEventListener("click", (e) => refreshSub("", e.currentTarget));
document.getElementById("btnDeleteSub").addEventListener("click", () => deleteSub(""));
document.getElementById("btnRefreshLogs").addEventListener("click", loadLogs);
document.getElementById("btnAddDirect").addEventListener("click", () => addCustomRule(document.getElementById("newRuleDomain").value, "DIRECT"));
document.getElementById("btnAddProxy").addEventListener("click", () => addCustomRule(document.getElementById("newRuleDomain").value, "PROXY"));
document.getElementById("btnAddReject").addEventListener("click", () => addCustomRule(document.getElementById("newRuleDomain").value, "REJECT"));
document.getElementById("newRuleDomain").addEventListener("keydown", (e) => {
  if (e.key === "Enter") addCustomRule(e.target.value, "PROXY");
});

async function runRuleTest() {
  const raw = (document.getElementById("testRuleInput").value || "").trim();
  const resBox = document.getElementById("ruleTestRes");
  if (!raw) return showToast("请输入要测试的网址或域名", true);
  const r = await api(`/api/rules/test?domain=${encodeURIComponent(raw)}`);
  if (!r || !r.ok) {
    resBox.classList.remove("show");
    return showToast((r && r.error) || "测试失败", true);
  }
  const cls = r.route_type === "直连" ? "direct" : (r.route_type === "拦截" ? "reject" : "proxy");
  resBox.innerHTML = `
    <div><strong>${esc(r.target)}</strong> <span class="muted">→ ${esc(r.source)}：</span><code>${esc(r.rule)}</code></div>
    <div class="chain"><span class="chip ${cls}">${esc(r.route_type)}</span><span>→</span><span class="chip ${cls}">${formatNodeHtml(r.resolved_node)}</span></div>`;
  resBox.classList.add("show");
}
document.getElementById("btnTestRule").addEventListener("click", runRuleTest);
document.getElementById("testRuleInput").addEventListener("keydown", (e) => {
  if (e.key === "Enter") runRuleTest();
});

let connsPaused = false;
let lastConnsList = [];
document.getElementById("connSearch").addEventListener("input", () => renderConnectionsTable(lastConnsList));
document.getElementById("btnPauseConns").addEventListener("click", () => {
  connsPaused = !connsPaused;
  const b = document.getElementById("btnPauseConns");
  b.textContent = connsPaused ? "▶ 恢复刷新" : "⏸ 暂停刷新";
  b.classList.toggle("primary", connsPaused);
  if (!connsPaused) loadConnections();
});
document.getElementById("btnCloseAllConns").addEventListener("click", async () => {
  const r = await api("/api/connections/close", { method: "POST", body: JSON.stringify({ all: true }) });
  if (!r || !r.ok) return showToast((r && r.error) || "断开失败", true);
  showToast("已断开当前全部活跃连接");
  connsPaused = false;
  const b = document.getElementById("btnPauseConns");
  b.textContent = "⏸ 暂停刷新";
  b.classList.remove("primary");
  loadConnections();
});

document.getElementById("selSubAutoRefresh").addEventListener("change", async (e) => {
  const hrs = Number(e.target.value || 0);
  const r = await api("/api/subscription/auto-refresh", { method: "POST", body: JSON.stringify({ hours: hrs }) });
  if (!r || !r.ok) return showToast("保存自动更新设置失败", true);
  showToast(hrs > 0 ? `已开启每 ${hrs} 小时后台自动更新订阅` : "已关闭订阅定时自动更新");
});

document.getElementById("btnToggleGitProxy").addEventListener("click", async () => {
  const next = !curSettings.git_proxy_enabled;
  const r = await api("/api/settings/git-proxy", { method: "POST", body: JSON.stringify({ enable: next }) });
  if (!r || !r.ok) return showToast((r && r.error) || "设置 Git 代理失败", true);
  showToast(r.git_proxy_enabled ? `已绑定 GitHub Git 代理（${r.git_proxy}），现在 git push 可直接走轻舟` : "已解除 Git 全局 GitHub 代理绑定");
  loadSettings();
});

document.addEventListener("keydown", (e) => {
  if (e.ctrlKey && !e.shiftKey && !e.altKey) {
    const pageMap = { "1": "home", "2": "nodes", "3": "context", "4": "profile", "5": "appearance" };
    if (pageMap[e.key]) {
      e.preventDefault();
      go(pageMap[e.key]);
      return;
    }
    if (e.key.toLowerCase() === "f") {
      e.preventDefault();
      if (curPage === "context") {
        document.getElementById("connSearch").focus();
      } else {
        if (curPage !== "nodes") go("nodes");
        setTimeout(() => document.getElementById("nodeSearch").focus(), 40);
      }
      return;
    }
    if (e.key.toLowerCase() === "d") {
      e.preventDefault();
      handleThemeToggle();
    }
  }
});

document.getElementById("btnToggleSysProxy").addEventListener("click", async () => {
  const btn = document.getElementById("btnToggleSysProxy");
  if (btn.disabled) return;
  btn.disabled = true;
  try {
    const next = !(state.sysproxy && state.sysproxy.enabled);
    if (next && state.config_exists === false) return guideToSubscription("请先导入订阅链接后再开启系统代理");
    const r = await api("/api/sysproxy", { method: "POST", body: JSON.stringify({ enable: next }) });
    if (!r.ok) return showToast(r.error || "切换失败", true);
    showToast(next ? "已开启系统代理" : "已关闭系统代理");
    await refreshStatus();
  } finally {
    btn.disabled = false;
  }
});
document.getElementById("btnToggleTun").addEventListener("click", async () => {
  const btn = document.getElementById("btnToggleTun");
  if (btn.disabled) return;
  btn.disabled = true;
  try {
    const next = !state.tun_enabled;
    if (next && state.config_exists === false) return guideToSubscription("请先导入订阅链接后再开启虚拟网卡");
    showToast(next ? "正在无缝开启虚拟网卡（首次可能需要授权）..." : "正在关闭虚拟网卡...");
    const r = await api("/api/tun", { method: "POST", body: JSON.stringify({ enable: next }) });
    if (!r.ok) {
      showToast(r.error || (next ? "开启虚拟网卡失败" : "关闭虚拟网卡失败"), !r.cancelled);
      await refreshStatus();
      return;
    }
    showToast(next ? "虚拟网卡 (TUN) 已无缝开启" : "虚拟网卡已关闭");
    await refreshStatus();
  } finally {
    btn.disabled = false;
  }
});

async function refreshStatus() {
  try { state = await api("/api/status"); } catch { return; }
  const pOn = !!(state.sysproxy && state.sysproxy.enabled);
  const tunOn = !!state.tun_enabled;
  const hasConfig = state.config_exists !== false;
  const connected = state.core_running && (pOn || tunOn);
  const heroCard = document.getElementById("heroCard");
  if (heroCard) heroCard.classList.toggle("is-connected", !!connected);
  document.getElementById("statePill").className = "state-pill" + (connected ? " on" : "");
  document.getElementById("stateText").textContent = !hasConfig ? "待导入订阅" : (connected ? "已连接" : (state.core_running ? "内核就绪" : "已断开"));
  document.getElementById("heroTitle").textContent = !hasConfig ? "欢迎使用轻舟" : (connected ? "轻舟已启航" : "准备就绪");
  if (!state.version) {
    document.getElementById("heroDesc").textContent = "检测到旧版后台仍在占用端口，请先点左下角「退出」，再重新启动轻舟。";
  } else if (!hasConfig) {
    document.getElementById("heroDesc").textContent = "尚未导入节点订阅，点击右侧「导入订阅」粘贴订阅链接即可一键启航。";
  } else {
    document.getElementById("heroDesc").textContent = connected ? (tunOn ? "虚拟网卡 (TUN) 与规则分流已就绪。" : "流量正按你的场景与规则平稳转发。") : "点击右侧连接，轻舟会自动启动内核并接管系统代理。";
  }
  const bSp = document.getElementById("btnToggleSysProxy");
  bSp.textContent = pOn ? "已开启" : "已关闭";
  bSp.className = "btn" + (pOn ? " primary" : "");
  const bTun = document.getElementById("btnToggleTun");
  bTun.textContent = tunOn ? "已开启" : "已关闭";
  bTun.className = "btn" + (tunOn ? " primary" : "");
  document.getElementById("tunDesc").textContent = "全局接管所有软件、游戏与命令行（内核独立提权，无需重启轻舟）";
  document.getElementById("heroMode").textContent = { rule: "规则", global: "全局", direct: "直连" }[state.mode] || state.mode;
  document.querySelectorAll("button[data-mode]").forEach(b => b.classList.toggle("primary", b.dataset.mode === state.mode));
  document.getElementById("heroUp").textContent = fmtUp(state.uptime_sec);
  if (!state.api_online) document.getElementById("heroNode").textContent = "-";
  const btn = document.getElementById("btnConnect");
  btn.className = "cta-connect" + ((connected || !hasConfig) ? " on" : "");
  btn.innerHTML = !hasConfig ? "<span>导入订阅</span>" : (connected ? "<span>断开连接</span>" : "<span>立即连接</span>");

  const sp = state.speed || {};
  document.getElementById("spdDown").textContent = fmtBytes(sp.down) + "/s";
  document.getElementById("spdUp").textContent = fmtBytes(sp.up) + "/s";
  document.getElementById("spdActive").textContent = sp.active || 0;
  updateSparkline(sp.down || 0, sp.up || 0, connected);
  document.getElementById("tileTotal").textContent = fmtBytes((state.total_up || 0) + (state.total_down || 0));
  document.getElementById("tileHosts").textContent = state.host_count || 0;
  const briefToday = document.getElementById("briefToday");
  const briefNote = document.getElementById("briefNote");
  if (briefToday) briefToday.textContent = fmtBytes(state.today_bytes || 0);
  if (briefNote) {
    const curNodeTxt = document.getElementById("heroNode")?.textContent || "-";
    const dMs = Number(state.node_delay || 0);
    if (!connected) {
      briefNote.textContent = "轻舟待命中，点击右侧一键启航";
    } else if (state.last_heal && (Date.now() / 1000 - state.last_heal.ts) < 300) {
      briefNote.textContent = `刚刚已自动自愈切至 ${state.last_heal.to}（${state.last_heal.delay} ms）`;
    } else {
      const dTxt = dMs > 0 ? `（${dMs} ms）` : (dMs < 0 ? "（波动检测中）" : "");
      briefNote.textContent = `当前航线：${curNodeTxt}${dTxt}`;
    }
  }
  const bHeal = document.getElementById("btnToggleAutoHeal");
  if (bHeal) {
    const on = state.auto_heal !== false;
    bHeal.textContent = on ? "🛡️ 自动自愈：开" : "🛡️ 自动自愈：关";
    bHeal.className = "btn xs" + (on ? " primary" : "");
  }
  document.getElementById("tileRules").textContent = `${state.rule_count_custom || 0} 条`;
  const tpEl = document.getElementById("termPortTxt");
  if (tpEl && state.proxy_port) tpEl.textContent = String(state.proxy_port);
  updateTopbarStatus();

  document.querySelectorAll(".scene-card[data-scene]").forEach(c => c.classList.toggle("active", c.dataset.scene === state.scene));
}

async function refreshMem() {
  try {
    const m = await api("/api/memory");
    document.getElementById("tileMem").textContent = `${m.total_mb || 0} MB`;
  } catch {}
}

async function toggleConnect() {
  if (state.config_exists === false) {
    return guideToSubscription("请先粘贴订阅链接，导入后即可一键连接");
  }
  triggerMascotPulse();
  const connected = state.core_running && ((state.sysproxy && state.sysproxy.enabled) || state.tun_enabled);
  if (connected) {
    await api("/api/disconnect", { method: "POST" });
    triggerMascotPulse("先休息一会儿~");
    showToast("已断开连接（系统代理与 TUN 已关闭）");
  } else {
    showToast("正在连接...");
    const r = await api("/api/connect", { method: "POST" });
    if (!r.ok) {
      if (r.need_subscription) return guideToSubscription("请先粘贴订阅链接，导入后即可一键连接");
      showToast(r.error || "连接失败", true);
    } else {
      triggerMascotPulse("启航成功，一路顺风~");
      showToast("连接成功");
    }
  }
  await refreshStatus();
  await loadProxies();
}

async function runDoctor() {
  const grid = document.getElementById("doctorGrid");
  const scoreEl = document.getElementById("docScore");
  grid.innerHTML = `<div class="doc-item"><div class="dn">正在体检与自愈...</div><div class="dd">正在并行检测内核、代理、GeoIP 与节点延迟（约 2~3 秒）。</div></div>`;
  let r;
  try {
    r = await api("/api/doctor", { method: "POST", body: JSON.stringify({ auto_fix: true }) });
  } catch (e) {
    grid.innerHTML = `<div class="doc-item"><div class="dn"><span>体检失败</span><span class="st-err">异常</span></div><div class="dd">无法连接本地后台服务，请双击 start.bat 重启轻舟。</div></div>`;
    return showToast("体检失败", true);
  }
  if (!r || !r.ok) {
    grid.innerHTML = `<div class="doc-item"><div class="dn"><span>体检接口未响应</span><span class="st-err">旧版后台</span></div><div class="dd">${esc((r && r.error) || "可能是旧版后台占用 8765 端口，请双击 start.bat 重启。")}</div></div>`;
    return showToast((r && r.error) || "体检失败，请重启", true);
  }
  scoreEl.textContent = `健康度 ${r.score} 分`;
  const mapLbl = { ok: ["正常", "st-ok"], fixed: ["已修复", "st-fixed"], warn: ["提示", "st-warn"], err: ["异常", "st-err"] };
  grid.innerHTML = (r.items || []).map(it => {
    const [t, c] = mapLbl[it.status] || ["正常", "st-ok"];
    return `<div class="doc-item"><div class="dn"><span>${esc(it.name)}</span><span class="${c}">${t}</span></div><div class="dd">${esc(it.detail)}</div></div>`;
  }).join("");
  showToast("体检完成");
  refreshStatus();
  loadProxies();
}

async function loadProxies() {
  const regBar = document.getElementById("regionFilterBar");
  if (state.config_exists === false) {
    document.getElementById("groupTabs").innerHTML = "";
    if (regBar) regBar.innerHTML = "";
    document.getElementById("nodesGrid").innerHTML = `<div class="card" style="grid-column:1/-1;display:flex;align-items:center;justify-content:space-between;gap:12px;"><div><div style="font-size:14.5px;font-weight:700;">尚未导入订阅</div><div class="sub" style="margin-top:4px;">导入 Clash / Mihomo 订阅链接后，即可在此查看和切换全部节点。</div></div><button class="btn primary" id="btnNodesGoSub">去导入订阅</button></div>`;
    document.getElementById("btnNodesGoSub").addEventListener("click", () => guideToSubscription());
    return;
  }
  if (!state.api_online) {
    document.getElementById("groupTabs").innerHTML = "";
    if (regBar) regBar.innerHTML = "";
    document.getElementById("nodesGrid").innerHTML = `<div class="card sub" style="grid-column:1/-1;">连接后这里会显示所有可用节点。</div>`;
    return;
  }
  const r = await api("/api/proxies");
  if (!r.ok) return;
  groups = r.groups || [];
  delays = r.delays || {};
  types = r.types || {};
  if (Array.isArray(r.fav_nodes) && r.fav_nodes.length && favNodes.size === 0) {
    r.fav_nodes.forEach(x => { if (x) favNodes.add(String(x)); });
    localStorage.setItem("qz_fav_nodes", JSON.stringify(Array.from(favNodes)));
  }
  if (r.node_sort && (r.node_sort === "delay" || r.node_sort === "default") && !localStorage.getItem("qz_node_sort")) {
    nodeSort = r.node_sort;
    updateSortBtnUI();
  }
  if (!groups.length) return;
  if (!activeGroup || !groups.some(g => g.name === activeGroup)) activeGroup = groups[0].name;
  document.getElementById("heroNode").innerHTML = groups[0].now ? formatNodeHtml(groups[0].now) : "-";
  renderProxies();
}

function renderProxies() {
  const tabs = document.getElementById("groupTabs");
  const regBar = document.getElementById("regionFilterBar");
  const grid = document.getElementById("nodesGrid");
  const kw = (document.getElementById("nodeSearch").value || "").trim().toLowerCase();
  tabs.innerHTML = "";
  groups.forEach(g => {
    const b = document.createElement("button");
    b.className = "tab-pill" + (g.name === activeGroup ? " active" : "");
    b.textContent = g.name;
    b.addEventListener("click", () => { activeGroup = g.name; renderProxies(); });
    tabs.appendChild(b);
  });
  const g = groups.find(x => x.name === activeGroup);
  grid.innerHTML = "";
  if (regBar) regBar.innerHTML = "";
  if (!g) return;

  const regCounts = {};
  let favInGroup = 0;
  g.all.forEach(n => {
    const code = getNodeRegionCode(n);
    regCounts[code] = (regCounts[code] || 0) + 1;
    if (favNodes.has(n)) favInGroup += 1;
  });
  if (activeRegion === "FAV" && favInGroup === 0) {
    activeRegion = "ALL";
  } else if (activeRegion !== "ALL" && activeRegion !== "FAV" && !regCounts[activeRegion]) {
    activeRegion = "ALL";
  }
  if (regBar && g.all.length > 0) {
    const pills = ["ALL"];
    if (favInGroup > 0) pills.push("FAV");
    REGION_ORDER.forEach(code => { if (regCounts[code] > 0) pills.push(code); });
    pills.forEach(code => {
      const cnt = code === "ALL" ? g.all.length : (code === "FAV" ? favInGroup : regCounts[code]);
      const lbl = code === "FAV" ? "★ 收藏" : (REGION_LABELS[code] || code);
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "reg-filter-pill" + (activeRegion === code ? " active" : "");
      btn.innerHTML = `<span>${esc(lbl)}</span><span class="reg-filter-cnt">${cnt}</span>`;
      btn.addEventListener("click", () => {
        activeRegion = code;
        renderProxies();
      });
      regBar.appendChild(btn);
    });
  }

  const idxMap = new Map();
  g.all.forEach((n, idx) => idxMap.set(n, idx));
  const filtered = g.all.filter(n => {
    if (activeRegion === "FAV" && !favNodes.has(n)) return false;
    if (activeRegion !== "ALL" && activeRegion !== "FAV" && getNodeRegionCode(n) !== activeRegion) return false;
    if (kw && !n.toLowerCase().includes(kw)) return false;
    return true;
  });
  filtered.sort((a, b) => {
    const fa = favNodes.has(a) ? 1 : 0;
    const fb = favNodes.has(b) ? 1 : 0;
    if (fa !== fb) return fb - fa;
    if (nodeSort === "delay") {
      const da = delays[a] || 0;
      const db = delays[b] || 0;
      const rank = (v) => (v > 0 ? v : (v === 0 ? 999998 : 999999));
      const ra = rank(da), rb = rank(db);
      if (ra !== rb) return ra - rb;
    }
    return (idxMap.get(a) || 0) - (idxMap.get(b) || 0);
  });

  if (!filtered.length) {
    grid.innerHTML = `<div class="card sub" style="grid-column:1/-1;text-align:center;padding:20px;">当前筛选条件下暂无匹配节点</div>`;
    return;
  }
  filtered.forEach(name => {
    const d = delays[name] || 0;
    const selected = name === g.now;
    const isFav = favNodes.has(name);
    const cls = !d ? "" : (d < 0 ? "ping-bad" : (d < 180 ? "ping-ok" : (d < 450 ? "ping-warn" : "ping-bad")));
    const card = document.createElement("div");
    card.className = "node" + (selected ? " selected" : "") + (isFav ? " is-fav" : "");
    card.innerHTML = `
      <div class="node-hd">
        <div class="node-name">${formatNodeHtml(name)}</div>
        <button type="button" class="node-star ${isFav ? "on" : ""}" title="${isFav ? "取消收藏置顶" : "收藏并置顶该节点"}">${isFav ? "★" : "☆"}</button>
      </div>
      <div class="node-bot">
        <span>${esc(types[name] || "Proxy")}${selected ? " · 使用中" : ""}</span>
        <span class="ping ${cls}">${renderSignalHtml(d)}</span>
      </div>`;
    card.addEventListener("click", async () => {
      const r = await api(`/api/proxies/${encodeURIComponent(g.name)}`, { method: "PUT", body: JSON.stringify({ name }) });
      if (r.ok) showToast(`已切换到：${name}`);
      loadProxies();
    });
    const starBtn = card.querySelector(".node-star");
    starBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      if (favNodes.has(name)) {
        favNodes.delete(name);
        showToast(`已取消收藏：${name}`);
      } else {
        favNodes.add(name);
        showToast(`已收藏并置顶：${name}`);
      }
      persistFavAndSort();
      renderProxies();
    });
    const pingEl = card.querySelector(".ping");
    pingEl.addEventListener("click", async (e) => {
      e.stopPropagation();
      pingEl.innerHTML = renderSignalHtml(0, "测速中");
      const r = await api(`/api/delay/${encodeURIComponent(name)}`);
      delays[name] = (r.ok && r.delay > 0) ? r.delay : -1;
      renderProxies();
    });
    grid.appendChild(card);
  });
}

let testingAll = false;
async function testAllNodes() {
  if (testingAll) return;
  const g = groups.find(x => x.name === activeGroup);
  if (!g || !g.all.length) return;
  const btn = document.getElementById("btnTestAll");
  testingAll = true;
  btn.disabled = true;
  btn.textContent = "测速中...";
  showToast(`正在测速「${g.name}」（共 ${g.all.length} 个节点）...`);
  try {
    const queue = [...g.all];
    const concurrency = Math.min(6, queue.length);
    let done = 0;
    const workers = Array.from({ length: concurrency }, async () => {
      while (queue.length) {
        const n = queue.shift();
        try {
          const r = await api(`/api/delay/${encodeURIComponent(n)}`);
          delays[n] = (r && r.ok && r.delay > 0) ? r.delay : -1;
        } catch {
          delays[n] = -1;
        }
        done += 1;
        if (done % 4 === 0 || done === g.all.length) renderProxies();
      }
    });
    await Promise.all(workers);
    showToast("测速完成");
  } finally {
    testingAll = false;
    btn.disabled = false;
    btn.textContent = "一键测速";
  }
}

const ACT_LABELS = { DIRECT: "直连", PROXY: "代理", REJECT: "拦截" };
async function addCustomRule(domain, action) {
  const raw = (domain || "").trim();
  if (!raw) return showToast("请输入域名或网址", true);
  const isBatch = /[\s,;，；]/.test(raw);
  const urlPath = isBatch ? "/api/rules/batch" : "/api/rules";
  const payload = isBatch ? { domains: raw, action } : { domain: raw, action };
  const r = await api(urlPath, { method: "POST", body: JSON.stringify(payload) });
  if (!r || !r.ok) return showToast((r && r.error) || "保存失败", true);
  const inp = document.getElementById("newRuleDomain");
  if (inp && inp.value.trim() === raw) inp.value = "";
  const actName = ACT_LABELS[action] || "代理";
  if (isBatch) {
    showToast(`已批量添加 ${r.added || 0} 条「${actName}」规则${r.reloaded ? "并热重载" : ""}`);
  } else {
    showToast(`已将 ${r.domain || raw} 设为${actName}${r.reloaded ? "并热重载" : ""}`);
  }
  loadRules();
  refreshStatus();
}

async function loadRules() {
  const r = await api("/api/rules");
  const list = r.rules || [];
  const box = document.getElementById("rulesList");
  if (!list.length) {
    box.innerHTML = `<span class="muted">暂无自定义规则。可在「流量上下文」实时连接或排行旁一键设为“直连 / 代理 / 拦截”。</span>`;
    return;
  }
  box.innerHTML = "";
  list.forEach(item => {
    const row = document.createElement("div");
    row.className = "row";
    row.style.justifyContent = "space-between";
    row.style.padding = "8px 0";
    row.style.borderBottom = "1px solid var(--border)";
    const act = (item.action || "PROXY").toUpperCase();
    const cls = act === "DIRECT" ? "direct" : (act === "REJECT" ? "reject" : "proxy");
    const lbl = ACT_LABELS[act] || "代理";
    row.innerHTML = `<span><strong>${esc(item.domain)}</strong> <span class="chip ${cls}">${lbl}</span></span>
      <button class="btn xs danger">删除</button>`;
    row.querySelector("button").addEventListener("click", async () => {
      await api("/api/rules/delete", { method: "POST", body: JSON.stringify({ domain: item.domain }) });
      showToast(`已移除 ${item.domain}`);
      loadRules();
      refreshStatus();
    });
    box.appendChild(row);
  });
}

function renderConnectionsTable(list) {
  const tbody = document.getElementById("connsBody");
  if (!tbody) return;
  const kw = (document.getElementById("connSearch").value || "").trim().toLowerCase();
  const filtered = (list || []).filter(c => {
    if (!kw) return true;
    return (c.host || "").toLowerCase().includes(kw)
      || (c.app || "").toLowerCase().includes(kw)
      || (c.node || "").toLowerCase().includes(kw);
  });
  if (!filtered.length) {
    tbody.innerHTML = `<tr><td colspan="5" class="muted" style="text-align:center;padding:16px;">${kw ? "无匹配的活跃连接" : "当前暂无活跃连接"}</td></tr>`;
    return;
  }
  tbody.innerHTML = "";
  filtered.slice(0, 60).forEach(c => {
    const cls = c.node === "DIRECT" ? "direct" : (c.node === "REJECT" ? "reject" : "proxy");
    const spd = (c.spd_down || 0) + (c.spd_up || 0);
    const spdTxt = spd > 0 ? `<span style="color:var(--accent);font-weight:700;">↓${fmtBytes(c.spd_down || 0)}/s</span> · ` : "";
    const portPart = c.dst_port ? `:${esc(c.dst_port)}` : "";
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td><span class="chip">${esc(c.app || "系统")}</span> <span class="muted" style="font-size:10.5px;">${esc(c.net || "TCP")}</span></td>
      <td style="max-width:210px;word-break:break-all;"><strong>${esc(c.host)}</strong><span class="muted">${portPart}</span></td>
      <td><span class="chip ${cls}">${formatNodeHtml(c.node)}</span></td>
      <td style="white-space:nowrap;">${spdTxt}<span class="muted">${fmtBytes(c.total || 0)}</span></td>
      <td><div class="row" style="gap:4px;flex-wrap:nowrap;">
        <button class="btn xs danger btn-kill" title="立即断开该连接">掐断</button>
        <button class="btn xs btn-d" title="将该域名永久设为直连">直连</button>
        <button class="btn xs btn-p" title="将该域名永久设为代理">代理</button>
        <button class="btn xs btn-r" title="拦截该域名请求">拦截</button>
      </div></td>`;
    tr.querySelector(".btn-kill").addEventListener("click", async () => {
      const res = await api("/api/connections/close", { method: "POST", body: JSON.stringify({ id: c.id }) });
      if (res && res.ok) {
        showToast(`已掐断连接：${c.host}`);
        lastConnsList = lastConnsList.filter(x => x.id !== c.id);
        renderConnectionsTable(lastConnsList);
      }
    });
    tr.querySelector(".btn-d").addEventListener("click", () => addCustomRule(c.host, "DIRECT"));
    tr.querySelector(".btn-p").addEventListener("click", () => addCustomRule(c.host, "PROXY"));
    tr.querySelector(".btn-r").addEventListener("click", () => addCustomRule(c.host, "REJECT"));
    tbody.appendChild(tr);
  });
}

async function loadConnections() {
  if (connsPaused) return;
  try {
    const r = await api("/api/connections");
    if (!r || !r.ok) return;
    const badge = document.getElementById("liveConnBadge");
    if (badge) badge.textContent = `${r.active || 0} 条活跃`;
    lastConnsList = r.conns || [];
    renderConnectionsTable(lastConnsList);
  } catch {}
}

async function loadTraffic() {
  document.querySelectorAll("button[data-period]").forEach(x => x.classList.toggle("primary", x.dataset.period === curPeriod));
  let t;
  try { t = await api(`/api/traffic?period=${curPeriod}`); } catch { return; }
  const total = (t.total_up || 0) + (t.total_down || 0);
  document.getElementById("ctxTotalTxt").textContent = `累计 ${fmtBytes(total)}（↓ ${fmtBytes(t.total_down)} / ↑ ${fmtBytes(t.total_up)}）`;

  const rt = { "代理": 0, "直连": 0, "拦截": 0 };
  (t.routes || []).forEach(x => { if (x.route in rt) rt[x.route] += (x.total || 0); });
  const rSum = rt["代理"] + rt["直连"];
  const rAll = rSum + rt["拦截"];
  document.getElementById("ctxRouteTxt").textContent = rSum > 0 ? `代理 ${Math.round((rt["代理"] / rSum) * 100)}% · 直连 ${Math.round((rt["直连"] / rSum) * 100)}%` : "暂无流量";

  const C = 2 * Math.PI * 33;
  const proxyArc = document.getElementById("donutProxyArc");
  const directArc = document.getElementById("donutDirectArc");
  const mainPctEl = document.getElementById("donutMainPct");
  const mainLblEl = document.getElementById("donutMainLbl");
  const legProxyEl = document.getElementById("legProxyVal");
  const legDirectEl = document.getElementById("legDirectVal");
  const legRejectRow = document.getElementById("legRejectRow");
  const legRejectVal = document.getElementById("legRejectVal");
  if (proxyArc && directArc) {
    if (rAll > 0) {
      const pPct = Math.round((rt["代理"] / rAll) * 100);
      const dPct = Math.round((rt["直连"] / rAll) * 100);
      const pLen = (rt["代理"] / rAll) * C;
      const dLen = (rt["直连"] / rAll) * C;
      proxyArc.setAttribute("stroke-dasharray", `${pLen.toFixed(2)} ${(C + 4).toFixed(2)}`);
      proxyArc.setAttribute("stroke-dashoffset", "0");
      directArc.setAttribute("stroke-dasharray", `${dLen.toFixed(2)} ${(C + 4).toFixed(2)}`);
      directArc.setAttribute("stroke-dashoffset", `${(-pLen).toFixed(2)}`);
      if (mainPctEl) mainPctEl.textContent = `${pPct}%`;
      if (mainLblEl) mainLblEl.textContent = "代理占比";
      if (legProxyEl) legProxyEl.textContent = `${fmtBytes(rt["代理"])} (${pPct}%)`;
      if (legDirectEl) legDirectEl.textContent = `${fmtBytes(rt["直连"])} (${dPct}%)`;
    } else {
      proxyArc.setAttribute("stroke-dasharray", "0 212");
      directArc.setAttribute("stroke-dasharray", "0 212");
      if (mainPctEl) mainPctEl.textContent = "0%";
      if (mainLblEl) mainLblEl.textContent = "暂无流量";
      if (legProxyEl) legProxyEl.textContent = "0 B";
      if (legDirectEl) legDirectEl.textContent = "0 B";
    }
    if (legRejectRow && legRejectVal) {
      legRejectRow.style.display = rt["拦截"] > 0 ? "flex" : "none";
      legRejectVal.textContent = fmtBytes(rt["拦截"]);
    }
  }

  const bars = t.bars || [];
  const svg = document.getElementById("barChart");
  const chartBox = document.getElementById("barChartBox");
  const tooltip = document.getElementById("chartTooltip");
  const W = 500, H = 178, pT = 20, pB = 24, plotH = H - pT - pB;
  const rawMax = Math.max(...bars.map(b => (b.up || 0) + (b.down || 0)), 0);
  const maxV = Math.max(rawMax, 1024);
  const step = W / Math.max(bars.length, 1);
  const bw = Math.max(4.5, Math.min(20, step * 0.62));
  let out = `<defs><linearGradient id="qzBarGrad" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="var(--accent)" stop-opacity="0.96"/><stop offset="100%" stop-color="var(--accent)" stop-opacity="0.34"/></linearGradient></defs>`;
  out += `<line x1="0" y1="${pT}" x2="${W}" y2="${pT}" stroke="var(--border)" stroke-dasharray="3 3" opacity="0.6"/>`;
  out += `<line x1="0" y1="${(pT + plotH / 2).toFixed(1)}" x2="${W}" y2="${(pT + plotH / 2).toFixed(1)}" stroke="var(--border)" stroke-dasharray="3 3" opacity="0.6"/>`;
  out += `<line x1="0" y1="${pT + plotH}" x2="${W}" y2="${pT + plotH}" stroke="var(--border)"/>`;
  if (rawMax > 0) {
    out += `<text x="${W - 4}" y="${pT - 5}" text-anchor="end" fill="var(--muted)" font-size="10">峰值 ${fmtBytes(rawMax)}</text>`;
  }
  bars.forEach((b, i) => {
    const v = (b.up || 0) + (b.down || 0);
    const h = v > 0 ? Math.max(5, (v / maxV) * plotH) : 2.5;
    const x = i * step + (step - bw) / 2;
    const y = pT + plotH - h;
    out += `<rect class="bar-col" data-idx="${i}" x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${bw.toFixed(1)}" height="${h.toFixed(1)}" rx="3.5" fill="${v > 0 ? "url(#qzBarGrad)" : "var(--surface)"}" style="transition:opacity .12s;"/>`;
    out += `<rect class="bar-hit" data-idx="${i}" x="${(i * step).toFixed(1)}" y="${pT - 4}" width="${step.toFixed(1)}" height="${plotH + 8}" fill="transparent" style="cursor:pointer;"/>`;
    if (bars.length <= 10 || i % Math.ceil(bars.length / 8) === 0) {
      out += `<text x="${(x + bw / 2).toFixed(1)}" y="${H - 6}" text-anchor="middle" fill="var(--muted)" font-size="10">${esc(b.label)}</text>`;
    }
  });
  svg.innerHTML = out;
  if (tooltip && chartBox) {
    svg.querySelectorAll(".bar-hit").forEach(hit => {
      hit.addEventListener("mouseenter", () => {
        const idx = Number(hit.dataset.idx || 0);
        const b = bars[idx];
        if (!b) return;
        const v = (b.up || 0) + (b.down || 0);
        tooltip.innerHTML = `<div style="font-weight:700;margin-bottom:2px;">${esc(b.label)} · 共 ${fmtBytes(v)}</div><div><span style="color:var(--accent);font-weight:700;">↓ ${fmtBytes(b.down || 0)}</span> &nbsp; <span style="color:var(--ok);font-weight:700;">↑ ${fmtBytes(b.up || 0)}</span></div>`;
        const boxW = chartBox.clientWidth || 360;
        const pctX = ((idx + 0.5) / Math.max(bars.length, 1)) * boxW;
        const clampedX = Math.min(Math.max(82, pctX), Math.max(82, boxW - 82));
        tooltip.style.left = `${clampedX}px`;
        tooltip.classList.add("show");
        svg.querySelectorAll(".bar-col").forEach(col => {
          col.style.opacity = Number(col.dataset.idx) === idx ? "1" : "0.52";
        });
      });
    });
    svg.onmouseleave = () => {
      tooltip.classList.remove("show");
      svg.querySelectorAll(".bar-col").forEach(col => { col.style.opacity = "1"; });
    };
  }

  const nodes = t.nodes || [];
  const maxN = Math.max(...nodes.map(x => x.total), 1);
  document.getElementById("rankNodes").innerHTML = nodes.length ? nodes.slice(0, 5).map(n => `
    <div class="rank-item">
      <div class="row" style="justify-content:space-between;font-size:12.5px;"><strong style="display:inline-flex;align-items:center;">${formatNodeHtml(n.node)}</strong><span class="muted">${fmtBytes(n.total)}</span></div>
      <div class="rank-bar"><div style="width:${(n.total / maxN) * 100}%"></div></div>
    </div>`).join("") : `<div class="sub">产生流量后自动显示节点占用</div>`;

  const tbody = document.getElementById("hostsBody");
  tbody.innerHTML = "";
  const hosts = t.hosts || [];
  if (!hosts.length) {
    tbody.innerHTML = `<tr><td colspan="4" class="muted" style="text-align:center;padding:18px;">暂无网站流量记录</td></tr>`;
    return;
  }
  loadConnections();
  hosts.forEach(h => {
    const cls = h.last_node === "DIRECT" ? "direct" : (h.last_node === "REJECT" ? "reject" : "proxy");
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td><strong>${esc(h.host)}</strong></td>
      <td><div class="chain"><span class="chip">${esc(h.last_app || "浏览器")}</span><span>→</span><span class="chip">${esc(h.last_rule)}</span><span>→</span><span class="chip ${cls}">${formatNodeHtml(h.last_node)}</span></div></td>
      <td><strong>${fmtBytes(h.total)}</strong></td>
      <td><div class="row" style="gap:5px;"><button class="btn xs btn-d">直连</button><button class="btn xs btn-p">代理</button><button class="btn xs danger btn-r">拦截</button></div></td>`;
    tr.querySelector(".btn-d").addEventListener("click", () => addCustomRule(h.host, "DIRECT"));
    tr.querySelector(".btn-p").addEventListener("click", () => addCustomRule(h.host, "PROXY"));
    tr.querySelector(".btn-r").addEventListener("click", () => addCustomRule(h.host, "REJECT"));
    tbody.appendChild(tr);
  });
}

async function loadProfile() {
  const p = await api("/api/profile");
  const hintEl = document.getElementById("pfHint");
  const slotsBox = document.getElementById("subSlotsBox");
  const autoSel = document.getElementById("selSubAutoRefresh");
  if (autoSel && p.auto_refresh_hours !== undefined) {
    autoSel.value = String(p.auto_refresh_hours || 0);
  }
  const subs = Array.isArray(p.subscriptions) ? p.subscriptions : [];
  if (slotsBox) {
    if (subs.length > 0) {
      slotsBox.style.display = "grid";
      slotsBox.innerHTML = "";
      subs.forEach(sl => {
        const u = sl.userinfo || {};
        let quotaLine = "";
        if (u.total && u.total > 0) {
          const used = (u.upload || 0) + (u.download || 0);
          const pct = Math.min(100, (used / u.total) * 100).toFixed(0);
          const expPart = u.expire ? ` · 到期 ${new Date(u.expire * 1000).toISOString().slice(0, 10)}` : "";
          quotaLine = `<div class="sub-slot-meta"><span>已用 ${fmtBytes(used)} / ${fmtBytes(u.total)} (${pct}%)</span><span>${expPart}</span></div>`;
        }
        const card = document.createElement("div");
        card.className = "sub-slot" + (sl.active ? " active" : "");
        card.innerHTML = `
          <div class="sub-slot-hd">
            <div class="sub-slot-title"><span>${esc(sl.name)}</span>${sl.active ? '<span class="chip proxy">使用中</span>' : ''}</div>
            <div class="row" style="gap:5px;">
              ${sl.active ? '' : '<button class="btn xs primary btn-sw" type="button">启用</button>'}
              ${sl.has_source_url ? '<button class="btn xs btn-rf" type="button">刷新</button>' : ''}
              <button class="btn xs danger btn-del" type="button">删除</button>
            </div>
          </div>
          <div class="sub-slot-meta"><span>${sl.proxy_count || 0} 节点 · ${sl.rule_count || 0} 规则</span><span>${esc(sl.updated_at || "-")}</span></div>
          ${quotaLine}`;
        const swBtn = card.querySelector(".btn-sw");
        if (swBtn) swBtn.addEventListener("click", async () => {
          showToast(`正在切换至「${sl.name}」...`);
          const r = await api("/api/subscription/switch", { method: "POST", body: JSON.stringify({ slot_id: sl.id }) });
          if (!r || !r.ok) return showToast((r && r.error) || "切换失败", true);
          showToast(`已切换订阅：${sl.name}`);
          await refreshStatus();
          await loadProfile();
          await loadProxies();
        });
        const rfBtn = card.querySelector(".btn-rf");
        if (rfBtn) rfBtn.addEventListener("click", (e) => refreshSub(sl.id, e.currentTarget));
        card.querySelector(".btn-del").addEventListener("click", () => deleteSub(sl.id, sl.name));
        slotsBox.appendChild(card);
      });
    } else {
      slotsBox.style.display = "none";
      slotsBox.innerHTML = "";
    }
  }

  if (!p.exists) {
    document.getElementById("pfName").textContent = "尚未导入订阅";
    document.getElementById("pfMeta").textContent = "首次使用请在下方粘贴 Clash / Mihomo 订阅链接并点击「导入 / 新增卡槽」";
    document.getElementById("pfSource").textContent = "";
    document.getElementById("btnRefreshSub").style.display = "none";
    document.getElementById("btnDeleteSub").style.display = "none";
    document.getElementById("pfQuotaWrap").style.display = "none";
    hintEl.style.display = "block";
    hintEl.textContent = "支持保存多组机场订阅随时热切换，所有自定义分流规则在切换订阅时都会自动保留。";
    return;
  }
  hintEl.innerHTML = '当前配置直接读自本地 <code>config.yaml</code>，尚未记录订阅链接与套餐信息。在下方粘贴一次订阅链接并导入，即可激活自动流量统计、定时刷新与多卡槽切换。';
  document.getElementById("pfName").textContent = `当前启用：${p.name || "config.yaml"}（共 ${Math.max(1, subs.length)} 个卡槽）`;
  document.getElementById("pfMeta").textContent = `${p.proxy_count ?? 0} 节点 · ${p.group_count ?? 0} 策略组 · ${p.rule_count ?? 0} 规则 · 更新于 ${p.updated_at || "-"}`;
  const srcEl = document.getElementById("pfSource");
  srcEl.textContent = p.source_url_masked ? `订阅来源：${p.source_url_masked}` : "";
  document.getElementById("btnRefreshSub").style.display = p.has_source_url ? "inline-block" : "none";
  document.getElementById("btnDeleteSub").style.display = "inline-block";
  document.getElementById("pfHint").style.display = p.has_source_url ? "none" : "block";
  const u = p.userinfo || {};
  const wrap = document.getElementById("pfQuotaWrap");
  if (u.total && u.total > 0) {
    const used = (u.upload || 0) + (u.download || 0);
    const pct = Math.min(100, (used / u.total) * 100);
    wrap.style.display = "block";
    document.getElementById("pfQuotaText").textContent = `已用 ${fmtBytes(used)} / ${fmtBytes(u.total)} (${pct.toFixed(1)}%)`;
    document.getElementById("pfQuotaBar").style.width = `${pct}%`;
    document.getElementById("pfExpireText").textContent = u.expire ? `到期：${new Date(u.expire * 1000).toISOString().slice(0, 10)}` : "";
  } else {
    wrap.style.display = "none";
  }
}

async function importSub() {
  const url = document.getElementById("subUrl").value.trim();
  const name = (document.getElementById("subName").value || "").trim();
  if (!url) return showToast("请输入订阅链接", true);
  const wasFirstSub = state.config_exists === false;
  showToast("正在拉取并校验订阅...");
  const r = await api("/api/subscription", { method: "POST", body: JSON.stringify({ url, name }) });
  if (!r.ok) return showToast(r.error || "更新失败", true);
  document.getElementById("subUrl").value = "";
  document.getElementById("subName").value = "";
  const via = r.via_proxy ? "（通过本地代理拉取）" : "";
  await refreshStatus();
  await loadProfile();
  await loadProxies();
  if (wasFirstSub) {
    go("home");
    showToast("订阅导入成功！点击「立即连接」即可启航" + via);
  } else {
    showToast((r.reloaded ? "订阅卡槽已导入并热重载" : "订阅卡槽已保存") + via);
  }
}

let _pfRefreshStatusTimer = null;
function setPfRefreshStatus(text, kind = "info", autoHideMs = 0) {
  const el = document.getElementById("pfRefreshStatus");
  if (!el) return;
  if (_pfRefreshStatusTimer) {
    clearTimeout(_pfRefreshStatusTimer);
    _pfRefreshStatusTimer = null;
  }
  if (!text) {
    el.style.display = "none";
    el.textContent = "";
    return;
  }
  el.style.display = "block";
  el.textContent = text;
  if (kind === "ok") {
    el.style.color = "var(--ok)";
    el.style.borderColor = "rgba(16,185,129,.35)";
    el.style.background = "rgba(16,185,129,.08)";
  } else if (kind === "err") {
    el.style.color = "var(--bad)";
    el.style.borderColor = "rgba(239,68,68,.38)";
    el.style.background = "rgba(239,68,68,.08)";
  } else {
    el.style.color = "var(--text)";
    el.style.borderColor = "var(--border)";
    el.style.background = "var(--surface)";
  }
  if (autoHideMs > 0) {
    _pfRefreshStatusTimer = setTimeout(() => {
      el.style.display = "none";
    }, autoHideMs);
  }
}

async function refreshSub(slotId = "", btnEl = null) {
  const topBtn = document.getElementById("btnRefreshSub");
  const targetBtn = btnEl || topBtn;
  if (targetBtn && targetBtn.disabled) return;
  const origText = targetBtn ? targetBtn.textContent : "";
  if (targetBtn) {
    targetBtn.disabled = true;
    targetBtn.textContent = "↻ 刷新中...";
  }
  setPfRefreshStatus("↻ 正在拉取最新订阅配置与节点，请稍候...", "info");
  showToast("正在刷新订阅...");
  try {
    const r = await api("/api/subscription/refresh", { method: "POST", body: JSON.stringify({ slot_id: slotId || "" }) });
    if (!r || !r.ok) {
      const errMsg = (r && r.error) || "刷新失败，请检查网络或订阅链接";
      setPfRefreshStatus(`✕ 刷新失败：${errMsg}`, "err");
      showToast(errMsg, true);
      if (targetBtn && document.body.contains(targetBtn)) {
        targetBtn.textContent = "✕ 失败";
        targetBtn.classList.add("danger");
        setTimeout(() => {
          if (document.body.contains(targetBtn)) {
            targetBtn.textContent = origText;
            targetBtn.classList.remove("danger");
            targetBtn.disabled = false;
          }
        }, 2200);
      }
      return;
    }
    const via = r.via_proxy ? " · 通过本地代理" : "";
    const cntPart = typeof r.proxy_count === "number" ? ` · ${r.proxy_count} 节点` : "";
    const nowStr = new Date().toTimeString().slice(0, 8);
    const okMsg = `${r.reloaded ? "订阅已刷新并热重载" : "订阅已刷新"}${cntPart}${via}`;
    setPfRefreshStatus(`✓ ${okMsg}（${nowStr}）`, "ok", 9000);
    showToast("✓ " + okMsg);
    await loadProfile();
    loadProxies();
    const feedbackBtn = (targetBtn && document.body.contains(targetBtn)) ? targetBtn : topBtn;
    if (feedbackBtn && document.body.contains(feedbackBtn)) {
      const restoreTxt = feedbackBtn === topBtn ? "一键刷新" : (origText || "刷新");
      feedbackBtn.disabled = true;
      feedbackBtn.textContent = "✓ 已刷新";
      feedbackBtn.classList.add("primary");
      setTimeout(() => {
        if (document.body.contains(feedbackBtn)) {
          feedbackBtn.textContent = restoreTxt;
          feedbackBtn.classList.remove("primary");
          feedbackBtn.disabled = false;
        }
      }, 2000);
    }
  } catch (e) {
    const errMsg = (e && e.message) ? e.message : "网络或接口异常";
    setPfRefreshStatus(`✕ 刷新失败：${errMsg}`, "err");
    showToast(`刷新失败：${errMsg}`, true);
    if (targetBtn && document.body.contains(targetBtn)) {
      targetBtn.textContent = "✕ 失败";
      targetBtn.classList.add("danger");
      setTimeout(() => {
        if (document.body.contains(targetBtn)) {
          targetBtn.textContent = origText;
          targetBtn.classList.remove("danger");
          targetBtn.disabled = false;
        }
      }, 2200);
    }
  }
}

async function deleteSub(slotId = "", slotName = "") {
  const targetLbl = slotName ? `订阅卡槽「${slotName}」` : "当前订阅配置";
  const ok = confirm(`确定删除${targetLbl}吗？\n\n若仍有其他订阅卡槽会自动平滑切换；若全部清空则会自动断开代理（自定义分流规则始终保留）。`);
  if (!ok) return;
  showToast("正在删除订阅...");
  const r = await api("/api/subscription/delete", { method: "POST", body: JSON.stringify({ slot_id: slotId || "" }) });
  if (!r || !r.ok) return showToast((r && r.error) || "删除订阅失败", true);
  showToast(r.switched_to ? `已删除并自动切换至「${r.switched_to}」` : "订阅已删除");
  await refreshStatus();
  await loadProfile();
  await loadProxies();
}

let curSettings = { autostart: false, auto_connect: false, allow_lan: false, pet_enabled: true };
async function loadSettings() {
  let s;
  try { s = await api("/api/settings"); } catch { return; }
  if (!s || !s.ok) return;
  curSettings = s;
  const setBtn = (id, on) => {
    const b = document.getElementById(id);
    if (!b) return;
    b.textContent = on ? "已开启" : "已关闭";
    b.className = "btn xs" + (on ? " primary" : "");
  };
  setBtn("btnToggleAutoStart", !!s.autostart);
  setBtn("btnToggleAutoConnect", !!s.auto_connect);
  setBtn("btnToggleLan", !!s.allow_lan);
  setBtn("btnTogglePet", s.pet_enabled !== false);
  const lockOn = s.lock_ip !== false;
  const prefRegion = s.preferred_region || "香港";
  setBtn("btnToggleLockIp", lockOn);
  const selReg = document.getElementById("selPrefRegion");
  if (selReg) {
    selReg.value = Array.from(selReg.options).some(o => o.value === prefRegion) ? prefRegion : "香港";
    selReg.disabled = !lockOn;
    selReg.style.opacity = lockOn ? "1" : "0.5";
  }
  const psz = Math.min(280, Math.max(100, Number(s.pet_size) || 184));
  const rngP = document.getElementById("rngPetSize");
  const valP = document.getElementById("petSizeVal");
  if (rngP) rngP.value = String(psz);
  if (valP) valP.textContent = `${psz}px`;
  if (s.ui_theme && (s.ui_theme === "dark" || s.ui_theme === "light") && s.ui_theme !== curTheme) {
    applyThemeUI(s.ui_theme, false);
  }
  if (s.ui_style && STYLE_LABELS[s.ui_style] && s.ui_style !== curStyle) {
    applyStyleUI(s.ui_style);
  }
  const pPort = s.proxy_port || 7890;
  const gitOn = !!s.git_proxy_enabled;
  const gitBtn = document.getElementById("btnToggleGitProxy");
  const gitDesc = document.getElementById("gitProxyDescTxt");
  if (gitBtn) {
    gitBtn.textContent = gitOn ? "已绑定" : "一键绑定";
    gitBtn.className = "btn xs" + (gitOn ? " primary" : "");
  }
  if (gitDesc) {
    gitDesc.textContent = gitOn ? `GitHub 已走 ${s.git_proxy}` : `解决终端 git push 连接超时 (:${pPort})`;
  }
  document.getElementById("lanAddrTxt").textContent = s.allow_lan ? `局域网地址：${s.lan_ip}:${pPort}` : `允许手机/平板连入 ${pPort}`;
  document.getElementById("shortcutTxt").textContent = s.shortcut_exists ? "桌面图标已就绪（可重新覆盖）" : "生成专属青玉波纹快捷方式";
  document.getElementById("setPinTxt").textContent = lockOn
    ? (s.pinned_node ? `已锁定：${s.pinned_node}（默认${prefRegion}）` : `节点锁定：优先${prefRegion}`)
    : "已关闭节点锁定";
  const upBox = document.getElementById("updateResultBox");
  if (state.version && upBox && upBox.style.display === "none") {
    document.getElementById("updateStatusTxt").textContent = `当前版本 v${state.version} · 点击右侧检查是否有新版本`;
  }
}
document.getElementById("btnToggleAutoStart").addEventListener("click", async () => {
  const r = await api("/api/settings/autostart", { method: "POST", body: JSON.stringify({ enable: !curSettings.autostart }) });
  if (!r.ok) return showToast(r.error || "设置失败", true);
  showToast(r.autostart ? "已开启开机自启" : "已关闭开机自启");
  loadSettings();
});
document.getElementById("btnToggleAutoConnect").addEventListener("click", async () => {
  const r = await api("/api/settings/autoconnect", { method: "POST", body: JSON.stringify({ enable: !curSettings.auto_connect }) });
  if (!r.ok) return showToast(r.error || "设置失败", true);
  showToast(r.auto_connect ? "已开启启动自动连接" : "已关闭启动自动连接");
  loadSettings();
});
document.getElementById("btnToggleLan").addEventListener("click", async () => {
  const r = await api("/api/allow-lan", { method: "POST", body: JSON.stringify({ enable: !curSettings.allow_lan }) });
  if (!r.ok) return showToast(r.error || "需先连接内核", true);
  showToast(r.allow_lan ? "已开启局域网共享" : "已关闭局域网共享");
  loadSettings();
});
document.getElementById("btnTogglePet").addEventListener("click", async () => {
  const next = !(curSettings.pet_enabled !== false);
  const r = await api("/api/pet", { method: "POST", body: JSON.stringify({ enable: next }) });
  if (!r || !r.ok) return showToast((r && r.error) || "切换失败", true);
  showToast(r.pet_enabled ? "已召唤桌面看板娘~" : "已隐藏桌面看板娘");
  loadSettings();
});
let petSizeTimer = null;
function updatePetSizeUI(sz, immediate = false) {
  const n = Math.min(280, Math.max(100, Number(sz) || 184));
  const rngP = document.getElementById("rngPetSize");
  const valP = document.getElementById("petSizeVal");
  if (rngP) rngP.value = String(n);
  if (valP) valP.textContent = `${n}px`;
  clearTimeout(petSizeTimer);
  const send = () => api("/api/pet/size", { method: "POST", body: JSON.stringify({ size: n }) });
  if (immediate) send();
  else petSizeTimer = setTimeout(send, 120);
}
const rngPetEl = document.getElementById("rngPetSize");
if (rngPetEl) rngPetEl.addEventListener("input", (e) => updatePetSizeUI(e.target.value, false));
document.querySelectorAll("button[data-pet-size]").forEach(b => b.addEventListener("click", () => {
  updatePetSizeUI(b.dataset.petSize, true);
  showToast(`桌宠大小已设为 ${b.dataset.petSize}px`);
}));
document.getElementById("btnToggleLockIp").addEventListener("click", async () => {
  const next = !(curSettings.lock_ip !== false);
  const r = await api("/api/settings/lock-node", { method: "POST", body: JSON.stringify({ lock_ip: next }) });
  if (!r || !r.ok) return showToast((r && r.error) || "设置失败", true);
  showToast(r.lock_ip ? `已开启节点锁定（优先${r.preferred_region || "香港"}）` : "已关闭固定节点锁定，可自由切换节点");
  loadSettings();
});
document.getElementById("selPrefRegion").addEventListener("change", async (e) => {
  const region = e.target.value || "香港";
  const r = await api("/api/settings/lock-node", {
    method: "POST",
    body: JSON.stringify({ lock_ip: true, preferred_region: region, reset_pinned: true }),
  });
  if (!r || !r.ok) return showToast((r && r.error) || "保存失败", true);
  const nodeTxt = r.pinned_node ? `，已切换至 ${r.pinned_node}` : "";
  showToast(`默认锁定地区已设为「${region}」${nodeTxt}`);
  loadSettings();
  if (curPage === "nodes") loadProxies();
});
document.getElementById("btnInstallShortcuts").addEventListener("click", async () => {
  const r = await api("/api/settings/install-shortcuts", { method: "POST" });
  if (!r.ok) return showToast(r.error || "创建失败", true);
  showToast("已创建桌面与开始菜单图标！");
  loadSettings();
});

let lastUpdateManifest = null;
let updatePollTimer = null;
let autoInstallAfterDl = false;

function stopUpdatePolling() {
  if (updatePollTimer) {
    clearInterval(updatePollTimer);
    updatePollTimer = null;
  }
}

async function openExternalSafe(href) {
  if (!href || !/^https?:\/\//i.test(String(href).trim())) return;
  const safeHref = String(href).trim();
  try {
    const res = await api("/api/open-url", { method: "POST", body: JSON.stringify({ url: safeHref }) });
    if (res && res.ok) return;
  } catch {}
  window.open(safeHref, "_blank", "noopener,noreferrer");
}

let _updateInstalling = false;

async function triggerInstallUpdate(silent = true) {
  if (_updateInstalling) return;
  _updateInstalling = true;
  showToast("请在弹出的系统窗口点击「是」授权安装升级...");
  try {
    const r = await api("/api/update/install", { method: "POST", body: JSON.stringify({ silent }) });
    if (!r || !r.ok) {
      _updateInstalling = false;
      showToast((r && r.error) || "启动安装器失败", !r || !r.cancelled_uac);
      return;
    }
    showToast("安装程序已启动，轻舟即将自动重启完成升级...");
    const progTitle = document.getElementById("updateProgTitle");
    if (progTitle) progTitle.textContent = "🚀 安装程序已拉起，正在覆盖升级并自动重启...";
    setTimeout(() => { _updateInstalling = false; }, 6000);
  } catch {
    _updateInstalling = false;
    showToast("启动安装器失败，请重试", true);
  }
}

async function startUpdateDownload(kind = "installer", autoInstall = false) {
  autoInstallAfterDl = !!autoInstall;
  const r = await api("/api/update/download", { method: "POST", body: JSON.stringify({ kind }) });
  if (!r || !r.ok) {
    autoInstallAfterDl = false;
    return showToast((r && r.error) || "启动下载失败", true);
  }
  renderUpdateTaskUI(r);
  if (r.state === "downloading" || r.state === "verifying") {
    stopUpdatePolling();
    updatePollTimer = setInterval(async () => {
      try {
        const st = await api("/api/update/status");
        if (st && st.ok) renderUpdateTaskUI(st);
      } catch {}
    }, 350);
  }
}

function renderUpdateTaskUI(task) {
  const m = lastUpdateManifest;
  const progWrap = document.getElementById("updateProgWrap");
  const progTitle = document.getElementById("updateProgTitle");
  const progMeta = document.getElementById("updateProgMeta");
  const progBar = document.getElementById("updateProgBar");
  const shaTxt = document.getElementById("updateShaTxt");
  const linksRow = document.getElementById("updateLinksRow");
  if (!linksRow || !progWrap) return;
  linksRow.innerHTML = "";

  const mkBtn = (label, cls, onClick) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "btn xs" + (cls ? " " + cls : "");
    b.textContent = label;
    b.addEventListener("click", onClick);
    linksRow.appendChild(b);
  };

  const st = (task && task.state) || "idle";
  if (st === "downloading" || st === "verifying") {
    progWrap.style.display = "block";
    progTitle.style.color = "var(--text)";
    progBar.style.background = "var(--accent)";
    progTitle.textContent = st === "verifying"
      ? "🔒 正在校验 SHA256 完整性..."
      : (task.via_proxy ? "⚡ 正在通过本地代理高速下载..." : "⬇ 正在下载更新安装包...");
    const pct = Number(task.percent || 0);
    const totPart = task.total_bytes > 0 ? ` / ${fmtBytes(task.total_bytes)}` : "";
    const spdPart = task.speed_bps > 0 ? ` · ${fmtBytes(task.speed_bps)}/s` : "";
    progMeta.textContent = `${pct.toFixed(1)}% · ${fmtBytes(task.downloaded_bytes || 0)}${totPart}${spdPart}`;
    progBar.style.width = `${Math.min(100, Math.max(2, pct))}%`;
    const expSha = task.expected_sha256 || "";
    shaTxt.textContent = expSha ? `目标 SHA256: ${expSha.slice(0, 16)}...${expSha.slice(-16)}` : "";
    mkBtn("取消下载", "danger", async () => {
      autoInstallAfterDl = false;
      stopUpdatePolling();
      const c = await api("/api/update/cancel", { method: "POST" });
      renderUpdateTaskUI(c);
      showToast("已取消下载");
    });
    return;
  }

  stopUpdatePolling();

  if (st === "installing") {
    progWrap.style.display = "block";
    progTitle.style.color = "var(--ok)";
    progTitle.textContent = "🚀 安装程序已拉起，正在覆盖升级并自动重启...";
    progMeta.textContent = `${task.filename || ""} (${fmtBytes(task.total_bytes || 0)})`;
    progBar.style.background = "var(--ok)";
    progBar.style.width = "100%";
    shaTxt.textContent = `SHA256: ${task.actual_sha256 || task.expected_sha256 || ""}`;
    mkBtn("⚡ 重新拉起安装程序", "primary", () => { _updateInstalling = false; triggerInstallUpdate(true); });
    mkBtn("📂 打开所在目录", "", () => api("/api/update/reveal", { method: "POST" }));
    return;
  }

  if (st === "ready" && task.sha256_verified) {
    progWrap.style.display = "block";
    progTitle.style.color = "var(--ok)";
    progTitle.textContent = "✓ 下载完成 · SHA256 完整性校验通过";
    progMeta.textContent = `${task.filename || ""} (${fmtBytes(task.total_bytes || 0)})`;
    progBar.style.background = "var(--ok)";
    progBar.style.width = "100%";
    shaTxt.textContent = `SHA256: ${task.actual_sha256 || task.expected_sha256 || ""}`;
    if (task.kind === "installer") {
      mkBtn("⚡ 立即静默覆盖升级", "primary", () => triggerInstallUpdate(true));
      mkBtn("打开安装向导", "", () => triggerInstallUpdate(false));
      mkBtn("📂 打开所在目录", "", () => api("/api/update/reveal", { method: "POST" }));
      if (autoInstallAfterDl) {
        autoInstallAfterDl = false;
        triggerInstallUpdate(true);
      }
    } else {
      mkBtn("📂 在文件夹中显示便携包 (.zip)", "primary", () => api("/api/update/reveal", { method: "POST" }));
      if (m && m.installer && m.installer.url) {
        mkBtn("🚀 改下标准安装包 (.exe)", "", () => startUpdateDownload("installer", false));
      }
    }
    if (m && m.release_url) mkBtn("查看 Release", "", () => openExternalSafe(m.release_url));
    return;
  }

  if (st === "error" || st === "cancelled") {
    progWrap.style.display = "block";
    progTitle.style.color = st === "error" ? "var(--bad)" : "var(--muted)";
    progTitle.textContent = st === "error" ? `✕ 下载或校验未通过：${task.error || "未知错误"}` : "已取消下载";
    progMeta.textContent = "";
    progBar.style.background = st === "error" ? "var(--bad)" : "var(--muted)";
    progBar.style.width = st === "error" ? "100%" : "0%";
    shaTxt.textContent = "";
  } else {
    progWrap.style.display = "none";
  }

  if (m && m.installer && m.installer.url) {
    const sz = m.installer.size_bytes ? ` (${fmtBytes(m.installer.size_bytes)})` : "";
    mkBtn(`🚀 一键下载并覆盖更新${sz}`, "primary", () => startUpdateDownload("installer", true));
    mkBtn("仅下载安装包", "", () => startUpdateDownload("installer", false));
  }
  if (m && m.portable && m.portable.url) {
    mkBtn("📦 下载便携包 (.zip)", "", () => startUpdateDownload("portable", false));
  }
  if (m && m.release_url) {
    mkBtn("查看 Release", "", () => openExternalSafe(m.release_url));
  }
}

document.getElementById("btnCheckUpdate").addEventListener("click", async () => {
  const btn = document.getElementById("btnCheckUpdate");
  const statusTxt = document.getElementById("updateStatusTxt");
  const box = document.getElementById("updateResultBox");
  const titleTxt = document.getElementById("updateTitleTxt");
  const forceTag = document.getElementById("updateForceTag");
  const notesTxt = document.getElementById("updateNotesTxt");

  btn.disabled = true;
  btn.textContent = "检查中...";
  statusTxt.textContent = "正在拉取更新清单...";

  try {
    const r = await api("/api/check-update");
    if (!r || !r.ok) {
      const msg = (r && r.error) || "检查更新失败";
      statusTxt.textContent = `当前版本 v${(r && r.current_version) || "?"} · ${msg}`;
      showToast(msg, true);
      return;
    }
    if (!r.has_update) {
      box.style.display = "none";
      statusTxt.textContent = `当前已是最新版（v${r.current_version}）`;
      showToast(`当前已是最新版 v${r.current_version}`);
      return;
    }

    lastUpdateManifest = r;
    const newVer = r.tag || `v${r.latest_version}`;
    statusTxt.textContent = `发现新版本 ${newVer}（当前 v${r.current_version}）`;
    titleTxt.textContent = `轻舟 ${newVer} 已发布`;
    forceTag.style.display = r.force_update ? "inline-block" : "none";
    notesTxt.textContent = r.notes || "暂无更新说明。";

    const curTask = (r.download_task && r.download_task.version === r.latest_version)
      ? r.download_task
      : { state: "idle" };
    renderUpdateTaskUI(curTask);
    box.style.display = "block";
    showToast(`发现新版本 ${newVer}，可一键应用内下载升级`);
  } catch {
    statusTxt.textContent = "网络异常，无法检查更新";
    showToast("检查更新失败", true);
  } finally {
    btn.disabled = false;
    btn.textContent = "检查更新";
  }
});

async function loadLogs() {
  const r = await api("/api/logs");
  document.getElementById("logsBox").textContent = r.logs || "暂无日志。";
}

// ---------------- 创意功能：流媒体 & AI 解锁体检 ----------------
const btnUnlockCheck = document.getElementById("btnUnlockCheck");
if (btnUnlockCheck) {
  btnUnlockCheck.addEventListener("click", async () => {
    if (btnUnlockCheck.disabled) return;
    btnUnlockCheck.disabled = true;
    const oldTxt = btnUnlockCheck.textContent;
    btnUnlockCheck.textContent = "↻ 体检中...";
    const metaEl = document.getElementById("unlockMetaTxt");
    if (metaEl) metaEl.textContent = "（正在并发实测 6 大平台解锁状态，约 2–5 秒...）";
    try {
      const r = await api("/api/unlock-check", { method: "POST", body: "{}" });
      if (!r || !r.ok) {
        showToast((r && r.error) || "解锁体检失败", true);
        if (metaEl) metaEl.textContent = `（${(r && r.error) || "检测失败"}）`;
        return;
      }
      const grid = document.getElementById("unlockGrid");
      if (grid && Array.isArray(r.items)) {
        grid.innerHTML = r.items.map(it => {
          const stCls = it.status === "ok" ? "ok" : (it.status === "partial" ? "partial" : "fail");
          const icon = it.status === "ok" ? "✓" : (it.status === "partial" ? "◐" : "✕");
          const msStr = it.ms > 0 ? ` · ${it.ms}ms` : "";
          return `<div class="unlock-badge ${stCls}" title="${escapeHtml(it.name)}：${escapeHtml(it.label)}${msStr}"><span class="ub-name">${escapeHtml(it.name)}</span><span class="ub-st">${icon} ${escapeHtml(it.label)}</span></div>`;
        }).join("");
      }
      const okCnt = (r.items || []).filter(i => i.status === "ok").length;
      const locTag = r.exit_loc ? ` · 出口 ${r.exit_loc}` : "";
      if (metaEl) metaEl.textContent = `（节点：${r.node || "当前线路"}${locTag} · ${okCnt}/${(r.items || []).length} 项解锁）`;
      showToast(`解锁体检完成：${okCnt}/${(r.items || []).length} 项可用`);
    } catch {
      showToast("解锁体检请求异常", true);
    } finally {
      btnUnlockCheck.disabled = false;
      btnUnlockCheck.textContent = oldTxt;
    }
  });
}

// ---------------- 创意功能：智能异常自动切节点开关 ----------------
const btnToggleAutoHeal = document.getElementById("btnToggleAutoHeal");
if (btnToggleAutoHeal) {
  btnToggleAutoHeal.addEventListener("click", async () => {
    if (btnToggleAutoHeal.disabled) return;
    btnToggleAutoHeal.disabled = true;
    try {
      const next = !(state.auto_heal !== false);
      const r = await api("/api/settings/auto-heal", { method: "POST", body: JSON.stringify({ enable: next }) });
      if (!r || !r.ok) return showToast("设置失败", true);
      state.auto_heal = !!r.auto_heal;
      btnToggleAutoHeal.textContent = state.auto_heal ? "🛡️ 自动自愈：开" : "🛡️ 自动自愈：关";
      btnToggleAutoHeal.className = "btn xs" + (state.auto_heal ? " primary" : "");
      showToast(state.auto_heal ? "已开启后台异常自动切节点自愈" : "已关闭后台自动切节点");
    } finally {
      btnToggleAutoHeal.disabled = false;
    }
  });
}

// ---------------- 创意功能：主题联动极简氛围粒子 ----------------
let _fxEnabled = localStorage.getItem("qz_fx_enabled") !== "0";
function _syncFxBtn() {
  document.body.classList.toggle("fx-off", !_fxEnabled);
  const b = document.getElementById("btnToggleFx");
  if (b) {
    b.textContent = _fxEnabled ? "✨ 氛围粒子：开" : "✨ 氛围粒子：关";
    b.className = "btn xs" + (_fxEnabled ? " primary" : "");
  }
}
const btnToggleFx = document.getElementById("btnToggleFx");
if (btnToggleFx) {
  btnToggleFx.addEventListener("click", () => {
    _fxEnabled = !_fxEnabled;
    localStorage.setItem("qz_fx_enabled", _fxEnabled ? "1" : "0");
    _syncFxBtn();
    showToast(_fxEnabled ? "已开启主题氛围粒子特效" : "已关闭主题氛围粒子特效");
  });
}
_syncFxBtn();

function initAmbientFx() {
  const cvs = document.getElementById("qzFxCanvas");
  if (!cvs) return;
  const ctx = cvs.getContext("2d");
  if (!ctx) return;
  let w = 0, h = 0, dpr = 1;
  const COUNT = 20;
  const parts = [];
  const resize = () => {
    dpr = Math.min(window.devicePixelRatio || 1, 1.5);
    w = window.innerWidth;
    h = window.innerHeight;
    cvs.width = Math.max(1, Math.floor(w * dpr));
    cvs.height = Math.max(1, Math.floor(h * dpr));
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  };
  resize();
  window.addEventListener("resize", resize, { passive: true });

  const spawn = (randY = false) => ({
    x: Math.random() * (w || 1100),
    y: randY ? Math.random() * (h || 760) : -16,
    sz: 3 + Math.random() * 5.5,
    sp: 0.45 + Math.random() * 0.95,
    sway: Math.random() * Math.PI * 2,
    rot: Math.random() * Math.PI * 2,
    vrot: (Math.random() - 0.5) * 0.035,
    alpha: 0.28 + Math.random() * 0.45,
  });
  for (let i = 0; i < COUNT; i++) parts.push(spawn(true));

  const DEFAULT_PARTICLE_BY_STYLE = {
    anime: "sakura",
    xianxia: "spirit",
    apocalypse: "ember",
    cyberpunk: "cyber",
    spring: "festive",
    minimal: "none",
  };
  const DEFAULT_COLORS = {
    sakura: () => (curTheme === "dark" ? ["#fda4af", "#f9a8d4"] : ["#fb7185", "#f472b6"]),
    spirit: () => ["#34d399", "#f5c542", "#6ee7b7"],
    ember: () => ["#fb923c", "#fbbf24"],
    cyber: () => ["#22d3ee", "#c084fc"],
    festive: () => ["#ef4444", "#f59e0b", "#fde047"],
    snow: () => (curTheme === "dark" ? ["#e0f2fe", "#ffffff"] : ["#bae6fd", "#ffffff"]),
    leaf: () => ["#ea580c", "#d97706", "#f59e0b"],
    rain: () => (curTheme === "dark" ? ["#7dd3fc", "#93c5fd"] : ["#38bdf8", "#60a5fa"]),
  };

  let lastDraw = 0;
  const tick = (ts) => {
    requestAnimationFrame(tick);
    const stName = curStyle || "anime";
    const meta = STYLE_META[stName] || {};
    const pType = String(meta.particle || DEFAULT_PARTICLE_BY_STYLE[stName] || "sakura").toLowerCase();
    if (document.hidden || !_fxEnabled || pType === "none") {
      if (lastDraw !== -1) {
        ctx.clearRect(0, 0, w, h);
        lastDraw = -1;
      }
      return;
    }
    if (ts - lastDraw < 33) return; // 锁定 30fps，极低 CPU/GPU 占用
    lastDraw = ts;
    ctx.clearRect(0, 0, w, h);
    const customColors = Array.isArray(meta.particle_colors) && meta.particle_colors.length ? meta.particle_colors : null;
    const palette = customColors || (DEFAULT_COLORS[pType] ? DEFAULT_COLORS[pType]() : ["#fb7185"]);

    for (let i = 0; i < parts.length; i++) {
      const p = parts[i];
      p.sway += 0.028;
      p.rot += p.vrot;
      if (pType === "spirit" || pType === "ember" || pType === "festive") {
        p.y -= p.sp * (pType === "festive" ? 0.65 : 0.72);
        p.x += Math.sin(p.sway) * (pType === "festive" ? 0.55 : 0.45);
        if (p.y < -18) { p.y = h + 14; p.x = Math.random() * w; }
      } else if (pType === "cyber") {
        p.y += p.sp * 2.1;
        if (p.y > h + 24) { p.y = -24; p.x = Math.random() * w; }
      } else if (pType === "rain") {
        p.y += p.sp * 2.8;
        p.x -= p.sp * 0.45;
        if (p.y > h + 24 || p.x < -24) { p.y = -24; p.x = Math.random() * (w + 120); }
      } else if (pType === "snow") {
        p.y += p.sp * 0.58;
        p.x += Math.sin(p.sway * 0.8) * 0.52;
        if (p.y > h + 18) { p.y = -14; p.x = Math.random() * w; }
      } else {
        // sakura / leaf / default gentle fall
        p.y += p.sp * (pType === "leaf" ? 0.95 : 0.85);
        p.x += Math.sin(p.sway) * 0.65 + (pType === "leaf" ? 0.35 : 0.22);
        if (p.y > h + 18 || p.x > w + 24) { p.y = -14; p.x = Math.random() * w; }
      }

      ctx.save();
      ctx.globalAlpha = p.alpha;
      ctx.translate(p.x, p.y);
      ctx.fillStyle = palette[i % palette.length];
      if (pType === "cyber") {
        ctx.fillRect(-0.8, -p.sz * 1.6, 1.6, p.sz * 3.2);
      } else if (pType === "rain") {
        ctx.rotate(0.16);
        ctx.fillRect(-0.6, -p.sz * 1.8, 1.2, p.sz * 3.6);
      } else if (pType === "snow") {
        ctx.beginPath();
        ctx.arc(0, 0, p.sz * 0.45, 0, Math.PI * 2);
        ctx.fill();
      } else if (pType === "ember") {
        ctx.beginPath();
        ctx.arc(0, 0, p.sz * 0.38, 0, Math.PI * 2);
        ctx.fill();
      } else if (pType === "spirit") {
        ctx.rotate(p.rot);
        ctx.beginPath();
        if (i % 3 === 0) ctx.ellipse(0, 0, p.sz * 1.1, p.sz * 0.32, 0, 0, Math.PI * 2);
        else ctx.arc(0, 0, p.sz * 0.42, 0, Math.PI * 2);
        ctx.fill();
      } else if (pType === "festive") {
        ctx.rotate(p.rot);
        ctx.beginPath();
        if (i % 3 === 0) ctx.ellipse(0, 0, p.sz * 0.9, p.sz * 0.52, 0, 0, Math.PI * 2);
        else ctx.arc(0, 0, p.sz * 0.46, 0, Math.PI * 2);
        ctx.fill();
      } else if (pType === "leaf") {
        ctx.rotate(p.rot);
        ctx.beginPath();
        ctx.ellipse(0, 0, p.sz * 1.05, p.sz * 0.44, 0, 0, Math.PI * 2);
        ctx.fill();
      } else {
        // sakura
        ctx.rotate(p.rot);
        ctx.beginPath();
        ctx.ellipse(0, 0, p.sz * 0.85, p.sz * 0.46, 0, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.restore();
    }
  };
  requestAnimationFrame(tick);
}
initAmbientFx();

// ---------------- 可扩展主题清单引擎（分类 Tab + 悬停预解码 + 节气自动换装） ----------------
let _autoSeasonTheme = false;

function _syncAutoSeasonBtn() {
  const b = document.getElementById("btnAutoSeasonTheme");
  if (!b) return;
  b.textContent = _autoSeasonTheme ? "🗓️ 节气自动换装：开" : "🗓️ 节气自动换装：关";
  b.className = "btn xs" + (_autoSeasonTheme ? " primary" : "");
}

function _injectDynamicThemeVars(themes) {
  let css = "";
  for (const t of (themes || [])) {
    if (!t || !t.id) continue;
    const id = String(t.id).replace(/[^a-z0-9_-]/gi, "");
    if (t.vars_light && typeof t.vars_light === "object") {
      const decls = Object.entries(t.vars_light).map(([k, v]) => `${k}:${v};`).join("");
      if (decls) css += `[data-theme="light"][data-style="${id}"]{${decls}}`;
    }
    if (t.vars_dark && typeof t.vars_dark === "object") {
      const decls = Object.entries(t.vars_dark).map(([k, v]) => `${k}:${v};`).join("");
      if (decls) css += `[data-theme="dark"][data-style="${id}"]{${decls}}`;
    }
  }
  let el = document.getElementById("qz-dyn-theme");
  if (!css) {
    if (el) el.remove();
    return;
  }
  if (!el) {
    el = document.createElement("style");
    el.id = "qz-dyn-theme";
    document.head.appendChild(el);
  }
  el.textContent = css;
}

function renderThemeBrowser() {
  const tabsEl = document.getElementById("themeTabs");
  const gridEl = document.getElementById("styleGrid");
  if (!tabsEl || !gridEl || !_themeList.length) return;

  const counts = { all: _themeList.length };
  for (const t of _themeList) {
    const c = t.category || "classic";
    counts[c] = (counts[c] || 0) + 1;
  }

  tabsEl.innerHTML = _themeCategories.map(cat => {
    const cnt = counts[cat.id] || 0;
    const active = _curThemeCat === cat.id ? " active" : "";
    return `<button type="button" class="theme-tab${active}" data-theme-cat="${escapeHtml(cat.id)}">${escapeHtml(cat.label)} (${cnt})</button>`;
  }).join("");

  tabsEl.querySelectorAll(".theme-tab").forEach(btn => {
    btn.addEventListener("click", () => {
      _curThemeCat = btn.dataset.themeCat || "all";
      renderThemeBrowser();
    });
  });

  const filtered = _curThemeCat === "all"
    ? _themeList
    : _themeList.filter(t => (t.category || "classic") === _curThemeCat);

  if (!filtered.length) {
    gridEl.innerHTML = `<div class="theme-empty">该分类暂未收录主题。后续只需将壁纸与立绘放入 <code>ui/themes/</code> 并添加到 <code>themes.json</code> 即可自动显示。</div>`;
    return;
  }

  gridEl.innerHTML = filtered.map(t => {
    const active = t.id === curStyle ? " active" : "";
    const sw = t.swatch || "linear-gradient(135deg,#2dd4bf,#0d9488)";
    return `<button class="style-card${active}" data-style="${escapeHtml(t.id)}">` +
      `<div class="style-swatch" style="background:${escapeHtml(sw)};"></div>` +
      `<strong>${escapeHtml(t.name || t.id)}</strong>` +
      `<span>${escapeHtml(t.subtitle || "")}</span>` +
      `</button>`;
  }).join("");

  gridEl.querySelectorAll(".style-card").forEach(btn => {
    const s = btn.dataset.style || "anime";
    // 鼠标悬停卡片时提前离屏预解码目标壁纸，点击瞬间 0ms 丝滑淡入
    btn.addEventListener("mouseenter", () => {
      if (s !== "minimal" && s !== curStyle) {
        ensureImageDecoded(`/api/bg?style=${encodeURIComponent(s)}&v=${customBgVer}`, 0);
        ensureImageDecoded(`/api/mascot?style=${encodeURIComponent(s)}`, 0);
      }
    }, { passive: true });
    btn.addEventListener("click", () => {
      if (s === curStyle) return;
      applyStyleUI(s, true);
      clearTimeout(_styleSaveTimer);
      _styleSaveTimer = setTimeout(async () => {
        const r = await api("/api/style", { method: "POST", body: JSON.stringify({ style: s }) });
        if (!r || !r.ok) return showToast("风格保存失败", true);
        showToast(`已切换为「${STYLE_LABELS[s] || s}」风格`);
      }, 220);
    });
  });
}

async function loadThemeManifest(forceBust = false) {
  try {
    if (forceBust) {
      _decodedAssets.clear();
      customBgVer = Date.now();
    }
    const r = await api(forceBust ? `/api/themes?t=${Date.now()}` : "/api/themes");
    if (!r || !r.ok || !Array.isArray(r.themes)) return 0;
    if (Array.isArray(r.categories) && r.categories.length) _themeCategories = r.categories;
    _themeList = r.themes;
    _autoSeasonTheme = !!r.auto_season_theme;
    for (const t of _themeList) {
      if (t && t.id) {
        STYLE_LABELS[t.id] = t.name || t.id;
        STYLE_META[t.id] = t;
      }
    }
    _injectDynamicThemeVars(_themeList);
    _syncAutoSeasonBtn();
    renderThemeBrowser();
    if (forceBust && curStyle) {
      applyStyleUI(curStyle, false);
    }
    return _themeList.length;
  } catch {
    return 0;
  }
}

const btnReloadThemes = document.getElementById("btnReloadThemes");
if (btnReloadThemes) {
  btnReloadThemes.addEventListener("click", async () => {
    if (btnReloadThemes.disabled) return;
    btnReloadThemes.disabled = true;
    const oldTxt = btnReloadThemes.textContent;
    btnReloadThemes.textContent = "🔄 刷新中...";
    try {
      const n = await loadThemeManifest(true);
      if (n > 0) showToast(`已热重载主题清单，共 ${n} 套主题`);
      else showToast("刷新主题清单失败", true);
    } finally {
      btnReloadThemes.textContent = oldTxt;
      btnReloadThemes.disabled = false;
    }
  });
}

const btnAutoSeasonTheme = document.getElementById("btnAutoSeasonTheme");
if (btnAutoSeasonTheme) {
  btnAutoSeasonTheme.addEventListener("click", async () => {
    if (btnAutoSeasonTheme.disabled) return;
    btnAutoSeasonTheme.disabled = true;
    try {
      const next = !_autoSeasonTheme;
      const r = await api("/api/settings/auto-season-theme", { method: "POST", body: JSON.stringify({ enable: next }) });
      if (!r || !r.ok) return showToast("设置失败", true);
      _autoSeasonTheme = !!r.auto_season_theme;
      _syncAutoSeasonBtn();
      if (_autoSeasonTheme && r.applied_style && r.applied_style !== curStyle) {
        applyStyleUI(r.applied_style, true);
        showToast(`已开启节气/节日自动换装，当前匹配「${STYLE_LABELS[r.applied_style] || r.applied_style}」`);
      } else {
        showToast(_autoSeasonTheme ? "已开启节气 / 节日自动换装" : "已关闭节气 / 节日自动换装");
      }
    } finally {
      btnAutoSeasonTheme.disabled = false;
    }
  });
}

(async () => {
  await Promise.all([refreshStatus(), loadThemeManifest()]);
  await loadProxies();
  refreshMem();
  setInterval(() => { if (!document.hidden) refreshStatus(); }, 2500);
  setInterval(() => { if (!document.hidden) refreshMem(); }, 6000);
  setInterval(() => { if (!document.hidden && curPage === "context") loadTraffic(); }, 2500);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) {
      refreshStatus();
      if (curPage === "context") loadTraffic();
    }
  });
})();
