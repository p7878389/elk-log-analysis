# syntax=docker/dockerfile:1
# 从源码构建 elk-mcp 镜像，构建上下文为仓库根目录（.dockerignore 只放行 scripts/）。推荐用 deploy/build-image.sh，
# 它会打版本标签、推送或导出镜像包，并生成服务器用的部署包；也可以直接：docker build -t elk-mcp .
# 镜像只含 Python 服务与 git，不含 node / gitnexus：部署时由 docker-compose.yml 中的 gitnexus-install
# 用官方 node 镜像装进数据卷并挂载给本容器，gitnexus 的路径与开关也在 compose 中设置（ELK_CODE_GITNEXUS 等）。
# 单独运行镜像时日志查询照常可用，code_* 与 /gitnexus/mcp 不可用。
# 依赖层在前、源码层在后：只改 scripts/ 时复用已缓存的 apt 层。

ARG PYTHON_IMAGE=python:3.12-slim-bookworm
FROM ${PYTHON_IMAGE}
# procps：code_* 用 ps 判断后台索引进程是否仍在运行（slim 镜像默认没有）
# tini：作为 PID 1 转发 SIGTERM（docker stop 立即退出，不必等 10 秒被强杀），并回收 nohup 启动的后台索引进程
RUN apt-get update \
 && apt-get install -y --no-install-recommends git openssh-client ca-certificates tzdata procps tini \
 && rm -rf /var/lib/apt/lists/* \
 && useradd -m -u 10001 elk \
 && mkdir -p /data /config /repos && chown elk:elk /data /repos
COPY scripts/requirements.txt /tmp/elk-requirements.txt
RUN python -m pip install --no-cache-dir -r /tmp/elk-requirements.txt
ENV TZ=Asia/Shanghai \
    XDG_CACHE_HOME=/tmp/cache \
    XDG_CONFIG_HOME=/tmp/config \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    ELK_HTTP_HOST=0.0.0.0 \
    ELK_HTTP_PORT=8765 \
    ELK_CONFIG=/config/envs.json \
    ELK_HTTP_TOKENS_FILE=/data/tokens.json \
    ELK_CODE_CACHE=/data/cache \
    ELK_CODE_ROOT=/repos \
    GITNEXUS_HOME=/data/gitnexus
WORKDIR /app
EXPOSE 8765
VOLUME ["/data"]
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD ["python", "-c", "import os,ssl,urllib.request;c=os.environ.get('ELK_HTTP_CERT');u='%s://127.0.0.1:%s/healthz'%('https' if c else 'http',os.environ['ELK_HTTP_PORT']);urllib.request.urlopen(u,timeout=3,context=ssl._create_unverified_context() if c else None)"]
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["python", "/app/scripts/mcp_http.py"]

COPY scripts/ /app/scripts/
ARG VERSION=dev
ARG VCS_REF=unknown
LABEL org.opencontainers.image.title="elk-mcp" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${VCS_REF}"
USER elk
