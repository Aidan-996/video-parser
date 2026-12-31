# VideoDL - 多平台视频解析下载器
# Copyright (c) 2027 Aidan-996. 以 MIT 许可证发布,详见仓库根目录的 LICENSE。

"""平台识别:链接白名单校验与分享短链展开。"""
from __future__ import annotations

from urllib.parse import urlparse

import httpx

from .errors import ParseError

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

UNSUPPORTED_MESSAGE = "仅支持 YouTube / TikTok / X(Twitter) / Instagram 的链接"

# 展开短链时用浏览器 UA:平台对非浏览器 UA 可能把短链重定向到落地页
_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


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
        raise ParseError(UNSUPPORTED_MESSAGE)
    platform = ALLOWED_BASES.get(".".join(labels[-2:]))
    if not platform:
        raise ParseError(UNSUPPORTED_MESSAGE)
    return platform


def is_tiktok_short(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return host == "vt.tiktok.com" or (
        host in ("www.tiktok.com", "tiktok.com", "m.tiktok.com") and (parsed.path or "").startswith("/t/")
    )


def resolve_tiktok_short(url: str) -> str:
    """展开 TikTok 分享短链(vt.tiktok.com/xxx、tiktok.com/t/xxx)。

    TikTok 对非浏览器 UA 会把短链重定向到 about 页,导致 yt-dlp 报
    "Unsupported URL";而视频页本身也可能被风控二次跳转到 about。
    因此手动逐跳跟随重定向,一旦出现 /video/ 或 /photo/ 的真实地址立即采用。
    """
    if not is_tiktok_short(url):
        return url
    try:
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
    raise ParseError("TikTok 短链已失效或已过期,请在 App 里重新复制分享链接后重试")
