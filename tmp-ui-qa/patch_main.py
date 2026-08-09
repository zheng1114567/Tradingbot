"""main.js 改造: renderThinkHeader 空容器 / ensureRoleCard 渐进建卡 / token 双轮流式 / round 追踪."""
from pathlib import Path

p = Path("src/advanced_trading_agent/web/static/main.js")
text = p.read_text(encoding="utf-8")

# ── 1. import 补 renderRoleCard ──
old_imp = "renderFinalSpeech, renderRoleCards, updateRoleCard, setRoleCardState, bindRoleCardClicks, collapseAllRoleCards } from './timeline.js';"
new_imp = "renderFinalSpeech, renderRoleCards, renderRoleCard, updateRoleCard, setRoleCardState, bindRoleCardClicks, collapseAllRoleCards } from './timeline.js';"
assert old_imp in text, "import line not found"
text = text.replace(old_imp, new_imp)

# ── 2. renderThinkHeader: 空 role-cards 容器 + 动态席位文案 ──
old_think = """function renderThinkHeader(ev) {
  // 2026-08-08 (D5): 复用 .think-head 头部标题行 (.brain / .status) + 深度思考文本,
  //   跟 v7 think-card 一致, 让角色卡上方有可视 anchor (避免 5 张卡片突兀浮起).
  return `<section class="round-section think-card in-view">
    <header class="round-section-head think-head">
      <div class="label">
        <span class="brain">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 2a4 4 0 0 1 4 4c0 1.5-.8 2.8-2 3.5V14a2 2 0 0 1-4 0V9.5c-1.2-.7-2-2-2-3.5a4 4 0 0 1 4-4z"/><path d="M12 14v6M8 20h8"/></svg>
        </span>
        <span>深度思考 · 圆桌 5 角色</span>
        <span class="status" data-state="is-running">运行中</span>
      </div>
      <div class="right">
        <span class="meta"><span class="round-num">ROUND 1</span>独立报告 · <b>5</b> 角色 · Plan then Execute · 点击卡片展开详情</span>
      </div>
    </header>
    <div class="roundtable glass role-cards-mount">${renderRoleCards(ev.agents || [])}</div>
  </section>`;
}"""
new_think = """function renderThinkHeader(ev) {
  // v10: think-card 只渲染头部 + 空 .role-cards 容器 — 各 agent 卡片
  // 在其开始发言 (agent_speaking / agent_speak) 时才渐进式创建 (按实际派发数量)。
  const agents = Array.isArray(ev.agents) ? ev.agents : [];
  const n = agents.length;
  const subtitle = n > 0 ? `圆桌 ${n} 角色` : '多智能体';
  const headMeta = n > 0
    ? `各席位独立研判 · ${n} 角色 · Plan then Execute · 点击卡片展开详情`
    : '按问题自动派发席位 · Plan then Execute';
  return `<section class="round-section think-card in-view">
    <header class="round-section-head think-head">
      <div class="label">
        <span class="brain">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 2a4 4 0 0 1 4 4c0 1.5-.8 2.8-2 3.5V14a2 2 0 0 1-4 0V9.5c-1.2-.7-2-2-2-3.5a4 4 0 0 1 4-4z"/><path d="M12 14v6M8 20h8"/></svg>
        </span>
        <span>深度思考 · ${subtitle}</span>
        <span class="status" data-state="is-running">运行中</span>
      </div>
      <div class="right">
        <span class="meta"><span class="round-num">ROUND 1</span>${headMeta}</span>
      </div>
    </header>
    <div class="roundtable glass role-cards-mount"><div class="role-cards rt-grid"></div></div>
  </section>`;
}

/** v10: 渐进式创建角色卡 — seat 首次出现时插入, 幂等。返回卡片或 null。 */
function ensureRoleCard(container, seat, ev = {}) {
  if (!seat) return null;
  const mount = container.querySelector('.role-cards');
  if (!mount) return null;
  let card = mount.querySelector(`.role-card[data-seat="${_cssEsc(seat)}"]`);
  if (!card) {
    mount.insertAdjacentHTML('beforeend', renderRoleCard({ role: seat, stance: ev.stance, round: ev.round }));
    card = mount.querySelector(`.role-card[data-seat="${_cssEsc(seat)}"]`);
  }
  return card;
}"""
assert old_think in text, "renderThinkHeader not found"
text = text.replace(old_think, new_think)

# ── 3. agent_speaking: 先建卡 ──
old_speaking = """      if (ev.seat_id) {
        const card = container.querySelector(`.role-card[data-seat="${_cssEsc(ev.seat_id)}"]`);
        if (card) {
          card.dataset.expanded = 'true';
          card.classList.remove('collapsed');
        }
        setRoleCardState(ev.seat_id, 'speaking');"""
new_speaking = """      if (ev.seat_id) {
        const card = ensureRoleCard(container, ev.seat_id, ev);
        if (card) {
          card.dataset.expanded = 'true';
          card.classList.remove('collapsed');
        }
        setRoleCardState(ev.seat_id, 'speaking');"""
assert old_speaking in text, "agent_speaking not found"
text = text.replace(old_speaking, new_speaking)

# ── 4. agent_token: 建卡 + 双轮目标段 ──
old_token = """      if (!ev.seat_id || !ev.text) break;
      const st = streamingSeats[ev.seat_id];
      if (st && st.receivedFull) break;
      const card = container.querySelector(`.role-card[data-seat="${_cssEsc(ev.seat_id)}"]`);
      if (!card || card.dataset.expanded !== 'true') break;  // 折叠态丢弃 (保持既有规则)
      const st2 = streamingSeats[ev.seat_id] || (streamingSeats[ev.seat_id] = newSeatState(ev));
      st2.tokenBuf = (st2.tokenBuf || '') + ev.text;
      const summaryEl = card.querySelector('.role-card-summary');
      if (summaryEl) renderTokenThrottled(summaryEl, st2.tokenBuf);"""
new_token = """      if (!ev.seat_id || !ev.text) break;
      const st = streamingSeats[ev.seat_id];
      if (st && st.receivedFull) break;
      const card = ensureRoleCard(container, ev.seat_id, ev);
      if (!card || card.dataset.expanded !== 'true') break;  // 折叠态丢弃 (保持既有规则)
      const round = Number(ev.round) || window.__currentRound || 1;
      // v10: ROUND 2 的 token 流式进 .rc-round2 段, R1 进主 summary
      const summaryEl = card.querySelector(round >= 2 ? '.rc-round2-summary' : '.role-card-summary');
      if (round >= 2) {
        const r2 = card.querySelector('.rc-round2');
        if (r2) r2.hidden = false;
      }
      const st2 = streamingSeats[ev.seat_id] || (streamingSeats[ev.seat_id] = newSeatState(ev));
      st2.tokenBuf = (st2.tokenBuf || '') + ev.text;
      if (summaryEl) renderTokenThrottled(summaryEl, st2.tokenBuf);"""
assert old_token in text, "agent_token not found"
text = text.replace(old_token, new_token)

# ── 5. agent_speak: 建卡 + 展开 (demo 无 agent_speaking 也能看) ──
old_speak = """      const speakText = ev.text || ev.summary;
      if (!ev.seat_id || !speakText) break;
      const st = streamingSeats[ev.seat_id] || (streamingSeats[ev.seat_id] = newSeatState(ev));
      st.receivedFull = true;
      updateRoleCard(ev.seat_id, {"""
new_speak = """      const speakText = ev.text || ev.summary;
      if (!ev.seat_id || !speakText) break;
      const st = streamingSeats[ev.seat_id] || (streamingSeats[ev.seat_id] = newSeatState(ev));
      st.receivedFull = true;
      const spokeCard = ensureRoleCard(container, ev.seat_id, ev);
      if (spokeCard) {
        spokeCard.dataset.expanded = 'true';
        spokeCard.classList.remove('collapsed');
      }
      updateRoleCard(ev.seat_id, {"""
assert old_speak in text, "agent_speak not found"
text = text.replace(old_speak, new_speak)

# ── 6. agent_evidence: 建卡 ──
old_evidence = """        const tmp = container.querySelector(`.tl-item.speech[data-seat="${_cssEsc(seat)}"]`);
        if (tmp) tmp.remove();
        if (streamingSeats[seat]) delete streamingSeats[seat];
        updateRoleCard(seat, ev);"""
new_evidence = """        const tmp = container.querySelector(`.tl-item.speech[data-seat="${_cssEsc(seat)}"]`);
        if (tmp) tmp.remove();
        if (streamingSeats[seat]) delete streamingSeats[seat];
        ensureRoleCard(container, seat, ev);
        updateRoleCard(seat, ev);"""
assert old_evidence in text, "agent_evidence not found"
text = text.replace(old_evidence, new_evidence)

# ── 7. tool_activity: 建卡兜底 ──
old_tool = """      if (ev.agent) {
        const card = container.querySelector(`.role-card[data-seat="${_cssEsc(ev.agent)}"]`);
        if (card) {
          const extras = card.querySelector('.role-card-extras');
          if (extras) extras.insertAdjacentHTML('beforeend', renderToolActivity(ev));
        }
      }"""
new_tool = """      if (ev.agent) {
        const card = ensureRoleCard(container, ev.agent, ev);
        if (card) {
          const extras = card.querySelector('.role-card-extras');
          if (extras) extras.insertAdjacentHTML('beforeend', renderToolActivity(ev));
        }
      }"""
assert old_tool in text, "tool_activity not found"
text = text.replace(old_tool, new_tool)

# ── 8. round_divider: 追踪轮次 ──
old_rd = """    case 'round_divider':
      // v8.0: 在 Round 2 开始前, 渲染主持人 4 问面板 (累积的 moderator_question)
      if (ev.round === 2 && Array.isArray(window.__modQuestionsPending) && window.__modQuestionsPending.length > 0) {"""
new_rd = """    case 'round_divider':
      window.__currentRound = ev.round; // v10: 供 agent_token 选择 R1/R2 流式目标段
      // v8.0: 在 Round 2 开始前, 渲染主持人 4 问面板 (累积的 moderator_question)
      if (ev.round === 2 && Array.isArray(window.__modQuestionsPending) && window.__modQuestionsPending.length > 0) {"""
assert old_rd in text, "round_divider not found"
text = text.replace(old_rd, new_rd)

p.write_text(text, encoding="utf-8")
print("main.js updated")
