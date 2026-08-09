"""CSS / JS 字符串契约测试: 验证角色卡改造的标识必须存在."""
from pathlib import Path

WEB_STATIC = Path(__file__).resolve().parents[1] / "src" / "advanced_trading_agent" / "web" / "static"
CSS = WEB_STATIC / "app-refined.css"
TIMELINE = WEB_STATIC / "timeline.js"
MAIN = WEB_STATIC / "main.js"


def test_css_has_role_cards_class():
    text = CSS.read_text(encoding="utf-8")
    assert ".role-cards {" in text, "missing .role-cards CSS rule"
    assert ".role-card {" in text, "missing .role-card CSS rule"
    assert ".role-card-head" in text, "missing .role-card-head CSS rule"
    assert ".role-card-body" in text, "missing .role-card-body CSS rule"


def test_css_vote_chip_removed():
    text = CSS.read_text(encoding="utf-8")
    assert ".vote-bar {" not in text, ".vote-bar must be removed"
    assert ".vote-chip {" not in text, ".vote-chip must be removed"
    assert ".stance-mark {" not in text, ".stance-mark must be removed"


def test_css_has_5_role_seat_color_rules():
    text = CSS.read_text(encoding="utf-8")
    for seat in ("market", "event", "analysis", "risk", "moderator"):
        assert f'.role-card[data-seat="{seat}"]' in text, f"missing {seat} border-left"


def test_timeline_exports_role_card_helpers():
    text = TIMELINE.read_text(encoding="utf-8")
    for name in ("renderRoleCards", "updateRoleCard", "setRoleCardState", "toggleRoleCard", "bindRoleCardClicks", "collapseAllRoleCards"):
        assert f"export function {name}" in text, f"timeline.js missing export {name}"


def test_main_imports_role_card_helpers():
    text = MAIN.read_text(encoding="utf-8")
    for name in ("renderRoleCards", "updateRoleCard", "setRoleCardState", "bindRoleCardClicks"):
        assert name in text, f"main.js missing import of {name}"


def test_main_no_longer_calls_render_role_node_in_agent_evidence():
    """agent_evidence 路由不再调 renderRoleNode（避免与 role-card 重复）."""
    text = MAIN.read_text(encoding="utf-8")
    # 找到 case 'agent_evidence' 的 case 体
    start = text.find("case 'agent_evidence':")
    end = text.find("break;", start)
    case_body = text[start:end]
    assert "renderRoleNode(ev)" not in case_body, f"agent_evidence must not call renderRoleNode; got: {case_body[:200]}"
    assert "updateRoleCard(" in case_body, "agent_evidence must call updateRoleCard"


def test_main_renders_role_cards_in_think_header():
    """v10: think-header 渲染空 .role-cards 容器, 卡片由 ensureRoleCard 渐进创建 (按实际派发数量)."""
    text = MAIN.read_text(encoding="utf-8")
    assert "role-cards rt-grid" in text, "renderThinkHeader must emit role-cards container"
    assert "ensureRoleCard" in text, "main.js must define ensureRoleCard"
    assert "renderRoleCard(" in text, "ensureRoleCard must call renderRoleCard"
    assert "renderVoteChip" not in text, "renderVoteChip must be removed"


def test_main_mobile_nav_branches_desktop_vs_mobile():
    """D1: 桌面端 (>768px) 历史按钮复用 toggleSidebar; 断点与 CSS media query 一致."""
    text = MAIN.read_text(encoding="utf-8")
    assert "toggleSidebar(" in text, "main.js must call toggleSidebar on desktop"
    assert "matchMedia('(max-width: 768px)')" in text, "breakpoint must match CSS (max-width:768px)"
    sidebar = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "advanced_trading_agent"
        / "web"
        / "static"
        / "sidebar.js"
    )
    sb = sidebar.read_text(encoding="utf-8")
    assert "export function toggleSidebar" in sb, "sidebar.js must export toggleSidebar"
    # 折叠逻辑单一事实源: initSidebar 不再内联重复实现
    assert "toggleBtn.addEventListener('click', toggleSidebar)" in sb, "initSidebar must delegate to toggleSidebar"


def test_main_update_sse_status_cleanup_sequence():
    """D6: 'ended'/'failed' 状态触发 placeholder 清理序列 (终结信号无歧义)."""
    text = MAIN.read_text(encoding="utf-8")
    start = text.find("state === 'ended' || state === 'failed'")
    assert start >= 0, "updateSseStatus must branch on 'ended'/'failed'"
    branch = text[start:text.find("\n  } else {", start)]
    for token in ("finishThinkingSteps()", "updateAssistantPlaceholderStage('done')", "stopPlaceholderTimer()", "flushStreamingSeats()", "removePlaceholder()"):
        assert token in branch, f"cleanup sequence missing {token}"
    # 'ended' 由 sse.js stream_end sentinel 触发 (emit('ended'))
    sse = (Path(__file__).resolve().parents[1] / "src" / "advanced_trading_agent" / "web" / "static" / "sse.js")
    sse_text = sse.read_text(encoding="utf-8")
    assert "emit('ended')" in sse_text, "sse.js stream_end must emit 'ended'"


def test_main_think_header_has_title_row():
    """D5: think-card 补回头部标题行 (复用孤儿 .think-head/.brain/.status 样式)."""
    text = MAIN.read_text(encoding="utf-8")
    assert "think-head" in text, "renderThinkHeader must emit .think-head"
    assert 'class="brain"' in text
    assert 'class="status"' in text
    assert "深度思考" in text
    css = CSS.read_text(encoding="utf-8")
    assert ".think-head" in css, "orphan .think-head styles must exist"


def test_css_role_card_summary_heading_sizes():
    """D7: 角色卡内 md 标题降级 (13.5px), 避免巨型 h2 撑爆卡片."""
    text = CSS.read_text(encoding="utf-8")
    assert ".role-card-summary h1" in text, "missing role-card-summary h1-h6 rule"
    assert ".role-card-summary > :first-child { margin-top: 0; }" in text


def test_css_welcome_tagline_removed():
    """D2: welcome-tagline 已从 chat.js 与两个 stylesheet 删除 (死规则不残留)."""
    chat = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "advanced_trading_agent"
        / "web"
        / "static"
        / "chat.js"
    )
    assert "welcome-tagline" not in chat.read_text(encoding="utf-8"), "chat.js must not render welcome-tagline"
    base_css = WEB_STATIC / "app.css"
    assert "welcome-tagline" not in base_css.read_text(encoding="utf-8"), "app.css must drop .welcome-tagline"
    assert "welcome-tagline" not in CSS.read_text(encoding="utf-8"), "app-refined.css must drop .welcome-tagline"


def test_placeholder_timeout_backstop():
    """D6 补漏: SSE 连接挂起 (open 无事件) 时 placeholder 必须超时兜底清理."""
    chat = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "advanced_trading_agent"
        / "web"
        / "static"
        / "chat.js"
    )
    chat_text = chat.read_text(encoding="utf-8")
    assert "PLACEHOLDER_MAX_MS = 600000" in chat_text, "frontend timeout must match the 600s roundtable budget"
    assert "ata:placeholder-timeout" in chat_text, "chat.js must dispatch timeout event"
    assert "stopPlaceholderTimer" in chat_text, "stop must clear the timeout too"
    main_text = MAIN.read_text(encoding="utf-8")
    assert "ata:placeholder-timeout" in main_text, "main.js must listen for timeout"
    # 超时清理序列与 ended/failed 一致 (finishThinkingSteps → stage done → stopTimer → flush → remove)
    idx = main_text.find("ata:placeholder-timeout")
    handler = main_text[idx:main_text.find("\n  });", idx)]
    for token in ("finishThinkingSteps()", "updateAssistantPlaceholderStage('done')", "stopPlaceholderTimer()", "flushStreamingSeats()", "removePlaceholder()"):
        assert token in handler, f"timeout cleanup missing {token}"
    assert "响应超时" in handler, "timeout must surface a retry callout"
