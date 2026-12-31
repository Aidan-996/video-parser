# VideoDL - 多平台视频解析下载器
# Copyright (c) 2027 Aidan-996. 以 MIT 许可证发布,详见仓库根目录的 LICENSE。

"""下载子系统:并行拉取、ffmpeg 合并 / 转封装 / 转码、落盘作业与路由。"""
from .router import router

__all__ = ["router"]
