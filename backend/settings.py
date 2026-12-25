"""运行期配置：数据库连接串与行情缓存策略，均可用环境变量覆盖。

云 MySQL 示例：
    set DATABASE_URL=mysql+pymysql://root:密码@8.156.xx.xx:3306/stock_web?charset=utf8mb4
未配置 DATABASE_URL / MYSQL_URL 时自动使用本地 SQLite（backend/data/stock_web.db）。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv() -> None:
    """读取 backend/.env（或项目根 .env），已存在的系统环境变量优先。"""
    here = Path(__file__).resolve().parent
    for candidate in (here / ".env", here.parent / ".env"):
        if not candidate.is_file():
            continue
        for raw_line in candidate.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value
        break


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    database_url: str
    quote_ttl: float  # 实时报价内存缓存
    kline_ttl: float  # K 线内存缓存
    kline_db_ttl: float  # K 线数据库缓存（超过则回源刷新）

    @property
    def is_mysql(self) -> bool:
        url = self.database_url.lower()
        return url.startswith("mysql://") or url.startswith("mysql+pymysql://")


def load_settings() -> Settings:
    _load_dotenv()
    database_url = (os.getenv("DATABASE_URL") or os.getenv("MYSQL_URL") or "").strip()
    return Settings(
        database_url=database_url,
        quote_ttl=_env_float("QUOTE_TTL_SECONDS", 8.0),
        kline_ttl=_env_float("KLINE_TTL_SECONDS", 60.0),
        kline_db_ttl=_env_float("KLINE_DB_TTL_SECONDS", 900.0),
    )


settings = load_settings()
