"""健康检查:页面用它判断服务是否连通,以及 ffmpeg 是否可用。"""
from fastapi import APIRouter

from .. import __version__
from ..ffmpeg import ffmpeg_available

router = APIRouter()


@router.get("/api/health")
def health():
    return {"ok": True, "ffmpeg": ffmpeg_available(), "version": __version__}
