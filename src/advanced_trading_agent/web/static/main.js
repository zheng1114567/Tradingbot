// src/advanced_trading_agent/web/static/main.js
// Entry point — orchestrates chat / timeline / popover / drawer / scan / roundtable-flow modules.

import { connectSSE } from './sse.js';
import { appendUserMessage, appendAssistantPlaceholder, initComposer, scrollToBottom, injectWelcome, removeWelcome, resetChat, updateAssistantPlaceholderStage, updateAssistantProgressElapsed, attachReflectionHandlers, startPlaceholderTimer, stopPlaceholderTimer, updateThinkingSubStep, updateThinkingDetail, renderAssistantMessage, finishThinkingSteps } from './chat.js';
import { renderRoleNode, renderRoundDivider, renderModeratorQuestion, renderModeratorQuestions, parseSummaryToSteps, renderVerdictCard, renderFinalReply, renderToolActivity, renderETFCards, renderDataTable, renderAgentSpeaking, renderAgentSpeech, renderThoughtBlock, appendThoughtText, appendTokenToSeat, getOrCreateSpeechCard, renderFinalSpeech, renderRoleCards, renderRoleCard, updateRoleCard, setRoleCardState, bindRoleCardClicks, collapseAllRoleCards } from './timeline.js';
import { renderPopover, initPopover } from './popover.js';
import { renderApiKeySection, initDrawer, bindLlmPane, closeDrawer, openDrawerAndSelectTab } from './drawer.js';
import { initSidebar, loadConversationList, toggleSidebar } from './sidebar.js';
import { loadMemoryPane, loadSystemStatus, renderCacheRefreshButton, bindCacheRefresh } from './memory-panel.js';
import { initScanProgress, renderScanProgress, getScanState, onScanStateChange } from './scan-progress.js';
import { initDataPill } from './data-pill.js';
import {
  renderAuditPanel, initAudit, bindAuditButton,
  initConfirm, showConfirmInChat,
} from './roundtable-flow.js';
import { md, throttle, escapeHtml, tablePending, formatTime } from './utils.js';
import { apiFetch } from './api.js';
import { initShortcuts } from './shortcuts.js';

// 2026-08-13: ?md_debug=1 时, md() 会把原文与渲染结果打印到控制台,
// 用于区分「格式问题」(LLM 没按模板输出竖线表格) vs「样式问题」(表格已渲染但 CSS 不对)。
if (new URLSearchParams(window.location.search).has('md_debug')) {
  window.__MD_DEBUG = true;
}

const CONV_ENDPOINT = '/api/v1/roundtable/run';
const SSE_ENDPOINT = '/api/v1/roundtable/stream';

let currentConvId = null;
let sseHandle = null;
let lastMessage = ''; // 最近一次提问 — 供错误重试卡片复用
// 2026-08-11: 本轮是否已收到终结事件 (final_reply / error)。
// 'failed' (SSE 重试耗尽) 时只有它仍为 false 才补重试卡, 避免重复。
let gotTerminal = false;
// 2026-08-11: 流式 seat 状态 — seat_id → {agent,label,icon,speechBodyEl,thoughtEl,receivedFull}.
// agent_token (打字机正文) / agent_thought (深度思考) 的增量累积与竞态控制。
let streamingSeats = {};

// ═══════════════════════════════════════════════════════════════════════
//  Demo mode (?demo=1) — 2026-08-09 (v8.0) — 无 LLM 也能看完整圆桌 UI
//  提供一份 hard-coded 的 "证券板块" 会话数据, 走 onSSEEvent 同一管道, 复现 5
//  角色卡 5 列 + 双轮 + 主持人 4 问 + 报告总结的全套交互。
// ═══════════════════════════════════════════════════════════════════════

const DEMO_AGENT_SUMMARIES_R1 = {
  market: "**STEP 1 · 情绪**\n证券板块 82 家但涨停无涨幅, 涨跌幅 229:286, 偏弱。\n\n**STEP 2 · 资金**\nETF 513090.SH 主力净流入 +4269 万, 折算板块级 +0.43 亿; 北向无证券入榜 Top10。\n\n**STEP 3 · 驱动**\n连续领涨天数 0, 累计涨跌幅 +0.00%。\n\n**STEP 4 · 涨跌停**\n涨停家数 0, 模拟空缺, 宽度 = 0。\n\n**STEP 5 · 评分**\n综合分 1.3 < 3.5 → **EXCLUDE**\n\n工具: get_sector_rank / search_news / get_capital_flow / get_sector_rotation",
  event: "**STEP 1 · 实体映射**\nBEGIN NEWS 0 条证券券相事件 → web_search 触发。\n\n**STEP 2 · 收入暴露**\n无具体上市公司事件锚点 → 数据不足。\n\n**STEP 3 · 传导长度**\n跳数 0, chain_quality = weak。\n\n**STEP 4 · 已定价**\nETF +0.16% 属\u201c无共识微涨\u201d, pricing_status = 未定价但无效。\n\n**STEP 5 · 证伪**\n① ETF 成交额未破 25 亿; ② 沪深交易所政策更新; ③ 涨幅 < 1% 标的 < 3 家。\n\n工具: 无 (事件真空, 无关键词命中) → stance: **WATCH / NEUTRAL**",
  analysis: "**STEP 1 · 动量**\nret_5d = -0.65%, ret_20d = +0.33% → 动量分 = 2.6/10。\n\n**STEP 2 · 估值**\ntier2.valuation 全缺失 → 权重归零。\n\n**STEP 3 · 拥挤度**\n换手率 16.11% (高于 ETF 均值 8%), 资金集中度高 → 拥挤度 = high。\n\n**STEP 4 · 质量**\n完整度 ≈ 40% → data_quality = poor。\n\n**STEP 5 · 综合**\n2.6 × 0.3 + (10 - 7) × 0.4 = 1.98 → 2.0 → stance: **BLOCK**",
  risk: "**STEP 1 · 流动性**\n证券板块成交额未注入; ETF 513090.SH 成交额 29.99 亿, 折价率 +0.34%, 但数据日期 2026-08-07 (过期 2 日) → 需核实。\n\n**STEP 2 · 估值分位**\ntier2.valuation_percentile 全缺失, 无中证/申万估值分位 → **触发 NEUTRAL 兜底**。\n\n**STEP 3 · 政策反向**\n未识别监管约谈、合规处罚或退市预警等反向事件。\n\n**STEP 4 · 立场**\n数据缺失 (估值分位)、流动性数据过期 → stance: **NEUTRAL**",
};

const DEMO_AGENT_SUMMARIES_R2 = {
  market: "**应答 · 资金 / 价格**\n+4269 万为主力净流入-净额 (ETF 层面), 时间戳 16:11:46 收盘后最终值; 超大单 +5349 万属同一字段子项 (主力构成拆解), 非矛盾 → 维持 3.6 → **EXCLUDE**\n\n**维持**\n价格-资金背离属零强度样本典型现象, 权重不调整。\n\n立场: **EXCLUDE 不变**",
  event: "**应答 · 链 quality**\n\u201c23 家参与\u201d仅证存在接触, 未证收入传导 (无名单、未披露含上市券商、无辅导项目数) → chain_quality 维持 indirect。\n\n**修正**\n数据源媒体等级 = 行业媒体, confidence ≤ 0.4 → 维持 event_score = 3, **WATCH**\n\n**立场: WATCH 不变**",
  analysis: "**应答 · 拥挤度基准**\n\u201cETF 均值 8%\u201d 出自历史证券类 ETF 近 30 日换手率中位数 8.2 ± 0.3%, 时效 08-07; 16.11% 显著超阈值 → high 成立。\n\n**修正**\n换手率 medium → high, 反向分 6 → 4; 综合 4.8 → 2.68 ≤ 阈值 3.5\n\n**立场: BLOCK 不变 (综合分强化)**",
  risk: "**应答 · 折价率**\n折价率 = +0.34% (非 null, 属溢价率范畴), 在 ±2% 阈值内, 流动性合规; 但估值分位仍全缺失 → **NEUTRAL**\n\n**立场: NEUTRAL 不变**",
  moderator: "**终裁 (Round 2)**\n5 worker 中: 1 EXCLUDE / 2 WATCH / 1 NEUTRAL / 0 RECOMMEND → 无积极信号。\n\n**依据**\n市场面 EXCLUDE (无宽度 / 无强度) + 事件面 WATCH (indirect) + 分析面 BLOCK (拥挤 high) + 风险面 NEUTRAL (估值缺) → **裁定 EXCLUDE**",
};

const DEMO_MODERATOR_QUESTIONS = [
  { seat: "Market", text: "主力净流入 +4269 万, 但板块涨幅 +0.00%, 宽度 0, 请说明这是 ETF 层面还是板块层面? 数据源时间戳?" },
  { seat: "Event",  text: "「23 家券商参与对接会」是否纳入 chain_quality 判定? 该数据是否单独支撑 indirect 评级?" },
  { seat: "Analysis", text: "换手率基准『ETF 均值 8%』出自哪个池? 时效? 16.11% 显著超阈值的判定逻辑?" },
  { seat: "Risk",   text: "premium_discount = null 但 primary_etf.raw[『基金折价率』] = 0.34, 是否调用错误字段? 0.34% 是否在 ±2% 内?" },
];

const DEMO_VERDICT = {
  type: "verdict",
  decision: "EXCLUDE",
  pressure: "downgrade",
  confidence: 0.9,
  votes: { recommend: 0, watch: 2, neutral: 1, reject: 0, exclude: 1 },
  sources: [
    { up: false, text: "ADR-0011" },
    { up: true, text: "CONF 0.90" },
  ],
  reasoning:
    "**裁决 (机读)**: 证券板块今日 <b>动量弱</b> (归一化 0.33), <b>宽度为 0</b>, 事件真空, 估值数据缺失, 修正后综合分 2.68 < 阈值 3.5。Risk 触发 ADR-0011 NEUTRAL, 无硬风控未达仓位。\n\n**依据**: 四者共识『无强度、无证据、无估值锚』—— 轮动加速 3.6 但宽度 0 ([ev_sector_001]), 典型噪音扰动。513090.SH 跟踪纯度 2.0、流动性 3.0, 无三重验证, 不构成配置依据。",
  metrics: {
    sector_change: "+0.00%",
    width: "0 / 0",
    capital_inflow: "+0.43 亿",
    composite_score: "2.68 / 3.5",
    hard_risk: "0 / 5 触发",
  },
  contradictions: [
    "**Market** 立场分裂: EXCLUDE vs NEUTRAL",
    "**Event** 立场分裂: WATCH vs NEUTRAL",
    "**Analysis** 立场分裂: BLOCK vs NEUTRAL",
    "**Risk** 立场分裂: NEUTRAL vs NEUTRAL (估值真空)",
  ],
  next_steps:
    "**当前不建议配置**, 触发 ADR-0011 硬风控 / 数据缺失兜底。\n\n1. 等 G1-G5 数据完整化后再评估 (8 月底半年报窗口)\n2. 改看**有事件锚点** (政策 / 业绩 / 订单) 的板块\n3. 关注**资金扩散** 而非单一 ETF 流入的板块",
};

function _demoContainer(convId) {
  // 跟 _frontend_agent_evidence 一致: 每个 agent_speak 都 push 一个 assistant bubble 容器
  // 2026-08-09: demo 模式下 conversation_started 实际把 think-header 渲染进 .bubble-wrap,
  //   模板里不再预置空 .think-card (避免 .role-cards 出现两个, 让 c.querySelector('.role-cards')
  //   选到死 DOM)。只留 .bubble-wrap 让 SSE 事件追加。
  let c = document.querySelector(`[data-conversation-id="${convId}"]`);
  if (!c) {
    const main = document.getElementById('chatScroll');
    c = document.createElement('article');
    c.className = 'msg assistant';
    c.dataset.conversationId = convId;
    c.innerHTML = `
      <div class="bubble">
        <div class="bubble-wrap"></div>
      </div>`;
    main.appendChild(c);
  }
  return c;
}

function _pushEvent(convId, ev) {
  // 把事件喂给 onSSEEvent (跟真实 SSE 流一致)
  onSSEEvent(ev);
}

function playDemoStream(convId, query) {
  const SEAT = { market: 1, event: 2, analysis: 3, risk: 4, moderator: 5 };
  const STANCE_R1 = { market: 'EXCLUDE', event: 'WATCH', analysis: 'BLOCK', risk: 'NEUTRAL' };
  const STANCE_R2 = { market: 'EXCLUDE', event: 'WATCH', analysis: 'BLOCK', risk: 'NEUTRAL', moderator: 'EXCLUDE' };
  const TOOLS_R1 = { market: 4, event: 0, analysis: 0, risk: 0 };
  const TOOLS_R2 = { market: 0, event: 0, analysis: 0, risk: 0 };
  const SEATS = ['market', 'event', 'analysis', 'risk', 'moderator'];

  // 0) conversation_started + round_divider(1) — 触发角色卡容器
  _pushEvent(convId, { type: 'conversation_started', agents: SEATS.map(s => ({ role: s, stance: STANCE_R1[s] })) });
  _pushEvent(convId, { type: 'round_divider', round: 1, meta: '5 步推理 + 工具调用 · 4 worker 并行' });

  // 1) Round 1: 4 worker agent_speak (顺序, 每个间隔 200ms 让 5 卡片同时显示)
  let delay = 100;
  ['market', 'event', 'analysis', 'risk'].forEach(seat => {
    setTimeout(() => {
      _pushEvent(convId, {
        type: 'agent_speak',
        agent: seat === 'market' ? 'Market_Agent' : seat === 'event' ? 'Event_Agent' : seat === 'analysis' ? 'Analysis_Agent' : 'Risk_Agent',
        seat_id: seat,
        stance: STANCE_R1[seat],
        text: DEMO_AGENT_SUMMARIES_R1[seat],
        ts: new Date().toISOString(),
        tools: TOOLS_R1[seat] > 0
          ? ['get_sector_rank', 'search_news', 'get_capital_flow', 'get_sector_rotation'].slice(0, TOOLS_R1[seat])
          : null,
        round: 1,
      });
    }, delay);
    delay += 200;
  });

  // 2) Round 1 → Round 2: 主持人 4 问 (走真实 SSE 协议: moderator_question 事件
  //    → handler 累积到 __modQuestionsPending, 下一个 round_divider round=2 触发面板渲染)
  setTimeout(() => {
    DEMO_MODERATOR_QUESTIONS.forEach((q, i) => {
      setTimeout(() => {
        _pushEvent(convId, { type: 'moderator_question', target: q.seat.toLowerCase(), text: q.text });
      }, i * 120);
    });
  }, delay + 200);
  delay += 200 + DEMO_MODERATOR_QUESTIONS.length * 120 + 200;

  // 3) Round 2 divider + 5 worker respond (handler 在 round=2 时自动渲染 4 问面板)
  setTimeout(() => {
    _pushEvent(convId, { type: 'round_divider', round: 2, meta: '每位 worker 1-2 步应答 + 是否修正立场' });
  }, delay);
  delay += 100;

  ['market', 'event', 'analysis', 'risk', 'moderator'].forEach(seat => {
    setTimeout(() => {
      const name = { market: 'Market_Agent', event: 'Event_Agent', analysis: 'Analysis_Agent', risk: 'Risk_Agent', moderator: 'Moderator_Agent' }[seat];
      _pushEvent(convId, {
        type: 'agent_speak',
        agent: name,
        seat_id: seat,
        stance: STANCE_R2[seat],
        text: DEMO_AGENT_SUMMARIES_R2[seat],
        ts: new Date().toISOString(),
        tools: TOOLS_R2[seat] > 0 ? ['search_news'] : null,
        round: 2,
      });
    }, delay);
    delay += 150;
  });

  // 4) 终裁: verdict + final_reply
  setTimeout(() => {
    _pushEvent(convId, { type: 'verdict', ...DEMO_VERDICT });
  }, delay + 200);
  delay += 400;

  setTimeout(() => {
    // 2026-08-09: final_reply 事件必须带 v8 字段 (decision/pressure/confidence/...
    // metrics/contradictions/next_steps) — handler 会用它替换最后一张 verdict-card;
    // 只发 text 会被 renderFinalReply 兜底成空白模板, 覆盖了裁定卡。
    _pushEvent(convId, {
      type: 'final_reply',
      // 长报告写进 reasoning (用户能看到完整推理; v8 模板自动 md() 渲染)
      reasoning:
        '证券板块圆桌裁定基于四维交叉验证: Market 情绪分位 32 (229:286)、主力净流入 +4269 万但涨幅 0.00% [ev_sector_001], 资金与价格背离; Event 政策传导链 indirect ([ev_news_sector_001] 23 家券商无名单、无收入挂钩); Analysis 动量 2.6 (ret_5d = -0.65% vs 沪深 300 -0.21%)、拥挤 high (16.11% > 8.2%), 估值分位全缺失; Risk 折价率 +0.34% 合规但估值维 NEUTRAL。\n\n' +
        '**核心矛盾**: Market 的『+5349 万超大单』与 Event 的『无业务转化证据』形成资金-事件断层; Analysis 与 Risk 共同确认估值真空。\n\n' +
        '**综合判定**: 动量疲弱 (2.6)、宽度为 0、轮动加速但强度缺失、新闻量高 (7 条) 但质效偏低, 不构成板块性机会。513090.SH 匹配度高 (5.0) 但跟踪纯度仅 2.0、缺估值支撑, 暂不推荐建仓。待 [ev_news_sector_001] 出现可计量收入条款或申万证券指数 PE 分位更新后重评。\n\n' +
        '*不构成交易建议*',
      decision: DEMO_VERDICT.decision,
      pressure: DEMO_VERDICT.pressure,
      confidence: DEMO_VERDICT.confidence,
      votes: DEMO_VERDICT.votes,
      sources: DEMO_VERDICT.sources,
      metrics: DEMO_VERDICT.metrics,
      contradictions: DEMO_VERDICT.contradictions,
      next_steps: DEMO_VERDICT.next_steps,
    });
  }, delay);
}

// ═══════════════════════════════════════════════════════════════════════

// ═══════════════════════════════════════════════════════════════
//  New conversation (新开对话窗口)
// ═══════════════════════════════════════════════════════════════

/**
 * Start a fresh conversation: close any active SSE stream, reset the
 * conversation id, clear the chat window and show the welcome block.
 * Triggered by the “＋ 新建对话” button in the memory drawer.
 */
function newConversation() {
  document.body.classList.remove('has-final-report');
  if (sseHandle) {
    try { sseHandle.close(); } catch (_) { /* ignore */ }
    sseHandle = null;
  }
  currentConvId = null;
  streamingSeats = {}; // 2026-08-11: 新会话清空流式状态
  window.__toolCounts = {}; // v11.2: 新会话重置工具计数
  // 会话编号 badge 重置
  setConversationBadge(null);
  resetChat();
  // 同步侧边栏会话列表 (新会话 id 尚未产生, 仅刷新历史)
  loadConversationList();
}

/** 顶栏会话编号 badge: 显示简短 id (前 8 位), 空闲时显示 "无" */
function setConversationBadge(convId) {
  const badge = document.getElementById('conversationBadge');
  const num = document.getElementById('conversationBadgeNum');
  if (!badge || !num) return;
  if (convId) {
    const short = String(convId).replace(/^conv-/, '').slice(0, 8);
    num.textContent = `#${short}`;
    badge.classList.remove('is-empty');
    badge.title = `当前会话 ID: ${convId}`;
  } else {
    num.textContent = '无';
    badge.classList.add('is-empty');
    badge.title = '尚未开启会话';
  }
}

/**
 * 历史会话恢复 (2026-08-11): 拉取会话轮次 → 渲染回主聊天区 →
 * 设 currentConvId, 后续提问 POST /run 带同 id → checkpointer 续流。
 */
async function loadConversationIntoChat(convId) {
  if (sseHandle) {
    try { sseHandle.close(); } catch (_) { /* ignore */ }
    sseHandle = null;
  }
  streamingSeats = {};
  try {
    const payload = await apiFetch(`/api/v1/roundtable/conversations/${encodeURIComponent(convId)}`);
    const entries = (payload && payload.items) || [];
    if (!entries.length) {
      resetChat();
      return;
    }
    const container = document.getElementById('chatScroll');
    if (!container) return;
    container.innerHTML = ''; // 清空 (welcome / 旧会话)
    for (const e of entries) {
      if (e.question) appendUserMessage(e.question);
      if (e.answer) {
        container.insertAdjacentHTML('beforeend', renderAssistantMessage({ text: e.answer, ts: e.ts }));
      }
    }
    currentConvId = convId;
    setConversationBadge(currentConvId);
    scrollToBottom();
  } catch (err) {
    resetChat();
    console.error('load conversation failed:', err);
  }
}

// ═══════════════════════════════════════════════════════════════
//  ErrorBoundary — global error capture
// ═══════════════════════════════════════════════════════════════

function initErrorBoundary() {
  const banner = document.getElementById('errorBoundaryBanner');
  const bannerText = document.getElementById('errorBoundaryText');
  const bannerAction = document.getElementById('errorBoundaryAction');
  const bannerDismiss = document.getElementById('errorBoundaryDismiss');

  let errorCount = 0;

  function showError(message, source) {
    errorCount++;
    if (!banner || !bannerText) return;
    const safeMsg = escapeHtml(message || '未知错误');
    const safeSrc = source ? ` (${escapeHtml(source)})` : '';
    bannerText.textContent = `出错了: ${safeMsg}${safeSrc}`;
    banner.removeAttribute('hidden');

    // Also show a friendly message in the chat area
    const chat = document.getElementById('chatScroll');
    if (chat) {
      chat.insertAdjacentHTML('beforeend', `
        <div class="msg bot">
          <div class="avatar bot">AI</div>
          <div class="bubble">
            <div class="callout warn">
              <strong>⚠ 应用异常</strong>
              <p>${safeMsg}</p>
              <p style="font-size:11px;color:var(--ink-3);margin-top:4px;">请刷新页面重试。如持续出现，请联系开发团队。</p>
            </div>
          </div>
        </div>`);
      scrollToBottom();
    }

    // Best-effort: report to backend
    try {
      fetch('/api/v1/system/report-error', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          message: String(message || '').slice(0, 500),
          source: String(source || '').slice(0, 200),
          count: errorCount,
          ts: new Date().toISOString(),
        }),
      }).catch(() => {}); // silently ignore
    } catch (_) {}
  }

  // Global JS errors
  window.onerror = function (message, source, lineno, colno, error) {
    showError(String(message), String(source || '').split('/').pop());
    return false; // let default handler also run
  };

  // Unhandled promise rejections
  window.onunhandledrejection = function (event) {
    const reason = event.reason;
    const msg = reason instanceof Error ? reason.message : String(reason || 'Promise rejected');
    showError(msg, 'async');
  };

  // Banner actions
  if (bannerAction) {
    bannerAction.addEventListener('click', () => {
      window.location.reload();
    });
  }
  if (bannerDismiss) {
    bannerDismiss.addEventListener('click', () => {
      banner.setAttribute('hidden', '');
    });
  }
}

// ═══════════════════════════════════════════════════════════════
//  Roundtable SSE
// ═══════════════════════════════════════════════════════════════

async function sendMessage(text) {
  document.body.classList.remove('has-final-report');
  removeWelcome();
  appendUserMessage(text);
  const placeholderId = `conv-${Date.now()}`;
  appendAssistantPlaceholder(placeholderId);
  currentConvId = placeholderId;
  lastMessage = text;
  gotTerminal = false; // 2026-08-11 (D6): 新一轮, 重置终结标志 — 'failed' 补重试卡判断用
  window.__toolCounts = {}; // v11.2: 新一轮重置工具计数
  // 2026-08-08: 立即启动客户端计时器,不等 SSE 事件
  // (POST → SSE 建连有 1-3s gap,用户看到空白 spinner)
  startPlaceholderTimer();

  try {
    // apiFetch 自动解包 {ok,data,meta} 信封并注入 X-LLM-* 头
    const json = await apiFetch(CONV_ENDPOINT, {
      method: 'POST',
      body: { message: text, conversation_id: currentConvId },
    });
    currentConvId = json.conversation_id || currentConvId;
    // 会话编号 badge: 显示当前会话 id (新建对话后首次发送即产生)
    setConversationBadge(currentConvId);

    // If backend signals data insufficient, show confirm card
    if (json.type === 'locked' || json.data_status === 'insufficient') {
      removePlaceholder();
      showConfirmInChat({
        session_token: json.session_token || '',
        message: json.message || '数据准备中，是否确认继续？',
      });
      return;
    }

    if (sseHandle) sseHandle.close();
    sseHandle = subscribeToSSE();
  } catch (e) {
    replacePlaceholder(currentConvId, `<div class="bubble">错误：${escapeHtml(e.message)}</div>`);
  }
}

// ═══════════════════════════════════════════════════════════════
//  冷缓存异步数据准备 (审计 P1-2, 2026-08-10) — data_not_ready 轮询续流
// ═══════════════════════════════════════════════════════════════
let dataReadyTimer = null;

function handleDataNotReady(ev) {
  stopPlaceholderTimer();
  removePlaceholder();
  const container = document.getElementById('chatScroll');
  if (container) {
    container.insertAdjacentHTML('beforeend', `
      <div class="bubble data-not-ready-card" data-trade-date="${escapeHtml(ev.trade_date || '')}">
        <div class="data-not-ready-title">⏳ 数据正在后台准备</div>
        <div class="data-not-ready-sub">${escapeHtml(ev.message || '缓存构建中…')}</div>
        <div class="data-not-ready-actions">
          <span class="data-not-ready-hint">系统会自动轮询缓存状态；默认请求已优先尝试实时源兜底。</span>
        </div>
      </div>`);
    scrollToBottom();
  }
  if (ev.trade_date) {
    pollDataReady(ev.trade_date);
  } else {
    updateDataReadyCard('缺少交易日信息，请重新提问');
  }
}

function updateDataReadyCard(msg) {
  const card = document.querySelector('.data-not-ready-card');
  if (card) {
    const sub = card.querySelector('.data-not-ready-sub');
    if (sub) sub.textContent = msg;
  }
}

function pollDataReady(tradeDate) {
  if (dataReadyTimer) clearInterval(dataReadyTimer);
  let tries = 0;
  const MAX_TRIES = 24; // 24 × 10s ≈ 4 分钟上限
  const poll = async () => {
    tries += 1;
    try {
      const json = await apiFetch(
        `/api/v1/roundtable/data-status?trade_date=${encodeURIComponent(tradeDate)}`,
        { method: 'GET' }
      );
      if (json && json.ready) {
        clearInterval(dataReadyTimer);
        dataReadyTimer = null;
        updateDataReadyCard('数据已就绪，继续分析…');
        await retryRunInSameConversation();
        return;
      }
    } catch (e) {
      // 网络抖动 — 继续轮询
    }
    if (tries >= MAX_TRIES) {
      clearInterval(dataReadyTimer);
      dataReadyTimer = null;
      updateDataReadyCard('数据构建超时（约 4 分钟），请稍后重试');
    }
  };
  poll();
  dataReadyTimer = setInterval(poll, 10000);
}

async function retryRunInSameConversation() {
  document.querySelectorAll('.data-not-ready-card').forEach((el) => el.remove());
  const placeholderId = `conv-${Date.now()}`;
  appendAssistantPlaceholder(placeholderId);
  currentConvId = placeholderId;
  gotTerminal = false;
  window.__toolCounts = {};
  startPlaceholderTimer();
  try {
    const json = await apiFetch(CONV_ENDPOINT, {
      method: 'POST',
      body: { message: lastMessage, conversation_id: currentConvId },
    });
    currentConvId = json.conversation_id || currentConvId;
    setConversationBadge(currentConvId);
    if (json.type === 'locked' || json.data_status === 'insufficient') {
      removePlaceholder();
      showConfirmInChat({
        session_token: json.session_token || '',
        message: json.message || '数据准备中，是否确认继续？',
      });
      return;
    }
    if (sseHandle) sseHandle.close();
    sseHandle = subscribeToSSE();
  } catch (e) {
    replacePlaceholder(currentConvId, `<div class="bubble">错误：${escapeHtml(e.message)}</div>`);
  }
}


function subscribeToSSE() {
  return connectSSE(`${SSE_ENDPOINT}?conversation_id=${currentConvId}`, onSSEEvent, updateSseStatus);
}

/** 顶栏状态点: SSE 连接状态可视化 (LLM 断流不白屏 — 用户能看到连接丢了). */
function updateSseStatus(state) {
  const dot = document.getElementById('statusDot');
  const text = document.getElementById('statusText');
  if (!dot || !text) return;
  if (state === 'open') {
    dot.className = 'status-dot ok';
    text.textContent = '实时 · SSE 已连接';
  } else if (state === 'retrying') {
    dot.className = 'status-dot';
    text.textContent = '网络波动 · SSE 重连中…';
  } else if (state === 'connecting') {
    dot.className = 'status-dot';
    text.textContent = 'SSE 连接中…';
  } else if (state === 'ended' || state === 'failed') {
    // 2026-08-11 (D6 核心): 'ended' (流自然结束) / 'failed' (重试耗尽) 是
    // 无歧义的终结信号 — final_reply/error 未到达时兜底清理 placeholder,
    // 防止 .bubble.placeholder.ai-progress-card 永久残留 / thinking-step 冻结。
    // 顺序敏感: finishThinkingSteps + updateAssistantPlaceholderStage('done')
    // 必须在 removePlaceholder() 之前 (两者靠 .ai-progress-card 选择器定位)。
    dot.className = 'status-dot err';
    text.textContent = 'SSE 已断开';
    finishThinkingSteps();
    updateAssistantPlaceholderStage('done');
    stopPlaceholderTimer();
    flushStreamingSeats();
    removePlaceholder();
    if (state === 'failed' && !gotTerminal) {
      const container = document.querySelector(`[data-conversation-id="${currentConvId}"] .bubble-wrap`);
      if (container && lastMessage) {
        container.insertAdjacentHTML('beforeend', `
          <div class="callout warn retry-callout">⚠ 网络连接中断，圆桌响应未完成
            <button class="retry-btn" type="button" data-action="retry">重试</button>
          </div>`);
        scrollToBottom();
      }
    }
  } else {
    dot.className = 'status-dot err';
    text.textContent = 'SSE 已断开';
  }
}

// ═══════════════════════════════════════════════════════════════
//  流式打字机辅助 (agent_token / agent_thought) — 2026-08-11
// ═══════════════════════════════════════════════════════════════

function _cssEsc(s) {
  if (window.CSS && window.CSS.escape) return window.CSS.escape(String(s));
  return String(s).replace(/["\\]/g, '\\$&');
}

/** 新建 seat 流式状态 (seat_id → {agent,label,icon,speechBodyEl,thoughtEl,receivedFull,tokenBuf}). */
function newSeatState(ev) {
  return {
    agent: ev.agent || '',
    label: ev.label || '',
    icon: ev.icon || '',
    speechBodyEl: null,
    thoughtEl: null,
    receivedFull: false,
    tokenBuf: '',
  };
}

// 2026-08-11 (D7): agent_token 节流渲染 — 累积 tokenBuf, 每 ~200ms 整体 md() 重渲一次.
// utils.js 的 throttle 会丢 trailing 调用, 末尾几 token 由 agent_speak / agent_done /
// flushStreamingSeats 兜底完整渲染, 不会残留裸 markdown.
// 2026-08-13: 表格未完成时 (tablePending) 降级为纯文本占位 — 半截表格渲染出来很难看,
// 等 agent_speak 完整事件到达后由 updateRoleCard 一次性 md() 渲染成标准表格。
const renderTokenThrottled = throttle((summaryEl, buf) => {
  if (!summaryEl) return;
  if (tablePending(buf)) {
    // 表格尚未写完整: 流式阶段不渲染半截表格, 显示纯文本 + 提示
    summaryEl.classList.add('streaming-raw');
    summaryEl.textContent = '⏳ 表格生成中…\n' + buf;
  } else {
    summaryEl.classList.remove('streaming-raw');
    summaryEl.innerHTML = md(buf);
  }
}, 200);

/** 冲刷流式 seat 的 tokenBuf 到角色卡 (D6/D7: 流终结/异常时无裸 markdown 残留). */
function flushStreamingSeats() {
  for (const [seat, st] of Object.entries(streamingSeats)) {
    if (st.tokenBuf && !st.receivedFull) updateRoleCard(seat, { summary: st.tokenBuf });
  }
  streamingSeats = {};
}

/** 把 HTML 节点插到该 seat 的 speaking/思考卡片之后 (发言卡片上方); 无锚点则追加到末尾. */
function insertHtmlAfterSeat(container, seat_id, html) {
  const tmp = document.createElement('template');
  tmp.innerHTML = html;
  const node = tmp.content.firstElementChild;
  if (!node) return null;
  const q = _cssEsc(seat_id);
  const anchors = container.querySelectorAll(`.tl-item.speaking[data-seat="${q}"], .thought-block[data-seat="${q}"]`);
  const anchor = anchors[anchors.length - 1];
  if (anchor && anchor.parentNode) anchor.parentNode.insertBefore(node, anchor.nextSibling);
  else container.appendChild(node);
  return node;
}

function onSSEEvent(ev) {
  // v11.2 (用户报 "auditor 有卡无输出"): Auditor_Agent 的 seat_id 归一为
  // moderator — 后端 agent_speak/token/thought 事件带 seat_id="auditor", 而
  // agent_evidence 已映射为 role="moderator"; 不归一会在 R1 产生一张永不更新的
  // "SEAT AUDITOR · 等待输入" 幽灵卡。
  // v12: Auditor_Agent 后端已映射为 Moderator — 前端过滤 auditor, 避免幽灵卡
  if (ev && ev.seat_id === 'auditor') ev.seat_id = 'moderator';
  if (ev && ev.role === 'auditor') ev.role = 'moderator';
  // 2026-08-09 fix: SSE 事件必须追加到 .bubble-wrap (column flex) 内部,
  // 否则 .msg.bot 的 flex-row 布局会让 round-section / verdict-card 跟
  // .bubble-wrap 水平并列, 圆桌"组件重叠" (用户报).
  const container = document.querySelector(`[data-conversation-id="${currentConvId}"] .bubble-wrap`);
  if (!container) return;

  switch (ev.type) {
    case 'thinking_progress':
      // 2026-08-08: 思考阶段实时进度 (意图分析 / LLM 语义分析 / 数据路由)
      // 更新 placeholder 文案 + 显示进度条 + 启动计时器 + 详情行
      (() => {
        updateAssistantPlaceholderStage('thinking');
        const ph = container.querySelector('.ai-progress-card');
        if (ph) {
          const label = ph.querySelector('.ai-progress-label');
          if (label) label.textContent = ev.message || '正在分析问题…';
          updateThinkingSubStep(ev.stage || 'intent');
          updateThinkingDetail(ev.detail || '');
        }
        startPlaceholderTimer();
        scrollToBottom();
      })();
      break;
    case 'conversation_started':
      // v12: 过滤 auditor (已映射至 moderator, 避免幽灵卡)
      if (Array.isArray(ev.agents)) {
        ev.agents = ev.agents.filter(a => a.role !== 'auditor');
      }
      window.__roundAgents = Array.isArray(ev.agents) ? ev.agents : [];
      container.insertAdjacentHTML('beforeend', renderThinkHeader(ev));
      {
        const sec = container.querySelector('.think-card');
        if (sec) {
          const fold = sec.querySelector('.think-fold');
          if (fold) fold.addEventListener('click', () => {
            sec.classList.toggle('is-folded');
            fold.setAttribute('aria-label', sec.classList.contains('is-folded') ? '展开整卡' : '折叠整卡');
          });
        }
      }
      // 2026-08-08: 绑定角色卡点击 → 展开/折叠
      bindRoleCardClicks(container);
      break;
    case 'data_prep_progress':
      // 2026-08-08: 切到"准备数据"阶段 + 显示后端推送的进度文案 + 实时秒数。
      // 用户问"现在到哪了"有立刻能看到的答复,不再傻等。
      (() => {
        updateAssistantPlaceholderStage('data_prep');
        const ph = container.querySelector('.ai-progress-card');
        if (ph) {
          const label = ph.querySelector('.ai-progress-label');
          // 防御性: ev.message 偶尔是 object (agent 内部结构化输出泄漏),
          // textContent 会 toString 成 "[object Object]"; typeof 强校验
          const msg = typeof ev.message === 'string'
            ? ev.message
            : (ev.message && typeof ev.message === 'object'
                ? JSON.stringify(ev.message)
                : '');
          if (label) label.textContent = msg || '正在准备数据…';
        }
        if (typeof ev.elapsed_s === 'number') {
          updateAssistantProgressElapsed(ev.elapsed_s);
        }
        scrollToBottom();
      })();
      break;
    case 'agent_evidence':
      // 切 placeholder 阶段到当前 role (market/event/analysis/risk/moderator)
      if (ev.role) updateAssistantPlaceholderStage(ev.role);
      // 2026-08-08: agent_evidence 不再追加 tl-item — 改为更新对应角色卡
      if (ev.role) {
        const seat = String(ev.role).toLowerCase().replace(/\s+/g, '_').replace(/_agent$/, '');
        const tmp = container.querySelector(`.tl-item.speech[data-seat="${_cssEsc(seat)}"]`);
        if (tmp) tmp.remove();
        if (streamingSeats[seat]) delete streamingSeats[seat];
        ensureRoleCard(container, seat, ev);
        updateRoleCard(seat, ev);
        setRoleCardState(seat, 'done', '', Number(ev.round) || window.__currentRound || 1);
      }
      scrollToBottom();
      break;
    case 'agent_speaking':
      // 2026-08-08: 流式发言 — 自动展开该角色卡 + 状态文字 (token 流实时可见)。
      // 全部跑完 (final_reply) 后统一收拢成折叠卡片。
      if (ev.seat_id) {
        const card = ensureRoleCard(container, ev.seat_id, ev);
        if (card) {
          card.dataset.expanded = 'true';
          card.classList.remove('collapsed');
        }
        setRoleCardState(ev.seat_id, 'speaking', '', Number(ev.round) || window.__currentRound || 1);
        if (!streamingSeats[ev.seat_id]) {
          streamingSeats[ev.seat_id] = newSeatState(ev);
        }
      }
      scrollToBottom();
      break;
    case 'agent_token': {
      // 2026-08-11 (D7): token 流累积到 tokenBuf, 节流整体 md() 重渲 —
      // 替代旧的逐 token 裸文本 append (agent_speak 未到达时永久裸 markdown)。
      if (!ev.seat_id || !ev.text) break;
      const st = streamingSeats[ev.seat_id];
      if (st && st.receivedFull) break;
      const card = ensureRoleCard(container, ev.seat_id, ev);
      if (!card || card.dataset.expanded !== 'true') break;  // 折叠态丢弃 (保持既有规则)
      const round = Number(ev.round) || window.__currentRound || 1;
      // v10.2: 双轮各一组卡 — token 一律进该卡主 summary
      const summaryEl = card.querySelector('.role-card-summary');
      const st2 = streamingSeats[ev.seat_id] || (streamingSeats[ev.seat_id] = newSeatState(ev));
      st2.tokenBuf = (st2.tokenBuf || '') + ev.text;
      if (summaryEl) renderTokenThrottled(summaryEl, st2.tokenBuf);
      scrollToBottom();
      break;
    }
    case 'agent_thought': {
      // 2026-08-11: 深度思考 — 可折叠 <details> 区块, 位于发言卡片上方。
      // delta=true 向现有区块追加; delta=false (或首次) 整体渲染/替换。
      if (!ev.seat_id || !ev.text) break;
      const st = streamingSeats[ev.seat_id] || (streamingSeats[ev.seat_id] = newSeatState(ev));
      const existing = container.querySelector(`.thought-block[data-seat="${_cssEsc(ev.seat_id)}"] .thought-body`);
      if (ev.delta && existing) {
        appendThoughtText(ev.seat_id, ev.text);
        st.thoughtEl = existing;
      } else {
        if (existing) existing.closest('.thought-block').remove();
        const node = insertHtmlAfterSeat(container, ev.seat_id, renderThoughtBlock(ev));
        st.thoughtEl = node ? node.querySelector('.thought-body') : null;
      }
      scrollToBottom();
      break;
    }
    case 'agent_speak': {
      // 2026-08-08: 完整发言文本 → 用 md() 一次性渲染到对应角色卡（无论是否展开）
      // 2026-08-09 (?demo=1): 兼容 ev.summary (demo 用 summary 而非 text);
      // 2026-08-09: 把 stance / tools / round / ts / conf 一并喂给 updateRoleCard,
      //   免得 demo 或精简流丢了 agent_evidence 也能渲染完整卡 (真实流不受影响, 字段冗余无害)
      const speakText = ev.text || ev.summary;
      if (!ev.seat_id || !speakText) break;
      const st = streamingSeats[ev.seat_id] || (streamingSeats[ev.seat_id] = newSeatState(ev));
      st.receivedFull = true;
      const spokeCard = ensureRoleCard(container, ev.seat_id, ev);
      if (spokeCard) {
        spokeCard.dataset.expanded = 'true';
        spokeCard.classList.remove('collapsed');
      }
      updateRoleCard(ev.seat_id, {
        summary: speakText,
        stance: ev.stance,
        tools: ev.tools,
        round: ev.round,
        ts: ev.ts,
        conf: ev.conf,
      });
      setRoleCardState(ev.seat_id, 'done', '', Number(ev.round) || window.__currentRound || 1);
      // 2026-08-10 (用户选择 B): agent 完整发言 (含 Markdown 表格) 也进对话流 —
      // 不依赖角色卡展开即可看到报告表格。按 seat+round 去重 (SSE 重连防重复)。
      {
        const arRound = Number(ev.round) || window.__currentRound || 1;
        const arSel = `[data-agent-report][data-seat="${CSS.escape(ev.seat_id)}"][data-round="${arRound}"]`;
        if (!document.querySelector(arSel) && speakText.trim()) {
          const chatScroll = document.getElementById('chatScroll');
          if (chatScroll) {
            chatScroll.insertAdjacentHTML('beforeend', `
              <div class="msg bot agent-report" data-agent-report data-seat="${CSS.escape(ev.seat_id)}" data-round="${arRound}">
                <div class="bubble-wrap bot">
                  <div class="msg-head">
                    <span class="msg-name">${escapeHtml(ev.agent || ev.seat_id)}</span>
                    <span class="msg-time">${formatTime(new Date())}</span>
                  </div>
                  <div class="bubble">${md(speakText)}</div>
                </div>
              </div>`);
            scrollToBottom();
          }
        }
      }
      scrollToBottom();
      break;
    }
    case 'agent_done':
      // 2026-08-08: 该 seat 流结束 — 标记已完成 + 清理流式状态
      if (ev.seat_id) {
        setRoleCardState(ev.seat_id, 'done', '', Number(ev.round) || window.__currentRound || 1);
        // 2026-08-11 (D7): agent_speak 未到前 stream 就结束了 → tokenBuf 兜底 md 渲染
        const st = streamingSeats[ev.seat_id];
        if (st && st.tokenBuf && !st.receivedFull) {
          updateRoleCard(ev.seat_id, { summary: st.tokenBuf });
        }
        delete streamingSeats[ev.seat_id];
      }
      break;
    case 'moderator_question':
      // v8.0: moderator 追问 — 同时更新 moderator 角色卡状态 (历史兼容) + 累积到 4 问面板
      {
        const preview = (ev.text || '').slice(0, 60) + ((ev.text || '').length > 60 ? '…' : '');
        setRoleCardState('moderator', 'questioning', preview);
        // 完整追问追加到 moderator 卡的折叠区 (兼容旧)
        updateRoleCard('moderator', { summary: (ev.text || '') + `\n\n_⏰ ${ev.timestamp || ''}_` });
        // 2026-08-09: 累积 4 问 → 在下一个 round_divider (round=2) 前插入 .mod-questions 面板
        if (Array.isArray(window.__modQuestionsPending)) {
          window.__modQuestionsPending.push({
            seat: ev.target || ev.seat || 'moderator',
            text: ev.text || '',
          });
        } else {
          window.__modQuestionsPending = [{
            seat: ev.target || ev.seat || 'moderator',
            text: ev.text || '',
          }];
        }
      }
      scrollToBottom();
      break;
    case 'tool_activity': {
      // v11.2 (用户报 "工具调用太多条"): 每个 agent 只显示累计调用次数 —
      // 不再逐个列工具明细; 同 seat 的计数行原地更新 (删除旧行 + 插入新行)。
      if (ev.agent) {
        const seat = ev.agent;
        const counts = window.__toolCounts || (window.__toolCounts = {});
        counts[seat] = (counts[seat] || 0) + (Array.isArray(ev.calls) ? ev.calls.length : 1);
        const card = ensureRoleCard(container, seat, ev);
        if (card) {
          const extras = card.querySelector('.role-card-extras');
          if (extras) {
            extras.querySelectorAll(`.tool-count-line[data-seat="${_cssEsc(seat)}"]`).forEach(el => el.remove());
            extras.insertAdjacentHTML('beforeend',
              `<div class="tool-count-line" data-seat="${_cssEsc(seat)}">⚙ 工具调用 <b>${counts[seat]}</b> 次</div>`);
          }
        }
      }
      scrollToBottom();
      break;
    }
    case 'round_divider':
      window.__currentRound = ev.round; // v10: 供 agent_token 选择 R1/R2 流式目标段
      // v10.2: Round 2 在追问面板下方新建一组角色卡 (不用翻回上面看 R2)
      if (ev.round === 2 && Array.isArray(window.__modQuestionsPending) && window.__modQuestionsPending.length > 0) {
        container.insertAdjacentHTML('beforeend', renderModeratorQuestions(window.__modQuestionsPending, ev.meta));
        window.__modQuestionsPending = null;
      }
      container.insertAdjacentHTML('beforeend', renderRoundDivider(ev.round, ev.meta));
      if (ev.round === 2) {
        container.insertAdjacentHTML('beforeend', renderThinkHeader({ agents: window.__roundAgents || [] }, 2));
        const r2Mount = container.querySelector('.role-cards[data-round="2"]');
        if (r2Mount) {
          r2Mount.scrollIntoView({ block: 'start', behavior: 'smooth' });
        }
      }
      scrollToBottom();
      break;
    case 'verdict':
      container.insertAdjacentHTML('beforeend', renderVerdictCard(ev));
      scrollToBottom();
      break;
    case 'etf_recommendations':
      // 2026-08-08: ETF 推荐卡片 (替代塞进 final_reply 文本)。
      // 只在 items 长度 > 0 时渲染;空 list 通常是 WAT/REJECT 让 final_reply 走纯文字。
      if (Array.isArray(ev.items) && ev.items.length > 0) {
        container.insertAdjacentHTML('beforeend', renderETFCards(ev.items, ev.warnings || []));
        scrollToBottom();
      }
      break;
    case 'data_table':
      // 2026-08-08: 工具数据表 (sector rotation / capital flow / sector rank)。
      // 后端 emit: {type, title, icon, columns, rows, footer}
      if (ev && Array.isArray(ev.rows) && ev.rows.length > 0) {
        container.insertAdjacentHTML('beforeend', renderDataTable(ev));
        scrollToBottom();
      }
      break;
    case 'data_insufficient':
      // Show confirm card when roundtable signals data insufficient
      // 2026-08-11 (D6): 数据不足路径此前不清理 placeholder — 补上, 防止残留
      stopPlaceholderTimer();
      removePlaceholder();
      showConfirmInChat({
        session_token: ev.session_token || '',
        message: ev.message || '数据不足，是否确认继续？',
      });
      break;
    case 'data_not_ready':
      // 审计 P1-2 (2026-08-10): 冷缓存 → 后台构建 + 轮询就绪后自动续流
      handleDataNotReady(ev);
      break;
    case 'final_reply':
      gotTerminal = true; // 2026-08-11 (D6): 已收到终结事件, 'failed' 不再补重试卡
      streamingSeats = {}; // 2026-08-11: 流已终结, 清空残留 seat 状态
      updateAssistantPlaceholderStage('done');
      stopPlaceholderTimer();
      // 2026-08-09 (?v9.3): 设计稿要求 final_reply 后 5 角色卡保持展开 (默认状态)
      //  - 之前 collapseAllRoleCards 强制折叠, 跟 shots-07-real-2rounds.png 预览不符
      //  - 用户报"UI 和预览图无差" — 取消折叠, 保留完整 STEP 1-5 + 工具 + 立场带
      // collapseAllRoleCards(container);
      // v8.1: 底部模板卡统一为“报告总结”玻璃卡。若 verdict 已先到达,
      // 用 final_reply 的完整字段替换最后一张 verdict-card, 避免底部旧三段模板
      // 或重复裁定卡; 若 verdict 丢失, 则兜底插入同模板。
      {
        const finalCard = renderFinalReply(ev);
        const cards = container.querySelectorAll('.verdict-card');
        const lastCard = cards[cards.length - 1];
        if (lastCard) lastCard.outerHTML = finalCard;
        else container.insertAdjacentHTML('beforeend', finalCard);
      }
      document.body.classList.add('has-final-report');
      scrollToBottom();
      removePlaceholder();
      closeSSE(); // 流已终结, 关闭连接, 防止 EventSource 重连重跑圆桌
      break;
    case 'error':
      gotTerminal = true; // 2026-08-11 (D6): 服务端 error 事件也算终结
      streamingSeats = {}; // 2026-08-11: 异常终止, 清空残留 seat 状态
      stopPlaceholderTimer();
      container.insertAdjacentHTML('beforeend', `
        <div class="callout warn retry-callout">⚠ ${escapeHtml(ev.message || 'Unknown error')}
          <button class="retry-btn" type="button" data-action="retry">重试</button>
        </div>`);
      scrollToBottom();
      removePlaceholder();
      closeSSE();
      break;
  }
}

/** 绑定聊天区错误重试按钮 (SSE error / 请求失败后重新发送上一条消息). */
function initRetry() {
  const chat = document.getElementById('chatScroll');
  if (!chat) return;
  chat.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-action="retry"]');
    if (!btn || !lastMessage) return;
    btn.closest('.retry-callout')?.remove();
    sendMessage(lastMessage);
  });
}

function closeSSE() {
  if (sseHandle) { sseHandle.close(); sseHandle = null; }
}

function renderThinkHeader(ev, round = 1) {
  // v10.2: 双轮各一组卡片 — think-card 只渲染头部 + 空 .role-cards 容器,
  // 各 agent 卡片在发言时渐进式创建; ROUND 2 由 round_divider 在追问下方新建一组。
  const agents = Array.isArray(ev.agents) ? ev.agents : [];
  const n = agents.length;
  const subtitle = n > 0 ? `圆桌 ${n} 角色` : '多智能体';
  const isRound2 = round >= 2;
  const title = isRound2 ? `回应追问 · ${subtitle}` : `深度思考 · ${subtitle}`;
  const headMeta = isRound2
    ? (n > 0 ? `各席位回应追问 · 是否修正立场` : '回应 Moderator 追问')
    : (n > 0 ? `各席位独立研判 · ${n} 角色 · 点击卡片展开详情` : '按问题自动派发席位');
  return `<section class="round-section think-card in-view" data-round="${round}">
    <header class="round-section-head think-head">
      <div class="label">
        <span class="brain">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 2a4 4 0 0 1 4 4c0 1.5-.8 2.8-2 3.5V14a2 2 0 0 1-4 0V9.5c-1.2-.7-2-2-2-3.5a4 4 0 0 1 4-4z"/><path d="M12 14v6M8 20h8"/></svg>
        </span>
        <span>${title}</span>
        <span class="status" data-state="is-running">${isRound2 ? '追问中' : '运行中'}</span>
      </div>
      <div class="right">
        <span class="meta"><span class="round-num">ROUND ${round}</span> ${headMeta}</span>
        <button class="think-fold" type="button" title="折叠 / 展开整卡" aria-label="折叠整卡">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="6 9 12 15 18 9"/></svg>
        </button>
      </div>
    </header>
    <div class="roundtable glass role-cards-mount"><div class="role-cards rt-grid" data-round="${round}"></div></div>
  </section>`;
}

/** v10: 渐进式创建角色卡 — seat 首次出现时插入, 幂等。返回卡片或 null。 */
function ensureRoleCard(container, seat, ev = {}) {
  if (!seat) return null;
  // v10.2: 双轮各一组卡 — 优先当前轮次容器, 兜底最近容器
  const round = Number(ev.round) || window.__currentRound || 1;
  let mount = container.querySelector(`.role-cards[data-round="${round}"]`)
    || container.querySelector('.role-cards');
  if (!mount) return null;
  let card = mount.querySelector(`.role-card[data-seat="${_cssEsc(seat)}"]`);
  if (!card) {
    mount.insertAdjacentHTML('beforeend', renderRoleCard({ role: seat, stance: ev.stance, round }));
    card = mount.querySelector(`.role-card[data-seat="${_cssEsc(seat)}"]`);
  }
  return card;
}

function removePlaceholder() {
  document.querySelectorAll('.bubble.placeholder').forEach(el => el.remove());
}

function replacePlaceholder(id, html) {
  // .bubble.placeholder 是 .bubble-wrap 内部第一个子元素, 该 selector 仍然有效.
  // 配合 onSSEEvent 改用 .bubble-wrap, 占位符替换与后续 SSE 内容都在
  // .bubble-wrap 内部 (.msg.bot flex-row 不会把它们推挤到旁边).
  const el = document.querySelector(`[data-conversation-id="${id}"] .bubble.placeholder`);
  if (el) el.outerHTML = html;
}

/** 移动端会话历史: 顶栏按钮 + 遮罩 + 选中会话后自动收起 (≤768px 侧边栏改为抽屉式覆盖层).
 *  2026-08-11 (D1): 桌面端 (>768px) 该按钮此前点击只切 mobile-nav-open (仅 ≤768px media
 *  query 生效) → 现在按 matchMedia 分支: 桌面端复用 toggleSidebar 折叠/展开侧边栏。
 *  2026-08-12 (?demo=1 验证后回归): commit 6197424 误把分支去掉改成了统一
 *   setOpen(false) + openDrawerAndSelectTab('memory'), 桌面端不再能折叠侧边栏 —
 *   这里把 D1 的 matchMedia 分支补回来, 桌面端 (>768px) 仍调 toggleSidebar 折叠侧边栏,
 *   移动端 (≤768px) 走原来的抽屉行为。 */
function initMobileNav() {
  const btn = document.getElementById('mobileHistoryBtn');
  const scrim = document.getElementById('mobileNavScrim');
  const setOpen = (open) => document.body.classList.toggle('mobile-nav-open', open);
  if (btn) btn.addEventListener('click', () => {
    if (window.matchMedia('(max-width: 768px)').matches) {
      // 移动端: 抽屉覆盖层 (原行为) — 切 mobile-nav-open 类
      setOpen(!document.body.classList.contains('mobile-nav-open'));
    } else {
      // 桌面端: 折叠/展开固定侧边栏
      toggleSidebar();
    }
  });
  if (scrim) scrim.addEventListener('click', () => setOpen(false));
  // 点击任意会话条目 → 关闭移动导航 (sidebar.js 负责加载会话)
  document.body.addEventListener('click', (e) => {
    if (e.target.closest('.sidebar .conv-item')) setOpen(false);
  });
}

// ═══════════════════════════════════════════════════════════════
//  Theme
// ═══════════════════════════════════════════════════════════════

function initTheme() {
  const STORAGE_KEY = 'qiandun-theme';
  const btn = document.getElementById('themeToggleBtn');
  if (!btn) return;
  const saved = (() => { try { return localStorage.getItem(STORAGE_KEY); } catch (e) { return null; } })();
  const initial = saved || 'light';
  const apply = (mode) => {
    document.documentElement.setAttribute('data-theme', mode);
    btn.setAttribute('aria-pressed', mode === 'dark' ? 'true' : 'false');
    btn.setAttribute('aria-label', mode === 'dark' ? '浅色' : '暗色');
    btn.setAttribute('title', mode === 'dark' ? '切换浅色' : '切换暗色');
    try { localStorage.setItem(STORAGE_KEY, mode); } catch (e) { /* ignore */ }
  };
  apply(initial);
  btn.addEventListener('click', () => {
    const cur = document.documentElement.getAttribute('data-theme') || 'light';
    apply(cur === 'dark' ? 'light' : 'dark');
  });
}

// ═══════════════════════════════════════════════════════════════
//  Drawer content
// ═══════════════════════════════════════════════════════════════

function loadDrawerContent() {
  // 幂等: 首次打开已加载所有 pane, 后续 tab 切换不重复 fetch/渲染
  const drawerEl = document.getElementById('drawer');
  if (drawerEl && drawerEl.dataset.loaded === 'true') return;
  if (drawerEl) drawerEl.dataset.loaded = 'true';

  const renderDataPaneFallback = (state = 'loading') => {
    const dataPane = document.getElementById('dataPane');
    if (!dataPane) return;
    const fallbackDate = document.getElementById('dataDate')?.textContent || '';
    dataPane.innerHTML = renderPopover({
      date: fallbackDate && fallbackDate !== '—' ? fallbackDate : '',
      topN: 10,
      steps: [],
      failures: [],
      state,
    }) + '<div id="scanProgressContainer"></div>'
      + renderAuditPanel('auditResultContainer')
      + renderCacheRefreshButton();
    bindCacheRefresh();
    const scanCtrl = initScanProgress('scanProgressContainer');
    scanCtrl.stop();
    const auditCtrl = initAudit('auditResultContainer');
    bindAuditButton(auditCtrl);
  };

  // 数据 tab 不能空等接口：先渲染可用骨架，接口回来后刷新为真实状态。
  renderDataPaneFallback('unknown');

  // Fetch LLM config (apiFetch 解包信封 → cfg 即 data 内层)
  apiFetch('/api/v1/system/llm-config')
    .then(json => {
      const cfg = json || {};
      const fallback = [
        { id: 'minimax',   name: 'MiniMax' },
        { id: 'openai',    name: 'OpenAI' },
        { id: 'anthropic', name: 'Anthropic' },
        { id: 'deepseek',  name: 'DeepSeek' },
        { id: 'qwen',      name: '通义千问' },
        { id: 'kimi',      name: 'Kimi' },
        { id: 'glm',       name: '智谱 GLM' },
      ];
      const backendProviders = cfg.providers || fallback;
      const byId = Object.fromEntries(backendProviders.map(p => [p.id, p]));
      const providers = fallback.map(fb => {
        const bp = byId[fb.id] || {};
        return {
          id: fb.id,
          name: bp.name || fb.name,
          meta: bp.default_model || '',
          active: cfg.active_provider === fb.id,
          // per-provider mask (drawer.js 按选中 provider 展示服务端配置状态)
          apiKeyMasked: bp.api_key_masked || '',
          apiKeyEnv: bp.api_key_env || '',
        };
      });
      const llmPane = document.getElementById('llmPane');
      if (llmPane) {
        llmPane.innerHTML = renderApiKeySection({
          providers,
          apiKey: cfg.api_key_masked || '',
          baseUrl: cfg.base_url || '',
          model: cfg.model || '',
          dataModel: (cfg.defaults && cfg.defaults.data_model) || '',
        });
        // v11.2.1 fix: bindLlmPane 需要 providers 列表 (此前引用未定义的自由变量
        // `providers` → ReferenceError → catch 吞掉 → "无法加载 LLM 配置")。
        bindLlmPane(providers);
      }
    }).catch((err) => {
      // v11.2.1: 静默 catch 掩盖了失败原因 (fetch 200 仍进 catch) — 打出真实错误
      // + 失败后可点重试 (删除 loaded 标记让下次打开重跑)。
      console.error('load llm-config failed:', err);
      const llmPane = document.getElementById('llmPane');
      if (llmPane) {
        const detail = (err && err.message) ? `<br><small style="color:var(--ink-3)">${escapeHtml(String(err.message))}</small>` : '';
        llmPane.innerHTML = `<div class="card">无法加载 LLM 配置${detail}
          <button class="retry-btn" id="llmCfgRetry" type="button">重试</button></div>`;
        const btn = document.getElementById('llmCfgRetry');
        if (btn) btn.addEventListener('click', () => {
          const el = document.getElementById('drawer');
          if (el) delete el.dataset.loaded;
          loadDrawerContent();
        });
      }
    });

  // Fetch data collection status + scan progress + audit panel
  apiFetch('/api/v1/data/health')
    .then(json => {
      const data = json || { overall_status: 'unknown' };
      // topbar 日期与数据面板保持一致 (data/health 的 trade_date 是有效数据日)
      if (data.trade_date) {
        const dateEl = document.getElementById('dataDate');
        if (dateEl) dateEl.textContent = data.trade_date;
      }
      const dataPane = document.getElementById('dataPane');
      if (dataPane) {
        dataPane.innerHTML = renderPopover({
          date: data.trade_date,
          topN: data.top_n || 10,
          steps: data.steps || [],
          failures: data.failures || [],
          state: data.overall_status || 'unknown',
        }) + '<div id="scanProgressContainer"></div>'
          + renderAuditPanel('auditResultContainer')
          + renderCacheRefreshButton();
        bindCacheRefresh();
        // Init scan progress controller — 懒加载: 不自动触发全市场扫描.
        // 2026-08-08 修复: 页面加载自动 scan + 提问触发圆桌 scan 双并发,
        // vendor_throttle 全局锁串行化 → 互相拖慢 (扫描 30s 超时).
        // 现在只在用户提问时由圆桌内部驱动扫描; 面板保持 idle.
        const scanCtrl = initScanProgress('scanProgressContainer');
        scanCtrl.stop();
        // Init audit controller and bind button
        const auditCtrl = initAudit('auditResultContainer');
        bindAuditButton(auditCtrl);
      }
    }).catch(() => {
      renderDataPaneFallback('unknown');
    });

  // Load system status
  loadSystemStatus();

  // Load memory pane
  loadMemoryPane();
}

// ═══════════════════════════════════════════════════════════════
//  Bootstrap
// ═══════════════════════════════════════════════════════════════

document.addEventListener('DOMContentLoaded', () => {
  // ErrorBoundary first
  initErrorBoundary();

  // Core UI
  initComposer(sendMessage);
  initDrawer(loadDrawerContent);
  initPopover();
  initSidebar();
  injectWelcome();
  initTheme();
  // 2026-08-08: 顶部 data-pill 实时扫描指示器 (订阅 scan-progress 全局 state)
  initDataPill();
  // 页面加载即同步 topbar 日期 (system/status 的 trade_date) — 不依赖打开抽屉
  loadSystemStatus();
  // 「＋ 新建对话」按钮 (memory 抽屉 / 顶栏) → 新开对话窗口
  window.addEventListener('ata:new-conversation', () => newConversation());

  // 侧边栏「＋ 新建对话」→ 全局事件 (v10: CSP script-src 'self' 禁内联脚本, 故在此绑定)
  const newConvBtn = document.getElementById('newConvBtn');
  if (newConvBtn) {
    newConvBtn.addEventListener('click', () => {
      window.dispatchEvent(new CustomEvent('ata:new-conversation'));
    });
  }

  // v8.0 (2026-08-09): ?demo=1 模式 — 跳过真实 SSE, 直接播放 hard-coded 完整
  // 圆桌事件流 (用户提供的真实 "证券板块" 会话数据), 让 v8.0 UI 全套组件
  // (5 角色卡 5 列 + 双轮 + 主持人 4 问 + 报告总结) 无 LLM 也能直接看效果。
  if (new URLSearchParams(location.search).get('demo') === '1') {
    document.body.dataset.demo = '1';
    setTimeout(() => {
      const q = '分析一下证券板块今天的表现,看看是否值得关注?';
      appendUserMessage(q);
      const convId = 'demo-conv-' + Date.now();
      currentConvId = convId;
      setConversationBadge(convId);
      removeWelcome();
      document.querySelectorAll('.placeholder').forEach(el => el.remove());
      // 2026-08-09: onSSEEvent 只 query 不创建, 必须在推事件前先把
      //   <article data-conversation-id=...><div class="bubble-wrap"></div></article>
      //   容器建好, 否则 round_divider / agent_speak 全部因为 container == null 被 drop
      _demoContainer(convId);
      playDemoStream(convId, q);
    }, 200);
  }

  // placeholder 无进展超时兜底 (chat.js 600s watchdog) —
  // SSE 连接保持 open 但无任何事件 (后端扫描卡死 / LLM 挂起) 时, final_reply /
  // error / 'ended' / 'failed' 都不会触发 → 卡片永久残留。超时强制走标准清理序列。
  window.addEventListener('ata:placeholder-timeout', () => {
    if (gotTerminal) return; // 已收到终结事件 (理论不会到这, stopPlaceholderTimer 已清超时)
    finishThinkingSteps();
    updateAssistantPlaceholderStage('done');
    stopPlaceholderTimer();
    flushStreamingSeats();
    removePlaceholder();
    closeSSE();
    const container = document.querySelector(`[data-conversation-id="${currentConvId}"] .bubble-wrap`);
    if (container && lastMessage) {
      container.insertAdjacentHTML('beforeend', `
        <div class="callout warn retry-callout">⚠ 响应超时 (10 分钟无进展)，圆桌响应未完成
          <button class="retry-btn" type="button" data-action="retry">重试</button>
        </div>`);
      scrollToBottom();
    }
  });

  // 2026-08-11: 历史会话恢复 — sidebar / memory 面板点“继续对话” →
  // 把该会话轮次加载回主聊天区, 设 conversation_id 以便追问续流。
  window.addEventListener('ata:load-conversation', async (e) => {
    const cid = (e.detail && e.detail.conversation_id) || '';
    if (!cid) return;
    await loadConversationIntoChat(cid);
  });

  // 2026-08-08: 移除 chat 输入框上方的 preview 卡片 (用户反馈觉得多余, 直接发问就好)
  // 之前的 initPreview / renderPreviewCard 留作备用, 暂不调

  // Confirm flow (delegated click handler)
  initConfirm('chatScroll');

  // 反思审计 (挑刺) — 2026-08-11 后端 /api/v1/reflection/audit 已实现,
  // 但 import 进来后必须调 attachReflectionHandlers 才绑 click, 否则按钮无效。
  attachReflectionHandlers();

  // Error retry (重试卡片)
  initRetry();

  // 移动端会话历史抽屉 (≤768px)
  initMobileNav();

  // 全局快捷键: / 聚焦输入 · n 新建对话 · r 重发上一条 · Esc 关闭抽屉/移动导航
  initShortcuts(window, {
    onFocus: () => {
      const ta = document.getElementById('composerTextarea');
      if (ta) ta.focus();
    },
    onNew: () => newConversation(),
    onRetry: () => { if (lastMessage) sendMessage(lastMessage); },
    onEsc: () => {
      closeDrawer();
      document.body.classList.remove('mobile-nav-open');
    },
  });
});
