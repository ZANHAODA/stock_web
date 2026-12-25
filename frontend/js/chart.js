/**
 * K 线渲染层：只负责把后端返回的行情数据画成蜡烛图 + 成交量 + 均线。
 */

let chartInstance = null;

const UP_COLOR = '#f43f5e';
const DOWN_COLOR = '#10b981';

function ensureChart() {
  if (chartInstance) return chartInstance;

  const container = document.getElementById('kline-chart');
  if (typeof echarts === 'undefined') {
    container.innerHTML =
      '<div class="h-full flex items-center justify-center text-xs text-slate-400">ECharts 加载失败，请检查网络后刷新</div>';
    return null;
  }

  chartInstance = echarts.init(container);
  window.addEventListener('resize', () => chartInstance?.resize());
  return chartInstance;
}

/** 计算 N 日均线（收盘价在 OHLC 数组的第 2 位） */
function calculateMA(dayCount, ohlc) {
  return ohlc.map((_, index) => {
    if (index < dayCount - 1) return '-';
    let sum = 0;
    for (let offset = 0; offset < dayCount; offset += 1) {
      sum += ohlc[index - offset][1];
    }
    return (sum / dayCount).toFixed(2);
  });
}

const average = (list) => (list.length ? list.reduce((a, b) => a + b, 0) / list.length : 0);

/** 可选均线周期与配色：周期由前端按钮控制，颜色固定便于对比 */
export const MA_OPTIONS = [
  { period: 5, color: '#facc15' },
  { period: 10, color: '#38bdf8' },
  { period: 20, color: '#c084fc' },
  { period: 30, color: '#fb923c' },
  { period: 60, color: '#34d399' },
  { period: 120, color: '#f472b6' },
];
const MA_COLOR = new Map(MA_OPTIONS.map((item) => [item.period, item.color]));

export function renderKline(payload, redIsUp = true, maList = [5, 10, 20, 60]) {
  const chart = ensureChart();
  if (!chart) return;

  const items = payload.items || [];
  if (!items.length) {
    chart.clear();
    return;
  }

  const upColor = redIsUp ? UP_COLOR : DOWN_COLOR;
  const downColor = redIsUp ? DOWN_COLOR : UP_COLOR;

  const dates = items.map((item) => item.date); // 完整日期，悬停提示带年份
  // ECharts candlestick 数据格式：[open, close, low, high]
  const ohlc = items.map((item) => [item.open, item.close, item.low, item.high]);
  const volumes = items.map((item) => ({
    value: item.volume,
    itemStyle: { color: item.close >= item.open ? upColor : downColor, opacity: 0.7 },
  }));

  const maData = new Map(maList.map((period) => [period, calculateMA(period, ohlc)]));
  const maSeries = maList.map((period) => ({
    name: `MA${period}`,
    type: 'line',
    data: maData.get(period),
    smooth: true,
    showSymbol: false,
    lineStyle: { width: 1.5, color: MA_COLOR.get(period) || '#94a3b8' },
  }));

  // 默认只展示最近约 60 根，避免周线 / 月线被压缩得看不清
  const visibleBars = 60;
  const zoomStart =
    items.length > visibleBars ? Math.max(0, 100 - (visibleBars / items.length) * 100) : 0;

  chart.setOption(
    {
      backgroundColor: 'transparent',
      animationDuration: 300,
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'cross' },
        backgroundColor: 'rgba(15, 23, 42, 0.95)',
        borderColor: '#334155',
        textStyle: { color: '#f1f5f9', fontSize: 12 },
        formatter: (params) => {
          const index = params?.[0]?.dataIndex ?? 0;
          const item = items[index];
          if (!item) return '';
          const prevClose = index > 0 ? items[index - 1].close : item.open;
          const pct = prevClose ? ((item.close - prevClose) / prevClose) * 100 : 0;
          const sign = pct >= 0 ? '+' : '';
          const maText = maList
            .map((period) => {
              const value = maData.get(period)?.[index];
              return value == null ? null : `MA${period} ${Number(value).toFixed(2)}`;
            })
            .filter(Boolean)
            .join(' · ');
          return `<div style="line-height:1.65">
            <div style="font-weight:600;margin-bottom:2px">${item.date}（${payload.periodLabel || '日线'}）</div>
            <div>开 ${item.open} · 高 ${item.high} · 低 ${item.low} · 收 ${item.close}</div>
            <div>涨跌幅 ${sign}${pct.toFixed(2)}% · 成交量 ${(item.volume / 10000).toFixed(1)} 万</div>
            ${maText ? `<div style="color:#94a3b8">${maText}</div>` : ''}
          </div>`;
        },
      },
      legend: {
        data: [payload.name, ...maList.map((period) => `MA${period}`)],
        top: 4,
        textStyle: { color: '#94a3b8', fontSize: 12 },
      },
      grid: [
        { left: '7%', right: '3%', top: '14%', height: '56%' },
        { left: '7%', right: '3%', top: '76%', height: '16%' },
      ],
      xAxis: [
        {
          type: 'category',
          data: dates,
          boundaryGap: true,
          axisLine: { lineStyle: { color: '#334155' } },
          axisLabel: { color: '#94a3b8', fontSize: 11, formatter: (value) => String(value).slice(5) },
        },
        {
          type: 'category',
          gridIndex: 1,
          data: dates,
          boundaryGap: true,
          axisLine: { lineStyle: { color: '#334155' } },
          axisLabel: { show: false },
        },
      ],
      yAxis: [
        {
          scale: true,
          splitLine: { lineStyle: { color: '#1e293b' } },
          axisLabel: { color: '#94a3b8', fontSize: 11 },
        },
        {
          scale: true,
          gridIndex: 1,
          splitNumber: 2,
          axisLabel: { show: false },
          axisLine: { show: false },
          splitLine: { show: false },
        },
      ],
      dataZoom: [{ type: 'inside', xAxisIndex: [0, 1], start: zoomStart, end: 100 }],
      series: [
        {
          name: payload.name,
          type: 'candlestick',
          data: ohlc,
          itemStyle: {
            color: upColor,
            color0: downColor,
            borderColor: upColor,
            borderColor0: downColor,
          },
        },
        ...maSeries,
        {
          name: '成交量',
          type: 'bar',
          xAxisIndex: 1,
          yAxisIndex: 1,
          data: volumes,
        },
      ],
    },
    true,
  );
}

/** 迷你 K 线（主要标的矩阵用）：无坐标轴，只保留蜡烛与收盘趋势 */
/** 回测资金曲线：策略净值 vs 买入持有基准（独立实例，不影响 K 线图） */
export function renderEquity(el, points, benchmark = [], capital = 100000) {
  if (!el || !window.echarts || !points.length) return;
  const chart = window.echarts.getInstanceByDom(el) || window.echarts.init(el);
  const dates = points.map((item) => item.date.slice(2));

  chart.setOption(
    {
      backgroundColor: 'transparent',
      animationDuration: 260,
      tooltip: {
        trigger: 'axis',
        backgroundColor: 'rgba(15, 23, 42, 0.95)',
        borderColor: '#334155',
        textStyle: { color: '#f1f5f9', fontSize: 12 },
      },
      legend: { top: 0, textStyle: { color: '#94a3b8', fontSize: 11 } },
      grid: { left: 58, right: 16, top: 32, bottom: 28 },
      xAxis: {
        type: 'category',
        data: dates,
        boundaryGap: false,
        axisLabel: { color: '#64748b', fontSize: 10 },
        axisLine: { lineStyle: { color: '#334155' } },
      },
      yAxis: {
        type: 'value',
        scale: true,
        axisLabel: { color: '#64748b', fontSize: 10 },
        splitLine: { lineStyle: { color: 'rgba(51, 65, 85, 0.5)' } },
      },
      series: [
        {
          name: '策略净值',
          type: 'line',
          data: points.map((item) => item.value),
          smooth: true,
          showSymbol: false,
          lineStyle: { width: 2, color: '#818cf8' },
          itemStyle: { color: '#818cf8' },
          areaStyle: { color: 'rgba(129, 140, 248, 0.12)' },
        },
        ...(benchmark.length
          ? [
              {
                name: '买入持有',
                type: 'line',
                data: benchmark.map((item) => item.value),
                smooth: true,
                showSymbol: false,
                lineStyle: { width: 1.5, color: '#64748b', type: 'dashed' },
                itemStyle: { color: '#64748b' },
              },
            ]
          : []),
      ],
    },
    true,
  );

  chart.resize();
}

export function disposeChart(el) {
  if (!el || !window.echarts) return;
  const chart = window.echarts.getInstanceByDom(el);
  if (chart) chart.dispose();
}

export function renderSparkline(container, payload, redIsUp = true) {
  if (!container || typeof echarts === 'undefined') return null;

  const items = payload.items || [];
  const chart = echarts.getInstanceByDom(container) || echarts.init(container);
  if (!items.length) {
    chart.clear();
    return chart;
  }

  const upColor = redIsUp ? UP_COLOR : DOWN_COLOR;
  const downColor = redIsUp ? DOWN_COLOR : UP_COLOR;
  const ohlc = items.map((item) => [item.open, item.close, item.low, item.high]);

  chart.setOption(
    {
      animation: false,
      grid: { left: 1, right: 1, top: 6, bottom: 2 },
      xAxis: {
        type: 'category',
        data: items.map((item) => item.date),
        show: false,
        boundaryGap: true,
      },
      yAxis: { type: 'value', scale: true, show: false },
      tooltip: { show: false },
      series: [
        {
          type: 'candlestick',
          data: ohlc,
          barWidth: '60%',
          itemStyle: {
            color: upColor,
            color0: downColor,
            borderColor: upColor,
            borderColor0: downColor,
          },
        },
      ],
    },
    true,
  );
  return chart;
}

/** 基于真实 K 线数据生成看盘要点（周线 / 月线按对应周期计算），替代原先写死的示例文案 */
export function buildTip(payload) {
  const items = payload.items || [];
  if (items.length < 20) {
    return '💡 <b>看盘要点：</b> 当前 K 线样本不足 20 根，暂无足够数据计算 MA20 均线。';
  }

  const periodLabel = payload.periodLabel || '日线';
  const closes = items.map((item) => item.close);
  const latest = items[items.length - 1];
  const previous = items[items.length - 2];
  const ma5 = average(closes.slice(-5));
  const ma20 = average(closes.slice(-20));
  const dayPct = previous ? ((latest.close - previous.close) / previous.close) * 100 : 0;
  const volumeRatio = average(items.slice(-5).map((item) => item.volume)) / average(items.slice(-20).map((item) => item.volume));

  const trend = ma5 >= ma20
    ? `MA5（${ma5.toFixed(2)}）位于 MA20（${ma20.toFixed(2)}）上方，短中期均线呈多头排列`
    : `MA5（${ma5.toFixed(2)}）仍位于 MA20（${ma20.toFixed(2)}）下方，均线压制尚未金叉`;

  const volume =
    volumeRatio >= 1.2
      ? `近 5 根均量为 20 根均量的 ${volumeRatio.toFixed(2)} 倍，量能明显放大`
      : volumeRatio <= 0.8
        ? `近 5 根均量仅为 20 根均量的 ${volumeRatio.toFixed(2)} 倍，缩量特征明显`
        : `近 5 根均量为 20 根均量的 ${volumeRatio.toFixed(2)} 倍，量能基本平稳`;

  const sign = dayPct >= 0 ? '+' : '';
  return `💡 <b>看盘要点（${periodLabel} · 实时数据推算）：</b> ${trend}；最新一根 ${latest.date} 收盘 ${latest.close.toFixed(2)}（${sign}${dayPct.toFixed(2)}%），${volume}。`;
}
