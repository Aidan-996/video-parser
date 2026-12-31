"""流式下载代理:直链转发(Range 断点续传)+ 并行分块加速 + ffmpeg 合并。

下载时重新解析获取新鲜 CDN 地址(带缓存),并复用 yt-dlp 格式自带的
http_headers(User-Agent / Referer / Cookie),避免被 CDN 风控拒绝。
YouTube CDN 对单连接限速:直链格式用 6 连接并行分块流式回传;
高清合并格式先并行落盘到临时目录再本地合并,完成后一次性回传。
"""
from __future__ import annotations

import asyncio
import re
import shutil
import tempfile
import urllib.parse
from pathlib import Path

import httpx
from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse, StreamingResponse
from starlette.background import BackgroundTask

from .parser import ParseError, extract_info_cached, validate_url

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


def _find_format(info: dict, fmt_id: str) -> dict:
    for f in info.get("formats") or []:
        if str(f.get("format_id")) == str(fmt_id):
            return f
    raise DownloadError("所选格式不存在或已失效,请重新解析后再下载")


def _classify(fmt: dict) -> str:
    """direct: http(s) 直链可流式转发;merge: 需 ffmpeg 与音轨合并;remux: HLS 等需 ffmpeg 转封装。

    X(Twitter) 的 HLS 变体不填 acodec(None)但实际含音轨:视为"单文件带声",走 remux。
    """
    has_v = fmt.get("vcodec") not in (None, "none")
    # acodec 缺失(None)且无 abr 的纯 https 变体是 X 的单文件变体(含音轨);
    # abr>0 且无视频编码的是音频轨
    has_a = fmt.get("acodec") not in ("none",) and (
        fmt.get("acodec") is not None or (fmt.get("abr") or 0) > 0
    )
    proto = fmt.get("protocol") or ""
    if has_v and has_a:
        return "direct" if proto in ("https", "http") else "remux"
    if has_v:
        return "merge"
    return "direct" if proto in ("https", "http") else "remux"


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
    inline: bool,
) -> FileResponse | None:
    """高清合并:并行拉取视频/音轨到临时文件 → 本地 ffmpeg 合并 → 一次性回传。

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

        filename = _safe_name(title, f".{video_fmt.get('height') or 0}p.{out_ext}")
        mime = _mime_for(out_ext)
        return FileResponse(
            out_tmp,
            media_type=mime,
            headers={
                "Content-Disposition": _content_disposition(filename, inline),
                "Cache-Control": "no-store",
            },
            background=BackgroundTask(shutil.rmtree, str(tmpdir), True),
        )
    except _Cancelled:
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise
    except (_RangeUnsupported, httpx.HTTPError, DownloadError):
        # 无法并行落盘:清理后回退实时合并
        shutil.rmtree(tmpdir, ignore_errors=True)
        await client.aclose()
        return None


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

    # 先等第一块输出:ffmpeg 启动即失败(如 403)时能给出明确错误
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
        raise DownloadError(f"ffmpeg 合并失败:{err or '视频流不可用,请重新解析后重试'}")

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

    mime = "video/mp4" if out_ext == "mp4" else "video/webm"
    headers = {
        "Content-Type": mime,
        "Content-Disposition": _content_disposition(filename, inline),
        "Cache-Control": "no-store",
    }
    return StreamingResponse(gen(), headers=headers)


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
    fmt: str = Query(..., description="格式 ID(来自 /api/parse)"),
    inline: bool = Query(False, description="true 时内联播放,默认弹下载框"),
):
    platform = validate_url(url)  # 复用白名单,防止被当开放代理用
    info = await asyncio.to_thread(extract_info_cached, url, platform)
    fmt_info = _find_format(info, fmt)
    kind = _classify(fmt_info)
    title = info.get("title") or "video"

    if kind == "direct":
        filename = _filename_for(fmt_info, title)
        # 无 Range 的完整下载走并行分块;断点续传/内联预览仍走单连接透传
        if not request.headers.get("range"):
            resp = await parallel_stream(fmt_info, filename, inline)
            if resp is not None:
                return resp
        return await direct_stream(fmt_info, request, filename, inline)

    if kind == "merge":
        out_ext = "webm" if (fmt_info.get("ext") or "").lower() == "webm" else "mp4"
        prefer = ("m4a", "aac") if out_ext == "mp4" else ("webm", "opus")
        audio = _pick_audio(info, prefer)
        if not audio:
            raise DownloadError("找不到可合并的音轨,请重新解析后重试")
        staged = await staged_merge(request, fmt_info, audio, title, inline)
        if staged is not None:
            return staged
        # 回退:实时合并管道(慢但可用)
        name = _safe_name(title, f".{fmt_info.get('height') or 0}p.{out_ext}")
        return await ffmpeg_stream(request, fmt_info, audio, name, inline)

    # remux(HLS / 直播流等):单文件已含音轨,转封装输出即可。
    # X 的 HLS 是「变体播放列表」,需要 ffmpeg 按码率挑子流;
    # 高清晰度(非 4K)优先走磁盘分阶段转封装,更快更稳
    out_ext = "webm" if (fmt_info.get("ext") or "").lower() == "webm" else "mp4"
    name = _safe_name(title, f".{fmt_info.get('height') or 0}p.{out_ext}" if fmt_info.get("height") else f".{out_ext}")
    if fmt_info.get("height") and fmt_info["height"] <= 2160:
        staged = await staged_remux(request, fmt_info, title, name, inline)
        if staged is not None:
            return staged
    return await ffmpeg_stream(request, fmt_info, None, name, inline)


async def staged_remux(
    request: Request,
    fmt: dict,
    title: str,
    filename: str,
    inline: bool,
) -> FileResponse | None:
    """HLS 单文件格式:ffmpeg 先把 m3u8 转封装落盘,再一次性回传。"""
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

        return FileResponse(
            out_tmp,
            media_type=_mime_for(out_ext),
            headers={
                "Content-Disposition": _content_disposition(filename, inline),
                "Cache-Control": "no-store",
            },
            background=BackgroundTask(shutil.rmtree, str(tmpdir), True),
        )
    except (_Cancelled, DownloadError):
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise
    except Exception:
        shutil.rmtree(tmpdir, ignore_errors=True)
        return None
