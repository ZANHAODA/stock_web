/**
 * 接口层：统一封装对后端的 HTTP 调用，页面其他模块不直接使用 fetch。
 */

// 页面由后端托管时（含域名 / 反向代理 / Cloudflare 隧道等任意端口）一律走同源请求；
// 只有用 file:// 直接打开本地 HTML 时才回退到本机后端，便于前端独立调试。
const DEFAULT_API_BASE =
  location.protocol === 'file:' ? 'http://127.0.0.1:8000' : '';

export const API_BASE = localStorage.getItem('zhitou.apiBase') || DEFAULT_API_BASE;

async function request(path, options = {}) {
  let response;
  try {
    response = await fetch(API_BASE + path, {
      headers: { 'Content-Type': 'application/json' },
      ...options,
    });
  } catch (error) {
    throw new Error('后端服务未启动或网络不可达');
  }

  const payload = await response.json().catch(() => null);
  if (!response.ok) {
    throw new Error(payload?.detail || `请求失败（HTTP ${response.status}）`);
  }
  return payload;
}

export const api = {
  health: () => request('/api/health'),

  // 行情
  watchlist: () => request('/api/market/watchlist'),
  indices: () => request('/api/market/indices'),
  quotes: (codes) => request(`/api/market/quotes?codes=${encodeURIComponent(codes.join(','))}`),
  kline: (code, limit = 120, period = 'day') =>
    request(
      `/api/market/kline?code=${encodeURIComponent(code)}&limit=${limit}&period=${period}`,
    ),
  klines: (codes, limit = 60) =>
    request(`/api/market/klines?codes=${encodeURIComponent(codes.join(','))}&limit=${limit}`),
  sectors: (kind = 'industry', limit = 10) =>
    request(`/api/market/sectors?kind=${kind}&limit=${limit}`),
  sectorStocks: (code, limit = 20) =>
    request(`/api/market/sector/stocks?code=${encodeURIComponent(code)}&limit=${limit}`),
  stocks: ({ page = 1, size = 20, keyword = '' } = {}) =>
    request(
      `/api/market/stocks?page=${page}&size=${size}&keyword=${encodeURIComponent(keyword)}`,
    ),
  fortune: (code) => request(`/api/fortune?code=${encodeURIComponent(code)}`),
  quant: ({ code, text, capital = 100000, bars = 600, start = '', end = '' }) =>
    request(
      `/api/quant/backtest?code=${encodeURIComponent(code)}&text=${encodeURIComponent(text)}&capital=${capital}&bars=${bars}&start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}`,
    ),
  quantTemplates: () => request('/api/quant/templates'),
  usOverview: () => request('/api/market/us'),
  search: (keyword, limit = 10, market = 'all') =>
    request(`/api/market/search?keyword=${encodeURIComponent(keyword)}&limit=${limit}&market=${market}`),

  // 研报 / 笔记
  articles: ({ category = 'all', keyword = '' } = {}) =>
    request(`/api/articles?category=${encodeURIComponent(category)}&keyword=${encodeURIComponent(keyword)}`),
  article: (id) => request(`/api/articles/${id}`),
  createArticle: (data) =>
    request('/api/articles', { method: 'POST', body: JSON.stringify(data) }),
  deleteArticle: (id) => request(`/api/articles/${id}`, { method: 'DELETE' }),
  toggleFavorite: (id) => request(`/api/articles/${id}/favorite`, { method: 'POST' }),
};
