# VideoDL - 多平台视频解析下载器
# Copyright (c) 2027 Aidan-996. 以 MIT 许可证发布,详见仓库根目录的 LICENSE。

"""落盘成品与作业表。

需要 ffmpeg 的格式先处理成完整文件,放在 data/tmp 下的独立目录里并登记为"作业";
浏览器凭 job_id 来取,取走(或超时)后删除整个目录。
"""
from __future__ import annotations

import asyncio
import secrets
import shutil
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from .. import config
from ..errors import DownloadError
from ..files import content_disposition


@dataclass
class StagedFile:
    """已落盘、等待浏览器取走的成品文件(合并 / 转封装 / 转码后的输出)。"""

    path: Path
    tmpdir: Path
    filename: str
    mime: str

    def response(self, inline: bool, cleanup: bool = False) -> FileResponse:
        """作为 HTTP 响应返回;cleanup=True 时在发送完毕后删除整个临时目录。"""
        headers = {
            "Content-Disposition": content_disposition(self.filename, inline),
            "Cache-Control": "no-store",
        }
        background = BackgroundTask(shutil.rmtree, str(self.tmpdir), True) if cleanup else None
        return FileResponse(self.path, media_type=self.mime, headers=headers, background=background)


@dataclass
class Job:
    file: StagedFile
    touched: float


_JOBS: dict[str, Job] = {}


def new_tmpdir(prefix: str) -> Path:
    config.TMP_ROOT.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=prefix, dir=str(config.TMP_ROOT)))


def register(staged: StagedFile) -> str:
    """登记一个待取文件,返回 job_id。"""
    job_id = secrets.token_urlsafe(16)
    _JOBS[job_id] = Job(staged, time.monotonic())
    return job_id


def lookup(job_id: str) -> Job:
    job = _JOBS.get(job_id)
    if job is None:
        raise DownloadError("文件已过期,请重新点击下载")
    job.touched = time.monotonic()
    return job


def purge_jobs() -> None:
    """清理超过 JOB_TTL 未被访问的作业(单线程事件循环里调用,无需加锁)。"""
    now = time.monotonic()
    for job_id, job in list(_JOBS.items()):
        if now - job.touched > config.JOB_TTL:
            shutil.rmtree(job.file.tmpdir, ignore_errors=True)
            _JOBS.pop(job_id, None)


async def purge_loop() -> None:
    """由应用生命周期启动的后台清理任务。"""
    while True:
        await asyncio.sleep(config.PURGE_INTERVAL)
        purge_jobs()


def purge_stale_tmp() -> None:
    """启动时清理上次异常退出遗留的下载临时目录(保留近期的,避免误删其它实例正在用的)。"""
    if not config.TMP_ROOT.exists():
        return
    now = time.time()
    for d in config.TMP_ROOT.iterdir():
        try:
            if d.is_dir() and now - d.stat().st_mtime > config.TMP_MAX_AGE:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass
