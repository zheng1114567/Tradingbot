// src/advanced_trading_agent/web/static/api.js
// 统一 HTTP 层 — 所有 /api/v1/* 请求从这里走:
//   1. 解包后端全局信封 {ok, data|error, meta} (envelope_middleware)
//   2. 自动注入客户端 LLM 配置 (X-LLM-Provider / X-LLM-Model / X-LLM-API-Key)
//      — api key 只存浏览器 localStorage, 按请求下发, 服务端不落盘
//   3. 统一错误类型 ApiError (含 HTTP 状态与原始 payload)

const LLM_STORAGE_KEY = 'qiandun-llm-settings';

function _storage() {
  try {
    return typeof localStorage !== 'undefined' ? localStorage : null;
  } catch (_) {
    return null;
  }
}

/**
 * Read the client-side LLM settings (provider / model / apiKey / baseUrl).
 * Returns {} when nothing is saved or storage is unavailable.
 */
export function getLlmSettings() {
  const store = _storage();
  if (!store) return {};
  try {
    const raw = store.getItem(LLM_STORAGE_KEY);
    const parsed = raw ? JSON.parse(raw) : null;
    return parsed && typeof parsed === 'object' ? parsed : {};
  } catch (_) {
    return {};
  }
}

/** Persist client-side LLM settings. Silently ignores storage failures. */
export function saveLlmSettings(settings) {
  const store = _storage();
  if (!store) return;
  try {
    store.setItem(LLM_STORAGE_KEY, JSON.stringify(settings || {}));
  } catch (_) {
    /* quota / privacy mode — ignore */
  }
}

/** Remove client-side LLM settings (revert to server config). */
export function clearLlmSettings() {
  const store = _storage();
  if (!store) return;
  try {
    store.removeItem(LLM_STORAGE_KEY);
  } catch (_) {
    /* ignore */
  }
}

/**
 * Build the X-LLM-* headers for the roundtable endpoints from saved settings.
 * Backend contract (web/console.py): keys travel per-request via headers and
 * are NEVER written to os.environ on the server.
 */
export function llmHeaders() {
  const cfg = getLlmSettings();
  const headers = {};
  // 2026-08-09: provider/model 仅在配套 apiKey 存在时才发送 — 防 localStorage
  // 残留的旧 provider (如 deepseek) 在无 key 时覆盖后端默认 qwen, 造成
  // "设置面板显示 DeepSeek 但实际连接千问" 的不一致。
  if (cfg.provider && cfg.apiKey) headers['X-LLM-Provider'] = String(cfg.provider);
  if (cfg.model && cfg.apiKey) headers['X-LLM-Model'] = String(cfg.model);
  if (cfg.apiKey) headers['X-LLM-API-Key'] = String(cfg.apiKey);
  // ADR-0026 双模型: data 槽 = 数据准备/工具模型 (thinking 模型不支持
  // tool_choice 时由 DataPrep 优先使用)。
  if (cfg.dataProvider) headers['X-LLM-Data-Provider'] = String(cfg.dataProvider);
  if (cfg.dataModel) headers['X-LLM-Data-Model'] = String(cfg.dataModel);
  return headers;
}

/** Error thrown by apiFetch / unwrapEnvelope with status + raw payload. */
export class ApiError extends Error {
  constructor(message, status = 0, payload = null) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.payload = payload;
  }
}

/**
 * Unwrap the {ok, data|error, meta} envelope. Passes through anything that
 * is not enveloped (e.g. /readyz, which skips the middleware).
 * Throws ApiError when ok === false.
 */
export function unwrapEnvelope(json) {
  if (
    json &&
    typeof json === 'object' &&
    !Array.isArray(json) &&
    'ok' in json &&
    ('data' in json || 'error' in json)
  ) {
    if (json.ok === false) {
      const err = (json.error && typeof json.error === 'object' ? json.error : {}) || {};
      throw new ApiError(err.message || '请求失败', 0, json);
    }
    return json.data;
  }
  return json;
}

/**
 * fetch() with JSON ergonomics + envelope unwrapping + LLM headers.
 *
 * - Plain-object bodies are JSON-serialized and Content-Type set.
 * - Non-2xx responses throw ApiError (message taken from envelope error).
 * - Successful JSON responses are unwrapped to their inner `data`.
 *
 * @param {string} url
 * @param {RequestInit & { body?: any }} [options]
 * @returns {Promise<any>} unwrapped data (null for 204 / non-JSON)
 */
export async function apiFetch(url, options = {}) {
  const opts = { ...options };
  const headers = { ...llmHeaders(), ...(opts.headers || {}) };

  if (
    opts.body != null &&
    typeof opts.body === 'object' &&
    !(typeof FormData !== 'undefined' && opts.body instanceof FormData)
  ) {
    opts.body = JSON.stringify(opts.body);
    const hasContentType = Object.keys(headers).some(
      (k) => k.toLowerCase() === 'content-type'
    );
    if (!hasContentType) headers['Content-Type'] = 'application/json';
  }
  opts.headers = headers;

  const resp = await fetch(url, opts);
  const ctype = (resp.headers.get('content-type') || '').toLowerCase();
  let json = null;
  if (ctype.includes('application/json')) {
    try {
      json = await resp.json();
    } catch (_) {
      json = null;
    }
  }
  if (!resp.ok) {
    const msg =
      (json && json.error && json.error.message) ||
      (json && typeof json === 'object' && json.message) ||
      `HTTP ${resp.status}`;
    throw new ApiError(msg, resp.status, json);
  }
  return unwrapEnvelope(json);
}
