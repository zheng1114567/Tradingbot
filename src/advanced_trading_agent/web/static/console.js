  /* v6.5.11: 左栏 tab 化 — 数据准备 / 数据健康 切换 (顶层, 与 initColCollapse 同级). */
  function initDataPanelTabs() {
    const bar = document.querySelector('.v6-col-tabbar');
    if (!bar) return;
    bar.querySelectorAll('.v6-col-tab').forEach((btn) => {
      btn.addEventListener('click', () => {
        const target = btn.dataset.leftTab;
        bar.querySelectorAll('.v6-col-tab').forEach((b) => {
          const active = b === btn;
          b.classList.toggle('is-active', active);
          b.setAttribute('aria-selected', String(active));
        });
        document.querySelectorAll('.v6-col-panel').forEach((p) => {
          p.classList.toggle('is-active', p.dataset.leftPanel === target);
        });
      });
    });
  }

  /* v6.5: 对话式 UI 入口 — 必须在顶层 (Layer 2-F IIFE 之外) 定义,
     否则 L683 等顶层调用会报 "is not defined". */
  function initColCollapse() {
    const shell = $('v6Shell');
    if (!shell) return;
    const left = $('v6ColLeft');
    const right = $('v6ColRight');
    const collapseLeft = $('collapseLeftBtn');
    const collapseRight = $('collapseRightBtn');
    const recallLeft = $('recallLeftBtn');
    const recallRight = $('recallRightBtn');
    const setLeft = (collapsed) => {
      shell.dataset.left = collapsed ? 'collapsed' : 'open';
      if (left) left.style.display = collapsed ? 'none' : '';
      if (recallLeft) recallLeft.hidden = !collapsed;
    };
    const setRight = (collapsed) => {
      shell.dataset.right = collapsed ? 'collapsed' : 'open';
      if (right) right.style.display = collapsed ? 'none' : '';
      if (recallRight) recallRight.hidden = !collapsed;
    };
    if (collapseLeft) collapseLeft.addEventListener('click', () => setLeft(true));
    if (collapseRight) collapseRight.addEventListener('click', () => setRight(true));
    if (recallLeft) recallLeft.addEventListener('click', () => setLeft(false));
    if (recallRight) recallRight.addEventListener('click', () => setRight(false));
    document.addEventListener('keydown', (e) => {
      if (e.target && (e.target.tagName === 'TEXTAREA' || e.target.tagName === 'INPUT')) return;
      if (e.key === '[') setLeft(shell.dataset.left !== 'collapsed');
      else if (e.key === ']') setRight(shell.dataset.right !== 'collapsed');
    });
  }

  function initWelcome() {
    const sendBtn = $('welcomeSendBtn');
    const input = $('welcomeInput');
    const liveArm = $('welcomeLiveArm');
    const chips = document.querySelectorAll('[data-quick]');
    const triggerMainSend = () => {
      const mainSend = $('sendBtn');
      if (mainSend && !mainSend.disabled) mainSend.click();
      else if (typeof previewRoute === 'function') previewRoute();
    };
    if (input && sendBtn) {
      const handler = () => {
        const text = (input.value || '').trim();
        if (!text) return;
        hideWelcome();
        const mainInput = $('input');
        if (mainInput) mainInput.value = text;
        /* v6.5.10: 不在此调 appendUserBubble. streamRoundtable() (在 send() / triggerMainSend() 里
           最终走到) 会统一加 user bubble. 之前这里 + streamRoundtable 各调一次, 出现重复. */
        triggerMainSend();
        input.value = '';
      };
      sendBtn.addEventListener('click', handler);
      input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey) {
          e.preventDefault();
          handler();
        }
      });
    }
    if (liveArm) {
      liveArm.addEventListener('click', () => {
        const next = liveArm.getAttribute('aria-pressed') !== 'true';
        liveArm.setAttribute('aria-pressed', String(next));
        const mainArm = $('liveArm');
        if (mainArm) mainArm.checked = next;
      });
    }
    chips.forEach((chip) => {
      chip.addEventListener('click', () => {
        const quick = chip.dataset.quick;
        const mainInput = $('input');
        const examples = {
          hot_etf: '今天 ETF 板块最热的是哪些？半导体还能追吗？',
          hotspot: '今天市场热点',
          scan: '扫描一下当前板块',
          audit: '数据健康检查',
        };
        if (mainInput) mainInput.value = examples[quick] || chip.textContent;
        hideWelcome();
        /* v6.5.10: 不在此调 appendUserBubble. triggerMainSend → send() → streamRoundtable()
           会统一加 user bubble. 之前这里调一次, streamRoundtable 又调一次, 出现重复. */
        if (quick === 'audit' && typeof runAudit === 'function') runAudit();
        else triggerMainSend();
      });
    });
    /* 初始为空, 确保 welcome 居中状态生效 */
    showWelcome();
  }

  let abortCtrl = null;
  let running = false;
  /* Task 6 (spec 2026-08-06): 记住最后一次提问, 确认 gate 续流时复用. */
  let lastQuestion = '';
  let turnCount = 0;
  let logCount = 0;
  /* v6.3 (issue 0002 S5): 圆桌发言轮次推算 (5 agent roster, 每 5 条算一轮; 自由讨论累加) */
  let agentSpeakCount = 0;
  let currentRound = 0;
  // v6.5: addTimelineTurn 包装的原始引用, 用于把 turn 注入到深度思考块内
  let _origAddTimelineTurn;
  // v3: gate 状态 (提到 IIFE 顶部, 避免函数声明在 let TDZ 里调用)
  let dataGateState = 'checking';
  let dataGateFetchCtrl = null;
  let dataGateFetchTimer = null;
  let dataGateFetchStartedAt = 0;
  let dataGateFailedTickers = [];
  let dataGateVendorStatus = {};
  let dataGateLastFailedVendor = '';
  const latestTurnByAgent = {};
  const conversationStorageKey = 'ata.activeConversationId';
  const sessionLiveArm = 'ata.liveArm';
  const storageOnboardingDone = 'ata.onboardingDone';
  // v6.5: 顶栏 cost pill 已删, 移除对应 storage
  // LLM 设置走 localStorage (跨 tab 持久), 替代原 sessionStorage 关 tab 即清
  const storageLlm = {
    provider: 'ata.llmProvider',
    model: 'ata.llmModel',
    apiKey: 'ata.llmApiKey',
  };
  const API = {
    status: '/api/v1/system/status',
    conversations: '/api/v1/roundtable/conversations',
    roundtablePreview: '/api/v1/roundtable/preview',
    roundtableRun: '/api/v1/roundtable/run',
    roundtableAudit: '/api/v1/roundtable/audit',
  };
  let conversationId = ensureConversationId();
  const $ = id => document.getElementById(id);

  /* ── 0. ErrorBoundary (B-7: 提前到 IIFE 顶部, 覆盖整个文件) ── */
  // B-10: 顶栏 SSE 状态点 (statusDot) 同步 helper — 复用给所有 SSE 入口
  function setStatusDot(kind) {
    const dot = $('statusDot');
    if (!dot) return;
    dot.classList.remove('is-ok', 'is-err', 'is-warn', 'is-pending');
    if (kind) dot.classList.add(kind);
  }
  function showErrorBoundary(message) {
    const banner = $('errorBoundaryBanner');
    const text = $('errorBoundaryText');
    if (!banner || !text) return;
    text.textContent = message || '出错了, 请刷新页面';
    banner.hidden = false;
  }
  function hideErrorBoundary() {
    const banner = $('errorBoundaryBanner');
    if (banner) banner.hidden = true;
  }
  window.addEventListener('error', (e) => {
    // eslint-disable-next-line no-console
    console.error('[ErrorBoundary] window error', e.error || e.message);
    const msg = (e.error && e.error.message) || e.message || '未知错误';
    showErrorBoundary(`出错了: ${msg}`);
  });
  window.addEventListener('unhandledrejection', (e) => {
    // eslint-disable-next-line no-console
    console.error('[ErrorBoundary] unhandled rejection', e.reason);
    const reason = e.reason;
    const msg = (reason && reason.message) || (typeof reason === 'string' ? reason : 'Promise rejection');
    showErrorBoundary(`出错了: ${msg}`);
  });
  const errAction = $('errorBoundaryAction');
  if (errAction) {
    errAction.addEventListener('click', () => {
      window.location.reload();
    });
  }
  const errDismiss = $('errorBoundaryDismiss');
  if (errDismiss) {
    errDismiss.addEventListener('click', hideErrorBoundary);
  }

  const input = $('input');
  const sendBtn = $('sendBtn');
  const previewBtn = $('previewBtn');
  const liveArm = $('liveArm');
  const llmApiKey = $('llmApiKey');
  const apiKeyToggle = $('apiKeyToggle');
  const apiKeyClear = $('apiKeyClear');
  // v6.5: 顶栏 cost pill 已删

  function tradeDateValue(fallback = '') {
    const el = $('tradeDate');
    return el && typeof el.value === 'string' ? el.value : fallback;
  }

  function syncActiveTradeDate(value) {
    const activeTradeDateEl = $('activeTradeDate');
    if (activeTradeDateEl) activeTradeDateEl.textContent = value || '-';
    const scanDateInput = $('scanStreamDate');
    if (scanDateInput && value) scanDateInput.value = value;
  }

  function bindTradeDateInput(defaultValue = '') {
    const el = $('tradeDate');
    if (!el) return;
    if (!el.value) el.value = defaultValue || todayIso();
    syncActiveTradeDate(el.value);
    if (el.dataset.boundTradeDate === '1') return;
    el.dataset.boundTradeDate = '1';
    el.addEventListener('input', () => {
      syncActiveTradeDate(el.value || '-');
      // v6: 同步到 gate 日期输入, 并在交易日变化时重新检查缓存状态
      const gateDate = $('dataGateDate');
      if (gateDate && el.value) gateDate.value = el.value;
    });
    el.addEventListener('change', () => {
      syncActiveTradeDate(el.value || '-');
      const gateDate = $('dataGateDate');
      if (gateDate && el.value) gateDate.value = el.value;
      if (typeof checkDataGate === 'function') checkDataGate();
    });
  }

  function renderTradeDateControl(value) {
    const dateValue = String(value || tradeDateValue(todayIso()) || todayIso()).slice(0, 10);
    return `<div class="intent-trade-date">
      <label for="tradeDate">交易日</label>
      <input type="date" id="tradeDate" class="text-input" aria-label="交易日" value="${esc(dateValue)}" />
    </div>`;
  }

  function apiHeaders(base = {}) {
    // 自动注入 LLM provider/model/api_key 三个 X-LLM-* header:
    //   * Provider 优先读 <select id="llmProvider"> 当前值, 兜底 localStorage.
    //   * Model 同上。
    //   * API Key 走"设置"抽屉里填的 key, 留空时后端会从 os.environ fallback
    //     (DASHSCOPE_API_KEY / DEEPSEEK_API_KEY / ...), 符合"key 在环境变量"的部署习惯。
    const headers = { ...base };
    const providerEl = $('llmProvider');
    const modelEl = $('llmModel');
    const apiKeyEl = $('llmApiKey');
    const provider = (providerEl && providerEl.value.trim())
      || localStorage.getItem('ata.llmProvider')
      || '';
    const model = (modelEl && modelEl.value.trim())
      || localStorage.getItem('ata.llmModel')
      || '';
    const apiKey = (apiKeyEl && apiKeyEl.value.trim())
      || localStorage.getItem('ata.llmApiKey')
      || '';
    if (provider) headers['X-LLM-Provider'] = provider;
    if (model) headers['X-LLM-Model'] = model;
    if (apiKey) headers['X-LLM-API-Key'] = apiKey;
    return headers;
  }

  function normalizeApiKeyInput(value) {
    let text = String(value || '').trim();
    for (let i = 0; i < 2; i += 1) {
      if (text.length >= 2 && text[0] === text[text.length - 1] && ['"', "'", '`'].includes(text[0])) {
        text = text.slice(1, -1).trim();
        continue;
      }
      const parts = text.split(/\s+/, 2);
      if (parts.length === 2 && parts[0].toLowerCase() === 'bearer') {
        text = parts[1].trim();
        continue;
      }
      break;
    }
    return text;
  }

  /* ── 通用 auto-save helper: 实时 (input 事件 + 250ms debounce) + 退出 (change 事件) 写 localStorage ── */
  function _debounce(fn, ms) {
    let t;
    return function (...args) {
      clearTimeout(t);
      t = setTimeout(() => fn.apply(this, args), ms);
    };
  }
  function _flashSaved(inputEl) {
    // 找最近的 .saved-flash 兄弟节点, 加 1.2s 的 is-visible
    const label = inputEl.closest('label') || inputEl.parentElement;
    if (!label) return;
    const flash = label.querySelector('.saved-flash');
    if (!flash) return;
    flash.classList.add('is-visible');
    clearTimeout(flash._hideTimer);
    flash._hideTimer = setTimeout(() => flash.classList.remove('is-visible'), 1200);
  }
  function _autoSaveLlm(inputEl, storageKey, onChange) {
    if (!inputEl) return;
    const stored = localStorage.getItem(storageKey);
    if (stored !== null) inputEl.value = stored;
    const persist = () => {
      const v = (inputEl.value || '').trim();
      if (v) localStorage.setItem(storageKey, v);
      else localStorage.removeItem(storageKey);
      _flashSaved(inputEl);
      if (onChange) onChange(v);
    };
    inputEl.addEventListener('input', _debounce(persist, 250));
    inputEl.addEventListener('change', persist);
  }

  /* ── QW-2: 持久化 Live arm (sessionStorage, 关 tab 清) ── */
  if (liveArm) {
    const stored = sessionStorage.getItem(sessionLiveArm);
    if (stored === '1') liveArm.checked = true;
    else liveArm.checked = false;
  }

  /* ── QW-1: 持久化 LLM 三件套 (provider / model / apiKey), 实时自动保存到 localStorage ── */
  _autoSaveLlm($('llmApiKey'), storageLlm.apiKey);
  _autoSaveLlm($('llmProvider'), storageLlm.provider, (providerVal) => {
    // provider 变了之后, 自动把 model 设为该 provider 的 default 并同步保存
    const modelEl = $('llmModel');
    if (!modelEl || !providerVal) return;
    // MODEL_DEFAULTS 在 100 行后才定义, 这里 lazy 取
    const defaults = (typeof MODEL_DEFAULTS !== 'undefined') ? MODEL_DEFAULTS : {};
    const defaultModel = defaults[providerVal];
    if (defaultModel && modelEl.value.trim() === '') {
      modelEl.value = defaultModel;
      localStorage.setItem(storageLlm.model, defaultModel);
      _flashSaved(modelEl);
    }
  });
  _autoSaveLlm($('llmModel'), storageLlm.model);

  if (apiKeyToggle && llmApiKey) {
    apiKeyToggle.addEventListener('click', () => {
      llmApiKey.type = llmApiKey.type === 'password' ? 'text' : 'password';
      apiKeyToggle.textContent = llmApiKey.type === 'password' ? '👁' : '🙈';
    });
  }
  if (apiKeyClear && llmApiKey) {
    apiKeyClear.addEventListener('click', () => {
      llmApiKey.value = '';
      llmApiKey.type = 'password';
      if (apiKeyToggle) apiKeyToggle.textContent = '👁';
      localStorage.removeItem(storageLlm.apiKey);
      _flashSaved(llmApiKey);
      llmApiKey.focus();
    });
  }
  if (liveArm) {
    liveArm.addEventListener('change', () => {
      sessionStorage.setItem(sessionLiveArm, liveArm.checked ? '1' : '0');
    });
  }

  /* ── P0-2: 成本数据回流 — 前端价格表 + 当日累计 (localStorage) ── */
  const COST_PRICES = {
    'qwen-turbo':              { input: 0.3,  output: 0.6, label: 'qwen-turbo' },
    'qwen-plus':               { input: 0.8,  output: 2.0, label: 'qwen-plus' },
    'qwen-max':                { input: 20.0, output: 60.0, label: 'qwen-max' },
    'deepseek-chat':           { input: 1.0,  output: 2.0, label: 'deepseek' },
    'deepseek-reasoner':       { input: 4.0,  output: 16.0, label: 'deepseek-r' },
    'MiniMax-Text-01':         { input: 0.5,  output: 1.5, label: 'minimax' },
    'MiniMax-M1':              { input: 1.0,  output: 3.0, label: 'minimax-m1' },
    'MiniMax-M2':              { input: 2.0,  output: 8.0, label: 'minimax-m2' },
    'gpt-4o':                  { input: 15.0, output: 60.0, label: 'gpt-4o' },
    'gpt-4o-mini':             { input: 1.0,  output: 4.0, label: 'gpt-4o-mini' },
    'moonshot-v1-8k':          { input: 12.0, output: 12.0, label: 'kimi' },
    'glm-4-flash':             { input: 0.1,  output: 0.1, label: 'glm-flash' },
    'claude-3-5-haiku-latest': { input: 5.0,  output: 25.0, label: 'claude' },
  };
  /* v6.5.11: 根据当前 model 更新 welcome 成本提示 */
  function updateWelcomeCostHint() {
    const hint = $('welcomeCostHint');
    if (!hint) return;
    const model = (llmModel && llmModel.value.trim()) || MODEL_DEFAULTS[llmProvider.value] || 'deepseek-chat';
    const price = COST_PRICES[model] || COST_PRICES['deepseek-chat'];
    const avgCost = ((price.input + price.output) / 2).toFixed(3);
    hint.textContent = `默认只预检 · ¥${avgCost}/k 起`;
  }
  const costCalculator = {
    /* input/output tokens → ¥ (按 model 价格, 缺省 deepseek-chat) */
    estimate(model, inputTokens, outputTokens) {
      const price = COST_PRICES[model] || COST_PRICES['deepseek-chat'];
      const i = (Number(inputTokens) || 0) / 1_000_000 * price.input;
      const o = (Number(outputTokens) || 0) / 1_000_000 * price.output;
      return i + o;
    },
    /* v6.5: 顶栏 cost pill 已删, verdict footer 用的本次消耗摘要 */
    summary(model, inputTokens, outputTokens) {
      const cost = this.estimate(model, inputTokens, outputTokens);
      const inK = (Number(inputTokens) || 0) / 1000;
      const outK = (Number(outputTokens) || 0) / 1000;
      return `本次消耗 ¥${cost.toFixed(4)}（in ${inK.toFixed(1)}k / out ${outK.toFixed(1)}k）`;
    },
  };

  const MODEL_DEFAULTS = {
    qwen: 'qwen-turbo',
    deepseek: 'deepseek-chat',
    minimax: 'MiniMax-Text-01',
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
      updateWelcomeCostHint();
    });
    llmModel.addEventListener('input', () => {
      updateWelcomeCostHint();
    });
    // 初始化成本提示
    updateWelcomeCostHint();
  }
  const flow = $('rtFlow');
  // B-13: 5 阶段常量 — 改阶段名只改这一处，避免散落硬编码
  const PHASES = Object.freeze({
    CONTEXT: 'context',
    DATA: 'data',
    DISCUSSION: 'discussion',
    RISK: 'risk',
    VERDICT: 'verdict',
  });
  const PHASE_ORDER = Object.freeze([
    PHASES.CONTEXT, PHASES.DATA, PHASES.DISCUSSION, PHASES.RISK, PHASES.VERDICT,
  ]);
  const phaseLabels = {
    [PHASES.CONTEXT]: '建立上下文',
    [PHASES.DATA]: '采集市场数据',
    [PHASES.DISCUSSION]: '圆桌席位发言',
    [PHASES.RISK]: '风险复核',
    [PHASES.VERDICT]: '生成最终裁定',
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
    const short = shortConversationId(conversationId);
    $('conversationBadge').textContent = short;
    /* v6 (issue 0002 S3): 同步右栏当前会话 ID 显示 */
    const rightSession = $('session-id-display');
    if (rightSession) rightSession.textContent = short;
    resetAll();
    /* v6.5: 新对话 → 清空对话流 + 重新显示 welcome 居中对话框 */
    if (typeof flow !== 'undefined' && flow) flow.innerHTML = '';
    showWelcome();
    $('memoryContext').textContent = '已开启新对话；后续记忆会按这个对话独立保存。';
    appendSystemTurn('新对话', `当前对话 ID: ${short}。记忆只用于对话延续，不参与交易裁定。`, 'context', 'ok');
    // 抽屉若开着, 同步刷新列表, 保持新建项在顶部
    if (document.querySelector('[data-drawer="memory"]')?.classList.contains('is-open')) {
      loadConversations();
    }
    // 右栏历史列表始终刷新
    if (typeof loadMemoryRecents === 'function') loadMemoryRecents();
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

  /* v3.x: 清空记忆 dialog ── */
  function openClearMemoryDialog() {
    const dlg = $('clearMemoryConfirm');
    if (!dlg) return;
    dlg.hidden = false;
    // 焦点放到"确认"按钮 (需要按 Enter 直接执行, 故默认聚焦危险按钮; 用户可 Esc 取消)
    const btn = $('clearMemoryConfirmBtn');
    if (btn) setTimeout(() => btn.focus(), 50);
  }
  function closeClearMemoryDialog() {
    const dlg = $('clearMemoryConfirm');
    if (dlg) dlg.hidden = true;
  }
  async function confirmClearMemory() {
    const btn = $('clearMemoryConfirmBtn');
    const cancelBtn = $('clearMemoryCancelBtn');
    if (btn) btn.disabled = true;
    if (cancelBtn) cancelBtn.disabled = true;
    try {
      const r = await fetch('/api/v1/memory/clear', {
        method: 'DELETE',
        headers: apiHeaders({ Accept: 'application/json' }),
      });
      const env = await r.json();
      const summary = unwrap(env) || {};
      const removed = Number(summary.removed || 0);
      closeClearMemoryDialog();
      // 刷新抽屉 + 复盘 tab 视图
      if (typeof loadConversations === 'function') {
        try { await loadConversations(); } catch (_) { /* ignore */ }
      }
      // v3.1: 主页"最近会话"小卡也要刷新 (清空后变空)
      if (typeof loadMemoryRecents === 'function') {
        try { await loadMemoryRecents(); } catch (_) { /* ignore */ }
      }
      // 复盘 tab body 也要刷新 — 直接触发
      document.querySelectorAll('[data-endpoint]').forEach(async (el) => {
        if (el.dataset.endpoint && el.dataset.endpoint.startsWith('/api/v1/memory/')) {
          try {
            const r2 = await fetch(el.dataset.endpoint, { headers: apiHeaders({ Accept: 'application/json' }) });
            if (r2.ok) {
              const payload = await r2.json();
              const data = (payload && payload.ok && payload.data) ? payload.data : payload;
              // 渲染器由 tabRenderers 决定
              if (typeof tabRenderers === 'object' && tabRenderers[el.dataset.endpoint]) {
                tabRenderers[el.dataset.endpoint](el, data);
              }
            }
          } catch (_) { /* ignore */ }
        }
      });
      showError(`已清空 ${removed} 条记忆`);
    } catch (err) {
      showError('清空失败: ' + (err?.message || err));
    } finally {
      if (btn) btn.disabled = false;
      if (cancelBtn) cancelBtn.disabled = false;
    }
  }

  async function loadConversations() {
    const list = $('conversationList');
    if (!list) return;
    let payload;
    try {
      const res = await fetch(API.conversations, {
        headers: apiHeaders({ Accept: 'application/json' }),
      });
      if (!res.ok) throw new Error('HTTP ' + res.status);
      payload = await res.json();
    } catch (err) {
      list.innerHTML = `<div class="empty-note">${esc(friendlyNetworkError(err, '历史加载失败'))}</div>`;
      return;
    }
    payload = unwrap(payload);
    const items = (payload && payload.items) || [];
    if (!items.length) {
      list.innerHTML = `<div class="empty-note empty-note-stack" id="conversationListEmpty">
        <strong>暂无历史对话</strong>
        <small>还没跑成功过圆桌 — 先在「数据准备」区域点「立即采集」拿到当日数据, 跑一次圆桌后这里会出现记忆。</small>
      </div>`;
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

    /* v6 (issue 0002 S3): 右栏历史对话 — 镜像同步, 简化版 (无展开/删除按钮) */
    const rightList = $('historyList');
    if (rightList) {
      if (!items.length) {
        rightList.innerHTML = `<div class="history-empty">
          <span class="empty-icon" aria-hidden="true">
            <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12c0 4.97-4.03 9-9 9-1.74 0-3.36-.49-4.74-1.34L3 21l1.34-4.26A8.96 8.96 0 0 1 3 12c0-4.97 4.03-9 9-9s9 4.03 9 9z"/></svg>
          </span>
          <strong>暂无历史对话</strong>
          <small>跑一次圆桌后这里会出现记忆。</small>
        </div>`;
      } else {
        rightList.innerHTML = items.map(item => {
          const id = esc(item.id || '');
          const title = esc(item.title || '(空对话)');
          const count = Number(item.count || 0);
          const date = esc(shortDate(item.last_active));
          return `<article class="conv-item" data-conv-id="${id}" data-history-id="${id}" title="${title}">
            <div class="conv-title">${title}</div>
            <div class="conv-meta">${count} 条 · ${date}</div>
          </article>`;
        }).join('');
        rightList.querySelectorAll('[data-history-id]').forEach(btn => {
          btn.addEventListener('click', () => {
            const cid = btn.getAttribute('data-history-id');
            // 点历史卡片: 跳记忆抽屉 + 触发选中(沿用原 conv-item 选中逻辑)
            btn.dispatchEvent(new CustomEvent('history-jump', { bubbles: true, detail: { cid } }));
            // 简化处理: 拉详情后弹个小浮层 (此处只滚动到顶部, 打开抽屉)
            document.querySelector('[data-drawer-trigger="memory"]')?.click();
            setTimeout(() => {
              // 等抽屉打开, 找到同 id 的 .conv-item 触发展开
              const drawerItem = list.querySelector(`[data-conv-id="${CSS.escape(cid)}"] [data-expand]`);
              if (drawerItem) drawerItem.click();
            }, 250);
          });
        });
        // 高亮当前会话 (顶栏 conversationBadge 显示的就是当前)
        const currentBadge = $('conversationBadge');
        if (currentBadge && currentBadge.textContent && currentBadge.textContent !== '—') {
          const currentId = currentBadge.textContent.trim();
          rightList.querySelectorAll('.conv-item').forEach(el => {
            if (el.getAttribute('data-conv-id') === currentId) el.classList.add('is-active');
          });
        }
      }
    }
  }

  async function renderConversationDetail(convId, container) {
    container.innerHTML = `<div class="empty-note">加载中...</div>`;
    try {
      const res = await fetch(`${API.conversations}/${encodeURIComponent(convId)}`, {
        headers: apiHeaders({ Accept: 'application/json' }),
      });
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
      container.innerHTML = `<div class="empty-note">${esc(friendlyNetworkError(err, '历史详情加载失败'))}</div>`;
    }
  }

  async function deleteConversation(convId) {
    if (!convId) return;
    if (!confirm('确定删除这条对话？此操作无法撤销。')) return;
    try {
      const res = await fetch(`${API.conversations}/${encodeURIComponent(convId)}`, {
        method: 'DELETE',
        headers: apiHeaders({ Accept: 'application/json' }),
      });
      if (res.status === 404) {
        alert('该对话已不存在, 刷新列表。');
        await loadConversations();
        return;
      }
      if (!res.ok) throw new Error('HTTP ' + res.status);
    } catch (err) {
      alert(friendlyNetworkError(err, '删除失败'));
      return;
    }
    await loadConversations();
    if (typeof loadMemoryRecents === 'function') loadMemoryRecents();
  }

  const conversationBadgeEl = $('conversationBadge');
  bindTradeDateInput(todayIso());
  const shortId = shortConversationId(conversationId);
  if (conversationBadgeEl) conversationBadgeEl.textContent = shortId;
  /* v6 (issue 0002 S3): 右栏会话 ID 同步初始化 */
  const rightSessionInit = $('session-id-display');
  if (rightSessionInit) rightSessionInit.textContent = shortId;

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
  /* v1.3 (issue 0002 S2): 代码块复制按钮 — 事件代理 (避免每次重渲 rebind) */
  initMdCodeCopy();
  /* v1.3 (issue 0002 S2): 圆桌 grid 自适应布局 (避免椭圆重叠) */
  initRoundtableGrid();
  /* v6.5.11: 左栏数据准备/数据健康 tab */
  initDataPanelTabs();
  /* v6.5: 左/右栏折叠 + 唤回按钮 + 键盘快捷键 ([ / ]) */
  initColCollapse();
  /* v6.5: welcome 对话框事件 (发送按钮 / live arm toggle / 快捷任务) */
  initWelcome();
  /* QW-5: 首次访问 5 步浮层 (localStorage 标记) */
  initOnboarding();
  /* v6: 数据准备 gate — 启动时检查缓存就绪状态 */
  checkDataGate();
  /* v3.1: 加载主页 "最近会话" 缩略卡 */
  if (typeof loadMemoryRecents === 'function') loadMemoryRecents();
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
  $('newConversationBtn')?.addEventListener('click', newConversation);
  /* v6 (issue 0002 S3): 右栏新对话按钮 — 同步走 newConversation */
  $('newConversationBtnRight')?.addEventListener('click', newConversation);
  /* v6: 右栏"全部"按钮 → 打开记忆抽屉 */
  $('openMemoryDrawerBtn')?.addEventListener('click', () => {
    document.querySelector('[data-drawer-trigger="memory"]')?.click();
  });
  $('fetchDataBtn').addEventListener('click', runAudit);
  previewBtn.addEventListener('click', previewRoute);
  sendBtn.addEventListener('click', send);

  /* v6: 数据准备 gate 初始化 */
  const dataGateDateInput = $('dataGateDate');
  if (dataGateDateInput && !dataGateDateInput.value) dataGateDateInput.value = todayIso();
  $('dataGateFetchBtn')?.addEventListener('click', startDataGateFetch);
  $('dataGateRefreshBtn')?.addEventListener('click', startDataGateFetch);
  // v3: 重试数据源按钮 — 调用同一 fetch 函数, 服务端已自动 retry, 这是 UI 兜底
  $('dataGateRetryBtn')?.addEventListener('click', () => {
    startDataGateFetch();
  });
  // Phase 0.7: 5 步进度 (启动/扫描/共享/逐票/完成) 现在可以点击 — 触发整体重跑.
  // 后端 5 步是连贯链路, 不能只跑单步, 所以所有 step 都指向同一个 startDataGateFetch().
  // 视觉/可访问性: 加 role/tabindex 让屏幕阅读器和键盘 Tab 都能触发.
  document.querySelectorAll('.data-gate-step').forEach((el) => {
    if (!el.hasAttribute('role')) el.setAttribute('role', 'button');
    if (!el.hasAttribute('tabindex')) el.setAttribute('tabindex', '0');
    if (!el.getAttribute('aria-label')) {
      const step = el.dataset.step || '';
      const label = el.querySelector('strong')?.textContent || step;
      el.setAttribute('aria-label', `重跑数据采集 — ${label}`);
    }
    el.addEventListener('click', () => {
      startDataGateFetch();
    });
    el.addEventListener('keydown', (e) => {
      // Enter / Space — button 语义
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        startDataGateFetch();
      }
    });
  });
  $('gateBlockerAction')?.addEventListener('click', () => {
    scrollToDataGate();
    const gate = $('dataGate');
    if (gate && gate.dataset.state !== 'ready' && gate.dataset.state !== 'fetching') {
      // 自动启动采集
      startDataGateFetch();
    }
  });
  // 交易日变更: 重新检查 gate 状态 (但不自动采集)
  if (dataGateDateInput) {
    dataGateDateInput.addEventListener('change', () => {
      checkDataGate();
    });
  }
  // v7: 对照模拟器
  cfInitDates();
  $('cfRunBtn')?.addEventListener('click', cfRun);
  $('cfLoadSampleBtn')?.addEventListener('click', cfLoadSample);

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
  // v3.1: 主页"最近会话 → 全部" 按钮: 打开记忆抽屉
  const recentsMore = $('memoryRecentsOpenDrawer');
  if (recentsMore) {
    recentsMore.addEventListener('click', () => {
      if (typeof openConversationDrawer === 'function') openConversationDrawer();
    });
  }
  // v3.x: 清空记忆按钮 (复盘 tab + 抽屉 都绑同一个 handler)
  $('clearMemoryBtn')?.addEventListener('click', () => openClearMemoryDialog());
  $('clearMemoryDrawerBtn')?.addEventListener('click', () => openClearMemoryDialog());
  $('clearMemoryCancelBtn')?.addEventListener('click', () => closeClearMemoryDialog());
  $('clearMemoryConfirmBtn')?.addEventListener('click', () => confirmClearMemory());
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
      // B-6: 不再 textContent 改 btn，icon 显隐由 CSS [data-theme] 控制
      btn.title = t === 'dark' ? '切换浅色' : '切换暗色';
      btn.setAttribute('aria-pressed', t === 'dark' ? 'true' : 'false');
      btn.setAttribute('aria-label', t === 'dark' ? '浅色' : '暗色');
    }
  })();

  function resizeInput() {
    input.style.height = 'auto';
    input.style.height = Math.min(input.scrollHeight, 150) + 'px';
  }

  function refreshActionButtons() {
    const disabled = !input.value.trim() || running;
    const armed = isLiveRunArmed();
    const dataReady = document.body.dataset.dataReady === 'true';
    sendBtn.disabled = disabled || !armed || !dataReady;
    previewBtn.disabled = disabled;
    sendBtn.disabled = disabled || !armed || !dataReady;
    previewBtn.disabled = disabled;
    // B-6: 只改 label textContent，保留 SVG icon
    const sendLabel = sendBtn.querySelector('.send-btn-label');
    if (sendLabel) sendLabel.textContent = armed ? '正式分析' : '需解锁 →';
    sendBtn.classList.toggle('is-locked', !armed);
    sendBtn.classList.toggle('is-locked-data', !dataReady);
    sendBtn.title = !dataReady
      ? '今日无本地缓存：请先在「数据准备」区域点「立即采集」'
      : (!armed ? '请先解锁 live mode' : '');
    if (armed) {
      $('inputFooter').innerHTML = '正式采集已解锁：正式分析会调用供应商/LLM；Shift + Enter 换行。';
    } else {
      $('inputFooter').innerHTML = '<span class="input-hint-locked">成本护栏：默认只预检，正式分析需解锁；按 Enter 预检，勾选左侧后可正式分析</span>';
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
    /* v6 (issue 0002 S3): ?nomodal=1 跳过浮层 (用于截图 / 自动化 / 嵌入) */
    try {
      const sp = new URLSearchParams(window.location.search);
      if (sp.get('nomodal') === '1') {
        try { localStorage.setItem(storageOnboardingDone, '1'); } catch { /* quota */ }
        return;
      }
    } catch { /* ignore */ }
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
    /* 点遮罩关闭 (避免用户被浮层卡住); 点 onboarding-card 不关 */
    const backdrop = modal.querySelector('.onboarding-backdrop');
    const card = modal.querySelector('.onboarding-card');
    if (backdrop) backdrop.addEventListener('click', close);
    if (card) card.addEventListener('click', (e) => e.stopPropagation());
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
    if (status) panel.classList.add(`is-${classToken(status)}`);
    const _lsT = $('liveStatusTitle'); if (_lsT) _lsT.textContent = title || '执行中';
    const _lsD = $('liveStatusDetail'); if (_lsD) _lsD.textContent = detail || '';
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
    if (status) step.classList.add(`is-${classToken(status)}`);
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
    const el = $('sourcePlan');
    if (!el) return;
    el.innerHTML = `<div class="progress-list">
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
    const el = $('sourcePlan');
    if (!el) return;
    el.innerHTML = `<div class="progress-list">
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
    setLiveStatus('正在预检路线', '只判断分析路径、交易日、缓存就绪度和数据计划，不调用供应商/LLM。', 'active');
    updateRunStep('context', 'active', '读取上下文', '交易日和当前对话记忆');
    updateRunStep('source', 'active', '判断数据路径', '识别市场热点 / 板块问答 / 单票分析');
    setPhase('context', 'active');
    $('meetingClock').textContent = new Date().toLocaleTimeString('zh-CN', { hour12: false });

    try {
      const params = new URLSearchParams({ q, trade_date: tradeDateValue(), conversation_id: conversationId });
      let res = await fetch(`${API.roundtablePreview}?${params.toString()}`, {
        headers: apiHeaders({ Accept: 'application/json' }),
      });
      /* v6.5 (对齐后端限流): 预检是廉价 JSON 调用, 收到 429 自动按
         Retry-After 等一次再试, 避免把限流错误甩到用户脸上。
         第二次仍 429 → 落到 catch, friendlyNetworkError 会给出具体提示。 */
      if (res.status === 429) {
        const retryAfter = _readRetryAfterSeconds(res);
        showFallbackToast(`预检被限流, ${retryAfter}秒后自动重试一次…`);
        await new Promise(r => setTimeout(r, retryAfter * 1000));
        res = await fetch(`${API.roundtablePreview}?${params.toString()}`, {
          headers: apiHeaders({ Accept: 'application/json' }),
        });
      }
      if (!res.ok) throw new Error('HTTP ' + res.status);
      const data = unwrap(await res.json());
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
    /* v6: gate 拦截 — 数据未就绪时阻断 send, 引导用户先采集 */
    const gateMsg = gateBlocksSend();
    if (gateMsg) {
      appendSystemTurn('数据准备未完成', gateMsg, 'context', 'warn');
      showError(gateMsg);
      scrollToDataGate();
      return;
    }
    showConfirmToast('正式分析将调用 LLM 和供应商 API，可能产生费用。确认要继续吗？', () => {
      streamRoundtable(API.roundtableRun, q, { clearInput: true, liveConfirmed: true, summary: '正在建立数据上下文...' });
    });
  }

  async function streamRoundtable(endpoint, q, options = {}) {
    running = true;
    abortCtrl = new AbortController();
    lastQuestion = q;
    setActivePage('meeting');
    if (options.clearInput) {
      input.value = '';
      resizeInput();
    }
    refreshActionButtons();
    clearRun();
    /* v6.5: 隐藏 welcome 居中对话框, 同步加用户问题气泡 */
    hideWelcome();
    if (q) {
      const liveArmed = isLiveRunArmed ? isLiveRunArmed() : false;
      appendUserBubble(q, (liveArmed ? '正式分析 · ' : '预检模式 · ') + formatClock());
    }
    setLiveStatus('正式分析启动', options.summary || '正在建立数据上下文...', 'active');
    updateRunStep('context', 'active', '建立上下文', '读取交易日、当前对话记忆和问题意图');
    updateRunStep('source', 'active', '准备数据路径', '缓存优先；不会隐藏触发在线新闻刷新');
    setPhase('context', 'active');
    $('meetingClock').textContent = new Date().toLocaleTimeString('zh-CN', { hour12: false });

    try {
      const payload = {
        q,
        trade_date: tradeDateValue(),
        conversation_id: conversationId,
        live_confirmed: Boolean(options.liveConfirmed),
        provider: llmProvider ? llmProvider.value.trim() : null,
        model: llmModel ? llmModel.value.trim() : null,
      };
      if (options.sessionToken) {
        /* Task 6 (spec 2026-08-06): 确认 gate 续流 — 后端据此直接进圆桌段. */
        payload.session_token = options.sessionToken;
      }
      const headers = apiHeaders({ 'Content-Type': 'application/json' });
      const providerOverride = llmProvider ? llmProvider.value.trim() : '';
      const modelOverride = llmModel ? llmModel.value.trim() : '';
      const apiKeyOverride = llmApiKey ? normalizeApiKeyInput(llmApiKey.value) : '';
      if (providerOverride) headers['X-LLM-Provider'] = providerOverride;
      if (modelOverride) headers['X-LLM-Model'] = modelOverride;
      if (apiKeyOverride) headers['X-LLM-API-Key'] = apiKeyOverride;
      const res = await fetch(endpoint, {
        method: 'POST',
        headers,
        body: JSON.stringify(payload),
        signal: abortCtrl.signal,
      });
      /* v6.5 (对齐后端限流): 圆桌 run 是昂贵 SSE 调用, 不自动重试 — 后端
         可能已经启动 LLM 分析, 重试会重复烧 token。仅捕获 429 → 透传
         retry_after, 让 friendlyNetworkError 给出 "请等候 N 秒再试"。 */
      if (res.status === 429) {
        const err = new Error('HTTP ' + res.status);
        err.retryAfter = _readRetryAfterSeconds(res);
        throw err;
      }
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
    setLiveStatus('正在审计数据源', '按交易日检查行情、板块、资金、新闻、逐票覆盖和供应商缺口。', 'active');
    updateRunStep('context', 'active', '确认交易日', tradeDateValue('使用交易日历默认值') || '使用交易日历默认值');
    updateRunStep('source', 'active', '读取供应商链', '缓存优先，缺口再尝试在线源');
    setPhase('context', 'active');
    const _ms = $('meetingStatus'); if (_ms) _ms.textContent = '建立上下文';
    $('meetingClock').textContent = new Date().toLocaleTimeString('zh-CN', { hour12: false });
    try {
      const res = await fetch(API.roundtableAudit, {
        method: 'POST',
        headers: apiHeaders({ 'Content-Type': 'application/json' }),
        signal: abortCtrl.signal,
        body: JSON.stringify({
          trade_date: tradeDateValue(),
          live_confirmed: true,
        }),
      });
      /* v6.5 (对齐后端限流): 审计 SSE 不能自动重试 (会重复触发 build_cache
         / 供应商采集), 捕获 429 → 透传 retry_after, friendlyNetworkError
         引导用户等候再点。 */
      if (res.status === 429) {
        const err = new Error('HTTP ' + res.status);
        err.retryAfter = _readRetryAfterSeconds(res);
        throw err;
      }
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
            /* Phase 0.7: build_cache progress events (audit path). Render
               into the same shared #buildCacheProgress card as the
               roundtable path so cold-start latency is visible here too. */
            if (
              ev.type === 'build_cache_start' ||
              ev.type === 'build_cache_progress' ||
              ev.type === 'build_cache_heartbeat' ||
              ev.type === 'build_cache_complete' ||
              ev.type === 'build_cache_error'
            ) {
              if (typeof renderBuildCacheProgress === 'function') {
                renderBuildCacheProgress(ev);
              }
              continue;
            }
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
            } else if (ev.type === 'evidence_kpi') {
              if (window.__v5 && window.__v5.renderEvidenceKpi) {
                window.__v5.renderEvidenceKpi(ev.items || []);
              }
              if (window.__v5 && window.__v5.loadDataSourceList) {
                window.__v5.loadDataSourceList();
              }
              if (window.__v5 && window.__v5.loadRiskSnapshot) {
                window.__v5.loadRiskSnapshot();
              }
            } else if (ev.type === 'data_quality') {
              renderDataQuality(ev.snapshot || {});
              updateRunStep('audit', runStepStatus(ev.status || 'ok'), '覆盖审计完成', ev.msg || '覆盖评分已生成。');
              setLiveStatus('数据源审计完成', ev.msg || '覆盖评分已生成。', runStepStatus(ev.status || 'ok'));
              appendSystemTurn('数据源审计', ev.msg || '覆盖评分已生成。', 'data', ev.status || 'ok');
            } else if (ev.type === 'audit_complete') {
              setPhase('verdict', 'done');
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

  /* Phase 0.7: format seconds for the build_cache progress card elapsed
     timer. Kept short (e.g. "47s", "3m25s", "1h12m") so it fits the chip. */
  function formatBuildCacheElapsed(seconds) {
    const s = Number(seconds) || 0;
    if (s < 60) return s + 's';
    if (s < 3600) {
      const m = Math.floor(s / 60);
      const r = s % 60;
      return m + 'm' + (r < 10 ? '0' + r : r) + 's';
    }
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    return h + 'h' + (m < 10 ? '0' + m : m) + 'm';
  }

  /* Phase 0.7: render one build_cache_* event into the progress card.
     State machine: start / progress / heartbeat / complete / error.
     The card uses an indeterminate bar during build; switches to a full
     green bar on complete, red on error. Fades 8s after complete so the
     user gets confirmation without cluttering the panel. */
  /* Task 6 (spec 2026-08-06): 数据准备进度卡可折叠 — summary 常显,
     详情 (进度条/阶段文字) 折叠在 <details> 里, 不占屏幕空间. */
  function wrapBuildCacheCollapsible(card) {
    if (card.dataset.prepCollapsed === '1') return;
    card.dataset.prepCollapsed = '1';
    const details = document.createElement('details');
    details.className = 'prep-progress-details';
    details.open = false;
    const summary = document.createElement('summary');
    summary.textContent = '数据准备中… 点击展开进度';
    details.appendChild(summary);
    while (card.firstChild) details.appendChild(card.firstChild);
    card.appendChild(details);
  }

  /* Task 6: 数据准备 ReAct 报告气泡 (data_report 事件). */
  function renderPrepReport(report, toolCalls) {
    const el = document.createElement('div');
    el.className = 'prep-report';
    const badge = report.status === 'ready' ? '✅' : report.status === 'degraded' ? '⚠️' : '🛑';
    el.innerHTML = `
      <div class="prep-report-head">
        <strong>${badge} 数据准备${report.status === 'ready' ? '就绪' : report.status === 'degraded' ? '部分降级' : '数据不足'}</strong>
        <span class="prep-score">覆盖 ${report.coverage_score}/100</span>
      </div>
      <div class="prep-report-body">${esc(report.summary || '')}</div>
      ${(report.gaps || []).length ? `<div class="prep-report-gaps">缺口: ${esc((report.gaps || []).join('、'))}</div>` : ''}
      ${(toolCalls || []).length ? `<details class="prep-trace"><summary>工具调用轨迹</summary><pre>${esc(JSON.stringify(toolCalls, null, 2))}</pre></details>` : ''}
    `;
    $('rtData').appendChild(el);
  }

  /* Task 6: 确认 gate 卡片 (confirmation_requested 事件). */
  function renderConfirmationGate(sessionToken, coverage) {
    const el = document.createElement('div');
    el.className = 'confirmation-gate';
    const insufficient = coverage.status === 'insufficient';
    el.innerHTML = `
      <div class="confirmation-gate-body">
        ${insufficient
          ? '<strong>⚠️ 数据准备不完整</strong><p>可在输入框输入「重新采集」或「补 XX 数据」后重试。</p>'
          : `<strong>✅ 数据已就绪</strong><p>${esc(coverage.summary || '')}</p>`}
      </div>
      ${insufficient ? '' : `<button class="confirm-btn" data-token="${esc(sessionToken)}">确认，开始圆桌分析</button>`}
    `;
    $('rtData').appendChild(el);
    el.querySelector('.confirm-btn')?.addEventListener('click', () => {
      onConfirmData(sessionToken);
    });
  }

  /* Task 6: 用户点确认 → POST /api/v1/roundtable/confirm → 带 session_token 续流. */
  async function onConfirmData(sessionToken) {
    try {
      const resp = await fetch('/api/v1/roundtable/confirm', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_token: sessionToken }),
      });
      const data = await resp.json();
      if (data.type === 'confirmed') {
        appendSystemTurn('确认成功', '正在续流圆桌分析…', 'context', 'ok');
        streamRoundtable('/api/v1/roundtable/run', lastQuestion, { sessionToken });
      } else {
        appendSystemTurn('确认失败', data.message || '数据准备会话已过期，请重新提问。', 'context', 'err');
      }
    } catch (e) {
      appendSystemTurn('确认失败', String(e), 'context', 'err');
    }
  }

  function renderBuildCacheProgress(ev) {
    const card = $('buildCacheProgress');
    if (!card) return;
    wrapBuildCacheCollapsible(card);
    const elapsedEl = $('buildCacheElapsed');
    const stageEl = $('buildCacheStage');
    const elapsedS = Number(ev.elapsed_s) || 0;
    if (elapsedEl) elapsedEl.textContent = formatBuildCacheElapsed(elapsedS);

    switch (ev.type) {
      case 'build_cache_start':
        card.hidden = false;
        card.classList.remove('is-error', 'is-done', 'is-fading');
        if (stageEl) {
          stageEl.textContent = '启动扫描缓存构建（交易日 ' + (ev.trade_date || '-') + '）…';
        }
        setLiveStatus(
          '正在构建扫描缓存',
          '首次冷启动需要 3-6 分钟，build 完成后所有请求都会很快。',
          'active',
        );
        appendSystemTurn(
          '扫描缓存构建',
          '启动 build_cache：' + (ev.trade_date || '-') + '。前端会持续推送进度。',
          'data',
          'active',
        );
        break;
      case 'build_cache_progress':
        card.hidden = false;
        card.classList.remove('is-error', 'is-done', 'is-fading');
        if (stageEl && ev.stage) stageEl.textContent = ev.stage;
        break;
      case 'build_cache_heartbeat':
        /* Only the elapsed chip updates; the stage text stays put so the
           card does not flicker every 5s. */
        break;
      case 'build_cache_complete':
        card.classList.remove('is-error', 'is-fading');
        card.classList.add('is-done');
        if (stageEl) {
          stageEl.textContent = '✓ 扫描缓存就绪（耗时 ' + formatBuildCacheElapsed(elapsedS) + '）';
        }
        if (ev.worker_alive) {
          /* Worker is still running past the 2s grace join — usually a
             slow vendor — but the cache is ready. Note it for the user. */
          if (stageEl) stageEl.textContent += ' · 兜底进程仍在收尾';
        }
        setLiveStatus(
          '扫描缓存已就绪',
          '后续请求会直接命中缓存。',
          'done',
        );
        appendSystemTurn(
          '扫描缓存就绪',
          'build_cache 用时 ' + formatBuildCacheElapsed(elapsedS) + '。',
          'data',
          'ok',
        );
        /* Fade the card so it does not occupy screen real estate forever
           while still giving a clear "we did the slow work" signal. */
        setTimeout(() => {
          if (!card.classList.contains('is-error')) card.classList.add('is-fading');
        }, 8000);
        break;
      case 'build_cache_error':
        card.classList.remove('is-done', 'is-fading');
        card.classList.add('is-error');
        if (stageEl) {
          stageEl.textContent = '✗ build_cache 失败：' + (ev.message || '未知错误');
        }
        setLiveStatus(
          '扫描缓存构建失败',
          ev.message || '未知错误；将尝试降级路径。',
          'err',
        );
        appendSystemTurn(
          '扫描缓存失败',
          ev.message || '未知错误。',
          'data',
          'err',
        );
        break;
    }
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
      /* Phase 0.7: build_cache progress events (F2 hot-path latency fix).
         Rendered into the #buildCacheProgress card; lives outside #rtData so
         the later data_start handler's innerHTML reset does not wipe it. */
      case 'build_cache_start':
        renderBuildCacheProgress(ev);
        break;
      case 'build_cache_progress':
        renderBuildCacheProgress(ev);
        break;
      case 'build_cache_heartbeat':
        renderBuildCacheProgress(ev);
        break;
      case 'build_cache_complete':
        renderBuildCacheProgress(ev);
        break;
      case 'build_cache_error':
        renderBuildCacheProgress(ev);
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
      /* Task 6 (spec 2026-08-06): 数据准备 ReAct 报告 + 确认 gate + 续流 */
      case 'data_report':
        setPhase('data', ev.report?.status === 'ready' ? 'done' : 'warn');
        appendSystemTurn('数据准备报告', ev.report?.summary || '数据准备完成。', 'data', ev.report?.status === 'ready' ? 'ok' : 'warn');
        renderPrepReport(ev.report || {}, ev.tool_calls || []);
        break;
      case 'confirmation_requested':
        setPhase('data', 'done');
        renderConfirmationGate(ev.session_token, ev.coverage || {});
        break;
      case 'confirmation_accepted':
        appendSystemTurn('已确认', '数据就绪确认通过，开始圆桌分析。', 'context', 'ok');
        break;
      case 'agent_speaking':
        /* Phase 3: LLM is currently generating for this agent. Mark the
         * seat as "正在发言" so the user knows the dashboard is alive
         * even though no text has arrived yet. */
        setActiveSpeaker(ev);
        setPhase(ev.phase || fallbackAgentPhase(ev.agent, ev.label), 'active');
        setLiveStatus(
          `${ev.label || ev.agent || 'Agent'} 正在发言`,
          '等待 LLM 返回...',
          'active',
        );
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
        /* v6.3 (issue 0002 S5): 过滤 system prompt 泄漏 (某些 LLM 会把 system 提示词
           当作首条消息回显; 表现为 text 里同时出现 schema 字段名+硬性约束+中文合约) */
        if (isSystemPromptLeak(ev.text || '')) {
          return;
        }
        /* v6.3: 其他 agent 的纯 JSON 块 (按 prompt 要求输出的 stance JSON) 不在对话流展示 —
           圆桌席位卡片已经用 stance chip 表达立场, JSON 块本身对用户没有信息增量. */
        const _cleanText = stripAgentJson(ev.text || '');
        if (!_cleanText.trim()) {
          /* 整条发言只有 JSON, 不渲染对话流气泡, 但仍把 stance 同步到席位卡片 */
          const _stEv = Object.assign({}, ev, { text: '' });
          syncRoundSeat(_stEv, 'speaking');
          return;
        }
        const _ev2 = Object.assign({}, ev, { text: _cleanText });
        setPhase(ev.phase || fallbackAgentPhase(ev.agent, ev.label), 'active');
        if (isAnalysisAgent(ev)) {
          updateRunStep('factor', 'active', '正在计算因子', compactSpeech(_cleanText, 96));
          setLiveStatus('正在计算量化因子', `${ev.label || ev.agent || 'Analysis Agent'} 正在处理行情、资金和事件信号。`, 'active');
        } else if ((ev.phase || fallbackAgentPhase(ev.agent, ev.label)) === 'risk') {
          updateRunStep('audit', 'active', '风控复核中', ev.label || ev.agent || 'Risk Agent');
        }
        if (_cleanText.trim()) {
          /* v6.3: 推算 round — 5 个 roster agent, 每 5 条 agent_speak 算一轮;
             自由讨论阶段 (round > 1) 数字继续累加. */
          agentSpeakCount += 1;
          const round = Math.ceil(agentSpeakCount / 5);
          if (round !== currentRound) {
            currentRound = round;
            addRoundHeader(round);
          }
          addAgentCard(_ev2);
        }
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
        /* 2026-08-04 圆桌复盘: 收到 verdict 立即把"等待下一席位"置为完成,
         * 否则 22:35 这种半截被中断的流会把 UI 永远卡在 waiting。 */
        {
          const speaker = $('activeSpeaker');
          if (speaker) speaker.textContent = '圆桌已结束';
          document.querySelectorAll('.speaker-seat.is-typing, .speaker-seat.is-active')
            .forEach((s) => {
              s.classList.remove('is-typing', 'is-active');
              s.classList.add('is-done');
              const state = s.querySelector('.seat-state');
              if (state) state.textContent = '完成';
            });
        }
        /* P0-2: 用 verdict text + metadata 估算 token 消耗, 仅前端参考 */
        const inTok = Number((ev.metadata && ev.metadata.input_tokens) || 0) || Math.max(1, Math.round((ev.text || '').length * 1.6));
        const outTok = Number((ev.metadata && ev.metadata.output_tokens) || 0) || Math.max(1, Math.round((ev.text || '').length * 1.0));
        const model = (ev.metadata && ev.metadata.model) || (llmModel && llmModel.value) || 'deepseek-chat';
        const costSummary = costCalculator.summary(model, inTok, outTok);
        // v6.5: costCalculator.recordRun 已删 (顶栏 cost pill 下线, 不再累计 localStorage)
        const _verdictMd = (ev.metadata && ev.metadata.risk_veto)
          ? `<div class="verdict-banner risk-veto">⛔ Risk Agent 否决了所有候选 ETF；本次不输出买入建议。</div>` + renderMd(ev.text)
          : renderMd(ev.text);
        // v6.5.10 (issue 2026-08-06-1648): Risk 否决时, 列出后端算出的低相关板块替代 ETF,
        // 用户不至于「热门被否 → 白等一场」。仅在 metadata.risk_veto_alternatives 非空时渲染.
        const _alts = (ev.metadata && Array.isArray(ev.metadata.risk_veto_alternatives))
          ? ev.metadata.risk_veto_alternatives : [];
        const _altsHtml = _alts.length
          ? `<div class="verdict-alts">
              <div class="verdict-alts-head">
                <span class="verdict-alts-icon" aria-hidden="true">
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polyline points="9 18 15 12 9 6"/></svg>
                </span>
                <strong>Risk 否决 → 低相关反方案</strong>
                <small>同交易日 · 不同板块 · 控制集中度</small>
              </div>
              <ul class="verdict-alts-list">
                ${_alts.map((a) => `
                  <li>
                    <span class="alt-code">${esc(a.code || '-')}</span>
                    <span class="alt-name">${esc(a.name || '')}</span>
                    <span class="alt-sector">${esc(a.sector || '-')}</span>
                    <span class="alt-score">评分 ${Number(a.score || 0).toFixed(1)}</span>
                  </li>`).join('')}
              </ul>
              <p class="verdict-alts-foot">这些都是同交易日其他板块的 ETF, Risk 未明确否决, 仅作为「集中度对冲」思路; 实际配置请走你自己券商 App。</p>
            </div>`
          : '';
        const verdictFooter = `<div class="verdict-footer">
          <span class="footer-disclaimer">⚠ 本结论仅为研究输出，不构成交易建议；系统不下单、不接券商接口。</span>
          ${_terminationBadge(ev.metadata)}
          <span class="footer-cost">${esc(costSummary)}</span>
        </div>`;
        // v6.5: verdict 同时写入对话流 (作为「SystemAgent 总结报告」卡) 和旧 rtVerdict 容器 (兼容)
        const _riskVeto = !!(ev.metadata && ev.metadata.risk_veto);
        const _summaryClass = _riskVeto ? 'summary-report is-veto' : 'summary-report';
        const _summaryHtml = `<div class="${_summaryClass}">
            <div class="summary-head">
              <div class="s-icon">
                <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg>
              </div>
              <strong>SystemAgent · ${_riskVeto ? '裁定被风控覆盖' : '总结报告'}</strong>
              <small>${formatClock()}</small>
            </div>
            <div class="summary-body">${_verdictMd}${_altsHtml}${verdictFooter}</div>
          </div>`;
        appendChatSummary(_summaryHtml);
        $('rtVerdict').innerHTML = `${renderMetadata(ev.metadata || {})}<div class="verdict-card">${_verdictMd}${_altsHtml}</div>${verdictFooter}`;
        if (ev.metadata && ev.metadata.risk_veto) {
          setLiveStatus('Risk 否决', 'Risk Agent 对所有候选 ETF 显式 block；裁定被风控覆盖。', 'warn');
        } else {
          setLiveStatus('圆桌完成', '最终裁定已生成；数据源、新闻、因子和风控状态已记录。', 'done');
        }
        updateRunStep('audit', (ev.metadata && ev.metadata.risk_veto) ? 'warn' : 'done',
          (ev.metadata && ev.metadata.risk_veto) ? 'Risk 否决' : '最终裁定完成',
          (ev.metadata && ev.metadata.risk_veto) ? 'Risk 显式 block 所有候选 ETF' : '结论和行动建议已生成');
        appendSystemTurn(
          '主持人裁定',
          (ev.metadata && ev.metadata.risk_veto)
            ? 'Risk Agent 对所有候选 ETF 显式 block；本次裁定不输出买入建议。'
            : '所有可用席位发言已归档，最终裁定已生成。',
          'verdict',
          (ev.metadata && ev.metadata.risk_veto) ? 'warn' : 'ok');
        /* v3.1: 圆桌完成, 主页"最近会话"小卡要刷新 (新写入的对话进列表) */
        if (typeof loadMemoryRecents === 'function') loadMemoryRecents();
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
        const _riskVetoEarly = !!ev.risk_veto;
        if (etfCount > 0) {
          updateRunStep('audit', 'done', `ETF 推荐 ${etfCount} 只${fallbackNote}`, `基于真 AutoGen 圆桌裁决`);
          setLiveStatus('ETF 推荐已生成', `${etfCount} 只 ETF 进入推荐池${fallbackNote}; 含免责声明。`, 'done');
          appendSystemTurn('ETF 推荐', `${etfCount} 只 ETF 进入推荐${fallbackNote}。${ev.disclaimer || ''}`, 'verdict', 'ok');
        } else {
          const _emptyReason = _riskVetoEarly
            ? 'Risk Agent 对所有候选 ETF 显式 block；不输出 ETF 推荐。'
            : '圆桌未输出有效推荐';
          updateRunStep('audit', 'warn', 'ETF 推荐为空', _emptyReason);
          setLiveStatus('ETF 推荐为空', _emptyReason, 'warn');
          appendSystemTurn('ETF 推荐', `${_emptyReason}; ${ev.disclaimer || ''}`, 'verdict', 'warn');
        }
        break;
      case 'agent_stance':
        renderStanceCards(ev.items || []);
        break;
      case 'error':
        setActivePhaseFailed();
        showError(ev.message || '未知错误');
        appendSystemTurn('流程中断', ev.message || '未知错误', 'error', 'err');
        break;
    }
  }

  // 站队卡片: 每个圆桌 agent 的 support / caution / block 立场
  function renderStanceCards(items) {
    const host = $('stanceBoard');
    if (!host) return;
    const existing = host.querySelector('.stance-card');
    if (existing) existing.remove();
    if (!items || !items.length) return;
    const labelMap = { support: '支持', caution: '谨慎', block: '否决' };
    const rows = items.map(it => {
      const s = classToken(it.stance || 'caution');
      const lbl = labelMap[s] || '谨慎';
      return `<div class="stance-row is-${s}">
        <span class="stance-agent">${esc(it.agent || '')}</span>
        <span class="stance-badge">${lbl}</span>
        <span class="stance-summary">${esc(it.summary || '')}</span>
      </div>`;
    }).join('');
    host.insertAdjacentHTML('afterbegin',
      `<div class="stance-card"><header class="stance-head"><span class="eyebrow">圆桌站队</span><h3>各席位立场</h3></header>${rows}</div>`);
  }

  function renderSessionMeta(ev) {
    $('activeTradeDate').textContent = ev.trade_date || '-';
    const memory = ev.memory || {};
    $('memoryConversations').textContent = memory.conversation_entries ?? '-';
    const short = shortConversationId(conversationId);
    $('conversationBadge').textContent = short;
    /* v6 (issue 0002 S3): 右栏会话 ID 同步 */
    const rightSession = $('session-id-display');
    if (rightSession) rightSession.textContent = short;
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
        ${progressRow('market', '板块证据', plan.filter(item => /板块|宽度|因子|质量/.test(item)).join(' / ') || '板块强度和宽度', `交易日 ${intent.trade_date || tradeDateValue('-')}`, 'plan')}
        ${progressRow('factor', 'ETF映射/趋势', plan.filter(item => /ETF/.test(item)).join(' / ') || 'ETF现货与首选ETF日线', '只校验ETF自身趋势和可交易性', 'plan')}
        ${progressRow('news', isWatchlist ? 'AutoGen圆桌' : '板块新闻', plan.some(item => /AutoGen|新闻|事件/.test(item)) ? plan.filter(item => /AutoGen|新闻|事件/.test(item)).join(' / ') : '板块新闻可为空', isWatchlist ? '默认接入AutoGen；失败即返回错误' : '不做逐票个股新闻覆盖', plan.some(item => /AutoGen|新闻|事件/.test(item)) ? 'plan' : 'warn')}
        ${progressRow('audit', '研究边界', '待正式复核', '只生成观察池和研究报告，不连接券商下单', 'plan')}
      </div>`;
      return;
    }
    target.innerHTML = `<div class="progress-list">
      ${progressRow('source', '路线', intent.label || '已判定', intent.route || '等待路线判定', intent.intent ? 'ok' : 'plan')}
      ${progressRow('market', '正在搜集行情', plan.filter(item => /热点|板块|涨停|资金|市场|日线/.test(item)).join(' / ') || '等待行情任务', `交易日 ${intent.trade_date || tradeDateValue('-')}`, 'plan')}
      ${progressRow('news', '正在搜集新闻', plan.some(item => /新闻|事件/.test(item)) ? '新闻/事件源已列入计划' : '本路线未单列新闻', '拿不到个股新闻时使用本地缓存或板块新闻降级展示', plan.some(item => /新闻|事件/.test(item)) ? 'plan' : 'warn')}
      ${progressRow('factor', '正在计算因子', plan.filter(item => /因子|短线|资金|日线|逐票/.test(item)).join(' / ') || '等待数据返回后计算', '因子不在预检阶段计算', 'plan')}
      ${progressRow('audit', '覆盖审计', readinessText, '正式采集后展示覆盖评分和缺口', readiness.status === 'ready' ? 'ok' : readiness.status ? 'warn' : 'plan')}
    </div>`;
  }

  function progressRow(id, label, title, detail, status = 'plan') {
    return `<article class="progress-row ${classToken(status)}" data-progress="${esc(id)}">
      <span>${esc(label)}</span>
      <strong>${esc(title || '-')}</strong>
      <small>${esc(detail || '')}</small>
    </article>`;
  }

  function renderIntentMeta(ev) {
    const panel = $('intentPanel');
    if (!panel) return; /* v6.2: intent-panel DOM 已下线, 路线判定在 route-bar */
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
    const selectedTradeDate = ev.trade_date || tradeDateValue(todayIso());
    panel.innerHTML = `<div class="intent-main">
        <span>路线判定</span>
        <strong>${esc(ev.label || ev.intent || '未知路线')}</strong>
        <small>${esc(ev.reason || '')}</small>
      </div>
      ${renderTradeDateControl(selectedTradeDate)}
      <div class="intent-meta">
        <div><span>数据范围</span><strong>${esc(scopeLabel(ev.data_scope))}</strong></div>
        <div><span>后端方法</span><strong>${esc(ev.route || '-')}</strong></div>
      </div>
      <div class="intent-targets">${targetMeta.map(item => `<span>${esc(item)}</span>`).join('')}</div>
      <div class="intent-plan">${plan}</div>
      ${guard}`;
    bindTradeDateInput(selectedTradeDate);
    const core = document.querySelector('.table-core strong');
    if (core) core.textContent = ev.label || ev.intent || '圆桌进行中';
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
        <div class="quality-action ${classToken(item.level || 'ok')}">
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
    // P0 fix: base.html 渲染了两条 5 步进度条（.phase-track + .process-track），
    // 用 querySelector 只取第一个会导致下方 process-track 永远不更新。
    const els = document.querySelectorAll(`[data-phase="${phase}"]`);
    if (!els.length) return;
    if (state === 'active') {
      document
        .querySelectorAll('.process-step.is-active, .phase-step.is-active')
        .forEach(step => step.classList.remove('is-active'));
    }
    els.forEach(el => {
      el.classList.remove('is-active', 'is-done', 'is-failed');
      if (state === 'active') el.classList.add('is-active');
      if (state === 'done') el.classList.add('is-done');
      if (state === 'failed') el.classList.add('is-failed');
    });
    const _ms2 = $('meetingStatus'); if (_ms2) _ms2.textContent = phaseLabels[phase] || '圆桌进行中';
  }

  function setActivePhaseFailed() {
    // P0 fix: 同样要清两条进度条上的 active 节点
    const actives = document.querySelectorAll('.process-step.is-active, .phase-step.is-active');
    if (!actives.length) return;
    actives.forEach(active => {
      active.classList.remove('is-active');
      active.classList.add('is-failed');
    });
    const _ms3 = $('meetingStatus'); if (_ms3) _ms3.textContent = '流程中断';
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
        <div class="quality-action ${classToken(item.level || 'ok')}">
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
    /* v6.5: 优先注入到当前 round 的 deep-think body (折叠);
       如果还没建 deep-think (圆桌还没启动), 直接挂 flow 上 (兼容旧路径) */
    const _roundBody = typeof getCurrentRoundBody === 'function' ? getCurrentRoundBody() : null;
    if (_roundBody) {
      _roundBody.appendChild(el);
    } else {
      flow.appendChild(el);
    }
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

  function setActiveSpeaker(ev) {
    /* Phase 3: "正在发言" indicator. Ensure the seat exists, mark it
     * active with a pulsing state, and write a short "等待 LLM..." quote
     * so the user knows the round table is alive even though the LLM
     * has not yet returned a text message. */
    const seat = ensureSpeaker(ev);
    if (!seat) return;
    document.querySelectorAll('.speaker-seat.is-typing').forEach((s) => {
      if (s !== seat) s.classList.remove('is-typing');
    });
    seat.classList.remove('is-done', 'is-warn', 'is-error');
    seat.classList.add('is-active', 'is-typing');
    const state = seat.querySelector('.seat-state');
    if (state) state.textContent = '正在发言';
    const quote = seat.querySelector('.seat-quote');
    if (quote) quote.textContent = '等待 LLM 返回...';
    syncRoundSeat(ev, 'thinking');
    const banner = $('activeSpeaker');
    const label = ev.label || ev.agent || 'Agent';
    if (banner) banner.textContent = `${label} 正在发言`;
  }

  function syncRoundSeat(ev, status) {
    const map = $('roundtableMap');
    const slug = eventSlug(ev);
    const seatMeta = roundSeatMeta(ev);
    let seat = document.getElementById('round-seat-' + slug);
    if (!seat) {
      seat = document.createElement('article');
      seat.id = 'round-seat-' + slug;
      seat.className = 'round-seat';
      seat.dataset.role = ev.role || 'specialist';
      seat.dataset.agent = seatMeta.agent;
      const label = seatMeta.label;
      const badge = (label || 'A').trim().slice(0, 1);
      seat.innerHTML = `<div class="round-seat-avatar">${esc(ev.icon || badge)}</div>
        <strong>${esc(label)}</strong>
        <span>${esc(seatMeta.subtitle)}</span>
        <small class="round-seat-state">待发言</small>
        <div class="round-seat-stance"></div>
        <p class="round-seat-summary">等待发言…</p>`;
      map.appendChild(seat);
      layoutRoundSeats();
    }
    seat.classList.remove('is-done');
    seat.classList.add('is-active');
    // v2 (issue 0002 S1) — NEUTRAL 决策灰显 (ADR-0011 §决策 2 + issue 0002 acceptance 5)
    // 通过 ev.stance === 'neutral' 触发, 颜色 #6c757d 在 app.css .round-seat.is-neutral 定义
    applyRoundSeatStance(seat, ev.stance);
    const state = seat.querySelector('.round-seat-state');
    if (state) state.textContent = status === 'thinking' ? '读取证据' : '陈述观点';
    /* v6.2 (issue 0002 S4): 圆桌席位只显示总结 — 完整发言在下方"对话记录"里 */
    const summary = ev.summary || summarizeForSeat(ev.text || '');
    const sumEl = seat.querySelector('.round-seat-summary');
    if (sumEl) sumEl.textContent = summary || '…';
    /* 立场 chip */
    const stanceEl = seat.querySelector('.round-seat-stance');
    if (stanceEl) {
      const label = stanceLabel(ev.stance);
      stanceEl.textContent = label;
      stanceEl.className = 'round-seat-stance ' + stanceTone(ev.stance);
    }
    layoutRoundSeats();
  }

  /* v6.2: 从长文本中提取短总结 (前 1-2 句, ≤ 60 字) */
  function summarizeForSeat(text) {
    if (!text) return '';
    // 1) 去掉 markdown 标题/代码块/列表符号, 取首段
    const stripped = String(text)
      .replace(/```[\s\S]*?```/g, ' ')   // 去代码块
      .replace(/^#{1,4}\s+/gm, '')       // 去标题
      .replace(/^[-*]\s+/gm, '')         // 去列表
      .replace(/^>\s?/gm, '')            // 去引用
      .replace(/\*\*([^*]+)\*\*/g, '$1') // 去 bold
      .replace(/`([^`]+)`/g, '$1')       // 去 inline code
      .replace(/\s+/g, ' ')
      .trim();
    // 2) 找第一个句号/分号/问号/感叹号 切
    const cut = stripped.match(/^[^。！？;；\n]{1,60}/);
    if (cut) return cut[0].trim();
    return compactSpeech(stripped, 60);
  }

  function stanceLabel(stance) {
    const s = String(stance || '').toLowerCase();
    if (s === 'support' || s === 'upgrade' || s === '买' || s === '推荐') return '推荐';
    if (s === 'caution' || s === 'watch') return '观望';
    if (s === 'block' || s === 'downgrade' || s === 'veto' || s === '拒绝') return '拒绝';
    if (s === 'neutral' || s === '中性') return '中性';
    if (!s) return '';
    return stance;
  }
  function stanceTone(stance) {
    const s = String(stance || '').toLowerCase();
    if (s === 'support' || s === 'upgrade' || s === '买' || s === '推荐') return 'support';
    if (s === 'caution' || s === 'watch') return 'caution';
    if (s === 'block' || s === 'downgrade' || s === 'veto' || s === '拒绝') return 'block';
    if (s === 'neutral' || s === '中性') return 'neutral';
    return '';
  }

  function roundSeatMeta(ev) {
    const raw = String(ev?.agent || ev?.label || '').toLowerCase().replace(/[\s-]+/g, '_');
    const aliases = {
      hotmoney: ['hedger', 'Hedger', '宏观对冲 / 海外联动'],
      hot_money: ['hedger', 'Hedger', '宏观对冲 / 海外联动'],
      hedger: ['hedger', 'Hedger', '宏观对冲 / 海外联动'],
      policy: ['policy', 'Policy', '政策视角'],
      unlock: ['unlock', 'Unlocks', '资金与解禁视角'],
      unlocks: ['unlock', 'Unlocks', '资金与解禁视角'],
      risk: ['risk', 'Risk', '风险视角'],
      risk_manager: ['risk', 'Risk', '风险视角'],
      industry_quality: ['industry_quality', 'Industry Quality', 'Round 1 evidence'],
      etf_microstructure: ['etf_microstructure', 'ETF Microstructure', 'Round 1 evidence'],
    };
    const found = aliases[raw] || ['', ev?.label || ev?.agent || 'Agent', ev?.agent || ''];
    return { agent: found[0] || raw || 'agent', label: found[1], subtitle: found[2] };
  }

  /* v2 (issue 0002 S1) — 根据 Agent 立场应用 round-seat 视觉状态
     stance='neutral' → 灰色 (#6c757d), 提示"数据不足"语义 (ADR-0011)
     stance='downgrade' → 红色 (复用 is-failed)
     stance='upgrade' / 其他 → 不变 (默认 brand 颜色) */
  function applyRoundSeatStance(seat, stance) {
    if (!seat) return;
    // 清掉旧状态, 再按当前 stance 重设
    seat.classList.remove('is-neutral', 'is-failed');
    if (stance === 'neutral' || stance === '中性') {
      seat.classList.add('is-neutral');
    } else if (stance === 'downgrade' || stance === '拒绝') {
      seat.classList.add('is-failed');
    }
  }

  /* v1.3 (issue 0002 S2): 圆桌 grid 自适应布局
     旧实现把 6+ 座位硬塞在椭圆上, 必然撞. 改成 grid 自动列数,
     桌面 4 列 / 平板 3 列 / 手机 2 列, 永远不重叠. */
  function initRoundtableGrid() {
    const map = $('roundtableMap');
    if (!map) return;
    map.classList.add('rt-grid');
    const apply = () => {
      const seats = map.querySelectorAll('.round-seat').length;
      if (!seats) return;
      const vw = window.innerWidth;
      let cols = 4;
      if (vw <= 420) cols = 2;
      else if (vw <= 720) cols = 3;
      else if (vw <= 1024) cols = 3;
      else cols = 4;
      // 最后一个席位如果会让 row 只剩 1 个, 适当减少 cols 让布局更对称
      const rows = Math.ceil(seats / cols);
      const lastRowCount = seats - (rows - 1) * cols;
      if (lastRowCount === 1 && rows > 1) cols = Math.max(2, Math.ceil(seats / (rows - 1)));
      map.style.setProperty('--rt-cols', String(cols));
    };
    apply();
    window.addEventListener('resize', apply);
    // 新席位加入时也要重算
    const observer = new MutationObserver(apply);
    observer.observe(map, { childList: true, subtree: false });
  }

  function layoutRoundSeats() {
    // v1.3 (issue 0002 S2): 旧椭圆布局已废弃, 改由 CSS grid 处理.
    // 保留函数名以兼容旧调用点, 实际工作: 重排 + 复位 inline left/top
    const seats = Array.from(document.querySelectorAll('.round-seat'));
    seats.forEach((s) => {
      s.style.left = '';
      s.style.top = '';
    });
    const map = $('roundtableMap');
    if (map) {
      const vw = window.innerWidth;
      let cols = 4;
      if (vw <= 420) cols = 2;
      else if (vw <= 1024) cols = 3;
      map.style.setProperty('--rt-cols', String(cols));
    }
  }

  /* v1.3 (issue 0002 S2): 代码块复制 — 事件代理在 flow / verdict / log 容器上 */
  function initMdCodeCopy() {
    const targets = ['rtFlow', 'runLog', 'verdictPanel', 'etfRecommendationPanel'];
    const handler = (e) => {
      const btn = e.target.closest && e.target.closest('.md-code-copy');
      if (!btn) return;
      const codeEl = btn.parentElement.nextElementSibling;
      const text = codeEl ? codeEl.innerText : '';
      if (!text) return;
      const showTip = (label) => {
        const old = btn.textContent;
        btn.textContent = label;
        btn.classList.add('is-done');
        setTimeout(() => { btn.textContent = old; btn.classList.remove('is-done'); }, 1200);
      };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(
          () => showTip('已复制'),
          () => showTip('复制失败')
        );
      } else {
        // 退化方案
        const ta = document.createElement('textarea');
        ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
        document.body.appendChild(ta); ta.select();
        try { document.execCommand('copy'); showTip('已复制'); }
        catch { showTip('复制失败'); }
        finally { document.body.removeChild(ta); }
      }
    };
    targets.forEach((id) => {
      const el = $(id);
      if (el) el.addEventListener('click', handler);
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
    return [
      'active', 'block', 'buy', 'caution', 'completed', 'degraded', 'done',
      'empty', 'err', 'error', 'fail', 'failed', 'missing', 'neutral', 'none',
      'ok', 'pending', 'plan', 'ready', 'recommend', 'reject', 'retry', 'sell',
      'speaking', 'support', 'unavailable', 'unknown', 'warn', 'watch',
    ].includes(token)
      ? token
      : 'unknown';
  }

  function _readRetryAfterSeconds(res) {
    const header = parseInt(res.headers.get('Retry-After') || '', 10);
    if (Number.isFinite(header) && header > 0) return Math.min(60, header);
    return 5;
  }

  function friendlyNetworkError(err, prefix = '请求失败') {
    const raw = String(err?.message || err || '未知错误');
    if (/Failed to fetch|NetworkError|network error|Load failed/i.test(raw)) {
      return `${prefix}: 网络连接失败。常见原因是本地后端服务已断开、浏览器中断 SSE 流，或外部新闻/行情供应商不可达；先确认服务仍在运行，再重试审计。`;
    }
    if (/HTTP\s*429/.test(raw)) {
      const seconds = Number(err?.retryAfter) || 0;
      const waitHint = seconds > 0 ? `请等候 ${seconds} 秒后再试` : '请稍候 5–10 秒再试';
      return `${prefix}: 请求频率过高 (后端 per-IP 限流)。${waitHint}，避免 1 分钟内连续点 "正式分析" 或 "数据源审计"。`;
    }
    if (/HTTP\s*40[13]/.test(raw)) {
      return `${prefix}: 请求被后端拒绝。本地部署请确认页面与后端来自同一地址，或刷新页面后重试。`;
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

  /* ── v3.1: 通用 info toast (顶部一次性, 4s 自动消失, 用 ℹ 跟 ⚠ 区分) ──
   * 用途: 采集开始/完成、缓存预检、记忆加载等非错误过程态反馈
   * 跟 showFallbackToast 共享 DOM 容器, 但用不同 class 上色 (CSS 已有 .info-toast) */
  function showInfoToast(message, opts) {
    if (!message) return;
    opts = opts || {};
    const ttl = Number(opts.ttl || 4000);
    const dedupeMs = Number(opts.dedupeMs || ttl);
    /* 去重: 同一条 message 在 ttl 内只显示一次 */
    if (showInfoToast._last === message) return;
    showInfoToast._last = message;
    setTimeout(() => { showInfoToast._last = ''; }, dedupeMs);
    const el = document.createElement('div');
    el.className = 'info-toast';
    el.setAttribute('role', 'status');
    el.textContent = `ℹ ${message}`;
    document.body.appendChild(el);
    setTimeout(() => el.remove(), ttl + 300);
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
      '供应商限流 (429)。系统已自动切换备用源；如果仍然失败，请稍候 1-5 分钟再试，或减少并行请求。'],
    [/AllVendorsRateLimitedError|所有.*供应商.*限流|所有.*vendor.*限流/i,
      '所有数据源都被限流 (HTTP 429)。这是外部数据源整体限流，**不要立刻重试** — 请稍候 1-5 分钟再发起采集，或先只走预检确认市场状态。'],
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

  /* v5: 后端 envelope 是 {ok, data, meta}; 解包让前端代码统一读 data 字段 */
  function unwrap(body) {
    if (body && typeof body === 'object' && 'ok' in body && 'data' in body) {
      return body.data;
    }
    return body;
  }

  function showError(message) {
    /* Main error area (rtVerdict) is the single source of truth.
       Other areas get a brief reference instead of duplicating the full message. */
    const display = friendlyError(message);
    const brief = display.length > 80 ? display.slice(0, 77) + '…' : display;
    $('rtVerdict').innerHTML = `<div class="verdict-err">${esc(display)}<button class="err-dismiss" data-dismiss-error title="清除错误">&times;</button></div>`;
    setLiveStatus('运行异常', '错误：查看下方裁定区', 'err');
    updateRunStep('audit', 'err', '流程中断', brief);
  }

  function dismissError() {
    $('rtVerdict').innerHTML = '';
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

    /* v6.3 (issue 0002 S5): system prompt 泄漏检测 — 某些 LLM 会把 system 提示词作为
     第一条消息回显. 表现为 text 里同时含 schema 字段名+硬性约束/不要 Markdown 包装.
     命中则跳过 addAgentCard. */
  function isSystemPromptLeak(text) {
    if (!text) return false;
    const t = String(text);
    /* 强信号: 出现 moderator schema + code 模板 + 硬性约束三件套之一即可判定. */
    return /etf_recommendations/.test(t)
      || /Auditor 在最后必须输出/.test(t)
      || /不要 Markdown 包装/.test(t)
      || (/5\\d{5}\\.SH/.test(t) && /硬性约束/.test(t));
  }

  /* v6.3: 剥离 agent 文本末尾的纯 JSON 块 (按 prompt 输出的 stance JSON).
     保留 markdown 主体 (text) + 剥掉最后 ```json ... ``` 块. 圆桌席位 chip 已表达立场,
     对话流里再渲染一遍 JSON 是噪声. */
  function stripAgentJson(text) {
    if (!text) return '';
    let s = String(text);
    /* 1) 去掉最后的 ```json ... ``` 块 (含嵌套) */
    s = s.replace(/```(?:json)?\s*\{[\s\S]*?\}\s*```\s*$/i, '');
    /* 2) 兜底: 如果整条只剩 JSON, 也直接剥 */
    s = s.replace(/^\s*\{[\s\S]*\}\s*$/, '');
    return s.trim();
  }

  /* v6.3 → v6.5: 圆桌发言轮次分隔, 升级为「深度思考」折叠块
     圆桌过程是「黑箱推理」, 默认折叠, 用户点开才能看到内部 agent 发言.
     round=1 → 顺序发言 (顺序)
     round>=2 → 自由讨论 (来回来回) */
  function addRoundHeader(round) {
    if (!flow) return;
    const isFirst = round === 1;
    const label = isFirst ? '第 1 轮 · 各席位独立发言'
      : round === 2 ? '第 2 轮 · 自由讨论'
      : `第 ${round} 轮 · 自由讨论`;
    const sublabel = isFirst
      ? '4 位 Agent 按席位依次表态'
      : 'Agent 互相回应 / 反驳 / 补刀';
    const iconClass = isFirst ? 'is-round1' : 'is-round2';
    const el = document.createElement('div');
    el.className = 'deep-think is-open';
    el.dataset.round = String(round);
    el.innerHTML = `
      <div class="deep-think-head" data-deep-think-toggle>
        <div class="deep-think-icon ${iconClass}">
          ${isFirst
            ? '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="8" y1="6" x2="21" y2="6"/><line x1="8" y1="12" x2="21" y2="12"/><line x1="8" y1="18" x2="21" y2="18"/><line x1="3" y1="6" x2="3.01" y2="6"/><line x1="3" y1="12" x2="3.01" y2="12"/><line x1="3" y1="18" x2="3.01" y2="18"/></svg>'
            : '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M17 8h2a2 2 0 0 1 2 2v6a2 2 0 0 1-2 2h-2v4l-4-4H9a2 2 0 0 1-2-2v-1"/><path d="M3 6a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v6a2 2 0 0 1-2 2H5l-4 4V6a2 2 0 0 1 2-2z"/></svg>'}
        </div>
        <div class="deep-think-title">
          <strong>深度思考 · ${label}</strong>
          <small>${sublabel}</small>
        </div>
        <div class="deep-think-meta">
          <span data-deep-think-state>点击收起</span>
        </div>
        <div class="deep-think-chevron">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><polyline points="6 9 12 15 18 9"/></svg>
        </div>
      </div>
      <div class="deep-think-body">
        <div class="deep-think-inner" data-round-body></div>
      </div>`;
    flow.appendChild(el);
    el.querySelector('[data-deep-think-toggle]').addEventListener('click', () => toggleDeepThink(el));
    flow.scrollTo({ top: flow.scrollHeight, behavior: 'smooth' });
  }

  /* v6.5: 深度思考折叠/展开 */
  function toggleDeepThink(card) {
    if (!card) return;
    card.classList.toggle('is-open');
    const state = card.querySelector('[data-deep-think-state]');
    if (state) state.textContent = card.classList.contains('is-open') ? '点击收起' : '点击展开';
  }

  /* v6.5: 把 addTimelineTurn / verdict 等动态内容塞到当前 round 的 deep-think 块内
     (Round 1 顺序发言, Round 2 自由讨论) */
  function getCurrentRoundBody() {
    if (!flow) return null;
    const cards = flow.querySelectorAll('.deep-think[data-round]');
    if (!cards.length) return null;
    /* 取最后一个 round 的 body, 保持连续追加 */
    return cards[cards.length - 1].querySelector('[data-round-body]');
  }

  /* v6.5: addTimelineTurn 内部已直接注入到 deep-think body, 不再需要 wrap */
  function _unusedWrapAddTimelineTurn() {
    // 旧实现, 保留函数以备将来回滚
  }

  /* v6.5: 追加 SystemAgent 总结报告到对话流 */
  function appendChatSummary(html) {
    if (!flow) return;
    const el = document.createElement('div');
    el.className = 'chat-msg chat-msg-assistant';
    el.style.cssText = 'max-width: 720px; margin-left: auto; margin-right: auto; padding: 0 20px 18px;';
    el.innerHTML = `
      <div class="chat-msg-avatar is-system">盾</div>
      <div class="chat-msg-body">
        <div class="chat-msg-name">
          <strong>钱盾</strong>
          <span class="role-tag">主持人 / 总结</span>
        </div>
        ${html}
      </div>`;
    flow.appendChild(el);
    flow.scrollTo({ top: flow.scrollHeight, behavior: 'smooth' });
  }

  /* v6.5: 用户问题气泡 (右侧) */
  function appendUserBubble(text, meta = '') {
    if (!flow) return;
    const el = document.createElement('div');
    el.className = 'msg-user';
    el.innerHTML = `<div>
      <div class="bubble">${esc(text)}</div>
      <div class="bubble-meta">${esc(meta || formatClock())}</div>
    </div>`;
    flow.appendChild(el);
    flow.scrollTo({ top: flow.scrollHeight, behavior: 'smooth' });
  }

  /* v6.5: 切换空状态 welcome 的显示 (在 send 按钮 / 用户开始时隐藏) */
  function hideWelcome() {
    const w = $('chatWelcome');
    if (w) w.hidden = true;
    /* 兼容旧 discussionEmpty 入口 */
    const de = $('discussionEmpty');
    if (de) de.hidden = true;
    /* 切回对话态: 显示 input-bar, rt-flow 恢复 column 流式 */
    document.body.dataset.flowEmpty = 'false';
  }
  function showWelcome() {
    const w = $('chatWelcome');
    if (w) w.hidden = false;
    /* 空状态: 隐藏 input-bar, rt-flow 居中显示 welcome 对话框 */
    document.body.dataset.flowEmpty = 'true';
  }

function renderMetadata(metadata = {}) {
    /* v6.3 (issue 0002 S5): 运行元数据不在 UI 显示 — 元数据是机器可读的审计字段,
       用户从对话流/裁定/风险卡已经能看到结论, 显示一堆 key:value 没有信息增量.
       函数保留以便将来打开 (把这里改成原来 return) 或后端 fallback. */
    if (!metadata || !Object.keys(metadata).length) return '';
    return '';
  }

  /* ADR-0018 PR-2b: 结构化终止徽标. 正常收敛 (moderator_final / 空) 不显示;
     降级/超时/未收敛时给用户一个可见的黄色提示, 避免"圆桌怎么只跑一半"困惑. */
  function _terminationBadge(metadata) {
    if (!metadata) return '';
    const kind = String(metadata.termination_kind || '');
    if (!kind || kind === 'moderator_final' || kind === 'graphflow_ok') return '';
    const map = {
      'max_turns': '圆桌到达轮次上限后收束',
      'fallback': '圆桌降级模式',
      'error': '圆桌异常收束',
      'graphflow_build_error': '圆桌构建失败',
      'moderator_final_json_missing': '主持人未输出终裁, 结论基于已有发言',
    };
    const label = map[kind] || ('圆桌终止: ' + String(kind));
    const safe = String(label).replace(/[&<>"']/g, (c) => (
      {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]
    ));
    return '<span class="termination-badge">⚠ ' + safe + '</span>';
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

  /* renderMd — 轻量 markdown 渲染 (无外部依赖, 覆盖 Agent 实际输出)
     支持:
       - # / ## / ### / ####  标题 (h1-h4)
       - ```lang\n...\n```    代码块 (单行/多行, lang 显示在角标, JSON 自动展开)
       - - / *  列表         (连续行合并成 <ul>)
       - 1. 2.  有序列表      (多行 + 单行连续 — "1. xxx 2. xxx 3. xxx" 自动展开)
       - > 引用               (合并连续行成 <blockquote>)
       - 行内 `code`         (``` `` ``` 包裹)
       - ETF 代码高亮: 5XXXXX.SH / 1XXXXXX.SZ / 1XXXXXX.SH
       - 立场词高亮: 整体block / 整体拒绝 / 整体veto / 建议买入 / 谨慎 / 观望 / NEUTRAL
       - 折溢价数字高亮: +0.24% / -0.46% (绿/红) */
  /* v6.4 (issue 0002 S6): 把单行连续的 "1. xxx 2. xxx 3. xxx" 展开成多行,
     让后续的有序列表 parser 能正确切成 <ol><li>. 规则: 段内出现 ≥ 2 次
     "N. xxx" 模式, 从第 2 次起在前面插入 \n. 不会切 "现在 12.5 美元" 这种
     因为后面是数字+点+空白+中文/字母才匹配. */
  function expandInlineList(text) {
    if (!text) return '';
    return String(text).split('\n').map(line => {
      const matches = [...line.matchAll(/(\d+)\.\s+([^\d.][^\n]*?)(?=\s+\d+\.\s+|$)/g)];
      if (matches.length < 2) return line;
      let count = 0;
      return line.replace(/(\d+)\.\s+/g, (m) => {
        count += 1;
        return count === 1 ? m : '\n' + m;
      });
    }).join('\n');
  }

  function renderMd(md) {
    if (!md) return '';
    // v6.4: 先把单行连续的有序列表展开成多行 (让后续 <ol> parser 能识别)
    let s = expandInlineList(md);
    // 第一步: 提取并保护代码块 (```...```), 避免内部被改写
    const codeBlocks = [];
    s = s.replace(/```([a-zA-Z0-9_-]*)\n?([\s\S]*?)```/g, (m, lang, body) => {
      const idx = codeBlocks.length;
      const langLabel = (lang || '').toLowerCase();
      let inner = esc(body.replace(/\n$/, ''));
      if (langLabel === 'json' || langLabel === 'js') {
        // 极简 JSON 美化: 在 , 和 { } 前加换行, 折叠花括号
        inner = inner
          .replace(/([\{\[,])/g, '$1\n  ')
          .replace(/\n\s*(\})/g, '\n$1')
          .replace(/  \n  /g, '\n  ');
      }
      codeBlocks.push(
        `<div class="md-code"><div class="md-code-head"><span class="md-code-lang">${esc(langLabel || 'text')}</span>` +
        `<button type="button" class="md-code-copy" data-copy="${idx}">复制</button></div>` +
        `<pre class="md-code-body"><code>${inner}</code></pre></div>`
      );
      return `\u0000CODEBLOCK_${idx}\u0000`;
    });

    // 转义剩余文本 (代码块占位符是控制字符, 不会出现在 esc 危险字符里)
    s = esc(s);

    // 标题: 必须在行首, 最多 4 级
    s = s.replace(/^####\s+(.+)$/gm, '<h4 class="md-h4">$1</h4>')
         .replace(/^###\s+(.+)$/gm, '<h3 class="md-h3">$1</h3>')
         .replace(/^##\s+(.+)$/gm, '<h2 class="md-h2">$1</h2>')
         .replace(/^#\s+(.+)$/gm, '<h1 class="md-h1">$1</h1>');

    // 引用: 合并连续 > 行
    s = s.replace(/(^|\n)(?:&gt;\s?.+\n?)+/g, (block) => {
      const inner = block.replace(/&gt;\s?/g, '').replace(/\n/g, '<br>').trim();
      return `\n<blockquote class="md-quote">${inner}</blockquote>\n`;
    });

    // 有序列表: 1. xxx 连续行合并
    s = s.replace(/(^|\n)((?:\d+\.\s+.+\n?)+)/g, (m, pre, block) => {
      const items = block.trim().split(/\n(?=\d+\.\s+)/)
        .map(line => `<li>${line.replace(/^\d+\.\s+/, '')}</li>`).join('');
      return `${pre}<ol class="md-ol">${items}</ol>`;
    });
    // 无序列表: - xxx / * xxx 连续行合并
    s = s.replace(/(^|\n)((?:[-*]\s+.+\n?)+)/g, (m, pre, block) => {
      const items = block.trim().split(/\n(?=[-*]\s+)/)
        .map(line => `<li>${line.replace(/^[-*]\s+/, '')}</li>`).join('');
      return `${pre}<ul class="md-ul">${items}</ul>`;
    });

    // 段落分隔 (空行 → </p><p>), 但要避开已被标签包裹的行
    s = s.split(/\n{2,}/).map(part => {
      if (/^\s*<(h\d|ul|ol|blockquote|pre|div)/i.test(part)) return part;
      if (!part.trim()) return '';
      return `<p class="md-p">${part.replace(/\n/g, '<br>')}</p>`;
    }).join('');

    // 行内格式: **bold** / *italic* / `code` (注意顺序: 先 code, 再 bold, 再 italic)
    s = s.replace(/`([^`\n]+)`/g, '<code class="md-inline">$1</code>')
         .replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>')
         .replace(/(^|[^*])\*([^*\n]+)\*/g, '$1<em>$2</em>');

    // 立场词高亮 (badge) — Agent 实际常用词
    s = s
      .replace(/(整体\s*block|整体\s*拒绝|整体\s*veto)/gi,
        '<span class="md-badge md-badge-block">$1</span>')
      .replace(/(建议\s*(买入|加仓)|(强烈\s*)?推荐\s*买入)/gi,
        '<span class="md-badge md-badge-buy">$1</span>')
      .replace(/(谨慎\s*参与|caution\s*级|观望|谨慎)/gi,
        '<span class="md-badge md-badge-caution">$1</span>')
      .replace(/\b(NEUTRAL|neutral|中性)\b/g,
        '<span class="md-badge md-badge-neutral">$1</span>')
      .replace(/(需人工审批|需复核|人工审|需补充数据)/g,
        '<span class="md-badge md-badge-review">$1</span>');

    // ETF 代码高亮 (5XXXXX.SH / 1XXXXXX.SZ / 1XXXXXX.SH)
    s = s.replace(/\b(\d{6}\.(?:SH|SZ))\b/g, '<span class="md-etf">$1</span>');

    // 折溢价数字高亮: 形如 +0.24% / -0.46% / +1.23
    s = s.replace(/([+\-]\d+\.\d+\s*%?)/g, (m) => {
      const isPos = m.trim().startsWith('+');
      return `<span class="md-num ${isPos ? 'md-num-up' : 'md-num-down'}">${m}</span>`;
    });

    // 还原代码块占位符
    s = s.replace(/\u0000CODEBLOCK_(\d+)\u0000/g, (m, idx) => codeBlocks[Number(idx)] || '');

    return s;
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
      const score = item.score != null ? `${item.score >= 0 ? '+' : ''}${item.score}%`
        : (item.pct_chg != null ? `${item.pct_chg >= 0 ? '+' : ''}${item.pct_chg}%` : '');
      return `<article class="etf-item" data-rank="${rank}">
        <span class="etf-rank">${rank}</span>
        <div class="etf-info">
          <strong>${code} · ${name}</strong>
          <small>${sector}${reason ? ' · ' + reason : ''}</small>
        </div>
        <span class="etf-score">${esc(score)}</span>
      </article>`;
    }).join('');

    const fallbackBadge = fallback
      ? '<span class="badge">走兜底</span>'
      : '<span class="badge">真 AutoGen</span>';

    const warningsBlock = warnings.length
      ? `<div class="etf-disclaimer">⚠ ${warnings.map(esc).join(' / ')}</div>`
      : '';

    container.innerHTML = `
      <div class="etf-reco-empty">
        <strong>ETF 推荐 · ${items.length} 只</strong>
        <small>交易日 ${esc(ev.trade_date || '-')} ${fallbackBadge}</small>
      </div>
      <div class="etf-list">${cards}</div>
      ${warningsBlock}
      <footer class="etf-reco-disclaimer">⚠ ${esc(disclaimer)}</footer>
    `;
    container.className = `etf-reco-panel ${fallback ? 'is-fallback' : 'is-autogen'}`;
  }

  /* ═══════════════════════════════════════════════════════════════
   * v6: 数据准备 gate (圆桌前置条件: 本地缓存必须就绪)
   *
   * 状态机:
   *   checking     → 启动时拉 /api/v1/data/health
   *   not_ready    → 缓存缺失 / 不可用, 阻断 send, 显示采集按钮
   *   fetching     → SSE 采集中, 5 步进度实时刷新
   *   ready        → 缓存就绪, 放行 send, 显示"重新采集"
   *
   * SSE: /api/v1/scan/stream (5 阶段 + 写本地缓存)
   * ═══════════════════════════════════════════════════════════════ */
  // 注: dataGateState / dataGateFetchCtrl / dataGateFetchTimer / dataGateFetchStartedAt /
  // dataGateFailedTickers / dataGateVendorStatus / dataGateLastFailedVendor 都在 IIFE 顶部声明

  /* v3: hero block 主标题 + 右上统计 */
  function setDataGateHero({ title, stat, statLabel }) {
    const tEl = $('dataGateHeroTitle');
    const sEl = $('dataGateHeroStat');
    const slEl = $('dataGateHeroStatLabel');
    if (tEl && title !== undefined) tEl.textContent = title;
    if (sEl && stat !== undefined) sEl.textContent = stat;
    if (slEl && statLabel !== undefined) slEl.textContent = statLabel;
  }

  /* v3: vendor 状态表 — status: 'ok'|'fail'|'retry'|'pending'|'empty' */
  function setDataGateVendor(vendor, status, meta) {
    const vendorId = String(vendor || '');
    if (!['local_cache', 'akshare', 'eastmoney', 'mootdx'].includes(vendorId)) return;
    dataGateVendorStatus[vendorId] = { state: status || 'empty', meta: meta || '—' };
    const el = document.querySelector(`.data-gate-vendor[data-vendor="${vendorId}"]`);
    if (!el) return;
    el.classList.remove('is-ok', 'is-fail', 'is-retry', 'is-pending', 'is-empty');
    el.classList.add(`is-${classToken(status || 'empty')}`);
    const metaEl = el.querySelector('.vd-meta');
    if (metaEl) metaEl.textContent = meta || '—';
  }

  function resetDataGateVendors() {
    ['local_cache', 'akshare', 'eastmoney', 'mootdx'].forEach(v => setDataGateVendor(v, 'empty', '—'));
  }

  /* v3: 失败票 pills (degraded 状态显示) */
  function renderDataGateFailed(tickers) {
    dataGateFailedTickers = Array.isArray(tickers) ? tickers.slice() : [];
    const wrap = $('dataGateFailed');
    const pills = $('dataGateFailedPills');
    const badge = $('dataGateRetryBadge');
    if (!wrap || !pills) return;
    if (!dataGateFailedTickers.length) {
      wrap.hidden = true;
      pills.innerHTML = '';
      if (badge) badge.textContent = '0';
      return;
    }
    wrap.hidden = false;
    pills.innerHTML = dataGateFailedTickers
      .slice(0, 12)  // 最多显示 12 个
      .map(t => `<span class="data-gate-failed-pill">${esc(String(t))}</span>`)
      .join('');
    const more = dataGateFailedTickers.length - 12;
    if (more > 0) pills.insertAdjacentHTML('beforeend', `<span class="data-gate-failed-pill">+${more}</span>`);
    if (badge) badge.textContent = String(dataGateFailedTickers.length);
  }

  /* v3.1: 主页 "最近会话" 缩略卡 — 拉 conversations 列表, 渲染前 5 个小卡, 点击跳记忆抽屉并自动展开 */
  async function loadMemoryRecents() {
    const wrap = $('memoryRecents');
    const list = $('memoryRecentsList');
    if (!wrap || !list) return;
    let payload;
    try {
      const res = await fetch(API.conversations, { headers: apiHeaders({ Accept: 'application/json' }) });
      if (!res.ok) throw new Error('HTTP ' + res.status);
      payload = await res.json();
    } catch (err) {
      wrap.hidden = true;
      return;
    }
    payload = unwrap(payload);
    const items = (payload && payload.items) || [];
    if (!items.length) {
      wrap.hidden = true;
      return;
    }
    const top = items.slice(0, 5);
    list.innerHTML = top.map(it => {
      const id = esc(it.id || '');
      const title = esc(it.title || '(空对话)');
      const count = Number(it.count || 0);
      const tdTags = (it.trade_dates || []).slice(0, 2).map(t => `<span class="memory-recent-td">${esc(t)}</span>`).join('');
      return `
        <button class="memory-recent-card" type="button" data-conv-id="${id}" data-conv-title="${title}" title="${title}">
          <span class="memory-recent-card-title">${title}</span>
          <span class="memory-recent-card-meta">
            <span>${count} 条</span>
            ${tdTags ? `<span>·</span>${tdTags}` : ''}
          </span>
        </button>
      `;
    }).join('');
    // 关键: 把 "全部 →" 按钮和每个卡都绑成"打开抽屉 + 跳到对应会话"
    list.querySelectorAll('[data-conv-id]').forEach(btn => {
      btn.addEventListener('click', () => openRecentConversation(btn.getAttribute('data-conv-id')));
    });
    wrap.hidden = false;
  }

  async function openRecentConversation(convId) {
    if (!convId) return;
    // 1) 打开记忆抽屉
    if (typeof openConversationDrawer === 'function') openConversationDrawer();
    // 2) 等列表渲染后, 找到对应行并展开
    const detail = document.getElementById(`conv-detail-${convId}`);
    if (!detail) {
      // 抽屉没刷新, 主动拉一次
      if (typeof loadConversations === 'function') {
        await loadConversations();
      }
    }
    const freshDetail = document.getElementById(`conv-detail-${convId}`);
    if (freshDetail) {
      freshDetail.classList.remove('is-collapsed');
      freshDetail.removeAttribute('hidden');
      const expandBtn = document.querySelector(`[data-expand="${CSS.escape(convId)}"]`);
      if (expandBtn) expandBtn.textContent = '▴';
      if (!freshDetail.dataset.loaded && typeof renderConversationDetail === 'function') {
        renderConversationDetail(convId, freshDetail);
      }
      freshDetail.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }
  }

  function setSessionBanner(session) {
    const banner = $('dataGateSessionBanner');
    const text = $('dataGateSessionBannerText');
    if (!banner || !text) return;
    if (!session || session.is_session !== false) {
      banner.hidden = true;
      text.textContent = '';
      return;
    }
    const reason = session.reason === 'holiday' ? 'A股节假日' : (session.reason === 'weekend' ? '周末' : '非交易日');
    const prev = session.previous_session || '—';
    const next = session.next_session || '—';
    text.innerHTML = `<strong>今日 (${esc(session.requested_date || '')}) 是${esc(reason)}</strong>，A 股当日无交易，本地也无当日缓存。上一交易日 <strong>${esc(prev)}</strong>，下一交易日 <strong>${esc(next)}</strong>。如需分析，请在下方"交易日"输入指定日期后点"重新采集"。`;
    banner.hidden = false;
  }

  function setDataGateState(state, labelText, summaryText, opts) {
    opts = opts || {};
    const gate = $('dataGate');
    if (!gate) return;
    dataGateState = state;
    gate.dataset.state = state;
    // v3: degraded 也算就绪, 只是部分缺失; body.dataReady 仍为 true 允许 round 启动 (用户可手动重试缺失)
    document.body.dataset.dataReady = (state === 'ready' || state === 'degraded') ? 'true' : 'false';
    if (labelText !== undefined) {
      const lbl = $('dataGateLabel');
      if (lbl) lbl.textContent = labelText;
    }
    if (summaryText !== undefined) {
      const sum = $('dataGateSummary');
      if (sum) sum.textContent = summaryText;
    }
    // v3: hero block
    if (opts.hero) setDataGateHero(opts.hero);
    // v3: retry 按钮显隐 — degraded / not_ready / error 显示
    const retryBtn = $('dataGateRetryBtn');
    if (retryBtn) {
      const showRetry = (state === 'degraded' || state === 'not_ready');
      retryBtn.hidden = !showRetry;
    }
    // fetch / refresh 按钮
    const fetchBtn = $('dataGateFetchBtn');
    const refreshBtn = $('dataGateRefreshBtn');
    if (fetchBtn) {
      const fetchLabel = fetchBtn.querySelector('.data-gate-fetch-label');
      if (state === 'fetching') {
        fetchBtn.disabled = true;
        if (fetchLabel) fetchLabel.textContent = '采集中…';
      } else if (state === 'ready') {
        fetchBtn.disabled = false;
        if (fetchLabel) fetchLabel.textContent = '已就绪';
      } else if (state === 'degraded') {
        // degraded 状态: 主按钮改成"重试失败票", 但我们用单独的 retry 按钮
        fetchBtn.hidden = true;
      } else {
        fetchBtn.hidden = false;
        fetchBtn.disabled = false;
        if (fetchLabel) fetchLabel.textContent = '立即采集';
      }
      if (state === 'ready') fetchBtn.hidden = true;
    }
    if (refreshBtn) {
      // v3.1: 始终显示"重新采集"按钮, 让用户任何状态都能重试
      refreshBtn.hidden = (state === 'fetching' || state === 'checking');
    }
    // failed 区
    if (state === 'ready' || state === 'fetching' || state === 'checking') {
      const wrap = $('dataGateFailed');
      if (wrap) wrap.hidden = true;
    } else if (state === 'degraded') {
      // 由 renderDataGateFailed 控制; 若没设, 显示空
      const wrap = $('dataGateFailed');
      if (wrap && dataGateFailedTickers.length) wrap.hidden = false;
    }
    // input bar 阻断 banner — degraded 算"就绪但带警告", 不阻断
    const blocker = $('gateBlocker');
    if (blocker) {
      blocker.hidden = (state === 'ready' || state === 'fetching' || state === 'degraded');
    }
    if (typeof refreshActionButtons === 'function') refreshActionButtons();
  }

  function resetDataGateProgress() {
    document.querySelectorAll('.data-gate-step').forEach(el => {
      el.classList.remove('is-active', 'is-done', 'is-failed');
    });
    const t = $('dataGateTickerProgress');
    if (t) t.textContent = '0/0';
    const e = $('dataGateElapsedLive');
    if (e) e.textContent = '--';
  }

  function setDataGateStepActive(name) {
    const step = document.querySelector(`.data-gate-step[data-step="${name}"]`);
    if (!step) return;
    step.classList.add('is-active');
    step.classList.remove('is-done', 'is-failed');
  }

  function setDataGateStepDone(name) {
    const step = document.querySelector(`.data-gate-step[data-step="${name}"]`);
    if (!step) return;
    step.classList.remove('is-active', 'is-failed');
    step.classList.add('is-done');
  }

  function setDataGateStepFailed(name) {
    const step = document.querySelector(`.data-gate-step[data-step="${name}"]`);
    if (!step) return;
    step.classList.remove('is-active', 'is-done');
    step.classList.add('is-failed');
  }

  function setDataGateTickerProgress(current, total) {
    const t = $('dataGateTickerProgress');
    if (t) t.textContent = `${current}/${total}`;
  }

  function setDataGateElapsedLive(seconds) {
    const e = $('dataGateElapsedLive');
    if (e) e.textContent = `${seconds.toFixed(1)}s`;
  }

  function startDataGateElapsedTimer() {
    if (dataGateFetchTimer) clearInterval(dataGateFetchTimer);
    dataGateFetchTimer = setInterval(() => {
      const elapsed = (performance.now() - dataGateFetchStartedAt) / 1000;
      setDataGateElapsedLive(elapsed);
    }, 100);
  }

  function stopDataGateElapsedTimer() {
    if (dataGateFetchTimer) {
      clearInterval(dataGateFetchTimer);
      dataGateFetchTimer = null;
    }
  }

  /* 检查缓存就绪状态 (页面加载时 + 每次交易日变更时调用) */
  async function checkDataGate() {
    const gate = $('dataGate');
    if (!gate) return;
    const td = tradeDateValue() || todayIso();
    setSessionBanner(null);  // 检查中先清掉旧 banner
    setDataGateState('checking', '检查中…', `正在检查 ${td} 的本地缓存就绪状态…`, {
      hero: { title: '正在检查本地缓存就绪状态…', stat: '—', statLabel: '未采集' },
    });
    resetDataGateVendors();
    // 用 AbortController 限 30s 超时, 避免 health 卡死时 UI 永远在 "checking"
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort('timeout'), 30000);
    try {
      let res = await fetch(`/api/v1/data/health?trade_date=${encodeURIComponent(td)}`, {
        headers: apiHeaders({ Accept: 'application/json' }),
        signal: ctrl.signal,
      });
      /* v6.5 (对齐后端限流): health 是廉价 JSON, 429 自动按 Retry-After
         等一次再试, 避免冷启动后立刻开多个 tab 把数据桶撞满。 */
      if (res.status === 429) {
        const retryAfter = _readRetryAfterSeconds(res);
        clearTimeout(timer);
        await new Promise(r2 => setTimeout(r2, retryAfter * 1000));
        const ctrl2 = new AbortController();
        const timer2 = setTimeout(() => ctrl2.abort('timeout'), 30000);
        try {
          res = await fetch(`/api/v1/data/health?trade_date=${encodeURIComponent(td)}`, {
            headers: apiHeaders({ Accept: 'application/json' }),
            signal: ctrl2.signal,
          });
        } finally {
          clearTimeout(timer2);
        }
        if (res.status === 429) {
          const err = new Error('HTTP ' + res.status);
          err.retryAfter = retryAfter;
          throw err;
        }
      }
      clearTimeout(timer);
      if (!res.ok) throw new Error('HTTP ' + res.status);
      const payload = unwrap(await res.json());
      setSessionBanner(payload.session || null);
      // v3.1: 非交易日直接 not_ready — 不让 round 用 7-31 的旧数据当今天用
      const isNonTradingDay = payload.session && payload.session.is_session === false;
      if (isNonTradingDay) {
        const session = payload.session;
        const reasonZh = session.reason === 'holiday' ? '节假日' : (session.reason === 'weekend' ? '周末' : '非交易日');
        setDataGateState('not_ready', `今日${reasonZh}，无数据`, `今日 (${session.requested_date}) 是${reasonZh}，A 股无交易，本地缓存也无当日数据。如需分析，请在下方"交易日"输入上一交易日 (${session.previous_session}) 或其他日期后点"立即采集"或"重新采集"。`, {
          hero: { title: `今日${reasonZh}，无数据`, stat: '休', statLabel: '请选交易日' },
        });
        const stats = $('dataGateStats');
        if (stats) stats.hidden = true;
        const stats2 = $('dataGateSessionBanner');
        if (stats2) stats2.hidden = false;
        return;
      }
      const overall = payload.overall_status || 'unavailable';
      const coverage = payload.coverage || {};
      const dailyRows = Number(coverage.daily_probe_rows || 0);
      const newsOk = Number(coverage.news_ok_count || 0);
      const newsTotal = Number(coverage.news_probe_count || 0);
      // 同步交易日到 gate 输入框
      const dateInput = $('dataGateDate');
      if (dateInput && payload.trade_date && !dateInput.value) dateInput.value = payload.trade_date;
      // 同步交易日显示
      const tdEl = $('dataGateTd');
      if (tdEl) tdEl.textContent = payload.trade_date || '-';
      // v3: 从 health payload 推断 vendor 状态 — 汇总所有 probe 的 route_trace
      // data_health.py: 每个 probe 形如 {status, success_vendor, route_trace: [{vendor, status, attempts, ...}]}
      if (payload.probes && typeof payload.probes === 'object') {
        const vendorStats = {};  // vendor -> {ok: n, fail: n, retry: n, success_vendor_pick: bool}
        Object.values(payload.probes).forEach(p => {
          if (!p || typeof p !== 'object') return;
          const trace = Array.isArray(p.route_trace) ? p.route_trace : [];
          trace.forEach(t => {
            const v = t.vendor;
            if (!v) return;
            if (!vendorStats[v]) vendorStats[v] = { ok: 0, fail: 0, retry: 0, attempts: 0 };
            if (t.status === 'success' || t.status === 'ok') vendorStats[v].ok += 1;
            else if (t.status === 'no_data') vendorStats[v].fail += 1;  // 算"没数据"
            else if (t.status === 'rate_limited' || t.status === 'error' || t.status === 'not_configured') {
              vendorStats[v].fail += 1;
            } else if (t.status === 'fail') {
              vendorStats[v].fail += 1;
            }
            vendorStats[v].attempts += (t.attempts || 1);
          });
        });
        // local_cache 单独处理: 如果 daily probe 命中 local_cache, 标 ok
        if (vendorStats.local_cache && vendorStats.local_cache.ok > 0) {
          setDataGateVendor('local_cache', 'ok', `${vendorStats.local_cache.ok} 命中`);
        } else if (vendorStats.local_cache) {
          setDataGateVendor('local_cache', 'empty', '未命中');
        }
        // v3.1: per-probe 状态 — 任何一个 probe 命中 local_cache, 4 个外部 vendor 状态根据
        // 是否在 trace 里出现再判断; 没出现 = 没轮到这个 vendor (不算 fail)
        const externalVendors = ['akshare', 'eastmoney', 'mootdx', 'baostock', 'tushare', 'efinance', 'sina'];
        let anyVendorTried = false;
        externalVendors.forEach(v => {
          const s = vendorStats[v];
          if (!s) return;
          anyVendorTried = true;
          if (s.ok > 0 && s.fail === 0) {
            setDataGateVendor(v, 'ok', `${s.ok} 成功`);
          } else if (s.ok > 0 && s.fail > 0) {
            setDataGateVendor(v, 'ok', `${s.ok}✓ / ${s.fail}✕`);
          } else if (s.fail > 0) {
            setDataGateVendor(v, 'fail', `×${s.fail}`);
          }
        });
        // v3.1: 把 probe-level 状态也写到 vendor 表 — 4/6 probe ok 但 trace 只显示 local_cache,
        // 用户看不到"哪个 probe 命中哪个数据"。现在直接按 probe.status 写 "✓ 4 探针"
        if (payload.probes && typeof payload.probes === 'object') {
          const probeSummary = Object.values(payload.probes)
            .filter(p => p && p.status === 'ok').length;
          const probeTotal = Object.values(payload.probes).length;
          if (probeSummary > 0) {
            // 把 ok 数量写到所有"空 vendor"上, 让 4 列都显示成功统计
            externalVendors.forEach(v => {
              const el = document.querySelector(`.data-gate-vendor[data-vendor="${v}"]`);
              if (el && el.classList.contains('is-empty')) {
                setDataGateVendor(v, 'ok', `${probeSummary}/${probeTotal} 探针 ✓`);
              }
            });
          }
        }
      }
      if (overall === 'ok' || overall === 'degraded') {
        const kind = overall === 'ok' ? '完整' : '部分';
        // v3.x: 用户要简洁 — 不暴露"今日 vs fallback"细节, 统一说"无今日本地缓存"
        const eff = payload.trade_date || '-';
        const req = payload.requested_date || eff;
        const isFallback = req && eff && req !== eff;
        const dayLabel = dailyRows === 1 ? '1 天' : `${dailyRows} 天`;
        const cacheHint = isFallback
          ? '无今日本地缓存'
          : (dailyRows > 1 ? '本地缓存命中' : '1 天本地缓存');
        if (overall === 'degraded') {
          setDataGateState('degraded', `部分就绪 · ${kind}`, `${cacheHint} · 日线 ${dayLabel} · 新闻 ${newsOk}/${newsTotal} · 缓存部分命中, 仍可发起圆桌; 缺失部分可在「数据准备」区域重试。`, {
            hero: {
              title: `部分就绪 · ${eff}`,
              stat: `${newsOk}/${newsTotal}`,
              statLabel: '新闻',
            },
          });
          // degraded 没有具体失败票, 不显示 pills, 只显示重试按钮
          renderDataGateFailed([]);
        } else {
          setDataGateState('ready', `数据已就绪 · ${kind}`, `${cacheHint} · 日线 ${dayLabel} · 新闻 ${newsOk}/${newsTotal} · 可直接发起圆桌。`, {
            hero: {
              title: `数据已就绪 · ${eff}`,
              stat: dayLabel,
              statLabel: dailyRows > 1 ? '缓存命中' : '1 天数据',
            },
          });
        }
        const stats = $('dataGateStats');
        if (stats) stats.hidden = false;
      } else {
        setDataGateState('not_ready', '今日无本地缓存', `本地缓存未命中 (${overall})。请选择交易日, 点击「立即采集」拉取行情、板块、资金和新闻, 写完缓存后会自动放行圆桌。`, {
          hero: { title: '本地缓存为空, 需要先采集', stat: '—', statLabel: '未采集' },
        });
        const stats = $('dataGateStats');
        if (stats) stats.hidden = true;
      }
    } catch (err) {
      clearTimeout(timer);
      const isTimeout = (err && (err.name === 'AbortError' || /timeout/i.test(String(err.message || ''))));
      setDataGateState(
        'not_ready',
        isTimeout ? '检查超时' : '检查失败',
        isTimeout
          ? `检查 ${td} 的本地缓存超时 (网络/供应商慢); 可直接点击「立即采集」跳过预检, 强制刷新。`
          : friendlyNetworkError(err, '数据准备检查失败'),
        { hero: { title: isTimeout ? '健康检查超时' : '健康检查失败', stat: '!', statLabel: '今日无本地缓存' } }
      );
    }
  }

  /* 启动采集 SSE (接 /api/v1/scan/stream) */
  async function startDataGateFetch() {
    const gate = $('dataGate');
    if (!gate) return;
    if (dataGateState === 'fetching') return;
    // 关闭已存在的连接
    if (dataGateFetchCtrl) {
      try { dataGateFetchCtrl.abort(); } catch (_) { /* ignore */ }
      dataGateFetchCtrl = null;
    }
    // 校验 live arm: scan 默认 cache_only, 需要 live_news 才调供应商
    const liveNews = isLiveRunArmed();
    // v3.1 预检: 未勾 Live Mode → 先按所选日期真实检查本地缓存, 不信任全局 stale state.
    // 之前直接看 dataGateState: 周末全局 not_ready 会把已缓存的交易日也误拦.
    if (!liveNews) {
      const gateDateEl = $('dataGateDate');
      const mainDateEl = $('tradeDate');
      if (gateDateEl && gateDateEl.value && mainDateEl && mainDateEl.value !== gateDateEl.value) {
        mainDateEl.value = gateDateEl.value;  // checkDataGate 读的是主交易日输入
      }
      if (typeof checkDataGate === 'function') await checkDataGate();
      if (dataGateState !== 'ready' && dataGateState !== 'degraded') {
        if (dataGateState === 'checking') {
          // health 未决(超时): 不误拦, 让 scan 自己跑
        } else {
          const bannerEl = $('dataGateSessionBanner');
          if (bannerEl && !bannerEl.hidden) {
            // 非交易日: checkDataGate 已给出准确提示, 不再弹误导性 Live-Mode 错误
            return;
          }
          const dateEl = $('dataGateDate');
          const tdHint = dateEl && dateEl.value ? dateEl.value : '今天';
          showError(`未解锁 Live Mode: ${tdHint} 本地缓存为空, 请先勾选 Live Mode 再采集。`);
          return;
        }
      }
    }
    const dateInput = $('dataGateDate');
    const topnInput = $('dataGateTopN');
    const params = new URLSearchParams();
    if (dateInput && dateInput.value) params.set('trade_date', dateInput.value);
    if (topnInput && topnInput.value) params.set('top_n', topnInput.value);
    if (liveNews) params.set('live_news', 'true');

    // 进入 fetching 态
    setDataGateState('fetching', '采集中…', liveNews
      ? '已解锁 live mode, 正在从供应商拉取并写入本地缓存; 完成后会自动放行圆桌。'
      : '仅查本地缓存; 不会调供应商, 不会写入新数据。', {
      hero: { title: liveNews ? '正在从供应商拉取数据…' : '正在查询本地缓存…', stat: '0.0s', statLabel: '采集中' },
    });
    resetDataGateProgress();
    resetDataGateVendors();
    // 标记"采集中"的 vendor
    setDataGateVendor('akshare', 'pending', '采集中');
    setDataGateVendor('eastmoney', 'pending', '采集中');
    renderDataGateFailed([]);
    const progress = $('dataGateProgress');
    if (progress) progress.hidden = false;
    const stats = $('dataGateStats');
    if (stats) stats.hidden = true;
    dataGateFetchStartedAt = performance.now();
    startDataGateElapsedTimer();
    // v3.1: 立即给视觉反馈, 用户看到「已开始」不会以为没反应
    const tdText = (dateInput && dateInput.value) ? dateInput.value : '今日';
    showInfoToast(
      liveNews
        ? `已开始采集 ${tdText}：正在从供应商拉取行情/板块/资金/新闻`
        : `已开始查询 ${tdText} 本地缓存（仅查缓存，不写新数据）`,
      { ttl: 4500 }
    );

    dataGateFetchCtrl = new AbortController();
    const url = '/api/v1/scan/stream' + (params.toString() ? '?' + params.toString() : '');
    // v3.1: 最小显示时间 600ms — 避免 cache_only 毫秒级返回时用户看不到「采集中」态
    const fetchStartedWall = Date.now();
    const MIN_VISIBLE_MS = 600;
    try {
      const res = await fetch(url, {
        headers: apiHeaders({ Accept: 'text/event-stream' }),
        signal: dataGateFetchCtrl.signal,
      });
      /* v6.5 (对齐后端限流): SSE 起始响应拿到 429 → 透传 retry_after,
         startDataGateFetch 会进 catch 分支并显示 degraded + 重试按钮,
         用户按重试按钮再发起就能拿到数据。 */
      if (res.status === 429) {
        const err = new Error('HTTP ' + res.status);
        err.retryAfter = _readRetryAfterSeconds(res);
        throw err;
      }
      if (!res.ok) throw new Error('HTTP ' + res.status);
      const reader = res.body.getReader();
      const dec = new TextDecoder();
      let buf = '';
      let finalEndSeen = false;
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
            if (handleDataGateFetchEvent(ev)) finalEndSeen = true;
          }
        }
      }
      if (!finalEndSeen) {
        // SSE 流被服务端 / 网络中断但没有发 end 事件, fallback: 再查一次 health
        await checkDataGate();
      }
    } catch (err) {
      if (err && err.name === 'AbortError') {
        // 用户主动停止 / 重新发起, 不报错
        return;
      }
      // v3.x: SSE 失败时变 degraded (而不是 not_ready), 这样保留 retry 按钮 + 失败详情
      // 否则 banner 一直显示"数据未就绪" 误导用户, 实际是采集失败
      // v3.1: 最小显示时间 — 避免错误 toast 闪一下就消失
      const elapsedMs = Date.now() - fetchStartedWall;
      if (elapsedMs < MIN_VISIBLE_MS) {
        await new Promise((r) => setTimeout(r, MIN_VISIBLE_MS - elapsedMs));
      }
      setDataGateState(
        'degraded',
        '采集失败',
        friendlyNetworkError(err, '采集失败') + ' · 点「重试数据源」按钮再试，或检查网络 / live mode 开关。',
        {
          hero: { title: '采集失败', stat: '✕', statLabel: '需重试' },
        }
      );
      // v3.1: 立即给视觉反馈, 配合 hero「采集失败」+ 顶部 toast
      showFallbackToast('采集失败：' + friendlyNetworkError(err, '采集失败'));
    } finally {
      stopDataGateElapsedTimer();
      dataGateFetchCtrl = null;
    }
  }

  /* 处理单条 scan_stream 事件; 返回 true 表示已见到 end 事件 */
  function handleDataGateFetchEvent(ev) {
    const type = ev.event || ev.type;
    switch (type) {
      case 'start':
        setDataGateStepActive('start');
        setDataGateStepDone('start');
        setDataGateStepActive('scan');
        if (ev.trade_date) {
          const tdEl = $('dataGateTd');
          if (tdEl) tdEl.textContent = ev.trade_date;
          const dateInput = $('dataGateDate');
          if (dateInput) dateInput.value = ev.trade_date;
        }
        return false;
      case 'phase_start':
        if (ev.phase === 'collect_shared') {
          setDataGateStepDone('scan');
          setDataGateStepActive('shared');
        } else if (ev.phase === 'collect_tickers') {
          setDataGateStepDone('shared');
          setDataGateStepActive('per-ticker');
        } else if (ev.phase === 'scan') {
          setDataGateStepActive('scan');
        }
        return false;
      case 'phase_end':
        if (ev.phase === 'scan') {
          setDataGateStepDone('scan');
        } else if (ev.phase === 'collect_shared') {
          setDataGateStepDone('shared');
          // shared 完成时, 把 akshare/eastmoney 标为 ok (假设成功)
          if (ev.vendor_status && typeof ev.vendor_status === 'object') {
            for (const [v, st] of Object.entries(ev.vendor_status)) {
              setDataGateVendor(v, st === 'ok' ? 'ok' : 'fail', st === 'ok' ? '✓' : '✕');
            }
          } else {
            setDataGateVendor('akshare', 'ok', '✓');
            setDataGateVendor('eastmoney', 'ok', '✓');
          }
        } else if (ev.phase === 'collect_tickers') {
          setDataGateStepDone('per-ticker');
        }
        return false;
      case 'ticker_start': {
        const idx = Number(ev.index || 0) + 1;
        const total = Number(ev.total || 0);
        setDataGateTickerProgress(idx - 1, total);
        return false;
      }
      case 'ticker_end': {
        const tEl = $('dataGateTickerProgress');
        if (tEl) {
          const m = String(tEl.textContent || '0/0').split('/');
          const current = (parseInt(m[0], 10) || 0) + 1;
          const total = parseInt(m[1], 10) || 0;
          setDataGateTickerProgress(current, total);
        }
        // v3: 单票 vendor 状态 (event 提供 vendor / status)
        if (ev.vendor) {
          if (ev.status === 'ok' || ev.status === 'success') {
            setDataGateVendor(ev.vendor, 'ok', ev.meta || '✓');
          } else if (ev.status === 'fail' || ev.status === 'error') {
            setDataGateVendor(ev.vendor, 'fail', ev.meta || '✕');
            dataGateLastFailedVendor = ev.vendor;
          } else if (ev.status === 'retry') {
            setDataGateVendor(ev.vendor, 'retry', ev.meta || '重试');
          }
        }
        return false;
      }
      case 'error':
        if (ev.code === 'non_trading_day' && ev.session) {
          setSessionBanner(ev.session);
          setDataGateState('not_ready', '非交易日, 无需采集', ev.message || '今日非交易日, A 股无数据。', {
            hero: { title: `${ev.session.date} ${ev.session.reason === 'holiday' ? '节假日休市' : '周末休市'}`, stat: '休', statLabel: '非交易日' },
          });
        } else {
          setDataGateState('not_ready', '今日无本地缓存', `[${ev.phase || '-'}] ${ev.message || '未知错误'}`, {
            hero: { title: '数据采集失败, 今日无本地缓存', stat: '✕', statLabel: '需重试' },
          });
        }
        return false;
      case 'end': {
        setDataGateStepDone('per-ticker');
        setDataGateStepActive('end');
        const elapsed = (Number(ev.elapsed_ms) || ((performance.now() - dataGateFetchStartedAt))) / 1000;
        setDataGateStepDone('end');
        setDataGateElapsedLive(elapsed);
        const tdEl = $('dataGateTd');
        if (tdEl && ev.trade_date) tdEl.textContent = ev.trade_date;
        const stats = $('dataGateStats');
        if (stats) stats.hidden = false;
        const elapsedEl = $('dataGateElapsed');
        if (elapsedEl) elapsedEl.textContent = `${elapsed.toFixed(1)}s`;
        const sectorsEl = $('dataGateSectors');
        // v6.5.9: 后端 scanner.py 的 end 事件现在补了 top_sectors_count + etf_pool_size
        // (scanner._end_summary). 之前 etf_pool_size fallback 到 collected 是语义错误
        // (collected = 逐票总数, 不是 ETF 池大小). 现在后端给权威值, 前端只保留
        // 老协议的 results / collected 作为过渡 fallback.
        if (sectorsEl) sectorsEl.textContent = (ev.top_sectors_count != null) ? ev.top_sectors_count : (ev.results != null ? ev.results : '-');
        const etfsEl = $('dataGateEtfs');
        if (etfsEl) etfsEl.textContent = (ev.etf_pool_size != null) ? ev.etf_pool_size : (ev.etf_pool != null ? ev.etf_pool : (ev.collected != null ? ` (${ev.collected} 逐票)` : '-'));
        // v3: end 事件可能带 failed_tickers / failed_count
        const failedTickers = Array.isArray(ev.failed_tickers) ? ev.failed_tickers : [];
        const failedCount = Number(ev.failed_count || failedTickers.length || 0);
        const totalTickers = Number(ev.total || 0);
        const retries = Number(ev.retries || 0);
        // v3.1: 非交易日/无可用数据 → 不置 ready, 不弹"采集完成"成功 toast.
        // error(non_trading_day) 事件已把状态置为 not_ready, 这里不要再覆盖.
        if (ev.non_trading_day === true || ev.data_available === false) {
          renderDataGateFailed([]);
          return true;
        }
        if (failedCount > 0 || (ev.partial === true)) {
          // degraded 状态: 部分票失败
          renderDataGateFailed(failedTickers);
          const failedVendor = dataGateLastFailedVendor || 'akshare';
          // 更新 vendor 表: 把失败的 vendor 标 fail
          setDataGateVendor(failedVendor, 'fail', `超时 ×${retries || 3}`);
          setDataGateState(
            'degraded',
            `部分就绪 · ${failedCount}/${totalTickers} 缺失`,
            `${failedCount} 票数据缺失 · ${failedVendor} 连续超时 · 服务端已自动重试 ${retries} 次, 仍失败的票可点「重试数据源」再试。`,
            {
              hero: {
                title: `${failedCount}/${totalTickers} 票数据缺失 · ${failedVendor} 连续超时`,
                stat: `${failedCount}/${totalTickers}`,
                statLabel: '失败',
              },
            }
          );
          // v3.1: 部分就绪也给顶部 toast
          showFallbackToast(
            `部分就绪：${failedCount}/${totalTickers} 票数据缺失（${failedVendor} 超时），可点「重试数据源」再试`
          );
        } else {
          renderDataGateFailed([]);
          setDataGateState('ready', '数据已就绪', `采集完成 (${elapsed.toFixed(1)}s), 行情/板块/资金/新闻已写入本地缓存, 可以发起圆桌。`, {
            hero: {
              title: `数据已就绪 · ${ev.trade_date || ''}`,
              stat: `${elapsed.toFixed(1)}s`,
              statLabel: retries ? `${retries} 次重试` : '已完成',
            },
          });
          // v3.1: 顶部 toast 告诉用户"真的采完了, 花了 N 秒"
          const stat = retries ? `${elapsed.toFixed(1)}s（${retries} 次重试）` : `${elapsed.toFixed(1)}s`;
          showInfoToast(`采集完成 ${stat} · 数据已写入本地缓存，可以发起圆桌`, { ttl: 5000 });
        }
        // v3.1: scan 完成后强制重跑 health, 避免 8s timeout 后的"检查失败"残留状态
        if (typeof checkDataGate === 'function') {
          checkDataGate();
        }
        return true;
      }
      case 'stream_close':
      default:
        return false;
    }
  }

  /* gate → send 拦截器: 数据未就绪时阻断并提示 */
  function gateBlocksSend() {
    if (dataGateState === 'ready' || dataGateState === 'degraded') return null;
    if (dataGateState === 'fetching') {
      return '数据采集中, 完成后会自动放行圆桌; 请稍候或在「数据准备」卡片查看进度。';
    }
    if (dataGateState === 'checking') {
      return '正在检查数据准备状态, 请稍候…';
    }
    // v3.x: 不说"数据未就绪" (太 tech), 改成"今日无本地缓存" 对齐 gate 描述
    return '今日无本地缓存, 请先在「数据准备」区域点「立即采集」拉取行情、板块、资金和新闻。';
  }

  function scrollToDataGate() {
    const gate = $('dataGate');
    if (!gate) return;
    try {
      gate.scrollIntoView({ behavior: 'smooth', block: 'start' });
    } catch (_) {
      gate.scrollIntoView();
    }
  }

  /* ═══════════════════════════════════════════════════════════════
   * v7: 对照模拟器 (counterfactual) — 替换旧 paper account
   * 表单 → POST /api/v1/simulator/counterfactual → 画 SVG 折线图
   * ═══════════════════════════════════════════════════════════════ */

  function cfInitDates() {
    const today = new Date();
    const monthAgo = new Date(today.getTime() - 30 * 24 * 60 * 60 * 1000);
    const fmt = d => d.toISOString().slice(0, 10);
    const startEl = $('cfStartDate');
    const endEl = $('cfEndDate');
    if (startEl && !startEl.value) startEl.value = fmt(monthAgo);
    if (endEl && !endEl.value) endEl.value = fmt(today);
  }

  function cfRenderSummary(data) {
    const sum = data.summary || {};
    const out = Number(sum.outperformance || 0);
    const pct = Number(sum.outperformance_pct || 0);
    const cls = out >= 0 ? 'cf-summary-pos' : 'cf-summary-neg';
    const sign = out >= 0 ? '+' : '';
    const titleEl = $('cfResultTitle');
    const sumEl = $('cfSummary');
    if (titleEl) {
      titleEl.textContent = `${data.dates?.[0] || '—'} → ${data.dates?.[data.dates.length - 1] || '—'}`;
    }
    if (sumEl) {
      sumEl.innerHTML = `
        <div>实际 ¥${(sum.actual_final || 0).toLocaleString()}</div>
        <div>钱盾 ¥${(sum.qiandun_final || 0).toLocaleString()}</div>
        <div class="${cls}">${sign}¥${out.toLocaleString()} (${sign}${pct}%)</div>
        <div style="color: var(--ink-3); margin-top: 2px;">${sum.decisions_used || 0} signal · ${sum.actions_taken || 0} 动作</div>
      `;
    }
  }

  function cfRenderActions(actions) {
    const list = $('cfActionsList');
    if (!list) return;
    if (!actions || !actions.length) {
      list.innerHTML = '<div class="cf-empty-sm">暂无钱盾调整动作 (区间内无 signal 或全部为 WATCH/NEUTRAL)。</div>';
      return;
    }
    const rows = actions.slice(0, 60).map(a => {
      const decCls = classToken(a.decision || 'unknown');
      const actCls = classToken(a.action || 'unknown');
      return `<div class="cf-action-row">
        <span class="cf-date">${esc(a.date || '')}</span>
        <span class="cf-code">${esc(a.code || '')}</span>
        <span class="cf-decision is-${decCls}">${esc(a.decision || '—')}</span>
        <span class="cf-action is-${actCls}">${esc(a.action || '—')}</span>
        <span class="cf-shares">${a.shares_after || 0} 股 · 现金 ¥${(a.cash_after || 0).toFixed(0)}</span>
      </div>`;
    }).join('');
    const more = actions.length - 60;
    list.innerHTML = rows + (more > 0 ? `<div class="cf-empty-sm" style="padding: 6px 4px;">+${more} 更多</div>` : '');
  }

  function cfRenderChart(data) {
    const svg = $('cfChart');
    if (!svg) return;
    const empty = $('cfEmpty');
    const dates = data.dates || [];
    const actual = data.actual_curve || [];
    const qiandun = data.qiandun_curve || [];
    const actions = data.actions || [];
    if (!dates.length || actual.length === 0) {
      svg.innerHTML = '';
      if (empty) empty.style.display = 'flex';
      return;
    }
    if (empty) empty.style.display = 'none';

    // viewBox: 0 0 800 320
    const W = 800, H = 320, P = { l: 56, r: 16, t: 16, b: 28 };
    const innerW = W - P.l - P.r;
    const innerH = H - P.t - P.b;
    const n = dates.length;
    const all = actual.concat(qiandun);
    let minV = Math.min(...all);
    let maxV = Math.max(...all);
    if (minV === maxV) { minV -= 1; maxV += 1; }
    const pad = (maxV - minV) * 0.05;
    minV -= pad; maxV += pad;
    const xAt = i => P.l + (i / Math.max(n - 1, 1)) * innerW;
    const yAt = v => P.t + (1 - (v - minV) / (maxV - minV)) * innerH;

    const path = arr => arr.map((v, i) => `${i === 0 ? 'M' : 'L'} ${xAt(i).toFixed(2)} ${yAt(v).toFixed(2)}`).join(' ');
    const area = arr => `${path(arr)} L ${xAt(arr.length - 1).toFixed(2)} ${(P.t + innerH).toFixed(2)} L ${xAt(0).toFixed(2)} ${(P.t + innerH).toFixed(2)} Z`;

    // grid lines (4 横线)
    const grid = [];
    for (let g = 0; g <= 4; g++) {
      const y = P.t + (g / 4) * innerH;
      const v = maxV - (g / 4) * (maxV - minV);
      grid.push(`<line class="cf-grid-line" x1="${P.l}" y1="${y.toFixed(2)}" x2="${P.l + innerW}" y2="${y.toFixed(2)}" />`);
      grid.push(`<text class="cf-axis-label" x="${P.l - 6}" y="${(y + 3).toFixed(2)}" text-anchor="end">¥${(v / 1000).toFixed(1)}k</text>`);
    }
    // x 轴 label: 起 / 终
    const xLabels = [];
    if (n >= 2) {
      xLabels.push(`<text class="cf-axis-label" x="${P.l}" y="${H - 8}" text-anchor="start">${esc(dates[0].slice(5))}</text>`);
      xLabels.push(`<text class="cf-axis-label" x="${P.l + innerW}" y="${H - 8}" text-anchor="end">${esc(dates[n - 1].slice(5))}</text>`);
    }

    // actions marker
    const markers = actions.slice(0, 60).map(a => {
      const i = dates.indexOf(a.date);
      if (i < 0) return '';
      // 用 qiandun 曲线值作为 y 锚点
      const y = yAt(qiandun[i] || actual[i] || 0);
      const x = xAt(i);
      const isBuy = a.action === 'buy';
      return `<circle class="${isBuy ? 'cf-marker-buy' : 'cf-marker-sell'}" cx="${x.toFixed(2)}" cy="${y.toFixed(2)}" r="3" />`;
    }).join('');

    svg.innerHTML = `
      ${grid.join('')}
      ${xLabels.join('')}
      <path class="cf-area-actual" d="${area(actual)}" />
      <path class="cf-area-qiandun" d="${area(qiandun)}" />
      <path class="cf-line-actual" d="${path(actual)}" />
      <path class="cf-line-qiandun" d="${path(qiandun)}" />
      ${markers}
      <g transform="translate(${P.l}, ${P.t - 6})">
        <rect x="0" y="-12" width="120" height="18" fill="var(--bg-2)" stroke="var(--line)" rx="3" />
        <line x1="6" y1="-3" x2="22" y2="-3" class="cf-line-actual" />
        <text class="cf-axis-label" x="26" y="0">实际持仓</text>
        <line x1="76" y1="-3" x2="92" y2="-3" class="cf-line-qiandun" />
        <text class="cf-axis-label" x="96" y="0">钱盾信号</text>
      </g>
    `;
  }

  async function cfRun() {
    const btn = $('cfRunBtn');
    const holdingsEl = $('cfHoldings');
    const startEl = $('cfStartDate');
    const endEl = $('cfEndDate');
    const unitEl = $('cfUnitShares');
    if (!holdingsEl || !startEl || !endEl) return;
    let holdings;
    try {
      holdings = JSON.parse(holdingsEl.value || '[]');
      if (!Array.isArray(holdings)) throw new Error('not array');
    } catch (e) {
      showError('实际持仓 JSON 格式不对: ' + e.message);
      return;
    }
    if (!holdings.length) {
      showError('实际持仓不能为空');
      return;
    }
    if (!startEl.value || !endEl.value) {
      showError('起始日 / 结束日必填');
      return;
    }
    if (startEl.value > endEl.value) {
      showError('起始日必须 <= 结束日');
      return;
    }
    if (btn) {
      btn.disabled = true;
      btn.querySelector('span') || (btn.textContent = '跑对照中…');
    }
    const empty = $('cfEmpty');
    if (empty) empty.textContent = '跑对照中…';
    try {
      /* v6.5 (对齐后端限流): 对照是廉价 JSON 调用, 收到 429 自动按
         Retry-After 等一次再试, 避免把限流错误甩到用户脸上。 */
      let r = await fetch('/api/v1/simulator/counterfactual', {
        method: 'POST',
        headers: apiHeaders({ 'Content-Type': 'application/json', Accept: 'application/json' }),
        body: JSON.stringify({
          holdings,
          start_date: startEl.value,
          end_date: endEl.value,
          unit_shares: parseInt(unitEl?.value || '100', 10),
        }),
      });
      if (r.status === 429) {
        const retryAfter = _readRetryAfterSeconds(r);
        showFallbackToast(`对照被限流, ${retryAfter}秒后自动重试一次…`);
        await new Promise(r2 => setTimeout(r2, retryAfter * 1000));
        r = await fetch('/api/v1/simulator/counterfactual', {
          method: 'POST',
          headers: apiHeaders({ 'Content-Type': 'application/json', Accept: 'application/json' }),
          body: JSON.stringify({
            holdings,
            start_date: startEl.value,
            end_date: endEl.value,
            unit_shares: parseInt(unitEl?.value || '100', 10),
          }),
        });
      }
      const env = await r.json();
      // Envelope shape: {ok, data, meta} on success; {ok:false, error:{code, message, details}, meta} on failure.
      // The error envelope's ``error.message`` carries the user-facing
      // detail (mapped from ``detail`` server-side); fall back through the
      // chain so an un-enveloped legacy body still surfaces a useful string.
      const errMsg = (env && env.error && (env.error.message || env.error.code))
        || env?.message
        || env?.detail
        || (typeof env === 'string' ? env : '')
        || r.statusText
        || `HTTP ${r.status}`;
      if (!r.ok || env?.ok === false || env?.error) {
        showError('对照失败: ' + errMsg);
        if (empty) empty.textContent = '跑对照失败';
        return;
      }
      // Unwrap envelope. Older callers passed the bare counterfactual result;
      // we tolerate that too so a non-enveloped response still renders.
      const data = (env && env.ok && env.data) ? env.data : env;
      if (!data || !Array.isArray(data.dates)) {
        showError('对照失败: 返回数据格式异常');
        if (empty) empty.textContent = '跑对照失败';
        return;
      }
      cfRenderSummary(data);
      cfRenderChart(data);
      cfRenderActions(data.actions || []);
    } catch (err) {
      showError('网络错误: ' + (err?.message || err));
      if (empty) empty.textContent = '跑对照失败';
    } finally {
      if (btn) {
        btn.disabled = false;
      }
    }
  }

  function cfLoadSample() {
    const sample = [
      { code: '000001.SZ', shares: 1000, cost_basis: 10.5 },
      { code: '600519.SH', shares: 100, cost_basis: 1800 },
    ];
    const h = $('cfHoldings');
    if (h) h.value = JSON.stringify(sample, null, 2);
  }

  // 绑定 (DOMContentLoaded 时统一)

  async function loadStatus() {
    try {
      const r = await fetch(API.status, {
        headers: apiHeaders({ Accept: 'application/json' }),
      });
      const env = await r.json();
      // v5: envelope {ok, data, meta}; unwrap to data.
      const d = (env && env.ok && env.data) ? env.data : env;
      $('statusDot').className = 'status-dot ok';
      $('statusText').textContent = `${d.llm_provider || '-'} · ${d.llm_model || '-'}`;
      renderSessionMeta({
        trade_date: tradeDateValue(),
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
    agentSpeakCount = 0;
    currentRound = 0;
    Object.keys(latestTurnByAgent).forEach(key => delete latestTurnByAgent[key]);
    $('rtData').innerHTML = '';
    $('evidenceStatus').textContent = '待采集';
    $('evidenceBoard').innerHTML = '<div class="discussion-empty compact">数据开始后展示板块、涨停、资金、新闻和供应商状态。</div>';
    $('qualityPanel').className = 'quality-panel is-empty';
    $('qualityPanel').textContent = '等待数据源覆盖评分。';
    $('activeSpeaker').textContent = '等待开会';
    $('roundtableMap').innerHTML = '<div class="table-core"><span>Roundtable</span><strong>等待问题</strong></div>';
    $('speakerGrid').innerHTML = '<div class="discussion-empty compact">等待主持人点名。</div>';
    /* v6.5: 不再清空 #rtFlow — 让对话流自然累积, hideWelcome 由 streamRoundtable 触发 */
    $('turnCounter').textContent = '0 条记录';
    $('logCounter').textContent = '0 条日志';
    $('runLogList').innerHTML = '<div class="discussion-empty compact" id="runLogEmpty">运行开始后展示系统日志。</div>';
    $('rtVerdict').innerHTML = '';
    const sourcePlanEl = $('sourcePlan');
    if (sourcePlanEl) sourcePlanEl.innerHTML = '<div class="empty-note">点击审计或正式分析后，实时显示正在搜集什么数据、新闻和因子。</div>';
    const etfPanel = $('etfRecommendationPanel');
    if (etfPanel) {
      etfPanel.hidden = true;
      etfPanel.className = 'etf-reco-panel';
      etfPanel.innerHTML = '<div class="etf-reco-empty"><strong>ETF 推荐</strong><small>市场热点圆桌会在这里输出 1-3 只 ETF 代码, 并附「不构成交易建议」声明。</small></div>';
    }
    $('memoryContext').textContent = '记忆仅用于延续对话表达，不参与路线判定、候选排序或交易裁定。';
    const selectedTradeDate = tradeDateValue(todayIso());
    /* v6.2: intent-panel DOM 已下线 (路线判定集成到 route-bar), 这里 null-safe 跳过 */
    if ($('intentPanel')) {
      const intentPanel = $('intentPanel');
      intentPanel.className = 'intent-panel is-empty';
      intentPanel.innerHTML = `<div><span>路线判定</span><strong>点击快捷按钮</strong><small>点击上方快捷按钮或输入问题后按 Enter 自动判断分析路线。</small></div>${renderTradeDateControl(selectedTradeDate)}`;
    }
    bindTradeDateInput(selectedTradeDate);
    document.querySelectorAll('.process-step, .phase-step').forEach(step => {
      step.classList.remove('is-active', 'is-done', 'is-failed');
    });
    resetRunSteps();
    const _ms4 = $('meetingStatus'); if (_ms4) _ms4.textContent = '准备启动';
    const _mc4 = $('meetingClock'); if (_mc4) _mc4.textContent = '--';
  }

  function resetAll() {
    if (running && abortCtrl) abortCtrl.abort();
    running = false;
    clearRun();
    refreshActionButtons();
  }


  /* ═══════════════════════════════════════════════════════════
     Layer 2-F: 5-tab 路由 + scan 实时进度 + ErrorBoundary + 快捷键
     自包含 IIFE, 避免污染外部 let/const
     ═══════════════════════════════════════════════════════════ */
  (function () {
    'use strict';

    // 2 功能极简 (2026-08-05): 今日推荐 (板块+ETF) / ETF评估. account/risk/data 已下线.
    const TABS = ['roundtable', 'etf_eval'];
    const TAB_PATHS = {
      roundtable: '/',
      etf_eval: '/console/etf',
    };
    const INPUT_BAR_TAB = 'roundtable';
    const FETCH_CACHE = Object.create(null);   // {endpoint: {ok, data, ts}}
    const FETCH_TTL_MS = 30_000;
    let currentTab = 'roundtable';
    let scanEventSource = null;
    let scanRunStart = 0;
    let scanTickerTimer = null;

    function $(id) { return document.getElementById(id); }
    function esc(s) {
      return String(s == null ? '' : s)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
    }

    /* ── 1. Tab 路由 (History API) ── */

    function tabFromPath() {
      const p = window.location.pathname || '/';
      for (const t of TABS) {
        if (t === 'roundtable' && (p === '/' || p === '')) return t;
        if (p === TAB_PATHS[t]) return t;
      }
      return 'roundtable';
    }

    function activateTab(name, opts) {
      if (!TABS.includes(name)) name = 'roundtable';
      currentTab = name;
      document.body.dataset.activeTab = name;

      // 切 tab panel
      document.querySelectorAll('[data-tab-panel]').forEach(el => {
        if (el.getAttribute('data-tab-panel') === name) {
          el.hidden = false;
        } else {
          el.hidden = true;
        }
      });

      // 切 tab nav active 态
      document.querySelectorAll('[data-tab-link]').forEach(el => {
        const target = el.getAttribute('data-tab-link');
        if (target === name) el.classList.add('is-active');
        else el.classList.remove('is-active');
      });

      // 输入栏: 只在 roundtable 显示
      const bar = $('inputBar');
      if (bar) {
        if (name === INPUT_BAR_TAB) bar.style.display = '';
        else bar.style.display = 'none';
      }

      // 触发该 tab 的首次 fetch
      hydrateTab(name, opts);
    }

    function navigateTab(name, push) {
      if (!TABS.includes(name)) return;
      if (push) {
        const url = TAB_PATHS[name] || '/';
        if (window.location.pathname !== url) {
          window.history.pushState({ tab: name }, '', url);
        }
      }
      activateTab(name, { firstLoad: false });
    }

    // 拦截 tab 链接的默认行为
    document.querySelectorAll('[data-tab-link]').forEach(el => {
      el.addEventListener('click', (e) => {
        const target = el.getAttribute('data-tab-link');
        if (!TABS.includes(target)) return;
        e.preventDefault();
        navigateTab(target, true);
      });
    });
    // 浏览器前进/后退
    window.addEventListener('popstate', () => {
      activateTab(tabFromPath(), { firstLoad: false });
    });

    /* ── 2. Tab 内 fetch (account / risk / review) ── */

    async function fetchJsonCached(endpoint) {
      const cached = FETCH_CACHE[endpoint];
      if (cached && Date.now() - cached.ts < FETCH_TTL_MS) {
        return cached.data;
      }
      const res = await fetch(endpoint, {
        headers: apiHeaders({ Accept: 'application/json' }),
      });
      if (!res.ok) {
        // Envelope unwrap: {ok:false, error:{...}} or fallback
        let detail = `HTTP ${res.status}`;
        try {
          const body = await res.json();
          detail = body?.error?.message || body?.detail || detail;
        } catch (_) { /* swallow */ }
        throw new Error(detail);
      }
      const body = await res.json();
      const data = body && typeof body === 'object' && 'data' in body ? body.data : body;
      FETCH_CACHE[endpoint] = { data, ok: true, ts: Date.now() };
      return data;
    }

    function renderErrorInto(targetEl, message) {
      targetEl.innerHTML = '';
      const div = document.createElement('div');
      div.className = 'inline-error';
      div.innerHTML = `<span class="inline-error-icon">⚠</span> <span>${esc(message)}</span>`;
      targetEl.appendChild(div);
    }

    function renderJsonInto(targetEl, data) {
      targetEl.innerHTML = '';
      const pre = document.createElement('pre');
      pre.className = 'endpoint-json';
      try {
        pre.textContent = JSON.stringify(data, null, 2);
      } catch (_) {
        pre.textContent = String(data);
      }
      targetEl.appendChild(pre);
    }

    function renderInto(targetEl, data) {
      // v5 路由: 优先用 endpoint 专属 renderer; 没有就 fallback 到 JSON dump
      const endpoint = targetEl.getAttribute('data-endpoint');
      const bodyId = targetEl.id || '';
      const reg = (window.__v5 && window.__v5.tabRenderers) || {};
      const renderer = reg[endpoint] || reg['#' + bodyId] || reg['*'];
      if (typeof renderer === 'function') {
        try {
          renderer(targetEl, data);
          return;
        } catch (e) {
          // renderer 失败 fallback 到 JSON
          // eslint-disable-next-line no-console
          console.error('[v5] tab renderer failed for', endpoint, e);
        }
      }
      renderJsonInto(targetEl, data);
    }

    async function hydrateBody(targetEl) {
      if (!targetEl) return;
      const endpoint = targetEl.getAttribute('data-endpoint');
      if (!endpoint) return;
      try {
        const data = await fetchJsonCached(endpoint);
        renderInto(targetEl, data);
      } catch (err) {
        renderErrorInto(targetEl, err && err.message ? err.message : 'fetch failed');
      }
    }

    function hydrateTab(name, opts) {
      // Roundtable 不在 hydrate 范围内 (它有自己的逻辑)
      if (name === 'roundtable') return;

      const cards = document.querySelectorAll(
        `[data-tab-panel="${name}"] [data-endpoint]`
      );
      const firstLoad = opts && opts.firstLoad;
      cards.forEach(targetEl => {
        const endpoint = targetEl.getAttribute('data-endpoint');
        // 第一次进入该 tab: 全部拉一次; 之后只拉没有缓存的
        if (!firstLoad && FETCH_CACHE[endpoint]) {
          renderInto(targetEl, FETCH_CACHE[endpoint].data);
          return;
        }
        hydrateBody(targetEl);
      });
    }

    // Data tab 的"刷新"按钮
    const dataHealthRefresh = $('dataHealthRefreshBtn');
    if (dataHealthRefresh) {
      dataHealthRefresh.addEventListener('click', () => {
        delete FETCH_CACHE['/api/v1/data/health'];
        const body = $('dataHealthBody');
        if (body) {
          body.innerHTML = '<div class="skeleton skeleton-card"><div class="skeleton-row skeleton-row-50"></div><div class="skeleton-row skeleton-row-70"></div></div>';
          hydrateBody(body);
        }
      });
    }

    /* ── 3. Scan Stream (SSE) ── */

    function setScanStep(stepName, state) {
      const el = document.querySelector(`[data-scan-step="${stepName}"]`);
      if (!el) return;
      el.classList.remove('is-active', 'is-done', 'is-error');
      if (state) el.classList.add(state);
    }

    function clearScanSteps() {
      ['start', 'scan', 'collect_shared', 'collect_tickers', 'end'].forEach(s => {
        setScanStep(s, null);
      });
    }

    function appendScanEvent(ev) {
      const log = $('scanEventLog');
      if (!log) return;
      // 第一次追加: 清空占位
      const empty = log.querySelector('.scan-event-empty');
      if (empty) empty.remove();

      const t = ev.ts ? new Date(ev.ts * 1000).toLocaleTimeString('zh-CN', { hour12: false }) : '';
      const kind = ev.event || 'message';
      const row = document.createElement('div');
      row.className = 'scan-event';
      const detail = (() => {
        if (kind === 'start') return `trade_date=${ev.trade_date || '-'}`;
        if (kind === 'phase_start') return `phase=${ev.phase}`;
        if (kind === 'phase_end') {
          const bits = [];
          if (ev.candidates != null) bits.push(`candidates=${ev.candidates}`);
          if (ev.channels) bits.push(`channels=${ev.channels.length}`);
          if (ev.route_attempts != null) bits.push(`attempts=${ev.route_attempts}`);
          if (ev.elapsed_ms != null) bits.push(`${ev.elapsed_ms}ms`);
          return bits.join(' · ');
        }
        if (kind === 'ticker_start') return `${ev.ticker || ''} ${ev.name || ''} (${(ev.index ?? 0) + 1}/${ev.total ?? '-'})`;
        if (kind === 'ticker_end') {
          const bits = [`status=${ev.status || '?'}`];
          if (ev.daily_count != null) bits.push(`daily=${ev.daily_count}`);
          if (ev.news_count != null) bits.push(`news=${ev.news_count}`);
          if (ev.elapsed_ms != null) bits.push(`${ev.elapsed_ms}ms`);
          if (ev.error) bits.push(`err=${ev.error}`);
          return `${ev.ticker || ''} ${ev.name || ''} · ${bits.join(' · ')}`;
        }
        if (kind === 'error') return `phase=${ev.phase || '-'} · ${ev.message || 'unknown'}`;
        if (kind === 'end') {
          const bits = [];
          if (ev.results != null) bits.push(`results=${ev.results}`);
          if (ev.collected != null) bits.push(`collected=${ev.collected}`);
          if (ev.elapsed_ms != null) bits.push(`${ev.elapsed_ms}ms`);
          return bits.join(' · ') || 'done';
        }
        if (kind === 'stream_close') return 'ok';
        return JSON.stringify(ev);
      })();
      row.innerHTML =
        `<span class="scan-event-time">${esc(t)}</span>` +
        `<span class="scan-event-kind scan-event-kind-${esc(kind)}">${esc(kind)}</span>` +
        `<span class="scan-event-detail">${esc(detail)}</span>`;
      log.appendChild(row);
      log.scrollTop = log.scrollHeight;
    }

    function setScanChannel(text) {
      const el = $('scanCurrentChannel');
      if (el) el.textContent = text || '空闲';
    }

    function setScanStatusBadge(text, kind) {
      const el = $('scanStreamStatus');
      if (!el) return;
      el.textContent = text;
      el.classList.remove('is-ok', 'is-warn', 'is-err', 'is-active');
      if (kind) el.classList.add(kind);
    }

    function updateScanElapsed() {
      if (!scanRunStart) return;
      const ms = Date.now() - scanRunStart;
      const sec = (ms / 1000).toFixed(1);
      const live = $('scanElapsedLive');
      if (live) live.textContent = sec;
      const elapsed = $('scanElapsed');
      if (elapsed) elapsed.textContent = sec + 's';
    }

    function setScanRunning(running) {
      const startBtn = $('scanStreamStartBtn');
      const stopBtn = $('scanStreamStopBtn');
      const dateInput = $('scanStreamDate');
      const topnInput = $('scanStreamTopN');
      if (startBtn) startBtn.disabled = running;
      if (stopBtn) stopBtn.disabled = !running;
      if (dateInput) dateInput.disabled = running;
      if (topnInput) topnInput.disabled = running;
    }

    function resetScanUi() {
      clearScanSteps();
      setScanChannel('等待启动');
      $('scanCollectedCount').textContent = '0';
      $('scanTotalCount').textContent = '--';
      $('scanTickerProgress').textContent = '0/0';
      $('scanElapsedLive').textContent = '0.0';
      $('scanElapsed').textContent = '--';
      const log = $('scanEventLog');
      if (log) {
        log.innerHTML = '<div class="scan-event-empty">点击"开始扫描"启动 SSE 实时进度, 事件流会按时间顺序显示在下方。</div>';
      }
      const wrap = $('scanResultTableWrap');
      if (wrap) wrap.hidden = true;
      const table = $('scanResultTable');
      if (table) table.innerHTML = '';
    }

    function startScanStream() {
      if (scanEventSource) {
        try { scanEventSource.close(); } catch (_) { /* ignore */ }
        scanEventSource = null;
      }
      resetScanUi();
      scanRunStart = Date.now();
      if (scanTickerTimer) clearInterval(scanTickerTimer);
      scanTickerTimer = setInterval(updateScanElapsed, 100);

      const dateInput = $('scanStreamDate');
      const topnInput = $('scanStreamTopN');
      const params = new URLSearchParams();
      if (dateInput && dateInput.value) params.set('trade_date', dateInput.value);
      if (topnInput && topnInput.value) params.set('top_n', topnInput.value);
      const url = '/api/v1/scan/stream' + (params.toString() ? '?' + params.toString() : '');
      setScanStatusBadge('连接中…', 'is-active');
      setScanChannel('正在连接 SSE…');
      setScanRunning(true);

      const es = new EventSource(url);
      scanEventSource = es;

      es.onopen = () => {
        setScanStatusBadge('运行中', 'is-active');
        setScanChannel('SSE 已建立, 等待 start 事件');
        setScanStep('start', 'is-active');
        // B-10: 顶栏 statusDot 同步绿色
        setStatusDot('is-ok');
      };
      es.onerror = () => {
        // P0 fix: EventSource 在流正常结束 (server side close) 时也会触发 onerror，
        // 且 readyState=2 (CLOSED)。只有未主动关闭且 readyState!=2 才算真错误。
        if (es.readyState === EventSource.CLOSED) {
          // 流已结束, 状态由 onmessage 中的 stream_close 事件决定, 不在这里覆盖 badge
          return;
        }
        setScanStatusBadge('连接异常', 'is-err');
        setScanChannel('SSE 连接错误 (查看事件日志)');
        setScanStep('end', 'is-error');
        // B-10: 顶栏 statusDot 同步红色
        setStatusDot('is-err');
      };
      es.onmessage = (msg) => {
        let ev;
        try { ev = JSON.parse(msg.data); } catch (_) { return; }
        handleScanEvent(ev);
      };
    }

    function stopScanStream(reason) {
      if (scanEventSource) {
        try { scanEventSource.close(); } catch (_) { /* ignore */ }
        scanEventSource = null;
      }
      if (scanTickerTimer) {
        clearInterval(scanTickerTimer);
        scanTickerTimer = null;
      }
      setScanRunning(false);
      setScanStatusBadge(reason || '已停止', reason === '已完成' ? 'is-ok' : 'is-warn');
      setScanChannel(reason || '已停止');
    }

    function handleScanEvent(ev) {
      appendScanEvent(ev);
      switch (ev.event) {
        case 'start':
          setScanStep('start', 'is-done');
          setScanStep('scan', 'is-active');
          setScanChannel(`解析交易日 ${ev.trade_date || '-'}`);
          break;
        case 'phase_start':
          if (ev.phase === 'collect_shared') {
            setScanStep('scan', 'is-done');
            setScanStep('collect_shared', 'is-active');
            setScanChannel('采集共享数据');
          }
          break;
        case 'phase_end':
          if (ev.phase === 'scan') {
            setScanChannel(`扫描完成, 候选 ${ev.candidates ?? 0}`);
          } else if (ev.phase === 'collect_shared') {
            setScanStep('collect_shared', 'is-done');
            setScanStep('collect_tickers', 'is-active');
            setScanChannel('开始逐票采集');
          }
          break;
        case 'ticker_start': {
          const idx = (ev.index ?? 0) + 1;
          const total = ev.total ?? 0;
          $('scanCollectedCount').textContent = String(idx - 1);
          $('scanTotalCount').textContent = String(total);
          $('scanTickerProgress').textContent = `${idx - 1}/${total}`;
          setScanChannel(`${ev.ticker || ''} ${ev.name || ''} (${idx}/${total})`);
          break;
        }
        case 'ticker_end': {
          const collected = (parseInt($('scanCollectedCount').textContent, 10) || 0) + 1;
          $('scanCollectedCount').textContent = String(collected);
          $('scanTickerProgress').textContent = `${collected}/${$('scanTotalCount').textContent}`;
          break;
        }
        case 'error':
          setScanStatusBadge('错误', 'is-err');
          setScanChannel(`错误 [${ev.phase || '-'}]: ${ev.message || ''}`);
          setScanStep('end', 'is-error');
          stopScanStream('异常停止');
          break;
        case 'end':
          setScanStep('end', 'is-done');
          $('scanElapsed').textContent = `${((ev.elapsed_ms || 0) / 1000).toFixed(1)}s`;
          setScanChannel(`完成 (results=${ev.results ?? 0}, collected=${ev.collected ?? 0})`);
          // 收集 ticker_end 摘要, 渲染结果表
          renderScanResultsTable();
          stopScanStream('已完成');
          /* v6: 数据 tab 扫描完成, 同步刷新 gate 状态, 让用户回到圆桌 tab 时数据已就绪 */
          if (typeof checkDataGate === 'function') {
            checkDataGate();
          }
          break;
        case 'stream_close':
        default:
          break;
      }
    }

    function renderScanResultsTable() {
      const log = $('scanEventLog');
      if (!log) return;
      const rows = [];
      log.querySelectorAll('.scan-event').forEach(rowEl => {
        const kind = rowEl.querySelector('.scan-event-kind')?.textContent || '';
        const detail = rowEl.querySelector('.scan-event-detail')?.textContent || '';
        if (kind === 'ticker_end') {
          // detail: "000001.SZ 平安银行 · status=ok · daily=20 · news=3 · 12ms"
          const m = detail.match(/^(\S+)\s+(.*?)\s+·\s+status=(\S+)/);
          if (m) rows.push({ ticker: m[1], name: m[2], status: m[3], detail });
        }
      });
      const wrap = $('scanResultTableWrap');
      const table = $('scanResultTable');
      const counter = $('scanResultCount');
      if (!wrap || !table) return;
      if (rows.length === 0) {
        wrap.hidden = true;
        return;
      }
      wrap.hidden = false;
      counter.textContent = String(rows.length);
      table.innerHTML =
        '<div class="scan-result-row is-header">' +
        '<span>#</span><span>代码</span><span>名称</span>' +
        '<span style="text-align:right">状态</span><span>耗时</span><span>详情</span>' +
        '</div>' +
        rows.map((r, i) => {
          const elapsedMatch = r.detail.match(/(\d+(?:\.\d+)?)ms/);
          const elapsed = elapsedMatch ? `${elapsedMatch[1]}ms` : '-';
          return `<div class="scan-result-row">` +
            `<span>${i + 1}</span>` +
            `<span class="scan-result-ticker">${esc(r.ticker)}</span>` +
            `<span>${esc(r.name)}</span>` +
            `<span style="text-align:right">${esc(r.status)}</span>` +
            `<span style="text-align:right">${esc(elapsed)}</span>` +
            `<span>${esc(r.detail)}</span>` +
            `</div>`;
        }).join('');
    }

    const scanStartBtn = $('scanStreamStartBtn');
    const scanStopBtn = $('scanStreamStopBtn');
    if (scanStartBtn) scanStartBtn.addEventListener('click', startScanStream);
    if (scanStopBtn) scanStopBtn.addEventListener('click', () => stopScanStream('已停止'));

    // 默认值: 今天 / 10
    const scanDateInput = $('scanStreamDate');
    if (scanDateInput && !scanDateInput.value) {
      const d = new Date();
      d.setMinutes(d.getMinutes() - d.getTimezoneOffset());
      scanDateInput.value = d.toISOString().slice(0, 10);
    }
    // 与圆桌的交易日同步
    const roundtableDate = $('tradeDate');
    if (roundtableDate && scanDateInput) {
      const sync = () => {
        const value = roundtableDate && typeof roundtableDate.value === 'string' ? roundtableDate.value : '';
        if (value) scanDateInput.value = value;
      };
      roundtableDate.addEventListener('change', sync);
      sync();
    }

    /* ── 4. ErrorBoundary (Layer 2-F) ── */
    /* B-7: ErrorBoundary 已上移到 IIFE-1 顶部，覆盖整个文件早期错误 */

    /* ── 5. 快捷键 (Layer 2-F) ── */

    document.addEventListener('keydown', (e) => {
      // 输入框 / textarea 焦点时不拦截 (Esc 仍生效)
      const inEditable = e.target && (
        e.target.matches('input, textarea, select') ||
        e.target.isContentEditable
      );
      if (inEditable && e.key !== 'Escape') return;
      // 修饰键按住时不动
      if (e.ctrlKey || e.metaKey || e.altKey) return;

      if (e.key === 'Escape') {
        // 关闭所有 drawer
        document.querySelectorAll('.drawer.is-open').forEach(d => {
          d.classList.remove('is-open');
          d.setAttribute('aria-hidden', 'true');
        });
        hideErrorBoundary();
        return;
      }
      if (e.key === '/') {
        const i = $('input');
        if (i && currentTab === 'roundtable') {
          e.preventDefault();
          i.focus();
        }
        return;
      }
      if (e.key === 'r' || e.key === 'R') {
        e.preventDefault();
        // B-11: 切到圆桌 tab；自动启动等用户填入问题后点发送
        navigateTab('roundtable', true);
        return;
      }
      if (e.key === 'n' || e.key === 'N') {
        e.preventDefault();
        if (typeof newConversation === 'function') newConversation();
        else if (typeof openConversationDrawer === 'function') openConversationDrawer();
        return;
      }
    });

    /* ── 6. ETF 评估 (功能 2): 独立 SSE 消费, 渲染进 #etfEvalBody ── */

    async function runEtfEval() {
      const codeEl = $('etfEvalCode');
      const body = $('etfEvalBody');
      const code = ((codeEl && codeEl.value) || '').trim();
      if (!code) {
        if (body) body.innerHTML = '<div class="discussion-empty compact">请输入 ETF 代码。</div>';
        return;
      }
      if (!isLiveRunArmed()) {
        if (body) body.innerHTML = `<div class="discussion-empty compact">${esc(liveUnlockHint())}</div>`;
        return;
      }
      if (body) {
        body.innerHTML = `<div class="etf-eval-running">正在评估 <strong>${esc(code)}</strong> …</div>`;
      }
      const headers = apiHeaders({ 'Content-Type': 'application/json' });
      const providerOverride = llmProvider ? llmProvider.value.trim() : '';
      const modelOverride = llmModel ? llmModel.value.trim() : '';
      const apiKeyOverride = llmApiKey ? normalizeApiKeyInput(llmApiKey.value) : '';
      if (providerOverride) headers['X-LLM-Provider'] = providerOverride;
      if (modelOverride) headers['X-LLM-Model'] = modelOverride;
      if (apiKeyOverride) headers['X-LLM-API-Key'] = apiKeyOverride;
      const payload = {
        q: code,
        trade_date: tradeDateValue(),
        conversation_id: '',
        live_confirmed: true,
      };
      try {
        const res = await fetch('/api/v1/roundtable/run', {
          method: 'POST', headers, body: JSON.stringify(payload),
        });
        if (!res.ok) throw new Error('HTTP ' + res.status);
        const reader = res.body.getReader();
        const dec = new TextDecoder();
        let buf = '';
        const render = ev => {
          if (!body) return;
          if (ev.type === 'agent_speak' || ev.type === 'verdict') {
            body.innerHTML = '<div class="etf-eval-result">' + renderMd(ev.text || '') + '</div>';
          } else if (ev.type === 'data_source') {
            const items = (ev.items || []).map(i => `${esc(i.name)}: ${esc(i.status)}`).join(' · ');
            body.innerHTML = `<div class="etf-eval-running">数据：${items}</div>`;
          } else if (ev.type === 'error') {
            body.innerHTML = `<div class="discussion-empty compact">${esc(ev.message || '评估失败')}</div>`;
          }
        };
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
              render(ev);
            }
          }
        }
      } catch (err) {
        if (body) {
          body.innerHTML = `<div class="discussion-empty compact">${esc(friendlyNetworkError(err, '评估失败'))}</div>`;
        }
      }
    }

    const etfEvalBtn = $('etfEvalBtn');
    if (etfEvalBtn) etfEvalBtn.addEventListener('click', runEtfEval);
    const etfEvalCode = $('etfEvalCode');
    if (etfEvalCode) {
      etfEvalCode.addEventListener('keydown', e => {
        if (e.key === 'Enter') runEtfEval();
      });
    }

    /* ── 7. 初始化 ── */

    /* v6.5: 对话式 UI 入口 (welcome / 折叠 / 深度思考) 已在 Layer 2-F IIFE 外定义
       (见文件顶部), 这样 L683 的顶层 initColCollapse()/initWelcome() 调用能正确找到. */

    activateTab(tabFromPath(), { firstLoad: true });
  })();

/* ═══════════════════════════════════════════════════════════════
   v5: 新增功能 - evidence_kpi / risk snapshot / data source list
   - 不破坏现有 IIFE 内函数; 通过独立函数挂到 window 上
   - 复用 IIFE 已有的 $ / 等价 helpers
   ═══════════════════════════════════════════════════════════════ */
(() => {
  const $ = id => document.getElementById(id);
  const esc = s => String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');

  /* v5: 渲染 8 KPI 证据网格 (从 evidence_kpi 事件) */
  function renderEvidenceKpi(items) {
    const board = $('evidenceKpiBoard');
    const grid = $('kpiGrid');
    if (!board || !grid) return;
    const list = Array.isArray(items) ? items : [];
    if (!list.length) {
      board.hidden = true;
      return;
    }
    board.hidden = false;
    grid.innerHTML = list.map(k => {
      const status = k.status || 'missing';
      const value = k.value == null ? '--' : String(k.value);
      const unit = k.unit || '';
      const meta = k.meta || (k.delta != null ? String(k.delta) : '');
      return `
        <div class="kpi is-${classToken(status)}">
          <div class="kpi-label">
            <span class="kpi-icon">${esc(k.icon || '·')}</span>
            <span class="kpi-dot"></span>
            ${esc(k.label || k.id)}
          </div>
          <div class="kpi-value">${esc(value)}${unit ? ' ' + esc(unit) : ''}</div>
          ${meta ? `<div class="kpi-meta">${esc(meta)}</div>` : ''}
        </div>`;
    }).join('');
  }

  /* v5: 渲染风控仪表盘侧栏 (从 /api/v1/risk/snapshot) */
  function renderRiskSnapshot(snap) {
    const scoreEl = $('riskMeterScore');
    const barEl = $('riskMeterBar');
    const statusEl = $('riskMeterStatus');
    const listEl = $('riskIndicatorList');
    if (!scoreEl || !listEl) return;
    // Back-end wraps responses in {ok, data, meta}; unwrap here.
    const data = (snap && snap.ok && snap.data) ? snap.data : snap;
    const score = Number(data && data.score) || 0;
    const level = (data && data.level) || 'ok';
    scoreEl.textContent = String(score);
    if (barEl) barEl.style.width = Math.min(100, score) + '%';
    if (statusEl) {
      statusEl.className = 'risk-meter-status is-' + classToken(level);
      statusEl.textContent = level === 'ok' ? '● 正常'
        : level === 'warn' ? '● 关注' : '● 警戒';
    }
    const indicators = (data && data.indicators) || [];
    listEl.innerHTML = indicators.map(ind => {
      const status = ind.status || 'none';
      const valText = ind.value == null ? '--' : `${ind.value}${ind.unit || ''}`;
      return `<div class="risk-row is-${classToken(status)}">
        <span class="pulse-mini"></span>
        ${esc(ind.label || ind.id)} <strong>${esc(valText)}</strong>
      </div>`;
    }).join('');
  }

  /* v5: 渲染数据源列表 (从 /api/v1/data/health) */
  /* v6.2 (issue 0002 S4): 数据健康可视化 — vendor 名 → 中文 + 延迟色阶 + 健康条
     a_share_daily → A 股日线 (行情)
     sector_ranking → 板块涨跌 (板块)
     limit_up_pool → 涨停池 (板块)
     ticker_news → 个股新闻 (新闻)
     sector_news → 板块新闻 (新闻)
     etf_spot → ETF 实时 (行情)
     ... */
  const VENDOR_ZH = {
    a_share_daily:    { zh: 'A股日线',   cat: '行情', desc: '个股日 K / 复权' },
    sector_ranking:   { zh: '板块涨跌',   cat: '板块', desc: '申万/同花顺行业涨幅' },
    limit_up_pool:    { zh: '涨停池',     cat: '板块', desc: '涨停/连板结构' },
    ticker_news:      { zh: '个股新闻',   cat: '新闻', desc: '公告 / 资金 / 突发' },
    sector_news:      { zh: '板块新闻',   cat: '新闻', desc: '板块级事件' },
    etf_spot:         { zh: 'ETF 实时',   cat: '行情', desc: '场内折溢价 / 成交' },
    fund_flow:        { zh: '资金流向',   cat: '资金', desc: '北向 / 主力净流入' },
    index_daily:      { zh: '指数日线',   cat: '行情', desc: '主要指数 K 线' },
    announcement:     { zh: '公告',       cat: '新闻', desc: '上市公司公告' },
    local_cache:      { zh: '本地缓存',   cat: '缓存', desc: '本地落盘 cache' },
    akshare:          { zh: 'AkShare',    cat: '外部', desc: 'akshare 开源接口' },
    eastmoney:        { zh: '东方财富',   cat: '外部', desc: 'eastmoney 公开数据' },
    mootdx:           { zh: '通达信',     cat: '外部', desc: 'mootdx 标准通道' },
    tushare:          { zh: 'Tushare',    cat: '外部', desc: 'Tushare Pro' },
    baostock:         { zh: 'Baostock',   cat: '外部', desc: 'Baostock' },
  };
  // 数据健康面板上次刷新时间戳
  let _dataHealthLastRefresh = null;
  function renderDataSourceList(health, isLoading = false) {
    const listEl = $('dataSourceList');
    const statusEl = $('dataSourceStatus');
    if (!listEl) return;
    // 采集中显示骨架屏
    if (isLoading) {
      listEl.innerHTML = `<div class="dsv-skeleton">
        <div class="dsv-skeleton-row"><div class="dsv-skeleton-bar"></div><div class="dsv-skeleton-text"></div></div>
        <div class="dsv-skeleton-row"><div class="dsv-skeleton-bar"></div><div class="dsv-skeleton-text"></div></div>
        <div class="dsv-skeleton-row"><div class="dsv-skeleton-bar"></div><div class="dsv-skeleton-text"></div></div>
      </div>`;
      return;
    }
    const data = (health && health.ok && health.data) ? health.data : health;
    const probes = (data && data.probes) || {};
    const overall = (data && data.overall_status) || 'unknown';
    // 更新上次刷新时间戳
    _dataHealthLastRefresh = new Date();
    const refreshTime = _dataHealthLastRefresh.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' });
    if (statusEl) {
      statusEl.textContent = overall === 'ok' ? '● 全部正常'
        : overall === 'degraded' ? '● 部分降级' : '● 不可用';
      statusEl.className = 'data-source-status is-'
        + (overall === 'ok' ? 'ok' : overall === 'degraded' ? 'warn' : 'err');
    }
    // 延迟色阶阈值 (毫秒): <800 绿 / 800-2500 琥珀 / >2500 红
    const latencyTone = (ms) => {
      if (ms == null) return 'unknown';
      if (ms < 800) return 'ok';
      if (ms < 2500) return 'warn';
      return 'err';
    };
    const rows = Object.entries(probes).map(([name, p]) => {
      const status = (p && p.status) || 'unknown';
      const latency = p && p.latency_ms != null ? p.latency_ms : null;
      const meta = VENDOR_ZH[name] || { zh: name, cat: '其他', desc: '' };
      const tone = latency != null ? latencyTone(latency) : (status === 'ok' ? 'ok' : status === 'warn' ? 'warn' : 'err');
      // 进度条: 把 0-3000ms 线性映射到 0-100%
      const fill = latency != null ? Math.min(100, Math.round((latency / 3000) * 100)) : (status === 'ok' ? 100 : 30);
      const errNote = p && p.error ? `<div class="dsv-err">${esc(p.error)}</div>` : '';
      const latencyText = latency != null
        ? `<span class="dsv-latency is-${tone}">${latency}ms</span>`
        : `<span class="dsv-latency is-${tone}">--</span>`;
      return `<div class="dsv-row is-${tone}">
        <div class="dsv-bar"><span class="dsv-bar-fill is-${tone}" style="width:${fill}%"></span></div>
        <div class="dsv-main">
          <div class="dsv-name-line">
            <span class="dsv-name">${esc(meta.zh)}</span>
            <span class="dsv-cat">${esc(meta.cat)}</span>
            ${latencyText}
          </div>
          <div class="dsv-desc">${esc(meta.desc)}</div>
          ${errNote}
        </div>
      </div>`;
    }).join('');
    const footerNote = _dataHealthLastRefresh
      ? `<div class="dsv-footer">上次刷新: ${refreshTime}</div>`
      : '';
    listEl.innerHTML = (rows ? rows + footerNote : '<div class="discussion-empty compact">没有数据源</div>');
  }

  /* v5: 加载风控仪表盘 */
  async function loadRiskSnapshot() {
    try {
      const r = await fetch('/api/v1/risk/snapshot', {
        headers: apiHeaders({ Accept: 'application/json' }),
      });
      if (!r.ok) return;
      const data = await r.json();
      renderRiskSnapshot(data);
    } catch (_) { /* offline-friendly */ }
  }

  /* v6.5: 加载数据源列表 (带 loading 状态) */
  async function loadDataSourceList(options = {}) {
    const { silent = false } = options;
    try {
      // 显示 loading 骨架屏
      if (!silent) renderDataSourceList(null, true);
      const r = await fetch('/api/v1/data/health', {
        headers: apiHeaders({ Accept: 'application/json' }),
      });
      if (!r.ok) {
        if (!silent) renderDataSourceList({ probes: {}, overall_status: 'unavailable' });
        return;
      }
      const data = await r.json();
      if (!silent) renderDataSourceList(data);
    } catch (_) {
      /* offline-friendly: 网络异常时显示上次缓存状态 */
      if (!silent) {
        const listEl = $('dataSourceList');
        const statusEl = $('dataSourceStatus');
        if (statusEl) {
          statusEl.textContent = '● 网络异常';
          statusEl.className = 'data-source-status is-err';
        }
        if (listEl) {
          listEl.innerHTML = '<div class="discussion-empty compact">网络异常，请检查连接</div>';
        }
      }
    }
  }

  /* v5: 监听 SSE 事件 - 通过 fetch + ReadableStream 不行,
   * 改为通过自定义事件桥接 (v5 console.js 派发到 data_source/etf_recommendation 已有逻辑之外)
   * 在 IIFE 内 event handle 处已 patch 'evidence_kpi' 处理。
   * 这里挂全局函数让 IIFE 可调用。
   */

  /* ═══════════════════════════════════════════════════════════
     v5: 4 个 Tab 的 v5 风格 render 函数 (账户 / 风控 / 数据 / 复盘)
     - 替换默认的 JSON dump, 用 v5 暖色升级风格展示
     - 路由表 tabRenderers 挂在 window.__v5, Layer 2-F IIFE 调用
     ═══════════════════════════════════════════════════════════ */

  function fmtMoney(n) {
    if (n == null || isNaN(n)) return '--';
    const v = Number(n);
    return (v < 0 ? '−¥' : '¥') + Math.abs(v).toLocaleString('zh-CN', { maximumFractionDigits: 0 });
  }
  function fmtPct(n) {
    if (n == null || isNaN(n)) return '--';
    return (Number(n) * 100).toFixed(1) + '%';
  }
  function fmtDate(iso) {
    if (!iso) return '--';
    try { return String(iso).slice(0, 16).replace('T', ' '); } catch { return '--'; }
  }

  /* ── 账户 Tab ── */
  function renderAccountSummary(el, payload) {
    const d = payload || {};
    const initial = Number(d.initial_cash) || 0;
    const cash = Number(d.cash) || 0;
    const mkt = Number(d.total_market_value) || 0;
    const pnl = Number(d.total_pnl) || 0;
    const realized = Number(d.realized_pnl) || 0;
    const unrealized = Number(d.unrealized_pnl) || 0;
    const posCount = Number(d.position_count) || 0;
    const ordCount = Number(d.order_count) || 0;
    const cashRatio = initial > 0 ? cash / initial : 1.0;
    const pnlClass = pnl >= 0 ? 'is-pos' : 'is-neg';
    el.innerHTML = `
      <div class="v5-stat-grid">
        <div class="v5-stat">
          <span class="v5-stat-label">总资产</span>
          <strong class="v5-stat-value">${fmtMoney(initial + pnl)}</strong>
          <small class="v5-stat-hint">现金 + 持仓市值</small>
        </div>
        <div class="v5-stat">
          <span class="v5-stat-label">可用现金</span>
          <strong class="v5-stat-value">${fmtMoney(cash)}</strong>
          <small class="v5-stat-hint">占比 ${fmtPct(cashRatio)}</small>
        </div>
        <div class="v5-stat">
          <span class="v5-stat-label">累计盈亏</span>
          <strong class="v5-stat-value ${pnlClass}">${pnl >= 0 ? '+' : '−'}${fmtMoney(Math.abs(pnl))}</strong>
          <small class="v5-stat-hint">已实现 ${fmtMoney(realized)} · 未实现 ${fmtMoney(unrealized)}</small>
        </div>
        <div class="v5-stat">
          <span class="v5-stat-label">持仓 / 委托</span>
          <strong class="v5-stat-value">${posCount} / ${ordCount}</strong>
          <small class="v5-stat-hint">纸面账户, 不接实盘</small>
        </div>
      </div>
      <div class="v5-meter-row">
        <div class="v5-meter">
          <span class="v5-meter-label">现金占比</span>
          <div class="v5-meter-bar"><span class="v5-meter-fill" style="width:${Math.min(100, cashRatio * 100)}%"></span></div>
          <span class="v5-meter-value">${fmtPct(cashRatio)}</span>
        </div>
      </div>
    `;
  }

  function renderAccountPositions(el, payload) {
    const d = payload || {};
    const items = Array.isArray(d.items) ? d.items : [];
    if (!items.length) {
      el.innerHTML = '<div class="v5-empty">当前无持仓。纸面账户初始 100 万现金, 提交订单后会出现持仓记录。</div>';
      return;
    }
    el.innerHTML = `
      <table class="v5-table">
        <thead>
          <tr>
            <th>代码</th><th>名称</th><th class="num">数量</th>
            <th class="num">成本价</th><th class="num">现价</th>
            <th class="num">市值</th><th class="num">浮盈</th>
          </tr>
        </thead>
        <tbody>
          ${items.map(p => {
            const qty = Number(p.quantity || p.shares || 0);
            const cost = Number(p.avg_cost || p.cost_price || 0);
            const price = Number(p.current_price || p.price || 0);
            const mv = qty * price;
            const pnl = qty * (price - cost);
            const pnlCls = pnl >= 0 ? 'is-pos' : 'is-neg';
            return `<tr>
              <td><code>${esc(p.code || p.ticker || '-')}</code></td>
              <td>${esc(p.name || '-')}</td>
              <td class="num">${qty.toLocaleString()}</td>
              <td class="num">${fmtMoney(cost)}</td>
              <td class="num">${fmtMoney(price)}</td>
              <td class="num">${fmtMoney(mv)}</td>
              <td class="num ${pnlCls}">${pnl >= 0 ? '+' : '−'}${fmtMoney(Math.abs(pnl))}</td>
            </tr>`;
          }).join('')}
        </tbody>
      </table>`;
  }

  function renderAccountOrders(el, payload) {
    const d = payload || {};
    const items = Array.isArray(d.items) ? d.items : [];
    if (!items.length) {
      el.innerHTML = '<div class="v5-empty">暂无委托记录。</div>';
      return;
    }
    el.innerHTML = `
      <table class="v5-table">
        <thead>
          <tr>
            <th>时间</th><th>代码</th><th>方向</th>
            <th class="num">数量</th><th class="num">价格</th>
            <th>状态</th>
          </tr>
        </thead>
        <tbody>
          ${items.map(o => {
            const side = String(o.side || o.direction || '').toLowerCase();
            const sideLabel = side === 'buy' ? '买入' : side === 'sell' ? '卖出' : side;
            const sideCls = side === 'buy' ? 'is-buy' : side === 'sell' ? 'is-sell' : '';
            const status = String(o.status || 'unknown');
            return `<tr>
              <td><small>${esc(fmtDate(o.ts || o.created_at))}</small></td>
              <td><code>${esc(o.code || o.ticker || '-')}</code></td>
              <td><span class="v5-side ${sideCls}">${esc(sideLabel)}</span></td>
              <td class="num">${Number(o.shares || o.quantity || 0).toLocaleString()}</td>
              <td class="num">${fmtMoney(Number(o.price || 0))}</td>
              <td><span class="v5-status v5-status-${esc(status)}">${esc(status)}</span></td>
            </tr>`;
          }).join('')}
        </tbody>
      </table>`;
  }

  function renderAccountPnl(el, payload) {
    const d = payload || {};
    const sum = d.summary || {};
    const positions = Array.isArray(d.positions) ? d.positions : [];
    const total = Number(sum.total_pnl) || 0;
    const realized = Number(sum.realized_pnl) || 0;
    const unrealized = Number(sum.unrealized_pnl) || 0;
    el.innerHTML = `
      <div class="v5-stat-grid">
        <div class="v5-stat">
          <span class="v5-stat-label">累计盈亏</span>
          <strong class="v5-stat-value ${total >= 0 ? 'is-pos' : 'is-neg'}">${total >= 0 ? '+' : '−'}${fmtMoney(Math.abs(total))}</strong>
        </div>
        <div class="v5-stat">
          <span class="v5-stat-label">已实现</span>
          <strong class="v5-stat-value ${realized >= 0 ? 'is-pos' : 'is-neg'}">${realized >= 0 ? '+' : '−'}${fmtMoney(Math.abs(realized))}</strong>
          <small class="v5-stat-hint">卖出落袋部分</small>
        </div>
        <div class="v5-stat">
          <span class="v5-stat-label">未实现</span>
          <strong class="v5-stat-value ${unrealized >= 0 ? 'is-pos' : 'is-neg'}">${unrealized >= 0 ? '+' : '−'}${fmtMoney(Math.abs(unrealized))}</strong>
          <small class="v5-stat-hint">当前持仓浮盈</small>
        </div>
      </div>
      ${positions.length ? `
        <h4 class="v5-subhead">按持仓</h4>
        <table class="v5-table v5-table-compact">
          <thead><tr><th>代码</th><th>名称</th><th class="num">盈亏</th></tr></thead>
          <tbody>${positions.map(p => {
            const v = Number(p.pnl || 0);
            return `<tr>
              <td><code>${esc(p.code || p.ticker || '-')}</code></td>
              <td>${esc(p.name || '-')}</td>
              <td class="num ${v >= 0 ? 'is-pos' : 'is-neg'}">${v >= 0 ? '+' : '−'}${fmtMoney(Math.abs(v))}</td>
            </tr>`;
          }).join('')}</tbody>
        </table>
      ` : '<div class="v5-empty">暂无按持仓盈亏明细。</div>'}
    `;
  }

  /* ── 风控 Tab ── */
  function renderRiskCurrent(el, payload) {
    const d = payload || {};
    const cfg = d.config || {};
    const st = d.state || {};
    const positions = Array.isArray(d.positions) ? d.positions : [];
    const cashRatio = Number(st.cash_ratio);
    el.innerHTML = `
      <div class="v5-stat-grid">
        <div class="v5-stat">
          <span class="v5-stat-label">单票上限</span>
          <strong class="v5-stat-value">${fmtPct(cfg.max_single_position_pct)}</strong>
          <small class="v5-stat-hint">任意单票占组合</small>
        </div>
        <div class="v5-stat">
          <span class="v5-stat-label">行业集中度</span>
          <strong class="v5-stat-value">${fmtPct(cfg.max_sector_pct)}</strong>
          <small class="v5-stat-hint">同行业总占比</small>
        </div>
        <div class="v5-stat">
          <span class="v5-stat-label">总仓位</span>
          <strong class="v5-stat-value">${fmtPct(cfg.max_total_pct)}</strong>
          <small class="v5-stat-hint">现金 + 持仓的上限</small>
        </div>
        <div class="v5-stat">
          <span class="v5-stat-label">现金占比</span>
          <strong class="v5-stat-value">${isNaN(cashRatio) ? '--' : fmtPct(cashRatio)}</strong>
          <small class="v5-stat-hint">${st.position_count || 0} 持仓 / ${st.order_count || 0} 委托</small>
        </div>
      </div>
      <div class="v5-meter-row">
        <div class="v5-meter">
          <span class="v5-meter-label">流动性阈值</span>
          <span class="v5-meter-value">≥ ${fmtMoney(cfg.min_daily_volume_cny)} 日成交</span>
        </div>
        <div class="v5-meter">
          <span class="v5-meter-label">冲击成本阈值</span>
          <span class="v5-meter-value">${fmtPct(cfg.impact_cost_threshold)}</span>
        </div>
      </div>
      ${positions.length ? `
        <h4 class="v5-subhead">当前持仓 (硬风控核查)</h4>
        <table class="v5-table v5-table-compact">
          <thead><tr><th>代码</th><th>名称</th><th class="num">占组合</th></tr></thead>
          <tbody>${positions.map(p => `<tr>
            <td><code>${esc(p.code || p.ticker || '-')}</code></td>
            <td>${esc(p.name || '-')}</td>
            <td class="num">${fmtPct(p.weight || p.position_pct)}</td>
          </tr>`).join('')}</tbody>
        </table>
      ` : '<div class="v5-empty">当前无持仓, 硬风控未触发。</div>'}
    `;
  }

  function renderRiskDataHealth(el, payload) {
    const d = payload || {};
    const probes = d.probes || {};
    const coverage = d.coverage || {};
    const overall = d.overall_status || 'unknown';
    const overallCls = overall === 'ok' ? 'is-ok' : overall === 'degraded' ? 'is-warn' : 'is-err';
    el.innerHTML = `
      <div class="v5-risk-head">
        <div>
          <span class="v5-risk-status ${overallCls}">● ${overall === 'ok' ? '全部正常' : overall === 'degraded' ? '部分降级' : '不可用'}</span>
        </div>
        <div class="v5-coverage">
          <span>行情 ${coverage.daily_probe_rows || 0} 条</span>
          <span>新闻 ${coverage.news_ok_count || 0}/${coverage.news_probe_count || 0}</span>
        </div>
      </div>
      <table class="v5-table v5-table-compact">
        <thead><tr><th>数据源</th><th>状态</th><th>行数</th><th>说明</th></tr></thead>
        <tbody>
          ${Object.entries(probes).map(([name, p]) => {
            const st = p.status || 'unknown';
            return `<tr class="v5-row-${st}">
              <td><code>${esc(name)}</code></td>
              <td><span class="v5-status v5-status-${st}">${esc(st)}</span></td>
              <td class="num">${p.row_count != null ? p.row_count : '-'}</td>
              <td><small>${esc((p.fallback_used ? 'fallback: ' : '') + (p.success_vendor || p.error || '-'))}</small></td>
            </tr>`;
          }).join('') || '<tr><td colspan="4"><div class="v5-empty">没有数据源记录</div></td></tr>'}
        </tbody>
      </table>
    `;
  }

  /* ── 复盘 Tab ── */
  function renderReviewDecisions(el, payload) {
    const d = payload || {};
    const items = Array.isArray(d.items) ? d.items : [];
    if (!items.length) {
      el.innerHTML = `<div class="v5-empty v5-empty-stack">
        <strong>暂无历史裁定记录</strong>
        <small>还没跑成功过圆桌 — 先在「数据准备」区域点「立即采集」拿到当日数据, 跑一次圆桌后这里会出现裁定。</small>
      </div>`;
      return;
    }
    el.innerHTML = items.map(it => {
      const dec = String(it.decision || '-');
      const decCls = (dec === '推荐' || dec === 'RECOMMEND')
        ? 'is-pos'
        : (dec === '中性' || dec === 'NEUTRAL')
          ? 'is-neutral'
          : (dec === '拒绝' || dec === 'REJECT')
            ? 'is-neg'
            : 'is-warn';
      const ticker = it.ticker || '-';
      const date = it.date || '';
      const riskV = String(it.risk_verdict || it.decision_data?.risk_verdict || '-');
      const reasons = Array.isArray(it.decision_data?.reasons) ? it.decision_data.reasons : [];
      const reasoning = it.decision_data?.reasoning || '';
      return `<article class="v5-decision ${decCls}">
        <header class="v5-decision-head">
          <span class="v5-decision-ticker"><code>${esc(ticker)}</code></span>
          <span class="v5-decision-date">${esc(date)}</span>
          <span class="v5-decision-badge ${decCls}">${esc(dec)}</span>
          <span class="v5-decision-risk">风控: ${esc(riskV)}</span>
        </header>
        ${reasoning ? `<p class="v5-decision-reasoning">${esc(reasoning.slice(0, 240))}${reasoning.length > 240 ? '…' : ''}</p>` : ''}
        ${reasons.length ? `<ul class="v5-decision-reasons">${reasons.slice(0, 3).map(r => `<li>${esc(r)}</li>`).join('')}</ul>` : ''}
      </article>`;
    }).join('');
  }

  function renderReviewConversations(el, payload) {
    const d = payload || {};
    const items = Array.isArray(d.items) ? d.items : [];
    if (!items.length) {
      el.innerHTML = `<div class="v5-empty v5-empty-stack">
        <strong>暂无历史会话</strong>
        <small>还没跑成功过圆桌 — 先在「数据准备」区域点「立即采集」拿到当日数据, 跑一次圆桌后这里会出现会话。</small>
      </div>`;
      return;
    }
    el.innerHTML = `
      <table class="v5-table">
        <thead><tr><th>会话 ID</th><th>标题</th><th class="num">条数</th><th>最近活跃</th><th>交易日</th></tr></thead>
        <tbody>
          ${items.map(c => `<tr>
            <td><code>${esc(String(c.id || '-').slice(0, 12))}</code></td>
            <td>${esc(c.title || '(空对话)')}</td>
            <td class="num">${Number(c.count || 0)}</td>
            <td><small>${esc(fmtDate(c.last_active))}</small></td>
            <td>${(c.trade_dates || []).map(t => `<span class="v5-tag">${esc(t)}</span>`).join(' ') || '-'}</td>
          </tr>`).join('')}
        </tbody>
      </table>`;
  }

  /* v5: 路由表 - 按 endpoint 选 renderer */
  const tabRenderers = {
    '/api/v1/portfolio/account':   renderAccountSummary,
    '/api/v1/portfolio/positions': renderAccountPositions,
    '/api/v1/portfolio/orders':    renderAccountOrders,
    '/api/v1/portfolio/pnl':       renderAccountPnl,
    '/api/v1/risk/current':        renderRiskCurrent,
    '/api/v1/data/health':         renderRiskDataHealth,
    '/api/v1/memory/decisions':    renderReviewDecisions,
    '/api/v1/memory/conversations':renderReviewConversations,
  };

  window.__v5 = {
    renderEvidenceKpi,
    renderRiskSnapshot,
    renderDataSourceList,
    loadRiskSnapshot,
    loadDataSourceList,
    tabRenderers,
    /* 单 renderer 暴露给将来的 v6 直接调用 */
    renderAccountSummary, renderAccountPositions, renderAccountOrders, renderAccountPnl,
    renderRiskCurrent, renderRiskDataHealth,
    renderReviewDecisions, renderReviewConversations,
  };

  /* v5: 启动时 + 每次 tab 切换时拉取 */
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => {
      loadRiskSnapshot();
      loadDataSourceList();
    });
  } else {
    loadRiskSnapshot();
    loadDataSourceList();
  }
  /* 5 分钟刷新一次 */
  setInterval(() => { loadRiskSnapshot(); loadDataSourceList(); }, 5 * 60 * 1000);

  /* v6.5 initColCollapse / initWelcome 已移到主 IIFE 内部 (L4824 之前),
     这样主 IIFE 调它们时能在同一作用域找到. */
})();

