# VideoDL - 多平台视频解析下载器
# Copyright (c) 2027 Aidan-996. 以 MIT 许可证发布,详见仓库根目录的 LICENSE。

"""cookies.txt 管理:上传(校验 Netscape 格式)、状态查询、删除。

文件固定存放在项目 data/cookies.txt(见 config),解析时由 yt-dlp 自动加载。
"""
from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, HTTPException, UploadFile

from .. import config

MAX_COOKIES_SIZE = 1024 * 1024  # 1 MB

router = APIRouter()


def validate_netscape(text: str) -> tuple[bool, str]:
    """校验是否为 Netscape cookies.txt 格式(curl / 浏览器扩展导出的标准格式)。"""
    header = False
    entries = 0
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("#"):
            # curl 导出的 HttpOnly 行形如 "#HttpOnly_.domain\tTRUE\t..."
            if s.lower().startswith("#httponly_"):
                parts = s[len("#HttpOnly_"):].split("\t")
                if len(parts) >= 7:
                    entries += 1
            elif "Netscape HTTP Cookie File" in s:
                header = True
            continue
        if len(s.split("\t")) >= 7:
            entries += 1
    if entries == 0:
        if header:
            return False, "cookies 文件里没有任何 cookie 条目,请重新导出"
        return False, (
            "不是有效的 Netscape cookies.txt 格式。"
            "请用浏览器扩展「Get cookies.txt LOCALLY」(Chrome/Edge)或「cookies.txt」(Firefox)导出"
        )
    return True, ""


def cookies_status() -> dict:
    """已上传时返回条目数、大小、更新时间与涉及站点(不返回 cookie 内容)。"""
    if not config.cookies_file():
        return {"exists": False}
    st = config.COOKIES_FILE.stat()
    domains: set[str] = set()
    entries = 0
    try:
        text = config.COOKIES_FILE.read_text("utf-8", errors="replace")
        for line in text.splitlines():
            s = line.strip()
            if not s:
                continue
            if s.lower().startswith("#httponly_"):
                s = s[len("#httponly_"):]
            elif s.startswith("#"):
                continue
            parts = s.split("\t")
            if len(parts) >= 7:
                entries += 1
                domains.add(parts[0].lstrip("."))
    except OSError:
        pass
    return {
        "exists": True,
        "size": st.st_size,
        "updated": dt.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
        "entries": entries,
        "domains": sorted(domains)[:20],
    }


@router.get("/api/cookies")
def get_cookies_status():
    return cookies_status()


@router.post("/api/cookies")
async def upload_cookies(file: UploadFile):
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="文件为空")
    if len(raw) > MAX_COOKIES_SIZE:
        raise HTTPException(status_code=400, detail="文件过大(超过 1MB),请确认导出的是 cookies.txt")
    ok, msg = validate_netscape(raw.decode("utf-8", errors="replace"))
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    config.COOKIES_FILE.write_bytes(raw)
    return {"ok": True, "message": "cookies 已保存,之后解析会自动带上", **cookies_status()}


@router.delete("/api/cookies")
def delete_cookies():
    if config.COOKIES_FILE.is_file():
        config.COOKIES_FILE.unlink()
        return {"ok": True, "deleted": True}
    return {"ok": True, "deleted": False}
