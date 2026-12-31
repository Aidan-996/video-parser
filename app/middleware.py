# VideoDL - 多平台视频解析下载器
# Copyright (c) 2027 Aidan-996. 以 MIT 许可证发布,详见仓库根目录的 LICENSE。

"""ASGI 中间件:访问口令校验、本地网络访问预检放行。"""
from __future__ import annotations

import hmac
from urllib.parse import parse_qs

from fastapi.responses import JSONResponse


class AccessTokenMiddleware:
    """公开部署时的访问口令:/api/* 必须带对口令,/api/health 与跨域预检除外。

    口令放在请求头 X-VideoDL-Token 或查询参数 token 里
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
