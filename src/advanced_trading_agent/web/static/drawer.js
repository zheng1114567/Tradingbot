// src/advanced_trading_agent/web/static/drawer.js
// Right-side drawer — only 2 tabs: LLM API Key + 数据采集.

import { getLlmSettings, saveLlmSettings, clearLlmSettings } from './api.js';

// 2026-08-08: provider 列表按 id 首字母排序 (an/anthropic, de/deepseek, gl/glm, ...).
// 之前顺序硬编码 (minimax/openai/anthropic/...) 跟"按字母选"的习惯不一致。
const PROVIDERS = [
  { id: 'anthropic', name: 'Anthropic', meta: 'Claude',  bg: '#d97757' },
  { id: 'deepseek',  name: 'DeepSeek',  meta: 'R1',      bg: '#4d6bfe' },
  { id: 'glm',       name: '智谱 GLM',  meta: 'glm-4',   bg: '#e04f16' },
  { id: 'kimi',      name: 'Kimi',      meta: 'moonshot', bg: '#1a1a2e' },
  { id: 'minimax',   name: 'MiniMax',   meta: 'M3', bg: 'linear-gradient(135deg,#ff6b35,#f7931e)' },
  { id: 'openai',    name: 'OpenAI',    meta: 'GPT-4o',  bg: '#10a37f' },
  { id: 'qwen',      name: '通义千问',  meta: 'qwen-plus', bg: '#6236ff' },
];

export function renderProviderChip({ id, name, meta, active }) {
  const p = PROVIDERS.find(x => x.id === id) || { bg: '#9c8e7c' };
  const cls = active ? 'provider-chip active' : 'provider-chip';
  return `
    <div class="${cls}" data-provider="${id}">
      <span class="logo" style="background:${p.bg}">${name[0]}</span>
      <span>${name}</span>
      <span class="meta">${meta || ''}</span>
      ${active ? '<span class="check">✓</span>' : ''}
    </div>`;
}

export function renderApiKeySection({ providers = [], apiKey, model, dataModel = '' }) {
  const saved = getLlmSettings();
  // 本地已保存配置优先高亮; 否则用服务端 active provider
  const activeId = saved.provider || (providers.find(p => p.active) || {}).id || '';
  // 2026-08-08: 字母排序 provider (后端给的服务商列表 + 内置 fallback),合并去重。
  const providerMap = new Map(PROVIDERS.map(p => [p.id, p]));
  for (const p of providers) {
    if (!providerMap.has(p.id)) providerMap.set(p.id, p);
  }
  const sortedProviders = Array.from(providerMap.values())
    .sort((a, b) => String(a.id).localeCompare(String(b.id)));
  const chipsHtml = sortedProviders
    .map(p => renderProviderChip({ ...p, active: p.id === activeId }))
    .join('');
  const overridden = Boolean(saved.provider || saved.apiKey || saved.model);
  return `
    <div class="card">
      <div class="card-title">
        <span>PROVIDER 选择</span>
        <span class="${overridden ? 'status-warn' : 'status-ok'}" id="llmStatusBadge">${overridden ? '本地覆盖已启用' : '服务端配置'}</span>
      </div>
      <div class="provider-grid">${chipsHtml}</div>
    </div>
    <div class="card">
      <div class="card-title">API Key <span class="card-hint">仅存本浏览器，随请求下发，服务端不落盘</span></div>
      <div class="field-icon-wrap" style="margin-bottom:8px">
        <span class="field-icon">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 2l-2 2m-7.61 7.61a5.5 5.5 0 1 1-7.778 7.778 5.5 5.5 0 0 1 7.777-7.777zm0 0L15.5 7.5m0 0l3 3M15 8l3 3"/></svg>
        </span>
        <input class="field-input with-icon" id="llmApiKeyInput" type="password" autocomplete="off"
          placeholder="${apiKey ? `服务端已配置 (${apiKey})` : '粘贴 API Key…'}" value="" />
      </div>
      <div class="field-row" style="margin-bottom:8px">
        <input class="field-input" id="llmModelInput" placeholder="分析模型 (圆桌/思考)，默认 ${model || '服务端配置'}" value="" />
      </div>
      <div class="field-row" style="margin-bottom:8px">
        <input class="field-input" id="dataModelInput" placeholder="数据模型 (工具调用/非思考)，默认 ${dataModel || model || '服务端配置'}" value="" />
        <div class="card-hint">思考模型不支持工具调用时，DataPrep 自动改用此模型执行数据准备</div>
      </div>
      <div class="field-row llm-save-row">
        <button class="llm-save-btn" id="llmSaveBtn" type="button">保存配置</button>
        <button class="llm-reset-btn" id="llmResetBtn" type="button" ${overridden ? '' : 'disabled'}>恢复服务端配置</button>
      </div>
      <div id="llmSaveResult" class="llm-save-result" hidden></div>
      <button class="test-btn" id="testConnectionBtn" type="button">
        <span class="test-btn-icon" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M22 12h-4l-3 9L9 3l-3 9H2"/></svg>
        </span>
        <span class="test-btn-label">测试连接</span>
      </button>
      <div id="testConnectionResult"></div>
    </div>`;
}

export function openDrawerAndSelectTab(tab) {
  // 打开控制台并切到指定 tab (data/system/memory/llm)
  openDrawer();
  const tabs = document.querySelectorAll('.drawer-tab');
  tabs.forEach((t) => {
    if (t.dataset.tab === tab) t.click();
  });
}

export function openDrawer() {
  const d = document.getElementById('drawer');
  const scrim = document.getElementById('drawerScrim');
  if (d) { d.removeAttribute('hidden'); d.classList.add('is-open'); d.setAttribute('aria-hidden', 'false'); }
  if (scrim) { scrim.removeAttribute('hidden'); scrim.classList.add('is-open'); }
}

export function closeDrawer() {
  const d = document.getElementById('drawer');
  const scrim = document.getElementById('drawerScrim');
  if (d) { d.classList.remove('is-open'); d.setAttribute('hidden', ''); d.setAttribute('aria-hidden', 'true'); }
  if (scrim) { scrim.classList.remove('is-open'); scrim.setAttribute('hidden', ''); }
}

export function initDrawer(onTabSwitch) {
  const toggle = document.getElementById('drawerToggle');
  const close = document.getElementById('drawerClose');
  const scrim = document.getElementById('drawerScrim');
  if (toggle) {
    toggle.addEventListener('click', () => {
      openDrawer();
      // 首次打开: 触发当前 active tab 的内容加载 (否则 pane 永远"加载中")
      if (onTabSwitch) {
        const activeTab = document.querySelector('.drawer-tab.is-active');
        if (activeTab && activeTab.dataset.tab) onTabSwitch(activeTab.dataset.tab);
      }
    });
  }
  if (close) close.addEventListener('click', closeDrawer);
  if (scrim) scrim.addEventListener('click', closeDrawer);
  document.querySelectorAll('.drawer-tab').forEach(tab => {
    tab.addEventListener('click', () => {
      const target = tab.dataset.tab;
      document.querySelectorAll('.drawer-tab').forEach(t => t.classList.toggle('is-active', t === tab));
      document.querySelectorAll('.drawer-pane').forEach(p => p.classList.toggle('is-active', p.dataset.pane === target));
      if (onTabSwitch) onTabSwitch(target);
    });
  });
}

/**
 * Bind interactive elements inside the LLM pane after it has been rendered.
 * - Provider chip selection → 写入本地配置 (与保存按钮联动)
 * - 保存/恢复按钮 → localStorage 持久化, api.js 随请求注入 X-LLM-* 头
 * - Test connection button → calls /readyz to verify LLM config
 */
export function bindLlmPane() {
  const llmPane = document.getElementById('llmPane');
  if (!llmPane) return;

  const saved = getLlmSettings();
  const keyInput = llmPane.querySelector('#llmApiKeyInput');
  const modelInput = llmPane.querySelector('#llmModelInput');
  const saveBtn = llmPane.querySelector('#llmSaveBtn');
  const resetBtn = llmPane.querySelector('#llmResetBtn');
  const saveResult = llmPane.querySelector('#llmSaveResult');
  const badge = llmPane.querySelector('#llmStatusBadge');

  // 回填已保存的非敏感字段 (api key 不回显, 避免明文驻留 DOM)
  if (modelInput && saved.model) modelInput.value = saved.model;
  const dataModelInput = llmPane.querySelector('#dataModelInput');
  if (dataModelInput && saved.dataModel) dataModelInput.value = saved.dataModel;

  function refreshBadge() {
    const cfg = getLlmSettings();
    const overridden = Boolean(cfg.provider || cfg.apiKey || cfg.model || cfg.dataModel);
    if (badge) {
      badge.textContent = overridden ? '本地覆盖已启用' : '服务端配置';
      badge.className = overridden ? 'status-warn' : 'status-ok';
    }
    if (resetBtn) resetBtn.disabled = !overridden;
  }

  function flashSaveResult(text, ok = true) {
    if (!saveResult) return;
    saveResult.textContent = text;
    saveResult.className = `llm-save-result ${ok ? 'ok' : 'error'}`;
    saveResult.removeAttribute('hidden');
    clearTimeout(flashSaveResult._t);
    flashSaveResult._t = setTimeout(() => saveResult.setAttribute('hidden', ''), 4000);
  }

  // Provider chip selection → 记住选中的 provider (保存时落盘)
  let selectedProvider = saved.provider || '';
  llmPane.querySelectorAll('.provider-chip').forEach(chip => {
    chip.addEventListener('click', () => {
      llmPane.querySelectorAll('.provider-chip').forEach(c => c.classList.remove('active'));
      chip.classList.add('active');
      selectedProvider = chip.dataset.provider || '';
      const name = chip.querySelector('span:nth-child(2)')?.textContent || '';
      flashSaveResult(`已选择 ${name} — 点“保存配置”生效`);
    });
  });

  // 保存 → localStorage (api.js 下次请求自动注入 X-LLM-* 头)
  if (saveBtn) {
    saveBtn.addEventListener('click', () => {
      const cfg = {};
      if (selectedProvider) cfg.provider = selectedProvider;
      if (keyInput && keyInput.value.trim()) cfg.apiKey = keyInput.value.trim();
      if (modelInput && modelInput.value.trim()) cfg.model = modelInput.value.trim();
      if (dataModelInput && dataModelInput.value.trim()) cfg.dataModel = dataModelInput.value.trim();
      if (!cfg.provider && !cfg.apiKey && !cfg.model && !cfg.dataModel) {
        flashSaveResult('没有可保存的内容 — 请选择 provider 或填写 Key/模型', false);
        return;
      }
      if (cfg.apiKey && !cfg.provider) {
        flashSaveResult('填写 API Key 时需同时选择 provider', false);
        return;
      }
      saveLlmSettings(cfg);
      if (keyInput) keyInput.value = '';
      refreshBadge();
      flashSaveResult('✓ 已保存 — 后续圆桌请求将使用该配置');
    });
  }

  // 恢复服务端配置
  if (resetBtn) {
    resetBtn.addEventListener('click', () => {
      clearLlmSettings();
      selectedProvider = '';
      if (keyInput) keyInput.value = '';
      if (modelInput) modelInput.value = '';
      llmPane.querySelectorAll('.provider-chip').forEach(c => c.classList.remove('active'));
      refreshBadge();
      flashSaveResult('已恢复为服务端配置');
    });
  }

  refreshBadge();

  // Test connection button
  // 2026-08-08: 之前 button.innerHTML = '...' 替换会清掉 SVG + 重新插入,
  // 但 SVG 在 button 里可能吞 click (尤其 pointer-events 处理差异)。
  // 修: 把 SVG 包在 span.test-btn-icon 里 (span 默认不挡 click),
  // 用 span.test-btn-label 改文案, button 自身 type="button" 防 form submit。
  const testBtn = document.getElementById('testConnectionBtn');
  const resultEl = document.getElementById('testConnectionResult');
  if (!testBtn || !resultEl) return;

  const testLabel = testBtn.querySelector('.test-btn-label');

  testBtn.addEventListener('click', async (e) => {
    // 防 SVG 拦截: 如果 event.target 是 svg/path, 强制走 button handler
    e.stopPropagation();
    testBtn.classList.add('testing');
    if (testLabel) testLabel.textContent = '测试中…';
    resultEl.className = 'test-result';
    resultEl.textContent = '';

    try {
      const resp = await fetch('/readyz');
      const json = await resp.json();
      if (json.ok) {
        resultEl.className = 'test-result ok';
        resultEl.textContent = '✓ 连接正常, LLM 配置有效';
      } else {
        const failed = Object.entries(json.checks || {})
          .filter(([, v]) => !v.ok)
          .map(([k, v]) => `${k}: ${v.detail || 'failed'}`)
          .join('; ');
        resultEl.className = 'test-result error';
        resultEl.textContent = `✕ 连接异常: ${failed || '未知错误'}`;
      }
    } catch (e) {
      resultEl.className = 'test-result error';
      resultEl.textContent = `✕ 网络错误: ${e.message}`;
    } finally {
      testBtn.classList.remove('testing');
      if (testLabel) testLabel.textContent = '测试连接';
    }
  });
}
