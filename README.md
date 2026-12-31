# VideoDL · 视频解析下载器

一个本地运行的多平台视频解析 Web 工具:粘贴 **YouTube / TikTok / X (Twitter) / Instagram** 的视频链接,解析出可用的画质列表,在浏览器里直接下载或预览。核心解析引擎是 [yt-dlp](https://github.com/yt-dlp/yt-dlp),后端 Python + FastAPI,前端原生 HTML/CSS/JS(无构建),无需数据库。

前端同时发布在 GitHub Pages(项目主页):页面是纯静态的,解析与下载由你自己电脑上运行的本地服务完成,不经过任何第三方服务器。

## 功能

- ✅ 四平台链接解析,自动展示封面 / 标题 / 作者 / 时长;分享文案、短链(`youtu.be`、`vt.tiktok.com`)直接粘贴即可
- ✅ 每个分辨率一个选项(自动挑最合适的封装),默认推荐 1080P,带 4K / 2K / HD 徽标与体积估算;更多画质与原声音轨折叠展示
- ✅ MP3 导出:服务端把最佳原声音轨转码为 MP3
- ✅ 任意画质在线预览:点封面即可播放,不必先下载
- ✅ 两步式下载:先「准备」再取文件,按钮上能看到真实的准备进度;在线预览可随意拖动进度条(Range)
- ✅ 多连接并行下载:YouTube CDN 对单连接限速,服务端用 6 连接并行分块拉取,200 MB 的 1080p 视频约 3 秒准备完成
- ✅ 解析结果缓存:同一链接 10 分钟内重复下载免重新解析,点击即开始
- ✅ 网页上传 cookies.txt:解析需要登录的内容(X / Instagram 多数内容、YouTube 年龄限制内容);平台卡片会显示各平台是否已配置 Cookies
- ✅ 解析记录(保存在浏览器本地)、浅色 / 深色主题、手机与平板自适应
- ✅ yt-dlp 报错翻译为友好中文提示,并给出对应操作(上传 Cookies / 重试)

## 快速开始

1. 安装 [Python 3.10+](https://www.python.org/downloads/)(安装时勾选 *Add to PATH* 更佳,没有也不影响)
2. (可选,推荐)安装 ffmpeg,用于高清音轨合并、HLS 转封装与 MP3 转码:
   ```
   winget install ffmpeg
   ```
3. **双击 `run.bat`** —— 首次运行会自动创建虚拟环境并安装依赖,然后启动服务并打开浏览器
4. 访问 [http://127.0.0.1:8300](http://127.0.0.1:8300)

> 手动方式(Windows / macOS / Linux):
> ```
> python -m venv .venv
> .venv\Scripts\pip install -r requirements.txt      # macOS / Linux: .venv/bin/pip
> .venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8300
> ```

## 部署到公网(可选)

GitHub Pages 只托管页面,解析与下载始终需要一个运行本项目的服务。想离开自己电脑也能用,有两种免费做法。**无论哪种,公网可见的服务都必须设置访问口令**(`VIDEODL_TOKEN`),否则任何人都能用你的服务和你上传的 Cookies:

```
set VIDEODL_TOKEN=一段随机字符串
```

设置后,打开页面在右上角「设置 → 访问口令」里填同样的内容即可。

### 方式一:自己电脑 + Cloudflare Tunnel(最稳)

解析仍走这台电脑的家庭宽带,平台风控概率最低;电脑关机服务即停。双击 `tunnel.bat`,按提示设置口令,窗口里会打印一个 `https://xxxx.trycloudflare.com` 地址(每次启动会变),填到网页「设置 → 服务地址」,手机、平板都能用。

### 方式二:Hugging Face Space(不用开电脑)

1. 在 Hugging Face 新建一个 Space,类型选 **Docker**(建议设为私有)
2. 在 Space 的 Settings 里添加变量 `VIDEODL_TOKEN`
3. 在本仓库 Settings → Secrets and variables → Actions 里添加:Variable `HF_SPACE`(形如 `用户名/空间名`)、Secret `HF_TOKEN`(Hugging Face 的写权限令牌)

之后每次推送到 `main`,工作流 `.github/workflows/huggingface.yml` 会自动把后端同步到 Space,地址是 `https://<用户名>-<空间名>.hf.space`。

> 注意:云端主机的 IP 是机房 IP,YouTube、TikTok 对此风控很严,经常要求登录或直接拒绝;X、Instagram 则必须上传 Cookies。方式二的成功率明显低于方式一,空闲一段时间后 Space 还会休眠,首次访问需要等待唤醒。

`Dockerfile` 也可直接用于 Koyeb、自有服务器等任何能跑容器的地方:`docker run -p 8300:8300 -e VIDEODL_TOKEN=... -v videodl-data:/app/data videodl`。

## 部署到 GitHub Pages

仓库自带 GitHub Actions 工作流(`.github/workflows/pages.yml`),把 `static/` 发布为项目主页,推送到 `main` 即自动部署,首次运行会自动开启 Pages。

Pages 上的页面默认连接本机 `http://127.0.0.1:8300` 的本地服务:

1. 先按上面的步骤在本机启动服务
2. 打开 Pages 页面,首次使用时浏览器会弹出「访问本地网络」的授权提示,选择允许
3. 也可以在页面右上角「设置」里把服务地址改成你自己的服务器

服务端只接受以下来源的跨域请求:本机任意端口、`https://aidan-996.github.io`。Fork 后要让自己的 Pages 域名可用,启动服务时设置环境变量 `VIDEODL_ORIGINS`(逗号分隔;设为 `*` 则不限制来源):

```
set VIDEODL_ORIGINS=https://<你的用户名>.github.io
run.bat
```

## 使用 cookies(解析需登录的内容)

X、Instagram 的多数内容,以及 YouTube 的年龄限制内容,不登录无法解析。解决方法:

1. 安装浏览器扩展
   - Chrome / Edge:**Get cookies.txt LOCALLY**
   - Firefox:**cookies.txt**
2. 在浏览器中登录对应网站
3. 在该网站的任意页面上,用扩展导出 **Netscape 格式** 的 `cookies.txt`
4. 打开本工具右上角「设置」→「Cookies」→「上传」

文件保存在本机 `data/cookies.txt`,**相当于登录凭证,不要分享给别人**。设置里可随时删除。

## API

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/parse` | `{"url": "..."}` → 视频信息 + 格式列表(每个格式带 `kind`:direct 直链 / merge 需合并 / remux 需转封装) |
| POST | `/api/prepare` | `{"url": "...", "fmt": "..."}` → 两步式下载第一步:需要 ffmpeg 的格式在此准备好,返回 `href` |
| GET | `/api/file/{job_id}` | 两步式下载第二步:取走准备好的文件(支持 Range,`?inline=true` 内联播放) |
| GET | `/api/download?url=...&fmt=...` | 一步式流式下载;`fmt=mp3` 转码为 MP3,`&inline=true` 内联播放 |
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
| 只能看到低画质 / 没有 MP3 选项 | 未安装 ffmpeg,`winget install ffmpeg` 后重启 run.bat |
| 网络连接失败 / 域名解析失败 | 访问境外平台需要能正常连通的网络环境 |
| 突然全部解析失败 | 平台接口变动,升级 yt-dlp:`.venv\Scripts\pip install -U yt-dlp` 后重启 |
| 高清合并下载失败(HTTP 403) | 解析出的 CDN 链接时效很短,重新点一次「立即解析」再下载 |
| Pages 页面提示「本地服务未连接」 | 本机服务未启动,或浏览器拒绝了「访问本地网络」授权(在地址栏的权限设置里重新允许) |

## 标志

标志是一个线框圆环面(torus):页眉里由 `static/logo.js` 用 canvas 实时绘制,缓慢自转;静态版 `static/logo.svg` 用作 favicon 和无 JS 时的兜底,由 `tools/make_logo.py` 生成(改参数后重新运行即可)。

## 隐私与合规

- 所有解析、下载都在本机完成,服务不把链接转发给任何第三方接口
- 程序仅供个人学习、研究与内容备份使用;下载内容请遵守来源平台的服务条款与版权规定,勿用于商业用途或二次分发
