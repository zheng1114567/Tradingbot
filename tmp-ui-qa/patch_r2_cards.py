"""main.js: renderThinkHeader 支持轮次 / round_divider 生成 R2 新卡片 / ensureRoleCard 按轮次作用域."""
from pathlib import Path

p = Path("src/advanced_trading_agent/web/static/main.js")
text = p.read_text(encoding="utf-8")

# ── 1. renderThinkHeader: 轮次参数 + 容器 data-round ──
old = """function renderThinkHeader(ev) {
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
}"""
new = """function renderThinkHeader(ev, round = 1) {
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
        <span class="meta"><span class="round-num">ROUND ${round}</span>${headMeta}</span>
      </div>
    </header>
    <div class="roundtable glass role-cards-mount"><div class="role-cards rt-grid" data-round="${round}"></div></div>
  </section>`;
}"""
assert old in text, "renderThinkHeader not found"
text = text.replace(old, new, 1)

# ── 2. ensureRoleCard: 按轮次作用域 (R2 卡进 R2 容器) ──
old = """function ensureRoleCard(container, seat, ev = {}) {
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
new = """function ensureRoleCard(container, seat, ev = {}) {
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
}"""
assert old in text, "ensureRoleCard not found"
text = text.replace(old, new, 1)

# ── 3. round_divider: round 2 时在追问面板后新建一组 think-card ──
old = """    case 'round_divider':
      window.__currentRound = ev.round; // v10: 供 agent_token 选择 R1/R2 流式目标段
      // v8.0: 在 Round 2 开始前, 渲染主持人 4 问面板 (累积的 moderator_question)
      if (ev.round === 2 && Array.isArray(window.__modQuestionsPending) && window.__modQuestionsPending.length > 0) {
        container.insertAdjacentHTML('beforeend', renderModeratorQuestions(window.__modQuestionsPending, ev.meta));
        window.__modQuestionsPending = null;  // 重置 (每会话一次)
      }
      container.insertAdjacentHTML('beforeend', renderRoundDivider(ev.round, ev.meta));
      scrollToBottom();
      break;"""
new = """    case 'round_divider':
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
      break;"""
assert old in text, "round_divider not found"
text = text.replace(old, new, 1)

# ── 4. conversation_started: 记录 agents 列表供 R2 复用 ──
old = """    case 'conversation_started':
      container.insertAdjacentHTML('beforeend', renderThinkHeader(ev));"""
new = """    case 'conversation_started':
      window.__roundAgents = Array.isArray(ev.agents) ? ev.agents : [];
      container.insertAdjacentHTML('beforeend', renderThinkHeader(ev));"""
assert old in text, "conversation_started not found"
text = text.replace(old, new, 1)

p.write_text(text, encoding="utf-8")
print("main.js R2 new cards applied")
