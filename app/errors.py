"""面向用户的错误类型:全局异常处理器(app.main)把它们转成带中文说明的 JSON。"""
from __future__ import annotations


class ParseError(Exception):
    """解析阶段的错误(HTTP 400)。"""


class DownloadError(Exception):
    """下载阶段的错误(HTTP 502)。"""


class Cancelled(DownloadError):
    """浏览器端已取消下载。"""
