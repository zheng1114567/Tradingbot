// src/advanced_trading_agent/web/static/popover.js
// Data-collection popover — 5-step progress + failure pills.

const STEP_LABELS = [
  '解析交易日', 'Top 板块', 'ETF 池', '逐票采集', '完成',
];

export function renderProgressStep({ idx, label, status, stat }) {
  const checkOrNum = status === 'done'
    ? `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" style="width:14px;height:14px"><polyline points="20 6 9 17 4 12"/></svg>`
    : String(idx);
  const statHtml = stat ? `<span class="stat">${stat}</span>` : '';
  return `
    <div class="step ${status || ''}">
      <span class="num">${checkOrNum}</span>
      <span class="label">${label || STEP_LABELS[idx - 1] || ''}</span>
      ${statHtml}
    </div>`;
}

export function renderFailurePill(vendor, message, fallback) {
  return `<span class="pill"><span class="dot"></span>${vendor} · ${message}${fallback ? ' → ' + fallback : ''}</span>`;
}

export function renderPopover({ date, topN, steps = [], failures = [], state = 'ready' }) {
  const stepsHtml = steps.map(s => renderProgressStep(s)).join('');
  const failsHtml = failures.map(f => renderFailurePill(f.vendor, f.message, f.fallback)).join('');
  const badge = (state === 'ready' || state === 'ok') ? 'ready' : state === 'degraded' ? 'degraded' : 'insufficient';
  return `
    <div class="popover" role="dialog" aria-label="数据准备">
      <div class="pop-head">
        <div class="pop-title">
          <span class="icon-wrap">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><line x1="4" y1="20" x2="20" y2="20"/><rect x="6" y="13" width="3" height="7"/><rect x="11" y="9" width="3" height="11"/><rect x="16" y="5" width="3" height="15"/></svg>
          </span>
          数据准备
          <span class="badge">${badge}</span>
        </div>
        <button class="pop-close" aria-label="关闭">×</button>
      </div>
      <div class="pop-form">
        <div class="pop-field"><label>交易日</label><input class="pop-input" type="text" value="${date || ''}" readonly /></div>
        <div class="pop-field"><label>Top N 候选</label><input class="pop-input" type="text" value="${topN || 10}" /></div>
      </div>
      <div class="pop-actions">
        <button class="pop-btn primary">↻ 重新采集</button>
        <button class="pop-btn ghost">⤓ 导出</button>
      </div>
      <div class="pop-section-title">采集进度 <span class="elapsed">⏱ ${Math.max(0, steps.length - 1)}/5</span></div>
      <div class="progress">${stepsHtml}</div>
      ${failsHtml ? `
        <div class="pop-section-title">失败 / 降级 <span class="elapsed">${failures.length} 项</span></div>
        <div class="failures">${failsHtml}</div>
      ` : ''}
    </div>`;
}

export function togglePopover() {
  const pop = document.getElementById('dataPopover');
  if (!pop) return false;
  return pop.classList.toggle('is-open');
}

export function initPopover() {
  const trigger = document.getElementById('dataPill');
  const pop = document.getElementById('dataPopover');
  const closeBtn = pop ? pop.querySelector('.pop-close') : null;
  if (trigger) trigger.addEventListener('click', togglePopover);
  if (closeBtn) closeBtn.addEventListener('click', () => {
    if (pop) pop.classList.remove('is-open');
  });

  // Bind "重新采集" button inside the popover
  if (pop) {
    pop.addEventListener('click', async (e) => {
      const btn = e.target.closest('.pop-btn.primary');
      if (!btn) return;
      btn.disabled = true;
      const origText = btn.textContent;
      btn.textContent = '采集中…';
      try {
        const resp = await fetch('/api/v1/data/cache/refresh', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ live_confirmed: true }),
        });
        const json = await resp.json();
        if (json.type === 'ok') {
          btn.textContent = '✓ 完成';
        } else if (json.type === 'non_trading_day') {
          btn.textContent = '非交易日';
        } else if (json.type === 'locked') {
          btn.textContent = '需确认';
        } else {
          btn.textContent = '失败';
        }
      } catch (_) {
        btn.textContent = '错误';
      } finally {
        setTimeout(() => {
          btn.disabled = false;
          btn.textContent = origText;
        }, 2500);
      }
    });
  }
}
