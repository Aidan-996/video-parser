<div align="center">

<img src="static/logo.svg" width="96" alt="VideoDL">

# VideoDL

**多平台视频解析下载器** —— 粘贴 YouTube / TikTok / X (Twitter) / Instagram 的视频链接，选择画质或 MP3，浏览器直接下载。

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=fff)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=fff)](https://fastapi.tiangolo.com/)
[![yt-dlp](https://img.shields.io/badge/engine-yt--lp-FF0000?logo=youtube&logoColor=fff)](https://github.com/yt-dlp/yt-dlp)
[![License](https://img.shields.io/badge/License-MIT-4c1)](LICENSE)
[![GitHub Pages](https://img.shields.io/badge/官网-GitHub%20Pages-222?logo=githubpages&logoColor=fff)](https://aidan-996.github.io/video-parser/)

[官网](https://aidan-996.github.io/video-parser/) · [截图](#截图) · [快速开始](#快速开始) · [部署](#部署) · [项目结构](#项目结构) · [常见问题](#常见问题) · [许可与版权](#许可与版权)

</div>

本地运行、开源、无数据库。核心解析引擎是 [yt-dlp](https://github.com/yt-dlp/yt-dlp)，后端 Python + FastAPI，前端原生 HTML / CSS / JS（无构建步骤）。视频流只在你自己的电脑与平台 CDN 之间传输，不经过任何第三方服务器。

## 特性

- **四平台解析**：YouTube（含 Shorts）、TikTok（含分享短链）、X (Twitter) 推文视频、Instagram（Reels / 帖子）。分享文案直接粘贴，自动提取链接
- **每个分辨率一个选项**：自动挑最合适的封装，默认推荐 1080P，带 4K / 2K / HD 徽标与体积估算；更多画质与原声音轨折叠展示
- **任意画质在线预览**：点封面即可播放，不必先下载
- **MP3 导出**：服务端把最佳原声音轨转码为 MP3
- **多连接加速**：6 连接并行分块拉取，200 MB 的 1080p 视频约 3 秒准备完成；两步式下载，按钮上能看到真实的准备进度
- **Cookies 管理**：网页上传 cookies.txt，解析需要登录的内容；平台卡片显示各平台是否已配置
- **体验细节**：解析记录、浅色 / 深色主题、手机与平板自适应、报错翻译成可操作的中文提示
- **可公网部署**：Docker 镜像、Cloudflare Tunnel 脚本、Hugging Face Space 同步工作流，带访问口令保护

## 截图

### 应用界面

| 解析完成：每个分辨率一个选项 | 点封面即可在线预览 |
|---|---|
| ![解析完成后的界面](docs/screenshots/home.png) | ![在线预览](docs/screenshots/preview.png) |
| **深色主题** | **手机端** |
| ![深色主题](docs/screenshots/dark.png) | <img src="docs/screenshots/mobile.png" width="320" alt="手机端"> |

### 官网

首屏之下，[官网](https://aidan-996.github.io/video-parser/)用两个区块说明「为什么用 VideoDL」：

![官网「特色」区块：六张功能卡片](docs/screenshots/site-features.png)

![官网「和其他方式比一比」区块](docs/screenshots/site-compare.png)

## 快速开始

1. 安装 [Python 3.11+](https://www.python.org/downloads/)
2. （推荐）安装 ffmpeg，用于高清音轨合并、HLS 转封装与 MP3 转码：`winget install ffmpeg`（macOS：`brew install ffmpeg`）
3. **Windows 双击 `run.bat`** —— 首次运行自动创建虚拟环境并安装依赖，然后启动服务并打开浏览器

> 手动方式（Windows / macOS / Linux）：
> ```bash
> python -m venv .venv
> .venv/bin/pip install -r requirements.txt        # Windows: .venv\Scripts\pip
> .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8300
> ```

打开 <http://127.0.0.1:8300>，粘贴链接，点「立即解析」。

## 使用说明

| 操作 | 说明 |
|---|---|
| 解析 | 粘贴链接或整段分享文案，「粘贴」按钮可直接读剪贴板；也支持 `?url=<链接>` 直接打开 |
| 下载 | 选分辨率后点「立即下载」；需要合并的高清格式会先显示「拉取并合并」进度，再交给浏览器下载 |
| 预览 | 点封面在线播放当前所选画质，可随意拖动进度条 |
| MP3 | 格式列表里的「MP3 · 音频」，由最佳原声音轨转码 |
| Cookies | 右上角「设置 → Cookies」上传 `cookies.txt`（[导出方法](#使用-cookies解析需登录的内容)），只保存在本机 `data/` 目录 |
| 解析记录 | 右上角时钟图标，保存在浏览器本地，点击可重新解析 |

## 部署

前端同时发布在 GitHub Pages 作为[官网](https://aidan-996.github.io/video-parser/)。页面是纯静态的，解析与下载需要一个运行本项目的服务。

### GitHub Pages（前端官网）

仓库自带工作流 `.github/workflows/pages.yml`，把 `static/` 发布到 Pages，推送到 `main` 即自动部署，首次运行会自动开启 Pages。

### 自己电脑 + Cloudflare Tunnel（最稳）

解析仍走这台电脑的家庭宽带，平台风控概率最低；电脑关机服务即停。双击 `tunnel.bat`，按提示设置口令，窗口里会打印一个 `https://xxxx.trycloudflare.com` 地址（每次启动会变），填到网页「设置 → 服务地址」即可，手机、平板都能用。

### Hugging Face Space（不用开电脑）

1. 在 Hugging Face 新建一个 Space，类型选 **Docker**（建议设为私有），在 Space 的 Settings 里添加变量 `VIDEODL_TOKEN`
2. 在本仓库 Settings → Secrets and variables → Actions 里添加：Variable `HF_SPACE`（形如 `用户名/空间名`）、Secret `HF_TOKEN`（Hugging Face 的写权限令牌）

之后每次推送到 `main`，工作流 `.github/workflows/huggingface.yml` 会自动把后端同步到 Space。

> 云端主机的 IP 是机房 IP，YouTube、TikTok 对此风控很严，经常要求登录或直接拒绝；X、Instagram 则必须上传 Cookies。这种部署的成功率明显低于本机 + 隧道，空闲一段时间后 Space 还会休眠。

### 访问口令与来源

公网可见的服务**必须**设置访问口令，否则任何人都能用你的服务和你上传的 Cookies：

```bash
set VIDEODL_TOKEN=一段随机字符串      # macOS / Linux: export VIDEODL_TOKEN=...
```

设置后在页面右上角「设置 → 访问口令」里填同样的内容。服务端默认只接受本机与 `https://aidan-996.github.io` 的跨域请求；Fork 后要让自己的 Pages 域名可用，启动时设置 `VIDEODL_ORIGINS`（逗号分隔；设为 `*` 则不限制来源，接口已有口令保护时使用）。

`Dockerfile` 也可用于任何能跑容器的地方：`docker run -p 8300:8300 -e VIDEODL_TOKEN=... -v videodl-data:/app/data videodl`。

## 项目结构

```
video-parser/
├── app/
│   ├── main.py            # 应用装配：生命周期、中间件、异常处理、路由与静态文件挂载
│   ├── config.py          # 路径、环境变量、可调常量（其它模块只从这里读配置）
│   ├── errors.py          # ParseError / DownloadError（面向用户的错误）
│   ├── middleware.py      # 访问口令校验、本地网络访问预检放行
│   ├── platform.py        # 平台白名单、URL 校验、TikTok 短链展开
│   ├── ffmpeg.py          # ffmpeg 定位与子进程封装
│   ├── engine.py          # yt-dlp 调用、报错翻译、解析缓存
│   ├── formats.py         # 格式标准化：过滤、去重、排序、分类
│   ├── downloader/        # 下载子系统
│   │   ├── http.py        #   并行分块拉取、直链流式转发（Range 透传）
│   │   ├── merge.py       #   合并 / 转封装 / MP3 转码（落盘优先，管道回退）
│   │   ├── staging.py     #   落盘成品与作业表（TTL 清理）
│   │   └── router.py      #   /api/download /api/prepare /api/file/{id}
│   └── routes/            # 其余接口：parse / cookies / health
├── static/                # 前端与官网：原生 HTML / CSS / JS，无构建（img/ 为官网画廊用的截图）
├── tools/make_logo.py     # 生成 logo.svg
├── docs/screenshots/      # README 截图
├── .github/workflows/     # Pages 发布、Hugging Face Space 同步
├── run.bat / tunnel.bat   # 本地启动 / 内网穿透
├── Dockerfile
├── pyproject.toml         # 包元数据(名称、版本、许可证、依赖)
├── requirements.txt
└── LICENSE                # MIT
```

依赖方向自上而下：`config → errors → platform / ffmpeg → engine → formats → downloader → routes → main`，每一层只依赖更底层的模块。

```mermaid
flowchart LR
    B[浏览器<br/>static/ 原生 JS]
    R[routes<br/>parse · cookies · health]
    D[downloader.router]
    E[engine<br/>yt-dlp + 缓存]
    F[formats<br/>格式标准化]
    H[downloader.http<br/>并行分块 · 直链转发]
    M[downloader.merge<br/>合并 · 转封装 · MP3]
    S[downloader.staging<br/>落盘作业]
    FF[ffmpeg]
    Y[平台 CDN]

    B -->|POST /api/parse| R --> E --> F --> B
    B -->|POST /api/prepare| D
    B -->|GET /api/download| D
    D --> H --> Y
    D --> M --> FF
    M --> S
    B -->|"GET /api/file/{id}"| S
```

下载时的取文件策略：

- **direct**（直链自带音轨 / 纯音频）：多连接并行分块流式回传；带 Range 的请求（预览、断点续传）单连接透传
- **merge / remux**（仅视频流 / HLS）：先并行拉取到临时目录 → ffmpeg 本地合并或转封装 → 浏览器凭 `job_id` 取走；无法落盘时回退为 ffmpeg 管道流式输出

## API

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/parse` | `{"url": "..."}` → 视频信息 + 格式列表（每个格式带 `kind`：direct / merge / remux） |
| POST | `/api/prepare` | `{"url": "...", "fmt": "..."}` → 两步式下载第一步：需要 ffmpeg 的格式在此准备好，返回 `href` |
| GET | `/api/file/{job_id}` | 两步式下载第二步：取走准备好的文件（支持 Range，`?inline=true` 内联播放） |
| GET | `/api/download?url=...&fmt=...` | 一步式流式下载；`fmt=mp3` 转码为 MP3，`&inline=true` 内联播放 |
| GET / POST / DELETE | `/api/cookies` | cookies 状态 / 上传（multipart 字段 `file`）/ 删除 |
| GET | `/api/health` | 健康检查（ffmpeg 是否可用、版本） |

完整的交互式文档在服务运行时访问 `/docs`。

## 使用 cookies（解析需登录的内容）

X、Instagram 的多数内容，以及 YouTube 的年龄限制内容，不登录无法解析：

1. 安装浏览器扩展：Chrome / Edge 用 **Get cookies.txt LOCALLY**，Firefox 用 **cookies.txt**
2. 在浏览器中登录对应网站，在该网站任意页面上用扩展导出 **Netscape 格式**的 `cookies.txt`
3. 打开本工具右上角「设置 → Cookies → 上传」

文件保存在本机 `data/cookies.txt`，**相当于登录凭证，不要分享给别人**，设置里可随时删除。

## 常见问题

| 现象 | 原因 / 处理 |
|---|---|
| 提示「要求验证登录 / 反机器人风控」 | YouTube 风控，上传 cookies.txt 后重试 |
| X (Twitter) 解析失败「无法读取媒体」 | X 的接口基本要求登录，上传 X 的 cookies.txt 后重试 |
| Instagram 解析失败 | 多数内容需登录，上传 Instagram 的 cookies.txt |
| TikTok 提示「风控 / 地区限制」 | TikTok 对数据中心 IP 风控严格，建议本机家用网络运行；无效时上传 TikTok cookies |
| 只能看到低画质 / 没有 MP3 选项 | 未安装 ffmpeg，安装后重启 `run.bat` |
| 网络连接失败 / 域名解析失败 | 访问境外平台需要能正常连通的网络环境 |
| 突然全部解析失败 | 平台接口变动，升级 yt-dlp：`.venv\Scripts\pip install -U yt-dlp` 后重启 |
| 高清合并下载失败（HTTP 403） | 解析出的 CDN 链接时效很短，重新点一次「立即解析」再下载 |
| Pages 页面提示「本地服务未连接」 | 本机服务未启动，或浏览器拒绝了「访问本地网络」授权（在地址栏的权限设置里重新允许） |

## 隐私与合规

- 所有解析、下载都在本机完成，服务不把链接转发给任何第三方接口
- 本项目仅供个人学习、研究与内容备份使用；下载内容请遵守来源平台的服务条款与版权规定，勿用于商业用途或二次分发

## 许可与版权

- **代码**:以 [MIT License](LICENSE) 开源,© 2027 Aidan-996。可自由使用、修改、分发(含商用),只需在副本中保留版权声明与许可证文本。
- **项目标志与截图**(`static/logo.svg`、`docs/screenshots/`、`static/img/`):随本项目一并以 MIT 许可发布。
- **第三方组件**(各自的许可证,均允许商用再分发):

  | 组件 | 用途 | 许可证 |
  |---|---|---|
  | [yt-dlp](https://github.com/yt-dlp/yt-dlp) | 解析引擎 | [Unlicense](https://github.com/yt-dlp/yt-dlp/blob/master/LICENSE)(公有领域) |
  | [FastAPI](https://github.com/fastapi/fastapi) / [Starlette](https://github.com/encode/starlette) | Web 框架 | MIT / BSD-3-Clause |
  | [httpx](https://github.com/encode/httpx) / [uvicorn](https://github.com/encode/uvicorn) | HTTP 客户端 / 服务器 | BSD-3-Clause |
  | [pydantic](https://github.com/pydantic/pydantic) | 请求校验 | MIT |
  | [curl_cffi](https://github.com/lexiforest/curl_cffi) | 浏览器 TLS 模拟(TikTok 等) | MIT |
  | [FFmpeg](https://ffmpeg.org) | 合并、转封装、转码(外部程序) | LGPL-2.1+ / GPL-2.0+(取决于构建) |

- **商标声明**:YouTube、TikTok、X (Twitter)、Instagram 的名称与标志归其各自所有者所有。本项目是独立的开源工具,与上述平台无关联,也未获其背书。
- **下载的内容**:本许可证只覆盖本项目的代码与素材,不涵盖通过它下载的任何视频或音频;这些内容受来源平台的服务条款与当地版权法约束。
