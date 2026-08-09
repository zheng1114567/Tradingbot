// src/advanced_trading_agent/web/static/drawer.js
// Left-side drawer — LLM API Key + 数据采集 + 系统 + 记忆.
// 2026-08-08 v7.1: 重写 LLM pane
//   - 去掉 data model (双模型槽), 只留一个分析模型
//   - 模型改成 3 选 1 + 自定义 (provider 切换时刷新选项)
//   - 加提醒: 不要选 thinking 模型 (不支持工具调用)
//   - 测试连接 → POST /api/v1/system/llm-test (真打 LLM ping)
//   - 保存配置 → POST /api/v1/system/llm-config (后端 audit + 校验)

import { getLlmSettings, saveLlmSettings, clearLlmSettings } from './api.js';

// 每个 provider 暴露 3 个推荐模型 + 1 个 "自定义" 入口
// thinking 模型 (deepseek-reasoner / qwen3-thinking) 故意不放 — 不支持工具调用,
// DataPrep 阶段会失败. 用户在自定义里手填我们也不拦 (提示文案已写清).
const PROVIDER_MODELS = {
  minimax: ['MiniMax-M3', 'MiniMax-M2.7', 'MiniMax-M2'],
  openai:  ['gpt-4o', 'gpt-4o-mini', 'gpt-4-turbo'],
  anthropic:['claude-3-5-sonnet-20241022', 'claude-3-5-haiku-20241022', 'claude-3-opus-20240229'],
  deepseek:['deepseek-chat', 'deepseek-coder', 'deepseek-v3'],
  qwen:    ['qwen-plus', 'qwen-turbo', 'qwen-max'],
  kimi:    ['moonshot-v1-auto', 'moonshot-v1-32k', 'moonshot-v1-128k'],
  glm:     ['glm-4-plus', 'glm-4-flash', 'glm-4-air'],
};

const PROVIDER_META = {
  anthropic: { name: 'Anthropic', bg: '#d97757' },
  deepseek:  { name: 'DeepSeek',  bg: '#4d6bfe' },
  glm:       { name: '智谱 GLM',  bg: '#e04f16' },
  kimi:      { name: 'Kimi',      bg: '#1a1a2e' },
  minimax:   { name: 'MiniMax',   bg: 'linear-gradient(135deg,#ff6b35,#f7931e)' },
  openai:    { name: 'OpenAI',    bg: '#10a37f' },
  qwen:      { name: '通义千问',  bg: '#6236ff' },
};

// 按 id 字母排序输出 (an / de / gl / ki / mi / op / qw)
const PROVIDER_IDS = Object.keys(PROVIDER_META).sort();

function _getModelOptions(providerId) {
  return PROVIDER_MODELS[providerId] || [];
}

export function renderProviderChip({ id, active, defaultModel, name, meta, apiKeyMasked, apiKeyEnv }) {
  const fallback = PROVIDER_META[id] || { name: id };
  const displayName = name || fallback.name;
  const shownMeta = meta ?? defaultModel ?? '';
  return `
    <div class="provider-chip ${active ? 'active' : ''}" data-provider="${id}" data-default-model="${escapeAttr(shownMeta)}"
         data-api-key-masked="${escapeAttr(apiKeyMasked)}" data-api-key-env="${escapeAttr(apiKeyEnv)}"
         title="${escapeAttr(shownMeta ? `默认模型 ${shownMeta}` : id)}">
      <span class="logo" aria-hidden="true">${escapeAttr(String(displayName)[0])}</span>
      <span class="provider-name">${escapeAttr(displayName)}</span>
      ${active ? '<span class="check" aria-hidden="true">✓</span>' : ''}
    </div>`;
}

function escapeAttr(s) {
  return String(s || '').replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;');
}

/** 输入框 placeholder: 有 mask → 服务端已配置 (mask); 无 → 粘贴 API Key…（服务端未配置 env） */
export function apiKeyPlaceholder(apiKeyMasked, apiKeyEnv) {
  if (apiKeyMasked) return `服务端已配置 (${apiKeyMasked})`;
  return apiKeyEnv ? `粘贴 API Key…（服务端未配置 ${apiKeyEnv}）` : '粘贴 API Key…';
}

export function renderApiKeySection({ providers = [], apiKey, model }) {
  const saved = getLlmSettings();
  // 优先级: 后端 active provider (默认 qwen) > 本地已保存 > qwen。
  // 2026-08-09: 旧逻辑 localStorage 优先导致残留的 deepseek 覆盖默认显示,
  // 出现"设置面板 DeepSeek / 实际连接千问"不一致 — 改为服务端配置优先。
  const serverActive = ((providers.find(p => p.active) || {}).id || 'qwen').toLowerCase();
  const activeId = (serverActive || saved.provider || 'qwen').toLowerCase();
  // 后端给的 provider 列表 (合并本地 PROVIDER_META, 字母排序)
  const backendById = Object.fromEntries((providers || []).map(p => [p.id.toLowerCase(), p]));
  const chipIds = Array.from(new Set([...PROVIDER_IDS, ...Object.keys(backendById)]));
  const sortedChips = chipIds
    .sort()
    .map(id => {
      const bp = backendById[id] || {};
      return {
        id,
        defaultModel: bp.default_model || (PROVIDER_MODELS[id] && PROVIDER_MODELS[id][0]) || '',
        // per-provider mask: 每个 chip 携带自己的服务端配置状态
        apiKeyMasked: bp.api_key_masked || '',
        apiKeyEnv: bp.api_key_env || '',
      };
    });
  const chipsHtml = sortedChips
    .map(p => renderProviderChip({
      id: p.id,
      defaultModel: p.defaultModel,
      active: p.id === activeId,
      apiKeyMasked: p.apiKeyMasked,
      apiKeyEnv: p.apiKeyEnv,
    }))
    .join('');
  const modelOpts = _getModelOptions(activeId);
  const overridden = Boolean(saved.provider || saved.apiKey || saved.model);
  // 当前生效的 model: 本地保存 > 后端默认 > 第一选项
  const currentModel = saved.model || model || modelOpts[0] || '';
  const isCustom = currentModel && !modelOpts.includes(currentModel);
  // 初始 placeholder 取 activeId 对应 provider 条目的 mask (遗漏 2: activeId 可能
  // 来自 localStorage 覆盖, 不等于服务端 active, 顶层 apiKey 此时是错的)。
  // 旧后端兼容: 条目无新字段且该条目即服务端 active → 回退顶层 apiKey。
  // mask 末 4 位来自真实 key, 可能含 " / < / & — 必须经 escapeAttr() 转义。
  const activeEntry = backendById[activeId] || {};
  const activeHasNewFields = Boolean(activeEntry.api_key_masked || activeEntry.api_key_env);
  const legacyActive = !activeHasNewFields && activeEntry.active === true;
  const placeholder = escapeAttr(
    apiKeyPlaceholder(
      legacyActive ? (apiKey || '') : (activeEntry.api_key_masked || ''),
      legacyActive ? '' : (activeEntry.api_key_env || '')
    )
  );

  return `
    <div class="card">
      <div class="card-title">
        <span>PROVIDER 选择</span>
        <span class="${overridden ? 'status-warn' : 'status-ok'}" id="llmStatusBadge">${overridden ? '本地覆盖已启用' : '服务端配置'}</span>
      </div>
      <div class="provider-grid" id="providerGrid">${chipsHtml}</div>
    </div>
    <div class="card">
      <div class="card-title">API Key <span class="card-hint">仅存本浏览器, 随请求下发, 服务端不落盘</span></div>
      <div class="field-icon-wrap" style="margin-bottom:8px">
        <span class="field-icon">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 2l-2 2m-7.61 7.61a5.5 5.5 0 1 1-7.778 7.778 5.5 5.5 0 0 1 7.777-7.777zm0 0L15.5 7.5m0 0l3 3M15 8l3 3"/></svg>
        </span>
        <input class="field-input with-icon" id="llmApiKeyInput" type="password" autocomplete="off"
          placeholder="${placeholder}" value="" />
      </div>
      <div class="field-row" style="margin-bottom:6px">
        <label class="field-label" for="llmModelInput">分析模型 (圆桌/数据准备共用)</label>
        <div class="model-select-row">
          <select class="field-input field-select" id="llmModelSelect" data-provider="${escapeAttr(activeId)}">
            ${modelOpts.map(m => `<option value="${escapeAttr(m)}" ${m === currentModel ? 'selected' : ''}>${escapeAttr(m)}</option>`).join('')}
            <option value="__custom__" ${isCustom ? 'selected' : ''}>自定义…</option>
          </select>
          <input class="field-input field-custom" id="llmModelInput" type="text"
            placeholder="自定义模型名 (例如 qwen3-235b)"
            value="${isCustom ? escapeAttr(currentModel) : ''}"
            style="display:${isCustom ? 'inline-block' : 'none'}" />
        </div>
        <div class="field-hint warn">
          <span aria-hidden="true">⚠</span>
          <span>不要选 thinking / reasoning 模型 (如 <code>deepseek-reasoner</code>、<code>qwen3-thinking</code>) —
          它们不支持 <code>tool_choice</code>, 圆桌准备数据阶段会失败. 默认列表里已避开.</span>
        </div>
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
      <div id="testConnectionResult" class="test-result"></div>
    </div>`;
}

export function openDrawerAndSelectTab(tab) {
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
      const target = 'llm';
      document.querySelectorAll('.drawer-tab').forEach(t => t.classList.toggle('is-active', t.dataset.tab === target));
      document.querySelectorAll('.drawer-pane').forEach(p => p.classList.toggle('is-active', p.dataset.pane === target));
      if (onTabSwitch) onTabSwitch(target);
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
 * - Provider chip selection → 记住选中的 provider, 切换时刷新 model 下拉选项
 * - 模型下拉 → 3 选 1 + 自定义
 * - 保存 → localStorage + POST /api/v1/system/llm-config (后端 audit)
 * - Test → POST /api/v1/system/llm-test (真打 LLM ping)
 */
export function bindLlmPane(providers) {
  const llmPane = document.getElementById('llmPane');
  if (!llmPane) return;
  if (llmPane.dataset.bound === '1') return;
  llmPane.dataset.bound = '1';

  const saved = getLlmSettings();
  const keyInput = llmPane.querySelector('#llmApiKeyInput');
  const modelSelect = llmPane.querySelector('#llmModelSelect');
  const modelInput = llmPane.querySelector('#llmModelInput');
  const saveBtn = llmPane.querySelector('#llmSaveBtn');
  const resetBtn = llmPane.querySelector('#llmResetBtn');
  const saveResult = llmPane.querySelector('#llmSaveResult');
  const badge = llmPane.querySelector('#llmStatusBadge');

  function refreshBadge() {
    const cfg = getLlmSettings();
    const overridden = Boolean(cfg.provider || cfg.apiKey || cfg.model);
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
    flashSaveResult._t = setTimeout(() => saveResult.setAttribute('hidden', ''), 4500);
  }

  /** 根据 provider 重建 select 选项 (保留已选自定义值) */
  function rebuildModelSelect(providerId) {
    if (!modelSelect) return;
    const opts = _getModelOptions(providerId);
    const currentVal = saved.model || '';
    const currentIsCustom = currentVal && !opts.includes(currentVal);
    modelSelect.innerHTML = opts
      .map(o => `<option value="${escapeAttr(o)}" ${o === currentVal && !currentIsCustom ? 'selected' : ''}>${escapeAttr(o)}</option>`)
      .join('') + `<option value="__custom__" ${currentIsCustom ? 'selected' : ''}>自定义…</option>`;
    modelSelect.dataset.provider = providerId;
    if (modelInput) {
      modelInput.value = currentIsCustom ? currentVal : '';
      modelInput.style.display = currentIsCustom ? 'inline-block' : 'none';
    }
  }

  /** 当前生效的 model (select 选中的 + 自定义输入框合并) */
  function getEffectiveModel() {
    if (!modelSelect) return '';
    if (modelSelect.value === '__custom__') {
      return (modelInput && modelInput.value.trim()) || '';
    }
    return modelSelect.value || '';
  }

  // Provider chip 选择 — 2026-08-09: 后端 active provider (qwen) 优先,
  // 防 localStorage 残留的旧 provider (deepseek) 在保存时再次写回。
  const _serverActiveId = (
    (Array.isArray(providers) && (providers.find(p => p.active) || {}).id) ||
    'qwen'
  ).toLowerCase();
  let selectedProvider = (
    _serverActiveId || saved.provider || modelSelect?.dataset.provider || ''
  ).toLowerCase();
  llmPane.querySelectorAll('.provider-chip').forEach(chip => {
    chip.addEventListener('click', () => {
      llmPane.querySelectorAll('.provider-chip').forEach(c => c.classList.remove('active'));
      chip.classList.add('active');
      const newId = (chip.dataset.provider || '').toLowerCase();
      selectedProvider = newId;
      rebuildModelSelect(newId);
      // per-provider mask: 切换 provider 时 placeholder 跟随该 provider 的服务端配置状态
      if (keyInput) keyInput.placeholder = apiKeyPlaceholder(chip.dataset.apiKeyMasked || '', chip.dataset.apiKeyEnv || '');
      const name = chip.querySelector('.provider-name')?.textContent || newId;
      flashSaveResult(`已选择 ${name} — 点"保存配置"生效`);
    });
  });

  // Model select 切换
  if (modelSelect) {
    modelSelect.addEventListener('change', () => {
      if (modelSelect.value === '__custom__') {
        if (modelInput) {
          modelInput.style.display = 'inline-block';
          modelInput.focus();
        }
      } else {
        if (modelInput) {
          modelInput.style.display = 'none';
          modelInput.value = '';
        }
      }
    });
  }

  // 保存 → localStorage + 后端 audit
  if (saveBtn) {
    saveBtn.addEventListener('click', async () => {
      const cfg = {};
      if (selectedProvider) cfg.provider = selectedProvider;
      const enteredKey = keyInput && keyInput.value.trim();
      if (enteredKey) cfg.apiKey = enteredKey;
      const model = getEffectiveModel();
      if (model) cfg.model = model;
      if (!cfg.provider && !cfg.apiKey && !cfg.model) {
        flashSaveResult('没有可保存的内容 — 请选择 provider 或填写 Key/模型', false);
        return;
      }
      if (cfg.apiKey && !cfg.provider) {
        flashSaveResult('填写 API Key 时需同时选择 provider', false);
        return;
      }
      // 1) 写 localStorage (api.js 下次请求自动注入 X-LLM-* 头)
      saveLlmSettings(cfg);
      if (keyInput) keyInput.value = '';
      refreshBadge();
      // 2) 通知后端 audit + 校验 (不持久化, 只记录 + 验证格式)
      try {
        const resp = await fetch('/api/v1/system/llm-config', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            provider: cfg.provider || null,
            model: cfg.model || null,
            api_key: cfg.apiKey || null,
          }),
        });
        const json = await resp.json().catch(() => ({}));
        if (json && json.ok) {
          flashSaveResult(`✓ 已保存 — ${json.message || '后续圆桌请求将使用该配置'}`);
        } else {
          flashSaveResult(`✓ 已保存 (浏览器); 后端响应: ${json.detail || json.error || '未知'}`, false);
        }
      } catch (e) {
        // 后端没响应不影响本地保存
        flashSaveResult('✓ 已保存 (浏览器); 后端校验跳过');
      }
    });
  }

  // 恢复服务端配置
  if (resetBtn) {
    resetBtn.addEventListener('click', () => {
      clearLlmSettings();
      selectedProvider = '';
      if (keyInput) keyInput.value = '';
      llmPane.querySelectorAll('.provider-chip').forEach(c => c.classList.remove('active'));
      // 重置到后端默认 (重新拉取并重渲)
      llmPane.dataset.bound = '';
      // 简化: 不重渲, 留给下次 loadDrawerContent
      if (modelSelect) {
        modelSelect.value = modelSelect.options[0]?.value || '';
        if (modelInput) { modelInput.value = ''; modelInput.style.display = 'none'; }
      }
      refreshBadge();
      flashSaveResult('已恢复为服务端配置 — 重新打开抽屉会刷新');
    });
  }

  refreshBadge();

  // 测试连接 → POST /api/v1/system/llm-test (真打 LLM)
  const testBtn = document.getElementById('testConnectionBtn');
  const resultEl = document.getElementById('testConnectionResult');
  if (!testBtn || !resultEl) return;
  const testLabel = testBtn.querySelector('.test-btn-label');

  testBtn.addEventListener('click', async (e) => {
    e.stopPropagation();
    const model = getEffectiveModel();
    if (!selectedProvider) {
      resultEl.className = 'test-result error';
      resultEl.textContent = '请先选择 provider';
      return;
    }
    testBtn.disabled = true;
    if (testLabel) testLabel.textContent = '测试中…';
    resultEl.className = 'test-result';
    resultEl.textContent = '';
    try {
      // 把 key 也带上 (如果有), 让后端能直接用 per-request 路径
      const enteredKey = keyInput && keyInput.value.trim();
      const body = { provider: selectedProvider, model: model || null };
      // 如果用户刚改了 key 还没点保存, 这里也能临时测一次 (后端用完即丢)
      if (enteredKey) body.api_key = enteredKey;
      const resp = await fetch('/api/v1/system/llm-test', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      const json = await resp.json().catch(() => ({}));
      if (json.ok) {
        resultEl.className = 'test-result ok';
        resultEl.innerHTML = `✓ 连接正常 · ${escapeAttr(json.provider)} / ${escapeAttr(json.model)} · ${json.latency_ms}ms<br><span class="test-preview">"${escapeAttr(json.response_preview || '')}"</span>`;
      } else {
        resultEl.className = 'test-result error';
        resultEl.textContent = `✕ 失败: ${json.error || ''} ${json.detail || ''}`.trim();
      }
    } catch (e) {
      resultEl.className = 'test-result error';
      resultEl.textContent = `✕ 网络错误: ${e.message}`;
    } finally {
      testBtn.disabled = false;
      if (testLabel) testLabel.textContent = '测试连接';
    }
  });
}
