"""自然语言量化策略生成 + 简化日线回测（学习演示用，不构成投资建议）。

支持的技术条件：
- 趋势：双均线金叉死叉、MACD（可加零轴过滤）、均线多头排列、葛兰碧式回踩
- 突破：N 日突破、唐奇安通道、布林带上轨突破、箱体突破
- 反转/回归：RSI、KDJ 低位金叉、布林带下轨回归、偏离均线回归、超跌反弹
- 量价：放量/缩量确认（作为组合条件）
- 资金管理：网格交易、定投
- 风控：固定百分比止盈止损、ATR 倍数止损（海龟法则）
- 基本面过滤：市盈率、市净率、毛利率、ROE、营收/净利润增长率、每股经营现金流
- 组合：用「且 / 并且 / 同时」组合多个条件（买入取交集，卖出取任一）
- 起止时间区间

基本面为当前快照（非历史序列），存在前视偏差，仅作演示。
"""

from __future__ import annotations

import math
import re
from datetime import datetime, timedelta, timezone
from statistics import mean, pstdev
from typing import Any

from . import market

COMMISSION_RATE = 0.00025
MIN_COMMISSION = 5.0
STAMP_TAX_RATE = 0.0005
TRANSFER_FEE_RATE = 0.00001
TRADING_DAYS = 244

TENCENT_QUOTE_URL = "https://qt.gtimg.cn/q="
SINA_KLINE_URL = "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData"
EM_F10_URL = "https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/ZYZBAjaxNew"
SINA_FINANCE_URL = (
    "https://money.finance.sina.com.cn/corp/go.php/vFD_FinancialGuideLine/"
    "stockid/{symbol}/ctrl/{year}/displaytype/4.phtml"
)

DISCLAIMER = (
    "回测为简化演示：仅做多、信号次日开盘成交（网格/定投按收盘价近似）、以日线近似，"
    "未考虑滑点、涨跌停无法成交、停牌与分红再投资；基本面过滤使用当前财务快照（非历史序列），"
    "存在前视偏差。结果与实盘差异较大，不构成任何投资建议。"
)

# 内置策略模板：参考同花顺、雪球等社区常见玩法整理，前端按分类一键填充
TEMPLATES = [
    # ---------------- 趋势
    {"id": "ma5_20", "category": "趋势", "name": "双均线 5/20", "text": "5日均线上穿20日均线买入，下穿卖出，止损8%"},
    {"id": "ma20_60", "category": "趋势", "name": "双均线 20/60", "text": "20日均线上穿60日均线买入，下穿卖出，止损10%"},
    {"id": "ma60_120", "category": "趋势", "name": "双均线 60/120（半年线/年线）", "text": "60日均线上穿120日均线买入，下穿卖出，止损12%"},
    {"id": "macd", "category": "趋势", "name": "MACD 金叉", "text": "MACD金叉买入，死叉卖出，止损10%"},
    {"id": "macd_zero", "category": "趋势", "name": "MACD 零轴上方金叉", "text": "MACD零轴上方金叉买入，死叉卖出，止损8%"},
    {"id": "ma_align", "category": "趋势", "name": "均线多头排列", "text": "5日、10日、20日均线多头排列买入，5日均线下穿10日均线卖出，止损8%"},
    {"id": "pullback", "category": "趋势", "name": "回踩 20 日线（葛兰碧）", "text": "20日均线之上回踩20日均线买入，跌破20日均线卖出，止损8%"},
    {"id": "align_macd", "category": "趋势", "name": "多头排列 + MACD 共振", "text": "均线多头排列 且 MACD金叉 买入，MACD死叉 卖出，止损8%"},
    # ---------------- 突破
    {"id": "breakout20", "category": "突破", "name": "20 日突破", "text": "突破20日最高价买入，跌破10日最低价卖出，止损7%"},
    {"id": "donchian55", "category": "突破", "name": "55 日唐奇安通道", "text": "突破55日最高价买入，跌破20日最低价卖出，止损12%"},
    {"id": "turtle", "category": "突破", "name": "海龟法则（ATR 止损）", "text": "海龟法则：突破55日最高价买入，跌破20日最低价卖出，ATR2倍止损"},
    {"id": "box_break", "category": "突破", "name": "箱体突破 + MACD", "text": "突破60日最高价 且 MACD金叉 买入，跌破20日最低价卖出，止损10%"},
    {"id": "boll_break", "category": "突破", "name": "布林带上轨突破", "text": "布林带上轨突破买入，跌破布林带中轨卖出，止损8%"},
    {"id": "break_vol", "category": "突破", "name": "突破 + 放量 1.5 倍", "text": "突破55日最高价 且 成交量放大1.5倍 买入，跌破20日最低价卖出，止损10%"},
    # ---------------- 反转与回归
    {"id": "rsi", "category": "反转", "name": "RSI 30/70", "text": "RSI低于30买入，高于70卖出"},
    {"id": "rsi_ma", "category": "反转", "name": "RSI + 均线过滤", "text": "RSI低于30 且 5日均线上穿20日均线 买入，RSI高于70卖出"},
    {"id": "kdj", "category": "反转", "name": "KDJ 低位金叉", "text": "KDJ低位金叉买入，KDJ高位死叉卖出，止损8%"},
    {"id": "boll_revert", "category": "反转", "name": "布林带下轨回归", "text": "布林带下轨买入，回到布林带中轨卖出"},
    {"id": "mean_revert", "category": "反转", "name": "偏离均线 -8% 回归", "text": "收盘价偏离20日均线-8%时买入，回到20日均线上方卖出"},
    {"id": "oversold", "category": "反转", "name": "超跌反弹", "text": "5日跌幅超过10%买入，5日涨幅超过5%卖出"},
    # ---------------- 量价
    {"id": "vol_break", "category": "量价", "name": "放量突破（量价齐升）", "text": "突破20日最高价 且 成交量放大1.5倍 买入，跌破10日最低价卖出，止损7%"},
    {"id": "ma_vol", "category": "量价", "name": "均线金叉 + 放量", "text": "5日均线上穿20日均线 且 成交量放大1.5倍 买入，下穿卖出，止损8%"},
    {"id": "shrink_pullback", "category": "量价", "name": "缩量回踩 20 日线", "text": "缩量回踩20日均线买入，跌破20日均线卖出，止损8%"},
    {"id": "macd_vol", "category": "量价", "name": "MACD 金叉 + 放量", "text": "MACD金叉 且 成交量放大1.3倍 买入，死叉卖出，止损8%"},
    # ---------------- 组合
    {"id": "ma_macd", "category": "组合", "name": "均线 + MACD 共振", "text": "5日均线上穿20日均线 且 MACD金叉 买入，MACD死叉 卖出，止损8%"},
    {"id": "break_macd", "category": "组合", "name": "突破 + MACD", "text": "突破20日最高价 且 MACD金叉 买入，跌破10日最低价卖出，止损7%"},
    {"id": "align_vol", "category": "组合", "name": "多头排列 + 放量", "text": "均线多头排列 且 成交量放大1.5倍 买入，5日均线下穿10日均线卖出，止损8%"},
    {"id": "rsi_boll", "category": "组合", "name": "RSI + 布林带下轨", "text": "RSI低于35 且 布林带下轨 买入，RSI高于65 卖出"},
    {"id": "momentum", "category": "组合", "name": "动量 + 多头排列", "text": "20日涨幅高于8% 且 均线多头排列 买入，20日涨幅低于-5% 卖出，止损10%"},
    # ---------------- 基本面
    {"id": "value_quality", "category": "基本面", "name": "低估值 + 高毛利", "text": "市盈率低于25 且 毛利率高于30% 且 MACD金叉买入，死叉卖出，止损10%"},
    {"id": "cash_margin", "category": "基本面", "name": "高现金毛利策略", "text": "毛利率高于40% 且 每股经营现金流高于0.5 且 5日均线上穿20日均线买入，下穿卖出，止损8%"},
    {"id": "growth", "category": "基本面", "name": "高增长 + 趋势", "text": "营收增长率高于20% 且 5日均线上穿20日均线买入，下穿卖出，止损8%"},
    {"id": "roe_quality", "category": "基本面", "name": "ROE 优质 + MACD", "text": "ROE高于15 且 MACD金叉买入，死叉卖出，止损10%"},
    {"id": "cash_cow", "category": "基本面", "name": "现金奶牛 + 突破", "text": "每股经营现金流高于1 且 毛利率高于35% 且 突破20日最高价买入，跌破10日最低价卖出"},
    {"id": "low_pb", "category": "基本面", "name": "低市净率 + 双均线", "text": "市净率低于1.5 且 5日均线上穿20日均线买入，下穿卖出，止损8%"},
    {"id": "value_revert", "category": "基本面", "name": "低估值 + 均值回归", "text": "市盈率低于15 且 收盘价偏离20日均线-6%时买入，回到20日均线上方卖出"},
    {"id": "quality_momentum", "category": "基本面", "name": "高质量动量", "text": "ROE高于15 且 毛利率高于30% 且 突破20日最高价买入，跌破10日最低价卖出，止损10%"},
    # ---------------- 资金管理
    {"id": "swing", "category": "资金", "name": "双均线 + 止盈止损", "text": "5日均线上穿20日均线买入，下穿卖出，止盈25%，止损8%"},
    {"id": "turtle3", "category": "资金", "name": "海龟 20 日 + ATR3 止损", "text": "突破20日最高价买入，跌破10日最低价卖出，ATR3倍止损"},
    {"id": "grid", "category": "资金", "name": "网格交易 3%", "text": "网格交易，每跌3%买入、涨3%卖出"},
    {"id": "dca", "category": "资金", "name": "定投（每 20 交易日）", "text": "定投，每20个交易日买入一次"},
]


# ---------------------------------------------------------------- 策略解析


def _strip_fundamental_phrases(text: str) -> str:
    """把基本面过滤句子从技术描述中剔除，避免其中的数字被误当作均线周期。"""
    cleaned = re.sub(r"(?:市盈率|市净率|PE|PB)\s*(?:低于|小于|不超过|高于|大于)\s*[\d.]+", " ", text, flags=re.I)
    cleaned = re.sub(
        r"(?:每股经营现金流|每股现金流|经营现金流|现金流|ROE|净资产收益率|毛利率|营收增长率|"
        r"营业收入增长率|净利润增长率|营收|收入|净利润)\s*(?:低于|小于|高于|大于|为正|超过)\s*[\d.]*\s*%?",
        " ",
        cleaned,
        flags=re.I,
    )
    return cleaned


def _parse_fundamental_filters(text: str) -> dict[str, Any]:
    patterns = [
        ("peMax", r"市盈率\s*(?:低于|小于|不超过)\s*([\d.]+)"),
        ("peMin", r"市盈率\s*(?:高于|大于)\s*([\d.]+)"),
        ("pbMax", r"市净率\s*(?:低于|小于|不超过)\s*([\d.]+)"),
        ("grossMin", r"毛利率\s*(?:高于|大于)\s*([\d.]+)"),
        ("roeMin", r"(?:ROE|净资产收益率)\s*(?:高于|大于)\s*([\d.]+)"),
        (
            "growthMin",
            r"(?:营收增长率|营业收入增长率|营收增长|收入增长|净利润增长率)\s*(?:高于|大于)\s*([\d.]+)",
        ),
        ("ocfMin", r"(?:每股经营现金流|每股现金流|经营现金流|现金流)\s*(?:高于|大于|超过)\s*([\d.]+)"),
    ]
    filters: dict[str, float] = {}
    for key, pattern in patterns:
        match = re.search(pattern, text, re.I)
        if match:
            filters[key] = float(match.group(1))
    if "ocfMin" not in filters and re.search(r"(?:现金流)\s*为正", text):
        filters["ocfMin"] = 0.0
    labels = {
        "peMax": "市盈率",
        "peMin": "市盈率",
        "pbMax": "市净率",
        "grossMin": "毛利率(%)",
        "roeMin": "ROE(%)",
        "growthMin": "营收增长率(%)",
        "ocfMin": "每股经营现金流(元)",
    }
    return {"filters": filters, "labels": labels}


def _ma_numbers(text: str) -> list[int]:
    numbers = [int(n) for n in re.findall(r"(?:MA|均线)\s*(\d+)", text, re.I)]
    if len(numbers) < 2:
        numbers += [int(n) for n in re.findall(r"(\d+)\s*日(?:均线|线)", text)]
    return numbers


def parse_strategy(text: str) -> dict[str, Any]:
    """把中文策略描述解析成组件化的技术条件 + 基本面过滤。"""
    raw = (text or "").strip()
    fundamental = _parse_fundamental_filters(raw)
    tech_text = _strip_fundamental_phrases(raw)
    upper = tech_text.upper()

    components: list[dict[str, Any]] = []
    buy_rules: list[str] = []
    sell_rules: list[str] = []
    matched: list[str] = []

    stop_loss = re.search(r"止损\s*([\d.]+)\s*%?", tech_text)
    take_profit = re.search(r"止盈\s*([\d.]+)\s*%?", tech_text)
    stop_loss_value = float(stop_loss.group(1)) / 100 if stop_loss else None
    take_profit_value = float(take_profit.group(1)) / 100 if take_profit else None
    atr_match = re.search(r"ATR\s*([\d.]+)\s*倍", tech_text, re.I)
    atr_stop = float(atr_match.group(1)) if atr_match else (2.0 if "海龟" in tech_text else None)

    # 资金管理类：网格 / 定投（独占，不与技术条件组合）
    grid_match = re.search(r"网格", tech_text)
    dca_match = re.search(r"定投", tech_text)
    if grid_match:
        step = re.search(r"每(?:跌|涨)\s*([\d.]+)\s*%", tech_text)
        grid_step = float(step.group(1)) / 100 if step else 0.03
        return {
            "name": f"网格交易（每格 {grid_step * 100:.0f}%）",
            "components": [{"kind": "grid", "step": grid_step}],
            "fundamentalFilters": fundamental["filters"],
            "fundamentalLabels": fundamental["labels"],
            "buyRules": [f"价格较上一格下跌 {grid_step * 100:.0f}% 买入一格"],
            "sellRules": [f"价格较上一格上涨 {grid_step * 100:.0f}% 卖出一格"],
            "matched": ["网格"],
            "stopLoss": None,
            "takeProfit": None,
            "atrStop": None,
            "raw": raw,
            "fallback": False,
            "combo": False,
        }
    if dca_match:
        interval = re.search(r"每\s*(\d+)\s*个?交易日", tech_text)
        dca_interval = int(interval.group(1)) if interval else 20
        return {
            "name": f"定投（每 {dca_interval} 个交易日）",
            "components": [{"kind": "dca", "interval": dca_interval}],
            "fundamentalFilters": fundamental["filters"],
            "fundamentalLabels": fundamental["labels"],
            "buyRules": [f"每 {dca_interval} 个交易日买入一次（每次投入初始资金的 10%）"],
            "sellRules": ["不主动卖出，长期持有"],
            "matched": ["定投"],
            "stopLoss": None,
            "takeProfit": None,
            "atrStop": None,
            "raw": raw,
            "fallback": False,
            "combo": False,
        }

    # 去掉其它指标的“金叉/死叉”描述，避免误判成均线交叉
    ma_text = tech_text
    for keyword in ("KDJ", "MACD", "BOLL", "布林", "RSI"):
        ma_text = re.sub(keyword + r"[^，,。；;且+]{0,10}(金叉|死叉)", " ", ma_text, flags=re.I)

    has_kdj = "KDJ" in upper
    has_boll = "布林" in tech_text or "BOLL" in upper
    has_rsi = "RSI" in upper
    has_macd = "MACD" in upper
    ma_numbers = _ma_numbers(ma_text)

    if has_macd:
        zero_above = "零轴" in tech_text
        components.append({"kind": "macd", "zeroAbove": zero_above})
        buy_rules.append("MACD 金叉（DIF 上穿 DEA）买入" + ("，且 DIF 需在零轴上方" if zero_above else ""))
        sell_rules.append("MACD 死叉（DIF 下穿 DEA）卖出")
        matched.append("MACD")

    if has_kdj:
        components.append({"kind": "kdj"})
        buy_rules.append("KDJ 低位金叉（K 上穿 D 且 K<35）买入")
        sell_rules.append("KDJ 高位死叉或 K>70 卖出")
        matched.append("KDJ")

    if has_rsi:
        low = re.search(r"(?:低于|小于|超卖)\s*(\d{1,2})", tech_text)
        high = re.search(r"(?:高于|大于|超买)\s*(\d{1,2})", tech_text)
        rsi_low = int(low.group(1)) if low else 30
        rsi_high = int(high.group(1)) if high else 70
        components.append({"kind": "rsi", "rsiPeriod": 14, "rsiLow": rsi_low, "rsiHigh": rsi_high})
        buy_rules.append(f"RSI 回落到 {rsi_low} 以下（超卖）买入")
        sell_rules.append(f"RSI 升到 {rsi_high} 以上（超买）卖出")
        matched.append("RSI")

    if has_boll:
        reversion = any(key in tech_text for key in ("下轨", "回归", "均值"))
        period = re.search(r"布林带?.{0,4}?(\d{1,3})", tech_text)
        components.append(
            {
                "kind": "boll",
                "mode": "reversion" if reversion else "breakout",
                "period": int(period.group(1)) if period else 20,
            }
        )
        if reversion:
            buy_rules.append("收盘价跌破布林带下轨买入（超跌回归）")
            sell_rules.append("收盘价回到布林带中轨上方卖出")
        else:
            buy_rules.append("收盘价突破布林带上轨买入（趋势突破）")
            sell_rules.append("收盘价跌破布林带中轨卖出")
        matched.append("BOLL")

    if "多头排列" in tech_text:
        components.append({"kind": "ma_align"})
        buy_rules.append("MA5 > MA10 > MA20 多头排列形成时买入")
        sell_rules.append("MA5 下穿 MA10 卖出")
        matched.append("多头排列")
    elif "回踩" in tech_text:
        window = re.search(r"回踩\s*(\d+)\s*日", tech_text)
        pullback_ma = int(window.group(1)) if window else (ma_numbers[0] if ma_numbers else 20)
        shrink = "缩量" in tech_text
        components.append({"kind": "pullback", "maWindow": pullback_ma, "shrink": shrink})
        buy_rules.append(
            f"价格在 MA{pullback_ma} 上方回踩至均线附近收阳买入" + ("（要求缩量）" if shrink else "")
        )
        sell_rules.append(f"收盘价跌破 MA{pullback_ma} 卖出")
        matched.append(f"回踩MA{pullback_ma}")
    elif ma_numbers and re.search(r"上穿|下穿|金叉|死叉", ma_text):
        if len(ma_numbers) >= 2:
            fast, slow = min(ma_numbers[0], ma_numbers[1]), max(ma_numbers[0], ma_numbers[1])
        else:
            fast, slow = 5, 20
        components.append({"kind": "ma_cross", "maFast": fast, "maSlow": slow})
        buy_rules.append(f"MA{fast} 上穿 MA{slow}（金叉）买入")
        sell_rules.append(f"MA{fast} 下穿 MA{slow}（死叉）卖出")
        matched.append(f"MA{fast}/MA{slow}")

    breakout_match = re.search(r"突破\s*(\d+)\s*日", tech_text) or re.search(r"(\d+)\s*日新高", tech_text)
    breakdown_match = re.search(r"跌破\s*(\d+)\s*日", tech_text) or re.search(r"(\d+)\s*日新低", tech_text)
    if breakout_match:
        window = int(breakout_match.group(1))
        breakdown = int(breakdown_match.group(1)) if breakdown_match else max(10, window // 2)
        components.append({"kind": "breakout", "breakout": window, "breakdown": breakdown})
        buy_rules.append(f"收盘价突破过去 {window} 日最高价买入")
        sell_rules.append(f"收盘价跌破过去 {breakdown} 日最低价卖出")
        matched.append(f"{window}日突破")

    momentum_match = re.search(r"(\d+)\s*日涨幅\s*(?:高于|大于)\s*(-?[\d.]+)", tech_text)
    drop_match = re.search(r"(\d+)\s*日跌幅\s*(?:超过|高于|大于)\s*([\d.]+)", tech_text)
    if momentum_match:
        window = int(momentum_match.group(1))
        threshold = float(momentum_match.group(2)) / 100
        sell_threshold = re.search(r"(\d+)\s*日涨幅\s*(?:低于|小于)\s*(-?[\d.]+)", tech_text)
        sell_value = float(sell_threshold.group(2)) / 100 if sell_threshold else -0.05
        components.append(
            {"kind": "momentum", "window": window, "buyThreshold": threshold, "sellThreshold": sell_value}
        )
        buy_rules.append(f"{window} 日涨幅达到 {threshold * 100:.0f}% 买入（动量）")
        sell_rules.append(f"{window} 日涨幅回落到 {sell_value * 100:.0f}% 以下卖出")
        matched.append("动量")
    elif drop_match:
        window = int(drop_match.group(1))
        drop = float(drop_match.group(2)) / 100
        rebound = re.search(r"涨幅\s*(?:超过|高于)\s*([\d.]+)", tech_text)
        rebound_value = float(rebound.group(1)) / 100 if rebound else 0.05
        components.append({"kind": "rebound", "window": window, "drop": drop, "rebound": rebound_value})
        buy_rules.append(f"{window} 日跌幅超过 {drop * 100:.0f}% 买入（超跌）")
        sell_rules.append(f"{window} 日涨幅超过 {rebound_value * 100:.0f}% 卖出（反弹到位）")
        matched.append("超跌反弹")

    deviation_window = re.search(r"偏离\s*(\d+)\s*日", tech_text)
    deviation_value = re.search(r"(-[\d.]+)\s*%", tech_text)
    if deviation_window and deviation_value and "偏离" in tech_text:
        window = int(deviation_window.group(1))
        deviation = float(deviation_value.group(1)) / 100
        components.append({"kind": "deviation", "maWindow": window, "deviation": deviation})
        buy_rules.append(f"收盘价低于 MA{window} 达 {abs(deviation) * 100:.0f}% 时买入")
        sell_rules.append(f"收盘价回到 MA{window} 上方卖出")
        matched.append(f"MA{window}偏离回归")

    volume_match = re.search(r"成交量\s*(放大|高于|缩量|萎缩)\s*(?:.*?)([\d.]+)\s*倍", tech_text)
    shrink_volume = "缩量" in tech_text or "萎缩" in tech_text
    if volume_match or shrink_volume:
        factor = float(volume_match.group(2)) if volume_match and volume_match.group(2) else (1.5 if not shrink_volume else 0.8)
        components.append(
            {"kind": "volume", "mode": "shrink" if shrink_volume else "expand", "factor": factor}
        )
        buy_rules.append(
            f"成交量{'低于' if shrink_volume else '高于'} 20 日均量 {factor:g} 倍（量能确认）"
        )
        matched.append("量能")

    if not components:
        components.append({"kind": "ma_cross", "maFast": 5, "maSlow": 20})
        buy_rules.append("MA5 上穿 MA20（金叉）买入")
        sell_rules.append("MA5 下穿 MA20（死叉）卖出")
        matched.append("未命中，默认 MA5/MA20")

    if stop_loss_value:
        sell_rules.append(f"持仓浮亏达到 {stop_loss_value * 100:.1f}% 时止损离场")
    if take_profit_value:
        sell_rules.append(f"持仓浮盈达到 {take_profit_value * 100:.1f}% 时止盈离场")
    if atr_stop:
        sell_rules.append(f"从持仓最高价回落 {atr_stop:g} 倍 ATR 时止损离场（海龟式跟踪止损）")

    filters = fundamental["filters"]
    if filters:
        descriptions = []
        for key, value in filters.items():
            label = fundamental["labels"].get(key, key)
            direction = "≤" if key.endswith("Max") else "≥"
            descriptions.append(f"{label} {direction} {value:g}")
        buy_rules.append("基本面过滤：" + " 且 ".join(descriptions) + "（当前快照）")

    combo = len(components) > 1
    if combo:
        name = "组合策略：" + " + ".join(item for item in matched if not item.startswith("未命中"))
    else:
        first = components[0]
        name_map = {
            "ma_cross": f"MA{first.get('maFast')} / MA{first.get('maSlow')} 双均线策略",
            "macd": "MACD 金叉死叉策略",
            "kdj": "KDJ 低位金叉策略",
            "rsi": f"RSI({first.get('rsiLow')}/{first.get('rsiHigh')}) 反转策略",
            "boll": "布林带" + ("下轨回归" if first.get("mode") == "reversion" else "上轨突破") + "策略",
            "ma_align": "均线多头排列策略",
            "pullback": f"回踩 MA{first.get('maWindow')} 策略",
            "breakout": f"{first.get('breakout')} 日突破策略",
            "momentum": "动量策略",
            "rebound": "超跌反弹策略",
            "deviation": f"MA{first.get('maWindow')} 均值回归策略",
            "volume": "量能策略",
        }
        name = name_map.get(first["kind"], "量化策略")

    if filters:
        name = f"{name}（含基本面过滤）"
    if atr_stop:
        name = f"{name}（ATR 跟踪止损）"

    return {
        "name": name,
        "components": components,
        "fundamentalFilters": filters,
        "fundamentalLabels": fundamental["labels"],
        "buyRules": buy_rules,
        "sellRules": sell_rules,
        "matched": matched,
        "stopLoss": stop_loss_value,
        "takeProfit": take_profit_value,
        "atrStop": atr_stop,
        "raw": raw,
        "fallback": not matched,
        "combo": combo,
    }


# ---------------------------------------------------------------- 指标


def _ma(values: list[float], window: int) -> list[float | None]:
    result: list[float | None] = [None] * len(values)
    total = 0.0
    for index, value in enumerate(values):
        total += value
        if index >= window:
            total -= values[index - window]
        if index >= window - 1:
            result[index] = total / window
    return result


def _ema(values: list[float], window: int) -> list[float]:
    alpha = 2 / (window + 1)
    result = [values[0]]
    for value in values[1:]:
        result.append(result[-1] + alpha * (value - result[-1]))
    return result


def _rsi(values: list[float], window: int = 14) -> list[float | None]:
    result: list[float | None] = [None] * len(values)
    if len(values) <= window:
        return result
    gains, losses = 0.0, 0.0
    for index in range(1, window + 1):
        delta = values[index] - values[index - 1]
        gains += max(delta, 0)
        losses += max(-delta, 0)
    avg_gain, avg_loss = gains / window, losses / window
    result[window] = 100.0 if avg_loss == 0 else 100 - 100 / (1 + avg_gain / avg_loss)
    for index in range(window + 1, len(values)):
        delta = values[index] - values[index - 1]
        avg_gain = (avg_gain * (window - 1) + max(delta, 0)) / window
        avg_loss = (avg_loss * (window - 1) + max(-delta, 0)) / window
        result[index] = 100.0 if avg_loss == 0 else 100 - 100 / (1 + avg_gain / avg_loss)
    return result


def _rolling(values: list[float], window: int, fn) -> list[float | None]:
    result: list[float | None] = [None] * len(values)
    for index in range(window - 1, len(values)):
        result[index] = fn(values[index - window + 1 : index + 1])
    return result


def _atr(highs: list[float], lows: list[float], closes: list[float], window: int = 14) -> list[float | None]:
    trs: list[float] = []
    for index in range(len(closes)):
        if index == 0:
            trs.append(highs[0] - lows[0])
            continue
        trs.append(
            max(
                highs[index] - lows[index],
                abs(highs[index] - closes[index - 1]),
                abs(lows[index] - closes[index - 1]),
            )
        )
    return _rolling(trs, window, mean)


def _kdj(highs: list[float], lows: list[float], closes: list[float], window: int = 9):
    k_values: list[float | None] = []
    d_values: list[float | None] = []
    k, d = 50.0, 50.0
    for index in range(len(closes)):
        start = max(0, index - window + 1)
        highest = max(highs[start : index + 1])
        lowest = min(lows[start : index + 1])
        rsv = 50.0 if highest == lowest else (closes[index] - lowest) / (highest - lowest) * 100
        k = (2 / 3) * k + (1 / 3) * rsv
        d = (2 / 3) * d + (1 / 3) * k
        if index < window - 1:
            k_values.append(None)
            d_values.append(None)
        else:
            k_values.append(k)
            d_values.append(d)
    return k_values, d_values


def _component_signals(
    component: dict[str, Any],
    closes: list[float],
    highs: list[float],
    lows: list[float],
    volumes: list[float],
) -> tuple[list[bool], list[bool], int]:
    n = len(closes)
    buy = [False] * n
    sell = [False] * n
    kind = component["kind"]

    if kind == "ma_cross":
        fast = _ma(closes, int(component["maFast"]))
        slow = _ma(closes, int(component["maSlow"]))
        for i in range(1, n):
            if None in (fast[i], slow[i], fast[i - 1], slow[i - 1]):
                continue
            if fast[i - 1] <= slow[i - 1] and fast[i] > slow[i]:
                buy[i] = True
            if fast[i - 1] >= slow[i - 1] and fast[i] < slow[i]:
                sell[i] = True
        return buy, sell, int(component["maSlow"]) + 1

    if kind == "macd":
        ema12 = _ema(closes, 12)
        ema26 = _ema(closes, 26)
        dif = [a - b for a, b in zip(ema12, ema26)]
        dea = _ema(dif, 9)
        for i in range(1, n):
            cross_up = dif[i - 1] <= dea[i - 1] and dif[i] > dea[i]
            cross_down = dif[i - 1] >= dea[i - 1] and dif[i] < dea[i]
            if cross_up and (not component.get("zeroAbove") or dif[i] > 0):
                buy[i] = True
            if cross_down:
                sell[i] = True
        return buy, sell, 35

    if kind == "ma_align":
        ma5, ma10, ma20 = _ma(closes, 5), _ma(closes, 10), _ma(closes, 20)
        for i in range(1, n):
            if None in (ma5[i], ma10[i], ma20[i], ma5[i - 1], ma10[i - 1], ma20[i - 1]):
                continue
            aligned = ma5[i] > ma10[i] > ma20[i]
            was_aligned = ma5[i - 1] > ma10[i - 1] > ma20[i - 1]
            if aligned and not was_aligned:
                buy[i] = True
            if ma5[i - 1] >= ma10[i - 1] and ma5[i] < ma10[i]:
                sell[i] = True
        return buy, sell, 21

    if kind == "pullback":
        window = int(component["maWindow"])
        ma = _ma(closes, window)
        avg_vol = _ma(volumes, 20)
        for i in range(1, n):
            if ma[i] is None or ma[i - 1] is None:
                continue
            near = lows[i] <= ma[i] * 1.015
            above = closes[i] > ma[i]
            yang = closes[i] > closes[i - 1]
            volume_ok = True
            if component.get("shrink") and avg_vol[i]:
                volume_ok = volumes[i] <= avg_vol[i] * 0.9
            if above and near and yang and volume_ok:
                buy[i] = True
            if closes[i] < ma[i]:
                sell[i] = True
        return buy, sell, window + 1

    if kind == "boll":
        period = int(component.get("period", 20))
        mid = _ma(closes, period)
        std = _rolling(closes, period, pstdev)
        reversion = component.get("mode") == "reversion"
        for i in range(1, n):
            if mid[i] is None or std[i] is None:
                continue
            upper = mid[i] + 2 * std[i]
            lower = mid[i] - 2 * std[i]
            if reversion:
                if closes[i] < lower:
                    buy[i] = True
                if closes[i] > mid[i]:
                    sell[i] = True
            else:
                if closes[i] > upper and (mid[i - 1] is not None and std[i - 1] is not None and closes[i - 1] <= mid[i - 1] + 2 * std[i - 1]):
                    buy[i] = True
                if closes[i] < mid[i]:
                    sell[i] = True
        return buy, sell, period + 1

    if kind == "kdj":
        k_values, d_values = _kdj(highs, lows, closes)
        for i in range(1, n):
            if None in (k_values[i], d_values[i], k_values[i - 1], d_values[i - 1]):
                continue
            if k_values[i - 1] <= d_values[i - 1] and k_values[i] > d_values[i] and k_values[i] < 35:
                buy[i] = True
            if k_values[i] > 70 or (k_values[i - 1] >= d_values[i - 1] and k_values[i] < d_values[i]):
                sell[i] = True
        return buy, sell, 12

    if kind == "rsi":
        rsi = _rsi(closes, int(component.get("rsiPeriod", 14)))
        for i in range(1, n):
            if rsi[i] is None:
                continue
            if rsi[i] <= component["rsiLow"]:
                buy[i] = True
            if rsi[i] >= component["rsiHigh"]:
                sell[i] = True
        return buy, sell, int(component.get("rsiPeriod", 14)) + 2

    if kind == "breakout":
        lookback = int(component["breakout"])
        breakdown = int(component["breakdown"])
        highest = _rolling(highs, lookback, max)
        lowest = _rolling(lows, breakdown, min)
        for i in range(1, n):
            if highest[i - 1] is not None and closes[i] > highest[i - 1]:
                buy[i] = True
            if lowest[i - 1] is not None and closes[i] < lowest[i - 1]:
                sell[i] = True
        return buy, sell, max(lookback, breakdown) + 1

    if kind == "momentum":
        window = int(component["window"])
        for i in range(window, n):
            ret = closes[i] / closes[i - window] - 1
            if ret >= component["buyThreshold"]:
                buy[i] = True
            if ret <= component["sellThreshold"]:
                sell[i] = True
        return buy, sell, window + 1

    if kind == "rebound":
        window = int(component["window"])
        for i in range(window, n):
            ret = closes[i] / closes[i - window] - 1
            if ret <= -component["drop"]:
                buy[i] = True
            if ret >= component["rebound"]:
                sell[i] = True
        return buy, sell, window + 1

    if kind == "deviation":
        window = int(component["maWindow"])
        ma = _ma(closes, window)
        for i in range(1, n):
            if ma[i] is None:
                continue
            deviation = closes[i] / ma[i] - 1
            if deviation <= component["deviation"]:
                buy[i] = True
            if closes[i] > ma[i]:
                sell[i] = True
        return buy, sell, window + 1

    if kind == "volume":
        avg_vol = _ma(volumes, 20)
        factor = float(component.get("factor", 1.5))
        for i in range(n):
            if not avg_vol[i]:
                continue
            ratio = volumes[i] / avg_vol[i]
            buy[i] = ratio >= factor if component.get("mode") == "expand" else ratio <= factor
        return buy, sell, 21  # 仅作买入确认，不产生卖出信号

    return buy, sell, 1


# ---------------------------------------------------------------- 基本面


async def _tencent_fundamentals(code: str) -> dict[str, Any]:
    """从腾讯快照取 PE(TTM) 与 PB。"""
    source_code = market.to_source_code(code)
    if market._is_us(source_code):
        return {}
    try:
        response = await market._http().get(f"{TENCENT_QUOTE_URL}{source_code}", timeout=8)
        response.raise_for_status()
    except Exception:  # noqa: BLE001
        return {}
    text = response.content.decode("gbk", errors="ignore")
    body = text.partition('"')[2].rpartition('"')[0].split("~")
    if len(body) < 50:
        return {}

    def number(index: int) -> float | None:
        try:
            value = float(body[index])
            return value if value > 0 else None
        except (ValueError, IndexError):
            return None

    return {"pe": number(39), "pb": number(46)}


async def _eastmoney_financials(code: str) -> dict[str, Any]:
    """东财 F10 主要指标：销售毛利率、加权 ROE、营收同比、每股经营现金流。"""
    upper = code.upper()
    if not upper.endswith((".SH", ".SZ")):
        return {}
    symbol, suffix = upper.split(".")
    try:
        response = await market._http().get(
            EM_F10_URL,
            params={"type": 0, "code": f"{suffix}{symbol}"},
            headers=market.EASTMONEY_HEADERS,
            timeout=10,
        )
        response.raise_for_status()
        rows = (response.json() or {}).get("data") or []
    except Exception:  # noqa: BLE001
        return {}
    if not rows:
        return {}
    row = rows[0]
    mapping = {
        "grossMargin": "XSMLL",
        "roe": "ROEJQ",
        "revenueGrowth": "TOTALOPERATEREVETZ",
        "operatingCashFlow": "MGJYXJJE",
    }
    result: dict[str, Any] = {}
    for key, field in mapping.items():
        value = row.get(field)
        if value is not None:
            try:
                result[key] = float(value)
            except (TypeError, ValueError):
                continue
    return result


async def _sina_financials(code: str) -> dict[str, Any]:
    """新浪财务指标页兜底：毛利率、ROE、营收增速、每股经营现金流（最近一期非空值）。"""
    if not code.upper().endswith((".SH", ".SZ")):
        return {}
    symbol = code.split(".")[0]
    result: dict[str, Any] = {}
    for year in (datetime.now().year, datetime.now().year - 1):
        try:
            response = await market._http().get(
                SINA_FINANCE_URL.format(symbol=symbol, year=year),
                headers={"Referer": "https://finance.sina.com.cn/"},
                timeout=10,
            )
            html = response.content.decode("gbk", errors="ignore")
        except Exception:  # noqa: BLE001
            continue
        if "销售毛利率" not in html:
            continue
        result.update(_parse_sina_ratios(html))
        if len(result) >= 4:
            break
    return result


def _parse_sina_ratios(html: str) -> dict[str, Any]:
    def first_value(label: str) -> float | None:
        match = re.search(label + r"[^<]*\([^)]*\)</a></td>(.*?)</tr>", html, re.S)
        if not match:
            return None
        for cell in re.findall(r"<td[^>]*>([^<]*)</td>", match.group(1)):
            cell = cell.strip()
            if cell in ("", "--", "&#8212;", "-"):
                continue
            try:
                return float(cell)
            except ValueError:
                continue
        return None

    ratios = {
        "grossMargin": first_value("销售毛利率"),
        "roe": first_value("净资产收益率"),
        "revenueGrowth": first_value("主营业务收入增长率"),
        "operatingCashFlow": first_value("每股经营性现金流"),
    }
    return {key: value for key, value in ratios.items() if value is not None}


async def _fetch_fundamentals(code: str) -> dict[str, Any]:
    snapshot = await _tencent_fundamentals(code)
    snapshot.update(await _eastmoney_financials(code))
    missing = {"grossMargin", "roe", "revenueGrowth", "operatingCashFlow"} - set(snapshot)
    if missing:
        fallback = await _sina_financials(code)
        snapshot.update({key: value for key, value in fallback.items() if key in missing})
    return snapshot


def _check_fundamentals(
    filters: dict[str, float], labels: dict[str, str], snapshot: dict[str, Any]
) -> dict[str, Any]:
    metric_map = {
        "peMax": ("pe", "市盈率", "max"),
        "peMin": ("pe", "市盈率", "min"),
        "pbMax": ("pb", "市净率", "max"),
        "grossMin": ("grossMargin", "毛利率(%)", "min"),
        "roeMin": ("roe", "ROE(%)", "min"),
        "growthMin": ("revenueGrowth", "营收增长率(%)", "min"),
        "ocfMin": ("operatingCashFlow", "每股经营现金流(元)", "min"),
    }
    checks = []
    passed = True
    for key, required in filters.items():
        field, label, mode = metric_map[key]
        actual = snapshot.get(field)
        if actual is None:
            checks.append(
                {
                    "label": label,
                    "required": required,
                    "actual": None,
                    "passed": None,
                    "note": "数据缺失，该条件未生效",
                }
            )
            continue
        ok = actual <= required if mode == "max" else actual >= required
        passed = passed and ok
        checks.append(
            {
                "label": label,
                "required": required,
                "actual": round(actual, 2),
                "passed": ok,
                "note": "",
            }
        )
    return {
        "enabled": bool(filters),
        "passed": passed,
        "checks": checks,
        "snapshot": {
            key: (round(value, 2) if isinstance(value, (int, float)) else value)
            for key, value in snapshot.items()
        },
    }


# ---------------------------------------------------------------- 回测引擎


def _summarize(
    items: list[dict[str, Any]],
    equity: list[float],
    trades: list[dict[str, Any]],
    capital: float,
    shares_left: int | float,
    fractional: bool,
) -> dict[str, Any]:
    closes = [item["close"] for item in items]
    final_equity = equity[-1] if equity else capital
    peak = equity[0] if equity else capital
    max_drawdown = 0.0
    for value in equity:
        peak = max(peak, value)
        max_drawdown = min(max_drawdown, value / peak - 1)

    returns = [equity[i] / equity[i - 1] - 1 for i in range(1, len(equity)) if equity[i - 1] > 0]
    volatility = pstdev(returns) if len(returns) > 2 else 0.0
    sharpe = (mean(returns) / volatility * math.sqrt(TRADING_DAYS)) if volatility > 0 else 0.0

    closed = [t for t in trades if t["side"] == "卖出" and "pnl" in t]
    wins = [t for t in closed if t["pnl"] > 0]
    losses = [t for t in closed if t["pnl"] <= 0]
    win_rate = len(wins) / len(closed) if closed else 0.0
    avg_win = mean([t["pnl"] for t in wins]) if wins else 0.0
    avg_loss = abs(mean([t["pnl"] for t in losses])) if losses else 0.0

    total_return = final_equity / capital - 1
    days = max(len(items), 1)
    annual_return = (1 + total_return) ** (TRADING_DAYS / days) - 1 if total_return > -1 else -1.0

    step = max(1, len(items) // 160)
    equity_curve = [{"date": items[i]["date"], "value": round(equity[i], 2)} for i in range(0, len(items), step)]
    if equity_curve[-1]["date"] != items[-1]["date"]:
        equity_curve.append({"date": items[-1]["date"], "value": round(equity[-1], 2)})
    benchmark = [
        {"date": items[i]["date"], "value": round(capital * closes[i] / closes[0], 2)}
        for i in range(0, len(items), step)
    ]
    if benchmark[-1]["date"] != items[-1]["date"]:
        benchmark.append({"date": items[-1]["date"], "value": round(capital * closes[-1] / closes[0], 2)})

    return {
        "metrics": {
            "totalReturn": round(total_return, 4),
            "annualReturn": round(annual_return, 4),
            "maxDrawdown": round(max_drawdown, 4),
            "sharpe": round(sharpe, 2),
            "winRate": round(win_rate, 4),
            "tradeCount": len(trades),
            "closedCount": len(closed),
            "avgWin": round(avg_win, 2),
            "avgLoss": round(avg_loss, 2),
            "profitFactor": round(avg_win / avg_loss, 2) if avg_loss > 0 else None,
            "buyHoldReturn": round(closes[-1] / closes[0] - 1, 4),
            "finalEquity": round(final_equity, 2),
            "openPosition": shares_left > 0,
            "fractionalFill": fractional,
        },
        "equity": equity_curve,
        "benchmark": benchmark,
        "trades": trades[-12:],
    }


def _run_grid(items: list[dict[str, Any]], parsed: dict[str, Any], capital: float) -> dict[str, Any]:
    """网格交易：价格较上一格跌 step 买一格、涨 step 卖一格（按收盘价近似成交）。"""
    step = parsed["components"][0]["step"]
    cash, shares, anchor = capital, 0.0, items[0]["close"]
    chunk = capital / 5
    trades: list[dict[str, Any]] = []
    equity: list[float] = []
    for item in items:
        price = item["close"]
        if price <= anchor * (1 - step) and cash >= chunk:
            qty = chunk / price
            cash -= qty * price
            shares += qty
            anchor = price
            trades.append({"date": item["date"], "side": "买入", "price": round(price, 2), "shares": round(qty, 2), "reason": "网格买入"})
        elif price >= anchor * (1 + step) and shares > 0:
            qty = min(shares, chunk / price)
            cost_basis = anchor
            cash += qty * price
            shares -= qty
            anchor = price
            trades.append(
                {
                    "date": item["date"],
                    "side": "卖出",
                    "price": round(price, 2),
                    "shares": round(qty, 2),
                    "pnl": round(qty * (price - cost_basis), 2),
                    "reason": "网格卖出",
                }
            )
        equity.append(cash + shares * price)
    return _summarize(items, equity, trades, capital, shares, True)


def _run_dca(items: list[dict[str, Any]], parsed: dict[str, Any], capital: float) -> dict[str, Any]:
    """定投：每 N 个交易日买入初始资金的 10%（按收盘价近似成交）。"""
    interval = max(1, int(parsed["components"][0]["interval"]))
    batch = capital * 0.1
    cash, shares = capital, 0.0
    trades: list[dict[str, Any]] = []
    equity: list[float] = []
    for index, item in enumerate(items):
        price = item["close"]
        if index % interval == 0 and cash >= batch:
            qty = batch / price
            cash -= qty * price
            shares += qty
            trades.append({"date": item["date"], "side": "买入", "price": round(price, 2), "shares": round(qty, 2), "reason": "定投"})
        equity.append(cash + shares * price)
    return _summarize(items, equity, trades, capital, shares, True)


def _run_backtest(
    items: list[dict[str, Any]],
    parsed: dict[str, Any],
    capital: float,
    fundamental: dict[str, Any],
) -> dict[str, Any]:
    closes = [item["close"] for item in items]
    highs = [item["high"] for item in items]
    lows = [item["low"] for item in items]
    volumes = [item.get("volume") or 0 for item in items]
    n = len(items)

    buy_all = [True] * n
    sell_any = [False] * n
    warmup = 1
    for component in parsed["components"]:
        buy, sell, warm = _component_signals(component, closes, highs, lows, volumes)
        warmup = max(warmup, warm)
        buy_all = [a and b for a, b in zip(buy_all, buy)]
        sell_any = [a or b for a, b in zip(sell_any, sell)]

    atr_series = _atr(highs, lows, closes) if parsed.get("atrStop") else [None] * n

    gate_blocked = fundamental["enabled"] and not fundamental["passed"]
    if gate_blocked:
        buy_all = [False] * n

    cash = capital
    shares = 0
    entry_price = 0.0
    highest_close = 0.0
    pending: str | None = None
    pending_reason = ""
    equity: list[float] = []
    trades: list[dict[str, Any]] = []
    fractional_fill = False

    for i in range(n):
        open_price = items[i]["open"] or closes[i]

        if pending == "buy" and shares == 0:
            budget = cash * 0.98
            lots = int(budget / open_price / 100) * 100
            if lots == 0 and budget >= open_price:
                lots = int(budget / open_price)
                fractional_fill = True
            if lots > 0:
                amount = lots * open_price
                fee = max(amount * COMMISSION_RATE, MIN_COMMISSION) + amount * TRANSFER_FEE_RATE
                if amount + fee <= cash:
                    cash -= amount + fee
                    shares = lots
                    entry_price = open_price
                    highest_close = closes[i]
                    trades.append(
                        {
                            "date": items[i]["date"],
                            "side": "买入",
                            "price": round(open_price, 2),
                            "shares": lots,
                            "reason": pending_reason or "策略信号",
                        }
                    )
        elif pending == "sell" and shares > 0:
            amount = shares * open_price
            fee = (
                max(amount * COMMISSION_RATE, MIN_COMMISSION)
                + amount * STAMP_TAX_RATE
                + amount * TRANSFER_FEE_RATE
            )
            cash += amount - fee
            pnl = (open_price - entry_price) * shares - fee
            trades.append(
                {
                    "date": items[i]["date"],
                    "side": "卖出",
                    "price": round(open_price, 2),
                    "shares": shares,
                    "pnl": round(pnl, 2),
                    "reason": pending_reason or "策略信号",
                }
            )
            shares = 0
            entry_price = 0.0
            highest_close = 0.0
        pending = None
        pending_reason = ""

        if i >= warmup:
            if shares == 0 and buy_all[i]:
                pending, pending_reason = "buy", "买入信号"
            elif shares > 0 and sell_any[i]:
                pending, pending_reason = "sell", "卖出信号"

        if shares > 0:
            highest_close = max(highest_close, closes[i])
            change = closes[i] / entry_price - 1
            if parsed["stopLoss"] and change <= -parsed["stopLoss"]:
                pending, pending_reason = "sell", "止损"
            elif parsed["takeProfit"] and change >= parsed["takeProfit"]:
                pending, pending_reason = "sell", "止盈"
            elif parsed.get("atrStop") and atr_series[i]:
                if closes[i] < highest_close - parsed["atrStop"] * atr_series[i]:
                    pending, pending_reason = "sell", "ATR 跟踪止损"

        equity.append(cash + shares * closes[i])

    return _summarize(items, equity, trades, capital, shares, fractional_fill)


# ---------------------------------------------------------------- 数据加载


async def _load_history(code: str, bars: int) -> list[dict[str, Any]]:
    source_code = market.to_source_code(code)
    if market._is_us(source_code):
        return await market._load_sina_us_kline(source_code, keep=bars)
    return await market._load_tencent_kline(code, "day", bars)


async def _load_sina_a_history(code: str, keep: int = 1500) -> list[dict[str, Any]]:
    """新浪 A 股日线（最多约 1023 根），用于腾讯历史不够长时的兜底。"""
    response = await market._http().get(
        SINA_KLINE_URL,
        params={"symbol": market.to_source_code(code), "scale": 240, "ma": "no", "datalen": keep},
        headers=market.SINA_SECTOR_HEADERS,
        timeout=15,
    )
    response.raise_for_status()
    rows = response.json() or []
    items = []
    for row in rows:
        try:
            items.append(
                {
                    "date": str(row["day"])[:10],
                    "open": float(row["open"]),
                    "high": float(row["high"]),
                    "low": float(row["low"]),
                    "close": float(row["close"]),
                    "volume": float(row.get("volume") or 0),
                }
            )
        except (KeyError, TypeError, ValueError):
            continue
    return items


def _filter_range(
    items: list[dict[str, Any]], start: str | None, end: str | None
) -> list[dict[str, Any]]:
    filtered = items
    if start:
        filtered = [item for item in filtered if item["date"] >= start]
    if end:
        filtered = [item for item in filtered if item["date"] <= end]
    return filtered


async def run_backtest(
    code: str,
    text: str,
    capital: float = 100000.0,
    bars: int = 600,
    start: str | None = None,
    end: str | None = None,
) -> dict[str, Any]:
    parsed = parse_strategy(text)
    request_bars = 1200 if (start or end) else bars

    try:
        items = await _load_history(code, request_bars)
        source = "sina" if market._is_us(market.to_source_code(code)) else "tencent"
    except Exception:  # noqa: BLE001 - 腾讯不可用时退回库内日线
        payload = await market.fetch_kline(code, min(request_bars, 250), "day")
        items = payload["items"]
        source = payload["source"]

    # 起始日期早于现有历史时，尝试用新浪更长历史补齐（A股，最多约 1023 根）
    if start and items and items[0]["date"] > start and not market._is_us(market.to_source_code(code)):
        try:
            longer = await _load_sina_a_history(code)
            if longer and longer[0]["date"] < items[0]["date"]:
                items = longer
                source = "sina"
        except Exception:  # noqa: BLE001
            pass

    items = _filter_range(items, start, end)
    if len(items) < 40:
        raise ValueError("所选区间内可用日线不足 40 根，请放宽时间范围")

    snapshot = await _fetch_fundamentals(code) if parsed["fundamentalFilters"] else {}
    fundamental = _check_fundamentals(parsed["fundamentalFilters"], parsed["fundamentalLabels"], snapshot)

    kind = parsed["components"][0]["kind"]
    if kind == "grid":
        result = _run_grid(items, parsed, capital)
    elif kind == "dca":
        result = _run_dca(items, parsed, capital)
    else:
        result = _run_backtest(items, parsed, capital, fundamental)

    name: str | None = None
    try:
        quotes = await market.fetch_quotes([code])
        name = (quotes.get("items") or [{}])[0].get("name")
    except Exception:  # noqa: BLE001
        name = None

    notes: list[str] = []
    if fundamental["enabled"] and not fundamental["passed"]:
        notes.append("当前基本面不满足过滤条件，策略在此期间不产生交易（基本面为当前快照，存在前视偏差）")
    for check in fundamental.get("checks", []):
        if check.get("note"):
            notes.append(f"{check['label']}：{check['note']}")

    return {
        "code": code.upper(),
        "name": name or code.upper(),
        "source": source,
        "updatedAt": datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S"),
        "period": {"start": items[0]["date"], "end": items[-1]["date"], "bars": len(items)},
        "requestedRange": {"start": start or "", "end": end or ""},
        "strategy": {
            "name": parsed["name"],
            "buyRules": parsed["buyRules"],
            "sellRules": parsed["sellRules"],
            "matched": parsed["matched"],
            "fallback": parsed["fallback"],
            "combo": parsed["combo"],
            "components": [component["kind"] for component in parsed["components"]],
            "raw": parsed["raw"],
        },
        "fundamental": fundamental,
        "capital": capital,
        **result,
        "notes": notes,
        "disclaimer": DISCLAIMER,
    }


def default_range() -> tuple[str, str]:
    today = datetime.now()
    return (today - timedelta(days=365 * 3)).strftime("%Y-%m-%d"), today.strftime("%Y-%m-%d")
