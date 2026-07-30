  let abortCtrl = null;
  let running = false;
  let turnCount = 0;
  let logCount = 0;
  const latestTurnByAgent = {};
  const conversationStorageKey = 'ata.activeConversationId';
  const sessionApiKey = 'ata.llmApiKey';
  const sessionLiveArm = 'ata.liveArm';
  const storageOnboardingDone = 'ata.onboardingDone';
  const storageDailyCost = 'ata.dailyCost';
  let conversationId = ensureConversationId();
  const $ = id => document.getElementById(id);
  const input = $('input');
  const sendBtn = $('sendBtn');
  const previewBtn = $('previewBtn');
  const liveArm = $('liveArm');
  const llmApiKey = $('llmApiKey');
  const apiKeyToggle = $('apiKeyToggle');
  const dailyCostPill = $('dailyCostPill');
  const dailyCostValue = $('dailyCostValue');

  /* ── QW-2: 持久化 Live arm (sessionStorage, 关 tab 清) ── */
  if (liveArm) {
    const stored = sessionStorage.getItem(sessionLiveArm);
    if (stored === '1') liveArm.checked = true;
    else liveArm.checked = false;
  }

  /* ── QW-1: 持久化 API Key (sessionStorage, 不进 localStorage) ── */
  if (llmApiKey) {
    const stored = sessionStorage.getItem(sessionApiKey);
    if (stored) llmApiKey.value = stored;
    const persist = () => {
      const v = (llmApiKey.value || '').trim();
      if (v) sessionStorage.setItem(sessionApiKey, v);
      else sessionStorage.removeItem(sessionApiKey);
    };
    llmApiKey.addEventListener('blur', persist);
    llmApiKey.addEventListener('change', persist);
  }
  if (apiKeyToggle && llmApiKey) {
    apiKeyToggle.addEventListener('click', () => {
      llmApiKey.type = llmApiKey.type === 'password' ? 'text' : 'password';
      apiKeyToggle.textContent = llmApiKey.type === 'password' ? '👁' : '🙈';
    });
  }
  if (liveArm) {
    liveArm.addEventListener('change', () => {
      sessionStorage.setItem(sessionLiveArm, liveArm.checked ? '1' : '0');
    });
  }

  /* ── P0-2: 成本数据回流 — 前端价格表 + 当日累计 (localStorage) ── */
  const COST_PRICES = {
    'qwen-turbo':              { input: 0.3,  output: 0.6  },
    'qwen-plus':               { input: 0.8,  output: 2.0  },
    'qwen-max':                { input: 20.0, output: 60.0 },
    'deepseek-chat':           { input: 1.0,  output: 2.0  },
    'deepseek-reasoner':       { input: 4.0,  output: 16.0 },
    'gpt-4o':                  { input: 15.0, output: 60.0 },
    'gpt-4o-mini':             { input: 1.0,  output: 4.0  },
    'moonshot-v1-8k':          { input: 12.0, output: 12.0 },
    'glm-4-flash':             { input: 0.1,  output: 0.1  },
    'claude-3-5-haiku-latest': { input: 5.0,  output: 25.0 },
  };
  const costCalculator = {
    /* input/output tokens → ¥ (按 model 价格, 缺省 deepseek-chat) */
    estimate(model, inputTokens, outputTokens) {
      const price = COST_PRICES[model] || COST_PRICES['deepseek-chat'];
      const i = (Number(inputTokens) || 0) / 1_000_000 * price.input;
      const o = (Number(outputTokens) || 0) / 1_000_000 * price.output;
      return i + o;
    },
    /* 加进当日累计, 并刷新顶栏 + verdict footer */
    recordRun(model, inputTokens, outputTokens) {
      const cost = this.estimate(model, inputTokens, outputTokens);
      const today = todayIso();
      let stored = {};
      try { stored = JSON.parse(localStorage.getItem(storageDailyCost) || '{}'); } catch { stored = {}; }
      if (stored.date !== today) stored = { date: today, total: 0 };
      stored.total = Number(stored.total || 0) + cost;
      try { localStorage.setItem(storageDailyCost, JSON.stringify(stored)); } catch { /* quota */ }
      this.refreshDailyPill();
      return cost;
    },
    refreshDailyPill() {
      if (!dailyCostValue) return;
      let stored = {};
      try { stored = JSON.parse(localStorage.getItem(storageDailyCost) || '{}'); } catch { stored = {}; }
      const today = todayIso();
      const total = (stored && stored.date === today) ? Number(stored.total || 0) : 0;
      dailyCostValue.textContent = `¥${total.toFixed(4)}`;
    },
    /* verdict footer 用的本次消耗摘要 */
    summary(model, inputTokens, outputTokens) {
      const cost = this.estimate(model, inputTokens, outputTokens);
      const inK = (Number(inputTokens) || 0) / 1000;
      const outK = (Number(outputTokens) || 0) / 1000;
      return `本次消耗 ¥${cost.toFixed(4)}（in ${inK.toFixed(1)}k / out ${outK.toFixed(1)}k）`;
    },
  };
  costCalculator.refreshDailyPill();

  const MODEL_DEFAULTS = {
    qwen: 'qwen-turbo',
    deepseek: 'deepseek-chat',
    openai: 'gpt-4o-mini',
    kimi: 'moonshot-v1-8k',
    glm: 'glm-4-flash',
    anthropic: 'claude-3-5-haiku-latest',
  };
  const llmProvider = $('llmProvider');
  const llmModel = $('llmModel');
  /* llmApiKey declared at top for QW-1 sessionStorage */

  if (llmProvider && llmModel) {
    llmModel.value = MODEL_DEFAULTS[llmProvider.value] || '';
    llmProvider.addEventListener('change', () => {
      llmModel.value = MODEL_DEFAULTS[llmProvider.value] || '';
    });
  }
  const flow = $('rtFlow');
  const phaseLabels = {
    context: '建立上下文',
    data: '采集市场数据',
    discussion: '圆桌席位发言',
    risk: '风险复核',
    verdict: '生成最终裁定',
  };
  const pageTitles = {
    meeting: '实时讨论',
    data: '数据源审计',
    context: '对话记忆',
    logs: '运行日志',
  };
  const runStepDefaults = {
    context: { title: '待启动', detail: '交易日 / 对话记忆' },
    source: { title: '待启动', detail: '供应商链 / 缓存优先级' },
    market: { title: '待启动', detail: '板块 / 涨停 / 资金' },
    news: { title: '待启动', detail: '个股 / 板块事件' },
    factor: { title: '待启动', detail: '日线 / 资金 / 短线信号' },
    audit: { title: '待启动', detail: '覆盖评分 / 缺口' },
  };
  /* ── liveArm toggle → body attribute ── */
  function syncLiveArmedBody() {
    document.body.dataset.liveArmed = isLiveRunArmed() ? 'true' : 'false';
  }
  if (liveArm) {
    liveArm.addEventListener('change', () => {
      syncLiveArmedBody();
      refreshActionButtons();
    });
    syncLiveArmedBody();
  }

  function todayIso() {
    const date = new Date();
    date.setMinutes(date.getMinutes() - date.getTimezoneOffset());
    return date.toISOString().slice(0, 10);
  }

  function ensureConversationId() {
    let id = localStorage.getItem(conversationStorageKey);
    if (!id) {
      id = makeConversationId();
      localStorage.setItem(conversationStorageKey, id);
    }
    return id;
  }

  function makeConversationId() {
    if (window.crypto?.randomUUID) return window.crypto.randomUUID();
    return `conv-${Date.now()}-${Math.random().toString(16).slice(2)}`;
  }

  function shortConversationId(id) {
    return String(id || 'default').slice(0, 8);
  }

  function newConversation() {
    /* 保留为内部函数: 真正"开新对话"(创建 ID、重置圆桌)。现在不再被
       顶栏按钮直接调用, 仅在用户点击抽屉里的"新建对话"按钮时触发。 */
    if (running && abortCtrl) abortCtrl.abort();
    conversationId = makeConversationId();
    localStorage.setItem(conversationStorageKey, conversationId);
    $('conversationBadge').textContent = shortConversationId(conversationId);
    resetAll();
    $('memoryContext').textContent = '已开启新对话；后续记忆会按这个对话独立保存。';
    appendSystemTurn('新对话', `当前对话 ID: ${shortConversationId(conversationId)}。记忆只用于对话延续，不参与交易裁定。`, 'context', 'ok');
    // 抽屉若开着, 同步刷新列表, 保持新建项在顶部
    if (document.querySelector('[data-drawer="memory"]')?.classList.contains('is-open')) {
      loadConversations();
    }
  }

  function openConversationDrawer() {
    /* 顶栏 "对话" 按钮: 只打开记忆抽屉 + 刷新历史列表, 不创建新 ID。
       新建 ID 改由抽屉里的 "新建对话" 按钮触发 (内部 newConversation)。 */
    const drawer = document.querySelector('[data-drawer="memory"]');
    if (!drawer) return;
    // 关闭其它抽屉, 避免堆叠
    document.querySelectorAll('.drawer.is-open').forEach(el => {
      if (el !== drawer) {
        el.classList.remove('is-open');
        el.setAttribute('aria-hidden', 'true');
      }
    });
    drawer.classList.add('is-open');
    drawer.setAttribute('aria-hidden', 'false');
    loadConversations();
  }

  function closeDrawer(name) {
    const drawer = document.querySelector(`[data-drawer="${name}"]`);
    if (!drawer) return;
    drawer.classList.remove('is-open');
    drawer.setAttribute('aria-hidden', 'true');
  }

  /* ── 历史对话: 列表 / 详情 / 删除 ── */
  function shortDate(iso) {
    if (!iso) return '';
    return String(iso).slice(0, 16).replace('T', ' ');
  }

  async function loadConversations() {
    const list = $('conversationList');
    if (!list) return;
    let payload;
    try {
      const res = await fetch('/api/conversations');
      if (!res.ok) throw new Error('HTTP ' + res.status);
      payload = await res.json();
    } catch (err) {
      list.innerHTML = `<div class="empty-note">历史加载失败: ${esc(err.message || err)}</div>`;
      return;
    }
    const items = (payload && payload.items) || [];
    if (!items.length) {
      list.innerHTML = `<div class="empty-note" id="conversationListEmpty">暂无历史对话</div>`;
      return;
    }
    list.innerHTML = items.map(item => {
      const id = esc(item.id || '');
      const title = esc(item.title || '(空对话)');
      const meta = `${Number(item.count || 0)} 条 · ${esc(shortDate(item.last_active))}`;
      return `
        <article class="conv-item" data-conv-id="${id}">
          <div class="conv-main">
            <div class="conv-title" id="conv-title-${id}">${title}</div>
            <div class="conv-meta" id="conv-meta-${id}">${meta}</div>
          </div>
          <div class="conv-actions">
            <button type="button" class="conv-btn" data-expand="${id}" title="展开/收起">▾</button>
            <button type="button" class="conv-btn conv-btn-danger" data-delete="${id}" title="删除">×</button>
          </div>
          <div class="conv-detail is-collapsed" id="conv-detail-${id}"></div>
        </article>
      `;
    }).join('');

    // 事件绑定: 展开 + 删除
    list.querySelectorAll('[data-delete]').forEach(btn => {
      btn.addEventListener('click', () => deleteConversation(btn.getAttribute('data-delete')));
    });
    list.querySelectorAll('[data-expand]').forEach(btn => {
      btn.addEventListener('click', () => {
        const cid = btn.getAttribute('data-expand');
        const detail = $(`conv-detail-${cid}`);
        if (!detail) return;
        if (detail.classList.contains('is-collapsed')) {
          detail.classList.remove('is-collapsed');
          detail.removeAttribute('hidden');
          btn.textContent = '▴';
          if (!detail.dataset.loaded) renderConversationDetail(cid, detail);
        } else {
          detail.classList.add('is-collapsed');
          btn.textContent = '▾';
        }
      });
    });
  }

  async function renderConversationDetail(convId, container) {
    container.innerHTML = `<div class="empty-note">加载中...</div>`;
    try {
      const res = await fetch(`/api/conversations/${encodeURIComponent(convId)}`);
      if (!res.ok) throw new Error('HTTP ' + res.status);
      const payload = await res.json();
      const items = (payload && payload.items) || [];
      if (!items.length) {
        container.innerHTML = `<div class="empty-note">本条对话无 Q&amp;A 记录。</div>`;
        container.dataset.loaded = '1';
        return;
      }
      container.innerHTML = items.map((it, i) => `
        <div class="conv-qa">
          <div class="conv-qa-head"><span class="conv-qa-idx">${i + 1}</span><span class="conv-qa-time">${esc(shortDate(it.ts))}</span>${it.trade_date ? `<span class="conv-qa-td">${esc(it.trade_date)}</span>` : ''}</div>
          <div class="conv-qa-q"><strong>Q:</strong> ${esc(it.question || '')}</div>
          <div class="conv-qa-a"><strong>A:</strong> ${esc(it.answer || '')}</div>
        </div>
      `).join('');
      container.dataset.loaded = '1';
    } catch (err) {
      container.innerHTML = `<div class="empty-note">加载失败: ${esc(err.message || err)}</div>`;
    }
  }

  async function deleteConversation(convId) {
    if (!convId) return;
    if (!confirm('确定删除这条对话？此操作无法撤销。')) return;
    try {
      const res = await fetch(`/api/conversations/${encodeURIComponent(convId)}`, {
        method: 'DELETE',
        headers: { 'Accept': 'application/json' },
      });
      if (res.status === 404) {
        alert('该对话已不存在, 刷新列表。');
        await loadConversations();
        return;
      }
      if (!res.ok) throw new Error('HTTP ' + res.status);
    } catch (err) {
      alert('删除失败: ' + (err.message || err));
      return;
    }
    await loadConversations();
  }

  $('tradeDate').value = todayIso();
  $('activeTradeDate').textContent = $('tradeDate').value;
  $('conversationBadge').textContent = shortConversationId(conversationId);
  $('tradeDate').addEventListener('input', () => {
    $('activeTradeDate').textContent = $('tradeDate').value || '-';
  });

  document.querySelectorAll('[data-example]').forEach(button => {
    button.addEventListener('click', () => {
      input.value = button.dataset.example;
      resizeInput();
      refreshActionButtons();
      input.focus();
      const action = button.dataset.quick || '';
      if (action === 'preview') {
        window.setTimeout(() => previewRoute(), 150);
      } else if (action === 'audit') {
        window.setTimeout(() => runAudit(), 100);
      }
    });
  });
  document.querySelectorAll('[data-panel-toggle]').forEach(button => {
    button.addEventListener('click', () => togglePanel(button.dataset.panelToggle || 'meeting'));
  });

  loadStatus();
  document.body.dataset.activePage = 'meeting';
  initPanelCollapseToggles();
  /* QW-5: 首次访问 5 步浮层 (localStorage 标记) */
  initOnboarding();
  input.addEventListener('input', () => {
    resizeInput();
    refreshActionButtons();
  });
  input.addEventListener('keydown', e => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      if (isLiveRunArmed()) send();
      else previewRoute();
    }
  });
  $('newConversationBtn').addEventListener('click', openConversationDrawer);
  $('fetchDataBtn').addEventListener('click', runAudit);
  previewBtn.addEventListener('click', previewRoute);
  sendBtn.addEventListener('click', send);

  // 抽屉触发: 顶栏 4 个 icon-btn 用 data-drawer-trigger 打开对应抽屉
  document.querySelectorAll('[data-drawer-trigger]').forEach(btn => {
    btn.addEventListener('click', () => {
      const name = btn.getAttribute('data-drawer-trigger');
      if (name === 'memory') {
        openConversationDrawer();
      } else {
        const drawer = document.querySelector(`[data-drawer="${name}"]`);
        if (!drawer) return;
        document.querySelectorAll('.drawer.is-open').forEach(el => {
          if (el !== drawer) {
            el.classList.remove('is-open');
            el.setAttribute('aria-hidden', 'true');
          }
        });
        drawer.classList.add('is-open');
        drawer.setAttribute('aria-hidden', 'false');
      }
    });
  });
  // 抽屉关闭 (backdrop / 关闭按钮)
  document.querySelectorAll('[data-drawer-close]').forEach(el => {
    el.addEventListener('click', () => {
      const drawer = el.closest('.drawer');
      if (drawer) {
        drawer.classList.remove('is-open');
        drawer.setAttribute('aria-hidden', 'true');
      }
    });
  });
  // 抽屉里的"新建对话"按钮: 走内部 newConversation, 真正创建新 ID
  const newConvConfirmBtn = $('newConversationConfirmBtn');
  if (newConvConfirmBtn) {
    newConvConfirmBtn.addEventListener('click', newConversation);
  }
  // 关闭抽屉后, ESC 也关闭
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') {
      document.querySelectorAll('.drawer.is-open').forEach(el => {
        el.classList.remove('is-open');
        el.setAttribute('aria-hidden', 'true');
      });
    }
  });

  /* ── Theme toggle ── */
  (function initTheme() {
    const btn = $('themeToggleBtn');
    if (!btn) return;
    const saved = localStorage.getItem('ata.theme');
    if (saved === 'dark' || saved === 'light') applyTheme(saved);

    btn.addEventListener('click', () => {
      const isDark = document.documentElement.getAttribute('data-theme') === 'dark';
      applyTheme(isDark ? 'light' : 'dark');
    });

    function applyTheme(t) {
      document.documentElement.setAttribute('data-theme', t);
      localStorage.setItem('ata.theme', t);
      btn.textContent = t === 'dark' ? '☀️' : '🌙';
      btn.title = t === 'dark' ? '切换浅色' : '切换暗色';
      btn.setAttribute('aria-pressed', t === 'dark' ? 'true' : 'false');
    }
  })();

  function resizeInput() {
    input.style.height = 'auto';
    input.style.height = Math.min(input.scrollHeight, 150) + 'px';
  }

  function refreshActionButtons() {
    const disabled = !input.value.trim() || running;
    const armed = isLiveRunArmed();
    sendBtn.disabled = disabled || !armed;
    previewBtn.disabled = disabled;
    sendBtn.textContent = armed ? '正式分析' : '需解锁 →';
    sendBtn.classList.toggle('is-locked', !armed);
    if (armed) {
      $('inputFooter').innerHTML = '正式采集已解锁：正式分析会调用供应商/LLM；Shift + Enter 换行。';
    } else {
      $('inputFooter').innerHTML = '<span class="input-hint-locked">请先勾选左侧「允许真实采集」解锁正式分析</span>';
      const guard = $('costGuard');
      if (guard && !guard.classList.contains('needs-attention')) {
        guard.classList.add('needs-attention');
        setTimeout(() => guard.classList.remove('needs-attention'), 2000);
      }
    }
  }

  function isLiveRunArmed() {
    return Boolean(liveArm && liveArm.checked);
  }

  function liveUnlockHint() {
    return '请先勾选"允许真实采集"。';
  }

  /* ── Confirmation toast for paid operations ── */
  function showConfirmToast(message, onConfirm) {
    const existing = document.querySelector('.confirm-toast');
    if (existing) existing.remove();

    const toast = document.createElement('div');
    toast.className = 'confirm-toast';
    toast.innerHTML = `<div class="confirm-toast-card">
      <strong>确认付费操作</strong>
      <p>${esc(message)}</p>
      <div class="confirm-toast-actions">
        <button class="btn-confirm-yes">确认执行</button>
        <button class="btn-confirm-no">取消</button>
      </div>
    </div>`;
    toast.querySelector('.btn-confirm-yes').addEventListener('click', () => {
      toast.remove();
      onConfirm();
    });
    toast.querySelector('.btn-confirm-no').addEventListener('click', () => {
      toast.remove();
    });
    toast.addEventListener('click', (e) => {
      if (e.target === toast) toast.remove();
    });
    document.body.appendChild(toast);
  }

  function togglePanel(panel) {
    /* Focus a panel group: set body attribute for CSS visibility, highlight tab,
       scroll to content, expand collapsed sections. */
    document.body.dataset.activePage = panel;

    document.querySelectorAll('[data-panel-toggle]').forEach(button => {
      button.classList.toggle('is-active', button.dataset.panelToggle === panel);
      button.setAttribute('aria-selected', button.dataset.panelToggle === panel ? 'true' : 'false');
    });

    if ($('stageTitle') && pageTitles[panel]) {
      $('stageTitle').textContent = pageTitles[panel];
    }

    /* Expand target panels if they were collapsed */
    const dataPanels = document.querySelectorAll('.dataops-panel, .evidence-board, .rt-data');
    const meetingPanels = document.querySelectorAll('.meeting-board, .room-table, .discussion-suite, .rt-verdict, .intent-panel');
    const contextPanels = document.querySelectorAll('.memory-panel');
    const logPanels = document.querySelectorAll('.run-log');

    const panelMap = { meeting: meetingPanels, data: dataPanels, context: contextPanels, logs: logPanels };
    const targets = panelMap[panel] || [];
    targets.forEach(el => { if (el) el.classList.remove('is-collapsed'); });

    /* Scroll target section into view */
    const stage = document.querySelector('.roundtable-stage');
    if (panel === 'meeting' && stage) {
      stage.scrollIntoView({ behavior: 'smooth', block: 'start' });
    } else if (panel === 'data') {
      const evidence = document.querySelector('.evidence-board');
      if (evidence) evidence.scrollIntoView({ behavior: 'smooth', block: 'start' });
    } else if (panel === 'context') {
      const memory = document.querySelector('.memory-panel');
      if (memory) memory.scrollIntoView({ behavior: 'smooth', block: 'start' });
    } else if (panel === 'logs') {
      const log = document.querySelector('.run-log');
      if (log) log.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }

    if (panel === 'meeting') {
      window.setTimeout(layoutRoundSeats, 0);
    }
  }

  function setActivePage(page) {
    togglePanel(page);
  }

  /* ── Per-panel collapse toggles ── */
  function initPanelCollapseToggles() {
    /* Add collapse buttons to collapsible panel headers */
    const collapsibleSelectors = [
      '.evidence-board', '.meeting-board', '.discussion-suite',
      '.rt-verdict', '.run-log', '.intent-panel', '.live-status-panel',
      '.rt-data', '.memory-panel', '.dataops-panel',
    ];
    collapsibleSelectors.forEach(sel => {
      const panel = document.querySelector(sel);
      if (!panel) return;
      const head = panel.querySelector('.discussion-panel-head, .meeting-board-head, .live-status-head, .panel-head');
      if (!head) return;
      if (head.querySelector('.panel-collapse-toggle')) return; /* already added */

      const btn = document.createElement('button');
      btn.className = 'panel-collapse-toggle';
      btn.innerHTML = '&minus;';
      btn.title = '折叠/展开面板';
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        const collapsed = panel.classList.toggle('is-collapsed');
        btn.innerHTML = collapsed ? '+' : '&minus;';
      });
      head.appendChild(btn);
    });
  }

  /* ── QW-5: 首次访问 5 步浮层 (localStorage 持久) ── */
  function initOnboarding() {
    const modal = $('onboardingModal');
    if (!modal) return;
    if (localStorage.getItem(storageOnboardingDone) === '1') return;
    const steps = Array.from(modal.querySelectorAll('.onboarding-step'));
    const dots = Array.from(modal.querySelectorAll('#onboardingDots span'));
    const closeBtn = $('onboardingCloseBtn');
    const nextBtn = $('onboardingNextBtn');
    const prevBtn = $('onboardingPrevBtn');
    let idx = 0;
    const render = () => {
      steps.forEach((el, i) => el.classList.toggle('is-active', i === idx));
      dots.forEach((el, i) => el.classList.toggle('is-active', i === idx));
      if (prevBtn) prevBtn.disabled = idx === 0;
      if (nextBtn) nextBtn.textContent = idx === steps.length - 1 ? '开始使用' : '下一步';
    };
    const show = () => {
      modal.hidden = false;
      modal.setAttribute('aria-hidden', 'false');
      render();
    };
    const close = () => {
      modal.hidden = true;
      modal.setAttribute('aria-hidden', 'true');
      try { localStorage.setItem(storageOnboardingDone, '1'); } catch { /* quota */ }
    };
    if (nextBtn) nextBtn.addEventListener('click', () => {
      if (idx < steps.length - 1) { idx += 1; render(); }
      else close();
    });
    if (prevBtn) prevBtn.addEventListener('click', () => {
      if (idx > 0) { idx -= 1; render(); }
    });
    if (closeBtn) closeBtn.addEventListener('click', close);
    /* 点击遮罩不关闭 (避免误触); Esc 关闭 */
    document.addEventListener('keydown', (e) => {
      if (modal.hidden) return;
      if (e.key === 'Escape') close();
    });
    show();
  }

  function setLiveStatus(title, detail, status = 'active') {
    const panel = $('liveStatusPanel');
    if (!panel) return;
    panel.classList.remove('is-active', 'is-done', 'is-warn', 'is-err');
    if (status) panel.classList.add(`is-${status}`);
    $('liveStatusTitle').textContent = title || '执行中';
    $('liveStatusDetail').textContent = detail || '';
  }

  function resetRunSteps() {
    Object.entries(runStepDefaults).forEach(([id, meta]) => {
      updateRunStep(id, '', meta.title, meta.detail);
    });
    setLiveStatus('等待任务', '选择快捷任务或在底部输入问题后开始。', '');
  }

  function updateRunStep(id, status, title, detail) {
    const step = document.querySelector(`[data-run-step="${id}"]`);
    if (!step) return;
    step.classList.remove('is-active', 'is-done', 'is-warn', 'is-err');
    if (status) step.classList.add(`is-${status}`);
    const fallback = runStepDefaults[id] || {};
    const titleEl = step.querySelector('strong');
    const detailEl = step.querySelector('small');
    if (titleEl) titleEl.textContent = title || fallback.title || '-';
    if (detailEl) detailEl.textContent = detail || fallback.detail || '';
  }

  function runStepStatus(status) {
    if (status === 'err' || status === 'error' || status === 'failed') return 'err';
    if (status === 'warn' || status === 'degraded' || status === 'missing') return 'warn';
    if (status === 'active' || status === 'thinking' || status === 'speaking') return 'active';
    if (status === 'ok' || status === 'done' || status === 'ready') return 'done';
    return '';
  }

  function updateCollectionStepsFromItems(items = [], eventStatus = 'ok', dataScope = '') {
    const status = runStepStatus(eventStatus) || (items.some(item => item.status === 'err') ? 'err' : items.some(item => item.status === 'warn') ? 'warn' : 'done');
    const summary = items.length ? `${items.length} 类数据源返回：${items.map(item => item.name || '数据源').join(' / ')}` : '没有返回数据源明细';
    if (dataScope === 'sector_etf' || dataScope === 'sector_etf_watchlist' || isEtfSourceItems(items)) {
      updateRunStep('source', status, 'ETF数据回执', summary);
      updateRunStep('market', status, '板块证据回执', itemGroupSummary(items, ['板块证据']));
      updateRunStep('news', itemGroupStatus(items, ['板块新闻', 'AutoGen']), '圆桌/新闻回执', itemGroupSummary(items, ['板块新闻', 'AutoGen']));
      updateRunStep('factor', itemGroupStatus(items, ['ETF日线', 'ETF现货']), 'ETF映射校验', itemGroupSummary(items, ['ETF日线', 'ETF现货']));
      updateRunStep('audit', 'active', '研究边界复核', '检查ETF流动性、溢折价、停牌；不触发券商下单');
      setLiveStatus('ETF数据回执已返回', summary, status === 'err' ? 'err' : status === 'warn' ? 'warn' : 'active');
      renderEtfProgressFromItems(items, eventStatus);
      return;
    }
    updateRunStep('source', status, '数据源回执', summary);
    updateRunStep('market', status, '行情数据回执', itemGroupSummary(items, ['热点', '候选', '逐票', '涨停', '日线', '资金', '市场']));
    updateRunStep('news', itemGroupStatus(items, ['新闻', '事件']), '新闻事件回执', itemGroupSummary(items, ['新闻', '事件']));
    updateRunStep('factor', itemGroupStatus(items, ['因子', '短线', '日线', '资金', '逐票']), '因子输入就绪', itemGroupSummary(items, ['因子', '短线', '日线', '资金', '逐票']));
    updateRunStep('audit', 'active', '生成覆盖评分', '等待 route trace、缓存状态和方法级审计');
    setLiveStatus('数据源回执已返回', summary, status === 'err' ? 'err' : status === 'warn' ? 'warn' : 'active');
    renderProgressFromItems(items, eventStatus);
  }

  function renderProgressFromItems(items = [], eventStatus = 'ok') {
    const sourceStatus = runStepStatus(eventStatus) || 'done';
    $('sourcePlan').innerHTML = `<div class="progress-list">
      ${progressRow('source', '数据源回执', statusLabel(eventStatus), items.length ? `${items.length} 类数据源有返回` : '没有返回明细', sourceStatus === 'err' ? 'err' : sourceStatus === 'warn' ? 'warn' : 'ok')}
      ${progressRow('market', '正在搜集行情', itemGroupSummary(items, ['热点', '候选', '逐票', '涨停', '日线', '资金', '市场']), '板块、涨停、资金、市场宽度', itemGroupStatus(items, ['热点', '候选', '逐票', '涨停', '日线', '资金', '市场']))}
      ${progressRow('news', '正在搜集新闻', itemGroupSummary(items, ['新闻', '事件']), '个股新闻拿不到时使用本地缓存或板块新闻降级展示', itemGroupStatus(items, ['新闻', '事件']))}
      ${progressRow('factor', '正在计算因子', itemGroupSummary(items, ['因子', '短线', '日线', '资金', '逐票']), '日线/资金/短线信号作为因子输入', itemGroupStatus(items, ['因子', '短线', '日线', '资金', '逐票']))}
      ${progressRow('audit', '覆盖审计', '正在生成覆盖评分', '等待数据质量快照', 'plan')}
    </div>`;
  }

  function isEtfSourceItems(items = []) {
    return items.some(item => /ETF|板块证据|板块新闻/.test(String(item.name || '')));
  }

  function renderEtfProgressFromItems(items = [], eventStatus = 'ok') {
    const sourceStatus = runStepStatus(eventStatus) || 'done';
    $('sourcePlan').innerHTML = `<div class="progress-list">
      ${progressRow('source', 'ETF数据回执', statusLabel(eventStatus), items.length ? `${items.length} 类ETF链路数据有返回` : '没有返回明细', sourceStatus === 'err' ? 'err' : sourceStatus === 'warn' ? 'warn' : 'ok')}
      ${progressRow('market', '板块证据', itemGroupSummary(items, ['板块证据']), '板块强度、排名和宽度；只保留板块宽度摘要', itemGroupStatus(items, ['板块证据']))}
      ${progressRow('factor', 'ETF映射/趋势', itemGroupSummary(items, ['ETF现货', 'ETF日线']), 'ETF现货用于流动性，ETF日线只校验首选ETF趋势', itemGroupStatus(items, ['ETF现货', 'ETF日线']))}
      ${progressRow('news', '板块新闻', itemGroupSummary(items, ['板块新闻']), '板块级事件，不做逐票个股新闻覆盖', itemGroupStatus(items, ['板块新闻']))}
      ${progressRow('audit', 'ETF风控', '等待圆桌复核', '流动性、溢折价、停牌和板块集中度', 'plan')}
    </div>`;
  }

  function itemGroupStatus(items, keywords) {
    const matched = items.filter(item => keywords.some(key => String(item.name || '').includes(key)));
    if (!matched.length) return 'warn';
    if (matched.some(item => item.status === 'err')) return 'err';
    if (matched.some(item => item.status === 'warn')) return 'warn';
    return 'done';
  }

  function itemGroupSummary(items, keywords) {
    const matched = items.filter(item => keywords.some(key => String(item.name || '').includes(key)));
    if (!matched.length) return '本次回执未单独返回该项';
    return matched.map(item => {
      const count = Number(item.count || 0) > 0 ? `${item.count}条` : statusLabel(item.status || 'ok');
      return `${item.name || '数据源'} ${count}${item.detail ? `：${item.detail}` : ''}`;
    }).join(' / ');
  }

  function isAnalysisAgent(ev) {
    const text = `${ev.agent || ''} ${ev.label || ''} ${ev.role || ''}`.toLowerCase();
    return text.includes('analysis') || text.includes('量化') || text.includes('因子');
  }

  async function previewRoute() {
    const q = input.value.trim();
    if (!q || running) return;
    running = true;
    setActivePage('meeting');
    refreshActionButtons();
    clearRun();
    $('sessionSummary').textContent = '正在进行低成本路线预检...';
    setLiveStatus('正在预检路线', '只判断分析路径、交易日、缓存就绪度和数据计划，不调用供应商/LLM。', 'active');
    updateRunStep('context', 'active', '读取上下文', '交易日和当前对话记忆');
    updateRunStep('source', 'active', '判断数据路径', '识别市场热点 / 板块问答 / 单票分析');
    setPhase('context', 'active');
    $('meetingClock').textContent = new Date().toLocaleTimeString('zh-CN', { hour12: false });

    try {
      const params = new URLSearchParams({ q, trade_date: $('tradeDate').value, conversation_id: conversationId });
      const res = await fetch('/api/rt/preview?' + params.toString());
      if (!res.ok) throw new Error('HTTP ' + res.status);
      const data = await res.json();
      const runtime = data.runtime_context || {};
      renderSessionMeta({
        trade_date: data.trade_date,
        memory: runtime.memory || {},
      });
      renderSourcePlan(data.data_sources || {});
      renderProgressPlan(data.intent || {}, data.cache_readiness || {});
      $('memoryContext').textContent = data.memory_context || '当前对话没有可召回记忆；记忆只用于延续对话表达，不参与交易决策。';
      renderIntentMeta(data.intent || {});
      renderPreviewDataPlan(data.intent || {}, data.cost_note || '', data.cache_readiness || {});
      appendSystemTurn('低成本预检', data.cost_note || '本次只做路线判定，未启动正式分析。', 'context', 'ok');
      appendSystemTurn('日期规则', `本次使用 ${data.trade_date || '-'}，来源：${tradeDateSourceLabel(data.trade_date_source)}。`, 'context', 'ok');
      appendSystemTurn('记忆预检', data.memory_context || '当前对话没有可召回记忆。', 'context', data.memory_context ? 'ok' : 'warn');
      appendSystemTurn('预检结论', `${data.intent?.label || '未知路线'} · ${data.intent?.route || '-'}`, 'context', 'ok');
      setPhase('context', 'done');
      updateRunStep('context', 'done', '上下文就绪', `交易日 ${data.trade_date || '-'}；来源 ${tradeDateSourceLabel(data.trade_date_source)}`);
      updateRunStep('source', 'done', '路线已确认', `${data.intent?.label || '未知路线'} · ${data.intent?.route || '-'}`);
      updateRunStep('market', '', '待正式采集', (data.intent?.data_plan || []).join(' / ') || '正式分析后拉取行情数据');
      updateRunStep('news', '', '待正式采集', '正式分析后拉取新闻和事件源');
      updateRunStep('factor', '', '待正式计算', '正式分析拿到日线、资金和短线信号后计算');
      updateRunStep('audit', data.cache_readiness?.status === 'ready' ? 'done' : 'warn', '缓存就绪预检', readinessStatusLabel(data.cache_readiness?.status));
      setLiveStatus('预检完成', `${data.intent?.label || '未知路线'}；正式发送后采集行情、新闻并计算因子。`, 'done');
      $('sessionSummary').textContent = `预检完成：${data.intent?.label || '未知路线'} · 正式发送后才会采集数据`;
    } catch (err) {
      setActivePhaseFailed();
      const message = friendlyNetworkError(err, '预检失败');
      showError(message);
    }
    running = false;
    refreshActionButtons();
  }

  async function send() {
    const q = input.value.trim();
    if (!q || running) return;
    if (!isLiveRunArmed()) {
      appendSystemTurn('正式采集已锁定', `${liveUnlockHint()} 也可以先用预检验证圆桌流程。`, 'context', 'warn');
      return;
    }
    showConfirmToast('正式分析将调用 LLM 和供应商 API，可能产生费用。确认要继续吗？', () => {
      streamRoundtable('/api/rt', q, { clearInput: true, liveConfirmed: true, summary: '正在建立数据上下文...' });
    });
  }

  async function streamRoundtable(endpoint, q, options = {}) {
    running = true;
    abortCtrl = new AbortController();
    setActivePage('meeting');
    if (options.clearInput) {
      input.value = '';
      resizeInput();
    }
    refreshActionButtons();
    clearRun();
    $('sessionSummary').textContent = options.summary || '正在建立数据上下文...';
    setLiveStatus('正式分析启动', options.summary || '正在建立数据上下文...', 'active');
    updateRunStep('context', 'active', '建立上下文', '读取交易日、当前对话记忆和问题意图');
    updateRunStep('source', 'active', '准备数据路径', '缓存优先；不会隐藏触发在线新闻刷新');
    setPhase('context', 'active');
    $('meetingClock').textContent = new Date().toLocaleTimeString('zh-CN', { hour12: false });

    try {
      const payload = {
        q,
        trade_date: $('tradeDate').value,
        conversation_id: conversationId,
        live_confirmed: Boolean(options.liveConfirmed),
        provider: llmProvider ? llmProvider.value : null,
        model: llmModel ? llmModel.value : null,
      };
      const headers = { 'Content-Type': 'application/json' };
      if (llmProvider && llmProvider.value) headers['X-LLM-Provider'] = llmProvider.value;
      if (llmModel && llmModel.value) headers['X-LLM-Model'] = llmModel.value;
      if (llmApiKey && llmApiKey.value) headers['X-LLM-API-Key'] = llmApiKey.value;
      const res = await fetch(endpoint, {
        method: 'POST',
        headers,
        body: JSON.stringify(payload),
        signal: abortCtrl.signal,
      });
      if (!res.ok) throw new Error('HTTP ' + res.status);
      const reader = res.body.getReader();
      const dec = new TextDecoder();
      let buf = '';

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let idx;
        while ((idx = buf.indexOf('\n\n')) !== -1) {
          const block = buf.slice(0, idx);
          buf = buf.slice(idx + 2);
          for (const line of block.split('\n')) {
            if (!line.startsWith('data: ')) continue;
            let ev;
            try { ev = JSON.parse(line.slice(6)); } catch { continue; }
            handle(ev);
          }
        }
      }
    } catch (err) {
      if (err.name !== 'AbortError') {
        const message = friendlyNetworkError(err, '运行失败');
        showError(message);
        setActivePhaseFailed();
      }
    }
    running = false;
    refreshActionButtons();
  }

  async function runAudit() {
    if (running) return;
    if (!isLiveRunArmed()) {
      appendSystemTurn('数据源审计已锁定', `${liveUnlockHint()} 数据源审计会触发供应商采集。`, 'context', 'warn');
      setActivePage('meeting');
      setLiveStatus('数据源审计已锁定', '未完整解锁时不会调用供应商。', 'warn');
      updateRunStep('context', 'warn', '等待采集授权', '勾选授权后再启动数据源审计');
      return;
    }
    showConfirmToast('数据源审计将调用供应商 API 采集实时数据，可能产生费用。确认要继续吗？', () => {
      doRunAudit();
    });
  }

  async function doRunAudit() {
    running = true;
    abortCtrl = new AbortController();
    const btn = $('fetchDataBtn');
    if (btn) {
      btn.disabled = true;
      btn.classList.add('is-loading');
      const label = btn.querySelector('.audit-label');
      if (label) label.textContent = '采集中...';
    }
    refreshActionButtons();
    clearRun();
    setActivePage('data');
    $('sessionSummary').textContent = '正在采集数据并审计数据源...';
    setLiveStatus('正在审计数据源', '按交易日检查行情、板块、资金、新闻、逐票覆盖和供应商缺口。', 'active');
    updateRunStep('context', 'active', '确认交易日', $('tradeDate').value || '使用交易日历默认值');
    updateRunStep('source', 'active', '读取供应商链', '缓存优先，缺口再尝试在线源');
    setPhase('context', 'active');
    $('meetingStatus').textContent = '建立上下文';
    $('meetingClock').textContent = new Date().toLocaleTimeString('zh-CN', { hour12: false });
    try {
      const res = await fetch('/api/rt/audit', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        signal: abortCtrl.signal,
        body: JSON.stringify({
          trade_date: $('tradeDate').value,
          live_confirmed: true,
        }),
      });
      if (!res.ok) throw new Error('HTTP ' + res.status);
      const reader = res.body.getReader();
      const dec = new TextDecoder();
      let buf = '';

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let idx;
        while ((idx = buf.indexOf('\n\n')) !== -1) {
          const block = buf.slice(0, idx);
          buf = buf.slice(idx + 2);
          for (const line of block.split('\n')) {
            if (!line.startsWith('data: ')) continue;
            let ev;
            try { ev = JSON.parse(line.slice(6)); } catch { continue; }
            if (ev.type === 'session_meta') {
              renderSessionMeta(ev);
              appendSystemTurn('上下文确认', `交易日 ${ev.trade_date || '-'}`, 'context', 'ok');
              setPhase('context', 'done');
              updateRunStep('context', 'done', '交易日已确认', `本次审计 ${ev.trade_date || '-'}`);
              updateRunStep('source', 'active', '准备采集', '等待数据源启动事件');
            } else if (ev.type === 'data_start') {
              setPhase('data', 'active');
              $('evidenceStatus').textContent = '采集中';
              setLiveStatus('正在采集数据', ev.msg || '正在检查行情、资金、新闻和覆盖缺口。', 'active');
              updateRunStep('source', 'done', '供应商链已载入', '开始执行缓存/供应商路由');
              updateRunStep('market', 'active', '采集行情与板块', ev.msg || '板块、涨停、资金和市场宽度');
              updateRunStep('news', 'active', '采集新闻事件', '检查个股新闻，缺失时回退到板块新闻');
              updateRunStep('factor', 'active', '整理因子输入', '等待日线、资金和短线信号回执');
            } else if (ev.type === 'data_source') {
              setPhase(ev.phase || 'data', 'done');
              renderDataSource(ev);
              renderEvidenceBoard(ev);
              updateCollectionStepsFromItems(ev.items || [], ev.status || 'ok');
              appendSystemTurn('数据源回执', (ev.msg || '') + ' ' + (ev.items || []).map(i => i.name+ '(' + i.status + ')').join(' / '), 'data', 'ok');
            } else if (ev.type === 'data_quality') {
              renderDataQuality(ev.snapshot || {});
              updateRunStep('audit', runStepStatus(ev.status || 'ok'), '覆盖审计完成', ev.msg || '覆盖评分已生成。');
              setLiveStatus('数据源审计完成', ev.msg || '覆盖评分已生成。', runStepStatus(ev.status || 'ok'));
              appendSystemTurn('数据源审计', ev.msg || '覆盖评分已生成。', 'data', ev.status || 'ok');
            } else if (ev.type === 'audit_complete') {
              setPhase('verdict', 'done');
              $('sessionSummary').textContent = ev.msg || '数据源审计完成。';
              updateRunStep('audit', 'done', '审计完成', '可继续输入问题发起圆桌分析');
              setLiveStatus('审计完成', ev.msg || '数据源审计完成，可继续提问。', 'done');
              appendSystemTurn('审计完成', '可继续输入问题提问。', 'verdict', 'ok');
              // Switch to data source audit tab
              const dataTab = document.querySelector('[data-panel-toggle="data"]');
              if (dataTab) dataTab.click();
            } else if (ev.type === 'error') {
              setActivePhaseFailed();
              showError(ev.message || '数据源审计失败');
              appendSystemTurn('审计失败', ev.message || '未知错误', 'error', 'err');
            }
          }
        }
      }
    } catch (err) {
      if (err.name !== 'AbortError') {
        const message = friendlyNetworkError(err, '审计失败');
        showError(message);
        setActivePhaseFailed();
      }
    }
    running = false;
    if (btn) {
      btn.disabled = false;
      btn.classList.remove('is-loading');
      const label = btn.querySelector('.audit-label');
      if (label) label.textContent = '审计数据源';
    }
    refreshActionButtons();
  }

  function handle(ev) {
    switch (ev.type) {
      case 'session_meta':
        renderSessionMeta(ev);
        appendSystemTurn('上下文确认', `交易日 ${ev.trade_date || '-'}，来源：${tradeDateSourceLabel(ev.trade_date_source)}；当前对话记忆状态已载入。`, 'context', 'ok');
        setPhase('context', 'done');
        updateRunStep('context', 'done', '上下文就绪', `交易日 ${ev.trade_date || '-'}；来源 ${tradeDateSourceLabel(ev.trade_date_source)}`);
        updateRunStep('source', 'active', '等待路线判定', '准备选择 MarketScanner、SectorETF 或单票工作流');
        setLiveStatus('上下文已建立', '正在读取路线判定和数据计划。', 'active');
        break;
      case 'intent_meta':
        renderIntentMeta(ev);
        renderProgressPlan(ev, {});
        updateRunStep('source', 'done', '路线已确认', `${ev.label || ev.intent || '未知路线'} · ${ev.route || '-'}`);
        updateRunStep('market', 'active', '准备采集计划', (ev.data_plan || []).join(' / ') || '等待数据采集启动');
        setLiveStatus('路线已确认', `${ev.label || ev.intent || '未知路线'}；下一步采集数据源。`, 'active');
        appendSystemTurn('路线判定', `${ev.label || ev.intent || '未知路线'} · ${ev.reason || ''}`, 'context', 'ok');
        break;
      case 'memory_context':
        $('memoryContext').textContent = ev.text || '当前对话没有匹配记忆。';
        updateRunStep('context', ev.text ? 'done' : 'warn', '对话记忆完成', ev.text ? '已读取当前对话记忆，仅用于表达上下文' : '当前对话没有匹配记忆');
        appendSystemTurn('对话记忆', ev.text || '当前对话没有匹配记忆。', 'context', ev.text ? 'ok' : 'warn');
        break;
      case 'data_start':
        setPhase('data', 'active');
        $('evidenceStatus').textContent = '采集中';
        $('rtData').innerHTML = `<div class="data-card"><strong>数据采集</strong><span>${esc(ev.msg || '正在准备行情、板块、事件和风控数据。')}</span></div>`;
        setLiveStatus('正在采集数据', ev.msg || '正在准备行情、板块、事件和风控数据。', 'active');
        updateRunStep('source', 'done', '数据路径启动', '已进入后端采集链路');
        if (ev.data_scope === 'sector_etf' || ev.data_scope === 'sector_etf_watchlist') {
          updateRunStep('market', 'active', '正在读取板块证据', '板块强度、排名和宽度，只保留板块宽度摘要');
          updateRunStep('news', 'active', ev.data_scope === 'sector_etf_watchlist' ? '正在运行AutoGen圆桌' : '正在读取板块新闻', ev.data_scope === 'sector_etf_watchlist' ? '默认接入AutoGen；失败即返回错误' : '只看板块级事件');
          updateRunStep('factor', 'active', '正在校验ETF', 'ETF现货、流动性和首选ETF趋势');
          renderEtfProgressFromItems([], 'active');
        } else {
          updateRunStep('market', 'active', '正在搜集行情', ev.msg || '板块、涨停、资金和短线信号');
          updateRunStep('news', 'active', '正在搜集新闻', '等待新闻事件源回执');
          updateRunStep('factor', 'active', '等待因子计算', '行情、资金和短线信号返回后计算');
        }
        appendSystemTurn('数据采集启动', ev.msg || '开始准备行情、板块、事件、资金和风控数据。', 'data', 'active');
        break;
      case 'data_source':
        setPhase(ev.phase || 'data', ev.items?.some(item => item.status === 'err') ? 'failed' : 'done');
        renderDataSource(ev);
        renderEvidenceBoard(ev);
        updateCollectionStepsFromItems(ev.items || [], ev.status || 'ok', ev.data_scope || '');
        appendSystemTurn('数据源回执', dataSourceSummary(ev), ev.phase || 'data', ev.items?.some(item => item.status === 'err') ? 'err' : 'ok');
        break;
      case 'vendor_fallback':
        /* QW-4: vendor 限流 / 不可用 fallback, 屏幕顶部 toast + 日志各一次 */
        showFallbackToast(ev.message || '数据源不可用，已切换备用源。');
        appendLogTurn('供应商回退', ev.message || '数据源已切换。', 'warn');
        break;
      case 'data_quality':
        renderDataQuality(ev.snapshot || {});
        updateRunStep('audit', runStepStatus(ev.status || 'ok'), '覆盖审计完成', ev.msg || '数据源覆盖评分已生成。');
        setLiveStatus('数据覆盖审计完成', ev.msg || '数据源覆盖评分已生成。', runStepStatus(ev.status || 'ok'));
        appendSystemTurn('数据源审计', ev.msg || '数据源覆盖评分已生成。', 'data', ev.status || 'ok');
        break;
      case 'agent_speak':
        /* Phase 2: a real AutoGen ``agent_speak`` always carries a
         * non-empty ``call_id`` (it's the per-message id from
         * TextMessage).  Events without ``call_id`` are either
         * manually-emitted stubs or system placeholders; we drop them
         * so the timeline only shows messages that round-tripped
         * through the AutoGen stream. */
        if (!ev.call_id) {
          return;
        }
        setPhase(ev.phase || fallbackAgentPhase(ev.agent, ev.label), 'active');
        if (isAnalysisAgent(ev)) {
          updateRunStep('factor', 'active', '正在计算因子', ev.text ? compactSpeech(ev.text, 96) : 'Analysis Agent 正在读取行情、资金和事件输入');
          setLiveStatus('正在计算量化因子', `${ev.label || ev.agent || 'Analysis Agent'} 正在处理行情、资金和事件信号。`, 'active');
        } else if ((ev.phase || fallbackAgentPhase(ev.agent, ev.label)) === 'risk') {
          updateRunStep('audit', 'active', '风控复核中', ev.label || ev.agent || 'Risk Agent');
        }
        if ((ev.text || '').trim()) addAgentCard(ev);
        break;
      case 'agent_done':
        markDone(ev);
        if (isAnalysisAgent(ev)) {
          updateRunStep('factor', 'done', '因子计算完成', '量化席位已完成发言');
        }
        break;
      case 'verdict':
        setPhase('discussion', 'done');
        setPhase('risk', 'done');
        setPhase('verdict', 'done');
        /* P0-2: 用 verdict text + metadata 估算 token 消耗, 仅前端参考 */
        const inTok = Number((ev.metadata && ev.metadata.input_tokens) || 0) || Math.max(1, Math.round((ev.text || '').length * 1.6));
        const outTok = Number((ev.metadata && ev.metadata.output_tokens) || 0) || Math.max(1, Math.round((ev.text || '').length * 1.0));
        const model = (ev.metadata && ev.metadata.model) || (llmModel && llmModel.value) || 'deepseek-chat';
        const costSummary = costCalculator.summary(model, inTok, outTok);
        costCalculator.recordRun(model, inTok, outTok);
        const verdictFooter = `<div class="verdict-footer">
          <span class="footer-disclaimer">⚠ 本结论仅为研究输出，不构成交易建议；系统不下单、不接券商接口。</span>
          <span class="footer-cost">${esc(costSummary)}</span>
        </div>`;
        $('rtVerdict').innerHTML = `${renderMetadata(ev.metadata || {})}<div class="verdict-card">${renderMd(ev.text)}</div>${verdictFooter}`;
        $('sessionSummary').textContent = '圆桌完成，已生成最终裁定。';
        updateRunStep('audit', 'done', '最终裁定完成', '结论和行动建议已生成');
        setLiveStatus('圆桌完成', '最终裁定已生成；数据源、新闻、因子和风控状态已记录。', 'done');
        appendSystemTurn('主持人裁定', '所有可用席位发言已归档，最终裁定已生成。', 'verdict', 'ok');
        break;
      case 'market_hotspot_start':
        setLiveStatus('市场热点圆桌启动', ev.msg || '真 AutoGen 4-agent GroupChat 准备就绪', 'active');
        appendSystemTurn('圆桌启动', ev.msg || '真 AutoGen 4-agent GroupChat 准备就绪。', 'context', 'ok');
        break;
      case 'market_hotspot_data':
        setLiveStatus('市场热点数据已就绪', `Top 板块 ${(ev.top_sectors || []).length} 个, ETF 池 ${ev.etf_pool_size || 0} 只`, 'active');
        appendSystemTurn('市场热点数据', `Top 板块 ${(ev.top_sectors || []).length} 个, 候选 ETF ${ev.etf_pool_size || 0} 只。`, 'data', 'ok');
        break;
      case 'etf_recommendation':
        renderEtfRecommendation(ev);
        const etfCount = (ev.items || []).length;
        const fallbackNote = ev.fallback ? ' (走兜底)' : '';
        if (etfCount > 0) {
          updateRunStep('audit', 'done', `ETF 推荐 ${etfCount} 只${fallbackNote}`, `基于真 AutoGen 圆桌裁决`);
          setLiveStatus('ETF 推荐已生成', `${etfCount} 只 ETF 进入推荐池${fallbackNote}; 含免责声明。`, 'done');
          appendSystemTurn('ETF 推荐', `${etfCount} 只 ETF 进入推荐${fallbackNote}。${ev.disclaimer || ''}`, 'verdict', 'ok');
        } else {
          updateRunStep('audit', 'warn', 'ETF 推荐为空', '圆桌未输出有效推荐');
          setLiveStatus('ETF 推荐为空', '圆桌未输出有效推荐, 请检查数据源。', 'warn');
          appendSystemTurn('ETF 推荐', `本次未生成 ETF 推荐; ${ev.disclaimer || ''}`, 'verdict', 'warn');
        }
        break;
      case 'error':
        setActivePhaseFailed();
        showError(ev.message || '未知错误');
        appendSystemTurn('流程中断', ev.message || '未知错误', 'error', 'err');
        break;
    }
  }

  function renderSessionMeta(ev) {
    $('activeTradeDate').textContent = ev.trade_date || '-';
    const memory = ev.memory || {};
    $('memoryConversations').textContent = memory.conversation_entries ?? '-';
    $('conversationBadge').textContent = shortConversationId(conversationId);
    $('sessionSummary').textContent = `已连接 · 交易日 ${ev.trade_date || '-'} · 点击“市场热点”或下方输入问题开始分析`;
  }

  function renderSourcePlan(dataSources) {
    const plan = dataSources?.market_hotspot;
    const target = $('sourcePlan');
    if (!plan) {
      target.innerHTML = '<div class="empty-note">等待任务启动后展示实时数据进度。</div>';
      return;
    }
    target.innerHTML = `<div class="progress-list">
      ${progressRow('source', '数据源', '待启动', '缓存优先；缺口时尝试在线供应商', 'plan')}
      ${progressRow('market', '行情/板块', '待启动', '板块、涨停、资金、市场宽度', 'plan')}
      ${progressRow('news', '新闻', '待启动', '个股新闻不可用时回退到板块/本地缓存', 'plan')}
      ${progressRow('factor', '因子', '待启动', '日线、资金、短线信号返回后计算', 'plan')}
      ${progressRow('audit', '覆盖审计', '待启动', '展示缺口，不再堆供应商内部方法链', 'plan')}
    </div>`;
  }

  function renderProgressPlan(intent = {}, readiness = {}) {
    const target = $('sourcePlan');
    if (!target) return;
    const plan = intent.data_plan || [];
    const readinessText = readiness.status ? readinessStatusLabel(readiness.status) : '等待正式采集';
    if (intent.data_scope === 'sector' || intent.data_scope === 'sector_etf_watchlist') {
      const isWatchlist = intent.data_scope === 'sector_etf_watchlist';
      target.innerHTML = `<div class="progress-list">
        ${progressRow('source', '路线', intent.label || '板块ETF', intent.route || (isWatchlist ? 'WatchlistEngine.run' : 'SectorETFTradingSystem.analyze'), 'ok')}
        ${progressRow('market', '板块证据', plan.filter(item => /板块|宽度|因子|质量/.test(item)).join(' / ') || '板块强度和宽度', `交易日 ${intent.trade_date || $('tradeDate').value || '-'}`, 'plan')}
        ${progressRow('factor', 'ETF映射/趋势', plan.filter(item => /ETF/.test(item)).join(' / ') || 'ETF现货与首选ETF日线', '只校验ETF自身趋势和可交易性', 'plan')}
        ${progressRow('news', isWatchlist ? 'AutoGen圆桌' : '板块新闻', plan.some(item => /AutoGen|新闻|事件/.test(item)) ? plan.filter(item => /AutoGen|新闻|事件/.test(item)).join(' / ') : '板块新闻可为空', isWatchlist ? '默认接入AutoGen；失败即返回错误' : '不做逐票个股新闻覆盖', plan.some(item => /AutoGen|新闻|事件/.test(item)) ? 'plan' : 'warn')}
        ${progressRow('audit', '研究边界', '待正式复核', '只生成观察池和研究报告，不连接券商下单', 'plan')}
      </div>`;
      return;
    }
    target.innerHTML = `<div class="progress-list">
      ${progressRow('source', '路线', intent.label || '已判定', intent.route || '等待路线判定', intent.intent ? 'ok' : 'plan')}
      ${progressRow('market', '正在搜集行情', plan.filter(item => /热点|板块|涨停|资金|市场|日线/.test(item)).join(' / ') || '等待行情任务', `交易日 ${intent.trade_date || $('tradeDate').value || '-'}`, 'plan')}
      ${progressRow('news', '正在搜集新闻', plan.some(item => /新闻|事件/.test(item)) ? '新闻/事件源已列入计划' : '本路线未单列新闻', '拿不到个股新闻时使用本地缓存或板块新闻降级展示', plan.some(item => /新闻|事件/.test(item)) ? 'plan' : 'warn')}
      ${progressRow('factor', '正在计算因子', plan.filter(item => /因子|短线|资金|日线|逐票/.test(item)).join(' / ') || '等待数据返回后计算', '因子不在预检阶段计算', 'plan')}
      ${progressRow('audit', '覆盖审计', readinessText, '正式采集后展示覆盖评分和缺口', readiness.status === 'ready' ? 'ok' : readiness.status ? 'warn' : 'plan')}
    </div>`;
  }

  function progressRow(id, label, title, detail, status = 'plan') {
    return `<article class="progress-row ${esc(status)}" data-progress="${esc(id)}">
      <span>${esc(label)}</span>
      <strong>${esc(title || '-')}</strong>
      <small>${esc(detail || '')}</small>
    </article>`;
  }

  function renderIntentMeta(ev) {
    const panel = $('intentPanel');
    const plan = (ev.data_plan || []).map(item => `<span>${esc(item)}</span>`).join('');
    const targetMeta = [
      ev.target ? `目标: ${ev.target}` : '',
      ev.ticker ? `代码: ${ev.ticker}` : '',
      ev.sector ? `板块: ${ev.sector}` : '',
      ev.trade_date ? `交易日: ${ev.trade_date}` : '',
    ].filter(Boolean);
    panel.className = `intent-panel ${slugify(ev.intent || 'unknown')}`;
    const guard = ev.intent === 'market_hotspot'
      ? `<div class="intent-guard"><strong>全市场热点链路</strong><span>按交易日拉取板块、涨停、资金、新闻和入围候选逐票三层数据；即使问题中出现股票代码，也只作为文本线索，不降级为单票分析。</span></div>`
      : ev.intent === 'watchlist'
        ? `<div class="intent-guard"><strong>ETF观察池主路径</strong><span>统一走 WatchlistEngine；默认接入 AutoGen 圆桌，输出仅为研究观察池，不代表券商下单许可。</span></div>`
        : '';
    panel.innerHTML = `<div class="intent-main">
        <span>路线判定</span>
        <strong>${esc(ev.label || ev.intent || '未知路线')}</strong>
        <small>${esc(ev.reason || '')}</small>
      </div>
      <div class="intent-meta">
        <div><span>数据范围</span><strong>${esc(scopeLabel(ev.data_scope))}</strong></div>
        <div><span>后端方法</span><strong>${esc(ev.route || '-')}</strong></div>
      </div>
      <div class="intent-targets">${targetMeta.map(item => `<span>${esc(item)}</span>`).join('')}</div>
      <div class="intent-plan">${plan}</div>
      ${guard}`;
    const core = document.querySelector('.table-core strong');
    if (core) core.textContent = ev.label || ev.intent || '圆桌进行中';
    $('sessionSummary').textContent = `${ev.label || '路线判定'} · ${ev.reason || ''}`;
  }

  function renderPreviewDataPlan(intent, note, readiness = {}) {
    const planItems = intent.data_plan || [];
    $('rtData').innerHTML = `<div class="preview-card">
        <strong>路线预检完成</strong>
        <span>${esc(note || '预检不会拉取行情或调用模型。')}</span>
        <div class="data-list">${planItems.map(item => `<span class="data-chip plan">${esc(item)}</span>`).join('')}</div>
      </div>`;
    $('evidenceStatus').textContent = '预检完成';
    const readinessItems = readiness.items || [];
    if (readinessItems.length) {
      $('evidenceStatus').textContent = readinessStatusLabel(readiness.status);
      $('evidenceBoard').innerHTML = readinessItems.map(item => {
        const cls = readinessClass(item.status);
        return `<article class="evidence-item ${cls}">
          <span>${esc(readinessItemLabel(item.status))}</span>
          <strong>${esc(item.label || item.id || '缓存项')}</strong>
          <small>${esc(item.detail || (item.count ? `${item.count}条` : ''))}</small>
        </article>`;
      }).join('');
    } else if (!planItems.length) {
      $('evidenceBoard').innerHTML = '<div class="discussion-empty compact">本次路线没有返回数据计划。</div>';
    } else {
      $('evidenceBoard').innerHTML = planItems.map(item => `<article class="evidence-item plan">
        <span>计划</span>
        <strong>${esc(item)}</strong>
        <small>正式发送后采集</small>
      </article>`).join('');
    }
    if (readiness && readiness.status) {
      renderPreviewReadiness(readiness);
    } else {
      $('qualityPanel').className = 'quality-panel is-empty';
      $('qualityPanel').textContent = '预检不生成覆盖评分；正式发送后才会展示 route trace、缓存状态和方法级审计。';
    }
  }

  function renderPreviewReadiness(readiness) {
    const score = Number(readiness.score || 0);
    const cls = readiness.status === 'ready' ? 'ok' : readiness.status === 'degraded' ? 'warn' : 'err';
    const missing = (readiness.missing_required || []).join(' / ');
    const remediation = readiness.remediation || [];
    $('qualityPanel').className = `quality-panel ${cls}`;
    $('qualityPanel').innerHTML = `<div class="quality-score">
        <span>本地缓存就绪度</span>
        <strong>${score}/100</strong>
      </div>
      <div class="quality-facts">
        <div><span>状态</span><strong>${esc(readinessStatusLabel(readiness.status))}</strong></div>
        <div><span>必需项</span><strong>${Number(readiness.required_ok || 0)}/${Number(readiness.required_count || 0)}</strong></div>
        <div><span>交易日</span><strong>${esc(readiness.trade_date || '-')}</strong></div>
        <div><span>缺失项</span><strong>${esc(missing || '-')}</strong></div>
      </div>
      ${remediation.length ? `<div class="quality-actions"><strong>修复建议</strong>${remediation.map(item => `
        <div class="quality-action ${esc(item.level || 'ok')}">
          <span>${esc(item.title || '-')}</span>
          <small>${esc(item.detail || '')}</small>
        </div>`).join('')}</div>` : ''}`;
  }

  function readinessClass(status) {
    if (status === 'missing') return 'missing';
    if (status === 'warn') return 'warn';
    if (status === 'ok') return 'ok';
    return 'plan';
  }

  function readinessItemLabel(status) {
    if (status === 'missing') return '缺失';
    if (status === 'warn') return '偏弱';
    if (status === 'ok') return '就绪';
    return '计划';
  }

  function readinessStatusLabel(status) {
    return ({
      ready: '本地缓存已就绪',
      degraded: '本地缓存覆盖偏弱',
      missing_required: '缺少必需缓存',
    })[status] || status || '预检完成';
  }

  function setPhase(phase, state) {
    const el = document.querySelector(`[data-phase="${phase}"]`);
    if (!el) return;
    if (state === 'active') {
      document.querySelectorAll('.process-step.is-active').forEach(step => step.classList.remove('is-active'));
    }
    el.classList.remove('is-active', 'is-done', 'is-failed');
    if (state === 'active') el.classList.add('is-active');
    if (state === 'done') el.classList.add('is-done');
    if (state === 'failed') el.classList.add('is-failed');
    $('meetingStatus').textContent = phaseLabels[phase] || '圆桌进行中';
  }

  function setActivePhaseFailed() {
    const active = document.querySelector('.process-step.is-active');
    if (active) {
      active.classList.remove('is-active');
      active.classList.add('is-failed');
    }
    $('meetingStatus').textContent = '流程中断';
  }

  function renderDataSource(ev) {
    const chips = (ev.items || []).map(item => {
      const count = item.count > 0 ? ` · ${item.count}条` : '';
      return `<span class="data-chip ${classToken(item.status || 'ok')}">${esc(item.name || '')}${count}</span>`;
    }).join('');
    const rows = (ev.items || []).map(item => {
      const status = item.status || 'ok';
      const count = Number(item.count || 0) > 0 ? `${item.count}条` : '-';
      const detail = item.detail || (status === 'ok' ? '已连接或已有缓存' : '需要复核覆盖');
      return `<div class="data-source-row ${classToken(status)}">
        <strong>${esc(item.name || '数据源')}</strong>
        <span>${esc(statusLabel(status))}</span>
        <small>${esc(count)}</small>
        <small>${esc(detail)}</small>
      </div>`;
    }).join('');
    $('rtData').innerHTML = `
      <div class="data-card">
        <strong>${esc(ev.msg || '数据采集')}</strong>
        <div class="data-list">${chips}</div>
        ${rows ? `<div class="data-source-table">${rows}</div>` : '<span>本次没有返回可展示的数据源明细。</span>'}
      </div>
    `;
  }

  function renderEvidenceBoard(ev) {
    const board = $('evidenceBoard');
    const items = ev.items || [];
    $('evidenceStatus').textContent = items.some(item => item.status === 'err') ? '有异常'
      : items.some(item => item.status === 'warn') ? '需复核'
      : '已覆盖';
    if (!items.length) {
      board.innerHTML = '<div class="discussion-empty compact">本次没有返回可展示的数据源明细。</div>';
      return;
    }
    board.innerHTML = items.map(item => {
      const status = item.status || 'ok';
      const count = Number(item.count || 0);
      const countText = item.detail || (count > 0 ? `${count}条` : status === 'ok' ? '已连接' : '待补充');
      return `<article class="evidence-item ${classToken(status)}">
        <span>${esc(statusLabel(status))}</span>
        <strong>${esc(item.name || '数据源')}</strong>
        <small>${esc(countText)}</small>
      </article>`;
    }).join('');
  }

  function renderDataQuality(snapshot) {
    const panel = $('qualityPanel');
    const score = Number(snapshot.coverage_score || 0);
    const routeStatuses = compactPairs(snapshot.route_statuses || {});
    const routeStages = compactPairs(snapshot.route_stages || {});
    const cacheStatuses = compactPairs(snapshot.cache_statuses || {});
    const gaps = Object.entries(snapshot.stage_method_gaps || {})
      .map(([stage, methods]) => `${stage}: ${(methods || []).join(', ')}`);
    const warnings = snapshot.warnings || [];
    const methodRows = (snapshot.method_rows || []).slice(0, 8);
    const remediation = snapshot.remediation || [];
    const tickerCoverage = snapshot.ticker_coverage || {};
    const meta = snapshot.collection_meta || {};
    const expectedTickers = Number(tickerCoverage.expected_ticker_count || 0);
    const tickerCoverageHtml = expectedTickers ? `<div class="quality-warn ticker-coverage">
        <strong>逐票覆盖</strong>
        <span>日线 ${Number(tickerCoverage.daily_ok || 0)}/${expectedTickers} · 资金 ${Number(tickerCoverage.capital_flow_ok || 0)}/${expectedTickers} · 新闻 ${Number(tickerCoverage.news_ok || 0)}/${expectedTickers}</span>
      </div>` : '';
    const collectionFacts = ['returned_results_only', 'selected_results_all_layers'].includes(meta.coverage_policy) ? `
        <div><span>排名池</span><strong>${Number(meta.ranked_candidate_count || meta.result_count_before_collection || 0)}只</strong></div>
        <div><span>入围池</span><strong>${Number(meta.selected_candidate_count || meta.returned_result_count || 0)}只</strong></div>
        <div><span>返回候选</span><strong>${Number(meta.returned_result_count || 0)}只</strong></div>
        <div><span>逐票采集</span><strong>${Number(meta.collected_ticker_count || 0)}只</strong></div>
        <div><span>覆盖策略</span><strong>${meta.full_selected_candidate_collection ? '入围候选全采集' : '只审计已返回候选'}</strong></div>
        <div><span>采集层</span><strong>${esc((meta.expected_layers_per_ticker || ['daily', 'capital_flow', 'news']).join(' / '))}</strong></div>` : '';
    const scoreClass = score >= 80 ? 'ok' : score >= 50 ? 'warn' : 'err';
    panel.className = `quality-panel ${scoreClass}`;
    panel.innerHTML = `<div class="quality-score">
        <span>覆盖评分</span>
        <strong>${score}/100</strong>
      </div>
      <div class="quality-facts">
        <div><span>供应商尝试</span><strong>${Number(snapshot.route_attempt_count || 0)}次</strong></div>
        <div><span>路由状态</span><strong>${esc(routeStatuses || '-')}</strong></div>
        <div><span>阶段覆盖</span><strong>${esc(routeStages || '-')}</strong></div>
        <div><span>缓存状态</span><strong>${esc(cacheStatuses || '-')}</strong></div>
        ${collectionFacts}
      </div>
      ${gaps.length ? `<div class="quality-warn"><strong>缺失方法</strong><span>${esc(gaps.join(' / '))}</span></div>` : ''}
      ${tickerCoverageHtml}
      ${methodRows.length ? `<div class="quality-methods"><strong>方法明细</strong>${methodRows.map(row => `
        <div class="quality-method ${esc(row.status || 'unknown')}">
          <span>${esc(row.method || '-')}</span>
          <small>${esc(row.status || '-')} · ${Number(row.successes || 0)}/${Number(row.attempts || 0)} · ${esc((row.vendors || []).join(',') || '-')}</small>
        </div>`).join('')}</div>` : ''}
      ${warnings.length ? `<div class="quality-warn"><strong>审计提示</strong><span>${esc(warnings.slice(0, 3).join(' / '))}</span></div>` : ''}
      ${remediation.length ? `<div class="quality-actions"><strong>修复建议</strong>${remediation.map(item => `
        <div class="quality-action ${esc(item.level || 'ok')}">
          <span>${esc(item.title || '-')}</span>
          <small>${esc(item.detail || '')}</small>
        </div>`).join('')}</div>` : ''}`;
    $('evidenceStatus').textContent = score >= 80 ? '覆盖良好' : score >= 50 ? '需复核' : '覆盖不足';
  }

  function dataSourceSummary(ev) {
    const parts = (ev.items || []).map(item => {
      const count = Number(item.count || 0) > 0 ? ` ${item.count}条` : '';
      const status = item.status === 'err' ? '异常' : item.status === 'warn' ? '不足' : '可用';
      return `${item.name || '数据源'}${count}(${status})`;
    });
    return `${ev.msg || '数据采集完成'}${parts.length ? '：' + parts.join(' / ') : ''}`;
  }

  function appendSystemTurn(title, text, phase = 'context', status = 'ok') {
    addLogTurn({ title, text, phase, status });
  }

  function addLogTurn({ title, text, phase = 'context', status = 'ok' }) {
    const list = $('runLogList');
    const empty = $('runLogEmpty');
    if (empty) empty.remove();
    logCount += 1;
    $('logCounter').textContent = `${logCount} 条日志`;
    const el = document.createElement('article');
    el.className = `log-card ${status || 'ok'}`;
    el.innerHTML = `<div class="log-topline">
        <strong>${esc(title || '系统记录')}</strong>
        <span>${phaseLabelShort(phase)} · ${statusText(status, true)} · ${formatClock()}</span>
      </div>
      <div class="log-text">${renderMd(text || '')}</div>`;
    list.appendChild(el);
  }

  function addAgentCard(ev) {
    const name = ev.agent || ev.label || 'Agent';
    const label = ev.label || name;
    const text = ev.text || '';
    if (!text.trim()) return;
    /* Phase 2: prefer the run-level ``status`` (completed / degraded /
     * failed / deterministic_fallback) for colouring so the timeline
     * and seat reflect the health of the underlying AutoGen run, not
     * just the speaker state.  Falls back to the legacy 'speaking'
     * status when no run-level status is present. */
    const runStatus = String(ev.status || '').toLowerCase();
    const statusToneMap = {
      completed: 'speaking',
      degraded: 'warn',
      failed: 'error',
      deterministic_fallback: 'warn',
    };
    const status = runStatus && statusToneMap[runStatus] !== undefined
      ? statusToneMap[runStatus]
      : (ev.status || 'speaking');
    const seat = ensureSpeaker(ev);
    seat.classList.remove('is-done', 'is-warn', 'is-error');
    seat.classList.add('is-active');
    seat.querySelector('.seat-state').textContent = '正在陈述';
    const seatQuote = seat.querySelector('.seat-quote');
    if (seatQuote) seatQuote.textContent = compactSpeech(text, 96);
    syncRoundSeat(ev, status);
    $('activeSpeaker').textContent = `${label} 发言中`;
    addTimelineTurn({
      agent: name,
      label,
      text,
      icon: ev.icon,
      role: ev.role,
      seatId: ev.seat_id,
      phase: ev.phase || fallbackAgentPhase(ev.agent, ev.label),
      status,
      runStatus,
    });
  }

  function addTimelineTurn({ agent, label, text, icon, role = '', seatId = '', phase = '', status = 'speaking', system = false }) {
    const empty = $('discussionEmpty');
    if (empty) empty.remove();
    turnCount += 1;
    const tc = $('turnCounter');
    if (tc) tc.textContent = `${turnCount} 条记录`;
    const slug = eventSlug({ agent, label, seat_id: seatId });
    const el = document.createElement('article');
    /* v2: render as chat-bubble turn; keep .agent-card for legacy selectors & tests */
    el.className = `turn agent-card${system ? ' system-turn' : ''}`;
    el.id = `turn-${turnCount}`;
    el.dataset.agent = slug;
    el.dataset.role = role || (system ? 'system' : 'specialist');
    const badge = (label || agent || 'A').trim().slice(0, 1);
    const stateText = statusText(status, system);
    const agentLine = system ? '主持人 / 系统记录' : [agent, role].filter(Boolean).join(' · ');
    el.innerHTML = `<div class="turn-avatar">${esc(icon || badge)}</div>
      <div class="turn-bubble">
        <div class="turn-meta">
          <span class="turn-name">${esc(label || agent)}</span>
          <span class="turn-time">${formatClock()}</span>
          <span class="turn-state">${stateText}</span>
        </div>
        <div class="turn-text">${renderMd(text || '')}</div>
      </div>
      <span class="turn-index" hidden>${String(turnCount).padStart(2, '0')}</span>`;
    flow.appendChild(el);
    latestTurnByAgent[slug] = el.id;
    el.classList.toggle('thinking', status === 'thinking');
    el.classList.toggle('warn', status === 'warn');
    el.classList.toggle('error', status === 'err');
    el.classList.toggle('is-typing', status === 'thinking');
    el.classList.add('speaking');
    setTimeout(() => el.classList.remove('speaking'), 600);
    flow.scrollTo({ top: flow.scrollHeight, behavior: 'smooth' });
  }

  function markDone(ev) {
    const slug = eventSlug(ev);
    const seat = document.getElementById('seat-' + slug);
    if (seat) {
      seat.classList.remove('is-active');
      seat.classList.add('is-done');
      seat.querySelector('.seat-state').textContent = '完成';
    }
    const el = document.getElementById(latestTurnByAgent[slug] || '');
    if (el && !el.classList.contains('system-turn')) {
      el.classList.add('done');
      el.classList.remove('thinking', 'is-typing');
      const state = el.querySelector('.turn-state');
      if (state) state.textContent = '完成';
    }
    const roundSeat = document.getElementById('round-seat-' + slug);
    if (roundSeat) {
      roundSeat.classList.remove('is-active');
      roundSeat.classList.add('is-done');
      const state = roundSeat.querySelector('.round-seat-state');
      if (state) state.textContent = '完成';
    }
    $('activeSpeaker').textContent = '等待下一席位';
    if ((ev.phase || fallbackAgentPhase(ev.agent, ev.label)) === 'risk') {
      setPhase('risk', 'done');
    }
  }

  function ensureSpeaker(ev) {
    const grid = $('speakerGrid');
    const placeholder = grid.querySelector('.discussion-empty');
    if (placeholder) placeholder.remove();
    const name = ev.agent || ev.label || 'Agent';
    const label = ev.label || name;
    const slug = eventSlug(ev);
    let seat = document.getElementById('seat-' + slug);
    if (!seat) {
      seat = document.createElement('article');
      seat.className = 'speaker-seat';
      seat.id = 'seat-' + slug;
      const badge = (label || name || 'A').trim().slice(0, 1);
      seat.dataset.role = ev.role || 'specialist';
      seat.innerHTML = `<div class="seat-avatar">${esc(ev.icon || badge)}</div>
        <div>
          <strong>${esc(label || name)}</strong>
          <span>${esc([name, ev.role].filter(Boolean).join(' · '))}</span>
        </div>
        <small class="seat-state">待发言</small>
        <p class="seat-quote">等待发言内容。</p>`;
      grid.appendChild(seat);
    }
    return seat;
  }

  function syncRoundSeat(ev, status) {
    const map = $('roundtableMap');
    const slug = eventSlug(ev);
    let seat = document.getElementById('round-seat-' + slug);
    if (!seat) {
      seat = document.createElement('article');
      seat.id = 'round-seat-' + slug;
      seat.className = 'round-seat';
      seat.dataset.role = ev.role || 'specialist';
      const label = ev.label || ev.agent || 'Agent';
      const badge = (label || 'A').trim().slice(0, 1);
      seat.innerHTML = `<div class="round-seat-avatar">${esc(ev.icon || badge)}</div>
        <strong>${esc(label)}</strong>
        <span>${esc(ev.agent || '')}</span>
        <small class="round-seat-state">待发言</small>
        <p class="round-seat-quote">等待发言内容。</p>`;
      map.appendChild(seat);
      layoutRoundSeats();
    }
    seat.classList.remove('is-done');
    seat.classList.add('is-active');
    const state = seat.querySelector('.round-seat-state');
    if (state) state.textContent = status === 'thinking' ? '读取证据' : '陈述观点';
    const quote = seat.querySelector('.round-seat-quote');
    if (quote) quote.textContent = compactSpeech(ev.text || '', 78);
    layoutRoundSeats();
  }

  function layoutRoundSeats() {
    const seats = Array.from(document.querySelectorAll('.round-seat'));
    const count = seats.length;
    if (!count) return;
    const vw = window.innerWidth;
    let radiusX, radiusY;
    if (vw <= 420) {
      return; /* static fallback in CSS */
    } else if (vw <= 620) {
      radiusX = 24;
      radiusY = 20;
    } else if (count <= 4) {
      radiusX = 31;
      radiusY = 28;
    } else {
      radiusX = 37;
      radiusY = 34;
    }
    seats.forEach((seat, index) => {
      const angle = -90 + (360 / count) * index;
      const rad = angle * Math.PI / 180;
      seat.style.left = (50 + Math.cos(rad) * radiusX) + '%';
      seat.style.top = (50 + Math.sin(rad) * radiusY) + '%';
    });
  }

  function eventSlug(ev) {
    if (typeof ev === 'string') return slugify(ev);
    return slugify(ev?.seat_id || ev?.agent || ev?.label || 'agent');
  }

  function slugify(value) {
    return String(value || 'agent')
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9\u4e00-\u9fa5]+/g, '-')
      .replace(/^-+|-+$/g, '') || 'agent';
  }

  function formatClock() {
    return new Date().toLocaleTimeString('zh-CN', { hour12: false, hour: '2-digit', minute: '2-digit', second: '2-digit' });
  }

  function statusText(status, system) {
    if (status === 'thinking') return '处理中';
    if (status === 'warn') return '需复核';
    if (status === 'err') return '异常';
    if (status === 'active') return '进行中';
    if (system) return '记录';
    return '发言中';
  }

  function statusLabel(status) {
    if (status === 'err') return '异常';
    if (status === 'warn') return '不足';
    return '可用';
  }

  function classToken(value) {
    const token = String(value || '').toLowerCase();
    return ['active', 'done', 'err', 'error', 'failed', 'missing', 'ok', 'ready', 'warn'].includes(token)
      ? token
      : 'unknown';
  }

  function friendlyNetworkError(err, prefix = '请求失败') {
    const raw = String(err?.message || err || '未知错误');
    if (/Failed to fetch|NetworkError|network error|Load failed/i.test(raw)) {
      return `${prefix}: 网络连接失败。常见原因是本地后端服务已断开、浏览器中断 SSE 流，或外部新闻/行情供应商不可达；先确认服务仍在运行，再重试审计。`;
    }
    if (/HTTP 5\d\d/.test(raw)) {
      return `${prefix}: 后端执行出错。请查看运行日志中的阶段，优先排查数据源、新闻供应商或因子计算错误。`;
    }
    return `${prefix}: ${raw}`;
  }

  /* ── QW-4: vendor fallback toast (顶部一次性, 6s 自动消失) ── */
  function showFallbackToast(message) {
    if (!message) return;
    /* 去重: 同一条 message 在 6s 内只显示一次 */
    if (showFallbackToast._last === message) return;
    showFallbackToast._last = message;
    setTimeout(() => { showFallbackToast._last = ''; }, 6000);
    const el = document.createElement('div');
    el.className = 'fallback-toast';
    el.setAttribute('role', 'status');
    el.textContent = `⚠ ${message}`;
    document.body.appendChild(el);
    setTimeout(() => el.remove(), 6300);
  }

  /* ── Single source of truth for errors ── */
  /* ── UX: 错误文案翻译表 (常见模式 → 人话) ── */
  const FRIENDLY_ERROR_PATTERNS = [
    [/Failed to fetch|NetworkError|network error|Load failed/i,
      '网络连接失败。常见原因：本地后端服务已断开、浏览器中断 SSE 流，或外部新闻/行情供应商不可达。先确认服务仍在运行，再重试。'],
    [/HTTP\s*5\d\d|Internal Server Error/i,
      '后端执行出错。请打开「运行日志」抽屉查看具体阶段，优先排查数据源、新闻供应商或因子计算。'],
    [/timeout|timed out|ETIMEDOUT/i,
      '请求超时。该轮分析涉及的供应商可能在排队或网络抖动；稍候重试，或先只走预检确认数据源可达。'],
    [/rate[_ ]?limit|429|too many requests/i,
      '供应商限流 (429)。系统已自动切换备用源；如果仍然失败，请稍候几分钟再试，或减少并行请求。'],
    [/auth|401|403|api[_ ]?key|unauthor/i,
      '鉴权失败 (401/403)。请在「LLM 设置」抽屉里检查 API Key 是否正确，以及供应商是否需要额外 Header。'],
    [/insufficient[_ ]?quota|quota|billing/i,
      '账户余额不足。请到供应商后台充值后再发起正式分析（预检不消耗额度）。'],
    [/no data|empty|not found|无数据|无结果/i,
      '数据为空。该问题在当前日期 / 当前数据源下没有结果，可换个交易日或换个角度。'],
    [/json|parse/i,
      '供应商返回的数据格式异常。可能是接口升级或临时故障；请稍候再试，或在运行日志里看原始响应。'],
  ];
  function friendlyError(raw) {
    const text = String(raw || '').trim();
    if (!text) return '未知错误';
    for (const [re, friendly] of FRIENDLY_ERROR_PATTERNS) {
      if (re.test(text)) return `${friendly}（原始信息：${text.length > 60 ? text.slice(0, 60) + '…' : text}）`;
    }
    return text;
  }

  function showError(message) {
    /* Main error area (rtVerdict) is the single source of truth.
       Other areas get a brief reference instead of duplicating the full message. */
    const display = friendlyError(message);
    const brief = display.length > 80 ? display.slice(0, 77) + '…' : display;
    $('rtVerdict').innerHTML = `<div class="verdict-err">${esc(display)}<button class="err-dismiss" data-dismiss-error title="清除错误">&times;</button></div>`;
    $('sessionSummary').textContent = '运行失败，查看裁定区了解详情。';
    setLiveStatus('运行异常', '错误：查看下方裁定区', 'err');
    updateRunStep('audit', 'err', '流程中断', brief);
  }

  function dismissError() {
    $('rtVerdict').innerHTML = '';
    $('sessionSummary').textContent = '错误已清除，可重新开始分析。';
    setLiveStatus('等待任务', '选择快捷任务或在底部输入问题后开始。', '');
    resetRunSteps();
  }
  window.dismissError = dismissError;
  /* delegated handler for inline error-dismiss button (replaces inline onclick) */
  document.addEventListener('click', e => {
    const t = e.target;
    if (t && t.matches && t.matches('[data-dismiss-error]')) dismissError();
  });

  function phaseLabelShort(phase) {
    return ({
      context: '上下文',
      data: '数据',
      discussion: '讨论',
      risk: '风控',
      verdict: '裁定',
      error: '异常',
    })[phase] || '记录';
  }

  function tradeDateSourceLabel(source) {
    return ({
      question: '问题输入日期',
      picker: '日期控件',
      calendar: '交易日历默认值',
    })[source] || source || '未知';
  }

  function scopeLabel(scope) {
    return ({
      market_wide: '全市场',
      sector: '板块',
      sector_etf: '板块ETF',
      sector_etf_watchlist: 'ETF观察池',
      ticker: '单票',
      runtime_health: '运行环境',
    })[scope] || scope || '-';
  }

  function renderMetadata(metadata = {}) {
    if (!metadata || !Object.keys(metadata).length) return '';
    const timings = metadata.timings || {};
    const pairs = [
      ['圆桌引擎', metadata.roundtable_engine || metadata.provider || '-'],
      ['模式', metadata.mode || '-'],
      ['AutoGen请求', String(Boolean(metadata.autogen_requested))],
      ['最终决策应用', String(Boolean(metadata.final_decisions_applied))],
      ['回测参与', String(Boolean(metadata.backtest_used))],
      ['耗时', compactPairs(timings) || '-'],
    ];
    return `<div class="metadata-card">
      <div><span>运行元数据</span><strong>${esc(metadata.provider || metadata.roundtable_engine || 'engine')}</strong></div>
      <small>元数据是机器可读的运行来源、模型/引擎和耗时记录，用于审计，不是交易信号。</small>
      <div class="metadata-grid">${pairs.map(([k, v]) => `<span><em>${esc(k)}</em><strong>${esc(v)}</strong></span>`).join('')}</div>
    </div>`;
  }

  function compactPairs(obj) {
    return Object.entries(obj)
      .map(([key, value]) => `${key}:${value}`)
      .join(' / ');
  }

  function compactSpeech(text, limit) {
    const clean = String(text || '').replace(/\s+/g, ' ').trim();
    if (clean.length <= limit) return clean;
    return clean.slice(0, limit - 1).trim() + '…';
  }

  function phaseIcon(phase, status) {
    if (status === 'err') return '!';
    if (status === 'warn') return '?';
    return ({ context: 'Ctx', data: 'Data', verdict: 'Final', error: 'Err' }[phase] || 'Note');
  }

  function fallbackAgentPhase(name, label) {
    const text = `${name || ''} ${label || ''}`.toLowerCase();
    if (text.includes('risk') || text.includes('风控') || text.includes('风险')) return 'risk';
    if (text.includes('final') || text.includes('decision') || text.includes('裁定')) return 'verdict';
    return 'discussion';
  }

  function renderMd(md) {
    if (!md) return '';
    return esc(md)
      .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
      .replace(/\n- /g, '<br>- ')
      .replace(/\n\n/g, '<br><br>')
      .replace(/\n/g, '<br>');
  }

  function esc(t) {
    const d = document.createElement('div');
    d.textContent = t == null ? '' : String(t);
    return d.innerHTML;
  }

  /* ── etf_recommendation event → 卡片渲染 ── */
  function renderEtfRecommendation(ev) {
    const container = $('etfRecommendationPanel');
    if (!container) return;
    container.hidden = false;
    const items = Array.isArray(ev.items) ? ev.items : [];
    const disclaimer = ev.disclaimer || '本结论仅为研究输出，不构成交易建议; 系统不下单、不接券商接口。';
    const fallback = !!ev.fallback;
    const warnings = Array.isArray(ev.warnings) ? ev.warnings : [];

    if (!items.length) {
      container.innerHTML = `<div class="etf-reco-empty">
          <strong>本次未生成 ETF 推荐</strong>
          <small>${esc(disclaimer)}</small>
        </div>`;
      container.className = 'etf-reco-panel is-empty';
      return;
    }

    const cards = items.map((item, idx) => {
      const code = esc(item.code || '-');
      const name = esc(item.name || '(无名称)');
      const reason = esc(item.reason || '板块热度靠前, 候选 ETF 流动性可接受');
      const sector = esc(item.sector || '-');
      const rank = Number(item.rank || idx + 1);
      return `<article class="etf-reco-card" data-rank="${rank}">
        <header class="etf-reco-head">
          <span class="etf-reco-rank">#${rank}</span>
          <span class="etf-reco-code">${code}</span>
          <span class="etf-reco-name">${name}</span>
        </header>
        <div class="etf-reco-meta"><span>板块</span><strong>${sector}</strong></div>
        <div class="etf-reco-reason">${reason}</div>
      </article>`;
    }).join('');

    const fallbackBadge = fallback
      ? '<span class="etf-reco-fallback">走兜底</span>'
      : '<span class="etf-reco-autogen">真 AutoGen 圆桌</span>';

    const warningsBlock = warnings.length
      ? `<ul class="etf-reco-warnings">${warnings.map(w => `<li>${esc(w)}</li>`).join('')}</ul>`
      : '';

    container.innerHTML = `
      <header class="etf-reco-summary">
        <strong>ETF 推荐 (${items.length} 只)</strong>
        ${fallbackBadge}
        <small>交易日 ${esc(ev.trade_date || '-')}</small>
      </header>
      <div class="etf-reco-grid">${cards}</div>
      ${warningsBlock}
      <footer class="etf-reco-disclaimer">⚠ ${esc(disclaimer)}</footer>
    `;
    container.className = `etf-reco-panel ${fallback ? 'is-fallback' : 'is-autogen'}`;
  }

  async function loadStatus() {
    try {
      const r = await fetch('/api/status');
      const d = await r.json();
      $('statusDot').className = 'status-dot ok';
      $('statusText').textContent = `${d.llm_provider || '-'} · ${d.llm_model || '-'}`;
      renderSessionMeta({
        trade_date: $('tradeDate').value,
        memory: d.memory || {},
      });
      renderSourcePlan(d.data_sources || {});
      resetRunSteps();
    } catch {
      $('statusDot').className = 'status-dot err';
      $('statusText').textContent = '离线';
      setLiveStatus('连接失败', '无法读取运行配置；可检查后端服务或网络状态。', 'err');
    }
  }

  function clearRun() {
    turnCount = 0;
    logCount = 0;
    Object.keys(latestTurnByAgent).forEach(key => delete latestTurnByAgent[key]);
    $('rtData').innerHTML = '';
    $('evidenceStatus').textContent = '待采集';
    $('evidenceBoard').innerHTML = '<div class="discussion-empty compact">数据开始后展示板块、涨停、资金、新闻和供应商状态。</div>';
    $('qualityPanel').className = 'quality-panel is-empty';
    $('qualityPanel').textContent = '等待数据源覆盖评分。';
    $('activeSpeaker').textContent = '等待开会';
    $('roundtableMap').innerHTML = '<div class="table-core"><span>Roundtable</span><strong>等待问题</strong></div>';
    $('speakerGrid').innerHTML = '<div class="discussion-empty compact">等待主持人点名。</div>';
    $('rtFlow').innerHTML = '<div class="discussion-empty" id="discussionEmpty">圆桌启动后，会先显示数据和上下文，再按席位记录每轮发言。</div>';
    $('turnCounter').textContent = '0 条记录';
    $('logCounter').textContent = '0 条日志';
    $('runLogList').innerHTML = '<div class="discussion-empty compact" id="runLogEmpty">运行开始后展示系统日志。</div>';
    $('rtVerdict').innerHTML = '';
    $('sourcePlan').innerHTML = '<div class="empty-note">点击审计或正式分析后，实时显示正在搜集什么数据、新闻和因子。</div>';
    const etfPanel = $('etfRecommendationPanel');
    if (etfPanel) {
      etfPanel.hidden = true;
      etfPanel.className = 'etf-reco-panel';
      etfPanel.innerHTML = '<div class="etf-reco-empty"><strong>ETF 推荐</strong><small>市场热点圆桌会在这里输出 1-3 只 ETF 代码, 并附「不构成交易建议」声明。</small></div>';
    }
    $('memoryContext').textContent = '记忆仅用于延续对话表达，不参与路线判定、候选排序或交易裁定。';
    $('intentPanel').className = 'intent-panel is-empty';
    $('intentPanel').innerHTML = '<div><span>路线判定</span><strong>点击快捷按钮</strong><small>点击上方快捷按钮或输入问题后按 Enter 自动判断分析路线。</small></div>';
    document.querySelectorAll('.process-step').forEach(step => {
      step.classList.remove('is-active', 'is-done', 'is-failed');
    });
    resetRunSteps();
    $('meetingStatus').textContent = '准备启动';
    $('meetingClock').textContent = '--';
  }

  function resetAll() {
    if (running && abortCtrl) abortCtrl.abort();
    running = false;
    clearRun();
    $('sessionSummary').textContent = '点击快捷按钮或输入问题后按 Enter 开始分析。';
    refreshActionButtons();
  }
