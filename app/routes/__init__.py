# VideoDL - 多平台视频解析下载器
# Copyright (c) 2027 Aidan-996. 以 MIT 许可证发布,详见仓库根目录的 LICENSE。

"""所有 API 路由的汇总:main 只挂载这一个 router。"""
from fastapi import APIRouter

from ..downloader import router as download_router
from .cookies import router as cookies_router
from .health import router as health_router
from .parse import router as parse_router

api_router = APIRouter()
api_router.include_router(health_router)
api_router.include_router(parse_router)
api_router.include_router(download_router)
api_router.include_router(cookies_router)
