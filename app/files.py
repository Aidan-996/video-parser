# VideoDL - 多平台视频解析下载器
# Copyright (c) 2027 Aidan-996. 以 MIT 许可证发布,详见仓库根目录的 LICENSE。

"""文件名与下载响应头的公共工具(解析层与下载层共用)。"""
from __future__ import annotations

import re
import urllib.parse

MIME = {
    "mp4": "video/mp4",
    "webm": "video/webm",
    "m4a": "audio/mp4",
    "mp3": "audio/mpeg",
    "ogg": "audio/ogg",
    "opus": "audio/ogg",
}


def mime_for(ext: str) -> str:
    return MIME.get((ext or "").lower(), "application/octet-stream")


def safe_name(title: str, suffix: str) -> str:
    """把标题清洗成跨平台安全的文件名。"""
    name = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", title or "").strip()
    name = re.sub(r"\s+", " ", name)[:120].strip() or "video"
    return name + suffix


def content_disposition(name: str, inline: bool) -> str:
    """attachment 触发下载、inline 允许浏览器内播放;同时给 ASCII 回退名与 UTF-8 名。"""
    disp = "inline" if inline else "attachment"
    ascii_fallback = name.encode("ascii", "ignore").decode().strip().replace('"', "") or "video"
    return f'{disp}; filename="{ascii_fallback}"; filename*=UTF-8\'\'{urllib.parse.quote(name)}'


def filename_for(fmt: dict, title: str) -> str:
    """按格式信息生成下载文件名:标题.分辨率.ext / 标题.码率.ext。"""
    ext = (fmt.get("ext") or "bin").lower()
    if fmt.get("height"):
        return safe_name(title, f".{fmt['height']}p.{ext}")
    if fmt.get("abr"):
        return safe_name(title, f".{round(fmt['abr'])}kbps.{ext}")
    return safe_name(title, f".{ext}")
