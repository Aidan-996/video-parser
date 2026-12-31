# VideoDL - 多平台视频解析下载器
# Copyright (c) 2027 Aidan-996. 以 MIT 许可证发布,详见仓库根目录的 LICENSE。

"""面向用户的错误类型:全局异常处理器(app.main)把它们转成带中文说明的 JSON。"""
from __future__ import annotations


class ParseError(Exception):
    """解析阶段的错误(HTTP 400)。"""


class DownloadError(Exception):
    """下载阶段的错误(HTTP 502)。"""


class Cancelled(DownloadError):
    """浏览器端已取消下载。"""
