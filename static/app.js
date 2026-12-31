/* VideoDL - 多平台视频解析下载器
   Copyright (c) 2027 Aidan-996 · MIT License(见仓库根目录的 LICENSE) */

/* VideoDL 前端逻辑(原生 JS,无构建) */
"use strict";

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));

/* ---------- 本地服务地址 ----------
 * 页面由本地服务直接提供时与页面同源(API 为空字符串);
 * 部署在 GitHub Pages 等静态托管上时,默认连接本机 8300 端口的服务,可在设置里修改。
 */
const LOOPBACK = /^(127\.0\.0\.1|localhost|\[::1\])$/;
const DEFAULT_API = "http://127.0.0.1:8300";
const stripSlash = (s) => String(s || "").trim().replace(/\/+$/, "");

function resolveApi() {
  const q = new URLSearchParams(location.search).get("api");
  if (q !== null) return stripSlash(q);
  try {
    const saved = localStorage.getItem("videodl-api");
    if (saved !== null) return stripSlash(saved);
  } catch (e) {}
  return LOOPBACK.test(location.hostname) ? "" : DEFAULT_API;
}
let API = resolveApi();
const api = (path) => API + path;

/* 访问口令:服务端设置了 VIDEODL_TOKEN(公网部署)时才需要,本地自用留空 */
let TOKEN = "";
try { TOKEN = localStorage.getItem("videodl-token") || ""; } catch (e) {}

async function apiFetch(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (TOKEN) headers["X-VideoDL-Token"] = TOKEN;
  return fetch(api(path), { ...options, headers });
}

// iframe 下载与 <video> 预览带不了请求头,口令改走查询参数
function withToken(path) {
  if (!TOKEN) return path;
  return path + (path.includes("?") ? "&" : "?") + "token=" + encodeURIComponent(TOKEN);
}

const needToken = (res, data) => res.status === 401 || /口令/.test(data?.error || "");
const TOKEN_MESSAGE = "访问口令缺失或不正确,请在右上角「设置」里填写";

/* ---------- 通用 ---------- */
const PLATFORM_NAMES = { youtube: "YouTube", tiktok: "TikTok", twitter: "X (Twitter)", instagram: "Instagram" };
const DOMAINS = [
  [/youtube\.com|youtu\.be/i, "youtube"],
  [/tiktok\.com/i, "tiktok"],
  [/(^|[/.])x\.com|twitter\.com/i, "twitter"],
  [/instagram\.com/i, "instagram"],
];

function esc(s) {
  const d = document.createElement("div");
  d.textContent = String(s ?? "");
  return d.innerHTML;
}

let toastTimer = 0;
function toast(msg, type = "") {
  const el = $("#toast");
  el.textContent = msg;
  el.className = "toast " + type;
  clearTimeout(toastTimer);
  void el.offsetWidth;
  el.classList.add("show");
  toastTimer = setTimeout(() => el.classList.remove("show"), type === "error" ? 5200 : 3200);
}

function fmtSize(bytes) {
  if (!bytes || bytes <= 0) return null;
  const units = ["B", "KB", "MB", "GB"];
  let i = 0, v = bytes;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return `${v.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
}

function fmtDuration(sec) {
  if (sec == null) return "";
  sec = Math.round(sec);
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}` : `${m}:${String(s).padStart(2, "0")}`;
}

function fmtAgo(ts) {
  const m = Math.round((Date.now() - ts) / 60000);
  if (m < 1) return "刚刚";
  if (m < 60) return `${m} 分钟前`;
  const h = Math.round(m / 60);
  return h < 24 ? `${h} 小时前` : `${Math.round(h / 24)} 天前`;
}

/** 从粘贴的文本里找出第一个支持平台的链接(分享文案里常带着标题和表情) */
function extractUrl(text) {
  if (!text) return "";
  for (const tok of String(text).split(/[\s"'<>“”‘’]+/)) {
    if (!tok || !DOMAINS.some(([re]) => re.test(tok))) continue;
    let u = tok.replace(/[),.;:，。）》」』！？!?]+$/, "");
    if (!/^https?:\/\//i.test(u)) u = "https://" + u.replace(/^\/+/, "");
    try {
      const parsed = new URL(u);
      if (parsed.protocol === "http:" || parsed.protocol === "https:") return parsed.href;
    } catch (e) {}
  }
  return "";
}

function detectPlatform(url) {
  const low = String(url || "").toLowerCase();
  return DOMAINS.find(([re]) => re.test(low))?.[1] || "";
}

function updateSrcTag() {
  const tag = $("#src-tag");
  const p = detectPlatform($("#url-input").value);
  if (p) {
    tag.className = `src-tag ${p}`;
    tag.innerHTML = `<i></i>${PLATFORM_NAMES[p]}`;
  } else {
    tag.className = "src-tag hidden";
  }
}

/* ---------- 本地服务状态 ---------- */
const health = { ok: null, ffmpeg: false };

async function probeHealth() {
  try {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), 5000);
    const res = await apiFetch("/api/health", { signal: ctl.signal, cache: "no-store" });
    clearTimeout(timer);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    health.ffmpeg = !!(await res.json()).ffmpeg;
    health.ok = true;
  } catch (e) {
    health.ok = false;
    health.ffmpeg = false;
  }
  renderHealth();
  return health.ok;
}

function renderHealth() {
  const where = API ? ` <code>${esc(API)}</code>` : "";
  const hint = $("#conn-hint");
  if (health.ok === null) hint.innerHTML = `<span class="dot busy"></span>正在连接本地服务${where}…`;
  else if (health.ok) hint.innerHTML = `<span class="dot ok"></span>本地服务已连接${where}${health.ffmpeg ? " · ffmpeg 已就绪" : ' · <span class="warn-text">未检测到 ffmpeg,高清合并与 MP3 不可用</span>'}`;
  else hint.innerHTML = `<span class="dot bad"></span>本地服务未连接${where} · <a href="#run">查看启动方法</a><button type="button" class="linklike" id="btn-retry">重新连接</button>`;
  $("#btn-retry")?.addEventListener("click", () => probeHealth());

  const hs = $("#health-status");
  if (hs) {
    const cls = health.ok === null ? "busy" : health.ok ? "ok" : "bad";
    const label = health.ok === null ? "检测中…" : health.ok ? (health.ffmpeg ? "已连接 · ffmpeg 已就绪" : "已连接 · 未检测到 ffmpeg") : "未连接";
    hs.className = `set-status ${health.ok ? "ok" : health.ok === false ? "bad" : ""}`;
    hs.innerHTML = `<span class="dot ${cls}"></span>${label}`;
  }
  if (state.card === "idle") setStatus(health.ok === false ? "服务未连接" : "等待链接", health.ok === false ? "bad" : "idle");
}

function connErrorMessage() {
  return `无法连接本地服务(${API || DEFAULT_API})。请先在本机启动后端(双击 run.bat),启动后页面会自动连接。`;
}

/* ---------- 解析预览卡片 ---------- */
const state = { card: "idle", video: null, options: [], selected: null, moreOpen: false, playing: false };
let statusTimer = 0;

function setStatus(text, kind = "idle") {
  clearInterval(statusTimer);
  $("#pv-status").innerHTML = `<span class="dot ${kind}"></span><span>${esc(text)}</span>`;
}

function setStatusBusy(text) {
  const t0 = performance.now();
  clearInterval(statusTimer);
  $("#pv-status").innerHTML = `<span class="dot busy"></span><span>${esc(text)} <span class="elapsed"></span></span>`;
  statusTimer = setInterval(() => {
    const el = $("#pv-status .elapsed");
    if (el) el.textContent = ((performance.now() - t0) / 1000).toFixed(1) + "s";
  }, 100);
}

function renderIdle() {
  state.card = "idle";
  $("#pv-body").innerHTML = `
    <div class="empty" data-action="focus-input">
      <div class="empty-ic"><svg class="icon"><use href="#i-link"/></svg></div>
      <b>等待解析</b>
      <p>粘贴视频链接后,这里会显示封面、标题和可选的画质格式</p>
    </div>
    <div class="formats-head"><span>选择下载格式</span><span class="note">文件大小仅供参考</span></div>
    <div class="ghost-list" aria-hidden="true"><span></span><span></span><span></span></div>
    <div class="cta"><button type="button" class="btn primary dl block" disabled><svg class="icon i-idle"><use href="#i-down"/></svg><span class="txt">立即下载</span></button></div>
    <div class="pv-foot">视频流只在本机与平台之间传输,不经第三方服务器</div>`;
}

function renderLoading() {
  state.card = "loading";
  $("#pv-body").innerHTML = `
    <div class="sk-info"><div class="sk sk-thumb"></div><div class="sk-lines"><div class="sk"></div><div class="sk"></div><div class="sk"></div><div class="sk"></div></div></div>
    <div class="sk-rows"><div class="sk"></div><div class="sk"></div><div class="sk"></div></div>
    <div class="sk sk-cta"></div>`;
  setStatusBusy("解析中");
}

function renderError(msg) {
  state.card = "error";
  state.video = null;
  const needCookies = /cookies/i.test(msg);
  const needConn = health.ok === false && !/口令/.test(msg);
  const needToken = /口令/.test(msg);
  $("#pv-body").innerHTML = `
    <div class="err">
      <div class="err-head"><svg class="icon"><use href="#i-alert"/></svg>解析失败</div>
      <p>${esc(msg)}</p>
      <div class="err-actions">
        <button type="button" class="btn primary sm" data-action="retry"><svg class="icon"><use href="#i-refresh"/></svg>重试</button>
        ${needCookies ? `<button type="button" class="btn outline sm" data-action="settings"><svg class="icon"><use href="#i-upload"/></svg>上传 Cookies</button>` : ""}
        ${needToken ? `<button type="button" class="btn outline sm" data-action="settings"><svg class="icon"><use href="#i-gear"/></svg>打开设置</button>` : ""}
        ${needConn ? `<a class="btn outline sm" href="#run">查看启动方法</a>` : ""}
      </div>
    </div>
    <div class="pv-foot">常见原因:需要登录(Cookies)、地区限制、链接失效或平台风控</div>`;
  setStatus("解析失败", "bad");
}

/** 把后端的格式列表收敛成"每个分辨率一项 + MP3",与同类工具的选择习惯一致 */
function buildOptions(v) {
  const usable = (f) => v.ffmpeg || f.kind === "direct";
  const videos = v.formats.filter((f) => f.video && usable(f));
  const audios = v.formats.filter((f) => !f.video && usable(f) && !f.drc);
  const bestAudio = audios.slice().sort((a, b) => (b.abr || b.tbr || 0) - (a.abr || a.tbr || 0))[0] || null;
  const score = (f) => (f.kind === "direct" ? 2 : 0) + (f.ext === "mp4" ? 1 : 0);
  const byH = new Map();
  for (const f of videos) {
    const h = f.height || 0;
    const cur = byH.get(h);
    if (!cur || score(f) > score(cur) || (score(f) === score(cur) && (f.tbr || 0) > (cur.tbr || 0))) byH.set(h, f);
  }
  const estBytes = (f) => (f.tbr && v.duration ? (f.tbr * 1000 / 8) * v.duration : null);
  const videoOpts = [...byH.entries()].sort((a, b) => b[0] - a[0]).map(([h, f]) => {
    let size = f.filesize || estBytes(f);
    if (size && !f.audio && bestAudio?.filesize) size += bestAudio.filesize;
    return {
      id: f.id, type: "video", height: h, short: h ? `${h}P` : "视频",
      label: `${h ? h + "P" : "视频"} <small>· ${esc(f.ext.toUpperCase())}</small>`,
      badge: h >= 2160 ? "4K" : h >= 1440 ? "2K" : h >= 720 ? "HD" : "",
      size, approx: !f.filesize || (!f.audio && !!bestAudio), merged: f.kind !== "direct",
    };
  });
  const audioTracks = audios.slice(0, 3).map((f) => {
    const kbps = Math.round(f.abr || f.tbr || 0);
    return { id: f.id, type: "audio", short: kbps ? `${kbps}kbps 音频` : "音频", label: `${kbps ? kbps + " kbps" : "音频"} <small>· ${esc(f.ext.toUpperCase())}</small>`, size: f.filesize || null, approx: false, merged: f.kind !== "direct" };
  });
  const opts = [];
  videoOpts.slice(0, 4).forEach((o) => opts.push({ ...o, quick: true }));
  if (v.ffmpeg && v.duration && v.formats.some((f) => !f.video)) {
    opts.push({ id: "mp3", type: "audio", short: "MP3", label: `MP3 <small>· 音频</small>`, size: (v.duration * 190000) / 8, approx: true, merged: true, quick: true });
  }
  videoOpts.slice(4).forEach((o) => opts.push({ ...o, quick: false }));
  audioTracks.forEach((o) => opts.push({ ...o, quick: false }));
  return opts;
}

function pickDefault(opts) {
  const vids = opts.filter((o) => o.type === "video");
  if (!vids.length) return opts[0] || null;
  const d = vids.find((o) => o.height === 1080) || vids.find((o) => o.height < 1080) || vids[0];
  if (vids.length > 1) d.recommended = true;
  return d;
}

function sizeLabel(o) {
  return o.size ? (o.approx ? "≈ " : "") + fmtSize(o.size) : "大小未知";
}

function moreLabel() {
  return state.moreOpen ? "收起格式" : `更多格式 (${state.restCount || 0})`;
}

function rowHTML(o) {
  const sel = o === state.selected;
  return `<label class="format ${sel ? "selected" : ""}" data-id="${esc(o.id)}">
    <input type="radio" name="fmt" value="${esc(o.id)}" ${sel ? "checked" : ""}>
    <span class="radio"></span>
    <span class="fmt-label">${o.label}</span>
    ${o.badge ? `<span class="badge ${o.badge === "HD" ? "soft" : o.badge === "2K" ? "soft" : "gold"}">${o.badge}</span>` : ""}
    ${o.recommended ? `<span class="rec">推荐</span>` : ""}
    <span class="fmt-size">${sizeLabel(o)}</span>
  </label>`;
}

function renderReady() {
  const v = state.video;
  const o = state.selected;
  const portrait = v.aspect && v.aspect < 0.85;
  const quick = state.options.filter((x) => x.quick);
  const rest = state.options.filter((x) => !x.quick);
  const dims = v.width && v.height ? `${v.width}×${v.height}` : "";
  let moreHTML = "";
  if (rest.length) {
    state.restCount = rest.length;
    const tracks = rest.filter((x) => x.type === "audio" && x.id !== "mp3");
    const others = rest.filter((x) => !(x.type === "audio" && x.id !== "mp3"));
    moreHTML = `<button type="button" class="more ${state.moreOpen ? "open" : ""}" data-action="more">${moreLabel()}<svg class="icon"><use href="#i-chevron"/></svg></button>
      <div class="more-list ${state.moreOpen ? "" : "hidden"}" id="more-list">${others.map(rowHTML).join("")}${tracks.length ? `<div class="grp">原声音轨</div>${tracks.map(rowHTML).join("")}` : ""}</div>`;
  }
  $("#pv-body").innerHTML = `
    <div class="video-info ${portrait ? "portrait" : ""}" id="vinfo">
      <div class="thumb ${v.thumbnail ? "" : "noimg"}" data-action="play" role="button" tabindex="0" aria-label="在线预览">
        ${v.thumbnail ? `<img src="${esc(v.thumbnail)}" alt="" referrerpolicy="no-referrer" onerror="this.parentElement.classList.add('noimg');this.remove()">` : ""}
        <div class="play"><span><svg class="icon"><use href="#i-play"/></svg></span></div>
        ${v.is_live ? `<span class="dur live">LIVE</span>` : v.duration ? `<span class="dur">${fmtDuration(v.duration)}</span>` : ""}
      </div>
      <div class="vinfo">
        <span class="src-tag ${esc(v.platform)}"><i></i>${esc(PLATFORM_NAMES[v.platform] || v.platform_label)}</span>
        <h3 class="vtitle" title="${esc(v.title)}">${esc(v.title)}</h3>
        <div class="vmeta">
          ${v.uploader ? `<span>${esc(v.uploader)}</span>` : ""}
          ${v.duration ? `<span>${fmtDuration(v.duration)}</span>` : ""}
          ${dims ? `<span>${dims}</span>` : ""}
          <span>${state.options.length} 种格式</span>
        </div>
      </div>
    </div>
    <div class="formats-head"><span>选择下载格式</span><span class="note">${v.ffmpeg ? "文件大小仅供参考" : "仅显示可直接下载的格式"}</span></div>
    <div class="formats">${quick.map(rowHTML).join("")}</div>
    ${moreHTML}
    ${v.ffmpeg ? "" : `<div class="notice"><svg class="icon"><use href="#i-alert"/></svg><span>未检测到 ffmpeg:只能下载自带声音的格式,高清合并与 MP3 不可用。安装方法见下方常见问题。</span></div>`}
    <div class="cta"><button type="button" class="btn primary dl block" id="btn-dl" data-state="idle">
      <svg class="icon i-idle"><use href="#i-down"/></svg><svg class="icon i-busy"><use href="#i-loader"/></svg><svg class="icon i-done"><use href="#i-check"/></svg><svg class="icon i-err"><use href="#i-alert"/></svg>
      <span class="txt">立即下载 ${esc(o.short)}</span></button></div>
    <div class="dl-msg hidden" id="dl-msg"></div>
    <div class="pv-foot">点击封面可在线预览 · ${API ? "文件由你的本地服务处理" : "处理在本机完成,不经第三方服务器"}</div>`;
  setStatus("解析完成", "ok");
}

function onParsed(v) {
  state.video = v;
  state.moreOpen = false;
  state.playing = false;
  state.options = buildOptions(v);
  if (!state.options.length) {
    renderError("未检测到 ffmpeg,且这个视频没有可直接下载的格式。请安装 ffmpeg 后重试(见常见问题)。");
    return;
  }
  state.selected = pickDefault(state.options);
  state.card = "ready";
  renderReady();
  saveHistory(v);
}

function selectOption(id) {
  const o = state.options.find((x) => x.id === id);
  if (!o || o === state.selected) return;
  state.selected = o;
  $$("#pv-body .format").forEach((el) => el.classList.toggle("selected", el.dataset.id === id));
  $$("#pv-body .format input").forEach((el) => (el.checked = el.value === id));
  const txt = $("#btn-dl .txt");
  if (txt && !$("#btn-dl").disabled) txt.textContent = `立即下载 ${o.short}`;
  if (state.playing) closePreview();
}

/* ---------- 解析 ---------- */
let parseSeq = 0;

function setParsing(on) {
  const b = $("#btn-parse");
  b.disabled = on;
  b.querySelector(".txt").textContent = on ? "解析中…" : "立即解析";
}

async function parseUrl(raw) {
  const url = extractUrl(raw);
  if (!url) {
    toast("请粘贴 YouTube / TikTok / X / Instagram 的视频链接", "error");
    $("#url-input").focus();
    return;
  }
  $("#url-input").value = url;
  updateSrcTag();
  if (health.ok === false && !(await probeHealth())) {
    renderError(connErrorMessage());
    return;
  }
  const seq = ++parseSeq;
  setParsing(true);
  renderLoading();
  try {
    const res = await apiFetch("/api/parse", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url }),
    });
    const data = await res.json().catch(() => ({}));
    if (seq !== parseSeq) return;
    if (needToken(res, data)) throw new Error(TOKEN_MESSAGE);
    if (!res.ok || !data.ok) throw new Error(data.error || `解析失败(HTTP ${res.status})`);
    onParsed(data.video);
  } catch (e) {
    if (seq !== parseSeq) return;
    renderError(/fetch/i.test(e.message) ? connErrorMessage() : e.message || "解析失败");
  } finally {
    if (seq === parseSeq) setParsing(false);
  }
}

/* ---------- 下载 / 预览(两步式:先 prepare 再取文件) ---------- */

async function prepare(o) {
  let res;
  try {
    res = await apiFetch("/api/prepare", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url: state.video.webpage_url, fmt: o.id }),
    });
  } catch (e) {
    throw new Error(connErrorMessage());
  }
  const data = await res.json().catch(() => ({}));
  if (needToken(res, data)) throw new Error(TOKEN_MESSAGE);
  if (!res.ok || !data.ready) throw new Error(data.error || `准备失败(HTTP ${res.status})`);
  return data;
}

function setDlState(st, text) {
  const btn = $("#btn-dl");
  if (!btn) return;
  btn.dataset.state = st;
  btn.disabled = st === "preparing";
  btn.querySelector(".txt").textContent = text;
}

let dlSeq = 0;

async function download() {
  const o = state.selected;
  const btn = $("#btn-dl");
  if (!o || !state.video || !btn || btn.disabled) return;
  $("#dl-msg")?.classList.add("hidden");
  const seq = ++dlSeq;
  const t0 = performance.now();
  setDlState("preparing", "准备中…");
  const timer = setInterval(() => {
    if (seq !== dlSeq || !btn.isConnected) return;
    const sec = ((performance.now() - t0) / 1000).toFixed(1);
    btn.querySelector(".txt").textContent = `${o.merged ? "正在拉取并合并" : "准备中"} ${sec}s`;
  }, 100);
  try {
    const data = await prepare(o);
    clearInterval(timer);
    if (seq !== dlSeq) return;
    // 用隐藏 iframe 触发下载:响应带 Content-Disposition,页面不会跳转
    $("#dl-frame").src = api(withToken(data.href));
    setDlState("done", "已开始下载");
    toast(data.staged && data.size ? `已准备好(${fmtSize(data.size)}),浏览器开始下载` : "已开始下载,请留意浏览器下载栏", "success");
    setTimeout(() => {
      if (seq === dlSeq && btn.dataset.state === "done") setDlState("idle", `立即下载 ${o.short}`);
    }, 4000);
  } catch (e) {
    clearInterval(timer);
    if (seq !== dlSeq) return;
    setDlState("err", "下载失败,可再试一次");
    const m = $("#dl-msg");
    if (m) {
      m.textContent = e.message || "下载失败";
      m.classList.remove("hidden");
    }
    setTimeout(() => {
      if (seq === dlSeq && btn.dataset.state === "err") setDlState("idle", `立即下载 ${o.short}`);
    }, 3500);
  }
}

let playSeq = 0;

async function playPreview() {
  const v = state.video;
  if (!v || state.playing) return;
  const o = state.selected && state.selected.type === "video" ? state.selected : state.options.find((x) => x.type === "video");
  if (!o) {
    toast("这个内容没有可播放的视频画面");
    return;
  }
  const info = $("#vinfo");
  if (!info) return;
  state.playing = true;
  info.classList.remove("portrait");
  info.classList.add("playing");
  const thumb = $(".thumb", info);
  thumb.innerHTML = `<div class="player-wrap"><video controls autoplay playsinline preload="metadata" ${v.thumbnail ? `poster="${esc(v.thumbnail)}"` : ""}></video><button type="button" class="player-close" data-action="close-player" aria-label="关闭预览"><svg class="icon"><use href="#i-close"/></svg></button></div><div class="player-msg"><svg class="icon" style="animation:spin .8s linear infinite"><use href="#i-loader"/></svg>正在准备预览…</div>`;
  setStatusBusy("准备预览");
  const seq = ++playSeq;
  try {
    const data = await prepare(o);
    if (seq !== playSeq || !state.playing) return;
    const video = $("video", thumb);
    video.src = api(withToken(data.href + (data.href.includes("?") ? "&" : "?") + "inline=true"));
    video.addEventListener("loadedmetadata", () => {
      if (seq !== playSeq) return;
      $(".player-msg", thumb)?.remove();
      setStatus("正在播放", "ok");
    }, { once: true });
    video.addEventListener("error", () => {
      const m = $(".player-msg", thumb);
      if (m) m.textContent = "预览加载失败,可直接下载后观看";
    });
    video.play().catch(() => {});
  } catch (e) {
    if (seq !== playSeq) return;
    const m = $(".player-msg", thumb);
    if (m) m.textContent = e.message || "预览准备失败";
  }
}

function closePreview() {
  playSeq++;
  state.playing = false;
  $("video")?.pause();
  if (state.card === "ready") renderReady();
}

/* ---------- 解析记录(仅保存在本机浏览器) ---------- */
const HKEY = "videodl-history";

function loadHistory() {
  try {
    const list = JSON.parse(localStorage.getItem(HKEY) || "[]");
    return Array.isArray(list) ? list : [];
  } catch (e) {
    return [];
  }
}

function saveHistory(v) {
  try {
    const list = loadHistory().filter((x) => x.url !== v.webpage_url);
    list.unshift({ url: v.webpage_url, title: v.title, platform: v.platform, thumb: v.thumbnail || "", at: Date.now() });
    localStorage.setItem(HKEY, JSON.stringify(list.slice(0, 20)));
  } catch (e) {}
}

function renderHistory() {
  const list = loadHistory();
  $("#btn-clear-history").style.visibility = list.length ? "" : "hidden";
  $("#history-list").innerHTML = list.length
    ? list.map((h, i) => `<button type="button" class="h-item" data-i="${i}">
        ${h.thumb ? `<img class="h-thumb" src="${esc(h.thumb)}" alt="" referrerpolicy="no-referrer" loading="lazy" onerror="this.style.visibility='hidden'">` : `<span class="h-thumb"></span>`}
        <span class="h-text"><b>${esc(h.title)}</b><small>${esc(PLATFORM_NAMES[h.platform] || "")} · ${fmtAgo(h.at)}</small></span>
      </button>`).join("")
    : `<div class="h-empty">还没有解析记录<br><small>解析成功的链接会保存在本机浏览器里</small></div>`;
}

/* ---------- 设置:服务地址 + Cookies ---------- */
const NEED_COOKIES = { twitter: ["x.com", "twitter.com"], instagram: ["instagram.com"] };

function renderPlatformChips(st) {
  const domains = (st?.domains || []).map((d) => String(d).toLowerCase());
  const has = (names) => domains.some((d) => names.some((n) => d === n || d === "." + n || d.endsWith("." + n)));
  for (const el of $$("[data-chip]")) {
    const need = NEED_COOKIES[el.dataset.chip];
    if (!need) {
      el.textContent = "可直接解析";
      el.className = "chip";
    } else {
      const ok = has(need);
      el.textContent = ok ? "Cookies 已配置" : "需 Cookies";
      el.className = "chip" + (ok ? "" : " need");
    }
  }
}

async function loadCookiesStatus() {
  const box = $("#cookies-status");
  if (!box) return;
  try {
    const res = await apiFetch("/api/cookies", { cache: "no-store" });
    const st = await res.json();
    if (res.status === 401) throw new Error("口令");
    if (!st.exists) {
      box.innerHTML = `<b>未上传 cookies.txt</b><br>解析需要登录的内容(X、Instagram、年龄限制视频)时会失败`;
    } else {
      box.innerHTML = `<b>cookies 已生效</b> · ${Number(st.entries) || 0} 条 · ${fmtSize(st.size) || "—"} · 更新于 ${esc(st.updated)}<br>包含站点:${st.domains?.length ? esc(st.domains.join("、")) : "未知"}`;
    }
    $("#btn-del-cookies").disabled = !st.exists;
    renderPlatformChips(st);
  } catch (e) {
    box.innerHTML = /口令/.test(e.message)
      ? "需要访问口令:请在上方「访问口令」里填写后保存"
      : `读取 cookies 状态失败,请确认本地服务已启动${API ? `(${esc(API)})` : ""}`;
    renderPlatformChips(null);
  }
}

async function uploadCookies(file) {
  const fd = new FormData();
  fd.append("file", file);
  try {
    const res = await apiFetch("/api/cookies", { method: "POST", body: fd });
    const data = await res.json().catch(() => ({}));
    if (res.status === 401) throw new Error(TOKEN_MESSAGE);
    if (!res.ok) throw new Error(data.detail || data.error || "上传失败");
    toast(data.message || "cookies 已保存", "success");
  } catch (e) {
    toast(e.message, "error");
  }
  loadCookiesStatus();
}

async function deleteCookies() {
  if (!confirm("确定删除已保存的 cookies.txt 吗?")) return;
  try {
    const res = await apiFetch("/api/cookies", { method: "DELETE" });
    if (res.status === 401) throw new Error(TOKEN_MESSAGE);
    if (!res.ok) throw new Error();
    toast("已删除 cookies", "success");
  } catch (e) {
    toast("删除失败,请确认本地服务已启动", "error");
  }
  loadCookiesStatus();
}

function openDialog(id) {
  const d = $(id);
  if (d && !d.open) d.showModal();
}

/* ---------- 事件绑定 ---------- */

$("#search").addEventListener("submit", (e) => {
  e.preventDefault();
  parseUrl($("#url-input").value);
});
$("#url-input").addEventListener("input", updateSrcTag);
$("#url-input").addEventListener("paste", (e) => {
  const text = e.clipboardData?.getData("text");
  const u = extractUrl(text);
  if (u && u !== text.trim()) {
    e.preventDefault();
    $("#url-input").value = u;
    updateSrcTag();
  }
});
$("#btn-paste").addEventListener("click", async () => {
  try {
    const text = await navigator.clipboard.readText();
    if (!text.trim()) return toast("剪贴板是空的");
    const u = extractUrl(text);
    $("#url-input").value = u || text.trim();
    updateSrcTag();
    if (u) parseUrl(u);
    else $("#url-input").focus();
  } catch (e) {
    toast("浏览器不允许读取剪贴板,请在输入框按 Ctrl+V", "error");
    $("#url-input").focus();
  }
});
$("#btn-start").addEventListener("click", (e) => {
  e.preventDefault();
  $("#url-input").focus();
  $("#url-input").scrollIntoView({ behavior: "smooth", block: "center" });
});

// 预览卡片内的事件委托
const pvBody = $("#pv-body");
pvBody.addEventListener("change", (e) => {
  if (e.target.name === "fmt") selectOption(e.target.value);
});
pvBody.addEventListener("click", (e) => {
  const act = e.target.closest("[data-action]")?.dataset.action;
  if (act === "more") {
    state.moreOpen = !state.moreOpen;
    const btn = e.target.closest(".more");
    btn.classList.toggle("open", state.moreOpen);
    btn.firstChild.textContent = moreLabel();
    $("#more-list").classList.toggle("hidden", !state.moreOpen);
  } else if (act === "play") playPreview();
  else if (act === "retry") parseUrl($("#url-input").value);
  else if (act === "settings") {
    openDialog("#settingsDialog");
    loadCookiesStatus();
  } else if (act === "close-player") closePreview();
  else if (act === "focus-input") $("#url-input").focus();
  else if (e.target.closest("#btn-dl")) download();
});
pvBody.addEventListener("keydown", (e) => {
  if ((e.key === "Enter" || e.key === " ") && e.target.dataset.action === "play") {
    e.preventDefault();
    playPreview();
  }
});

// 平台卡片:点击后把输入框引导到对应平台
$("#platform-list").addEventListener("click", (e) => {
  const tile = e.target.closest(".tile");
  if (!tile) return;
  const name = PLATFORM_NAMES[tile.dataset.platform];
  $("#url-input").placeholder = `粘贴 ${name} 视频链接…`;
  $("#url-input").focus();
  $("#url-input").scrollIntoView({ behavior: "smooth", block: "center" });
  toast(tile.dataset.hint);
});

/* ---------- 官网区块:截图画廊 + 滚动入场 ---------- */
const STILL = document.documentElement.classList.contains("still");

// 界面一览:点标签换截图;手机截图按原比例竖向展示,其余铺满舞台
const galleryImg = $("#gallery-img");
$$(".gtab").forEach((tab) => {
  tab.addEventListener("click", () => {
    if (tab.classList.contains("active") || !galleryImg) return;
    $$(".gtab").forEach((t) => {
      t.classList.toggle("active", t === tab);
      t.setAttribute("aria-selected", t === tab ? "true" : "false");
    });
    // 先按目标比例占位,图片加载完再淡入,避免高度跳动
    galleryImg.width = tab.dataset.w || 1280;
    galleryImg.height = tab.dataset.h || 790;
    galleryImg.alt = tab.dataset.alt || "";
    $(".gallery-stage")?.classList.toggle("is-mobile", !!tab.dataset.mobile);
    if (galleryImg.src !== new URL(tab.dataset.img, location.href).href) {
      galleryImg.classList.add("loading");
      galleryImg.src = tab.dataset.img;
    }
  });
});
galleryImg?.addEventListener("load", () => galleryImg.classList.remove("loading"));
// 手机上默认展示手机端截图(桌面截图缩小后看不清);空闲时预载其余截图,切换时即时显示
if (window.matchMedia?.("(max-width: 760px)").matches) $(".gtab[data-mobile]")?.click();
window.addEventListener("load", () => $$(".gtab").forEach((t) => { new Image().src = t.dataset.img; }), { once: true });

// 滚动入场:进入视口后加 .in,只触发一次;截图模式或浏览器不支持时直接显示
const revealEls = $$(".reveal");
if (STILL || !("IntersectionObserver" in window)) {
  revealEls.forEach((el) => el.classList.add("in"));
} else {
  const io = new IntersectionObserver((entries) => {
    for (const en of entries) {
      if (!en.isIntersecting) continue;
      en.target.classList.add("in");
      io.unobserve(en.target);
    }
  }, { rootMargin: "0px 0px -40px 0px" });
  revealEls.forEach((el) => io.observe(el));
}

// 主题
function applyTheme(t) {
  document.documentElement.setAttribute("data-theme", t);
  try { localStorage.setItem("videodl-theme", t); } catch (e) {}
  $("#theme-ic").setAttribute("href", t === "dark" ? "#i-sun" : "#i-moon");
}
$("#btn-theme").addEventListener("click", () => applyTheme(document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark"));
$("#theme-ic").setAttribute("href", document.documentElement.getAttribute("data-theme") === "dark" ? "#i-sun" : "#i-moon");

// 移动端菜单
$("#btn-menu").addEventListener("click", () => $("#mobile-nav").classList.toggle("open"));
$("#mobile-nav").addEventListener("click", () => $("#mobile-nav").classList.remove("open"));

// 对话框:点击遮罩或关闭按钮关闭
$$("dialog").forEach((d) => {
  d.addEventListener("click", (e) => {
    if (e.target === d) d.close();
  });
  $$("[data-close]", d).forEach((b) => b.addEventListener("click", () => d.close()));
});
$("#btn-history").addEventListener("click", () => {
  renderHistory();
  openDialog("#historyDialog");
});
$("#history-list").addEventListener("click", (e) => {
  const item = e.target.closest(".h-item");
  if (!item) return;
  const h = loadHistory()[Number(item.dataset.i)];
  if (!h) return;
  $("#historyDialog").close();
  $("#url-input").value = h.url;
  updateSrcTag();
  parseUrl(h.url);
});
$("#btn-clear-history").addEventListener("click", () => {
  try { localStorage.removeItem(HKEY); } catch (e) {}
  renderHistory();
});
$("#btn-settings").addEventListener("click", () => {
  $("#api-input").value = API;
  $("#token-input").value = TOKEN;
  openDialog("#settingsDialog");
  renderHealth();
  loadCookiesStatus();
});
$("#api-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const v = stripSlash($("#api-input").value);
  if (v && !/^https?:\/\//i.test(v)) return toast("地址需要以 http:// 或 https:// 开头", "error");
  API = v;
  try { localStorage.setItem("videodl-api", v); } catch (e) {}
  health.ok = null;
  renderHealth();
  const ok = await probeHealth();
  toast(ok ? "已连接本地服务" : "连接失败,请确认服务已启动", ok ? "success" : "error");
  loadCookiesStatus();
});
$("#token-form").addEventListener("submit", (e) => {
  e.preventDefault();
  TOKEN = $("#token-input").value.trim();
  try { localStorage.setItem("videodl-token", TOKEN); } catch (e) {}
  toast(TOKEN ? "访问口令已保存" : "已清除访问口令", "success");
  loadCookiesStatus();
});
$("#btn-upload-cookies").addEventListener("click", () => $("#cookies-file").click());
$("#cookies-file").addEventListener("change", (e) => {
  const file = e.target.files?.[0];
  if (file) uploadCookies(file);
  e.target.value = "";
});
$("#btn-del-cookies").addEventListener("click", deleteCookies);

/* ---------- 启动 ---------- */
(async () => {
  renderIdle();
  updateSrcTag();
  await probeHealth();
  loadCookiesStatus();
  // 支持地址栏直接带链接打开:?url=<视频链接> 或 #url=<视频链接>
  let preset = new URLSearchParams(location.search).get("url") || "";
  if (!preset && location.hash.startsWith("#url=")) {
    try { preset = decodeURIComponent(location.hash.slice(5)); } catch (e) {}
  }
  if (preset) {
    $("#url-input").value = extractUrl(preset) || preset;
    updateSrcTag();
    parseUrl($("#url-input").value);
  }
})();
