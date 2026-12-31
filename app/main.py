"""FastAPI 入口:挂载 API 路由与静态前端。"""
import asyncio
import hmac
import os
import shutil
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import parse_qs

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .cookies import router as cookies_router
from .downloader import TMP_ROOT, DownloadError, purge_loop, router as download_router
from .parser import ParseError, ffmpeg_available, router as parse_router

# 允许跨域调用本服务的页面:本机任意端口,以及部署在 GitHub Pages 上的前端。
# 可用环境变量 VIDEODL_ORIGINS 追加(逗号分隔;设为 * 则不限制来源)。
PAGES_ORIGIN = "https://aidan-996.github.io"
LOCAL_ORIGIN_RE = r"http://(127\.0\.0\.1|localhost|\[::1\])(:\d+)?"


def _cors_origins() -> tuple[list[str], str | None]:
    extra = [o.strip() for o in os.environ.get("VIDEODL_ORIGINS", "").split(",") if o.strip()]
    if extra == ["*"]:
        return ["*"], None
    return [PAGES_ORIGIN, *extra], LOCAL_ORIGIN_RE


class LocalNetworkAccessMiddleware:
    """放行新版 Chrome 的"本地网络访问"(Local Network Access)预检。

    旧版的 Private Network Access 由 CORSMiddleware(allow_private_network)处理;
    新版把请求头改名为 Access-Control-Request-Local-Network,这里补上对应的放行头。
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        names = {k.lower() for k, _ in scope.get("headers") or []}
        if b"access-control-request-local-network" not in names:
            return await self.app(scope, receive, send)

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                message["headers"] = [
                    *message.get("headers", []),
                    (b"access-control-allow-local-network", b"true"),
                ]
            await send(message)

        await self.app(scope, receive, send_wrapper)


# 公开部署时的访问口令:设置环境变量 VIDEODL_TOKEN 后,/api/* 必须带对口令。
# 本地自用不设置即可,行为与原来一致。
ACCESS_TOKEN = os.environ.get("VIDEODL_TOKEN", "").strip()


class AccessTokenMiddleware:
    """校验访问口令。口令放在请求头 X-VideoDL-Token 或查询参数 token 里
    (iframe 下载与 <video> 预览无法带自定义请求头,只能走查询参数)。
    """

    def __init__(self, app, token: str):
        self.app = app
        self.token = token.encode()

    async def __call__(self, scope, receive, send):
        if (
            scope["type"] != "http"
            or scope.get("method") == "OPTIONS"          # 跨域预检不带口令
            or not scope.get("path", "").startswith("/api/")
            or scope.get("path") == "/api/health"        # 健康检查公开,页面靠它判断是否连通
        ):
            return await self.app(scope, receive, send)
        supplied = dict(scope.get("headers") or []).get(b"x-videodl-token", b"").decode()
        if not supplied:
            query = parse_qs((scope.get("query_string") or b"").decode("latin-1"))
            supplied = (query.get("token") or [""])[0]
        if not hmac.compare_digest(supplied.encode(), self.token):
            resp = JSONResponse(
                status_code=401,
                content={"ok": False, "error": "访问口令缺失或不正确,请在页面右上角「设置」里填写"},
            )
            return await resp(scope, receive, send)
        return await self.app(scope, receive, send)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 清理上次异常退出遗留的下载临时目录(保留 6 小时内的,避免误删其它实例正在用的目录)
    if TMP_ROOT.exists():
        now = time.time()
        for d in TMP_ROOT.iterdir():
            try:
                if d.is_dir() and now - d.stat().st_mtime > 6 * 3600:
                    shutil.rmtree(d, ignore_errors=True)
            except OSError:
                pass
    # 定时清理两步式下载里过期未取走的成品文件
    purger = asyncio.create_task(purge_loop())
    try:
        yield
    finally:
        purger.cancel()


app = FastAPI(title="VideoDL 视频解析下载器", docs_url="/docs", redoc_url=None, lifespan=lifespan)

_origins, _origin_re = _cors_origins()
# 后添加的中间件在外层:口令校验在最里层,它的 401 响应能带上 CORS 头被页面读到;
# 本地网络访问的放行头则要加在 CORS 预检响应上
if ACCESS_TOKEN:
    app.add_middleware(AccessTokenMiddleware, token=ACCESS_TOKEN)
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


@app.exception_handler(ParseError)
async def parse_error_handler(request: Request, exc: ParseError):
    return JSONResponse(status_code=400, content={"ok": False, "error": str(exc)})


@app.exception_handler(DownloadError)
async def download_error_handler(request: Request, exc: DownloadError):
    return JSONResponse(status_code=502, content={"ok": False, "error": str(exc)})


app.include_router(parse_router)
app.include_router(download_router)
app.include_router(cookies_router)


@app.get("/api/health")
def health():
    return {"ok": True, "ffmpeg": ffmpeg_available()}


class NoCacheStaticFiles(StaticFiles):
    """静态文件总是向服务器重新确认(走 ETag 协商,未改动则 304)。

    StaticFiles 默认不带 Cache-Control,浏览器会按"距上次修改时间的 10%"做启发式缓存,
    本地改动样式/脚本后刷新页面可能仍拿到旧文件。
    """

    def file_response(self, *args, **kwargs) -> Response:
        resp = super().file_response(*args, **kwargs)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
app.mount("/", NoCacheStaticFiles(directory=STATIC_DIR, html=True), name="static")
