# syntax=docker/dockerfile:1.6
# ── builder ──
# 编译扩展 (pandas/numpy/pyarrow) 需要 gcc/g++; wheel 一旦打好运行时就不再需要
FROM python:3.11-slim AS builder
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc g++ && rm -rf /var/lib/apt/lists/*
# requirements.lock 是 conda pip freeze (含 file:///C:/... 本地路径), Linux builder
# 上不可用; 依赖改从 pyproject extras 直接拉 PyPI (版本浮动, 见 docs/issues/0008 B1)
COPY requirements.txt pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir --upgrade pip && \
    pip wheel --no-cache-dir --wheel-dir=/wheels \
    ".[data,autogen]" && \
    pip install --no-cache-dir --no-index --find-links=/wheels \
    ".[data,autogen]"

# ── runtime ──
# slim 基础镜像 + 不用 root 运行 + 健康检查
FROM python:3.11-slim AS runtime
WORKDIR /app
RUN useradd --create-home --shell /bin/bash ata && \
    mkdir -p /app/data/cache /app/data/results && \
    chown -R ata:ata /app
USER ata
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

COPY --from=builder /usr/local/lib/python3.11/site-packages /usr/local/lib/python3.11/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin
COPY --chown=ata:ata src ./src
COPY --chown=ata:ata pyproject.toml ./
COPY --chown=ata:ata README.md ./

EXPOSE 8766
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import httpx; httpx.get('http://127.0.0.1:8766/healthz', timeout=3).raise_for_status()" || exit 1

ENTRYPOINT ["python", "-m", "advanced_trading_agent.web.console"]
CMD ["--host", "0.0.0.0", "--port", "8766"]
