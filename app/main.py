# VideoDL - 多平台视频解析下载器
# Copyright (c) 2027 Aidan-996. 以 MIT 许可证发布,详见仓库根目录的 LICENSE。

"""FastAPI 入口:只负责装配——生命周期、中间件、异常处理、路由挂载、静态前端。

各层实现见:config(配置)/ platform(平台)/ engine(yt-dlp)/ formats(格式标准化)/
downloader(下载子系统)/ routes(接口)。
"""
import asyncio

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import __version__, config
from .downloader.staging import purge_loop, purge_stale_tmp
from .errors import DownloadError, ParseError
from .middleware import AccessTokenMiddleware, LocalNetworkAccessMiddleware
from .routes import api_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    purge_stale_tmp()
    purger = asyncio.create_task(purge_loop())
    try:
        yield
    finally:
        purger.cancel()


app = FastAPI(title="VideoDL 视频解析下载器", version=__version__, docs_url="/docs", redoc_url=None, lifespan=lifespan)


# ---------- 异常 → JSON ----------
@app.exception_handler(ParseError)
async def parse_error_handler(request: Request, exc: ParseError):
    return JSONResponse(status_code=400, content={"ok": False, "error": str(exc)})


@app.exception_handler(DownloadError)
async def download_error_handler(request: Request, exc: DownloadError):
    return JSONResponse(status_code=502, content={"ok": False, "error": str(exc)})


# ---------- 中间件 ----------
# 后添加的中间件在外层:口令校验在最里层,它的 401 响应能带上 CORS 头被页面读到;
# 本地网络访问的放行头则要加在 CORS 预检响应上
_origins, _origin_re = config.cors_origins()
if config.ACCESS_TOKEN:
    app.add_middleware(AccessTokenMiddleware, token=config.ACCESS_TOKEN)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_origin_regex=_origin_re,
    allow_methods=["*"],
    allow_headers=["*"],
    # 允许公网页面(GitHub Pages)访问本机服务:放行浏览器的私有网络访问预检
    allow_private_network=True,
    max_age=3600,
)
app.add_middleware(LocalNetworkAccessMiddleware)


# ---------- 路由与静态前端 ----------
app.include_router(api_router)


class NoCacheStaticFiles(StaticFiles):
    """静态文件总是向服务器重新确认(走 ETag 协商,未改动则 304)。

    StaticFiles 默认不带 Cache-Control,浏览器会按"距上次修改时间的 10%"做启发式缓存,
    本地改动样式 / 脚本后刷新页面可能仍拿到旧文件。
    """

    def file_response(self, *args, **kwargs) -> Response:
        resp = super().file_response(*args, **kwargs)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


STATIC_DIR = config.PROJECT_DIR / "static"
app.mount("/", NoCacheStaticFiles(directory=STATIC_DIR, html=True), name="static")
