"""FastAPI 入口:挂载 API 路由与静态前端。"""
import shutil
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .cookies import router as cookies_router
from .downloader import TMP_ROOT, DownloadError, router as download_router
from .parser import ParseError, ffmpeg_available, router as parse_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 清理上次异常退出遗留的下载临时目录(保留 6 小时内的)
    if TMP_ROOT.exists():
        now = time.time()
        for d in TMP_ROOT.iterdir():
            try:
                if d.is_dir() and now - d.stat().st_mtime > 6 * 3600:
                    shutil.rmtree(d, ignore_errors=True)
            except OSError:
                pass
    yield


app = FastAPI(title="视频解析下载器", docs_url="/docs", redoc_url=None, lifespan=lifespan)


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


STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
