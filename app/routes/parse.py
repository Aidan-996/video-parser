# VideoDL - 多平台视频解析下载器
# Copyright (c) 2027 Aidan-996. 以 MIT 许可证发布,详见仓库根目录的 LICENSE。

"""解析路由:POST /api/parse。"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter
from pydantic import BaseModel

from ..engine import extract_info_cached
from ..formats import normalize
from ..platform import validate_url

router = APIRouter()


class ParseRequest(BaseModel):
    url: str


@router.post("/api/parse")
async def parse(payload: ParseRequest):
    url = (payload.url or "").strip()
    platform = validate_url(url)
    info = await asyncio.to_thread(extract_info_cached, url, platform)
    return {"ok": True, "video": normalize(info, platform, url)}
