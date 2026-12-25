FROM python:3.12-slim

# 时区：应用按北京时间展示“更新于/真太阳时”，容器默认 UTC 会差 8 小时
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# 先装依赖，利用镜像层缓存
COPY backend/requirements.txt backend/requirements.txt
RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata \
    && ln -snf /usr/share/zoneinfo/$TZ /etc/localtime \
    && echo $TZ > /etc/timezone \
    && pip install -r backend/requirements.txt \
    && rm -rf /var/lib/apt/lists/*

COPY backend ./backend
COPY frontend ./frontend

# SQLite 数据目录（生产环境由 docker-compose 挂载持久卷覆盖）
RUN mkdir -p /app/backend/data

EXPOSE 8000

# SQLite 单写锁：固定 workers=1，多实例请改用 MySQL/Postgres
CMD ["python", "-m", "uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
