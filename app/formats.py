# VideoDL - 多平台视频解析下载器
# Copyright (c) 2027 Aidan-996. 以 MIT 许可证发布,详见仓库根目录的 LICENSE。

"""格式标准化:把 yt-dlp 的原始格式列表整理成前端直接可用的结构。"""
from __future__ import annotations

from .errors import ParseError
from .ffmpeg import ffmpeg_available
from .platform import PLATFORM_LABELS


def format_kind(f: dict) -> str:
    """direct: http(s) 直链可流式转发;merge: 需 ffmpeg 与音轨合并;remux: HLS 等需 ffmpeg 转封装。

    X(Twitter) 的 HLS 变体不填 acodec(None)但实际含音轨:有 abr 的视为"单文件带声"。
    """
    has_v = f.get("vcodec") not in (None, "none")
    has_a = f.get("acodec") not in ("none",) and (
        f.get("acodec") is not None or (f.get("abr") or 0) > 0
    )
    proto = f.get("protocol") or ""
    if has_v and has_a:
        return "direct" if proto in ("https", "http") else "remux"
    if has_v:
        return "merge"
    return "direct" if proto in ("https", "http") else "remux"


def _quality_label(f: dict) -> str:
    if f["video"]:
        if f["height"]:
            base = f"{f['height']}p"
        elif f.get("tbr"):
            base = f"≈{round(f['tbr'])}kbps"
        else:
            base = "视频"
        if f.get("fps") and f["fps"] > 30:
            base += f" {f['fps']}fps"
        return base
    if f.get("abr"):
        return f"{round(f['abr'])} kbps"
    if f.get("tbr"):
        return f"{round(f['tbr'])} kbps"
    return "音频"


def _prefer(new: dict, old: dict) -> bool:
    """同组格式里更值得保留的一个:原声优先于响度均衡(DRC),其次体积更大(码率更高)。"""
    if new["drc"] != old["drc"]:
        return old["drc"]
    return (new["filesize"] or 0) > (old["filesize"] or 0)


def normalize(info: dict, platform: str, url: str) -> dict:
    """把 yt-dlp info 标准化为前端需要的结构。"""
    fmts: list[dict] = []
    for f in info.get("formats") or []:
        ext = (f.get("ext") or "").lower()
        vcodec = f.get("vcodec")
        acodec = f.get("acodec")
        has_v = bool(vcodec and vcodec != "none")
        # X(Twitter)等的 HLS 变体不填 acodec(None):有视频就视为含音轨,否则会被误判"无音轨"
        proto = f.get("protocol") or ""
        has_a = bool(
            (acodec and acodec != "none")
            or (not has_v and (f.get("abr") or 0) > 0)          # abr>0 的短格式是音频
            or (has_v and acodec is None and proto.startswith("m3u8"))
            or (has_v and acodec is None and proto in ("https", "http"))
        )
        if not has_v and not has_a:
            continue
        # 过滤 storyboard 预览图 / mhtml / DASH manifest 等不可直接下载的类型
        if ext == "mhtml" or proto == "mhtml" or f.get("format_note") == "storyboard":
            continue
        if proto not in ("https", "http", "m3u8_native", "m3u8", "m3u8_url") and "m3u8" not in proto:
            continue
        fmts.append({
            "id": str(f.get("format_id")),
            "ext": ext or "bin",
            "protocol": proto,
            "height": f.get("height"),
            "width": f.get("width"),
            "fps": int(f["fps"]) if f.get("fps") else None,
            "abr": round(f["abr"], 1) if f.get("abr") else None,
            "tbr": round(f["tbr"], 1) if f.get("tbr") else None,
            "filesize": f.get("filesize") or f.get("filesize_approx"),
            "video": has_v,
            "audio": has_a,
            "kind": format_kind(f),
            # 响度均衡(DRC)变体:同码率下默认让位给原声音轨
            "drc": str(f.get("format_id")).endswith("-drc") or "drc" in (f.get("format_note") or "").lower(),
            "note": f.get("format_note") or "",
        })

    # 去重:同画质+同扩展名保留体积更大的一个;HLS 视频变体按画质去重,
    # X 的 https 变体(无编码信息)与对应 HLS 变体视为同类
    seen: dict[tuple, dict] = {}
    for f in fmts:
        if f["video"]:
            key = ("v", f["height"], f["ext"], f["fps"])
        elif f["audio"]:
            key = ("a", round(f["abr"] or f["tbr"] or 0), f["ext"])
        else:
            key = ("x", f["height"], f["ext"])
        old = seen.get(key)
        if old is None or _prefer(new=f, old=old):
            seen[key] = f
    fmts = list(seen.values())

    def group_rank(f: dict) -> int:
        if f["video"] and f["audio"]:
            return 0  # 渐进式(带声音)
        if f["video"]:
            return 1  # 仅视频流(需合并)
        return 2      # 纯音频

    fmts.sort(key=lambda f: (group_rank(f), -(f["height"] or 0), -(f["abr"] or f["tbr"] or 0)))
    for f in fmts:
        f["quality"] = _quality_label(f)
        f["group"] = ("progressive", "video_only", "audio")[group_rank(f)]

    if not fmts:
        raise ParseError("未找到可下载的视频格式(可能是图片图集或不支持的内容类型)")

    # 画面尺寸:优先取视频级信息,否则取面积最大的视频格式(用于前端按竖屏/横屏排封面)
    w, h = info.get("width"), info.get("height")
    if not (w and h):
        sized = [f for f in fmts if f["video"] and f.get("width") and f.get("height")]
        if sized:
            best = max(sized, key=lambda f: f["width"] * f["height"])
            w, h = best["width"], best["height"]

    return {
        "platform": platform,
        "platform_label": PLATFORM_LABELS[platform],
        "id": str(info.get("id") or ""),
        "title": info.get("title") or "未知标题",
        "uploader": info.get("uploader") or info.get("channel") or info.get("uploader_id") or "",
        "duration": info.get("duration"),
        "width": w,
        "height": h,
        "aspect": round(w / h, 4) if (w and h) else None,
        "thumbnail": info.get("thumbnail"),
        "webpage_url": info.get("webpage_url") or url,
        "is_live": bool(info.get("is_live")),
        "formats": fmts,
        "ffmpeg": ffmpeg_available(),
    }
