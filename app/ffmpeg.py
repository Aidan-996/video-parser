# VideoDL - 多平台视频解析下载器
# Copyright (c) 2027 Aidan-996. 以 MIT 许可证发布,详见仓库根目录的 LICENSE。

"""ffmpeg 定位与子进程封装。

解析层用 ffmpeg_available 判断可用能力;下载层用它做合并 / 转封装 / 转码。
"""
from __future__ import annotations

import asyncio
import glob
import os
import shutil

from fastapi.responses import StreamingResponse

from . import config
from .errors import DownloadError
from .files import content_disposition

MISSING_MESSAGE = (
    "服务器未安装 ffmpeg,无法合并/转封装此格式。"
    "请选择「带声音」的格式下载,或安装 ffmpeg(winget install ffmpeg)后重启服务。"
)


def ffmpeg_path() -> str | None:
    """定位 ffmpeg 可执行文件:先找 PATH,再探测 winget 等常见安装位置。"""
    found = shutil.which("ffmpeg")
    if found:
        return found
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


async def drain_into(buf: bytearray, stream, limit: int = 8192) -> None:
    """持续读取子进程 stderr,最多保留 limit 字节(不读会写满管道、阻塞子进程)。"""
    while True:
        chunk = await stream.read(4096)
        if not chunk:
            return
        if len(buf) < limit:
            buf.extend(chunk)


def stderr_summary(buf: bytearray) -> str:
    return bytes(buf).decode("utf-8", errors="ignore").strip()[:300]


async def spawn(args: list[str]) -> asyncio.subprocess.Process:
    """以统一的静默参数启动 ffmpeg(args 不含可执行文件与全局选项)。"""
    ff = ffmpeg_path()
    if ff is None:
        raise DownloadError(MISSING_MESSAGE)
    return await asyncio.create_subprocess_exec(
        ff, "-hide_banner", "-loglevel", "error", "-y", *args,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
    )


async def run(args: list[str], timeout: float | None = None) -> None:
    """运行只涉及本地文件的 ffmpeg 命令;失败或超时抛出带原因的 DownloadError。"""
    proc = await spawn(args)
    buf = bytearray()
    drain_task = asyncio.create_task(drain_into(buf, proc.stderr))
    try:
        rc = await asyncio.wait_for(proc.wait(), timeout=timeout or config.FFMPEG_TIMEOUT)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise DownloadError("ffmpeg 处理超时(文件过大或磁盘过慢)") from None
    finally:
        drain_task.cancel()
    if rc != 0:
        raise DownloadError(f"ffmpeg 处理失败:{stderr_summary(buf) or '未知错误'}")


async def pipe_response(cmd: list[str], mime: str, filename: str, inline: bool) -> StreamingResponse:
    """启动 ffmpeg 并把它的标准输出接成流式响应(不占用磁盘)。

    先等第一块输出:ffmpeg 启动即失败(如 403)时,能在发出响应头之前给出明确的错误。
    """
    proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    buf = bytearray()
    drain_task = asyncio.create_task(drain_into(buf, proc.stderr))
    try:
        first = await asyncio.wait_for(proc.stdout.read(config.CHUNK), timeout=config.PIPE_FIRST_CHUNK_TIMEOUT)
    except asyncio.TimeoutError:
        proc.kill()
        await drain_task
        raise DownloadError("ffmpeg 输出超时:视频流可能不可用,请重新解析后重试") from None

    if not first:
        await proc.wait()
        await drain_task
        raise DownloadError(f"ffmpeg 处理失败:{stderr_summary(buf) or '流不可用,请重新解析后重试'}")

    async def gen():
        try:
            yield first
            while True:
                chunk = await proc.stdout.read(config.CHUNK)
                if not chunk:
                    break
                yield chunk
        finally:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
            drain_task.cancel()

    return StreamingResponse(gen(), headers={
        "Content-Type": mime,
        "Content-Disposition": content_disposition(filename, inline),
        "Cache-Control": "no-store",
    })
