"""行情数据源封装：实时报价 + 日 K 线，并写入数据库做持久缓存。

数据源分工：
- 实时快照（A股 / 美股 / 指数）：腾讯财经 qt.gtimg.cn
- A股个股日 K：同花顺 d.10jqka.com.cn（不复权），失败回退腾讯（前复权）
- A股指数日 K：腾讯
- 美股个股日 K：新浪财经（腾讯美股 K 线只返回单日，不可用）

缓存策略：内存 TTL（秒级） -> 数据库 TTL（15 分钟） -> 回源上游；上游异常时
依次回退到数据库快照与内存旧值，保证前端始终有数据可看。
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from datetime import datetime
from typing import Any, Callable, Coroutine

import httpx

from .repositories import market_repo
from .settings import settings

QUOTE_URL = "https://qt.gtimg.cn/q="
TENCENT_KLINE_URL = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
THS_KLINE_URL = "https://d.10jqka.com.cn/v6/line/hs_{symbol}/01/last.js"
SINA_US_KLINE_URL = "https://stock.finance.sina.com.cn/usstock/api/json_v2.php/US_MinKService.getDailyK"
EASTMONEY_SECTOR_URL = "https://push2.eastmoney.com/api/qt/clist/get"

# K 线周期：周线 / 月线由日线合并而来（美股），A股与指数直接向腾讯请求对应周期
PERIOD_LABELS = {"day": "日线", "week": "周线", "month": "月线"}

# 板块热点：东方财富板块列表（行业板块 / 概念板块），按涨跌幅降序
SECTOR_SOURCES = {
    "industry": ("m:90+t:2+f:!50", "行业板块"),
    "concept": ("m:90+t:3+f:!50", "概念板块"),
}
SECTOR_FIELDS = "f2,f3,f12,f14,f62,f104,f105,f128,f136,f140"

# 新浪板块备用源：行业板块 / 概念板块（GBK 编码，返回 JS 变量包裹的 JSON）
SINA_SECTOR_URLS = {
    "industry": "https://vip.stock.finance.sina.com.cn/q/view/newSinaHy.php",
    "concept": "https://money.finance.sina.com.cn/q/view/newFLJK.php?param=class",
}

# 新浪全市场 / 板块成分股行情（node=hs_a 为全部A股，new_xxx / gn_xxx 为板块）
SINA_STOCK_LIST_URL = (
    "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
    "Market_Center.getHQNodeData"
)
SINA_STOCK_COUNT_URL = (
    "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
    "Market_Center.getHQNodeStockCount"
)
SINA_SUGGEST_URL = "https://suggest3.sinajs.cn/suggest/type=11"

REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
    ),
    "Referer": "https://gu.qq.com/",
}
THS_HEADERS = {
    "User-Agent": REQUEST_HEADERS["User-Agent"],
    "Referer": "https://stockpage.10jqka.com.cn/",
}
EASTMONEY_HEADERS = {
    "User-Agent": REQUEST_HEADERS["User-Agent"],
    "Referer": "https://quote.eastmoney.com/",
}
SINA_SECTOR_HEADERS = {
    "User-Agent": REQUEST_HEADERS["User-Agent"],
    "Referer": "https://finance.sina.com.cn/",
}

# 首页指数条与“主要指数行情”默认展示的标的
INDEX_CODES = ["000001.SH", "399001.SZ", "399006.SZ", "000300.SH", "SPX", "NDX", "DJI"]

# 特殊代码映射（美股指数在腾讯的代码并不等于常见简称）
SPECIAL_CODES = {
    "SPX": "us.INX",  # 标普 500
    "NDX": "us.IXIC",  # 纳斯达克综合指数
    "DJI": "us.DJI",  # 道琼斯工业指数
    "VIX": "us.VIX",  # 恐慌指数
}

# 指数标的：走腾讯 K 线，不进同花顺
_INDEX_SOURCE_CODES = {
    "sh000001",
    "sz399001",
    "sz399006",
    "sh000300",
    "us.INX",
    "us.IXIC",
    "us.DJI",
    "us.VIX",
}

_QUOTE_TTL = settings.quote_ttl
_KLINE_TTL = settings.kline_ttl
_QUOTE_PERSIST_INTERVAL = 60.0  # 报价快照落库节流（秒）
_SECTOR_TTL = 60.0  # 板块热点内存缓存（秒）

_JSONP_PATTERN = re.compile(r"^[^(]*\((.*)\)\s*;?\s*$", re.S)

_client: httpx.AsyncClient | None = None
_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_locks: dict[str, asyncio.Lock] = {}
_last_quote_persist = 0.0


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def to_source_code(code: str) -> str:
    """统一代码 -> 数据源代码，例如 600519.SH -> sh600519，NVDA -> usNVDA。"""
    raw = code.strip().upper()
    if not raw:
        raise ValueError("股票代码不能为空")

    if raw in SPECIAL_CODES:
        return SPECIAL_CODES[raw]

    if "." in raw:
        symbol, suffix = raw.split(".", 1)
        if suffix == "SH":
            return f"sh{symbol.zfill(6)}"
        if suffix == "SZ":
            return f"sz{symbol.zfill(6)}"
        raise ValueError(f"不支持的交易所后缀：{code}")

    if raw.isalpha():
        return f"us{raw}"
    if raw.isdigit():
        symbol = raw.zfill(6)
        return f"sh{symbol}" if symbol.startswith("6") else f"sz{symbol}"
    raise ValueError(f"无法识别的股票代码：{code}")


def _is_us(source_code: str) -> bool:
    return source_code.startswith("us")


def _market_label(source_code: str) -> str:
    if source_code.startswith("sh"):
        return "A股 · 上交所"
    if source_code.startswith("sz"):
        return "A股 · 深交所"
    if source_code.startswith("us."):
        return "美股 · 指数"
    return "美股 · NASDAQ/NYSE"


def _num(value: Any) -> float | None:
    try:
        if value in (None, "", "-"):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _http() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(
            timeout=httpx.Timeout(10.0),
            headers=REQUEST_HEADERS,
            follow_redirects=True,
        )
    return _client


async def close_http_client() -> None:
    global _client
    if _client is not None and not _client.is_closed:
        await _client.aclose()
    _client = None


def _remember(key: str, payload: dict[str, Any]) -> dict[str, Any]:
    _cache[key] = (time.monotonic(), payload)
    return payload


# ---------------------------------------------------------------- 实时报价


async def _load_quotes(codes: list[str]) -> dict[str, Any]:
    source_codes = [to_source_code(code) for code in codes]
    response = await _http().get(QUOTE_URL + ",".join(source_codes))
    response.raise_for_status()

    # 腾讯快照接口返回 GBK 编码，需按字节解码
    text = response.content.decode("gbk", errors="ignore")
    code_by_source = {source: code for source, code in zip(source_codes, codes)}

    items: list[dict[str, Any]] = []
    for block in text.split(";"):
        if '="' not in block:
            continue
        key, _, rest = block.strip().partition('="')
        parts = rest.rstrip('"').split("~")
        if len(parts) < 6:
            continue

        source_code = key.replace("v_", "").strip()
        code = code_by_source.get(source_code)
        if code is None:
            continue

        price = _num(parts[3])
        prev_close = _num(parts[4])
        change = _num(parts[31]) if len(parts) > 31 else None
        change_pct = _num(parts[32]) if len(parts) > 32 else None
        # 部分指数快照不带涨跌幅字段，统一用最新价与昨收自行推算
        if price is not None and prev_close:
            change = price - prev_close
            change_pct = change / prev_close * 100

        items.append(
            {
                "code": code,
                "name": parts[1].replace(" ", ""),
                "price": price,
                "change": round(change, 4) if change is not None else None,
                "changePct": round(change_pct, 4) if change_pct is not None else None,
                "isUS": _is_us(source_code),
            }
        )

    if not items:
        raise RuntimeError("上游未返回任何报价数据")

    _persist_quotes(items)
    return {"updatedAt": now_text(), "source": "tencent", "items": items}


def _persist_quotes(items: list[dict[str, Any]]) -> None:
    """节流写入报价快照，供上游故障时兜底展示。"""
    global _last_quote_persist
    now = time.monotonic()
    if now - _last_quote_persist < _QUOTE_PERSIST_INTERVAL:
        return
    _last_quote_persist = now
    try:
        market_repo.upsert_quotes(items)
    except Exception:  # noqa: BLE001 - 快照落库失败不影响行情展示
        pass


async def fetch_quotes(codes: list[str]) -> dict[str, Any]:
    unique = list(dict.fromkeys(code.strip().upper() for code in codes if code.strip()))
    key = f"quotes:{','.join(unique)}"
    lock = _locks.setdefault(key, asyncio.Lock())

    async with lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < _QUOTE_TTL:
            return {**hit[1], "cached": True, "stale": False}
        try:
            payload = await _load_quotes(unique)
        except Exception as exc:  # noqa: BLE001
            # 上游异常：先用内存快照，再用数据库快照
            if hit:
                return {**hit[1], "cached": True, "stale": True, "error": str(exc)}
            stored = market_repo.get_quotes(unique)
            if not stored:
                raise
            items = [stored[code] for code in unique if code in stored]
            payload = {"updatedAt": now_text(), "source": "db", "items": items}
            return {**_remember(key, payload), "cached": True, "stale": True, "error": str(exc)}

        return {**_remember(key, payload), "cached": False, "stale": False}


async def fetch_indices() -> dict[str, Any]:
    return await fetch_quotes(INDEX_CODES)


# ---------------------------------------------------------------- 美股观察池 / 板块

# 美股观察池：按简化行业分组的代表性标的（代码用腾讯 us.XXX 形式）
US_UNIVERSE: dict[str, list[tuple[str, str]]] = {
    "科技巨头": [("AAPL", "苹果"), ("MSFT", "微软"), ("GOOGL", "谷歌"), ("AMZN", "亚马逊"), ("META", "Meta"), ("NFLX", "奈飞")],
    "半导体": [
        ("NVDA", "英伟达"), ("AMD", "AMD"), ("AVGO", "博通"), ("TSM", "台积电"),
        ("ASML", "阿斯麦"), ("MU", "美光"), ("INTC", "英特尔"), ("QCOM", "高通"),
    ],
    "软件与云": [
        ("ORCL", "甲骨文"), ("CRM", "Salesforce"), ("ADBE", "Adobe"),
        ("NOW", "ServiceNow"), ("PLTR", "Palantir"), ("SNOW", "Snowflake"),
    ],
    "金融": [("JPM", "摩根大通"), ("BAC", "美国银行"), ("GS", "高盛"), ("MS", "摩根士丹利"), ("V", "Visa"), ("MA", "万事达")],
    "能源": [("XOM", "埃克森美孚"), ("CVX", "雪佛龙"), ("COP", "康菲石油"), ("SLB", "斯伦贝谢"), ("OXY", "西方石油")],
    "医疗健康": [("LLY", "礼来"), ("JNJ", "强生"), ("UNH", "联合健康"), ("MRK", "默沙东"), ("PFE", "辉瑞"), ("ABBV", "艾伯维")],
    "消费与零售": [
        ("WMT", "沃尔玛"), ("COST", "好市多"), ("KO", "可口可乐"),
        ("PEP", "百事"), ("MCD", "麦当劳"), ("NKE", "耐克"), ("SBUX", "星巴克"),
    ],
    "汽车与出行": [("TSLA", "特斯拉"), ("RIVN", "Rivian"), ("LCID", "Lucid"), ("GM", "通用汽车"), ("F", "福特")],
    "中概股": [("BABA", "阿里巴巴"), ("PDD", "拼多多"), ("JD", "京东"), ("NIO", "蔚来"), ("BIDU", "百度"), ("TCOM", "携程")],
}


async def search_all_stocks(keyword: str, limit: int = 10, market_scope: str = "all") -> dict[str, Any]:
    """K 线台搜索框：按 market_scope 只搜 A 股 / 只搜美股 / 两者都搜。"""
    text = keyword.strip()
    if not text:
        return {"updatedAt": now_text(), "items": [], "sourceLabel": "搜索"}

    want_a = market_scope in ("all", "a")
    want_us = market_scope in ("all", "us")
    items: list[dict[str, Any]] = []

    if want_a:
        try:
            payload = await search_stocks(text, limit)
            items.extend({**item, "market": "A股"} for item in payload.get("items", []))
        except Exception:  # noqa: BLE001 - A 股搜索失败不影响美股结果
            pass

    if want_us:
        upper = text.upper()
        matched = [
            (code, name)
            for members in US_UNIVERSE.values()
            for code, name in members
            if code.startswith(upper) or upper in code or text in name
        ][:limit]
        # 观察池未命中但输入是纯字母代码时，直接尝试用该代码查行情
        if not matched and re.fullmatch(r"[A-Za-z.]{1,6}", text):
            matched = [(upper, upper)]
        if matched:
            codes = [code for code, _ in matched]
            try:
                quotes = await fetch_quotes(codes)
                by_code = {item["code"]: item for item in quotes.get("items", [])}
            except Exception:  # noqa: BLE001
                by_code = {}
            for code, fallback_name in matched:
                quote = by_code.get(code) or {}
                if not quote.get("price") and len(matched) == 1:
                    continue
                items.append(
                    {
                        "code": code,
                        "name": quote.get("name") or fallback_name,
                        "price": quote.get("price"),
                        "changePct": quote.get("changePct"),
                        "market": "美股",
                    }
                )

    deduped: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in items:
        code = str(item.get("code") or "")
        if code and code not in seen:
            seen.add(code)
            deduped.append(item)

    return {
        "updatedAt": now_text(),
        "sourceLabel": "美股" if market_scope == "us" else ("A股" if market_scope == "a" else "A股 + 美股"),
        "items": deduped[: limit * 2],
    }


async def fetch_us_overview() -> dict[str, Any]:
    """美股板块（按行业聚合）+ 观察池全部标的行情。"""
    codes = [code for members in US_UNIVERSE.values() for code, _ in members]
    quotes = await fetch_quotes(codes)
    by_code = {item["code"]: item for item in quotes.get("items", [])}

    sectors: list[dict[str, Any]] = []
    for sector, members in US_UNIVERSE.items():
        rows = []
        for code, fallback_name in members:
            quote = by_code.get(code) or {}
            rows.append(
                {
                    "code": code,
                    "name": quote.get("name") or fallback_name,
                    "price": quote.get("price"),
                    "change": quote.get("change"),
                    "changePct": quote.get("changePct"),
                }
            )
        valid = [row for row in rows if row["changePct"] is not None]
        average = sum(row["changePct"] for row in valid) / len(valid) if valid else None
        leader = max(valid, key=lambda row: row["changePct"]) if valid else None
        sectors.append(
            {
                "name": sector,
                "changePct": round(average, 2) if average is not None else None,
                "leader": leader,
                "upCount": len([row for row in valid if row["changePct"] > 0]),
                "total": len(rows),
                "items": rows,
            }
        )

    sectors.sort(key=lambda item: (item["changePct"] is None, -(item["changePct"] or 0)))
    return {
        "updatedAt": now_text(),
        "sourceLabel": "腾讯财经 · 美股观察池",
        "total": len(codes),
        "sectors": sectors,
        "cached": quotes.get("cached", False),
    }


# ---------------------------------------------------------------- 日 K 线


def _normalize_date(raw: Any) -> str:
    """同花顺返回 20261224 这样的紧凑日期，统一成 YYYY-MM-DD。"""
    text = str(raw).strip()
    if len(text) == 8 and text.isdigit():
        return f"{text[:4]}-{text[4:6]}-{text[6:]}"
    return text


def _normalize_rows(rows: list[list[Any]]) -> list[dict[str, Any]]:
    """解析 [日期, 开, 高, 低, 收, 量] 行（同花顺 A股格式）。"""
    items: list[dict[str, Any]] = []
    for row in rows:
        if len(row) < 6:
            continue
        try:
            items.append(
                {
                    "date": _normalize_date(row[0]),
                    "open": float(row[1]),
                    "high": float(row[2]),
                    "low": float(row[3]),
                    "close": float(row[4]),
                    "volume": float(row[5] or 0),
                }
            )
        except (TypeError, ValueError):
            continue
    return items


async def _load_ths_kline(source_code: str) -> tuple[list[dict[str, Any]], str | None]:
    """同花顺 A 股日 K（不复权），行格式：日期,开,高,低,收,量,额,换手..."""
    symbol = source_code[2:]
    response = await _http().get(THS_KLINE_URL.format(symbol=symbol), headers=THS_HEADERS)
    response.raise_for_status()

    match = _JSONP_PATTERN.search(response.text.strip())
    if not match:
        raise RuntimeError("同花顺返回格式异常")
    payload = json.loads(match.group(1))

    raw_rows = [line.split(",") for line in (payload.get("data") or "").split(";") if line]
    items = _normalize_rows(raw_rows)
    if not items:
        raise RuntimeError("同花顺未返回 K 线数据")
    return items, payload.get("name")


async def _load_tencent_kline(code: str, period: str = "day", bars: int = 240) -> list[dict[str, Any]]:
    """腾讯 K 线（前复权），支持 day / week / month，行格式：日期,开,收,高,低,量。"""
    source_code = to_source_code(code)
    response = await _http().get(
        TENCENT_KLINE_URL,
        params={"param": f"{source_code},{period},,,{bars},qfq"},
    )
    response.raise_for_status()
    detail = (response.json().get("data") or {}).get(source_code) or {}

    items: list[dict[str, Any]] = []
    for row in detail.get(f"qfq{period}") or detail.get(period) or []:
        if len(row) < 6:
            continue
        try:
            items.append(
                {
                    "date": str(row[0]),
                    "open": float(row[1]),
                    "close": float(row[2]),
                    "high": float(row[3]),
                    "low": float(row[4]),
                    "volume": float(row[5] or 0),
                }
            )
        except (TypeError, ValueError):
            continue
    if not items:
        raise RuntimeError("腾讯未返回 K 线数据")
    return items


async def _load_sina_us_kline(source_code: str, keep: int | None = 260) -> list[dict[str, Any]]:
    """新浪美股日 K，keep 为保留的尾部条数（None 表示取全部历史，用于合成周/月线）。"""
    symbol = source_code[2:]
    response = await _http().get(SINA_US_KLINE_URL, params={"symbol": symbol, "___qn": "3"})
    response.raise_for_status()

    try:
        raw_rows = response.json()
    except ValueError as exc:
        raise RuntimeError("新浪美股 K 线返回格式异常") from exc
    if not isinstance(raw_rows, list) or not raw_rows:
        raise RuntimeError("新浪未返回该美股标的的 K 线数据")

    items: list[dict[str, Any]] = []
    for row in raw_rows[-keep:] if keep else raw_rows:
        try:
            items.append(
                {
                    "date": str(row.get("d")),
                    "open": float(row.get("o")),
                    "high": float(row.get("h")),
                    "low": float(row.get("l")),
                    "close": float(row.get("c")),
                    "volume": float(row.get("v") or 0),
                }
            )
        except (TypeError, ValueError):
            continue
    if not items:
        raise RuntimeError("新浪美股 K 线数据为空")
    return items


def _aggregate_period(items: list[dict[str, Any]], period: str) -> list[dict[str, Any]]:
    """把日线合并成周线 / 月线：开取首根、收取末根、高低取极值、量取累加。"""
    grouped: dict[str, dict[str, Any]] = {}
    for item in items:
        date_text = item["date"]
        try:
            day = datetime.strptime(date_text, "%Y-%m-%d")
        except ValueError:
            continue
        if period == "week":
            year, week, _ = day.isocalendar()
            key = f"{year}-W{week:02d}"
        else:
            key = date_text[:7]

        bucket = grouped.get(key)
        if bucket is None:
            grouped[key] = {**item}
            continue
        bucket["high"] = max(bucket["high"], item["high"])
        bucket["low"] = min(bucket["low"], item["low"])
        bucket["close"] = item["close"]
        bucket["volume"] += item["volume"]
        bucket["date"] = date_text
    return list(grouped.values())


def _meta_of(code: str, source_code: str) -> tuple[str, str]:
    stock = market_repo.get_stock(code)
    if stock:
        return stock["name"], stock["market"]
    return code, _market_label(source_code)


async def _load_kline(code: str, limit: int) -> dict[str, Any]:
    source_code = to_source_code(code)
    is_us = _is_us(source_code)
    name: str | None = None

    if is_us:
        items = await _load_sina_us_kline(source_code)
        source, source_label = "sina", "新浪财经 · 美股日线"
    elif source_code in _INDEX_SOURCE_CODES:
        items = await _load_tencent_kline(code)
        source, source_label = "tencent", "腾讯财经 · 前复权"
    else:
        try:
            items, name = await _load_ths_kline(source_code)
            source, source_label = "10jqka", "同花顺 · 不复权"
        except Exception:  # noqa: BLE001 - 同花顺不可用时回退腾讯
            items = await _load_tencent_kline(code)
            source, source_label = "tencent", "腾讯财经 · 前复权"

    stock_name, market = _meta_of(code, source_code)
    if source == "10jqka" and name:
        stock_name = name

    return {
        "code": code,
        "name": stock_name,
        "market": market,
        "isUS": is_us,
        "period": "day",
        "periodLabel": PERIOD_LABELS["day"],
        "source": source,
        "sourceLabel": source_label,
        "updatedAt": now_text(),
        "items": items,
    }


def _payload_from_db(
    code: str, rows: list[dict[str, Any]], source: str, period: str = "day"
) -> dict[str, Any]:
    source_code = to_source_code(code)
    name, market = _meta_of(code, source_code)
    label = {
        "10jqka": "同花顺 · 不复权",
        "tencent": "腾讯财经 · 前复权",
        "sina": "新浪财经 · 美股日线",
    }.get(source, "数据库快照")
    return {
        "code": code,
        "name": name,
        "market": market,
        "isUS": _is_us(source_code),
        "period": period,
        "periodLabel": PERIOD_LABELS.get(period, "日线"),
        "source": source,
        "sourceLabel": f"{label}（库缓存）",
        "updatedAt": now_text(),
        "items": rows,
    }


async def fetch_kline(code: str, limit: int = 120, period: str = "day") -> dict[str, Any]:
    normalized = code.strip().upper()
    if period not in PERIOD_LABELS:
        raise ValueError(f"不支持的 K 线周期：{period}（可选 day / week / month）")
    if period != "day":
        return await _fetch_period_kline(normalized, limit, period)

    key = f"kline:{normalized}:{limit}"
    lock = _locks.setdefault(key, asyncio.Lock())

    async with lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < _KLINE_TTL:
            return {**hit[1], "cached": True, "stale": False}

        sync = market_repo.get_kline_sync(normalized)
        db_is_fresh = bool(
            sync
            and sync["fetchedAt"]
            and time.time() - sync["fetchedAt"] < settings.kline_db_ttl
        )
        if db_is_fresh:
            rows = market_repo.get_klines(normalized, limit)
            if rows:
                payload = _remember(key, _payload_from_db(normalized, rows, sync["source"]))
                return {**payload, "cached": True, "stale": False}

        try:
            payload = await _load_kline(normalized, limit)
        except Exception as exc:  # noqa: BLE001
            rows = market_repo.get_klines(normalized, limit)
            if not rows:
                raise
            payload = _payload_from_db(normalized, rows, sync["source"] if sync else "db")
            payload["error"] = str(exc)
            _remember(key, payload)
            return {**payload, "items": rows[-limit:], "cached": True, "stale": True}

        market_repo.save_klines(normalized, payload["source"], payload["items"])
        _remember(key, payload)
        return {**payload, "items": payload["items"][-limit:], "cached": False, "stale": False}


async def _fetch_period_kline(code: str, limit: int, period: str) -> dict[str, Any]:
    """周线 / 月线：A股与指数走腾讯对应周期，美股用新浪日线本地合成；不落库避免与日线主键冲突。"""
    key = f"kline:{code}:{period}:{limit}"
    lock = _locks.setdefault(key, asyncio.Lock())

    async with lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < _KLINE_TTL:
            return {**hit[1], "cached": True, "stale": False}

        source_code = to_source_code(code)
        is_us = _is_us(source_code)
        period_label = PERIOD_LABELS[period]

        try:
            if is_us:
                daily = await _load_sina_us_kline(source_code, keep=None)
                items = _aggregate_period(daily, period)
                source, source_label = "sina", f"新浪财经 · 美股{period_label}（日线合成）"
            else:
                try:
                    items = await _load_tencent_kline(code, period, limit + 20)
                    source, source_label = "tencent", f"腾讯财经 · 前复权{period_label}"
                except Exception:  # noqa: BLE001 - 腾讯不可用时用库内日线合成
                    daily = market_repo.get_klines(code, 250)
                    if not daily:
                        raise
                    items = _aggregate_period(daily, period)
                    source, source_label = "db", f"数据库日线合成{period_label}"
        except Exception as exc:  # noqa: BLE001
            rows = market_repo.get_klines(code, 250)
            if not rows:
                raise
            payload = _payload_from_db(code, _aggregate_period(rows, period), "db", period)
            payload["error"] = str(exc)
            _remember(key, payload)
            return {**payload, "items": payload["items"][-limit:], "cached": True, "stale": True}

        stock_name, market = _meta_of(code, source_code)
        payload = {
            "code": code,
            "name": stock_name,
            "market": market,
            "isUS": is_us,
            "period": period,
            "periodLabel": period_label,
            "source": source,
            "sourceLabel": source_label,
            "updatedAt": now_text(),
            "items": items[-limit:],
        }
        _remember(key, payload)
        return {**payload, "cached": False, "stale": False}


async def fetch_klines(codes: list[str], limit: int = 60) -> dict[str, Any]:
    """批量取 K 线：并发请求，单只失败不影响其他标的。"""
    results = await asyncio.gather(
        *(fetch_kline(code, limit) for code in codes), return_exceptions=True
    )

    items: list[dict[str, Any]] = []
    failed: list[dict[str, str]] = []
    for code, result in zip(codes, results):
        if isinstance(result, BaseException):
            failed.append({"code": code, "error": str(result)})
        else:
            result["items"] = result["items"][-limit:]
            items.append(result)

    return {"updatedAt": now_text(), "items": items, "failed": failed}


# ---------------------------------------------------------------- 板块热点


def _sector_item(
    code: Any,
    name: Any,
    price: float | None,
    change_pct: float | None,
    flow: float | None,
    flow_label: str,
    up_count: float | None = None,
    down_count: float | None = None,
    leader: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "code": code,
        "name": name,
        "price": price,
        "changePct": change_pct,
        "flow": flow,
        "flowLabel": flow_label,
        "upCount": up_count,
        "downCount": down_count,
        "leader": leader or {"name": None, "code": None, "changePct": None},
    }


async def _load_sectors_eastmoney(kind: str, limit: int) -> list[dict[str, Any]]:
    """东方财富板块榜：字段最全（含主力净流入与涨跌家数）。"""
    fs, _ = SECTOR_SOURCES[kind]
    response = await _http().get(
        EASTMONEY_SECTOR_URL,
        params={
            "pn": 1,
            "pz": max(limit, 20),
            "po": 1,
            "np": 1,
            "fltt": 2,
            "invt": 2,
            "fid": "f3",
            "fs": fs,
            "fields": SECTOR_FIELDS,
        },
        headers=EASTMONEY_HEADERS,
    )
    response.raise_for_status()
    rows = (response.json().get("data") or {}).get("diff") or []
    items = [
        _sector_item(
            code=row.get("f12"),
            name=row.get("f14"),
            price=_num(row.get("f2")),
            change_pct=_num(row.get("f3")),
            flow=_num(row.get("f62")),
            flow_label="主力净流入",
            up_count=_num(row.get("f104")),
            down_count=_num(row.get("f105")),
            leader={
                "name": row.get("f128"),
                "code": row.get("f140"),
                "changePct": _num(row.get("f136")),
            },
        )
        for row in rows
        if row.get("f14")
    ]
    if not items:
        raise RuntimeError("东方财富未返回板块数据")
    return items


async def _load_sectors_sina(kind: str) -> list[dict[str, Any]]:
    """新浪板块榜（备用源）：行业 / 概念，含板块涨跌幅、成交额与领涨股。

    返回形如 "new_blhy,玻璃行业,19,平均价,涨跌额,涨跌幅,成交量,成交额,领涨股代码,领涨股涨跌幅,现价,涨跌额,领涨股名称"。
    """
    response = await _http().get(SINA_SECTOR_URLS[kind], headers=SINA_SECTOR_HEADERS)
    response.raise_for_status()
    text = response.content.decode("gbk", errors="ignore")
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise RuntimeError("新浪未返回板块数据")
    payload = json.loads(text[start : end + 1])

    items: list[dict[str, Any]] = []
    for raw in payload.values():
        parts = str(raw).split(",")
        if len(parts) < 13:
            continue
        items.append(
            _sector_item(
                code=parts[0],
                name=parts[1],
                price=_num(parts[3]),
                change_pct=_num(parts[5]),
                flow=_num(parts[7]),
                flow_label="板块成交额",
                leader={"name": parts[12], "code": parts[8], "changePct": _num(parts[9])},
            )
        )
    if not items:
        raise RuntimeError("新浪板块数据为空")
    items.sort(key=lambda item: item["changePct"] or 0, reverse=True)
    return items


async def fetch_sectors(kind: str = "industry", limit: int = 12) -> dict[str, Any]:
    """板块热点榜：按涨跌幅降序，优先东方财富，失败自动回退新浪板块。"""
    if kind not in SECTOR_SOURCES:
        raise ValueError(f"不支持的板块类型：{kind}（可选 industry / concept）")

    _, label = SECTOR_SOURCES[kind]
    key = f"sectors:{kind}:{limit}"
    lock = _locks.setdefault(key, asyncio.Lock())

    async with lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < _SECTOR_TTL:
            return {**hit[1], "cached": True, "stale": False}

        source = "sina"
        try:
            items = await _load_sectors_sina(kind)
        except Exception:  # noqa: BLE001 - 新浪异常时回退东方财富
            try:
                items = await _load_sectors_eastmoney(kind, limit)
                source = "eastmoney"
            except Exception as exc:  # noqa: BLE001
                if hit:
                    return {**hit[1], "cached": True, "stale": True, "error": str(exc)}
                raise

        payload = {
            "updatedAt": now_text(),
            "source": source,
            "sourceLabel": "东方财富" if source == "eastmoney" else "新浪财经",
            "kind": kind,
            "label": label,
            "items": items[:limit],
        }
        _remember(key, payload)
        return {**payload, "cached": False, "stale": False}


# ------------------------------------------------ 全市场股票 / 板块成分股


def _code_from_symbol(symbol: Any) -> str:
    """sh600519 -> 600519.SH（新浪行情接口统一用带前缀的 symbol）。"""
    text = str(symbol or "").strip().lower()
    if len(text) > 2 and text[:2] in ("sh", "sz"):
        return f"{text[2:].zfill(6)}.{text[:2].upper()}"
    return str(symbol or "").upper()


def _stock_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "code": _code_from_symbol(row.get("symbol")),
        "name": row.get("name"),
        "price": _num(row.get("trade")),
        "change": _num(row.get("pricechange")),
        "changePct": _num(row.get("changepercent")),
        "amount": _num(row.get("amount")),
        "turnover": _num(row.get("turnoverratio")),
        "pe": _num(row.get("per")),
        "pb": _num(row.get("pb")),
    }


async def _sina_node_rows(node: str, page: int, size: int) -> list[dict[str, Any]]:
    response = await _http().get(
        SINA_STOCK_LIST_URL,
        params={
            "page": page,
            "num": size,
            "sort": "changepercent",
            "asc": 0,
            "node": node,
            "symbol": "",
            "_s_r_a": "page",
        },
        headers=SINA_SECTOR_HEADERS,
    )
    response.raise_for_status()
    text = response.content.decode("gbk", errors="ignore").strip()
    if not text.startswith("["):
        raise RuntimeError("新浪未返回股票列表")
    return json.loads(text)


async def _sina_node_total(node: str) -> int | None:
    try:
        response = await _http().get(
            SINA_STOCK_COUNT_URL, params={"node": node}, headers=SINA_SECTOR_HEADERS
        )
        response.raise_for_status()
        return int(response.text.strip().strip('"'))
    except Exception:  # noqa: BLE001 - 数量仅用于分页展示，取不到不影响列表
        return None


async def fetch_stock_list(page: int = 1, size: int = 20) -> dict[str, Any]:
    """A股全市场行情（按涨跌幅降序分页），数据源新浪。"""
    key = f"stocks:{page}:{size}"
    lock = _locks.setdefault(key, asyncio.Lock())

    async with lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < _QUOTE_TTL:
            return {**hit[1], "cached": True, "stale": False}

        try:
            rows = await _sina_node_rows("hs_a", page, size)
        except Exception as exc:  # noqa: BLE001
            if hit:
                return {**hit[1], "cached": True, "stale": True, "error": str(exc)}
            raise

        total = await _sina_node_total("hs_a")
        payload = {
            "updatedAt": now_text(),
            "source": "sina",
            "sourceLabel": "新浪财经 · A股全市场",
            "page": page,
            "size": size,
            "total": total,
            "items": [_stock_row(row) for row in rows],
        }
        _remember(key, payload)
        return {**payload, "cached": False, "stale": False}


async def search_stocks(keyword: str, limit: int = 20) -> dict[str, Any]:
    """按代码 / 名称搜索 A 股：新浪联想接口给出代码，再用腾讯快照补实时价格。"""
    text = keyword.strip()
    if not text:
        return await fetch_stock_list(1, limit)

    key = f"stocks:search:{text}:{limit}"
    lock = _locks.setdefault(key, asyncio.Lock())

    async with lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < _QUOTE_TTL:
            return {**hit[1], "cached": True, "stale": False}

        response = await _http().get(
            SINA_SUGGEST_URL, params={"key": text}, headers=SINA_SECTOR_HEADERS
        )
        response.raise_for_status()
        raw = response.content.decode("gbk", errors="ignore")
        body = raw.partition('"')[2].rpartition('"')[0]

        codes: list[str] = []
        for entry in body.split(";"):
            parts = entry.split(",")
            if len(parts) < 4 or not parts[3]:
                continue
            code = _code_from_symbol(parts[3])
            if code.endswith((".SH", ".SZ")) and code not in codes:
                codes.append(code)
            if len(codes) >= limit:
                break

        items: list[dict[str, Any]] = []
        if codes:
            try:
                quotes = await fetch_quotes(codes)
                by_code = {item["code"]: item for item in quotes.get("items", [])}
            except Exception:  # noqa: BLE001 - 快照失败时仍返回代码与名称
                by_code = {}
            items = [
                {
                    "code": code,
                    "name": (by_code.get(code) or {}).get("name") or code,
                    "price": (by_code.get(code) or {}).get("price"),
                    "change": (by_code.get(code) or {}).get("change"),
                    "changePct": (by_code.get(code) or {}).get("changePct"),
                    "amount": None,
                    "turnover": None,
                    "pe": None,
                    "pb": None,
                }
                for code in codes
            ]

        payload = {
            "updatedAt": now_text(),
            "source": "sina",
            "sourceLabel": "新浪财经 · 搜索结果",
            "page": 1,
            "size": limit,
            "total": len(items),
            "items": items,
        }
        _remember(key, payload)
        return {**payload, "cached": False, "stale": False}


async def _eastmoney_board_stocks(code: str, limit: int) -> list[dict[str, Any]]:
    response = await _http().get(
        EASTMONEY_SECTOR_URL,
        params={
            "pn": 1,
            "pz": limit,
            "po": 1,
            "np": 1,
            "fltt": 2,
            "invt": 2,
            "fid": "f3",
            "fs": f"b:{code}",
            "fields": "f2,f3,f6,f8,f9,f12,f13,f14,f62",
        },
        headers=EASTMONEY_HEADERS,
    )
    response.raise_for_status()
    rows = (response.json().get("data") or {}).get("diff") or []
    items = [
        {
            "code": f"{str(row.get('f12')).zfill(6)}.{'SH' if row.get('f13') == 1 else 'SZ'}",
            "name": row.get("f14"),
            "price": _num(row.get("f2")),
            "change": None,
            "changePct": _num(row.get("f3")),
            "amount": _num(row.get("f6")),
            "turnover": _num(row.get("f8")),
            "pe": _num(row.get("f9")),
            "pb": None,
        }
        for row in rows
        if row.get("f12")
    ]
    if not items:
        raise RuntimeError("东方财富未返回板块成分股")
    return items


async def fetch_sector_stocks(code: str, limit: int = 20) -> dict[str, Any]:
    """板块成分股实时行情：新浪板块代码（new_/gn_）走新浪，东财板块代码（BK####）走东财。"""
    normalized = code.strip()
    if not normalized:
        raise ValueError("板块代码不能为空")

    key = f"sector-stocks:{normalized}:{limit}"
    lock = _locks.setdefault(key, asyncio.Lock())

    async with lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < _QUOTE_TTL:
            return {**hit[1], "cached": True, "stale": False}

        total: int | None = None
        try:
            if normalized.upper().startswith("BK"):
                items = await _eastmoney_board_stocks(normalized, limit)
                source, source_label = "eastmoney", "东方财富"
            else:
                rows = await _sina_node_rows(normalized, 1, limit)
                items = [_stock_row(row) for row in rows]
                source, source_label = "sina", "新浪财经"
                total = await _sina_node_total(normalized)
        except Exception as exc:  # noqa: BLE001
            if hit:
                return {**hit[1], "cached": True, "stale": True, "error": str(exc)}
            raise

        payload = {
            "updatedAt": now_text(),
            "source": source,
            "sourceLabel": source_label,
            "code": normalized,
            "total": total,
            "items": items[:limit],
        }
        _remember(key, payload)
        return {**payload, "cached": False, "stale": False}
