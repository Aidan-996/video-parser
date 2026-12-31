# 视频解析下载器

一个本地运行的多平台视频解析 Web 工具:粘贴 **YouTube / TikTok / X (Twitter) / Instagram** 的视频链接,解析出可用的画质列表,在浏览器里直接下载或预览。核心解析引擎是 [yt-dlp](https://github.com/yt-dlp/yt-dlp),后端 Python + FastAPI,前端原生 HTML/CSS/JS,无需数据库。

## 功能

- ✅ 四平台链接解析,自动展示标题 / 封面 / 作者 / 时长
- ✅ 多画质列表(分辨率、格式、体积),按「带声音 / 高清流 / 音频」分组
- ✅ 多连接并行下载:YouTube CDN 对单连接限速,服务端用 6 连接并行分块拉取,高清合并实测可达 50 MB/s 以上
- ✅ 浏览器直接下载:带声音格式与音频流式转发、支持断点续传(Range);高清流先并行落盘临时目录、本地合并后一次性回传(临时文件自动清理)
- ✅ 解析结果缓存:同一链接 10 分钟内重复下载免重新解析,点击即开始
- ✅ 渐进式 MP4 可在页面内直接预览播放
- ✅ 网页上传 cookies.txt:解析需要登录的内容(X / Instagram 部分内容、YouTube 高清与年龄限制内容)
- ✅ yt-dlp 报错翻译为友好中文提示

## 快速开始

1. 安装 [Python 3.10+](https://www.python.org/downloads/)(安装时勾选 *Add to PATH* 更佳,没有也不影响)
2. (可选,推荐)安装 ffmpeg,用于高清合并下载:
   ```
   winget install ffmpeg
   ```
3. **双击 `run.bat`** —— 首次运行会自动创建虚拟环境并安装依赖,然后启动服务并打开浏览器
4. 访问 [http://127.0.0.1:8300](http://127.0.0.1:8300)

> 手动方式:`python -m venv .venv && .venv\Scripts\pip install -r requirements.txt && .venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8300`

## 使用 cookies(解析需登录的内容)

X、Instagram 的部分内容,以及 YouTube 的高清格式 / 年龄限制内容,不登录无法解析。解决方法:

1. 安装浏览器扩展
   - Chrome / Edge:**Get cookies.txt LOCALLY**
   - Firefox:**cookies.txt**
2. 在浏览器中登录对应网站
3. 在该网站的任意页面上,用扩展导出 **Netscape 格式** 的 `cookies.txt`
4. 打开本工具右上角「⚙ 设置」→「上传 cookies.txt」

文件保存在本机 `data/cookies.txt`,**相当于登录凭证,不要分享给别人**。点击设置里的「删除 cookies」可随时清除。

## API

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/parse` | `{"url": "..."}` → 视频信息 + 格式列表 |
| GET | `/api/download?url=...&fmt=...` | 流式下载(`&inline=true` 内联播放) |
| GET / POST / DELETE | `/api/cookies` | cookies 状态 / 上传(multipart 字段 `file`)/ 删除 |
| GET | `/api/health` | 健康检查(含 ffmpeg 检测) |

完整的交互式文档在服务运行时访问 `/docs`。

## 常见问题

| 现象 | 原因 / 处理 |
|---|---|
| 提示「要求验证登录 / 反机器人风控」 | YouTube 风控,上传 cookies.txt 后重试 |
| X (Twitter) 解析失败「无法读取媒体」 | X 的接口基本要求登录,上传 X 的 cookies.txt 后重试 |
| Instagram 解析失败 | 多数内容需登录,上传 Instagram 的 cookies.txt |
| TikTok 提示「风控/地区限制」 | TikTok 对数据中心 IP 风控严格,建议本机家用网络运行;无效时上传 TikTok cookies |
| 高清格式下载按钮不可用 | 未安装 ffmpeg,`winget install ffmpeg` 后重启 run.bat |
| 网络连接失败 / 域名解析失败 | 访问境外平台需要能正常连通的网络环境 |
| 突然全部解析失败 | 平台接口变动,升级 yt-dlp:`.venv\Scripts\pip install -U yt-dlp` 后重启 |
| 高清合并下载失败(HTTP 403) | 解析出的 CDN 链接时效很短,重新点一次「解析」再下载 |

## 隐私与合规

- 所有解析、下载都在本机完成,服务不把链接转发给任何第三方接口
- 程序仅供个人学习、研究与内容备份使用;下载内容请遵守来源平台的服务条款与版权规定,勿用于商业用途或二次分发
