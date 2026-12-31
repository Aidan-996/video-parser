# VideoDL - 多平台视频解析下载器
# Copyright (c) 2027 Aidan-996. 以 MIT 许可证发布,详见仓库根目录的 LICENSE。

"""yt-dlp 解析层:调用 yt-dlp 取信息、把报错翻译成用户可懂的提示、做短期缓存。

CDN 直链有时效性且可能绑定 IP,因此不随解析结果下发;下载时重新解析拿新鲜地址。
"""
from __future__ import annotations

import asyncio
import threading
import time

import yt_dlp

from . import config
from .errors import ParseError
from .platform import resolve_tiktok_short

# 错误关键词 → 用户可懂的提示(顺序即优先级,越具体越靠前)
ERROR_PATTERNS = [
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

DEFAULT_ERROR = "解析失败:可能需要登录、内容已删除、地区限制或平台风控。可尝试在「设置」中上传 cookies.txt 后重试。"


def friendly_error(raw: str) -> str:
    low = raw.lower()
    for keyword, message in ERROR_PATTERNS:
        if keyword.lower() in low:
            return message
    return DEFAULT_ERROR


def ydl_options() -> dict:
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
    cookie = config.cookies_file()
    if cookie:
        opts["cookiefile"] = str(cookie)
    return opts


def extract_once(url: str, extra_opts: dict | None = None) -> dict:
    """同步执行一次解析,返回 yt-dlp 的原始 info(dict);失败翻译成 ParseError。"""
    opts = ydl_options()
    if extra_opts:
        opts.update(extra_opts)
    with yt_dlp.YoutubeDL(opts) as ydl:
        try:
            info = ydl.extract_info(url, download=False)
        except Exception as exc:  # DownloadError 及其他异常统一翻译
            raise ParseError(friendly_error(str(exc))) from exc
    if not info:
        raise ParseError("解析失败:未获取到视频信息")
    # 图集 / 合集类返回 playlist,取第一个可用条目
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


def extract_info_raw(url: str, platform: str | None = None) -> dict:
    """同步解析(在 worker 线程中执行),按平台做必要的补充处理。"""
    if platform == "tiktok":
        url = resolve_tiktok_short(url)
    info = extract_once(url)
    # 当前 YouTube 默认客户端只下发仅视频 / 仅音频流;补充 android 客户端的
    # 渐进式格式(360p 带声音),保证未安装 ffmpeg 时也能下载和预览
    if platform == "youtube" and not _has_progressive(info):
        try:
            alt = extract_once(url, {"extractor_args": {"youtube": {"player_client": ["android"]}}})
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


# ---------- 解析结果缓存 ----------
_CACHE: dict[tuple[str, str], tuple[dict, float]] = {}
_CACHE_LOCK = threading.Lock()


def extract_info_cached(url: str, platform: str) -> dict:
    """同一链接在 CACHE_TTL 内直接复用上次的解析结果。"""
    key = (url, platform)
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if hit and time.monotonic() - hit[1] < config.CACHE_TTL:
            return hit[0]
    info = extract_info_raw(url, platform)
    with _CACHE_LOCK:
        _CACHE[key] = (info, time.monotonic())
        while len(_CACHE) > config.CACHE_MAX:
            _CACHE.pop(next(iter(_CACHE)))
    return info
