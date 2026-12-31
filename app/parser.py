"""yt-dlp 解析封装:URL 白名单校验、格式标准化、错误翻译。

CDN 直链有时效性且可能绑定 IP,因此不随解析结果下发;
下载时由 downloader 重新解析拿新鲜地址。
"""
from __future__ import annotations

import asyncio
import re
import shutil
import threading
import time
from urllib.parse import urlparse

import httpx
import yt_dlp
from fastapi import APIRouter
from pydantic import BaseModel

from .cookies import cookies_exists, cookies_path

router = APIRouter()

# 平台白名单(按基域匹配,子域自动放行,如 m.youtube.com / vm.tiktok.com)
ALLOWED_BASES = {
    "youtube.com": "youtube",
    "youtu.be": "youtube",
    "tiktok.com": "tiktok",
    "x.com": "twitter",
    "twitter.com": "twitter",
    "instagram.com": "instagram",
}

PLATFORM_LABELS = {
    "youtube": "YouTube",
    "tiktok": "TikTok",
    "twitter": "X (Twitter)",
    "instagram": "Instagram",
}


class ParseError(Exception):
    """携带面向用户的中文错误信息,由全局异常处理器转为 400 JSON。"""


class ParseRequest(BaseModel):
    url: str


def ffmpeg_path() -> str | None:
    """定位 ffmpeg 可执行文件:先找 PATH,再探测 winget 等常见安装位置。"""
    found = shutil.which("ffmpeg")
    if found:
        return found
    import glob
    import os

    patterns = [
        r"%LOCALAPPDATA%\Microsoft\WinGet\Packages\Gyan.FFmpeg*\ffmpeg-*\bin\ffmpeg.exe",
        r"%ProgramFiles%\ffmpeg\bin\ffmpeg.exe",
        r"%ProgramFiles(x86)%\ffmpeg\bin\ffmpeg.exe",
    ]
    for pattern in patterns:
        hits = glob.glob(os.path.expandvars(pattern))
        if hits:
            return hits[0]
    return None


def ffmpeg_available() -> bool:
    return ffmpeg_path() is not None


def format_kind(f: dict) -> str:
    """direct: http(s) 直链可流式转发;merge: 需 ffmpeg 与音轨合并;remux: HLS 等需 ffmpeg 转封装。

    X(Twitter) 的 HLS 变体不填 acodec(None)但实际含音轨:有 abr 的视为"单文件带声"。
    """
    has_v = f.get("vcodec") not in (None, "none")
    has_a = f.get("acodec") not in ("none",) and (
        f.get("acodec") is not None or (f.get("abr") or 0) > 0
    )
    proto = f.get("protocol") or ""
    if has_v and has_a:
        return "direct" if proto in ("https", "http") else "remux"
    if has_v:
        return "merge"
    return "direct" if proto in ("https", "http") else "remux"


def validate_url(url: str) -> str:
    """校验 URL 是否在支持的平台白名单内;通过则返回平台 key,否则抛 ParseError。"""
    if not url or len(url) > 2048:
        raise ParseError("链接为空或过长")
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        raise ParseError("链接格式无效")
    if parsed.scheme not in ("http", "https"):
        raise ParseError("链接必须以 http:// 或 https:// 开头")
    host = (parsed.hostname or "").lower().rstrip(".")
    labels = host.split(".")
    if len(labels) < 2:
        raise ParseError("仅支持 YouTube / TikTok / X(Twitter) / Instagram 的链接")
    base = ".".join(labels[-2:])
    platform = ALLOWED_BASES.get(base)
    if not platform:
        raise ParseError("仅支持 YouTube / TikTok / X(Twitter) / Instagram 的链接")
    return platform


# 错误关键词 → 用户可懂的提示(顺序即优先级,越具体越靠前)
_ERROR_PATTERNS = [
    ("no impersonate target is available", "TikTok 需要浏览器模拟支持:请重新运行 run.bat(会自动补装依赖),或手动执行 .venv\\Scripts\\pip install -U \"yt-dlp[default]\""),
    ("Unexpected response from webpage request", "平台拒绝了本次访问(风控/地区限制)。建议在本机常用网络环境下运行,或上传该站点的 cookies.txt 后重试。"),
    ("No video could be found in this tweet", "该推文里没有视频,或因未登录而无法读取媒体(可尝试纯文字推文确认)。上传 X (Twitter) 的 cookies.txt 后重试。"),
    ("empty media response", "Instagram 需要登录才能查看该内容。在「设置」中上传 Instagram 的 cookies.txt 后重试。"),
    ("Instagram API is not granting access", "Instagram 需要登录才能查看该内容。在「设置」中上传 Instagram 的 cookies.txt 后重试。"),
    ("Sign in to confirm you", "YouTube 要求验证登录(反机器人风控)。在「设置」中上传 cookies.txt 后重试。"),
    ("Private video", "这是私密视频,需要登录授权。上传对应网站的 cookies.txt 后重试。"),
    ("This video is private", "这是私密视频,需要登录授权。上传对应网站的 cookies.txt 后重试。"),
    ("members-only", "这是会员专属内容,需要登录已订阅该频道的账号 cookies。"),
    ("Join this channel", "这是会员专属内容,需要登录已订阅该频道的账号 cookies。"),
    ("age-restricted", "这是年龄限制内容,需要登录已验证年龄的账号 cookies。"),
    ("confirm your age", "这是年龄限制内容,需要登录已验证年龄的账号 cookies。"),
    ("inappropriate for some users", "这是年龄限制内容,需要登录已验证年龄的账号 cookies。"),
    ("unavailable in your country", "该内容在你所在的地区被限制观看(平台地区限制)。"),
    ("blocked it in your country", "该内容在你所在的地区被限制观看(平台地区限制)。"),
    ("geo", "该内容可能有地区限制,尝试更换网络环境或代理节点。"),
    ("Video unavailable", "视频不可用,可能已被删除或设为私密。"),
    ("is unavailable", "内容不可用,可能已被删除、设为私密或存在地区限制。"),
    ("isn't available", "内容不可用,可能已被删除、设为私密或存在地区限制。"),
    ("login required", "该内容需要登录才能查看。上传对应网站的 cookies.txt 后重试。"),
    ("Please log in", "该内容需要登录才能查看。上传对应网站的 cookies.txt 后重试。"),
    ("Log in to", "该内容需要登录才能查看。上传对应网站的 cookies.txt 后重试。"),
    ("Unsupported URL", "链接格式不被支持,请粘贴具体的视频页面链接(如含视频 ID 的地址)。"),
    ("not a valid URL", "链接格式无效,请检查后重试。"),
    ("Unable to download webpage", "网络连接失败,请检查本机网络(访问境外平台可能需要代理)。"),
    ("Failed to resolve", "域名解析失败,请检查本机网络(访问境外平台可能需要代理)。"),
    ("Network unavailable", "网络连接失败,请检查本机网络。"),
    ("HTTP Error 404", "链接不存在(HTTP 404),请确认视频地址。"),
    ("HTTP Error 403", "访问被拒绝(HTTP 403),可能被风控,请重试;多次失败可尝试更新 yt-dlp。"),
    ("HTTP Error 429", "请求过于频繁,被平台限流,请稍后再试。"),
    ("rate limit", "请求过于频繁,被平台限流,请稍后再试。"),
    ("Too Many Requests", "请求过于频繁,被平台限流,请稍后再试。"),
]


def friendly_error(raw: str) -> str:
    for keyword, message in _ERROR_PATTERNS:
        if keyword.lower() in raw.lower():
            return message
    return "解析失败:可能需要登录、内容已删除、地区限制或平台风控。可尝试在「设置」中上传 cookies.txt 后重试。"


def _ydl_options() -> dict:
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "skip_download": True,
        "socket_timeout": 20,
        "retries": 2,
        "extractor_retries": 1,
        "geo_bypass": True,
    }
    if cookies_exists():
        opts["cookiefile"] = str(cookies_path())
    return opts


def _extract_once(url: str, extra_opts: dict | None = None) -> dict:
    opts = _ydl_options()
    if extra_opts:
        opts.update(extra_opts)
    with yt_dlp.YoutubeDL(opts) as ydl:
        try:
            info = ydl.extract_info(url, download=False)
        except Exception as exc:  # DownloadError 及其他异常统一翻译
            raise ParseError(friendly_error(str(exc))) from exc
    if not info:
        raise ParseError("解析失败:未获取到视频信息")
    # 图集/合集类返回 playlist,取第一个可用条目
    if info.get("_type") == "playlist":
        info = next((e for e in (info.get("entries") or []) if e), None)
        if not info:
            raise ParseError("未找到可下载的内容(图片图集暂不支持)")
    return info


def _has_progressive(info: dict) -> bool:
    return any(
        f.get("vcodec") not in (None, "none") and f.get("acodec") not in (None, "none")
        for f in info.get("formats") or []
    )


_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def resolve_tiktok_short(url: str) -> str:
    """展开 TikTok 分享短链(vt.tiktok.com/xxx、tiktok.com/t/xxx)。

    TikTok 对非浏览器 UA 会把短链重定向到 about 页,导致 yt-dlp 报
    "Unsupported URL";而视频页本身也可能被风控二次跳转到 about。
    因此手动逐跳跟随重定向,一旦出现 /video/ 或 /photo/ 的真实地址立即采用。
    """
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        path = parsed.path or ""
        is_short = host == "vt.tiktok.com" or (
            host in ("www.tiktok.com", "tiktok.com", "m.tiktok.com") and path.startswith("/t/")
        )
        if not is_short:
            return url
        with httpx.Client(follow_redirects=False, timeout=15, headers={"User-Agent": _BROWSER_UA}) as client:
            current = url
            for _ in range(5):
                r = client.get(current)
                loc = r.headers.get("location")
                if r.status_code in (301, 302, 303, 307, 308) and loc:
                    nxt = str(httpx.URL(current).join(loc))
                    if "/video/" in nxt or "/photo/" in nxt:
                        return nxt
                    current = nxt
                    continue
                break
    except Exception:
        return url  # 网络问题交给 yt-dlp 原有流程与报错
    raise ParseError(
        "TikTok 短链已失效或已过期,请在 App 里重新复制分享链接后重试"
    )


def extract_info_raw(url: str, platform: str | None = None) -> dict:
    """同步解析(在 worker 线程中执行),返回 yt-dlp 原始 info dict。"""
    if platform == "tiktok":
        url = resolve_tiktok_short(url)
    info = _extract_once(url)
    # 当前 YouTube 默认客户端只下发仅视频/仅音频流;补充 android 客户端的
    # 渐进式格式(360p 带声音),保证未安装 ffmpeg 时也能下载和预览
    if platform == "youtube" and not _has_progressive(info):
        try:
            alt = _extract_once(url, {"extractor_args": {"youtube": {"player_client": ["android"]}}})
        except Exception:
            alt = None
        if alt and _has_progressive(alt):
            have = {str(f.get("format_id")) for f in info.get("formats") or []}
            extra = [
                {**f, "format_note": f.get("format_note") or "带声音"}
                for f in alt.get("formats") or []
                if f.get("vcodec") not in (None, "none")
                and f.get("acodec") not in (None, "none")
                and str(f.get("format_id")) not in have
            ]
            info["formats"] = (info.get("formats") or []) + extra
    return info


def _quality_label(f: dict) -> str:
    if f["video"]:
        if f["height"]:
            base = f"{f['height']}p"
        elif f.get("tbr"):
            base = f"≈{round(f['tbr'])}kbps"
        else:
            base = "视频"
        if f.get("fps") and f["fps"] > 30:
            base += f" {f['fps']}fps"
        return base
    if f.get("abr"):
        return f"{round(f['abr'])} kbps"
    if f.get("tbr"):
        return f"{round(f['tbr'])} kbps"
    return "音频"


def _prefer(new: dict, old: dict) -> bool:
    """同组格式里更值得保留的一个:原声优先于响度均衡(DRC),其次体积更大(码率更高)。"""
    if new["drc"] != old["drc"]:
        return old["drc"]
    return (new["filesize"] or 0) > (old["filesize"] or 0)


def normalize(info: dict, platform: str, url: str) -> dict:
    """把 yt-dlp info 标准化为前端需要的结构。"""
    fmts: list[dict] = []
    for f in info.get("formats") or []:
        ext = (f.get("ext") or "").lower()
        vcodec = f.get("vcodec")
        acodec = f.get("acodec")
        has_v = bool(vcodec and vcodec != "none")
        # X(Twitter)等的 HLS 变体不填 acodec(None):有视频就视为含音轨,否则会被误判"无音轨"
        has_a = bool(
            (acodec and acodec != "none")
            or (not has_v and (f.get("abr") or 0) > 0)          # abr>0 的短格式是音频
            or (has_v and acodec is None and (f.get("protocol") or "").startswith("m3u8"))
            or (has_v and acodec is None and (f.get("protocol") or "") in ("https", "http"))
        )
        if not has_v and not has_a:
            continue
        proto = f.get("protocol") or ""
        # 过滤 storyboard 预览图 / mhtml / DASH manifest 等不可直接下载的类型
        if ext == "mhtml" or proto == "mhtml" or f.get("format_note") == "storyboard":
            continue
        if proto not in ("https", "http", "m3u8_native", "m3u8", "m3u8_url") and "m3u8" not in proto:
            continue
        fmts.append({
            "id": str(f.get("format_id")),
            "ext": ext or "bin",
            "protocol": proto,
            "height": f.get("height"),
            "width": f.get("width"),
            "fps": int(f["fps"]) if f.get("fps") else None,
            "abr": round(f["abr"], 1) if f.get("abr") else None,
            "tbr": round(f["tbr"], 1) if f.get("tbr") else None,
            "filesize": f.get("filesize") or f.get("filesize_approx"),
            "video": has_v,
            "audio": has_a,
            "kind": format_kind(f),
            # 响度均衡(DRC)变体:同码率下默认让位给原声音轨
            "drc": str(f.get("format_id")).endswith("-drc") or "drc" in (f.get("format_note") or "").lower(),
            "note": f.get("format_note") or "",
        })

    # 去重:同画质+同扩展名保留体积更大的一个;HLS 视频变体按画质去重,
    # X 的 https 变体(无编码信息)与对应 HLS 变体视为同类
    seen: dict[tuple, dict] = {}
    for f in fmts:
        if f["video"]:
            key = ("v", f["height"], f["ext"], f["fps"])
        elif f["audio"]:
            key = ("a", round(f["abr"] or f["tbr"] or 0), f["ext"])
        else:
            key = ("x", f["height"], f["ext"])
        old = seen.get(key)
        if old is None or _prefer(new=f, old=old):
            seen[key] = f
    fmts = list(seen.values())

    def group_rank(f: dict) -> int:
        if f["video"] and f["audio"]:
            return 0  # 渐进式(带声音)
        if f["video"]:
            return 1  # 仅视频流(需合并)
        return 2      # 纯音频

    fmts.sort(key=lambda f: (group_rank(f), -(f["height"] or 0), -(f["abr"] or f["tbr"] or 0)))
    for f in fmts:
        f["quality"] = _quality_label(f)
        f["group"] = ("progressive", "video_only", "audio")[group_rank(f)]

    if not fmts:
        raise ParseError("未找到可下载的视频格式(可能是图片图集或不支持的内容类型)")

    preview = next((f["id"] for f in fmts if f["video"] and f["audio"] and f["ext"] == "mp4" and f["height"]), None)

    # 画面尺寸:优先取视频级信息,否则取面积最大的视频格式(用于前端按竖屏/横屏排封面)
    w, h = info.get("width"), info.get("height")
    if not (w and h):
        sized = [f for f in fmts if f["video"] and f.get("width") and f.get("height")]
        if sized:
            best = max(sized, key=lambda f: f["width"] * f["height"])
            w, h = best["width"], best["height"]

    return {
        "platform": platform,
        "platform_label": PLATFORM_LABELS[platform],
        "id": str(info.get("id") or ""),
        "title": info.get("title") or "未知标题",
        "uploader": info.get("uploader") or info.get("channel") or info.get("uploader_id") or "",
        "duration": info.get("duration"),
        "width": w,
        "height": h,
        "aspect": round(w / h, 4) if (w and h) else None,
        "thumbnail": info.get("thumbnail"),
        "webpage_url": info.get("webpage_url") or url,
        "is_live": bool(info.get("is_live")),
        "formats": fmts,
        "preview_id": preview,
        "ffmpeg": ffmpeg_available(),
    }


# ---------- 解析结果缓存 ----------
# 同一链接短期内重复下载时跳过重新解析(CDN 链接几小时内有效,取保守 TTL)
_CACHE: dict[tuple[str, str], tuple[dict, float]] = {}
_CACHE_LOCK = threading.Lock()
_CACHE_TTL = 600
_CACHE_MAX = 20


def extract_info_cached(url: str, platform: str) -> dict:
    key = (url, platform)
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if hit and time.monotonic() - hit[1] < _CACHE_TTL:
            return hit[0]
    info = extract_info_raw(url, platform)
    with _CACHE_LOCK:
        _CACHE[key] = (info, time.monotonic())
        while len(_CACHE) > _CACHE_MAX:
            _CACHE.pop(next(iter(_CACHE)))
    return info


@router.post("/api/parse")
async def parse(payload: ParseRequest):
    url = (payload.url or "").strip()
    platform = validate_url(url)
    info = await asyncio.to_thread(extract_info_cached, url, platform)
    return {"ok": True, "video": normalize(info, platform, url)}
