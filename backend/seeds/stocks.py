"""股票池种子数据：名称仅作种子，实际展示会以行情接口返回的名称为准。"""

from typing import Any

STOCK_SEED: list[dict[str, Any]] = [
    # A股核心资产
    {"code": "600519.SH", "name": "贵州茅台", "market": "A股 · 上交所", "is_us": 0, "is_index": 0, "group": "A股核心资产", "sort": 10},
    {"code": "300750.SZ", "name": "宁德时代", "market": "A股 · 深交所", "is_us": 0, "is_index": 0, "group": "A股核心资产", "sort": 20},
    {"code": "601318.SH", "name": "中国平安", "market": "A股 · 上交所", "is_us": 0, "is_index": 0, "group": "A股核心资产", "sort": 30},
    {"code": "600036.SH", "name": "招商银行", "market": "A股 · 上交所", "is_us": 0, "is_index": 0, "group": "A股核心资产", "sort": 40},
    {"code": "000858.SZ", "name": "五粮液", "market": "A股 · 深交所", "is_us": 0, "is_index": 0, "group": "A股核心资产", "sort": 50},
    {"code": "002594.SZ", "name": "比亚迪", "market": "A股 · 深交所", "is_us": 0, "is_index": 0, "group": "A股核心资产", "sort": 60},
    {"code": "601899.SH", "name": "紫金矿业", "market": "A股 · 上交所", "is_us": 0, "is_index": 0, "group": "A股核心资产", "sort": 70},
    {"code": "688981.SH", "name": "中芯国际", "market": "A股 · 科创板", "is_us": 0, "is_index": 0, "group": "A股核心资产", "sort": 80},
    # 美股科技龙头
    {"code": "AAPL", "name": "苹果", "market": "美股 · NASDAQ", "is_us": 1, "is_index": 0, "group": "美股科技龙头", "sort": 110},
    {"code": "NVDA", "name": "英伟达", "market": "美股 · NASDAQ", "is_us": 1, "is_index": 0, "group": "美股科技龙头", "sort": 120},
    {"code": "MSFT", "name": "微软", "market": "美股 · NASDAQ", "is_us": 1, "is_index": 0, "group": "美股科技龙头", "sort": 130},
    {"code": "TSLA", "name": "特斯拉", "market": "美股 · NASDAQ", "is_us": 1, "is_index": 0, "group": "美股科技龙头", "sort": 140},
    {"code": "GOOGL", "name": "谷歌-A", "market": "美股 · NASDAQ", "is_us": 1, "is_index": 0, "group": "美股科技龙头", "sort": 150},
    {"code": "AMZN", "name": "亚马逊", "market": "美股 · NASDAQ", "is_us": 1, "is_index": 0, "group": "美股科技龙头", "sort": 160},
    {"code": "META", "name": "Meta", "market": "美股 · NASDAQ", "is_us": 1, "is_index": 0, "group": "美股科技龙头", "sort": 170},
    {"code": "AMD", "name": "超威半导体", "market": "美股 · NASDAQ", "is_us": 1, "is_index": 0, "group": "美股科技龙头", "sort": 180},
    # 大盘指数（仅用于首页指数条）
    {"code": "000001.SH", "name": "上证指数", "market": "A股 · 上证综指", "is_us": 0, "is_index": 1, "group": "大盘指数", "sort": 210},
    {"code": "399006.SZ", "name": "创业板指", "market": "A股 · 创业板", "is_us": 0, "is_index": 1, "group": "大盘指数", "sort": 220},
    {"code": "SPX", "name": "标普500", "market": "美股 · 指数", "is_us": 1, "is_index": 1, "group": "大盘指数", "sort": 230},
    {"code": "NDX", "name": "纳斯达克", "market": "美股 · 指数", "is_us": 1, "is_index": 1, "group": "大盘指数", "sort": 240},
]
