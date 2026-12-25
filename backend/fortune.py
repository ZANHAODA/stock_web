"""股票算命（娱乐向）：按上市日期的四柱八字，给出趣味解读与“涨跌性格”。

说明：
- 上市日期取东方财富 F10 的上市日期，失败时回退新浪个股资料页；
- 上市时刻按交易所 9:30 开盘，结合交易所经度换算真太阳时（含均时差近似）；
- 四柱八字用太阳视黄经推算节气（精度约十几分钟），年柱以立春为界、月柱以十二节为界；
- 所有结论均为娱乐内容，不构成任何投资建议。
"""

from __future__ import annotations

import math
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any

from . import market

EASTMONEY_STOCK_URL = "https://push2.eastmoney.com/api/qt/stock/get"
SINA_CORP_URL = "https://vip.stock.finance.sina.com.cn/corp/go.php/vCI_CorpInfo/stockid/{symbol}.phtml"

# 交易所经度（用于真太阳时换算）
EXCHANGES = {
    "SH": {"name": "上海证券交易所", "longitude": 121.47, "city": "上海"},
    "SZ": {"name": "深圳证券交易所", "longitude": 114.06, "city": "深圳"},
}

GAN = "甲乙丙丁戊己庚辛壬癸"
ZHI = "子丑寅卯辰巳午未申酉戌亥"
WUXING_GAN = {
    "甲": "木", "乙": "木", "丙": "火", "丁": "火", "戊": "土",
    "己": "土", "庚": "金", "辛": "金", "壬": "水", "癸": "水",
}
WUXING_ZHI = {
    "子": "水", "丑": "土", "寅": "木", "卯": "木", "辰": "土", "巳": "火",
    "午": "火", "未": "土", "申": "金", "酉": "金", "戌": "土", "亥": "水",
}
# 十二节对应太阳黄经（小寒 -> 大雪），顺序即 1 月到 12 月
JIE_LONGITUDES = [285, 315, 345, 15, 45, 75, 105, 135, 165, 195, 225, 255]
JIE_NAMES = ["小寒", "立春", "惊蛰", "清明", "立夏", "芒种", "小暑", "立秋", "白露", "寒露", "立冬", "大雪"]

BEIJING_TZ = timezone(timedelta(hours=8))

ELEMENT_STOCK_STYLE = {
    "木": ("成长型", "生发向上、扩张欲强，成长期弹性最大，但怕“缺水”（资金断流）与过旺（过热透支）"),
    "火": ("情绪型", "情绪驱动、来去极快，题材催化时爆发力最强，也最容易高开低走"),
    "土": ("稳健型", "厚重稳健、走势偏慢，抗跌能力强但爆发力有限，适合长线底仓"),
    "金": ("价值型", "讲纪律、重估值与分红，走势以区间震荡与台阶式上行为主"),
    "水": ("流动性驱动", "随资金潮汐起落，牛市涨得猛、熊市回撤也深，最怕缩量"),
}
ELEMENT_SEASON = {
    "木": "春气当令，主生发扩张",
    "火": "夏气当令，主热烈外放",
    "土": "四季之末，主厚重守成",
    "金": "秋气当令，主收敛肃杀",
    "水": "冬气当令，主潜藏流动",
}
SHENG_ME = {"木": "水", "火": "木", "土": "火", "金": "土", "水": "金"}  # 生我者
SHENG_BY_ME = {"木": "火", "火": "土", "土": "金", "金": "水", "水": "木"}  # 我生者
KE_ME = {"木": "金", "火": "水", "土": "木", "金": "火", "水": "土"}  # 克我者
KE_BY_ME = {"木": "土", "火": "金", "土": "水", "金": "木", "水": "火"}  # 我克者

DISCLAIMER = (
    "本页为传统文化娱乐内容：八字由上市日期机械推演，与公司基本面、行业景气、资金面无关，"
    "“性格”“趋势”均为拟人化的趣味解读，不构成任何投资建议，请勿据此买卖。"
)


# ---------------------------------------------------------------- 上市信息


async def _fetch_ipo_info(code: str) -> dict[str, Any]:
    """返回 {name, exchange, listDate}；交易所由代码后缀推断。"""
    raw = code.strip().upper()
    if "." not in raw:
        raise ValueError("股票算命目前仅支持 A 股（形如 600519.SH / 000001.SZ）")

    symbol, suffix = raw.split(".", 1)
    if suffix not in EXCHANGES:
        raise ValueError("股票算命目前仅支持沪深 A 股")

    name: str | None = None
    list_date: str | None = None

    try:
        response = await market._http().get(
            EASTMONEY_STOCK_URL,
            params={"secid": f"{1 if suffix == 'SH' else 0}.{symbol}", "fields": "f57,f58,f189"},
            headers=market.EASTMONEY_HEADERS,
        )
        response.raise_for_status()
        data = (response.json() or {}).get("data") or {}
        name = data.get("f58") or None
        raw_date = data.get("f189")
        if isinstance(raw_date, int) and 19900101 <= raw_date <= 21001231:
            text = str(raw_date)
            list_date = f"{text[:4]}-{text[4:6]}-{text[6:]}"
    except Exception:  # noqa: BLE001 - 东财不可用时回退新浪
        pass

    if not list_date:
        try:
            response = await market._http().get(
                SINA_CORP_URL.format(symbol=symbol),
                headers=market.SINA_SECTOR_HEADERS,
            )
            response.raise_for_status()
            html = response.content.decode("gbk", errors="ignore")
            match = re.search(r"上市日期：</td>\s*<td[^>]*>.{0,200}?(\d{4}-\d{2}-\d{2})", html, re.S)
            if match:
                list_date = match.group(1)
        except Exception:  # noqa: BLE001
            pass

    if not list_date:
        raise RuntimeError("未能查询到该股的上市日期，暂无八字可算")

    if not name:
        try:
            quotes = await market.fetch_quotes([raw])
            name = (quotes.get("items") or [{}])[0].get("name") or symbol
        except Exception:  # noqa: BLE001
            name = symbol

    return {"name": name, "exchange": suffix, "listDate": list_date}


# ---------------------------------------------------------------- 天文计算


def _to_jd(moment: datetime) -> float:
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    return (moment - epoch).total_seconds() / 86400 + 2440587.5


def _from_jd(jd: float) -> datetime:
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    return epoch + timedelta(days=jd - 2440587.5)


def _sun_longitude(jd: float) -> float:
    """太阳视黄经（度），Meeus 低精度公式，误差约 0.01°。"""
    t = (jd - 2451545.0) / 36525
    l0 = 280.46646 + 36000.76983 * t + 0.0003032 * t * t
    m = math.radians(357.52911 + 35999.05029 * t - 0.0001537 * t * t)
    c = (
        (1.914602 - 0.004817 * t - 0.000014 * t * t) * math.sin(m)
        + (0.019993 - 0.000101 * t) * math.sin(2 * m)
        + 0.000289 * math.sin(3 * m)
    )
    omega = math.radians(125.04 - 1934.136 * t)
    return (l0 + c - 0.00569 - 0.00478 * math.sin(omega)) % 360


def _jie_beijing(year: int, index: int) -> datetime:
    """某年第 index 个“节”的北京时间（index 0=小寒 … 11=大雪）。"""
    target = JIE_LONGITUDES[index]
    jd = _to_jd(datetime(year, index + 1, 6, tzinfo=timezone.utc))
    for _ in range(8):
        diff = ((target - _sun_longitude(jd) + 180) % 360) - 180
        jd += diff * 365.2422 / 360
    return _from_jd(jd).astimezone(BEIJING_TZ).replace(tzinfo=None)


def _equation_of_time(day_of_year: int) -> float:
    """均时差（分钟），近似公式。"""
    b = 2 * math.pi * (day_of_year - 81) / 364  # 弧度
    return 9.87 * math.sin(2 * b) - 7.53 * math.cos(b) - 1.5 * math.sin(b)


# ---------------------------------------------------------------- 八字


def _bazi(local_dt: datetime) -> dict[str, Any]:
    """由北京时间（真太阳时）推算四柱。"""
    boundaries: list[tuple[datetime, int]] = []
    for year in (local_dt.year - 1, local_dt.year):
        for index in range(12):
            boundaries.append((_jie_beijing(year, index), index))
    boundaries.sort()

    past = [item for item in boundaries if item[0] <= local_dt]
    if not past:
        raise RuntimeError("节气推算失败")
    jie_index = past[-1][1]
    month_order = (jie_index + 11) % 12  # 0 = 寅月

    lichun = next(
        moment
        for moment, index in boundaries
        if index == 1 and moment.year == local_dt.year
    )
    bazi_year = local_dt.year if local_dt >= lichun else local_dt.year - 1

    year_gan_index = (bazi_year - 4) % 10
    year_zhi_index = (bazi_year - 4) % 12
    month_gan_index = (year_gan_index * 2 + 2 + month_order) % 10
    month_zhi_index = (2 + month_order) % 12

    jdn = int(_to_jd(datetime(local_dt.year, local_dt.month, local_dt.day, tzinfo=timezone.utc)) + 0.5)
    day_index = (jdn + 49) % 60
    day_gan_index = day_index % 10
    day_zhi_index = day_index % 12

    hour_float = local_dt.hour + local_dt.minute / 60
    hour_zhi_index = int(((hour_float + 1) % 24) // 2)
    hour_gan_index = (day_gan_index * 2 + hour_zhi_index) % 10

    def pillar(gan_index: int, zhi_index: int) -> dict[str, str]:
        return {
            "gan": GAN[gan_index],
            "zhi": ZHI[zhi_index],
            "text": GAN[gan_index] + ZHI[zhi_index],
        }

    return {
        "year": pillar(year_gan_index, year_zhi_index),
        "month": pillar(month_gan_index, month_zhi_index),
        "day": pillar(day_gan_index, day_zhi_index),
        "hour": pillar(hour_gan_index, hour_zhi_index),
        "jie": JIE_NAMES[jie_index],
        "baziYear": bazi_year,
    }


def _analyze(bazi: dict[str, Any]) -> dict[str, Any]:
    """由四柱推五行分布、日主强弱与喜用，再生成趣味解读。"""
    chars = [
        bazi["year"]["gan"], bazi["year"]["zhi"],
        bazi["month"]["gan"], bazi["month"]["zhi"],
        bazi["day"]["gan"], bazi["day"]["zhi"],
        bazi["hour"]["gan"], bazi["hour"]["zhi"],
    ]
    elements = Counter(
        WUXING_GAN.get(ch) if ch in WUXING_GAN else WUXING_ZHI.get(ch) for ch in chars
    )
    for key in ("木", "火", "土", "金", "水"):
        elements.setdefault(key, 0)

    day_gan = bazi["day"]["gan"]
    day_element = WUXING_GAN[day_gan]
    support = elements[day_element] + elements[SHENG_ME[day_element]]
    if support >= 5:
        strength = "偏强"
        useful = [KE_ME[day_element], KE_BY_ME[day_element], SHENG_BY_ME[day_element]]
        avoid = [SHENG_ME[day_element], day_element]
    elif support >= 3:
        strength = "中和"
        useful = [SHENG_ME[day_element], day_element]
        avoid = [KE_ME[day_element]]
    else:
        strength = "偏弱"
        useful = [SHENG_ME[day_element], day_element]
        avoid = [KE_ME[day_element], KE_BY_ME[day_element]]

    missing = [key for key in ("木", "火", "土", "金", "水") if elements[key] == 0]
    style, style_desc = ELEMENT_STOCK_STYLE[day_element]

    month_zhi = bazi["month"]["zhi"]
    season = ELEMENT_SEASON[WUXING_ZHI[month_zhi]]

    liunian_year = datetime.now(BEIJING_TZ).year
    liunian_index = (liunian_year - 4) % 60
    liunian = GAN[liunian_index % 10] + ZHI[liunian_index % 12]
    liunian_element = WUXING_GAN[GAN[liunian_index % 10]]
    if liunian_element == day_element:
        liunian_comment = "流年与本命同气，属于“本命年”式行情：波动放大、情绪极端，追高最容易被反噬"
    elif liunian_element in useful:
        liunian_comment = "流年五行落在喜用一侧，走势相对顺遂，回撤后修复速度通常较快"
    elif liunian_element in avoid:
        liunian_comment = "流年五行落在忌神一侧，容易出现“业绩没问题但股价不涨”的磨人阶段"
    else:
        liunian_comment = "流年五行中性，整体随大盘潮汐起落，缺少独立行情"

    return {
        "elements": {key: elements[key] for key in ("木", "火", "土", "金", "水")},
        "dayMaster": {"gan": day_gan, "element": day_element, "strength": strength},
        "useful": useful,
        "avoid": avoid,
        "missing": missing,
        "style": style,
        "styleDesc": style_desc,
        "season": season,
        "liunian": {"year": liunian_year, "ganzhi": liunian, "comment": liunian_comment},
    }


def _personality(bazi: dict[str, Any], analysis: dict[str, Any]) -> list[str]:
    day = analysis["dayMaster"]
    lines = [
        f"日主{day['gan']}{day['element']}，生于{analysis['season']}；按“{analysis['style']}”的性格看：{analysis['styleDesc']}。",
        f"命局{day['strength']}："
        + (
            "同类与生扶力量集中，属于“行情来了自己就能走”的强势股，但过热时要防回撤。"
            if day["strength"] == "偏强"
            else "自身力量不算强，需要外部资金与政策催化才能走出主升，属于要“抱对板块”的股票。"
            if day["strength"] == "偏弱"
            else "五行相对均衡，走势不急不躁，更像靠业绩台阶上行的中盘股。"
        ),
        f"喜用五行：{'、'.join(analysis['useful'])}；忌：{'、'.join(analysis['avoid'])}。"
        + (f"命局缺{'、'.join(analysis['missing'])}，对应到盘面就是某一环节容易出缺口。" if analysis["missing"] else "五行俱全，属性比较“完整”，题材切换时不容易被单点击穿。"),
    ]
    return lines


def _trend_lines(bazi: dict[str, Any], analysis: dict[str, Any]) -> list[str]:
    year_pillar = bazi["year"]["text"]
    month_pillar = bazi["month"]["text"]
    hour_pillar = bazi["hour"]["text"]
    day = analysis["dayMaster"]
    element = day["element"]

    base = {
        "木": "本命带木主扩张：行情向上时会连续走出新高，回调往往又快又浅，属于“给了台阶就往上爬”的类型。",
        "火": "本命带火主情绪：上涨靠题材与情绪点燃，涨势急促；一旦情绪退潮，跌起来同样干脆。",
        "土": "本命带土主守成：趋势偏慢、区间宽厚，典型特征是大盘跌它扛得住，大盘涨它跟得慢。",
        "金": "本命带金主收敛：走势规则感强，常在固定价位反复拉锯，突破后走台阶、不轻易连板。",
        "水": "本命带水主流动：涨跌高度依赖成交量与资金潮汐，放量则活、缩量则沉。",
    }[element]

    if day["strength"] == "偏强":
        rhythm = "强弱节奏上属于“自驱型”：缩量回踩反而是机会，放量滞涨才需要警惕。"
    elif day["strength"] == "偏弱":
        rhythm = "强弱节奏上属于“跟随型”：大盘与板块走强时容易被带动，独立行情需外部催化，切忌在缩量时重仓。"
    else:
        rhythm = "强弱节奏上属于“均衡型”：大幅偏离均线后容易回归，适合做区间与网格。"

    lines = [
        f"{base}",
        f"年柱{year_pillar}为根基、月柱{month_pillar}主中长期环境、时柱{hour_pillar}主短期节奏：{rhythm}",
        f"{analysis['liunian']['year']} 年流年{analysis['liunian']['ganzhi']}（{analysis['liunian']['comment']}）。",
        "娱乐性总结：命局只是性格类比，真正的涨跌取决于业绩、行业与资金；把它当谈资，别当信号。",
    ]
    return lines


# ---------------------------------------------------------------- 黄历神煞

JIAN_CHU = ["建", "除", "满", "平", "定", "执", "破", "危", "成", "收", "开", "闭"]
HUANG_DAO_START = {
    "寅": "子", "申": "子", "卯": "寅", "酉": "寅", "辰": "辰", "戌": "辰",
    "巳": "午", "亥": "午", "午": "申", "子": "申", "未": "戌", "丑": "戌",
}
ZHI_SHEN = ["青龙", "明堂", "天刑", "朱雀", "金匮", "天德", "白虎", "玉堂", "天牢", "玄武", "司命", "勾陈"]
ZHI_SHEN_LUCKY = {"青龙", "明堂", "金匮", "天德", "玉堂", "司命"}
YUE_DE = {
    "寅": "丙", "午": "丙", "戌": "丙", "申": "壬", "子": "壬", "辰": "壬",
    "亥": "甲", "卯": "甲", "未": "甲", "巳": "庚", "酉": "庚", "丑": "庚",
}
TIAN_DE = {
    "寅": "丁", "卯": "申", "辰": "壬", "巳": "辛", "午": "亥", "未": "甲",
    "申": "癸", "酉": "寅", "戌": "丙", "亥": "乙", "子": "巳", "丑": "庚",
}
SHI_E_DA_BAI = {"甲辰", "乙巳", "丙申", "丁亥", "戊戌", "己丑", "庚辰", "辛巳", "壬申", "癸亥"}
SI_FEI = {
    "春": {"庚申", "辛酉"},
    "夏": {"壬子", "癸亥"},
    "秋": {"甲寅", "乙卯"},
    "冬": {"丙午", "丁巳"},
}
TIAN_SHE = {"春": "戊寅", "夏": "甲午", "秋": "戊申", "冬": "甲子"}
SHA_DIRECTION = {
    "申": "南", "子": "南", "辰": "南",
    "亥": "西", "卯": "西", "未": "西",
    "寅": "北", "午": "北", "戌": "北",
    "巳": "东", "酉": "东", "丑": "东",
}
JIAN_CHU_YI = {
    "建": "宜出行、求财；忌动土、开仓",
    "除": "宜除旧布新、扫舍；忌远行",
    "满": "宜祭祀、结亲；忌上任、动土",
    "平": "宜修饰、平治道涂；忌开渠",
    "定": "宜订盟、纳财；忌诉讼",
    "执": "宜捕捉、修造；忌开市",
    "破": "宜破屋坏垣；忌开市、签约（传统最忌开张）",
    "危": "宜安床、祭祀；忌登高、行船",
    "成": "宜开市、交易、入学（传统吉日）",
    "收": "宜纳财、收账；忌开仓",
    "开": "宜开市、交易、动土（传统吉日）",
    "闭": "宜筑堤、埋穴；忌开市、出行",
}


def _season_of(month_zhi: str) -> str:
    if month_zhi in "寅卯辰":
        return "春"
    if month_zhi in "巳午未":
        return "夏"
    if month_zhi in "申酉戌":
        return "秋"
    return "冬"


def _almanac(day_gan: str, day_zhi: str, month_zhi: str) -> dict[str, Any]:
    """按上市当日干支与月令，给出建除值日、黄黑道与常见神煞。"""
    day_gz = day_gan + day_zhi
    jianchu_index = (ZHI.index(day_zhi) - ZHI.index(month_zhi)) % 12
    jianchu = JIAN_CHU[jianchu_index]

    start_index = ZHI.index(HUANG_DAO_START[month_zhi])
    zhi_shen = ZHI_SHEN[(ZHI.index(day_zhi) - start_index) % 12]
    lucky = zhi_shen in ZHI_SHEN_LUCKY

    season = _season_of(month_zhi)
    shensha: list[dict[str, str]] = []

    if YUE_DE[month_zhi] == day_gan:
        shensha.append({"name": "月德贵人日", "type": "吉", "desc": "月德照临，逢凶化吉，传统择日中宜开市、宜签约"})
    if TIAN_DE[month_zhi] in (day_gan, day_zhi):
        shensha.append({"name": "天德贵人日", "type": "吉", "desc": "天德护佑，主贵人与助力，属上吉神煞"})
    if TIAN_SHE[season] == day_gz:
        shensha.append({"name": "天赦日", "type": "吉", "desc": "四季天赦，古人视为百无禁忌的宽赦之日"})

    if day_gz in SHI_E_DA_BAI:
        shensha.append({"name": "十恶大败日", "type": "凶", "desc": "六十甲子中的十恶大败，古人忌开市、忌签约，视为“破财”之日"})
    if day_gz in SI_FEI[season]:
        shensha.append({"name": "四废日", "type": "凶", "desc": f"{season}季四废，主诸事难成，传统上不宜开张立市"})
    if jianchu == "破":
        shensha.append({"name": "月破日", "type": "凶", "desc": "建除十二值中的破日，主冲破变动，古人忌开市签约"})
    if jianchu == "闭":
        shensha.append({"name": "闭日", "type": "凶", "desc": "十二值日之闭日，主闭塞不通，宜守不宜开"})

    shensha.append(
        {
            "name": f"{zhi_shen}（{'黄道' if lucky else '黑道'}日）",
            "type": "吉" if lucky else "凶",
            "desc": "十二值神中的黄道吉日，主顺遂" if lucky else "十二值神中的黑道日，主阻滞与反复",
        }
    )

    return {
        "jianchu": jianchu,
        "jianchuYi": JIAN_CHU_YI[jianchu],
        "zhishen": zhi_shen,
        "huangdao": lucky,
        "season": season,
        "sha": {
            "direction": SHA_DIRECTION[month_zhi],
            "desc": f"月煞在{SHA_DIRECTION[month_zhi]}方，传统择日忌向该方位动土、开市",
        },
        "shensha": shensha,
    }


# ---------------------------------------------------------------- 对外入口


async def fetch_fortune(code: str) -> dict[str, Any]:
    info = await _fetch_ipo_info(code)
    exchange = EXCHANGES[info["exchange"]]

    list_day = datetime.strptime(info["listDate"], "%Y-%m-%d")
    open_time = list_day.replace(hour=9, minute=30)
    longitude_offset = (exchange["longitude"] - 120) * 4  # 经度差（分钟）
    eot = _equation_of_time(open_time.timetuple().tm_yday)
    offset_minutes = longitude_offset + eot
    true_solar = open_time + timedelta(minutes=offset_minutes)

    bazi = _bazi(true_solar)
    analysis = _analyze(bazi)
    almanac = _almanac(bazi["day"]["gan"], bazi["day"]["zhi"], bazi["month"]["zhi"])

    return {
        "code": code.upper(),
        "name": info["name"],
        "exchange": info["exchange"],
        "exchangeName": exchange["name"],
        "city": exchange["city"],
        "longitude": exchange["longitude"],
        "listDate": info["listDate"],
        "openTime": open_time.strftime("%H:%M"),
        "trueSolarTime": true_solar.strftime("%H:%M"),
        "solarOffsetMinutes": round(offset_minutes, 1),
        "equationOfTime": round(eot, 1),
        "jie": bazi["jie"],
        "pillars": {
            "year": bazi["year"],
            "month": bazi["month"],
            "day": bazi["day"],
            "hour": bazi["hour"],
        },
        "baziText": " ".join(
            bazi[key]["text"] for key in ("year", "month", "day", "hour")
        ),
        "elements": analysis["elements"],
        "dayMaster": analysis["dayMaster"],
        "useful": analysis["useful"],
        "avoid": analysis["avoid"],
        "missing": analysis["missing"],
        "style": analysis["style"],
        "styleDesc": analysis["styleDesc"],
        "season": analysis["season"],
        "liunian": analysis["liunian"],
        "personality": _personality(bazi, analysis),
        "trend": _trend_lines(bazi, analysis),
        "almanac": almanac,
        "disclaimer": DISCLAIMER,
    }
