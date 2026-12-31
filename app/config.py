# VideoDL - 多平台视频解析下载器
# Copyright (c) 2027 Aidan-996. 以 MIT 许可证发布,详见仓库根目录的 LICENSE。

"""集中管理路径、环境变量与可调常量。

其它模块只从这里读取配置,不各自定义路径或魔法数字。
"""
from __future__ import annotations

import os
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_DIR / "data"
COOKIES_FILE = DATA_DIR / "cookies.txt"
TMP_ROOT = DATA_DIR / "tmp"          # 下载临时目录(并行落盘 / ffmpeg 输出)

# 访问口令:公网部署时设置 VIDEODL_TOKEN,/api/* 必须带对口令;本地自用留空即可
ACCESS_TOKEN = os.environ.get("VIDEODL_TOKEN", "").strip()

# 允许跨域调用本服务的页面来源:本机任意端口,以及部署在 GitHub Pages 上的前端。
# 环境变量 VIDEODL_ORIGINS 可追加(逗号分隔);设为 * 则不限制来源(接口已有口令保护时使用)。
PAGES_ORIGIN = "https://aidan-996.github.io"
LOCAL_ORIGIN_RE = r"http://(127\.0\.0\.1|localhost|\[::1\])(:\d+)?"


def cors_origins() -> tuple[list[str], str | None]:
    """返回 (精确允许的来源列表, 额外允许的来源正则或 None)。"""
    extra = [o.strip() for o in os.environ.get("VIDEODL_ORIGINS", "").split(",") if o.strip()]
    if extra == ["*"]:
        return ["*"], None
    return [PAGES_ORIGIN, *extra], LOCAL_ORIGIN_RE


def cookies_file() -> Path | None:
    """已上传且非空的 cookies.txt 路径;没有则返回 None。"""
    if COOKIES_FILE.is_file() and COOKIES_FILE.stat().st_size > 0:
        return COOKIES_FILE
    return None


# ---- 解析缓存 ----
# 同一链接短期内重复下载时跳过重新解析(CDN 链接几小时内有效,取保守 TTL)
CACHE_TTL = 600          # 秒
CACHE_MAX = 20           # 最多缓存的链接数

# ---- 下载临时文件 ----
JOB_TTL = 900            # 秒:两步式下载的成品超过此时间未被访问即清理
PURGE_INTERVAL = 60      # 秒:清理线程的运行间隔
TMP_MAX_AGE = 6 * 3600   # 秒:启动时清理 data/tmp 下超过此时长的遗留目录(避免误删其它实例正在用的)

# ---- 并行分块下载 ----
# YouTube CDN 对单连接限速,多连接可大幅提速
SEGMENT = 8 * 1024 * 1024            # 每段 8MB
WINDOW = 6                           # 同时在途的段数
RETRIES = 3                          # 单段重试次数
PARALLEL_MIN_SIZE = 4 * 1024 * 1024  # 小于此大小的文件不值得并行
CHUNK = 256 * 1024                   # 流式转发的块大小

# ---- ffmpeg ----
FFMPEG_TIMEOUT = 600                 # 秒:本地合并 / 转封装 / 转码的最长耗时
PIPE_FIRST_CHUNK_TIMEOUT = 25        # 秒:管道模式下等待 ffmpeg 首块输出的最长时间
