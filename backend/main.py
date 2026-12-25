"""智投研习社 —— FastAPI 后端入口。

启动（在项目根目录执行）：
    python -m uvicorn backend.main:app --reload --port 8000

连接云 MySQL（可选，未配置时使用本地 SQLite）：
    set DATABASE_URL=mysql+pymysql://user:password@host:3306/stock_web?charset=utf8mb4

访问：
    http://127.0.0.1:8000          前端页面（由本服务静态托管）
    http://127.0.0.1:8000/docs     Swagger 接口文档
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from . import market
from . import fortune as fortune_service
from . import quant as quant_service
from .articles import router as articles_router
from .db import engine
from .repositories import market_repo
from .settings import settings

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"


@asynccontextmanager
async def lifespan(_: FastAPI):
    try:
        engine.init_db()
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(
            f"数据库初始化失败（{engine.backend_name()}）：{exc}\n"
            "请检查 DATABASE_URL 是否填写正确；若想先用本地开发库，"
            "可临时不设置 DATABASE_URL / MYSQL_URL 环境变量。"
        ) from exc
    yield
    await market.close_http_client()


app = FastAPI(title="智投研习社 API", version="2.1.0", lifespan=lifespan)

# 允许前端在独立端口（如 Live Server / python -m http.server）开发时调用接口
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(articles_router, prefix="/api/articles", tags=["articles"])


@app.get("/api/health", tags=["system"])
async def health():
    connected, detail = engine.ping()
    return {
        "status": "ok" if connected else "degraded",
        "time": market.now_text(),
        "database": engine.backend_name(),
        "engine": "mysql" if settings.is_mysql else "sqlite",
        "connected": connected,
        "databaseError": None if connected else detail,
    }


@app.get("/api/market/watchlist", tags=["market"])
async def watchlist():
    """主要标的股票池 + 最新报价，按 A股 / 美股 / 指数分组返回。"""
    stocks = market_repo.list_stocks()
    if not stocks:
        raise HTTPException(status_code=503, detail="股票池为空，请先初始化数据库")

    codes = [stock["code"] for stock in stocks]
    try:
        quotes = await market.fetch_quotes(codes)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"行情源暂不可用：{exc}") from exc

    by_code = {item["code"]: item for item in quotes.get("items", [])}
    groups: list[dict] = []
    for stock in stocks:
        quote = by_code.get(stock["code"], {})
        group = next((g for g in groups if g["label"] == stock["group"]), None)
        if group is None:
            group = {"label": stock["group"], "items": []}
            groups.append(group)
        group["items"].append(
            {
                "code": stock["code"],
                "name": quote.get("name") or stock["name"],
                "market": stock["market"],
                "isIndex": stock["isIndex"],
                "price": quote.get("price"),
                "change": quote.get("change"),
                "changePct": quote.get("changePct"),
            }
        )

    return {
        "updatedAt": quotes.get("updatedAt"),
        "source": quotes.get("source"),
        "stale": quotes.get("stale", False),
        "groups": groups,
    }


@app.get("/api/market/indices", tags=["market"])
async def indices():
    """A股 + 美股核心指数实时报价。"""
    try:
        return await market.fetch_indices()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"行情源暂不可用：{exc}") from exc


@app.get("/api/market/quotes", tags=["market"])
async def quotes(
    codes: str = Query(..., description="逗号分隔的代码，如 600519.SH,300750.SZ,NVDA"),
):
    code_list = _split_codes(codes, limit=20)
    try:
        return await market.fetch_quotes(code_list)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"行情源暂不可用：{exc}") from exc


@app.get("/api/market/kline", tags=["market"])
async def kline(
    code: str = Query(..., description="600519.SH / 300750.SZ / NVDA / AAPL"),
    limit: int = Query(120, ge=12, le=250),
    period: str = Query("day", description="K 线周期：day 日线 / week 周线 / month 月线"),
):
    """单只标的 K 线（日/周/月），供 ECharts 渲染蜡烛图与多条均线。"""
    try:
        return await market.fetch_kline(code, limit, period)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"行情源暂不可用：{exc}") from exc


@app.get("/api/market/klines", tags=["market"])
async def klines(
    codes: str = Query(..., description="逗号分隔的多个标的，用于前端迷你 K 线矩阵"),
    limit: int = Query(60, ge=20, le=250),
):
    code_list = _split_codes(codes, limit=30)
    try:
        return await market.fetch_klines(code_list, limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/market/sectors", tags=["market"])
async def sectors(
    kind: str = Query("industry", description="industry 行业板块 / concept 概念板块"),
    limit: int = Query(12, ge=5, le=30),
):
    """板块热点榜：涨跌幅排序，带主力净流入、涨跌家数与领涨股。"""
    try:
        return await market.fetch_sectors(kind, limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"板块数据源暂不可用：{exc}") from exc


@app.get("/api/market/search", tags=["market"])
async def search_stocks(
    keyword: str = Query(..., description="代码或名称，如 600519 / 茅台 / NVDA"),
    limit: int = Query(10, ge=3, le=20),
    scope: str = Query("all", alias="market", description="搜索范围：all / a（仅A股）/ us（仅美股）"),
):
    """K 线台搜索：可按市场范围限定，美股页面只返回美股。"""
    try:
        return await market.search_all_stocks(keyword, limit, scope)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"搜索暂不可用：{exc}") from exc


@app.get("/api/market/us", tags=["market"])
async def us_overview():
    """美股行业板块聚合 + 观察池热门标的行情。"""
    try:
        return await market.fetch_us_overview()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"美股数据暂不可用：{exc}") from exc


@app.get("/api/market/sector/stocks", tags=["market"])
async def sector_stocks(
    code: str = Query(..., description="板块代码，如 new_blhy / gn_hwqc / BK0474"),
    limit: int = Query(20, ge=5, le=50),
):
    """板块成分股实时行情，用于“点进板块看个股”。"""
    try:
        return await market.fetch_sector_stocks(code, limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"板块成分股暂不可用：{exc}") from exc


@app.get("/api/market/stocks", tags=["market"])
async def stocks(
    page: int = Query(1, ge=1, le=300),
    size: int = Query(20, ge=10, le=50),
    keyword: str = Query("", description="按代码或名称搜索，如 600519 / 茅台"),
):
    """A股全市场行情分页；带 keyword 时走代码/名称搜索。"""
    try:
        if keyword.strip():
            return await market.search_stocks(keyword, size)
        return await market.fetch_stock_list(page, size)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"股票列表暂不可用：{exc}") from exc


@app.get("/api/fortune", tags=["fortune"])
async def fortune(code: str = Query(..., description="A股代码，如 600519.SH / 000001.SZ")):
    """股票算命（娱乐）：按上市日期的四柱八字给出趣味解读。"""
    try:
        return await fortune_service.fetch_fortune(code)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"算命失败：{exc}") from exc


@app.get("/api/quant/templates", tags=["quant"])
async def quant_templates():
    """内置量化策略模板 + 默认回测区间。"""
    start, end = quant_service.default_range()
    return {"items": quant_service.TEMPLATES, "defaultRange": {"start": start, "end": end}}


@app.get("/api/quant/backtest", tags=["quant"])
async def quant_backtest(
    code: str = Query(..., description="标的代码，如 600519.SH / 000001.SZ / AAPL"),
    text: str = Query("5日均线上穿20日均线买入，下穿卖出，止损8%", description="自然语言策略描述"),
    capital: float = Query(100000, ge=10000, le=100000000, description="初始资金"),
    bars: int = Query(600, ge=120, le=1200, description="未指定区间时使用的日线根数"),
    start: str = Query("", description="回测开始日期 YYYY-MM-DD"),
    end: str = Query("", description="回测结束日期 YYYY-MM-DD"),
):
    """自然语言策略 -> 结构化规则 -> 简化日线回测（支持区间与组合条件）。"""
    try:
        return await quant_service.run_backtest(
            code, text, capital, bars, start or None, end or None
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"回测失败：{exc}") from exc


def _split_codes(codes: str, limit: int) -> list[str]:
    code_list = [code.upper() for code in (part.strip() for part in codes.split(",")) if code]
    if not code_list:
        raise HTTPException(status_code=400, detail="codes 不能为空")
    if len(code_list) > limit:
        raise HTTPException(status_code=400, detail=f"单次最多请求 {limit} 个标的")
    return code_list


# 静态托管前端（放在所有 API 路由之后，避免拦截 /api 请求）
if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
