"""数据库引擎：连接、事务、初始化与探活。

连接方式由 DATABASE_URL（或 MYSQL_URL）环境变量决定：
    mysql+pymysql://user:password@host:3306/stock_web?charset=utf8mb4
未配置时退化为 backend/data/stock_web.db，本地开发零配置。

本模块只负责“怎么连、怎么建表、怎么写种子数据”，
具体业务表的读写在 repositories/ 中实现。
"""

from __future__ import annotations

import contextlib
import json
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import unquote, urlparse

from ..seeds import KNOWLEDGE_ARTICLES, SEED_ARTICLES, STOCK_SEED
from ..settings import settings
from .schema import MYSQL_SCHEMA, SQLITE_SCHEMA

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
SQLITE_PATH = DATA_DIR / "stock_web.db"

_DB_NAME_RE = re.compile(r"[^0-9A-Za-z_]")


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _mysql_params() -> dict[str, Any]:
    raw = settings.database_url
    for prefix in ("mysql+pymysql://", "mysql://"):
        if raw.lower().startswith(prefix):
            raw = raw[len(prefix):]
            break
    parsed = urlparse("mysql://" + raw)
    return {
        "host": parsed.hostname or "127.0.0.1",
        "port": parsed.port or 3306,
        "user": unquote(parsed.username or "root"),
        "password": unquote(parsed.password or ""),
        "database": (parsed.path or "").lstrip("/"),
    }


def _mysql_connect():
    import pymysql

    params = _mysql_params()
    common = {
        "host": params["host"],
        "port": params["port"],
        "user": params["user"],
        "password": params["password"],
        "charset": "utf8mb4",
        "cursorclass": pymysql.cursors.DictCursor,
        "autocommit": False,
        "connect_timeout": 8,
        "read_timeout": 20,
        "write_timeout": 20,
    }
    database = params["database"]
    try:
        return pymysql.connect(database=database, **common)
    except pymysql.err.OperationalError as exc:
        # 1049：库不存在，自动创建后重连，省去手动建库
        if exc.args and exc.args[0] == 1049 and database:
            safe_name = _DB_NAME_RE.sub("", database)
            server = pymysql.connect(**common)
            try:
                with server.cursor() as cursor:
                    cursor.execute(
                        f"CREATE DATABASE IF NOT EXISTS `{safe_name}` "
                        "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
                    )
                server.commit()
            finally:
                server.close()
            return pymysql.connect(database=database, **common)
        raise


class Session:
    """屏蔽 sqlite / mysql 差异：统一使用 ? 占位符，返回 dict 行。"""

    def __init__(self) -> None:
        self.engine = "mysql" if settings.is_mysql else "sqlite"
        if self.engine == "mysql":
            self._conn = _mysql_connect()
        else:
            SQLITE_PATH.parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(SQLITE_PATH, timeout=10)
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA foreign_keys = ON")

    def _sql(self, sql: str) -> str:
        return sql.replace("?", "%s") if self.engine == "mysql" else sql

    def _cursor(self, sql: str, params: tuple):
        cursor = self._conn.cursor()
        cursor.execute(self._sql(sql), params)
        return cursor

    def query(self, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
        cursor = self._cursor(sql, params)
        rows = cursor.fetchall()
        cursor.close()
        return [dict(row) for row in rows]

    def query_one(self, sql: str, params: tuple = ()) -> dict[str, Any] | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def execute(self, sql: str, params: tuple = ()) -> int:
        cursor = self._cursor(sql, params)
        affected = cursor.rowcount
        cursor.close()
        return affected

    def execute_insert(self, sql: str, params: tuple = ()) -> int:
        cursor = self._cursor(sql, params)
        last_id = cursor.lastrowid
        cursor.close()
        return int(last_id or 0)

    def executemany(self, sql: str, rows: list[tuple]) -> None:
        if not rows:
            return
        cursor = self._conn.cursor()
        cursor.executemany(self._sql(sql), rows)
        cursor.close()

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()


@contextlib.contextmanager
def session() -> Iterator[Session]:
    db = Session()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def init_db() -> None:
    """建表并幂等写入种子数据；已有数据不会被覆盖或重复插入。"""
    if not settings.is_mysql:
        DATA_DIR.mkdir(parents=True, exist_ok=True)

    schema = MYSQL_SCHEMA if settings.is_mysql else SQLITE_SCHEMA
    with session() as db:
        for ddl in schema:
            db.execute(ddl)

        # 按标题对齐种子数据：已存在的非自定义文章会同步内容（便于持续完善知识点），
        # 新增标题则插入。用户自己创建的文章（is_custom=1）不受影响。
        existing_titles = {row["title"] for row in db.query("SELECT title FROM articles")}
        for item in [*SEED_ARTICLES, *KNOWLEDGE_ARTICLES]:
            tags = json.dumps(item["tags"], ensure_ascii=False)
            if item["title"] in existing_titles:
                db.execute(
                    """UPDATE articles
                          SET category = ?, summary = ?, content = ?, tags = ?, `date` = ?, read_time = ?
                        WHERE title = ? AND is_custom = 0""",
                    (
                        item["category"],
                        item["summary"],
                        item["content"],
                        tags,
                        item["date"],
                        item["read_time"],
                        item["title"],
                    ),
                )
                continue
            db.execute(
                """INSERT INTO articles (category, title, summary, content, tags, `date`, read_time, is_custom)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 0)""",
                (
                    item["category"],
                    item["title"],
                    item["summary"],
                    item["content"],
                    tags,
                    item["date"],
                    item["read_time"],
                ),
            )
            existing_titles.add(item["title"])

        if db.query_one("SELECT COUNT(*) AS total FROM stocks")["total"] == 0:
            for item in STOCK_SEED:
                db.execute(
                    """INSERT INTO stocks (code, name, market, is_us, is_index, group_name, sort_order)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        item["code"],
                        item["name"],
                        item["market"],
                        item["is_us"],
                        item["is_index"],
                        item["group"],
                        item["sort"],
                    ),
                )


def backend_name() -> str:
    if settings.is_mysql:
        params = _mysql_params()
        return f"mysql://{params['host']}:{params['port']}/{params['database']}"
    return f"sqlite://{SQLITE_PATH}"


def ping() -> tuple[bool, str]:
    """探活：实际执行一次查询，用于 /api/health 端到端确认数据库连通性。"""
    try:
        with session() as db:
            db.query_one("SELECT 1 AS ok")
        return True, "ok"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)
