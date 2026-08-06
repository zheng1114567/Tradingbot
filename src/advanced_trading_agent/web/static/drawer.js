// src/advanced_trading_agent/web/static/drawer.js
// Right-side drawer — only 2 tabs: LLM API Key + 数据采集.

const PROVIDERS = [
  { id: 'minimax',   name: 'MiniMax',   meta: 'Text-01', bg: 'linear-gradient(135deg,#ff6b35,#f7931e)' },
  { id: 'openai',    name: 'OpenAI',    meta: 'GPT-4o',  bg: '#10a37f' },
  { id: 'anthropic', name: 'Anthropic', meta: 'Claude',  bg: '#d97757' },
  { id: 'deepseek',  name: 'DeepSeek',  meta: 'R1',      bg: '#4d6bfe' },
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

export function renderApiKeySection({ providers = [], apiKey, baseUrl }) {
  const chipsHtml = providers.map(p => renderProviderChip(p)).join('');
  return `
    <div class="card">
      <div class="card-title">
        <span>PROVIDER 选择</span>
        <span class="status-ok">已激活</span>
      </div>
      <div class="provider-grid">${chipsHtml}</div>
    </div>
    <div class="card">
      <div class="card-title">API Key</div>
      <div class="field-icon-wrap" style="margin-bottom:10px">
        <span class="field-icon">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 2l-2 2m-7.61 7.61a5.5 5.5 0 1 1-7.778 7.778 5.5 5.5 0 0 1 7.777-7.777zm0 0L15.5 7.5m0 0l3 3M15 8l3 3"/></svg>
        </span>
        <input class="field-input with-icon" type="password" value="${apiKey || ''}" readonly />
      </div>
      <div class="field-row" style="margin-bottom:12px">
        <input class="field-input" value="${baseUrl || ''}" readonly />
        <button style="flex:0 0 auto;padding:9px 12px;border-radius:8px;background:var(--bg-3);color:var(--ink-1);border:1px solid var(--line);font-size:13px;font-weight:500;cursor:pointer">编辑</button>
      </div>
      <button class="test-btn">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M22 12h-4l-3 9L9 3l-3 9H2"/></svg>
        测试连接 & 验证余额
      </button>
    </div>`;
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
  if (toggle) toggle.addEventListener('click', openDrawer);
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
