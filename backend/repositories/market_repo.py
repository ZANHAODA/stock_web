"""行情缓存的数据访问层：股票池、报价快照、日 K 线与同步时间。"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from ..db.engine import now_text, session
from ..db.schema import (
    MYSQL_KLINE_UPSERT,
    MYSQL_QUOTE_UPSERT,
    MYSQL_SYNC_UPSERT,
    SQLITE_KLINE_UPSERT,
    SQLITE_QUOTE_UPSERT,
    SQLITE_SYNC_UPSERT,
)
from ..settings import settings


def _to_epoch(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.timestamp()
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day).timestamp()
    text = str(value).strip().replace("T", " ")[:19]
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").timestamp()
    except ValueError:
        return None


def list_stocks() -> list[dict[str, Any]]:
    with session() as db:
        rows = db.query(
            """SELECT code, name, market, is_us, is_index, group_name, sort_order
               FROM stocks ORDER BY sort_order, code"""
        )
    return [
        {
            "code": row["code"],
            "name": row["name"],
            "market": row["market"],
            "isUS": bool(row["is_us"]),
            "isIndex": bool(row["is_index"]),
            "group": row["group_name"],
            "sortOrder": row["sort_order"],
        }
        for row in rows
    ]


def get_stock(code: str) -> dict[str, Any] | None:
    with session() as db:
        row = db.query_one(
            "SELECT code, name, market, is_us, is_index FROM stocks WHERE code = ?",
            (code,),
        )
    if not row:
        return None
    return {
        "code": row["code"],
        "name": row["name"],
        "market": row["market"],
        "isUS": bool(row["is_us"]),
        "isIndex": bool(row["is_index"]),
    }


def upsert_quotes(items: list[dict[str, Any]]) -> None:
    if not items:
        return
    now = now_text()
    sql = MYSQL_QUOTE_UPSERT if settings.is_mysql else SQLITE_QUOTE_UPSERT
    with session() as db:
        db.executemany(
            sql,
            [
                (
                    item["code"],
                    item.get("name") or item["code"],
                    item.get("price"),
                    item.get("change"),
                    item.get("changePct"),
                    now,
                )
                for item in items
            ],
        )


def get_quotes(codes: list[str]) -> dict[str, dict[str, Any]]:
    if not codes:
        return {}
    placeholders = ", ".join("?" for _ in codes)
    with session() as db:
        rows = db.query(
            f"""SELECT code, name, price, change_amount, change_pct, updated_at
                FROM stock_quotes WHERE code IN ({placeholders})""",
            tuple(codes),
        )
    return {
        row["code"]: {
            "code": row["code"],
            "name": row["name"],
            "price": row["price"],
            "change": row["change_amount"],
            "changePct": row["change_pct"],
            "updatedAt": str(row["updated_at"]),
        }
        for row in rows
    }


def save_klines(code: str, source: str, items: list[dict[str, Any]]) -> None:
    if not items:
        return
    kline_sql = MYSQL_KLINE_UPSERT if settings.is_mysql else SQLITE_KLINE_UPSERT
    sync_sql = MYSQL_SYNC_UPSERT if settings.is_mysql else SQLITE_SYNC_UPSERT
    rows = [
        (code, item["date"], item["open"], item["high"], item["low"], item["close"], item["volume"])
        for item in items
    ]
    with session() as db:
        db.executemany(kline_sql, rows)
        db.execute(sync_sql, (code, source, now_text()))


def get_klines(code: str, limit: int) -> list[dict[str, Any]]:
    with session() as db:
        rows = db.query(
            """SELECT trade_date, open, high, low, close, volume
               FROM stock_klines WHERE code = ? ORDER BY trade_date DESC LIMIT ?""",
            (code, limit),
        )
    rows.reverse()
    return [
        {
            "date": str(row["trade_date"]),
            "open": float(row["open"]),
            "high": float(row["high"]),
            "low": float(row["low"]),
            "close": float(row["close"]),
            "volume": float(row["volume"]),
        }
        for row in rows
    ]


def get_kline_sync(code: str) -> dict[str, Any] | None:
    with session() as db:
        row = db.query_one(
            "SELECT source, fetched_at FROM kline_sync WHERE code = ?", (code,)
        )
    if not row:
        return None
    return {"source": row["source"], "fetchedAt": _to_epoch(row["fetched_at"])}
