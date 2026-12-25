/**
 * 应用层：状态管理 + 视图渲染 + 交互事件。
 * 行情与股票池全部来自后端接口（后端再对接同花顺/腾讯/新浪并落库），
 * 研报与收藏同样走后端数据库（MySQL 或本地 SQLite）。
 */

import { api } from './api.js?v=20261225-api4';
import { renderKline, renderSparkline, buildTip, MA_OPTIONS, renderEquity } from './chart.js?v=20261225-api4';

const QUOTE_REFRESH_MS = 10000; // 报价轮询间隔（指数 / 个股快照）
const KLINE_REFRESH_MS = 60000; // K 线刷新间隔
const SECTOR_REFRESH_MS = 10000; // 板块热点刷新间隔
const STOCK_REFRESH_MS = 10000; // 全市场股票列表刷新间隔
const SEARCH_DEBOUNCE_MS = 300;
const GRID_KLINE_LIMIT = 60; // 迷你图取样根数
const STOCK_PAGE_SIZE = 20; // 全市场股票每页条数
const INDEX_GROUP = '大盘指数';

/** K 线周期切换项 */
const PERIODS = [
  { key: 'day', label: '日K' },
  { key: 'week', label: '周K' },
  { key: 'month', label: '月K' },
];

/** 板块热点：两组榜单（行业 / 概念） */
const SECTOR_BLOCKS = [
  { kind: 'industry', icon: '📦', title: '行业板块 TOP 10' },
  { kind: 'concept', icon: '💡', title: '概念板块 TOP 10' },
];

const GLOSSARY = [
  {
    key: 'MACD',
    title: 'MACD (指数平滑异同移动平均线)',
    desc: '<b>实战口诀：</b>零轴上方金叉（DIF上穿DEA）为强势做多信号；股价创新高但MACD红柱高度未创新高，称为<b>“顶背离”</b>，是经典的阶段见顶减仓信号。',
  },
  {
    key: 'RSI',
    title: 'RSI (相对强弱指标)',
    desc: '<b>实战口诀：</b>取值 0~100。通常 <b>RSI > 80</b> 进入超买区（警惕回调），<b>RSI < 20</b> 进入超卖区（关注反弹）。单边大牛股中RSI常在高位钝化，需结合均线判断。',
  },
  {
    key: '换手率',
    title: '换手率 (Turnover Rate)',
    desc: '<b>A股看盘核心：</b>日换手 < 2% 说明交投清淡；3%~7% 属于温和活跃；题材热门股换手 15%~25% 属于充分换手；若高位换手超 35% 且收大阴线，警惕主力出货。',
  },
  {
    key: 'PE/ROE',
    title: 'ROE (净资产收益率) 与估值配合',
    desc: '<b>巴菲特最看重的指标：</b>长期 <b>ROE 稳定在 15% 以上</b>的公司通常是拥有强大护城河的现金奶牛。长期持有股票的年化回报率，理论上趋近于企业的长期 ROE。',
  },
  {
    key: 'Call/Put',
    title: '美股期权 Call(看涨) 与 Put(看跌)',
    desc: '<b>美股进阶工具：</b>财报季前观察期权隐含波动率（IV）与 Put/Call Ratio。当看跌期权比例极端飙升时，反而可能成为市场情绪恐慌见底的反向指标。',
  },
];

/** 炒股知识体系：与后端 CATEGORY_LABELS 中的知识类分类一一对应 */
const KB_TOPICS = [
  { key: 'knowledge', label: '入门必修', icon: '🌱', desc: '投资流派、交易成本、新手误区与复利' },
  { key: 'ta', label: '技术分析', icon: '📉', desc: 'K线形态、均线趋势、支撑阻力与缺口' },
  { key: 'indicator', label: '指标战法', icon: '📐', desc: 'MACD / KDJ / RSI / BOLL 实战用法' },
  { key: 'volume', label: '量价与筹码', icon: '🔊', desc: '量价八法、换手率、筹码峰与资金' },
  { key: 'fundamental', label: '基本面估值', icon: '📊', desc: 'PE/PB/PEG、ROE、财报三表与 DCF' },
  { key: 'strategy', label: '策略与风控', icon: '🛡️', desc: '仓位管理、止损止盈、盈亏比与心理' },
  { key: 'rules', label: '市场规则', icon: '📜', desc: 'A股/美股机制、ETF、两融与期权' },
];
const KB_CATS = KB_TOPICS.map((topic) => topic.key);
const isKnowledgeView = () => state.category === 'kb' || KB_CATS.includes(state.category);

const state = {
  category: 'all',
  keyword: '',
  stock: '600519.SH',
  period: 'day', // K 线周期：day / week / month
  maList: [5, 10, 20, 60], // 当前展示的均线周期
  redIsUp: true,
  groups: [],
  stocks: [], // 非指数标的（选择器使用）
  indices: [],
  indexQuotes: [], // 主要指数实时报价（后端 /indices 返回）
  indexGridData: new Map(),
  gridData: new Map(),
  sectors: {},
  sectorBusy: false,
  stockPage: 1,
  stockKeyword: '',
  stockRows: [],
  stockTotal: null,
  stockBusy: false,
  stockTimer: null,
  sectorDetailBusy: false,
  fortuneBusy: false,
  fortuneTimer: null,
  quantBusy: false,
  quantStock: '600519.SH',
  quantTimer: null,
  quantTemplates: [],
  usOverview: [],
  usActiveSector: '',
  usBusy: false,
  klineTimer: null,
  articles: [],
  categoryCounts: {},
  kline: null,
  searchTimer: null,
  marketBusy: false,
  gridBusy: false,
  gridLoaded: false,
};

const $ = (id) => document.getElementById(id);

/* ------------------------------ 通用格式化 ------------------------------ */

const escapeHtml = (text) =>
  String(text ?? '').replace(/[&<>"']/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));

const fmtPrice = (value) =>
  value == null
    ? '--'
    : Number(value).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });

const fmtPct = (value) =>
  value == null ? '--' : `${value >= 0 ? '+' : ''}${Number(value).toFixed(2)}%`;

/** 涨跌方向对应的色块样式（跟随红涨绿跌 / 绿涨红跌切换） */
function badgeClass(changePct) {
  const positive = (changePct ?? 0) >= 0;
  const useRed = state.redIsUp ? positive : !positive;
  return useRed
    ? 'text-rose-400 bg-rose-950/50 border-rose-900/50'
    : 'text-emerald-400 bg-emerald-950/50 border-emerald-900/50';
}

function trendTextClass(changePct) {
  const positive = (changePct ?? 0) >= 0;
  const useRed = state.redIsUp ? positive : !positive;
  return useRed ? 'text-rose-400' : 'text-emerald-400';
}

function showToast(message, type = 'info') {
  const toast = $('toast');
  toast.innerText = message;
  toast.className = `fixed bottom-5 left-1/2 -translate-x-1/2 z-[60] px-4 py-2 rounded-lg text-xs shadow-xl border ${
    type === 'error'
      ? 'bg-rose-950 text-rose-200 border-rose-800'
      : 'bg-slate-800 text-slate-100 border-slate-600'
  }`;
  clearTimeout(showToast.timer);
  showToast.timer = setTimeout(() => toast.classList.add('hidden'), 2600);
}

/* ------------------------------ 状态提示 ------------------------------ */

function setStatus(ok, updatedAt) {
  const dot = $('status-dot');
  const text = $('status-text');
  const alertBar = $('backend-alert');

  if (ok) {
    dot.className = 'w-1.5 h-1.5 rounded-full bg-emerald-400 dot-live';
    text.innerText = updatedAt ? `实时 · ${updatedAt.slice(11)}` : '已连接';
    alertBar.classList.add('hidden');
  } else {
    dot.className = 'w-1.5 h-1.5 rounded-full bg-rose-500';
    text.innerText = '后端未连接';
    alertBar.classList.remove('hidden');
  }
}

/* ------------------------------ 视图过滤 ------------------------------ */

const isUSCode = (code) => /^[A-Z.]+$/.test(String(code || ''));

/** 按当前分类过滤个股：A股分析只看 A 股，美股分析只看美股 */
function visibleStocks() {
  if (state.category === 'usstock') return state.stocks.filter((item) => isUSCode(item.code));
  if (state.category === 'ashare') return state.stocks.filter((item) => !isUSCode(item.code));
  return state.stocks;
}

/** 按当前分类过滤指数：A股分析只看 A 股指数，美股分析只看美股指数 */
function visibleIndices() {
  if (state.category === 'usstock') return state.indexQuotes.filter((item) => isUSCode(item.code));
  if (state.category === 'ashare') return state.indexQuotes.filter((item) => !isUSCode(item.code));
  return state.indexQuotes;
}

/* ------------------------------ 指数条 ------------------------------ */

/* ------------------------------ 标的切换器 ------------------------------ */

function renderStockSelector() {
  const container = $('stock-selector');
  const stocks = visibleStocks();
  const signature = stocks.map((stock) => stock.code).join(',');
  if (!signature) return;

  if (container.dataset.signature !== signature) {
    container.dataset.signature = signature;
    container.innerHTML = stocks
      .map(
        (stock) => `
        <button data-code="${stock.code}" class="stock-btn text-[11px] px-2.5 py-1.5 rounded-lg text-left transition ${
          stock.code === state.stock
            ? 'bg-indigo-600 text-white font-medium'
            : 'bg-slate-800 text-slate-300 hover:bg-slate-700'
        }">
          <span class="block">${escapeHtml(stock.name)}</span>
          <span class="stock-quote block text-[10px] font-normal mt-0.5 tabular">--</span>
        </button>`,
      )
      .join('');
  }
  updateSelectorQuotes();
}

function updateSelectorQuotes() {
  document.querySelectorAll('.stock-btn').forEach((btn) => {
    const quote = state.stocks.find((stock) => stock.code === btn.dataset.code);
    const quoteEl = btn.querySelector('.stock-quote');
    if (!quote || !quoteEl) return;
    const arrow = (quote.changePct ?? 0) >= 0 ? '▲' : '▼';
    quoteEl.className = `stock-quote block text-[10px] font-normal mt-0.5 tabular ${trendTextClass(quote.changePct)}`;
    quoteEl.innerText = `${arrow} ${fmtPrice(quote.price)} ${fmtPct(quote.changePct)}`;
  });
}

function syncStockButtons() {
  document.querySelectorAll('.stock-btn').forEach((btn) => {
    const active = btn.dataset.code === state.stock;
    btn.className = `stock-btn text-[11px] px-2.5 py-1.5 rounded-lg text-left transition ${
      active ? 'bg-indigo-600 text-white font-medium' : 'bg-slate-800 text-slate-300 hover:bg-slate-700'
    }`;
  });
}

/* ------------------------------ 主要指数矩阵 ------------------------------ */

function renderIndexGrid() {
  const grid = $('index-grid');
  if (!grid) return;
  const items = visibleIndices();
  const signature = items.map((item) => item.code).join(',');
  if (!signature || grid.dataset.signature === signature) return;

  grid.dataset.signature = signature;
  grid.innerHTML = items
    .map(
      (item) => `
      <button data-code="${item.code}" class="index-card bg-slate-950 border border-slate-800 hover:border-indigo-500/60 rounded-xl p-2.5 text-left transition ${
        item.code === state.stock ? 'ring-1 ring-indigo-500/60' : ''
      }">
        <div class="flex items-start justify-between gap-1">
          <div class="min-w-0">
            <div class="text-xs font-medium text-slate-100 truncate">${escapeHtml(item.name)}</div>
            <div class="text-[10px] text-slate-500 truncate">${escapeHtml(item.code)}</div>
          </div>
          <span class="index-quote text-[10px] px-1.5 py-0.5 rounded border whitespace-nowrap tabular ${badgeClass(item.changePct)}">${fmtPct(item.changePct)}</span>
        </div>
        <div class="flex items-end justify-between gap-1 mt-1">
          <span class="index-price text-sm font-bold tabular ${trendTextClass(item.changePct)}">${fmtPrice(item.price)}</span>
          <span class="text-[10px] text-slate-500 tabular">${fmtPct(item.changePct)}</span>
        </div>
        <div class="index-mini h-14 mt-1" data-mini></div>
        <div class="mini-source text-[10px] text-slate-600 truncate mt-0.5">&nbsp;</div>
      </button>`,
    )
    .join('');
  $('index-grid-count').innerText = `${items.length} 个指数`;
  paintIndexMiniCharts();
}

/** 用已缓存的 60 根日线给指数卡片画迷你走势 */
function paintIndexMiniCharts() {
  document.querySelectorAll('.index-card').forEach((card) => {
    const payload = state.indexGridData.get(card.dataset.code);
    const mini = card.querySelector('[data-mini]');
    const sourceEl = card.querySelector('.mini-source');
    if (!payload || !mini) return;
    renderSparkline(mini, payload, state.redIsUp);
    if (sourceEl) sourceEl.innerText = payload.sourceLabel || '';
  });
}

function updateIndexQuotes() {
  document.querySelectorAll('.index-card').forEach((card) => {
    const quote = state.indexQuotes.find((item) => item.code === card.dataset.code);
    if (!quote) return;
    const badge = card.querySelector('.index-quote');
    const price = card.querySelector('.index-price');
    if (badge) {
      badge.className = `index-quote text-[10px] px-1.5 py-0.5 rounded border whitespace-nowrap tabular ${badgeClass(quote.changePct)}`;
      badge.innerText = fmtPct(quote.changePct);
    }
    if (price) {
      price.className = `index-price text-sm font-bold tabular ${trendTextClass(quote.changePct)}`;
      price.innerText = fmtPrice(quote.price);
    }
  });
}

function highlightIndexCard() {
  document.querySelectorAll('.index-card').forEach((card) => {
    card.classList.toggle('ring-1', card.dataset.code === state.stock);
    card.classList.toggle('ring-indigo-500/60', card.dataset.code === state.stock);
  });
}

async function loadIndexGrid() {
  if (state.gridBusy || document.hidden) return;
  const items = visibleIndices();
  if (!items.length) return;

  state.gridBusy = true;
  $('index-grid-status').innerText = '走势加载中...';

  try {
    const data = await api.klines(
      items.map((item) => item.code),
      GRID_KLINE_LIMIT,
    );
    state.indexGridData = new Map((data.items || []).map((item) => [item.code, item]));
    paintIndexMiniCharts();

    $('index-grid-count').innerText = `${items.length} 个指数`;
    $('index-grid-status').innerText = `更新于 ${(data.updatedAt || '').slice(11)}${
      data.failed?.length ? ` · ${data.failed.length} 个失败` : ''
    }`;
  } catch (error) {
    $('index-grid-status').innerText = `走势加载失败：${error.message}`;
  } finally {
    state.gridBusy = false;
  }
}

/* ------------------------------ 行情刷新 ------------------------------ */

async function refreshMarket(force = false) {
  if (state.marketBusy || (!force && document.hidden)) return;
  state.marketBusy = true;

  try {
    const [watch, indexData] = await Promise.all([
      api.watchlist(),
      api.indices().catch(() => null),
    ]);
    state.groups = watch.groups || [];
    state.stocks = state.groups.filter((group) => group.label !== INDEX_GROUP).flatMap((group) => group.items);
    state.indices = (state.groups.find((group) => group.label === INDEX_GROUP) || { items: [] }).items;
    if (indexData?.items?.length) state.indexQuotes = indexData.items;

    renderStockSelector();
    renderIndexGrid();
    updateIndexQuotes();
    highlightIndexCard();
    setStatus(true, indexData?.updatedAt || watch.updatedAt);

    // 首次拿到指数列表后拉迷你走势，后续由 60 秒定时器刷新
    if (!state.gridLoaded) {
      state.gridLoaded = true;
      loadIndexGrid();
    }
  } catch (error) {
    setStatus(false);
    $('backend-alert-text').innerText = `无法获取实时行情：${error.message}（请确认后端已启动）`;
  } finally {
    state.marketBusy = false;
  }
}

/* ------------------------------ 周期与均线控制 ------------------------------ */

function renderPeriodTabs() {
  $('period-tabs').innerHTML = PERIODS.map(
    (item) => `<button data-period="${item.key}" class="px-2.5 py-1 rounded-lg transition ${
      state.period === item.key
        ? 'bg-indigo-600 text-white font-medium'
        : 'bg-slate-800 text-slate-300 hover:bg-slate-700'
    }">${item.label}</button>`,
  ).join('');
}

function renderMaTabs() {
  $('ma-tabs').innerHTML = MA_OPTIONS.map(({ period, color }) => {
    const active = state.maList.includes(period);
    return `<button data-ma="${period}" class="px-2 py-1 rounded-lg border transition ${
      active
        ? 'border-slate-500 bg-slate-800 text-white font-medium'
        : 'border-slate-800 bg-slate-950 text-slate-500 hover:text-slate-300'
    }" style="${active ? `color:${color}` : ''}">MA${period}</button>`;
  }).join('');
}

function switchPeriod(period) {
  if (state.period === period) return;
  state.period = period;
  renderPeriodTabs();
  loadKline(state.stock);
}

function toggleMa(period) {
  const active = state.maList.includes(period);
  if (active && state.maList.length === 1) return; // 至少保留一条均线
  state.maList = active
    ? state.maList.filter((item) => item !== period)
    : [...state.maList, period].sort((a, b) => a - b);
  renderMaTabs();
  if (state.kline) renderKline(state.kline, state.redIsUp, state.maList);
}

/* ------------------------------ 大图 K 线 ------------------------------ */

async function loadKline(code) {
  try {
    const data = await api.kline(code, 120, state.period);
    state.kline = data;

    const tag = $('chart-market-tag');
    tag.innerText = data.market;
    tag.className = data.isUS
      ? 'text-xs px-2 py-0.5 rounded bg-sky-950 text-sky-300 border border-sky-800'
      : 'text-xs px-2 py-0.5 rounded bg-rose-950 text-rose-300 border border-rose-800';

    $('chart-stock-desc').innerText = `${data.name} · ${data.code} · ${data.periodLabel || '日线'} · ${data.sourceLabel} · 更新于 ${data.updatedAt.slice(11)}`;
    $('chart-analysis-tip').innerHTML = buildTip(data);
    renderKline(data, state.redIsUp, state.maList);
  } catch (error) {
    $('chart-analysis-tip').innerHTML = `⚠️ <b>行情加载失败：</b>${escapeHtml(error.message)}`;
  }
}

function switchStock(code) {
  if (state.stock === code && state.kline) return;
  state.stock = code;
  syncStockButtons();
  highlightIndexCard();
  loadKline(code);
}

function toggleColorMode() {
  state.redIsUp = !state.redIsUp;
  const colorModeLabel = state.redIsUp ? '红涨绿跌 (A股)' : '绿涨红跌 (美股)';
  $('color-mode-full').innerText = colorModeLabel;
  $('color-mode-short').innerText = state.redIsUp ? '红涨绿跌' : '绿涨红跌';
  $('color-mode-btn').setAttribute('aria-label', `当前${colorModeLabel}，点击切换`);
  updateSelectorQuotes();
  renderIndexGrid();
  updateIndexQuotes();
  renderSectors();
  renderStockRows($('stock-list'), state.stockRows);
  if (state.kline) renderKline(state.kline, state.redIsUp, state.maList);
  paintIndexMiniCharts();
}

/* ------------------------------ 板块热点 ------------------------------ */

/** 资金/成交额：接口单位为元，展示成亿元 */
const fmtFlow = (value) => {
  if (value == null) return '--';
  const yi = value / 1e8;
  return `${yi >= 0 ? '+' : ''}${yi.toFixed(2)} 亿`;
};

function renderSectors() {
  SECTOR_BLOCKS.forEach((block) => {
    const container = $(`sector-${block.kind}`);
    if (!container) return;
    const data = state.sectors[block.kind];
    const items = data?.items || [];
    const meta = $(`sector-${block.kind}-meta`);
    if (meta) meta.innerText = items.length ? `${data.label} · ${data.sourceLabel || ''}` : '--';

    if (!items.length) {
      container.innerHTML =
        '<div class="text-xs text-slate-500 py-6 text-center">暂无板块数据</div>';
      return;
    }

    container.innerHTML = `
      <div class="sector-row-head">
        <span>#</span>
        <span>板块</span>
        <span class="hidden sm:block">领涨股</span>
        <span class="hidden md:block text-right">主力净流入</span>
        <span class="text-right">涨跌幅</span>
      </div>` + items
      .map((item, index) => {
        const detail = [
          item.upCount != null ? `上涨 ${item.upCount} 家 / 下跌 ${item.downCount} 家` : '',
          `${item.flowLabel || '资金'} ${fmtFlow(item.flow)}`,
          item.leader?.name ? `领涨股 ${item.leader.name} ${fmtPct(item.leader.changePct)}` : '',
        ]
          .filter(Boolean)
          .join(' · ');
        return `
        <div data-sector="${escapeHtml(item.code || '')}" class="sector-row items-center gap-2 py-1.5 px-1 rounded border-b border-slate-800/60 last:border-0 cursor-pointer hover:bg-slate-800/60 transition" title="${escapeHtml(detail)}">
          <span class="w-4 shrink-0 text-[10px] text-slate-500 tabular">${index + 1}</span>
          <span class="sector-name min-w-0 truncate text-xs text-slate-200">${escapeHtml(item.name)}</span>
          <span class="hidden sm:block min-w-0 truncate text-[10px] text-slate-500">${escapeHtml(item.leader?.name || '--')} ${fmtPct(item.leader?.changePct)}</span>
          <span class="hidden md:block shrink-0 w-16 text-right text-[10px] text-slate-500 tabular">${fmtFlow(item.flow)}</span>
          <span class="shrink-0 w-16 text-right text-xs font-semibold tabular ${trendTextClass(item.changePct)}">${fmtPct(item.changePct)}</span>
        </div>`;
      })
      .join('');
  });
}

async function loadSectors() {
  if (state.sectorBusy || document.hidden) return;
  const section = $('section-sector');
  if (section && section.classList.contains('hidden')) return;
  state.sectorBusy = true;
  $('sector-status').innerText = '板块数据加载中...';

  try {
    const results = await Promise.all(SECTOR_BLOCKS.map((block) => api.sectors(block.kind, 10)));
    results.forEach((data, index) => {
      state.sectors[SECTOR_BLOCKS[index].kind] = data;
    });
    renderSectors();
    const latest = results.find((data) => data?.updatedAt)?.updatedAt || '';
    const stale = results.some((data) => data?.stale);
    $('sector-status').innerText = `更新于 ${latest.slice(11)}${stale ? ' · 上游异常，展示缓存' : ''}`;
  } catch (error) {
    $('sector-status').innerText = `板块数据加载失败：${error.message}`;
  } finally {
    state.sectorBusy = false;
  }
}

/* ------------------------------ 全市场股票 / 板块成分股 ------------------------------ */

/** 成交额格式化：大于 1 亿用亿，否则用万 */
const fmtAmount = (value) => {
  if (value == null) return '--';
  return value >= 1e8 ? `${(value / 1e8).toFixed(2)} 亿` : `${(value / 1e4).toFixed(0)} 万`;
};

/** 股票行情行（全市场列表与板块成分股共用），点击切换上方 K 线 */
function renderStockRows(container, items) {
  if (!container) return;
  if (!items.length) {
    container.innerHTML = '<div class="text-xs text-slate-500 py-6 text-center">暂无数据</div>';
    return;
  }
  container.innerHTML = `
    <div class="market-row-head">
      <span>股票 / 代码</span>
      <span class="hidden sm:block text-right">成交额</span>
      <span class="hidden sm:block text-right">换手率</span>
      <span class="text-right">最新价</span>
      <span class="text-right">涨跌幅</span>
    </div>` + items
    .map(
      (item) => `
      <button data-stock="${escapeHtml(item.code)}" class="stock-row market-data-row items-center gap-2 text-left transition">
        <span class="flex-1 min-w-0">
          <span class="block text-xs text-slate-200 truncate">${escapeHtml(item.name || item.code)}</span>
          <span class="block text-[10px] text-slate-500 truncate">${escapeHtml(item.code)}</span>
        </span>
        <span class="hidden sm:block w-20 text-right text-[10px] text-slate-500 tabular">${fmtAmount(item.amount)}</span>
        <span class="hidden sm:block w-14 text-right text-[10px] text-slate-500 tabular">${item.turnover == null ? '--' : `${Number(item.turnover).toFixed(2)}%`}</span>
        <span class="w-16 text-right text-xs tabular ${trendTextClass(item.changePct)}">${fmtPrice(item.price)}</span>
        <span class="w-16 text-right text-xs font-semibold tabular ${trendTextClass(item.changePct)}">${fmtPct(item.changePct)}</span>
      </button>`,
    )
    .join('');
}

async function loadStockList(page = state.stockPage) {
  if (state.stockBusy) return;
  state.stockBusy = true;
  $('stock-list-status').innerText = state.stockKeyword ? '搜索中...' : '加载中...';

  try {
    const data = await api.stocks({ page, size: STOCK_PAGE_SIZE, keyword: state.stockKeyword });
    state.stockPage = data.page || page;
    state.stockRows = data.items || [];
    state.stockTotal = data.total ?? null;

    renderStockRows($('stock-list'), state.stockRows);

    const pages = state.stockTotal ? Math.ceil(state.stockTotal / STOCK_PAGE_SIZE) : null;
    $('stock-page-info').innerText = pages ? `${state.stockPage} / ${pages}` : `第 ${state.stockPage} 页`;
    $('stock-list-status').innerText = `${data.sourceLabel || ''}${
      state.stockTotal ? ` · 共 ${state.stockTotal} 只` : ''
    } · 更新于 ${(data.updatedAt || '').slice(11)}${
      state.stockKeyword ? ` · 搜索「${state.stockKeyword}」` : ''
    }`;
    $('stock-prev').disabled = state.stockPage <= 1;
    $('stock-next').disabled = pages
      ? state.stockPage >= pages
      : state.stockRows.length < STOCK_PAGE_SIZE;
  } catch (error) {
    $('stock-list-status').innerText = `加载失败：${error.message}`;
  } finally {
    state.stockBusy = false;
  }
}

async function loadSectorStocks(code, name) {
  if (!code || state.sectorDetailBusy) return;
  state.sectorDetailBusy = true;

  $('sector-detail').classList.remove('hidden');
  $('sector-detail-title').innerText = `${name} · 成分股实时行情`;
  $('sector-detail-list').innerHTML =
    '<div class="text-xs text-slate-500 py-4 text-center">加载中...</div>';

  try {
    const data = await api.sectorStocks(code, 20);
    renderStockRows($('sector-detail-list'), data.items || []);
    $('sector-detail-title').innerText = `${name} · 成分股 ${
      data.total ? `共 ${data.total} 只 · ` : ''
    }按涨幅排序`;
  } catch (error) {
    $('sector-detail-list').innerHTML = `<div class="text-xs text-rose-300 py-4 text-center">板块成分股加载失败：${escapeHtml(error.message)}</div>`;
  } finally {
    state.sectorDetailBusy = false;
  }
}

/** 列表点选个股：切换大图 K 线并滚动到图表 */
function focusStock(code) {
  if (!code) return;
  state.stock = code;
  syncStockButtons();
  highlightIndexCard();
  loadKline(code);
  $('kline-chart').scrollIntoView({ behavior: 'smooth', block: 'center' });
}

/* ------------------------------ 股票算命（娱乐） ------------------------------ */

const ELEMENT_BAR = {
  木: 'bg-emerald-500',
  火: 'bg-rose-500',
  土: 'bg-amber-500',
  金: 'bg-slate-400',
  水: 'bg-sky-500',
};

async function searchFortuneStocks(keyword) {
  const box = $('fortune-suggest');
  box.classList.remove('hidden');
  box.innerHTML = '<div class="text-[11px] text-slate-500 px-2 py-1">搜索中...</div>';

  try {
    const data = await api.stocks({ page: 1, size: 10, keyword });
    const items = (data.items || []).filter((item) => /\.(SH|SZ)$/i.test(item.code));
    if (!items.length) {
      box.innerHTML = '<div class="text-[11px] text-slate-500 px-2 py-1">没有找到 A 股标的（目前仅支持沪深 A 股）</div>';
      return;
    }
    box.innerHTML = items
      .map(
        (item) => `
        <button data-code="${escapeHtml(item.code)}" class="w-full text-left px-2 py-1.5 rounded hover:bg-slate-800/70 text-[11px] text-slate-200 flex items-center justify-between gap-2">
          <span class="truncate">${escapeHtml(item.name)}</span>
          <span class="text-[10px] text-slate-500 shrink-0">${escapeHtml(item.code)}</span>
        </button>`,
      )
      .join('');
  } catch (error) {
    box.innerHTML = `<div class="text-[11px] text-rose-300 px-2 py-1">搜索失败：${escapeHtml(error.message)}</div>`;
  }
}

function renderFortune(data) {
  const pillars = [
    ['年柱', data.pillars.year],
    ['月柱', data.pillars.month],
    ['日柱', data.pillars.day],
    ['时柱', data.pillars.hour],
  ]
    .map(
      ([label, pillar]) => `
      <div class="bg-slate-950 border border-slate-800 rounded-xl p-3 text-center">
        <div class="text-[11px] text-slate-500">${label}</div>
        <div class="text-xl font-bold text-amber-300 mt-1">${pillar.text}</div>
        <div class="text-[10px] text-slate-500 mt-1">${pillar.gan}干 · ${pillar.zhi}支</div>
      </div>`,
    )
    .join('');

  const elements = Object.entries(data.elements)
    .map(
      ([key, value]) => `
      <div class="flex items-center gap-2">
        <span class="w-4 text-[11px] text-slate-400">${key}</span>
        <div class="flex-1 h-2 bg-slate-800 rounded-full overflow-hidden">
          <div class="h-full rounded-full ${ELEMENT_BAR[key] || 'bg-slate-500'}" style="width:${Math.round((value / 8) * 100)}%"></div>
        </div>
        <span class="w-5 text-right text-[11px] text-slate-400 tabular">${value}</span>
      </div>`,
    )
    .join('');

  const list = (items) =>
    items.map((text) => `<p class="text-xs text-slate-300 leading-relaxed">· ${escapeHtml(text)}</p>`).join('');

  const almanac = data.almanac || { shensha: [] };
  const shensha = (almanac.shensha || [])
    .map(
      (item) => `
      <div class="flex items-start gap-2 py-1 border-b border-slate-800/60 last:border-0">
        <span class="shrink-0 text-[10px] px-1.5 py-0.5 rounded border ${
          item.type === '吉'
            ? 'bg-emerald-950 text-emerald-300 border-emerald-800'
            : 'bg-rose-950 text-rose-300 border-rose-800'
        }">${item.type}</span>
        <span class="min-w-0">
          <span class="block text-xs text-slate-200">${escapeHtml(item.name)}</span>
          <span class="block text-[10px] text-slate-500 leading-relaxed">${escapeHtml(item.desc)}</span>
        </span>
      </div>`,
    )
    .join('');

  $('fortune-result').className = 'space-y-4';
  $('fortune-result').innerHTML = `
    <div class="flex flex-wrap items-center gap-2">
      <span class="text-lg font-bold text-slate-100">${escapeHtml(data.name)}</span>
      <span class="text-xs text-slate-400">${escapeHtml(data.code)}</span>
      <span class="text-[11px] px-2 py-0.5 rounded bg-amber-950 text-amber-300 border border-amber-800">${escapeHtml(data.style)}</span>
    </div>
    <p class="text-xs text-slate-400 leading-relaxed">
      上市 ${data.listDate} ${data.openTime} 开盘于${escapeHtml(data.exchangeName)}（${data.city} ${data.longitude}°E），
      换算真太阳时 <b class="text-slate-200">${data.trueSolarTime}</b>（经度差 + 均时差 ${data.solarOffsetMinutes} 分钟），
      节气落在「${data.jie}」后，四柱为 <b class="text-amber-300">${data.baziText}</b>。
    </p>

    <div class="grid grid-cols-2 sm:grid-cols-4 gap-2">${pillars}</div>

    <div class="grid grid-cols-1 lg:grid-cols-2 gap-3">
      <div class="bg-slate-950/60 border border-slate-800 rounded-xl p-3 space-y-2">
        <h3 class="text-xs font-bold text-slate-200">五行分布（共 8 字）</h3>
        ${elements}
        <p class="text-[11px] text-slate-500 pt-1">
          日主 ${data.dayMaster.gan}${data.dayMaster.element} · ${data.dayMaster.strength}；
          喜 ${data.useful.join('、')}，忌 ${data.avoid.join('、')}${data.missing.length ? `；缺 ${data.missing.join('、')}` : ''}
        </p>
      </div>
      <div class="bg-slate-950/60 border border-slate-800 rounded-xl p-3 space-y-1.5">
        <h3 class="text-xs font-bold text-slate-200">拟人化性格</h3>
        ${list(data.personality)}
      </div>
    </div>

    <div class="bg-slate-950/60 border border-slate-800 rounded-xl p-3 space-y-1.5">
      <h3 class="text-xs font-bold text-slate-200">涨跌性格与流年（${data.liunian.year} ${data.liunian.ganzhi}）</h3>
      ${list(data.trend)}
    </div>

    <p class="text-[11px] text-amber-300/80 bg-amber-950/40 border border-amber-900/60 rounded-xl p-3 leading-relaxed">
      ⚠️ ${escapeHtml(data.disclaimer)}
    </p>`;

  // 上市当日黄历神煞（附在性格与趋势之后、免责声明之前）
  if (almanac.shensha?.length) {
    const card = document.createElement('div');
    card.className = 'bg-slate-950/60 border border-slate-800 rounded-xl p-3 space-y-2';
    card.innerHTML = `
      <h3 class="text-xs font-bold text-slate-200">上市当日黄历神煞</h3>
      <p class="text-[11px] text-slate-500">
        ${data.listDate}：${almanac.jianchu}日 · 值神${almanac.zhishen}（${almanac.huangdao ? '黄道' : '黑道'}） · 月煞在${almanac.sha.direction}方
      </p>
      <p class="text-[11px] text-slate-400">建除宜忌：${escapeHtml(almanac.jianchuYi)}</p>
      <div class="space-y-0.5">${shensha}</div>
      <p class="text-[10px] text-slate-600">${escapeHtml(almanac.sha.desc)}</p>`;
    const disclaimer = $('fortune-result').lastElementChild;
    $('fortune-result').insertBefore(card, disclaimer);
  }
}

async function loadFortune(code) {
  if (!code || state.fortuneBusy) return;
  state.fortuneBusy = true;
  $('fortune-suggest').classList.add('hidden');
  $('fortune-result').className = 'text-xs text-slate-500 py-10 text-center border border-dashed border-slate-800 rounded-xl';
  $('fortune-result').innerHTML = '正在排盘推演...';

  try {
    const data = await api.fortune(code);
    renderFortune(data);
  } catch (error) {
    $('fortune-result').innerHTML = `<span class="text-rose-300">${escapeHtml(error.message)}</span>`;
  } finally {
    state.fortuneBusy = false;
  }
}

/* ------------------------------ K 线台标的搜索 ------------------------------ */

async function searchKlineStocks(keyword) {
  const box = $('kline-suggest');
  box.classList.remove('hidden');
  box.innerHTML = '<div class="text-[11px] text-slate-500 px-2 py-1">搜索中...</div>';

  try {
    // 美股页面只搜美股，A股/其他页面搜 A 股为主
    const market = state.category === 'usstock' ? 'us' : state.category === 'ashare' ? 'a' : 'all';
    const data = await api.search(keyword, 8, market);
    const items = data.items || [];
    if (!items.length) {
      box.innerHTML = `<div class="text-[11px] text-slate-500 px-2 py-1">没有找到匹配标的${market === 'us' ? '（美股）' : ''}</div>`;
      return;
    }
    box.innerHTML = items
      .map(
        (item) => `
        <button data-code="${escapeHtml(item.code)}" class="w-full flex items-center gap-2 px-2 py-1.5 rounded hover:bg-slate-800/70 text-left">
          <span class="shrink-0 text-[10px] px-1 py-0.5 rounded border ${
            item.market === '美股'
              ? 'text-sky-300 border-sky-800 bg-sky-950'
              : 'text-rose-300 border-rose-900 bg-rose-950'
          }">${escapeHtml(item.market || 'A股')}</span>
          <span class="flex-1 min-w-0 truncate text-[11px] text-slate-200">${escapeHtml(item.name)}</span>
          <span class="shrink-0 text-[10px] text-slate-500">${escapeHtml(item.code)}</span>
          <span class="w-14 text-right text-[11px] tabular ${trendTextClass(item.changePct)}">${fmtPct(item.changePct)}</span>
        </button>`,
      )
      .join('');
  } catch (error) {
    box.innerHTML = `<div class="text-[11px] text-rose-300 px-2 py-1">搜索失败：${escapeHtml(error.message)}</div>`;
  }
}

/* ------------------------------ 美股板块与热门标的 ------------------------------ */

function renderUsOverview(data) {
  const sectors = data.sectors || [];
  $('us-total').innerText = `${data.total || 0} 只观察池`;
  $('us-status').innerText = `更新于 ${(data.updatedAt || '').slice(11)}`;

  $('us-sectors').innerHTML = sectors
    .map(
      (sector) => `
      <button data-us-sector="${escapeHtml(sector.name)}" class="text-left bg-slate-950 border ${
        state.usActiveSector === sector.name ? 'border-indigo-500/70' : 'border-slate-800'
      } hover:border-indigo-500/60 rounded-xl px-2.5 py-2 transition">
        <div class="flex items-center justify-between gap-1">
          <span class="text-xs font-medium text-slate-100 truncate">${escapeHtml(sector.name)}</span>
          <span class="text-xs font-semibold tabular ${trendTextClass(sector.changePct)}">${fmtPct(sector.changePct)}</span>
        </div>
        <div class="text-[10px] text-slate-500 mt-1 truncate">上涨 ${sector.upCount}/${sector.total} · 领涨 ${escapeHtml(sector.leader?.name || '--')}</div>
      </button>`,
    )
    .join('');

  const shown = state.usActiveSector
    ? sectors.filter((sector) => sector.name === state.usActiveSector)
    : sectors;

  $('us-stocks').innerHTML = shown
    .map(
      (sector) => `
      <div>
        <div class="flex items-center justify-between mb-1">
          <span class="text-xs font-bold text-slate-200">${escapeHtml(sector.name)}</span>
          <span class="text-[10px] tabular ${trendTextClass(sector.changePct)}">板块 ${fmtPct(sector.changePct)}</span>
        </div>
        <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-1">
          ${sector.items
            .map(
              (item) => `
            <button data-stock="${escapeHtml(item.code)}" class="flex items-center gap-2 px-2 py-1.5 rounded border border-slate-800/60 hover:bg-slate-800/60 text-left transition">
              <span class="flex-1 min-w-0">
                <span class="block text-xs text-slate-200 truncate">${escapeHtml(item.name)}</span>
                <span class="block text-[10px] text-slate-500">${escapeHtml(item.code)}</span>
              </span>
              <span class="w-16 text-right text-xs tabular ${trendTextClass(item.changePct)}">${fmtPrice(item.price)}</span>
              <span class="w-16 text-right text-xs font-semibold tabular ${trendTextClass(item.changePct)}">${fmtPct(item.changePct)}</span>
            </button>`,
            )
            .join('')}
        </div>
      </div>`,
    )
    .join('');
}

async function loadUsOverview() {
  if (state.usBusy || document.hidden) return;
  const section = $('section-us');
  if (section && section.classList.contains('hidden')) return;

  state.usBusy = true;
  try {
    const data = await api.usOverview();
    state.usOverview = data.sectors || [];
    state.usPayload = data;
    renderUsOverview(data);
  } catch (error) {
    $('us-status').innerText = `加载失败：${error.message}`;
  } finally {
    state.usBusy = false;
  }
}

/* ------------------------------ 量化策略回测 ------------------------------ */

async function searchQuantStocks(keyword) {
  const box = $('quant-suggest');
  box.classList.remove('hidden');
  box.innerHTML = '<div class="text-[11px] text-slate-500 px-2 py-1">搜索中...</div>';

  try {
    const data = await api.search(keyword, 8, 'all');
    const items = data.items || [];
    if (!items.length) {
      box.innerHTML = '<div class="text-[11px] text-slate-500 px-2 py-1">没有找到匹配标的（支持 A股 / 美股）</div>';
      return;
    }
    box.innerHTML = items
      .map(
        (item) => `
        <button data-code="${escapeHtml(item.code)}" data-name="${escapeHtml(item.name)}" class="w-full text-left px-2 py-1.5 rounded hover:bg-slate-800/70 text-[11px] text-slate-200 flex items-center gap-2">
          <span class="shrink-0 text-[10px] px-1 py-0.5 rounded border ${
            item.market === '美股'
              ? 'text-sky-300 border-sky-800 bg-sky-950'
              : 'text-rose-300 border-rose-900 bg-rose-950'
          }">${escapeHtml(item.market || 'A股')}</span>
          <span class="flex-1 min-w-0 truncate">${escapeHtml(item.name)}</span>
          <span class="shrink-0 text-[10px] text-slate-500">${escapeHtml(item.code)}</span>
          <span class="w-12 text-right text-[10px] tabular ${trendTextClass(item.changePct)}">${fmtPct(item.changePct)}</span>
        </button>`,
      )
      .join('');
  } catch (error) {
    box.innerHTML = `<div class="text-[11px] text-rose-300 px-2 py-1">搜索失败：${escapeHtml(error.message)}</div>`;
  }
}

function selectQuantStock(code, name) {
  state.quantStock = code;
  $('quant-stock').value = `${name || code} · ${code}`;
  $('quant-suggest').classList.add('hidden');
}

/** 加载内置策略模板，并按分类分组渲染成快捷按钮 */
async function loadQuantTemplates() {
  try {
    const data = await api.quantTemplates();
    state.quantTemplates = data.items || [];
    if (data.defaultRange) {
      if (!$('quant-start').value) $('quant-start').value = data.defaultRange.start;
      if (!$('quant-end').value) $('quant-end').value = data.defaultRange.end;
    }
  } catch (error) {
    $('quant-templates').innerHTML = `<div class="text-[11px] text-rose-300">模板加载失败：${escapeHtml(error.message)}</div>`;
    return;
  }

  const groups = new Map();
  state.quantTemplates.forEach((item) => {
    if (!groups.has(item.category)) groups.set(item.category, []);
    groups.get(item.category).push(item);
  });

  $('quant-templates').innerHTML = [...groups.entries()]
    .map(
      ([category, items]) => `
      <div class="flex items-start gap-2">
        <span class="shrink-0 text-[10px] text-slate-500 pt-1 w-10">${escapeHtml(category)}</span>
        <div class="flex flex-wrap gap-1.5">
          ${items
            .map(
              (item) => `
              <button data-template="${escapeHtml(item.text)}" title="${escapeHtml(item.text)}"
                class="text-[11px] px-2 py-1 rounded border border-slate-700 text-slate-300 hover:bg-slate-800 hover:border-indigo-600 transition">
                ${escapeHtml(item.name)}
              </button>`,
            )
            .join('')}
        </div>
      </div>`,
    )
    .join('');
}

/** 回测区间快捷选择：years=0 表示最大区间 */
function applyQuantRange(years) {
  const end = new Date();
  const endText = end.toISOString().slice(0, 10);
  $('quant-end').value = endText;
  if (!years) {
    $('quant-start').value = '';
    return;
  }
  const start = new Date(end.getTime() - years * 365 * 86400000);
  $('quant-start').value = start.toISOString().slice(0, 10);
}

function renderQuant(data) {
  const m = data.metrics;
  const pct = (value) => `${value >= 0 ? '+' : ''}${(value * 100).toFixed(2)}%`;
  const tone = (value) =>
    value > 0 ? 'text-rose-300' : value < 0 ? 'text-emerald-300' : 'text-slate-300';
  const card = (label, value, cls = 'text-slate-200') => `
    <div class="bg-slate-950 border border-slate-800 rounded-lg px-2.5 py-2">
      <div class="text-[10px] text-slate-500">${label}</div>
      <div class="text-sm font-bold tabular quant-value ${cls}">${value}</div>
    </div>`;

  const trades = (data.trades || [])
    .map(
      (item) => `
      <tr class="border-b border-slate-800/60 last:border-0">
        <td class="py-1 text-slate-400">${item.date}</td>
        <td class="${item.side === '买入' ? 'text-rose-300' : 'text-emerald-300'}">${item.side}</td>
        <td class="text-right tabular text-slate-300">${item.price}</td>
        <td class="text-right tabular text-slate-400">${item.shares}</td>
        <td class="text-right tabular ${item.pnl == null ? 'text-slate-500' : tone(item.pnl)}">${item.pnl == null ? '--' : item.pnl.toFixed(0)}</td>
        <td class="text-slate-500">${escapeHtml(item.reason)}</td>
      </tr>`,
    )
    .join('');

  $('quant-result').className = 'space-y-3';
  $('quant-result').innerHTML = `
    <div class="flex flex-wrap items-center gap-2">
      <span class="text-sm font-bold text-slate-100">${escapeHtml(data.name)}</span>
      <span class="text-xs text-slate-400">${escapeHtml(data.code)}</span>
      <span class="text-[11px] px-2 py-0.5 rounded bg-indigo-950 text-indigo-300 border border-indigo-800">${escapeHtml(data.strategy.name)}</span>
      <span class="text-[11px] text-slate-500">${data.period.start} ~ ${data.period.end} · ${data.period.bars} 根日线 · 初始资金 ${Number(data.capital).toLocaleString('zh-CN')} 元${m.openPosition ? ' · 期末仍持仓' : ''}</span>
    </div>

    <div class="grid grid-cols-2 sm:grid-cols-4 gap-2">
      ${card('总收益', pct(m.totalReturn), tone(m.totalReturn))}
      ${card('年化收益', pct(m.annualReturn), tone(m.annualReturn))}
      ${card('最大回撤', `${(m.maxDrawdown * 100).toFixed(2)}%`, 'text-amber-300')}
      ${card('夏普比率', m.sharpe.toFixed(2))}
      ${card('胜率', `${(m.winRate * 100).toFixed(1)}%（${m.closedCount} 笔平仓）`)}
      ${card('交易次数', `${m.tradeCount} 次`)}
      ${card('盈亏比', m.profitFactor == null ? '--' : m.profitFactor.toFixed(2))}
      ${card('买入持有', pct(m.buyHoldReturn), tone(m.buyHoldReturn))}
    </div>
    ${m.fractionalFill ? '<p class="text-[11px] text-slate-500">提示：初始资金不足一手（100 股），回测已按碎股近似成交。</p>' : ''}
    ${
      data.fundamental?.enabled
        ? `<div class="bg-slate-950/60 border border-slate-800 rounded-xl p-3">
            <h3 class="text-xs font-bold text-slate-200 mb-1.5">基本面过滤（当前快照 · 非历史序列）</h3>
            <div class="grid grid-cols-1 sm:grid-cols-2 gap-x-4 gap-y-1">
              ${(data.fundamental.checks || [])
                .map(
                  (check) => `
                  <div class="flex items-center justify-between text-[11px]">
                    <span class="text-slate-400">${escapeHtml(check.label)}</span>
                    <span class="${
                      check.passed === false
                        ? 'text-rose-300'
                        : check.passed
                          ? 'text-emerald-300'
                          : 'text-slate-500'
                    }">
                      ${check.actual == null ? '数据缺失' : `${check.actual}（要求 ${check.required}）`}
                    </span>
                  </div>`,
                )
                .join('')}
            </div>
          </div>`
        : ''
    }
    ${
      data.notes?.length
        ? `<div class="text-[11px] text-slate-500 space-y-0.5">${data.notes
            .map((note) => `<p>· ${escapeHtml(note)}</p>`)
            .join('')}</div>`
        : ''
    }

    <div class="bg-slate-950/60 border border-slate-800 rounded-xl p-3">
      <h3 class="text-xs font-bold text-slate-200 mb-1">策略解读（自然语言 → 规则）</h3>
      <p class="text-[11px] text-slate-500">
        识别到：${data.strategy.matched.length ? escapeHtml(data.strategy.matched.join('、')) : '未识别到明确指标，已按默认双均线处理'}
      </p>
      <div class="mt-1.5 space-y-1 text-xs text-slate-300">
        ${data.strategy.buyRules.map((rule) => `<p>· 买入：${escapeHtml(rule)}</p>`).join('')}
        ${data.strategy.sellRules.map((rule) => `<p>· 卖出：${escapeHtml(rule)}</p>`).join('')}
      </div>
    </div>

    <div class="bg-slate-950/60 border border-slate-800 rounded-xl p-3">
      <h3 class="text-xs font-bold text-slate-200 mb-1">资金曲线（策略 vs 买入持有）</h3>
      <div id="quant-chart" class="h-64 w-full"></div>
    </div>

    ${
      trades
        ? `<div class="bg-slate-950/60 border border-slate-800 rounded-xl p-3">
            <h3 class="text-xs font-bold text-slate-200 mb-1.5">最近交易明细</h3>
            <div class="overflow-x-auto">
              <table class="w-full text-[11px]">
                <thead class="text-slate-500">
                  <tr><th class="text-left font-normal py-1">日期</th><th class="text-left font-normal">方向</th><th class="text-right font-normal">价格</th><th class="text-right font-normal">股数</th><th class="text-right font-normal">盈亏</th><th class="text-left font-normal pl-2">触发原因</th></tr>
                </thead>
                <tbody>${trades}</tbody>
              </table>
            </div>
          </div>`
        : ''
    }

    <p class="text-[11px] text-amber-300/80 bg-amber-950/40 border border-amber-900/60 rounded-xl p-3 leading-relaxed">⚠️ ${escapeHtml(data.disclaimer)}</p>`;

  renderEquity($('quant-chart'), data.equity, data.benchmark, data.capital);
}

async function runQuant() {
  if (state.quantBusy) return;
  const text = $('quant-text').value.trim();
  const capital = Number($('quant-capital').value) || 100000;
  const start = $('quant-start').value;
  const end = $('quant-end').value;
  if (!text) {
    showToast('请先描述你的量化策略', 'error');
    return;
  }
  if (!$('quant-stock').value.includes(state.quantStock)) {
    showToast('请从下拉列表中选择回测标的', 'error');
    return;
  }
  if (start && end && start >= end) {
    showToast('开始日期需早于结束日期', 'error');
    return;
  }

  state.quantBusy = true;
  $('quant-run').disabled = true;
  $('quant-run').innerText = '回测中...';
  $('quant-result').className = 'text-xs text-slate-500 py-10 text-center border border-dashed border-slate-800 rounded-xl';
  $('quant-result').innerHTML = '正在拉取日线并回测...';

  try {
    const data = await api.quant({ code: state.quantStock, text, capital, bars: 600, start, end });
    renderQuant(data);
  } catch (error) {
    $('quant-result').innerHTML = `<span class="text-rose-300">回测失败：${escapeHtml(error.message)}</span>`;
  } finally {
    state.quantBusy = false;
    $('quant-run').disabled = false;
    $('quant-run').innerText = '开始回测';
  }
}

/* ------------------------------ 研报列表 ------------------------------ */

const categoryBadge = (category) =>
  ({
    ashare: 'bg-rose-950 text-rose-300 border border-rose-800',
    usstock: 'bg-sky-950 text-sky-300 border border-sky-800',
    knowledge: 'bg-amber-950 text-amber-300 border border-amber-800',
    ta: 'bg-emerald-950 text-emerald-300 border border-emerald-800',
    indicator: 'bg-violet-950 text-violet-300 border border-violet-800',
    volume: 'bg-cyan-950 text-cyan-300 border border-cyan-800',
    fundamental: 'bg-lime-950 text-lime-300 border border-lime-800',
    strategy: 'bg-orange-950 text-orange-300 border border-orange-800',
    rules: 'bg-slate-800 text-slate-300 border border-slate-700',
  })[category] || 'bg-amber-950 text-amber-300 border border-amber-800';

/** 知识体系卡片：显示各主题文章数，点击切换分类 */
function renderKnowledgeHub() {
  const counts = state.categoryCounts || {};
  $('kb-topics').innerHTML = KB_TOPICS.map((topic) => {
    const active = state.category === topic.key;
    return `<button data-kb="${topic.key}" class="text-left rounded-lg border px-3 py-2.5 transition ${
      active
        ? 'bg-indigo-600/20 border-indigo-500/60'
        : 'bg-slate-950 border-slate-800 hover:border-indigo-500/40 hover:bg-slate-800/60'
    }">
      <div class="flex items-center justify-between gap-2">
        <span class="text-xs font-bold ${active ? 'text-indigo-300' : 'text-slate-200'}">${topic.icon} ${topic.label}</span>
        <span class="shrink-0 text-[11px] text-slate-500">${counts[topic.key] ?? 0} 篇</span>
      </div>
      <p class="text-[11px] text-slate-500 mt-1 truncate" title="${escapeHtml(topic.desc)}">${escapeHtml(topic.desc)}</p>
    </button>`;
  }).join('');

  const total = KB_CATS.reduce((sum, key) => sum + (counts[key] ?? 0), 0);
  $('kb-total').innerText = `共 ${total} 篇知识`;
}

function renderArticles() {
  const listEl = $('article-list');
  const unit = isKnowledgeView() ? '篇知识文章' : '篇研报/笔记';
  $('result-stats').innerText = `共 ${state.articles.length} ${unit}`;

  if (!state.articles.length) {
    listEl.innerHTML = `<div class="bg-slate-900 border border-slate-800 rounded-xl p-12 text-center text-slate-400">
      暂无匹配内容，可点击右上角「✍️ 写复盘」添加你的第一篇笔记
    </div>`;
    return;
  }

  listEl.innerHTML = state.articles
    .map(
      (art) => `
      <article data-article-id="${art.id}" class="article-card bg-slate-900 hover:bg-slate-800/80 border border-slate-800 hover:border-indigo-500/50 rounded-xl p-4 sm:p-5 cursor-pointer transition group">
        <div class="article-meta flex items-center justify-between gap-3 mb-2.5">
          <div class="flex items-center gap-2 min-w-0">
            <span class="shrink-0 text-xs px-2.5 py-0.5 rounded ${categoryBadge(art.category)}">${escapeHtml(art.categoryLabel)}</span>
            ${art.isCustom ? '<span class="shrink-0 text-xs px-2 py-0.5 rounded bg-indigo-950 text-indigo-300 border border-indigo-800">我的复盘</span>' : ''}
          </div>
          <span class="shrink-0 text-xs text-slate-500">${escapeHtml(art.date)} · ${escapeHtml(art.readTime)} ${art.isSaved ? '· ⭐' : ''}</span>
        </div>
        <h2 class="article-title text-base sm:text-lg font-bold text-slate-100 group-hover:text-indigo-300 transition mb-1.5">${escapeHtml(art.title)}</h2>
        <p class="text-sm text-slate-400 line-clamp-2 mb-3">${escapeHtml(art.summary)}</p>
        <div class="flex flex-wrap gap-2">
          ${art.tags.map((tag) => `<span class="article-tag text-xs bg-slate-950 text-slate-400 px-2 py-0.5 rounded border border-slate-800"># ${escapeHtml(tag)}</span>`).join('')}
        </div>
      </article>`,
    )
    .join('');
}

async function loadArticles() {
  try {
    const data = await api.articles({ category: state.category, keyword: state.keyword });
    state.articles = data.items || [];
    state.categoryCounts = data.categoryCounts || {};
    $('saved-count').innerText = data.savedCount ?? 0;
    renderKnowledgeHub();
    renderArticles();
  } catch (error) {
    $('result-stats').innerText = '加载失败';
    $('article-list').innerHTML = `<div class="bg-rose-950/40 border border-rose-900 rounded-xl p-8 text-center text-sm text-rose-200">
      研报列表加载失败：${escapeHtml(error.message)}
    </div>`;
  }
}

function syncCategoryUI() {
  document.querySelectorAll('.nav-btn').forEach((btn) => {
    const active =
      btn.dataset.cat === state.category ||
      (btn.dataset.cat === 'kb' && isKnowledgeView());
    btn.className = active
      ? 'nav-btn whitespace-nowrap shrink-0 px-3.5 py-2 rounded-lg text-sm font-medium bg-indigo-600 text-white'
      : 'nav-btn whitespace-nowrap shrink-0 px-3.5 py-2 rounded-lg text-sm font-medium text-slate-300 hover:bg-slate-800';
  });
  document.querySelectorAll('.cat-chip').forEach((btn) => {
    const active =
      btn.dataset.cat === state.category ||
      (btn.dataset.cat === 'kb' && isKnowledgeView());
    btn.className = active
      ? 'cat-chip text-xs px-3 py-1.5 rounded whitespace-nowrap bg-indigo-600 text-white'
      : 'cat-chip text-xs px-3 py-1.5 rounded whitespace-nowrap bg-slate-800 text-slate-300';
  });
  renderKnowledgeHub();
}

function switchCategory(category) {
  if (state.category === category) return;
  state.category = category;
  syncCategoryUI();
  applyViewMode();
  if (category !== 'fortune' && category !== 'quant') loadArticles();
}

/* ------------------------------ 视图模式 ------------------------------ */

/**
 * 按分类切换页面形态：
 * - 炒股百科 / 知识分类：只看知识内容，隐藏行情区块
 * - 美股分析：只保留美股指数、美股标的与 K 线，隐藏 A 股专属板块
 * - 股票算命：只显示算命面板
 * - A股分析 / 全部 / 收藏：展示全部行情区块（指数按市场过滤）
 */
function applyViewMode() {
  const knowledge = state.category === 'kb' || KB_CATS.includes(state.category);
  const usView = state.category === 'usstock';
  const fortuneView = state.category === 'fortune';
  const quantView = state.category === 'quant';

  const hidden = {
    'section-kline': knowledge || fortuneView || quantView,
    'section-index': knowledge || fortuneView || quantView,
    'section-sector': knowledge || fortuneView || quantView || usView,
    'section-market': knowledge || fortuneView || quantView || usView,
    'section-articles': fortuneView || quantView,
    'section-us': !usView,
  };
  Object.entries(hidden).forEach(([id, hide]) => {
    const el = $(id);
    if (el) el.classList.toggle('hidden', hide);
  });

  const fortuneSection = $('section-fortune');
  if (fortuneSection) fortuneSection.classList.toggle('hidden', !fortuneView);
  const quantSection = $('section-quant');
  if (quantSection) quantSection.classList.toggle('hidden', !quantView);

  // 当前标的若不在当前视图内，自动切到视图内第一只
  const stocks = visibleStocks();
  if (!fortuneView && !quantView && stocks.length && !stocks.some((stock) => stock.code === state.stock)) {
    state.stock = stocks[0].code;
    loadKline(state.stock);
  }

  renderStockSelector();
  renderIndexGrid();
  updateIndexQuotes();
  highlightIndexCard();

  // 切换视图后补齐当前指数列表的迷你走势
  const indices = visibleIndices();
  if (!hidden['section-index'] && indices.length && !indices.every((item) => state.indexGridData.has(item.code))) {
    loadIndexGrid();
  }

  // 美股视图下按需加载美股板块数据
  if (!hidden['section-us'] && !state.usOverview.length) loadUsOverview();
}

/* ------------------------------ 文章详情弹窗 ------------------------------ */

async function openArticleModal(id) {
  let article;
  try {
    article = await api.article(id);
  } catch (error) {
    showToast(error.message, 'error');
    return;
  }

  const badge = $('modal-badge');
  badge.className = `text-xs px-2.5 py-0.5 rounded font-medium ${categoryBadge(article.category)}`;
  badge.innerText = article.categoryLabel;
  $('modal-title').innerText = article.title;
  $('modal-meta').innerText = `发布于 ${article.date} · 预计阅读 ${article.readTime}`;
  $('modal-body').innerHTML = article.content;

  const saveBtn = $('modal-save-btn');
  const paintSaveState = (saved) => {
    saveBtn.innerText = saved ? '★ 已收藏' : '☆ 收藏文章';
    saveBtn.className = saved
      ? 'px-4 py-1.5 rounded-lg text-sm bg-amber-600/20 text-amber-300 border border-amber-600/50'
      : 'px-4 py-1.5 rounded-lg text-sm border border-slate-700 hover:bg-slate-800 transition';
  };
  paintSaveState(article.isSaved);
  saveBtn.disabled = false;
  saveBtn.onclick = async () => {
    saveBtn.disabled = true;
    try {
      const result = await api.toggleFavorite(article.id);
      paintSaveState(result.saved);
      showToast(result.saved ? '已加入收藏' : '已取消收藏');
      await loadArticles();
    } catch (error) {
      showToast(error.message, 'error');
    } finally {
      saveBtn.disabled = false;
    }
  };

  const deleteBtn = $('modal-delete-btn');
  if (article.isCustom) {
    deleteBtn.classList.remove('hidden');
    deleteBtn.onclick = async () => {
      if (!window.confirm('确定要删除这篇自建笔记吗？删除后不可恢复。')) return;
      try {
        await api.deleteArticle(article.id);
        closeModal('article-modal');
        showToast('笔记已删除');
        await loadArticles();
      } catch (error) {
        showToast(error.message, 'error');
      }
    };
  } else {
    deleteBtn.classList.add('hidden');
  }

  openModal('article-modal');
}

/* ------------------------------ 发布 / 弹窗控制 ------------------------------ */

function openModal(id) {
  const modal = $(id);
  modal.classList.remove('hidden');
  modal.classList.add('flex');
}

function closeModal(id) {
  const modal = $(id);
  modal.classList.add('hidden');
  modal.classList.remove('flex');
}

async function submitNewArticle(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const errorEl = $('pub-error');
  const submitBtn = $('pub-submit');

  const payload = {
    category: $('pub-category').value,
    title: $('pub-title').value.trim(),
    summary: $('pub-summary').value.trim(),
    content: $('pub-content').value.trim(),
    tags: $('pub-tags').value.split(/[,，\s]+/).filter(Boolean),
  };

  errorEl.classList.add('hidden');
  submitBtn.disabled = true;
  submitBtn.innerText = '发布中...';

  try {
    await api.createArticle(payload);
    form.reset();
    closeModal('publish-modal');
    showToast('笔记已保存到后端数据库');
    state.category = 'all';
    state.keyword = '';
    $('search-input').value = '';
    syncCategoryUI();
    await loadArticles();
  } catch (error) {
    errorEl.innerText = error.message;
    errorEl.classList.remove('hidden');
  } finally {
    submitBtn.disabled = false;
    submitBtn.innerText = '立即发布';
  }
}

/* ------------------------------ 指标词典 & 计算器 ------------------------------ */

function renderGlossary(activeIndex = 0) {
  $('glossary-tabs').innerHTML = GLOSSARY.map(
    (item, index) => `
      <button data-glossary="${index}" class="text-xs px-2.5 py-1 rounded ${
        index === activeIndex
          ? 'bg-indigo-600 text-white font-medium'
          : 'bg-slate-950 text-slate-400 border border-slate-800 hover:text-slate-200'
      }">${item.key}</button>`,
  ).join('');

  const current = GLOSSARY[activeIndex];
  $('glossary-content').innerHTML = `
    <div class="font-bold text-indigo-300 mb-1">${current.title}</div>
    <div>${current.desc}</div>`;
}

function calculateCompound() {
  const principal = parseFloat($('calc-principal').value) || 0;
  const rate = (parseFloat($('calc-rate').value) || 0) / 100;
  const years = parseFloat($('calc-years').value) || 0;
  const total = principal * Math.pow(1 + rate, years);
  const profit = total - principal;

  $('calc-result').classList.remove('hidden');
  $('calc-total').innerText = total.toLocaleString('zh-CN', { maximumFractionDigits: 0 });
  $('calc-profit').innerText = `净收益：+${profit.toLocaleString('zh-CN', { maximumFractionDigits: 0 })} (${((profit / (principal || 1)) * 100).toFixed(1)}%)`;
}

/* ------------------------------ 初始化 ------------------------------ */

function bindEvents() {
  document
    .querySelectorAll('.nav-btn, .cat-chip')
    .forEach((btn) => btn.addEventListener('click', () => switchCategory(btn.dataset.cat)));

  $('kb-topics').addEventListener('click', (event) => {
    const btn = event.target.closest('[data-kb]');
    if (btn) switchCategory(btn.dataset.kb);
  });

  $('stock-selector').addEventListener('click', (event) => {
    const btn = event.target.closest('.stock-btn');
    if (btn) switchStock(btn.dataset.code);
  });

  $('index-grid').addEventListener('click', (event) => {
    const card = event.target.closest('.index-card');
    if (!card) return;
    switchStock(card.dataset.code);
    $('kline-chart').scrollIntoView({ behavior: 'smooth', block: 'center' });
  });

  $('period-tabs').addEventListener('click', (event) => {
    const btn = event.target.closest('[data-period]');
    if (btn) switchPeriod(btn.dataset.period);
  });

  $('ma-tabs').addEventListener('click', (event) => {
    const btn = event.target.closest('[data-ma]');
    if (btn) toggleMa(Number(btn.dataset.ma));
  });

  // 板块榜可点击：展开该板块的成分股实时行情
  ['sector-industry', 'sector-concept'].forEach((id) => {
    $(id).addEventListener('click', (event) => {
      const row = event.target.closest('[data-sector]');
      if (!row || !row.dataset.sector) return;
      const name = row.querySelector('.sector-name')?.textContent || '板块';
      loadSectorStocks(row.dataset.sector, name.trim());
    });
  });

  $('sector-detail-close').addEventListener('click', () => $('sector-detail').classList.add('hidden'));

  $('sector-detail-list').addEventListener('click', (event) => {
    const btn = event.target.closest('.stock-row');
    if (btn) focusStock(btn.dataset.stock);
  });

  $('stock-list').addEventListener('click', (event) => {
    const btn = event.target.closest('.stock-row');
    if (btn) focusStock(btn.dataset.stock);
  });

  $('stock-search').addEventListener('input', (event) => {
    const keyword = event.target.value;
    clearTimeout(state.stockTimer);
    state.stockTimer = setTimeout(() => {
      state.stockKeyword = keyword.trim();
      loadStockList(1);
    }, SEARCH_DEBOUNCE_MS);
  });

  $('stock-prev').addEventListener('click', () => {
    if (state.stockPage <= 1) return;
    loadStockList(state.stockPage - 1);
  });

  $('stock-next').addEventListener('click', () => loadStockList(state.stockPage + 1));

  // K 线台标的搜索：输入即搜，点击或回车切换
  $('kline-search').addEventListener('input', (event) => {
    const keyword = event.target.value.trim();
    clearTimeout(state.klineTimer);
    if (!keyword) {
      $('kline-suggest').classList.add('hidden');
      return;
    }
    state.klineTimer = setTimeout(() => searchKlineStocks(keyword), SEARCH_DEBOUNCE_MS);
  });

  $('kline-search').addEventListener('keydown', (event) => {
    if (event.key === 'Escape') {
      $('kline-suggest').classList.add('hidden');
      return;
    }
    if (event.key !== 'Enter') return;
    const first = $('kline-suggest').querySelector('[data-code]');
    if (!first) return;
    switchStock(first.dataset.code);
    $('kline-suggest').classList.add('hidden');
    $('kline-search').blur();
  });

  $('kline-suggest').addEventListener('click', (event) => {
    const btn = event.target.closest('[data-code]');
    if (!btn) return;
    switchStock(btn.dataset.code);
    $('kline-suggest').classList.add('hidden');
    $('kline-search').blur();
  });

  document.addEventListener('click', (event) => {
    if (event.target.closest('#kline-search') || event.target.closest('#kline-suggest')) return;
    $('kline-suggest').classList.add('hidden');
  });

  // 股票算命：搜索联想 + 排盘
  $('fortune-search').addEventListener('input', (event) => {
    const keyword = event.target.value.trim();
    clearTimeout(state.fortuneTimer);
    if (!keyword) {
      $('fortune-suggest').classList.add('hidden');
      return;
    }
    state.fortuneTimer = setTimeout(() => searchFortuneStocks(keyword), SEARCH_DEBOUNCE_MS);
  });

  $('fortune-suggest').addEventListener('click', (event) => {
    const btn = event.target.closest('[data-code]');
    if (btn) loadFortune(btn.dataset.code);
  });

  // 量化回测：回测标的搜索（A股 + 美股）、模板填充、运行
  $('quant-stock').addEventListener('input', (event) => {
    const keyword = event.target.value.trim();
    clearTimeout(state.quantTimer);
    // 输入被清空或仍是“名称 · 代码”格式时，不触发搜索
    if (!keyword || /·/.test(keyword)) {
      $('quant-suggest').classList.add('hidden');
      return;
    }
    state.quantTimer = setTimeout(() => searchQuantStocks(keyword), SEARCH_DEBOUNCE_MS);
  });

  $('quant-stock').addEventListener('keydown', (event) => {
    if (event.key === 'Escape') {
      $('quant-suggest').classList.add('hidden');
      return;
    }
    if (event.key !== 'Enter') return;
    const first = $('quant-suggest').querySelector('[data-code]');
    if (!first) return;
    selectQuantStock(first.dataset.code, first.dataset.name);
  });

  $('quant-stock').addEventListener('blur', () => {
    setTimeout(() => $('quant-suggest').classList.add('hidden'), 150);
  });

  $('quant-suggest').addEventListener('click', (event) => {
    const btn = event.target.closest('[data-code]');
    if (btn) selectQuantStock(btn.dataset.code, btn.dataset.name);
  });

  $('quant-examples')?.addEventListener('click', (event) => {
    const btn = event.target.closest('[data-example]');
    if (!btn) return;
    $('quant-text').value = btn.dataset.example;
    $('quant-text').focus();
  });

  $('quant-templates').addEventListener('click', (event) => {
    const btn = event.target.closest('[data-template]');
    if (!btn) return;
    $('quant-text').value = btn.dataset.template;
    $('quant-text').focus();
  });

  $('quant-ranges').addEventListener('click', (event) => {
    const btn = event.target.closest('[data-range]');
    if (btn) applyQuantRange(Number(btn.dataset.range));
  });

  $('quant-run').addEventListener('click', runQuant);

  // 美股板块：点击筛选 / 点击个股切换 K 线
  $('us-sectors').addEventListener('click', (event) => {
    const btn = event.target.closest('[data-us-sector]');
    if (!btn) return;
    const name = btn.dataset.usSector;
    state.usActiveSector = state.usActiveSector === name ? '' : name;
    if (state.usPayload) renderUsOverview(state.usPayload);
  });

  $('us-stocks').addEventListener('click', (event) => {
    const btn = event.target.closest('[data-stock]');
    if (btn) focusStock(btn.dataset.stock);
  });

  $('search-input').addEventListener('input', (event) => {
    const keyword = event.target.value;
    clearTimeout(state.searchTimer);
    state.searchTimer = setTimeout(() => {
      state.keyword = keyword.trim();
      loadArticles();
    }, SEARCH_DEBOUNCE_MS);
  });

  $('article-list').addEventListener('click', (event) => {
    const card = event.target.closest('[data-article-id]');
    if (card) openArticleModal(Number(card.dataset.articleId));
  });

  $('glossary-tabs').addEventListener('click', (event) => {
    const btn = event.target.closest('[data-glossary]');
    if (btn) renderGlossary(Number(btn.dataset.glossary));
  });

  $('brand-logo').addEventListener('click', () => switchCategory('all'));
  $('btn-publish').addEventListener('click', () => openModal('publish-modal'));
  $('publish-form').addEventListener('submit', submitNewArticle);
  $('color-mode-btn').addEventListener('click', toggleColorMode);
  $('calc-btn').addEventListener('click', calculateCompound);

  document.querySelectorAll('[data-close]').forEach((btn) => {
    btn.addEventListener('click', () => closeModal(btn.dataset.close));
  });

  $('retry-btn').addEventListener('click', () => {
    refreshMarket(true);
    loadKline(state.stock);
    loadIndexGrid();
    loadSectors();
    loadStockList(state.stockPage);
    loadArticles();
  });

  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') {
      closeModal('article-modal');
      closeModal('publish-modal');
    }
  });

  document.addEventListener('visibilitychange', () => {
    if (document.hidden) return;
    refreshMarket(true);
    loadSectors();
    loadStockList(state.stockPage);
    loadUsOverview();
  });
}

function init() {
  bindEvents();
  renderGlossary(0);
  renderPeriodTabs();
  renderMaTabs();
  syncCategoryUI();
  applyViewMode();
  loadQuantTemplates();
  refreshMarket(true);
  loadKline(state.stock);
  loadSectors();
  loadStockList(1);
  loadArticles();

  setInterval(refreshMarket, QUOTE_REFRESH_MS); // 指数 / 个股快照 10 秒
  setInterval(() => {
    const section = $('section-kline');
    if (!document.hidden && section && !section.classList.contains('hidden')) loadKline(state.stock);
  }, KLINE_REFRESH_MS);
  setInterval(loadIndexGrid, KLINE_REFRESH_MS); // 指数迷你走势 60 秒
  setInterval(loadSectors, SECTOR_REFRESH_MS); // 板块热点 10 秒
  setInterval(() => {
    // 全市场列表仅在可见且处于 A股视图时刷新
    const section = $('section-market');
    if (!document.hidden && section && !section.classList.contains('hidden')) {
      loadStockList(state.stockPage);
    }
  }, STOCK_REFRESH_MS);
  setInterval(loadUsOverview, STOCK_REFRESH_MS); // 美股板块 10 秒
}

init();
