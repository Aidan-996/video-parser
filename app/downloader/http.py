# VideoDL - 多平台视频解析下载器
# Copyright (c) 2027 Aidan-996. 以 MIT 许可证发布,详见仓库根目录的 LICENSE。

"""HTTP 拉取层:多连接并行分块下载、直链流式转发(Range 透传)。

复用 yt-dlp 格式自带的 http_headers(User-Agent / Referer / Cookie),避免被 CDN 风控拒绝。
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
from fastapi import Request
from fastapi.responses import StreamingResponse

from .. import config
from ..errors import Cancelled, DownloadError
from ..files import content_disposition, mime_for


class RangeUnsupported(Exception):
    """CDN 不支持 Range 请求,回退单连接。"""


def new_client(read_timeout: float = 60) -> httpx.AsyncClient:
    return httpx.AsyncClient(follow_redirects=True, timeout=httpx.Timeout(20, read=read_timeout))


def fmt_size(fmt: dict) -> int | None:
    size = fmt.get("filesize") or fmt.get("filesize_approx")
    return int(size) if size else None


async def probe_size(client: httpx.AsyncClient, fmt: dict, url: str, headers: dict) -> int | None:
    """拿到精确文件大小:优先 format 自带 filesize,否则 Range 0-0 探测。"""
    size = fmt_size(fmt)
    if size:
        return size
    try:
        async with client.stream("GET", url, headers={**headers, "Range": "bytes=0-0"}) as r:
            cr = r.headers.get("content-range") or ""
            if r.status_code == 206 and "/" in cr:
                total = cr.rsplit("/", 1)[1].strip()
                if total.isdigit():
                    return int(total)
    except httpx.HTTPError:
        return None
    return None


def _segments(size: int) -> list[tuple[int, int, int, bool]]:
    """把文件切成 (序号, 起始, 结束, 是否末段);中间段必须足额,末段允许偏短。"""
    total = (size + config.SEGMENT - 1) // config.SEGMENT
    return [
        (i, i * config.SEGMENT, min((i + 1) * config.SEGMENT, size) - 1, i == total - 1)
        for i in range(total)
    ]


async def fetch_segment(
    client: httpx.AsyncClient,
    url: str,
    headers: dict,
    start: int,
    end: int,
    idx: int,
    is_last: bool = False,
) -> bytes:
    expected = end - start + 1
    last: Exception | None = None
    for attempt in range(config.RETRIES):
        try:
            async with client.stream("GET", url, headers={**headers, "Range": f"bytes={start}-{end}"}) as r:
                if r.status_code != 206:
                    raise RangeUnsupported(f"HTTP {r.status_code}")
                buf = bytearray()
                async for chunk in r.aiter_bytes(512 * 1024):
                    buf += chunk
                # 末段允许 CDN 少给一点(声明大小与实际略有出入的已知怪癖)
                if len(buf) != expected and not (is_last and 0 < len(buf) <= expected):
                    raise httpx.HTTPError(f"short read ({len(buf)}/{expected})")
                return bytes(buf)
        except RangeUnsupported:
            raise
        except httpx.HTTPError as exc:
            last = exc
            await asyncio.sleep(0.5 * (attempt + 1))
    raise DownloadError(f"分块下载失败(第 {idx} 段):{last}")


class _Window:
    """最多 WINDOW 个分段同时在途的调度器:按序请求,谁先完成不影响写入顺序。"""

    def __init__(self, client: httpx.AsyncClient, url: str, headers: dict, segs, start: int = 0):
        self.client, self.url, self.headers, self.segs = client, url, headers, segs
        self.scheduled = start
        self.pending: dict[int, asyncio.Task] = {}

    def schedule(self):
        while self.scheduled < len(self.segs) and len(self.pending) < config.WINDOW:
            i, start, end, is_last = self.segs[self.scheduled]
            self.pending[i] = asyncio.create_task(
                fetch_segment(self.client, self.url, self.headers, start, end, i, is_last=is_last)
            )
            self.scheduled += 1

    def cancel_all(self):
        for task in self.pending.values():
            task.cancel()
        self.pending.clear()


async def download_to_file(
    client: httpx.AsyncClient,
    url: str,
    headers: dict,
    dest: Path,
    size: int,
    request: Request,
) -> None:
    """并行分段拉取,按序写入本地文件(供 ffmpeg 本地处理)。"""
    segs = _segments(size)
    win = _Window(client, url, headers, segs)
    try:
        with open(dest, "wb") as f:
            win.schedule()
            for idx, *_ in segs:
                if idx and idx % 4 == 0 and await request.is_disconnected():
                    raise Cancelled("下载已被浏览器取消")
                data = await win.pending.pop(idx)
                win.schedule()
                await asyncio.to_thread(f.write, data)
    finally:
        win.cancel_all()


async def parallel_stream(fmt: dict, filename: str, inline: bool) -> StreamingResponse | None:
    """并行分块流式下载:多连接在途、按序回传。

    返回 None 表示该 CDN 不满足并行条件(无大小 / 不支持 Range / 首段失败),调用方回退单连接。
    """
    url = fmt["url"]
    headers = dict(fmt.get("http_headers") or {})
    client = new_client()
    handed_over = False  # 响应建立后由生成器负责关闭 client
    try:
        size = await probe_size(client, fmt, url, headers)
        if not size or size <= config.PARALLEL_MIN_SIZE:
            return None
        segs = _segments(size)

        # 先取第一段,确认 CDN 支持 Range(失败可安全回退,尚未发出响应头)
        _, s0, e0, last0 = segs[0]
        seg0 = await fetch_segment(client, url, headers, s0, e0, 0, is_last=last0)
        win = _Window(client, url, headers, segs, start=1)

        async def gen():
            try:
                yield seg0
                for idx, *_ in segs[1:]:
                    data = await win.pending.pop(idx)
                    win.schedule()
                    yield data
            finally:
                win.cancel_all()
                await client.aclose()

        win.schedule()
        handed_over = True
        return StreamingResponse(gen(), headers={
            "Content-Type": mime_for(fmt.get("ext") or ""),
            "Content-Disposition": content_disposition(filename, inline),
            # 末段实际字节数可能与声明大小略有出入,不设 Content-Length 以免浏览器判定文件损坏
            "Accept-Ranges": "none",
            "Cache-Control": "no-store",
        })
    except (RangeUnsupported, httpx.HTTPError, DownloadError):
        return None
    finally:
        if not handed_over:
            await client.aclose()


async def direct_stream(fmt: dict, request: Request, filename: str, inline: bool) -> StreamingResponse:
    """渐进式 / 纯音频直链:流式转发并透传 Range,支持断点续传与进度条。"""
    headers = dict(fmt.get("http_headers") or {})
    client_range = request.headers.get("range")
    if client_range:
        headers["Range"] = client_range

    client = new_client(read_timeout=120)
    try:
        upstream = await client.send(client.build_request("GET", fmt["url"], headers=headers), stream=True)
    except httpx.HTTPError as exc:
        await client.aclose()
        raise DownloadError(f"连接视频 CDN 失败:{exc.__class__.__name__}") from exc

    if upstream.status_code >= 400:
        await upstream.aclose()
        await client.aclose()
        if upstream.status_code == 403:
            # 链接过期,或平台对短时间内反复下载同一视频的 IP 做了限流
            raise DownloadError("视频 CDN 拒绝了请求(403)。请重新解析后再试;若仍失败,多半是平台限流,过几分钟再下载,或在「设置」里上传 cookies.txt")
        raise DownloadError(f"CDN 返回 {upstream.status_code},链接可能已过期,请重新解析后再下载")

    out_headers = {
        "Content-Type": upstream.headers.get("content-type", "application/octet-stream"),
        "Content-Disposition": content_disposition(filename, inline),
        "Accept-Ranges": upstream.headers.get("accept-ranges", "none"),
        "Cache-Control": "no-store",
    }
    for h in ("content-length", "content-range"):
        if upstream.headers.get(h):
            out_headers[h] = upstream.headers[h]

    async def gen():
        try:
            async for chunk in upstream.aiter_bytes(config.CHUNK):
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    return StreamingResponse(gen(), status_code=upstream.status_code, headers=out_headers)
