"""流式下载代理:直链转发(Range 断点续传)+ 并行分块加速 + ffmpeg 合并。

下载时重新解析获取新鲜 CDN 地址(带缓存),并复用 yt-dlp 格式自带的
http_headers(User-Agent / Referer / Cookie),避免被 CDN 风控拒绝。
YouTube CDN 对单连接限速:直链格式用 6 连接并行分块流式回传;
高清合并格式先并行落盘到临时目录再本地合并,完成后一次性回传。
"""
from __future__ import annotations

import asyncio
import re
import secrets
import shutil
import tempfile
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path

import httpx
from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask

from .parser import ParseError, extract_info_cached, format_kind as _classify, validate_url

router = APIRouter()

PROJECT_DIR = Path(__file__).resolve().parent.parent
TMP_ROOT = PROJECT_DIR / "data" / "tmp"

CHUNK = 256 * 1024

# 并行分块下载(YouTube CDN 对单连接限速,多连接可大幅提速)
SEGMENT = 8 * 1024 * 1024       # 每段 8MB
WINDOW = 6                       # 同时在途的段数
RETRIES = 3                      # 单段重试次数
PARALLEL_MIN_SIZE = 4 * 1024 * 1024


class _RangeUnsupported(Exception):
    """CDN 不支持 Range 请求,回退单连接。"""


_MIME = {
    "mp4": "video/mp4",
    "webm": "video/webm",
    "m4a": "audio/mp4",
    "mp3": "audio/mpeg",
    "ogg": "audio/ogg",
    "opus": "audio/ogg",
}


def _mime_for(ext: str) -> str:
    return _MIME.get((ext or "").lower(), "application/octet-stream")


class DownloadError(Exception):
    """携带面向用户的中文错误信息,由全局异常处理器转为 502 JSON。"""


class _Cancelled(DownloadError):
    """浏览器端已取消下载。"""


@dataclass
class StagedFile:
    """已落盘、等待浏览器取走的成品文件(合并或转封装后的输出)。"""

    path: Path
    tmpdir: Path
    filename: str
    mime: str

    def response(self, inline: bool, cleanup: bool = False) -> FileResponse:
        headers = {
            "Content-Disposition": _content_disposition(self.filename, inline),
            "Cache-Control": "no-store",
        }
        background = BackgroundTask(shutil.rmtree, str(self.tmpdir), True) if cleanup else None
        return FileResponse(self.path, media_type=self.mime, headers=headers, background=background)


@dataclass
class _Job:
    file: StagedFile
    touched: float


# 两步式下载的待取文件:job_id → 成品文件。超过 JOB_TTL 未被访问即清理
_JOBS: dict[str, _Job] = {}
JOB_TTL = 900


def purge_jobs() -> None:
    now = time.monotonic()
    for job_id, job in list(_JOBS.items()):
        if now - job.touched > JOB_TTL:
            shutil.rmtree(job.file.tmpdir, ignore_errors=True)
            _JOBS.pop(job_id, None)


async def purge_loop() -> None:
    """由应用生命周期启动的后台清理任务。"""
    while True:
        await asyncio.sleep(60)
        purge_jobs()


def _find_format(info: dict, fmt_id: str) -> dict:
    for f in info.get("formats") or []:
        if str(f.get("format_id")) == str(fmt_id):
            return f
    raise DownloadError("所选格式不存在或已失效,请重新解析后再下载")


def _pick_audio(info: dict, prefer_ext: tuple[str, ...]) -> dict | None:
    """为合并挑选最佳音轨:优先匹配容器扩展名,其次最高码率。

    X 的音频轨同样是 HLS m3u8_native 且 acodec 缺失,靠 abr>0 识别。
    """
    auds = [
        f for f in info.get("formats") or []
        if f.get("vcodec") in (None, "none")
        and f.get("acodec") != "none"
        and (f.get("acodec") is not None or (f.get("abr") or 0) > 0)
    ]
    if not auds:
        return None
    # 同码率下优先原声音轨:带响度均衡(DRC)的变体只在没有原声可选时才用
    plain = [f for f in auds if not str(f.get("format_id")).endswith("-drc")]
    auds = plain or auds

    def score(f: dict) -> tuple:
        ext_match = 1 if (f.get("ext") or "").lower() in prefer_ext else 0
        return (ext_match, f.get("abr") or 0, f.get("tbr") or 0)

    return max(auds, key=score)


def _safe_name(title: str, suffix: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", title or "").strip()
    name = re.sub(r"\s+", " ", name)[:120].strip() or "video"
    return name + suffix


def _content_disposition(name: str, inline: bool) -> str:
    disp = "inline" if inline else "attachment"
    ascii_fallback = name.encode("ascii", "ignore").decode().strip().replace('"', "") or "video"
    return f'{disp}; filename="{ascii_fallback}"; filename*=UTF-8\'\'{urllib.parse.quote(name)}'


async def _probe_size(client: httpx.AsyncClient, fmt: dict, url: str, headers: dict) -> int | None:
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


def fmt_size(fmt: dict) -> int | None:
    size = fmt.get("filesize") or fmt.get("filesize_approx")
    return int(size) if size else None


async def _fetch_segment(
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
    for attempt in range(RETRIES):
        try:
            async with client.stream("GET", url, headers={**headers, "Range": f"bytes={start}-{end}"}) as r:
                if r.status_code != 206:
                    raise _RangeUnsupported(f"HTTP {r.status_code}")
                buf = bytearray()
                async for chunk in r.aiter_bytes(512 * 1024):
                    buf += chunk
                # 中间段必须足额;末段允许 CDN 少给一点(声明大小与实际略有出入的已知怪癖)
                if len(buf) != expected and not (is_last and 0 < len(buf) <= expected):
                    raise httpx.HTTPError(f"short read ({len(buf)}/{expected})")
                return bytes(buf)
        except _RangeUnsupported:
            raise
        except httpx.HTTPError as exc:
            last = exc
            await asyncio.sleep(0.5 * (attempt + 1))
    raise DownloadError(f"分块下载失败(第 {idx} 段):{last}")


async def _download_to_file(
    client: httpx.AsyncClient,
    url: str,
    headers: dict,
    dest: Path,
    size: int,
    request: Request,
) -> None:
    """并行分段拉取,按序写入本地文件(供 ffmpeg 本地合并)。"""
    total_segs = (size + SEGMENT - 1) // SEGMENT
    pending: dict[int, asyncio.Task] = {}
    scheduled = 0

    def schedule():
        nonlocal scheduled
        while scheduled < total_segs and len(pending) < WINDOW:
            i = scheduled
            start, end = i * SEGMENT, min((i + 1) * SEGMENT, size) - 1
            pending[i] = asyncio.create_task(
                _fetch_segment(client, url, headers, start, end, i, is_last=(i == total_segs - 1))
            )
            scheduled += 1

    f = open(dest, "wb")
    try:
        schedule()
        idx = 0
        while idx < total_segs:
            if idx and idx % 4 == 0 and await request.is_disconnected():
                raise _Cancelled("下载已被浏览器取消")
            data = await pending.pop(idx)
            schedule()
            idx += 1
            await asyncio.to_thread(f.write, data)
    finally:
        for task in pending.values():
            task.cancel()
        f.close()


async def staged_merge(
    request: Request,
    video_fmt: dict,
    audio_fmt: dict,
    title: str,
) -> StagedFile | None:
    """高清合并:并行拉取视频/音轨到临时文件 → 本地 ffmpeg 合并 → 落盘待取。

    返回 None 表示无法并行落盘(大小未知/不支持 Range),调用方回退实时合并管道。
    """
    from .parser import ffmpeg_path

    ff = ffmpeg_path()
    if ff is None:
        return None
    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    tmpdir = Path(tempfile.mkdtemp(prefix="vp_dl_", dir=str(TMP_ROOT)))
    client = httpx.AsyncClient(follow_redirects=True, timeout=httpx.Timeout(20, read=60))
    try:
        vurl, aurl = video_fmt["url"], audio_fmt["url"]
        vheaders = dict(video_fmt.get("http_headers") or {})
        aheaders = dict(audio_fmt.get("http_headers") or {})
        vext = (video_fmt.get("ext") or "mp4").lower()
        aext = (audio_fmt.get("ext") or "m4a").lower()
        out_ext = "webm" if vext == "webm" else "mp4"

        vsize = await _probe_size(client, video_fmt, vurl, vheaders)
        asize = await _probe_size(client, audio_fmt, aurl, aheaders)
        if not vsize or not asize:
            await client.aclose()
            return None

        video_tmp = tmpdir / f"video.{vext}"
        audio_tmp = tmpdir / f"audio.{aext}"
        out_tmp = tmpdir / f"out.{out_ext}"
        await _download_to_file(client, vurl, vheaders, video_tmp, vsize, request)
        await _download_to_file(client, aurl, aheaders, audio_tmp, asize, request)
        await client.aclose()

        cmd = [ff, "-hide_banner", "-loglevel", "error", "-y",
               "-i", str(video_tmp), "-i", str(audio_tmp),
               "-map", "0:v:0", "-map", "1:a:0"]
        if out_ext == "mp4":
            if aext in ("m4a", "aac", "mp4", "mp3"):
                cmd += ["-c", "copy"]
            else:  # opus 等塞不进 mp4,转 aac
                cmd += ["-c:v", "copy", "-c:a", "aac", "-b:a", "160k"]
            cmd += ["-movflags", "+faststart"]
        else:
            if aext in ("webm", "opus"):
                cmd += ["-c", "copy"]
            else:
                cmd += ["-c:v", "copy", "-c:a", "libopus", "-b:a", "128k"]
        cmd += ["-f", out_ext, str(out_tmp)]

        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
        )
        stderr_buf = bytearray()

        async def drain():
            while True:
                b = await proc.stderr.read(4096)
                if not b:
                    return
                if len(stderr_buf) < 8192:
                    stderr_buf.extend(b)

        drain_task = asyncio.create_task(drain())
        try:
            rc = await asyncio.wait_for(proc.wait(), timeout=600)
        except asyncio.TimeoutError:
            proc.kill()
            raise DownloadError("ffmpeg 合并超时(文件过大或磁盘过慢)") from None
        finally:
            drain_task.cancel()
        if rc != 0:
            err = stderr_buf.decode("utf-8", errors="ignore").strip()[:300]
            raise DownloadError(f"ffmpeg 合并失败:{err or '未知错误'}")

        # 合并完成后中间文件不再需要,及时释放磁盘
        for mid in (video_tmp, audio_tmp):
            mid.unlink(missing_ok=True)
        filename = _safe_name(title, f".{video_fmt.get('height') or 0}p.{out_ext}")
        return StagedFile(out_tmp, tmpdir, filename, _mime_for(out_ext))
    except _Cancelled:
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise
    except (_RangeUnsupported, httpx.HTTPError, DownloadError):
        # 无法并行落盘:清理后回退实时合并
        shutil.rmtree(tmpdir, ignore_errors=True)
        return None
    except Exception:
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise
    finally:
        await client.aclose()


async def parallel_stream(fmt: dict, filename: str, inline: bool) -> StreamingResponse | None:
    """并行分块流式下载:6 连接在途、按序回传。

    返回 None 表示该 CDN 不满足并行条件(无大小/不支持 Range),调用方回退单连接。
    """
    url = fmt["url"]
    headers = dict(fmt.get("http_headers") or {})
    client = httpx.AsyncClient(follow_redirects=True, timeout=httpx.Timeout(20, read=60))
    pending: dict[int, asyncio.Task] = {}

    try:
        size = await _probe_size(client, fmt, url, headers)
        if not size or size <= PARALLEL_MIN_SIZE:
            await client.aclose()
            return None
        total_segs = (size + SEGMENT - 1) // SEGMENT

        # 先取第一段,确认 CDN 支持 Range(失败可安全回退,尚未发出响应头)
        seg0 = await _fetch_segment(
            client, url, headers, 0, min(SEGMENT, size) - 1, 0, is_last=(total_segs == 1)
        )

        scheduled = 1
        def schedule():
            nonlocal scheduled
            while scheduled < total_segs and len(pending) < WINDOW:
                i = scheduled
                start, end = i * SEGMENT, min((i + 1) * SEGMENT, size) - 1
                pending[i] = asyncio.create_task(
                    _fetch_segment(client, url, headers, start, end, i, is_last=(i == total_segs - 1))
                )
                scheduled += 1

        out_headers = {
            "Content-Type": _mime_for(fmt.get("ext") or ""),
            "Content-Disposition": _content_disposition(filename, inline),
            # 末段实际字节数可能与声明大小略有出入,不设 Content-Length 以免浏览器判定文件损坏
            "Accept-Ranges": "none",
            "Cache-Control": "no-store",
        }

        async def gen():
            try:
                yield seg0
                idx = 1
                while idx < total_segs:
                    data = await pending.pop(idx)
                    schedule()
                    idx += 1
                    yield data
            finally:
                for task in pending.values():
                    task.cancel()
                await client.aclose()

        schedule()
        return StreamingResponse(gen(), headers=out_headers)
    except _RangeUnsupported:
        await client.aclose()
        return None
    except httpx.HTTPError:
        await client.aclose()
        return None
    except DownloadError:
        # 第一段重试后仍失败:让调用方走单连接再试一次
        await client.aclose()
        return None


async def direct_stream(fmt: dict, request: Request, filename: str, inline: bool) -> StreamingResponse:
    """渐进式/纯音频直链:流式转发并透传 Range,支持断点续传与进度条。"""
    headers = dict(fmt.get("http_headers") or {})
    client_range = request.headers.get("range")
    if client_range:
        headers["Range"] = client_range

    client = httpx.AsyncClient(follow_redirects=True, timeout=httpx.Timeout(20, read=120))
    try:
        upstream = await client.send(client.build_request("GET", fmt["url"], headers=headers), stream=True)
    except httpx.HTTPError as exc:
        await client.aclose()
        raise DownloadError(f"连接视频 CDN 失败:{exc.__class__.__name__}") from exc

    if upstream.status_code >= 400:
        await upstream.aclose()
        await client.aclose()
        raise DownloadError(f"CDN 返回 {upstream.status_code},链接可能已过期,请重新解析后再下载")

    out_headers = {
        "Content-Type": upstream.headers.get("content-type", "application/octet-stream"),
        "Content-Disposition": _content_disposition(filename, inline),
        "Accept-Ranges": upstream.headers.get("accept-ranges", "none"),
        "Cache-Control": "no-store",
    }
    for h in ("content-length", "content-range"):
        if upstream.headers.get(h):
            out_headers[h] = upstream.headers[h]

    async def gen():
        try:
            async for chunk in upstream.aiter_bytes(CHUNK):
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    return StreamingResponse(gen(), status_code=upstream.status_code, headers=out_headers)


def _headers_arg(headers: dict | None) -> str:
    return "\r\n".join(f"{k}: {v}" for k, v in (headers or {}).items())


async def ffmpeg_stream(
    request: Request,
    video_fmt: dict,
    audio_fmt: dict | None,
    filename: str,
    inline: bool,
) -> StreamingResponse:
    """用 ffmpeg 边拉流边合并转封装输出到管道,不占用磁盘。

    - merge: 双输入(视频流+音轨)-c copy
    - remux: 单输入(HLS 等)-c copy
    输出 fragmented mp4 / webm,浏览器可边下边播。
    """
    from .parser import ffmpeg_path

    ff = ffmpeg_path()
    if ff is None:
        raise DownloadError(
            "服务器未安装 ffmpeg,无法合并/转封装此格式。"
            "请选择「带声音」的格式下载,或安装 ffmpeg(winget install ffmpeg)后重启服务。"
        )

    out_ext = "webm" if (video_fmt.get("ext") or "").lower() == "webm" else "mp4"
    cmd = [
        ff, "-hide_banner", "-loglevel", "error",
        "-headers", _headers_arg(video_fmt.get("http_headers")),
        "-i", video_fmt["url"],
    ]
    if audio_fmt:
        cmd += [
            "-headers", _headers_arg(audio_fmt.get("http_headers")),
            "-i", audio_fmt["url"],
            "-map", "0:v:0", "-map", "1:a:0",
        ]
        audio_ext = (audio_fmt.get("ext") or "").lower()
        if out_ext == "mp4":
            if audio_ext in ("m4a", "aac", "mp4", "mp3"):
                cmd += ["-c", "copy"]
            else:  # opus 等塞不进 mp4,转 aac
                cmd += ["-c:v", "copy", "-c:a", "aac", "-b:a", "160k"]
        else:
            if audio_ext in ("webm", "opus"):
                cmd += ["-c", "copy"]
            else:
                cmd += ["-c:v", "copy", "-c:a", "libopus", "-b:a", "128k"]
    else:
        cmd += ["-c", "copy"]

    if out_ext == "mp4":
        cmd += ["-movflags", "frag_keyframe+empty_moov+default_base_moof"]
    cmd += ["-f", out_ext, "pipe:1"]

    mime = _mime_for(out_ext)
    return await _pipe_response(cmd, mime, filename, inline)


def _filename_for(fmt: dict, title: str) -> str:
    ext = (fmt.get("ext") or "bin").lower()
    if fmt.get("height"):
        return _safe_name(title, f".{fmt['height']}p.{ext}")
    if fmt.get("abr"):
        return _safe_name(title, f".{round(fmt['abr'])}kbps.{ext}")
    return _safe_name(title, f".{ext}")


@router.get("/api/download")
async def download(
    request: Request,
    url: str = Query(..., description="视频页面地址"),
    fmt: str = Query(..., description="格式 ID(来自 /api/parse),或 mp3 表示转码为 MP3"),
    inline: bool = Query(False, description="true 时内联播放,默认弹下载框"),
):
    platform = validate_url(url)  # 复用白名单,防止被当开放代理用
    info = await asyncio.to_thread(extract_info_cached, url, platform)
    title = info.get("title") or "video"

    if fmt == MP3_FMT:
        audio = _mp3_source(info)
        staged = await staged_mp3(request, audio, title)
        if staged is not None:
            return staged.response(inline, cleanup=True)
        return await _mp3_stream(audio, _safe_name(title, ".mp3"), inline)

    fmt_info = _find_format(info, fmt)
    kind = _classify(fmt_info)

    if kind == "direct":
        filename = _filename_for(fmt_info, title)
        # 无 Range 的完整下载走并行分块;断点续传/内联预览仍走单连接透传
        if not request.headers.get("range"):
            resp = await parallel_stream(fmt_info, filename, inline)
            if resp is not None:
                return resp
        return await direct_stream(fmt_info, request, filename, inline)

    staged = await _stage(request, info, fmt_info, kind, title)
    if staged is not None:
        return staged.response(inline, cleanup=True)
    return await _stream_fallback(request, info, fmt_info, kind, title, inline)


async def _stage(
    request: Request,
    info: dict,
    video_fmt: dict,
    kind: str,
    title: str,
) -> StagedFile | None:
    """需要 ffmpeg 的格式(merge / remux)提前落盘;无法落盘时返回 None。"""
    out_ext = "webm" if (video_fmt.get("ext") or "").lower() == "webm" else "mp4"
    if kind == "merge":
        prefer = ("m4a", "aac") if out_ext == "mp4" else ("webm", "opus")
        audio = _pick_audio(info, prefer)
        if not audio:
            raise DownloadError("找不到可合并的音轨,请重新解析后重试")
        return await staged_merge(request, video_fmt, audio, title)
    # remux(HLS 等):单文件已含音轨,转封装即可。
    # X 的 HLS 是「变体播放列表」,需要 ffmpeg 按码率挑子流;
    # 2160p 及以下优先走磁盘分阶段转封装,更快更稳
    if video_fmt.get("height") and video_fmt["height"] <= 2160:
        name = _safe_name(title, f".{video_fmt['height']}p.{out_ext}")
        return await staged_remux(request, video_fmt, name)
    return None


async def _stream_fallback(
    request: Request,
    info: dict,
    video_fmt: dict,
    kind: str,
    title: str,
    inline: bool,
) -> StreamingResponse:
    """无法落盘时的回退:ffmpeg 边拉边处理,经管道流式输出(较慢但可用)。"""
    out_ext = "webm" if (video_fmt.get("ext") or "").lower() == "webm" else "mp4"
    if kind == "merge":
        prefer = ("m4a", "aac") if out_ext == "mp4" else ("webm", "opus")
        audio = _pick_audio(info, prefer)
        if not audio:
            raise DownloadError("找不到可合并的音轨,请重新解析后重试")
        name = _safe_name(title, f".{video_fmt.get('height') or 0}p.{out_ext}")
        return await ffmpeg_stream(request, video_fmt, audio, name, inline)
    name = _safe_name(title, f".{video_fmt.get('height') or 0}p.{out_ext}" if video_fmt.get("height") else f".{out_ext}")
    return await ffmpeg_stream(request, video_fmt, None, name, inline)


async def staged_remux(
    request: Request,
    fmt: dict,
    filename: str,
) -> StagedFile | None:
    """HLS 单文件格式:ffmpeg 先把 m3u8 转封装落盘,再等待浏览器取走。"""
    from .parser import ffmpeg_path

    ff = ffmpeg_path()
    if ff is None:
        return None
    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    tmpdir = Path(tempfile.mkdtemp(prefix="vp_hls_", dir=str(TMP_ROOT)))
    out_ext = "webm" if (fmt.get("ext") or "").lower() == "webm" else "mp4"
    out_tmp = tmpdir / f"out.{out_ext}"
    try:
        cmd = [
            ff, "-hide_banner", "-loglevel", "error", "-y",
            "-headers", _headers_arg(fmt.get("http_headers")),
            "-i", fmt["url"],
            "-map", "0:v:0", "-map", "0:a?",
            "-c", "copy",
        ]
        if out_ext == "mp4":
            cmd += ["-movflags", "+faststart"]
        cmd += ["-f", out_ext, str(out_tmp)]

        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
        )
        stderr_buf = bytearray()

        async def drain():
            while True:
                b = await proc.stderr.read(4096)
                if not b:
                    return
                if len(stderr_buf) < 8192:
                    stderr_buf.extend(b)

        drain_task = asyncio.create_task(drain())
        while True:
            rc = proc.returncode
            if rc is not None:
                break
            if await request.is_disconnected():
                proc.kill()
                raise _Cancelled("下载已被浏览器取消")
            await asyncio.sleep(0.5)
        drain_task.cancel()
        if rc != 0:
            err = stderr_buf.decode("utf-8", errors="ignore").strip()[:300]
            raise DownloadError(f"HLS 转封装失败:{err or '流不可用,请重新解析后重试'}")

        return StagedFile(out_tmp, tmpdir, filename, _mime_for(out_ext))
    except (_Cancelled, DownloadError):
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise
    except Exception:
        shutil.rmtree(tmpdir, ignore_errors=True)
        return None


MP3_FMT = "mp3"  # 约定的虚拟格式 ID:由服务端把最佳音轨转码为 MP3


def _mp3_source(info: dict) -> dict:
    audio = _pick_audio(info, ())
    if not audio:
        raise DownloadError("这个视频没有可转码的音轨")
    return audio


async def _run_ffmpeg(ff: str, args: list[str], timeout: float = 600) -> None:
    """运行只涉及本地文件的 ffmpeg 命令;失败或超时抛出带原因的 DownloadError。"""
    proc = await asyncio.create_subprocess_exec(
        ff, "-hide_banner", "-loglevel", "error", "-y", *args,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
    )
    stderr_buf = bytearray()

    async def drain():
        while True:
            b = await proc.stderr.read(4096)
            if not b:
                return
            if len(stderr_buf) < 8192:
                stderr_buf.extend(b)

    drain_task = asyncio.create_task(drain())
    try:
        rc = await asyncio.wait_for(proc.wait(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise DownloadError("ffmpeg 处理超时(文件过大或磁盘过慢)") from None
    finally:
        drain_task.cancel()
    if rc != 0:
        err = stderr_buf.decode("utf-8", errors="ignore").strip()[:300]
        raise DownloadError(f"ffmpeg 处理失败:{err or '未知错误'}")


async def staged_mp3(request: Request, audio_fmt: dict, title: str) -> StagedFile | None:
    """最佳音轨转码 MP3:并行拉取音轨落盘后本地转码。

    返回 None 表示无法落盘(大小未知 / 不支持 Range),调用方回退流式转码。
    """
    from .parser import ffmpeg_path

    ff = ffmpeg_path()
    if ff is None:
        raise DownloadError(
            "服务器未安装 ffmpeg,无法转码 MP3。请安装 ffmpeg(winget install ffmpeg)后重启服务。"
        )
    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    tmpdir = Path(tempfile.mkdtemp(prefix="vp_mp3_", dir=str(TMP_ROOT)))
    audio_tmp = tmpdir / f"audio.{(audio_fmt.get('ext') or 'm4a').lower()}"
    out_tmp = tmpdir / "out.mp3"
    client = httpx.AsyncClient(follow_redirects=True, timeout=httpx.Timeout(20, read=60))
    try:
        url = audio_fmt["url"]
        headers = dict(audio_fmt.get("http_headers") or {})
        size = await _probe_size(client, audio_fmt, url, headers)
        if not size:
            return None
        await _download_to_file(client, url, headers, audio_tmp, size, request)
        await _run_ffmpeg(
            ff, ["-i", str(audio_tmp), "-vn", "-c:a", "libmp3lame", "-q:a", "2", "-f", "mp3", str(out_tmp)]
        )
        audio_tmp.unlink(missing_ok=True)
        return StagedFile(out_tmp, tmpdir, _safe_name(title, ".mp3"), "audio/mpeg")
    except _Cancelled:
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise
    except (_RangeUnsupported, httpx.HTTPError):
        shutil.rmtree(tmpdir, ignore_errors=True)
        return None
    except Exception:
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise
    finally:
        await client.aclose()


async def _pipe_response(cmd: list[str], mime: str, filename: str, inline: bool) -> StreamingResponse:
    """启动 ffmpeg 并把它的标准输出接成流式响应(不占用磁盘)。

    先等第一块输出:ffmpeg 启动即失败(如 403)时,能在发出响应头之前给出明确的错误。
    """
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stderr_buf = bytearray()

    async def drain_stderr():
        while True:
            b = await proc.stderr.read(4096)
            if not b:
                return
            if len(stderr_buf) < 8192:
                stderr_buf.extend(b)

    drain_task = asyncio.create_task(drain_stderr())
    try:
        first = await asyncio.wait_for(proc.stdout.read(CHUNK), timeout=25)
    except asyncio.TimeoutError:
        proc.kill()
        await drain_task
        raise DownloadError("ffmpeg 输出超时:视频流可能不可用,请重新解析后重试") from None

    if not first:
        await proc.wait()
        await drain_task
        err = stderr_buf.decode("utf-8", errors="ignore").strip()[:300]
        raise DownloadError(f"ffmpeg 处理失败:{err or '流不可用,请重新解析后重试'}")

    async def gen():
        try:
            yield first
            while True:
                chunk = await proc.stdout.read(CHUNK)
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
        "Content-Disposition": _content_disposition(filename, inline),
        "Cache-Control": "no-store",
    })


async def _mp3_stream(audio_fmt: dict, filename: str, inline: bool) -> StreamingResponse:
    """无法落盘时的回退:ffmpeg 边拉音轨边转码 MP3,经管道流式输出。"""
    from .parser import ffmpeg_path

    ff = ffmpeg_path()
    if ff is None:
        raise DownloadError(
            "服务器未安装 ffmpeg,无法转码 MP3。请安装 ffmpeg(winget install ffmpeg)后重启服务。"
        )
    cmd = [
        ff, "-hide_banner", "-loglevel", "error",
        "-headers", _headers_arg(audio_fmt.get("http_headers")),
        "-i", audio_fmt["url"],
        "-vn", "-c:a", "libmp3lame", "-q:a", "2",
        "-f", "mp3", "pipe:1",
    ]
    return await _pipe_response(cmd, "audio/mpeg", filename, inline)


def _download_href(url: str, fmt: str) -> str:
    return "/api/download?" + urllib.parse.urlencode({"url": url, "fmt": fmt})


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
    platform = validate_url(url)  # 复用白名单,防止被当开放代理用
    info = await asyncio.to_thread(extract_info_cached, url, platform)
    title = info.get("title") or "video"

    staged: StagedFile | None = None
    if payload.fmt == MP3_FMT:
        staged = await staged_mp3(request, _mp3_source(info), title)
    else:
        fmt_info = _find_format(info, payload.fmt)
        kind = _classify(fmt_info)
        if kind != "direct":
            staged = await _stage(request, info, fmt_info, kind, title)

    purge_jobs()
    if staged is None:
        return {"ready": True, "staged": False, "href": _download_href(url, payload.fmt)}
    job_id = secrets.token_urlsafe(16)
    _JOBS[job_id] = _Job(staged, time.monotonic())
    return {
        "ready": True,
        "staged": True,
        "href": f"/api/file/{job_id}",
        "size": staged.path.stat().st_size,
        "filename": staged.filename,
    }


@router.get("/api/file/{job_id}")
async def fetch_file(job_id: str, inline: bool = Query(False, description="true 时内联播放")):
    """两步式下载的第二步:取走已准备好的文件。"""
    job = _JOBS.get(job_id)
    if job is None:
        raise DownloadError("文件已过期,请重新点击下载")
    job.touched = time.monotonic()
    return job.file.response(inline)
