/* 视频解析下载器 - 前端逻辑 */
"use strict";

const $ = (s) => document.querySelector(s);

const state = { video: null };

const GROUP_TITLES = {
  progressive: "视频 · 带声音(可直接下载)",
  video_only: "视频 · 高清流(下载时自动合并音轨,需 ffmpeg)",
  audio: "音频",
};

/* ---------- 工具 ---------- */

function esc(s) {
  const d = document.createElement("div");
  d.textContent = String(s ?? "");
  return d.innerHTML;
}

function toast(msg, type = "") {
  const el = $("#toast");
  el.textContent = msg;
  el.className = `toast ${type}`;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => el.classList.add("hidden"), 3200);
}

function fmtSize(bytes) {
  if (!bytes || bytes <= 0) return "未知大小";
  const units = ["B", "KB", "MB", "GB"];
  let i = 0, v = bytes;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return `${v.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
}

function fmtDuration(sec) {
  if (!sec && sec !== 0) return "";
  sec = Math.round(sec);
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = sec % 60;
  return h > 0
    ? `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`
    : `${m}:${String(s).padStart(2, "0")}`;
}

function dlUrl(fmt, inline = false) {
  const params = new URLSearchParams({ url: state.video.webpage_url, fmt });
  if (inline) params.set("inline", "true");
  return `/api/download?${params.toString()}`;
}

/* ---------- 解析 ---------- */

function setLoading(on) {
  const btn = $("#btn-parse");
  btn.disabled = on;
  btn.querySelector(".btn-text").textContent = on ? "解析中…" : "解析";
  btn.querySelector(".spinner").classList.toggle("hidden", !on);
  document.body.classList.toggle("parsing", on);
}

function showError(msg) {
  const el = $("#quick-err");
  el.innerHTML = esc(msg);
  el.classList.remove("hidden");
  $("#result").classList.add("hidden");
  $("#result").innerHTML = "";
}

async function parseUrl() {
  const url = $("#url-input").value.trim();
  if (!url) { toast("请先粘贴视频链接", "error"); return; }
  setLoading(true);
  $("#quick-err").classList.add("hidden");
  try {
    const res = await fetch("/api/parse", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || !data.ok) throw new Error(data.error || `解析失败(HTTP ${res.status})`);
    render(data.video);
  } catch (e) {
    showError(e.message);
  } finally {
    setLoading(false);
  }
}

/* ---------- 渲染 ---------- */

function render(v) {
  state.video = v;
  const result = $("#result");
  result.classList.remove("hidden");
  result.innerHTML = `
    <div class="video-card">
      <div class="cover">
        ${v.thumbnail ? `<img src="${esc(v.thumbnail)}" alt="封面" referrerpolicy="no-referrer" onerror="this.style.display='none'">` : ""}
        <span class="badge ${esc(v.platform)}">${esc(v.platform_label)}</span>
        ${v.is_live
          ? `<span class="live">● 直播中</span>`
          : (v.duration ? `<span class="dur">${fmtDuration(v.duration)}</span>` : "")}
      </div>
      <div class="meta">
        <h2>${esc(v.title)}</h2>
        <p class="author">${v.uploader ? esc(v.uploader) + " · " : ""}${v.formats.length} 个可用格式${v.ffmpeg ? "" : " · 未检测到 ffmpeg,高清合并不可用"}</p>
        <div id="preview-wrap"></div>
        <div id="fmt-groups"></div>
      </div>
    </div>`;

  const groups = { progressive: [], video_only: [], audio: [] };
  for (const f of v.formats) groups[f.group]?.push(f);

  const wrap = $("#fmt-groups");
  for (const key of ["progressive", "video_only", "audio"]) {
    const list = groups[key];
    if (!list.length) continue;
    const section = document.createElement("div");
    section.className = "fmt-group";
    section.innerHTML = `
      <h3>${GROUP_TITLES[key]}
        <span class="count">${list.length}</span>
        ${key === "video_only" && !v.ffmpeg ? `<span class="tag warn">需安装 ffmpeg</span>` : ""}
      </h3>`;
    for (const f of list) section.appendChild(fmtRow(f, key));
    wrap.appendChild(section);
  }
}

function fmtRow(f, groupKey) {
  const row = document.createElement("div");
  const disabled = groupKey !== "progressive" && groupKey !== "audio" && !state.video.ffmpeg;
  row.className = "fmt-row" + (disabled ? " disabled" : "");
  row.title = disabled ? "服务器未安装 ffmpeg:可运行 winget install ffmpeg 后重启服务" : "";

  const tags = [`<span class="tag">${esc(f.ext.toUpperCase())}</span>`];
  if (f.note && !/^(hls|http|dash|\d+p)/i.test(f.note) && f.note !== f.quality)
    tags.push(`<span class="tag dim">${esc(f.note)}</span>`);
  if (groupKey === "audio") tags.push(`<span class="tag audio">纯音频</span>`);
  if (groupKey === "video_only") tags.push(`<span class="tag warn">需合并</span>`);

  const size = groupKey === "video_only"
    ? (f.filesize ? fmtSize(f.filesize) + " (合并后更大)" : "合并后以实际为准")
    : fmtSize(f.filesize);

  const previewBtn = (f.video && f.audio && f.ext === "mp4")
    ? `<button class="mini ghost" data-pv="${esc(dlUrl(f.id, true))}">预览</button>` : "";

  row.innerHTML = `
    <span class="q">${esc(f.quality)}</span>
    ${tags.join("")}
    <span class="size">${size}</span>
    <div class="actions">
      ${previewBtn}
      <button class="mini primary" data-dl="${esc(dlUrl(f.id))}" ${groupKey === "video_only" ? 'data-dl-msg="高清视频准备中:服务端正在并行拉取并合并音轨,完成后浏览器会自动开始下载,请勿重复点击"' : ""}>下载</button>
    </div>`;
  return row;
}

/* ---------- 下载 / 预览 ---------- */

function triggerDownload(url, msg) {
  const a = document.createElement("a");
  a.href = url;
  document.body.appendChild(a);
  a.click();
  a.remove();
  toast(msg || "已开始下载,请留意浏览器下载栏");
}

function doPreview(url) {
  const wrap = $("#preview-wrap");
  if (!wrap) return;
  wrap.innerHTML = "";
  const video = document.createElement("video");
  video.controls = true;
  video.autoplay = true;
  video.preload = "metadata";
  video.src = url;
  wrap.appendChild(video);
  wrap.scrollIntoView({ behavior: "smooth", block: "center" });
}

/* ---------- 设置抽屉( cookies) ---------- */

async function loadCookiesStatus() {
  const box = $("#cookies-status");
  try {
    const res = await fetch("/api/cookies");
    const st = await res.json();
    if (!st.exists) {
      box.innerHTML = `<span class="st-none">⚪ 未上传 cookies —— 解析需要登录的内容时会失败</span>`;
      return;
    }
    box.innerHTML = `
      <span class="st-ok">🟢 cookies 已生效</span><br>
      条目数:<b>${st.entries}</b> · 大小:${fmtSize(st.size)} · 更新时间:${esc(st.updated)}<br>
      <span class="domains">包含站点:${st.domains.length ? st.domains.map(esc).join("、") : "未知"}</span>`;
  } catch {
    box.textContent = "读取 cookies 状态失败";
  }
}

async function uploadCookies(file) {
  const fd = new FormData();
  fd.append("file", file);
  try {
    const res = await fetch("/api/cookies", { method: "POST", body: fd });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || "上传失败");
    toast(data.message || "cookies 已保存", "success");
  } catch (e) {
    toast(e.message, "error");
  }
  loadCookiesStatus();
}

async function deleteCookies() {
  try {
    await fetch("/api/cookies", { method: "DELETE" });
    toast("已删除 cookies", "success");
  } catch {
    toast("删除失败", "error");
  }
  loadCookiesStatus();
}

/* ---------- 事件绑定 ---------- */

$("#btn-parse").addEventListener("click", parseUrl);
$("#url-input").addEventListener("keydown", (e) => { if (e.key === "Enter") parseUrl(); });

// 结果区事件委托:下载 / 预览
$("#result").addEventListener("click", (e) => {
  const dl = e.target.closest("[data-dl]");
  const pv = e.target.closest("[data-pv]");
  if (dl) triggerDownload(dl.dataset.dl, dl.dataset.dlMsg);
  if (pv) doPreview(pv.dataset.pv);
});

// 设置抽屉
const overlay = $("#settings-overlay");
$("#btn-settings").addEventListener("click", () => { overlay.classList.remove("hidden"); loadCookiesStatus(); });
$("#btn-close-settings").addEventListener("click", () => overlay.classList.add("hidden"));
overlay.addEventListener("click", (e) => { if (e.target === overlay) overlay.classList.add("hidden"); });

$("#cookies-file").addEventListener("change", (e) => {
  const file = e.target.files?.[0];
  if (file) uploadCookies(file);
  e.target.value = "";
});
$("#btn-del-cookies").addEventListener("click", deleteCookies);
