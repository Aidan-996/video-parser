# VideoDL - 多平台视频解析下载器
# Copyright (c) 2027 Aidan-996. 以 MIT 许可证发布,详见仓库根目录的 LICENSE。

"""需要 ffmpeg 的格式:合并(仅视频流 + 音轨)、转封装(HLS)、转码(MP3)。

优先"并行落盘 → 本地 ffmpeg 处理 → 等浏览器取走"(staged_*),返回 StagedFile;
无法落盘(大小未知 / 不支持 Range)时返回 None,调用方回退为
"ffmpeg 边拉边处理,经管道流式输出"(ffmpeg_stream / mp3_stream)。
"""
from __future__ import annotations

import asyncio
import shutil

import httpx
from fastapi import Request
from fastapi.responses import StreamingResponse

from .. import ffmpeg
from ..errors import Cancelled, DownloadError
from ..files import mime_for, safe_name
from .http import RangeUnsupported, download_to_file, new_client, probe_size
from .staging import StagedFile, new_tmpdir

MP3_MISSING_MESSAGE = "服务器未安装 ffmpeg,无法转码 MP3。请安装 ffmpeg(winget install ffmpeg)后重启服务。"
MP3_ARGS = ["-vn", "-c:a", "libmp3lame", "-q:a", "2"]   # VBR 约 190kbps,音质与体积的平衡点


def pick_audio(info: dict, prefer_ext: tuple[str, ...]) -> dict | None:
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


def _headers_arg(headers: dict | None) -> str:
    return "\r\n".join(f"{k}: {v}" for k, v in (headers or {}).items())


def _output_ext(video_fmt: dict) -> str:
    return "webm" if (video_fmt.get("ext") or "").lower() == "webm" else "mp4"


def _merge_codecs(out_ext: str, aext: str) -> list[str]:
    """视频流一律 copy;音轨塞不进目标容器时转码。"""
    if out_ext == "mp4":
        if aext in ("m4a", "aac", "mp4", "mp3"):
            return ["-c", "copy"]
        return ["-c:v", "copy", "-c:a", "aac", "-b:a", "160k"]          # opus 等塞不进 mp4
    if aext in ("webm", "opus"):
        return ["-c", "copy"]
    return ["-c:v", "copy", "-c:a", "libopus", "-b:a", "128k"]


def _output_args(out_ext: str, out: str, *, fragmented: bool) -> list[str]:
    """fragmented=True 输出分片 mp4,可边下边播(管道流式);否则 faststart 便于本地播放。"""
    args = ["-f", out_ext, out]
    if out_ext == "mp4":
        args = ["-movflags", "frag_keyframe+empty_moov+default_base_moof" if fragmented else "+faststart", *args]
    return args


# ---------- 合并:仅视频流 + 音轨 ----------

async def staged_merge(request: Request, video_fmt: dict, audio_fmt: dict, title: str) -> StagedFile | None:
    """并行拉取视频 / 音轨到临时文件 → 本地 ffmpeg 合并 → 落盘待取。"""
    if ffmpeg.ffmpeg_path() is None:
        return None
    tmpdir = new_tmpdir("vp_dl_")
    client = new_client()
    try:
        vurl, aurl = video_fmt["url"], audio_fmt["url"]
        vheaders = dict(video_fmt.get("http_headers") or {})
        aheaders = dict(audio_fmt.get("http_headers") or {})
        vext = (video_fmt.get("ext") or "mp4").lower()
        aext = (audio_fmt.get("ext") or "m4a").lower()
        out_ext = _output_ext(video_fmt)

        vsize = await probe_size(client, video_fmt, vurl, vheaders)
        asize = await probe_size(client, audio_fmt, aurl, aheaders)
        if not vsize or not asize:
            return None

        video_tmp = tmpdir / f"video.{vext}"
        audio_tmp = tmpdir / f"audio.{aext}"
        out_tmp = tmpdir / f"out.{out_ext}"
        await download_to_file(client, vurl, vheaders, video_tmp, vsize, request)
        await download_to_file(client, aurl, aheaders, audio_tmp, asize, request)
        await client.aclose()
        await ffmpeg.run([
            "-i", str(video_tmp), "-i", str(audio_tmp),
            "-map", "0:v:0", "-map", "1:a:0",
            *_merge_codecs(out_ext, aext),
            *_output_args(out_ext, str(out_tmp), fragmented=False),
        ])

        # 合并完成后中间文件不再需要,及时释放磁盘
        for mid in (video_tmp, audio_tmp):
            mid.unlink(missing_ok=True)
        return StagedFile(out_tmp, tmpdir, safe_name(title, f".{video_fmt.get('height') or 0}p.{out_ext}"), mime_for(out_ext))
    except Cancelled:
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise
    except (RangeUnsupported, httpx.HTTPError, DownloadError):
        shutil.rmtree(tmpdir, ignore_errors=True)   # 无法并行落盘:回退实时合并
        return None
    except Exception:
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise
    finally:
        await client.aclose()


async def ffmpeg_stream(video_fmt: dict, audio_fmt: dict | None, filename: str, inline: bool) -> StreamingResponse:
    """回退路径:ffmpeg 边拉流边合并 / 转封装输出到管道,不占用磁盘。

    - 传 audio_fmt:双输入(视频流 + 音轨)合并
    - 不传:单输入(HLS 等已含音轨)直接 copy
    """
    ff = ffmpeg.ffmpeg_path()
    if ff is None:
        raise DownloadError(ffmpeg.MISSING_MESSAGE)
    out_ext = _output_ext(video_fmt)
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
            *_merge_codecs(out_ext, (audio_fmt.get("ext") or "").lower()),
        ]
    else:
        cmd += ["-c", "copy"]
    cmd += _output_args(out_ext, "pipe:1", fragmented=True)
    return await ffmpeg.pipe_response(cmd, mime_for(out_ext), filename, inline)


# ---------- 转封装:HLS 等单文件已含音轨 ----------

async def staged_remux(request: Request, fmt: dict, filename: str) -> StagedFile | None:
    """ffmpeg 先把 m3u8 转封装落盘,再等待浏览器取走;浏览器断开时终止 ffmpeg。"""
    if ffmpeg.ffmpeg_path() is None:
        return None
    tmpdir = new_tmpdir("vp_hls_")
    out_ext = _output_ext(fmt)
    out_tmp = tmpdir / f"out.{out_ext}"
    try:
        proc = await ffmpeg.spawn([
            "-headers", _headers_arg(fmt.get("http_headers")),
            "-i", fmt["url"],
            "-map", "0:v:0", "-map", "0:a?", "-c", "copy",
            *_output_args(out_ext, str(out_tmp), fragmented=False),
        ])
        buf = bytearray()
        drain_task = asyncio.create_task(ffmpeg.drain_into(buf, proc.stderr))
        while True:
            rc = proc.returncode
            if rc is not None:
                break
            if await request.is_disconnected():
                proc.kill()
                raise Cancelled("下载已被浏览器取消")
            await asyncio.sleep(0.5)
        drain_task.cancel()
        if rc != 0:
            raise DownloadError(f"HLS 转封装失败:{ffmpeg.stderr_summary(buf) or '流不可用,请重新解析后重试'}")
        return StagedFile(out_tmp, tmpdir, filename, mime_for(out_ext))
    except (Cancelled, DownloadError):
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise
    except Exception:
        shutil.rmtree(tmpdir, ignore_errors=True)
        return None


# ---------- MP3:最佳音轨转码 ----------

def mp3_source(info: dict) -> dict:
    audio = pick_audio(info, ())
    if not audio:
        raise DownloadError("这个视频没有可转码的音轨")
    return audio


async def staged_mp3(request: Request, audio_fmt: dict, title: str) -> StagedFile | None:
    """并行拉取音轨落盘后本地转码 MP3。"""
    if ffmpeg.ffmpeg_path() is None:
        raise DownloadError(MP3_MISSING_MESSAGE)
    tmpdir = new_tmpdir("vp_mp3_")
    audio_tmp = tmpdir / f"audio.{(audio_fmt.get('ext') or 'm4a').lower()}"
    out_tmp = tmpdir / "out.mp3"
    client = new_client()
    try:
        url = audio_fmt["url"]
        headers = dict(audio_fmt.get("http_headers") or {})
        size = await probe_size(client, audio_fmt, url, headers)
        if not size:
            return None
        await download_to_file(client, url, headers, audio_tmp, size, request)
        await ffmpeg.run(["-i", str(audio_tmp), *MP3_ARGS, "-f", "mp3", str(out_tmp)])
        audio_tmp.unlink(missing_ok=True)
        return StagedFile(out_tmp, tmpdir, safe_name(title, ".mp3"), "audio/mpeg")
    except Cancelled:
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise
    except (RangeUnsupported, httpx.HTTPError):
        shutil.rmtree(tmpdir, ignore_errors=True)
        return None
    except Exception:
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise
    finally:
        await client.aclose()


async def mp3_stream(audio_fmt: dict, filename: str, inline: bool) -> StreamingResponse:
    """回退路径:ffmpeg 边拉音轨边转码 MP3,经管道流式输出。"""
    ff = ffmpeg.ffmpeg_path()
    if ff is None:
        raise DownloadError(MP3_MISSING_MESSAGE)
    cmd = [
        ff, "-hide_banner", "-loglevel", "error",
        "-headers", _headers_arg(audio_fmt.get("http_headers")),
        "-i", audio_fmt["url"],
        *MP3_ARGS, "-f", "mp3", "pipe:1",
    ]
    return await ffmpeg.pipe_response(cmd, "audio/mpeg", filename, inline)
