# VideoDL 后端镜像 - Copyright (c) 2027 Aidan-996, MIT License

# VideoDL 后端镜像:Python + ffmpeg,可直接部署到 Hugging Face Space、Koyeb、自有服务器等。
# 构建并运行:
#   docker build -t videodl .
#   docker run --rm -p 8300:8300 -e VIDEODL_TOKEN=你的口令 -v videodl-data:/app/data videodl
FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY static ./static

# 多数托管平台(Hugging Face Spaces 等)要求以非 root 运行;data/ 存 cookies 与下载临时文件
RUN useradd -m -u 1000 appuser && mkdir -p data && chown -R appuser /app
USER appuser

ENV UVICORN_HOST=0.0.0.0 UVICORN_PORT=8300
EXPOSE 8300
CMD ["sh", "-c", "uvicorn app.main:app --host ${UVICORN_HOST} --port ${UVICORN_PORT}"]
