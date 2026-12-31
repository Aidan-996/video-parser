# VideoDL - 多平台视频解析下载器
# Copyright (c) 2027 Aidan-996. 以 MIT 许可证发布,详见仓库根目录的 LICENSE。

"""下载相关路由。

两种取文件的方式:
- GET  /api/download          一步式:直接把文件流给浏览器(直链转发或 ffmpeg 管道)
- POST /api/prepare           两步式第一步:需要 ffmpeg 的格式先在这里处理好,返回 href
- GET  /api/file/{job_id}     两步式第二步:取走处理好的文件(支持 Range,可内联预览)
"""
from __future__ import annotations

import asyncio
import urllib.parse

from fastapi import APIRouter, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from ..engine import extract_info_cached
from ..errors import DownloadError
from ..files import filename_for, safe_name
from ..formats import format_kind
from ..platform import validate_url
from .http import direct_stream, parallel_stream
from .merge import (
    ffmpeg_stream,
    mp3_source,
    mp3_stream,
    pick_audio,
    staged_merge,
    staged_mp3,
    staged_remux,
)
from .staging import StagedFile, lookup, purge_jobs, register

router = APIRouter()

MP3_FMT = "mp3"  # 约定的虚拟格式 ID:由服务端把最佳音轨转码为 MP3


def find_format(info: dict, fmt_id: str) -> dict:
    for f in info.get("formats") or []:
        if str(f.get("format_id")) == str(fmt_id):
            return f
    raise DownloadError("所选格式不存在或已失效,请重新解析后再下载")


def download_href(url: str, fmt: str) -> str:
    return "/api/download?" + urllib.parse.urlencode({"url": url, "fmt": fmt})


async def resolve(url: str, platform: str) -> dict:
    """下载前重新解析拿新鲜的 CDN 地址(带缓存,同一链接短期内不会重复请求平台)。"""
    return await asyncio.to_thread(extract_info_cached, url, platform)


async def stage(request: Request, info: dict, video_fmt: dict, kind: str, title: str) -> StagedFile | None:
    """需要 ffmpeg 的格式(merge / remux)提前落盘;无法落盘时返回 None。

    X 的 HLS 是「变体播放列表」,需要 ffmpeg 按码率挑子流;2160p 及以下优先走磁盘分阶段转封装,更快更稳。
    """
    out_ext = "webm" if (video_fmt.get("ext") or "").lower() == "webm" else "mp4"
    if kind == "merge":
        prefer = ("m4a", "aac") if out_ext == "mp4" else ("webm", "opus")
        audio = pick_audio(info, prefer)
        if not audio:
            raise DownloadError("找不到可合并的音轨,请重新解析后重试")
        return await staged_merge(request, video_fmt, audio, title)
    if video_fmt.get("height") and video_fmt["height"] <= 2160:
        name = safe_name(title, f".{video_fmt['height']}p.{out_ext}")
        return await staged_remux(request, video_fmt, name)
    return None


async def stream_fallback(info: dict, video_fmt: dict, kind: str, title: str, inline: bool) -> StreamingResponse:
    """无法落盘时的回退:ffmpeg 边拉边处理,经管道流式输出(较慢但可用)。"""
    out_ext = "webm" if (video_fmt.get("ext") or "").lower() == "webm" else "mp4"
    if kind == "merge":
        prefer = ("m4a", "aac") if out_ext == "mp4" else ("webm", "opus")
        audio = pick_audio(info, prefer)
        if not audio:
            raise DownloadError("找不到可合并的音轨,请重新解析后重试")
        name = safe_name(title, f".{video_fmt.get('height') or 0}p.{out_ext}")
        return await ffmpeg_stream(video_fmt, audio, name, inline)
    name = safe_name(title, f".{video_fmt.get('height') or 0}p.{out_ext}" if video_fmt.get("height") else f".{out_ext}")
    return await ffmpeg_stream(video_fmt, None, name, inline)


@router.get("/api/download")
async def download(
    request: Request,
    url: str = Query(..., description="视频页面地址"),
    fmt: str = Query(..., description="格式 ID(来自 /api/parse),或 mp3 表示转码为 MP3"),
    inline: bool = Query(False, description="true 时内联播放,默认弹下载框"),
):
    platform = validate_url(url)  # 复用白名单,防止被当开放代理用
    info = await resolve(url, platform)
    title = info.get("title") or "video"

    if fmt == MP3_FMT:
        audio = mp3_source(info)
        staged = await staged_mp3(request, audio, title)
        if staged is not None:
            return staged.response(inline, cleanup=True)
        return await mp3_stream(audio, safe_name(title, ".mp3"), inline)

    fmt_info = find_format(info, fmt)
    kind = format_kind(fmt_info)

    if kind == "direct":
        filename = filename_for(fmt_info, title)
        # 无 Range 的完整下载走并行分块;断点续传 / 内联预览仍走单连接透传
        if not request.headers.get("range"):
            resp = await parallel_stream(fmt_info, filename, inline)
            if resp is not None:
                return resp
        return await direct_stream(fmt_info, request, filename, inline)

    staged = await stage(request, info, fmt_info, kind, title)
    if staged is not None:
        return staged.response(inline, cleanup=True)
    return await stream_fallback(info, fmt_info, kind, title, inline)


class PrepareRequest(BaseModel):
    url: str
    fmt: str


@router.post("/api/prepare")
async def prepare(request: Request, payload: PrepareRequest):
    """两步式下载的第一步:需要 ffmpeg 处理的格式先在这里准备好。

    浏览器拿到 ready 后再访问 href。这样页面上能显示真实的"准备中"状态,
    且预览时的多次 Range 请求都命中同一个成品文件,不必重复合并。
    """
    url = (payload.url or "").strip()
    platform = validate_url(url)
    info = await resolve(url, platform)
    title = info.get("title") or "video"

    if payload.fmt == MP3_FMT:
        staged = await staged_mp3(request, mp3_source(info), title)
    else:
        fmt_info = find_format(info, payload.fmt)
        kind = format_kind(fmt_info)
        staged = await stage(request, info, fmt_info, kind, title) if kind != "direct" else None

    purge_jobs()
    if staged is None:
        return {"ready": True, "staged": False, "href": download_href(url, payload.fmt)}
    return {
        "ready": True,
        "staged": True,
        "href": f"/api/file/{register(staged)}",
        "size": staged.path.stat().st_size,
        "filename": staged.filename,
    }


@router.get("/api/file/{job_id}")
async def fetch_file(job_id: str, inline: bool = Query(False, description="true 时内联播放")):
    """两步式下载的第二步:取走已准备好的文件。

    不在这里删除:在线预览会对同一文件发多次 Range 请求,预览后用户可能还会下载,
    文件由后台任务在 JOB_TTL 无访问后统一清理。
    """
    return lookup(job_id).file.response(inline)
